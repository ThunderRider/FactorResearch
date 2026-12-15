"""Frozen evaluation profiles and their Linux worker entry point."""

from __future__ import annotations

import ctypes
import math
import os
import platform
import signal
import sys
from importlib.metadata import version
from pathlib import Path

import pandas as pd

from factorlab.eval import orth, stability
from factorlab.eval.run import load_panel, main as factor_report
from factorlab.portfolio import backtest, select

from .common import ROOT, PlatformError, digest, file_hash, finite, read_json, write_json
from .legacy import HISTORICAL, OUTPUTS, historical_ledger, replay_historical
from .preflight import checked_panel

RUNTIME_PACKAGES = ("pandas", "numpy", "pyarrow", "PyYAML", "scipy", "statsmodels")
POLICY_CHECKS = {
    "1": "hypothesis_and_failure_criteria",
    "2": "experiment_registration",
    "3": "factor_diagnostics",
    "4": "incremental_information",
    "5": "portfolio_economics",
    "6": "audit",
    "7": "publication",
}


def runtime() -> dict:
    return {"os": platform.system(), "kernel": platform.release(),
            "python": platform.python_version(),
            "dependencies": {package: version(package) for package in RUNTIME_PACKAGES}}


def freeze_evaluation(profile: dict, kind: str, candidate: dict) -> dict:
    """Use configured resources only. Callers cannot supply file paths or code."""
    profile_kind = profile.get("kind")
    if profile_kind not in ("development", "historical"):
        raise PlatformError("INVALID_PROFILE", "Profile supports preflight only", 422)
    if profile_kind == "historical":
        if kind != "strategy" or candidate:
            raise PlatformError("INVALID_CANDIDATE", "Historical strategy definition is fixed", 422)
        normalized = {"definition": "gtja191-first-batch"}
    else:
        normalized = _candidate(profile, kind, candidate)
    panel, metadata = checked_panel(profile)
    columns = set(metadata.schema.names)
    required = {"date", profile.get("label", "ret_1445_next_1115")}
    if profile_kind == "development":
        required.update(normalized["factors"])
        if kind == "strategy":
            required.update(("pool", "ticker", "tradable"))
    if required - columns:
        raise PlatformError("DEPENDENCY_MISSING", f"Missing panel fields {sorted(required - columns)}", 422)

    code_paths = sorted((ROOT / "src/factorlab").rglob("*.py"))
    code_refs = {path.relative_to(ROOT).as_posix(): file_hash(path) for path in code_paths}
    resource_paths = []
    if profile_kind == "historical":
        resource_paths = [HISTORICAL / name for name in ("run.py", "run_pi.py", "config.yaml")]
        resource_paths += [HISTORICAL / "result" / name for name in OUTPUTS]
        resource_paths.append(ROOT / "registry/field_pit.yaml")
    resource_refs = {path.relative_to(ROOT).as_posix(): file_hash(path) for path in resource_paths}
    if profile_kind == "historical":
        resource_refs["historical_ledger"] = digest(historical_ledger())

    data_snapshot = {"panel_sha256": profile["panel_sha256"], "rows": metadata.metadata.num_rows}
    semantic = {k: v for k, v in profile.items() if k not in ("panel", "timeout_seconds")}
    frozen = {"kind": kind, "profile": semantic, "candidate": normalized, "runtime": runtime(),
              "data_snapshot": data_snapshot, "code_sha256": digest(code_refs),
              "code_files": code_refs, "resources": resource_refs, "seed": 0,
              "metrics_version": "daily-v1"}
    return {**frozen, "panel_path": str(panel), "timeout_seconds": profile.get("timeout_seconds", 300),
            "fingerprint": digest(frozen)}


def _candidate(profile: dict, kind: str, candidate: dict) -> dict:
    options = {"factors"} if kind == "factor" else {"factors", "weights"}
    if not isinstance(candidate, dict) or candidate.keys() - options:
        raise PlatformError("INVALID_CANDIDATE", "Unsupported candidate fields", 422)
    requested = candidate.get("factors")
    if (not isinstance(requested, list) or not requested
            or not all(isinstance(name, str) for name in requested)
            or len(set(requested)) != len(requested)
            or set(requested) - set(profile["allowed_factors"])):
        raise PlatformError("INVALID_CANDIDATE", "Factors must be distinct registered columns", 422)
    factors = sorted(requested)
    if kind == "factor":
        return {"factors": factors}
    weights = candidate.get("weights", dict.fromkeys(factors, 1))
    if (not isinstance(weights, dict) or weights.keys() != set(factors)
            or not all(type(x) in (int, float) and math.isfinite(x) and abs(x) <= 1000
                       for x in weights.values()) or not any(weights.values())):
        raise PlatformError("INVALID_CANDIDATE", "Weights must cover the factors with finite values", 422)
    return {"factors": factors, "weights": {name: float(weights[name]) for name in factors}}


