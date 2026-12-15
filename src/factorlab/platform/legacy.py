"""Replay the historical GTJA191 entry points with a private copy of the trial ledger."""

from __future__ import annotations

import csv
import runpy
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from factorlab.audit import trials

from .common import ROOT, file_hash
from .preflight import checked_panel

HISTORICAL = ROOT / "research/2026-11_gtja191_first_batch"
OUTPUTS = (
    "audit/dsr.csv", "audit/dsr_grid.csv", "audit/lookahead.txt", "audit/purge.csv",
    "backtest.csv", "bootstrap.csv", "by_year.csv", "coverage.csv", "fragility.csv",
    "ic_summary.csv", "long_short.csv", "orth.csv", "permutation.csv", "picks.csv",
)
HISTORICAL_N = 1089
ATOL = 1e-12
RTOL = 1e-9


def historical_ledger() -> list[dict]:
    ledger = ROOT / "registry/trials_log.csv"
    with ledger.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(line for line in stream if not line.startswith("#")))
    prefix = []
    total = 0
    for row in rows:
        prefix.append(row)
        total += int(row["n_trials"] or 0)
        if (total == HISTORICAL_N and row["run_id"] == "20261126-gtja191-first-batch"
                and row["metric"] == "stage:audit"):
            return prefix
    raise ValueError("Historical ledger checkpoint N=1089 is missing")


def _run_historical(panel: Path, work: Path) -> None:
    cfg = yaml.safe_load((HISTORICAL / "config.yaml").read_text(encoding="utf-8"))
    cfg["data"]["panel"] = str(panel)
    (work / "config.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    (work / "result").mkdir()
    ledger_dir = work / "registry"
    ledger_dir.mkdir()
    ledger = ledger_dir / "trials_log.csv"
    with ledger.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=trials.COLS)
        writer.writeheader()
        writer.writerows(historical_ledger())

    entry = runpy.run_path(str(HISTORICAL / "run.py"))["main"]
    entry.__globals__.update(HERE=work, RESULT=work / "result")

    # These globals live only in the evaluator child process.
    original_log_trial = trials.log_trial
    trials.REPO_ROOT = work
    trials.load_trials = lambda: pd.read_csv(ledger)
    trials.log_trial = lambda **fields: original_log_trial(**{**fields, "n_trials": 0})
    if entry(["--stage", "all"]) != 0:
        raise RuntimeError("GTJA191 historical stages failed")
    permutation = runpy.run_path(str(HISTORICAL / "run_pi.py"))["main"]
    permutation.__globals__["HERE"] = work
    permutation()


def compare_outputs(actual_root: Path) -> list[dict]:
    comparisons = []
    for name in OUTPUTS:
        baseline, actual = HISTORICAL / "result" / name, actual_root / name
        record = {"artifact": name, "status": "missing"}
        if actual.is_file() and baseline.is_file():
            record.update(baseline_sha256=file_hash(baseline), replay_sha256=file_hash(actual))
            if record["baseline_sha256"] == record["replay_sha256"]:
                record["status"] = "exact"
            elif baseline.suffix == ".txt":
                same = baseline.read_text(encoding="utf-8") == actual.read_text(encoding="utf-8")
                record["status"] = "normalized_text" if same else "different"
            else:
                record.update(_compare_csv(baseline, actual))
        comparisons.append(record)
    return comparisons


def _compare_csv(expected_path: Path, actual_path: Path) -> dict:
    expected, actual = (pd.read_csv(path, float_precision="round_trip")
                        for path in (expected_path, actual_path))
    if expected.shape != actual.shape or list(expected) != list(actual):
        return {"status": "different", "reason": "CSV columns or row count changed"}
    different = []
    for key in expected:
        left, right = expected[key], actual[key]
        if pd.api.types.is_float_dtype(left) and pd.api.types.is_numeric_dtype(right):
            same = np.allclose(left, right, rtol=RTOL, atol=ATOL, equal_nan=True)
        else:
            same = left.equals(right)
        if not same:
            different.append(key)
    return {"status": "different" if different else "within_tolerance",
            "rows": len(expected), "different_columns": different}


def replay_historical(profile: dict, work: Path) -> tuple[pd.DataFrame, dict, dict]:
    panel, _ = checked_panel(profile)
    _run_historical(panel, work)
    result = work / "result"
    comparison = compare_outputs(result)
    pd.DataFrame(comparison).to_csv(work / "comparison.csv", index=False)
    matched = sum(row["status"] in ("exact", "normalized_text", "within_tolerance") for row in comparison)
    summary = {"expected": len(comparison), "matched": matched, "all_match": matched == len(comparison),
               "atol": ATOL, "rtol": RTOL, "historical_n": HISTORICAL_N,
               "historical_sigma_sr_annual": 0.25, "read_scope": "stored_panel"}
    return pd.read_csv(result / "backtest.csv"), summary, {
        "dsr": {"status": "inconclusive", "evidence": "result/audit/dsr.csv",
                "reason": "Historical sigma(SR) is a default assumption"},
        "pbo": {"status": "not_evaluated", "reason": "Disabled in historical evaluation"},
        "truncation_recompute": {"status": "not_evaluated",
                                 "reason": "Historical replay starts from a stored panel"},
        "field_declarations": {"status": "inconclusive", "evidence": "result/audit/lookahead.txt",
                               "reason": "Field declarations alone do not establish PIT"},
    }
