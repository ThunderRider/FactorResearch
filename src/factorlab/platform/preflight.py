"""Inspect frozen panels and measure observed coverage of the pilot quote windows."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

from .common import PlatformError, file_hash, resolve_path

PRICE_FIELDS = ("open", "high", "low", "close", "volume")
EXECUTION_FIELDS = {
    "calendar": "authoritative trading calendar",
    "field_availability": "provider timestamps and PIT availability for decision fields",
    "listing_status": "listing history and risk-warning status",
    "suspensions": "intraday trading halts and suspensions",
    "limit_prices": "daily price limits and locked-limit status",
    "execution_prices": "unadjusted quotes or executable price feed",
    "cost_model": "dated buy/sell fees, taxes and slippage",
    "capital_model": "capital, lot size and participation limits",
}


def checked_panel(profile: dict, verify_hash: bool = True) -> tuple[Path, pq.ParquetFile]:
    path = resolve_path(profile["panel"])
    if not path.is_file():
        raise PlatformError("DATA_UNAVAILABLE", "Frozen panel is unavailable", 422)
    with path.open("rb") as stream:
        if stream.read(4) != b"PAR1":
            raise PlatformError("DATA_UNAVAILABLE", "Panel is not Parquet. Check Git LFS.", 422)
    expected = profile.get("panel_sha256")
    if verify_hash and (not expected or file_hash(path) != expected):
        raise PlatformError("DATA_UNAVAILABLE", "Frozen panel SHA-256 does not match", 422)
    return path, pq.ParquetFile(path)


def report_for(profile: dict) -> dict:
    report = {"scenario_version_id": profile["scenario_version_id"],
              "sample_plan_id": profile["sample_plan_id"], "blockers": [], "warnings": []}
    if profile["kind"] == "window_preflight":
        return {**report, **window_report(profile)}
    try:
        _, panel = checked_panel(profile)
    except PlatformError as exc:
        return {**report, "status": "blocked", "blockers": [exc.response()]}
    columns = set(panel.schema.names)
    required = {"date", profile.get("label", "ret_1445_next_1115"),
                *profile.get("allowed_factors", []), *profile.get("orth_controls", [])}
    if profile["kind"] == "historical":
        required.update(("pool", "ticker", "tradable", "gtja_001", "gtja_016",
                         "gtja_049", "gtja_057", "gtja_117"))
    missing = sorted(required - columns)
    if missing:
        report["blockers"].append({"code": "MISSING_PANEL_COLUMNS", "fields": missing})
    return {**report, "status": "blocked" if missing else "ready",
            "scope": "exposed_panel_research", "rows": panel.metadata.num_rows,
            "columns": len(columns), "panel_sha256": profile["panel_sha256"],
            "warnings": [{"code": "HISTORICAL_EXECUTION_PROXY",
                          "detail": "The saved label uses averaged 30-minute closes. "
                                    "The sample is exposed and the panel is already constructed."}]}


def _path(directory: Path, pool: str, field: str) -> Path:
    candidates = sorted(directory.glob(f"cn_{pool}_5m_post_{field}_*.parquet"))
    if len(candidates) != 1:
        raise PlatformError("DATA_UNAVAILABLE",
                            f"Expected one version of {pool} 5-minute {field}", 422)
    return candidates[0]


def _index_name(path: Path) -> str:
    pandas_metadata = pq.ParquetFile(path).schema_arrow.pandas_metadata
    indices = pandas_metadata.get("index_columns", []) if pandas_metadata else []
    if len(indices) != 1 or not isinstance(indices[0], str):
        raise PlatformError("DATA_UNAVAILABLE", "Expected a timestamp-indexed wide cache", 422)
    return indices[0]


def _minutes(value: str) -> pd.Timedelta:
    return pd.Timedelta(f"{value}:00")


def _bar_ends(window: list[str]) -> list[pd.Timedelta]:
    start, end = map(_minutes, window)
    step = pd.Timedelta(minutes=5)
    if start >= end or start % step or end % step or end >= pd.Timedelta(days=1):
        raise PlatformError("INVALID_SCENARIO", "Windows must align to full 5-minute bars")
    return list(pd.timedelta_range(start + step, end, freq=step))


def _window_index(path: Path, sessions: pd.DatetimeIndex, columns: list[str]) -> pd.DataFrame:
    index = _index_name(path)
    return pd.read_parquet(
        path, columns=columns,
        filters=[(index, ">=", sessions[0]), (index, "<", sessions[-1] + pd.Timedelta(days=1))],
    )


def window_report(profile: dict) -> dict:
    blockers = [{"code": "EXECUTION_FIELD_UNVERIFIED", "field": field, "detail": detail}
                for field, detail in EXECUTION_FIELDS.items()]
    output = {"status": "blocked", "scope": "observed_quotes_only", "blockers": blockers,
              "warnings": [{"code": "ADJUSTED_OHLCV", "detail": "Adjusted prices and volume "
                            "measure data coverage. They cannot confirm fills, limits or impact."}]}
    directory = resolve_path(profile["prices_dir"])
    universe = resolve_path(profile["universe"])
    pool = profile["pool"]
    try:
        paths = {name: _path(directory, pool, name) for name in PRICE_FIELDS}
        if not universe.is_file():
            raise PlatformError("DATA_UNAVAILABLE", "PIT universe snapshot is unavailable", 422)
        return {**output, **_measure(profile, paths, universe)}
    except PlatformError as exc:
        blockers.append(exc.response())
        return {**output, "scope": "data_unavailable"}


def _measure(profile: dict, paths: dict[str, Path], universe: Path) -> dict:
    close = paths["close"]
    index_name = _index_name(close)
    index = pd.DatetimeIndex(pq.read_table(close, columns=[index_name]).column(0).to_pandas())
    if index.tz is not None:
        raise PlatformError("DATA_UNAVAILABLE", "Expected local exchange timestamps", 422)
    if not index.is_monotonic_increasing or not index.is_unique:
        raise PlatformError("DATA_UNAVAILABLE", "Unordered or duplicate bar timestamps", 422)
    sessions = index.normalize().unique()
    sample_sessions = int(profile.get("sample_sessions", 20))
    if sample_sessions < 1 or len(sessions) <= sample_sessions:
        raise PlatformError("DATA_UNAVAILABLE", "Not enough sessions with a next observation", 422)
    sessions = sessions[-(sample_sessions + 1):]
    members = pd.read_parquet(
        universe, columns=["date", "order_book_id"],
        filters=[("pool", "==", profile["pool"]), ("date", ">=", sessions[0]),
                 ("date", "<=", sessions[-2])],
    ).drop_duplicates()
    available = set.intersection(*(set(pq.ParquetFile(path).schema.names) for path in paths.values()))
    columns = sorted(available.intersection(members["order_book_id"]))
    if not columns:
        raise PlatformError("DATA_UNAVAILABLE", "No matching quote and PIT universe columns", 422)
    quotes = _window_index(close, sessions, columns)
    volume = _window_index(paths["volume"], sessions, columns)
    decision = _minutes(profile["decision"])
    entry, exit_ = _bar_ends(profile["entry"]), _bar_ends(profile["exit"])
    if decision >= entry[0] - pd.Timedelta(minutes=5):
        raise PlatformError("INVALID_SCENARIO", "Decision must precede the entry window")
    by_date = members.groupby(pd.to_datetime(members["date"]))["order_book_id"]
    daily = []
    for day, next_day in zip(sessions[:-1], sessions[1:]):
        tickers = by_date.get_group(day).tolist() if day in by_date.groups else []
        observed = sorted(available.intersection(tickers))
        decision_ok = quotes.reindex([day + decision], columns=observed).gt(0).all()
        entry_times = [day + offset for offset in entry]
        exit_times = [next_day + offset for offset in exit_]
        entry_ok = _valid_window(quotes, volume, entry_times, observed)
        exit_ok = _valid_window(quotes, volume, exit_times, observed)
        daily.append({"date": str(day.date()), "next_observed_session": str(next_day.date()),
                      "n_members": len(tickers), "n_columns": len(observed),
                      "decision_quote": int(decision_ok.sum()), "entry_quotes": int(entry_ok.sum()),
                      "exit_quotes": int(exit_ok.sum()),
                      "all_checks": int((decision_ok & entry_ok & exit_ok).sum())})
    return {"timezone": profile["timezone"], "calendar_basis": "observed_quote_sessions",
            "entry_bar_end_minutes": [int(offset.total_seconds()) // 60 for offset in entry],
            "exit_bar_end_minutes": [int(offset.total_seconds()) // 60 for offset in exit_],
            "available_from": index[0].isoformat(), "available_to": index[-1].isoformat(),
            "sources": [{"file": path.name, "sha256": file_hash(path)}
                        for path in [*paths.values(), universe]],
            "daily_coverage": daily}


def _valid_window(quotes: pd.DataFrame, volume: pd.DataFrame,
                  times: list[pd.Timestamp], tickers: list[str]) -> pd.Series:
    return (quotes.reindex(times, columns=tickers).gt(0)
            & volume.reindex(times, columns=tickers).gt(0)).all()