def run_evaluation(spec: dict, work: Path) -> dict:
    profile = {**spec["profile"], "panel": spec["panel_path"]}
    if profile["kind"] == "historical":
        daily, comparison, checks = replay_historical(profile, work)
        return _strategy_result(daily, profile, checks, comparison)
    panel_path, _ = checked_panel(profile)
    panel = load_panel(panel_path)
    if profile.get("start"):
        panel = panel.loc[panel["date"] >= pd.Timestamp(profile["start"])]
    if profile.get("end"):
        panel = panel.loc[panel["date"] <= pd.Timestamp(profile["end"])]
    if profile.get("pools"):
        panel = panel.loc[panel["pool"].isin(profile["pools"])]
    if panel.empty:
        raise ValueError("No observations in the frozen development sample")
    if spec["kind"] == "factor":
        return _factor_result(panel, profile, spec["candidate"]["factors"], work)
    return _development_strategy(panel, profile, spec["candidate"], work)


def _gate_summary(updates: dict) -> dict:
    gates = {number: {"status": "not_evaluated", "check": check}
             for number, check in POLICY_CHECKS.items()}
    for key, value in updates.items():
        gates[key].update(value)
    return gates


def _factor_result(panel: pd.DataFrame, profile: dict, factors: list[str], work: Path) -> dict:
    # Use the existing standalone evaluator and formulas on the already scoped data.
    scoped = work / ".scoped-panel.parquet"
    try:
        panel.to_parquet(scoped, index=False)
        args = ["--panel", str(scoped), "--label", profile["label"], "--out", str(work),
                "--min-names", str(profile.get("min_names", 30)),
                "--nq", str(profile.get("n_quantiles", 10)),
                "--nw-lag", str(profile.get("nw_lag", 20)), "--factors", *factors]
        if factor_report(args) != 0:
            raise ValueError("Factor diagnostics failed")
    finally:
        scoped.unlink(missing_ok=True)
    controls = profile.get("orth_controls", [])
    evidence = {}
    missing_controls = sorted(set(controls) - set(panel.columns))
    if missing_controls:
        evidence["4"] = {"status": "not_evaluated", "missing_fields": missing_controls}
    if controls and not missing_controls:
        grouped = "pool" in panel
        by = ("pool", "date") if grouped else ("date",)
        orth.retention_report(panel, factors, profile["label"], controls, by=by,
                              group_keys=("pool",) if grouped else None,
                              min_names=profile.get("min_names", 30),
                              nw_lag=profile.get("nw_lag", 20)).to_csv(work / "orth.csv", index=False)
        evidence["4"] = {"status": "inconclusive", "evidence": "orth.csv",
                         "reason": "Orthogonal retention only. Selection-adjusted checks pending."}
    gates = _gate_summary({
        "2": {"status": "pass"}, "3": {"status": "inconclusive", "evidence": "ic_summary.csv",
                                     "reason": "Diagnostics computed. Policy adjudication pending."},
        **evidence,
    })
    summary = pd.read_csv(work / "ic_summary.csv")
    diagnostics = [
        {"factor": str(row.factor), "pool": str(row.pool) if hasattr(row, "pool") else None,
         "rank_ic_mean": finite(row.mean_ic), "nw_t": finite(row.t_newey_west),
         "n_days": int(row.n_days)}
        for row in summary.itertuples(index=False)
    ]
    return {"metrics": {}, "factor_diagnostics": diagnostics, "gates": gates}


def _development_strategy(panel: pd.DataFrame, profile: dict, candidate: dict, work: Path) -> dict:
    factors = candidate["factors"]
    by = ("date", "pool")
    panel = panel.sort_values(["date", "pool", "ticker"], kind="stable")
    panel = panel.loc[panel["tradable"].fillna(False) & panel[factors].notna().all(axis=1)]
    candidates = select.zscore(panel, factors, by=by)
    candidates = candidates.dropna(subset=[f"{name}_z" for name in factors])
    scored = select.composite(candidates, candidate["weights"])
    picks = select.top_n(scored, n=profile["n_picks"], by=by)
    if picks.empty or picks[profile["label"]].isna().any():
        raise ValueError("Selected rows require complete labels and eligible names")
    max_pool_count = len(profile["pools"])
    weights = backtest.equal_weight(picks, by=by,
                                    budget=profile["max_exposure"] / max_pool_count,
                                    cap=profile["max_weight"])
    daily = backtest.backtest(weights, label=profile["label"], cost_one_way=profile["cost_one_way"])
    weights.to_csv(work / "picks.csv", index=False)
    daily.to_csv(work / "backtest.csv")
    stability.fragility_curve(daily["net"], ks=(0, 1, 3, 5)).to_csv(
        work / "fragility.csv", index=False)
    return _strategy_result(daily, profile, {}, None)


def _strategy_result(daily: pd.DataFrame, profile: dict, checks: dict,
                     comparison: dict | None) -> dict:
    net = daily["net"].dropna()
    stats = stability.perf(net)
    vol = net.std(ddof=1)
    sharpe = finite(net.mean() / vol * math.sqrt(252)) if vol > 0 else None
    unit = backtest.per_unit_metrics(daily)
    exposure = daily["exposure"]
    turnover = (exposure + exposure.shift(1).fillna(0.0)) / 2
    metrics = {
        "arithmetic_sharpe": {"value": sharpe, "definition_ref": "net-daily-mean-ddof1-252-rf0-v1"},
        "legacy_cagr_over_vol": {"value": finite(stats["sharpe"]), "definition_ref": "cagr-vol-v1"},
        "cagr": {"value": finite(stats["ann"]), "definition_ref": "compound-252-v1"},
        "max_drawdown": {"value": finite(stats["mdd"]), "definition_ref": "net-nav-drawdown-v1"},
        "gross_bp_per_unit_exposure": {"value": finite(unit["per_unit_daily"] * 10000),
                                        "definition_ref": "day-equal-gross-to-exposure-v1"},
        "mean_turnover_one_way": {"value": finite(turnover.mean()),
                                  "definition_ref": "full-turnover-proxy-exposure-both-sides-half-v1"},
        "mean_daily_cost": {"value": finite(unit["avg_cost"]),
                            "definition_ref": "one-way-times-current-plus-prior-exposure-v1"},
    }
    historical_checks = {}
    if comparison:
        historical_checks = {
            "3": {"status": "inconclusive", "evidence": "result/ic_summary.csv",
                  "reason": "Historical per-factor diagnostics are available"},
            "4": {"status": "inconclusive", "evidence": "result/orth.csv",
                  "reason": "Historical permutation uses a shared noise control"},
        }
    gates = _gate_summary({
        **historical_checks,
        "2": {"status": "pass"},
        "5": {"status": "inconclusive" if unit["passes"] else "fail",
              "evidence": "result/backtest.csv" if comparison else "backtest.csv",
              "breakeven_daily": unit["breakeven"], "reason": "Historical/unit-exposure check"},
        "6": {"status": "inconclusive", "checks": checks} if checks else
             {"status": "not_evaluated"},
    })
    for name, measurement in metrics.items():
        measurement["unit"] = "bp" if name == "gross_bp_per_unit_exposure" else "ratio"
    return {"metrics": metrics, "gates": gates, "comparison": comparison,
            "cost_one_way": profile.get("cost_one_way", 0.001)}


def worker_main(spec_file: str, work_path: str, parent: str) -> int:
    # Ensure a terminated writer cannot leave its evaluator executing against staging files.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != int(parent):
        return 125
    work = Path(work_path)
    spec = read_json(Path(spec_file))
    for path, expected in spec["code_files"].items():
        if file_hash(ROOT / path) != expected:
            raise ValueError(f"Frozen code changed before execution: {path}")
    for path, expected in spec["resources"].items():
        actual = digest(historical_ledger()) if path == "historical_ledger" else file_hash(ROOT / path)
        if actual != expected:
            raise ValueError(f"Frozen resource changed before execution: {path}")
    if runtime() != spec["runtime"]:
        raise ValueError("Frozen evaluator runtime changed before execution")
    result = run_evaluation(spec, work)
    checked_panel({**spec["profile"], "panel": spec["panel_path"]})
    write_json(work / "metrics.json", result)
    return 0


if __name__ == "__main__":
    sys.exit(worker_main(*sys.argv[1:]))
