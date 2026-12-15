#!/usr/bin/env python3
"""平台 24 条「V8 + 0.25×残差信号」对齐与 wpqc 规则回测。

阶段：
    python run.py --stage panel       # 建 2023-06 起的 warmup 面板（全股票）
    python run.py --stage signals     # 平台公式 -> 21 信号 -> 残差 -> 24 组合得分 + IC
    python run.py --stage portfolio   # wpqc 规则组合层（2+4 / 档位 / 双边成本 / 换手）
    python run.py --stage align       # 对平台 214 天窗口、对 FR v9 旧结论、判据表

口径来源：D:\\Data\\README.md（平台）、STRATEGY08/09（wpqc）、2026-12-15 v9 结论（FR）。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import warnings

import yaml

warnings.filterwarnings("ignore", category=FutureWarning)

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src" / "factorlab").is_dir())
sys.path.insert(0, str(REPO / "src"))

from factorlab import labels as L  # noqa: E402
from factorlab.eval.ic import bootstrap_mean_ci, newey_west_t  # noqa: E402
from factorlab.features import price_volume as pv  # noqa: E402

RES = HERE / "result"
CFG = yaml.safe_load((HERE / "config.yaml").read_text(encoding="utf-8"))

G_FIELDS = ["g152", "g168", "g094", "g110", "g145", "g093", "g096", "g111"]
PANEL_FIELDS = ["vol_ratio", "ret_20d", "amihud_lag", "amt20_lag", "vol_20d",
                "log_amt20", "log_mktcap", "gtja_049", "gtja_015"]
ALL_FIELDS = PANEL_FIELDS + G_FIELDS

LABEL_W = CFG["labels"]["wpqc"]        # ret_1445_next_1115
LABEL_P = CFG["labels"]["platform"]    # ret_1445_next_1330
LABELS = [LABEL_W, LABEL_P]

SIG_DIR = {
    "aq_r10_1": 1.0, "aq_r10_3": 1.0, "aq_r11_4": 1.0, "aq_r11_5": -1.0,
    "aq_r14_2": -1.0, "aq_r1_2": -1.0, "aq_r1_3": 1.0, "aq_r1_4": 1.0,
    "aq_r1_5": -1.0, "aq_r2_5": -1.0, "aq_r3_2": -1.0, "aq_r5_1": 1.0,
    "aq_r5_2": -1.0, "aq_r5_3": 1.0, "aq_r5_4": 1.0, "aq_r6_2": -1.0,
    "aq_r7_3": 1.0, "aq_r7_5": -1.0, "aq_r8_3": 1.0, "aq_r8_5": -1.0,
    "aq_r9_2": -1.0,
}

NEEDS = {
    "amihud_lag": ["d5", "m5"],
    "amt20_lag": ["s5", "d5"],
    "vol_ratio": ["m5"],
    "ret_20d": ["d1"],
    "vol_20d": ["s5"],
    "log_mktcap": ["m5"],
    "gtja_049": ["m5", "d5"],
    "gtja_015": ["m5"],
    "g168": ["m5"],
    "g093": ["d5", "m5"],
    "g096": ["d5", "m5"],
    "g110": ["s5", "m5"],
    "g111": ["s5"],
    "g145": ["s5"],
    "g152": ["d5", "m5", "s5"],
    "g094": ["s5"],
}

WINDOWS = {
    "full": tuple(pd.Timestamp(x) for x in CFG["sample"]["full"]),
    "old": tuple(pd.Timestamp(x) for x in CFG["sample"]["old"]),
    "platform": tuple(pd.Timestamp(x) for x in CFG["sample"]["platform"]),
}


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def resolve_path(p: str) -> Path:
    """把 WSL 绝对路径映射到 Windows 侧（如从 Windows 运行）。"""
    p = str(p)
    if p.startswith("/home/"):
        if sys.platform.startswith("win"):
            return Path(r"\\wsl.localhost\Ubuntu" + p.replace("/", "\\"))
        return Path(p)
    q = Path(p)
    return q if q.is_absolute() else (REPO / q)


# ============================================================================
# 阶段 1：warmup 面板（全股票，2023-06-01 起）
# ============================================================================
def _read_30m(field: str, data_dir: Path, start: str) -> pd.DataFrame:
    df = pd.read_parquet(data_dir / f"cn_stock_30m_post_{field}_20200101_20261214.parquet")
    df.index = pd.to_datetime(df.index)
    df = df[df.index >= pd.Timestamp(start)]
    df.index.name = "datetime"
    return df


def _read_daily(field: str, data_dir: Path, start: str) -> pd.DataFrame:
    df = pd.read_parquet(data_dir / f"cn_stock_{field}_20200101_20261214.parquet")
    df.index = pd.to_datetime(df.index)
    df = df[df.index >= pd.Timestamp(start)]
    df.index.name = "date"
    return df


def _at_time(wide: pd.DataFrame, tod: str) -> pd.DataFrame:
    t = pd.Timestamp(tod).time()
    out = wide[wide.index.time == t].copy()
    out.index = out.index.normalize()
    out.index.name = "date"
    return out


def _agg(wide: pd.DataFrame, how: str) -> pd.DataFrame:
    out = wide.groupby(wide.index.normalize()).agg(how)
    out.index.name = "date"
    return out


def _rank_pct_cross(df: pd.DataFrame) -> pd.DataFrame:
    return df.rank(axis=1, pct=True)


def _rolling_corr(a: pd.DataFrame, b: pd.DataFrame, window: int) -> pd.DataFrame:
    cov = a.rolling(window, min_periods=window).cov(b)
    sa = a.rolling(window, min_periods=window).std(ddof=0)
    sb = b.rolling(window, min_periods=window).std(ddof=0)
    return cov / (sa * sb).replace(0.0, np.nan)


def _roll(arr: pd.DataFrame, n: int) -> pd.DataFrame:
    return arr.rolling(n, min_periods=n)


def _gtja_049(high: pd.DataFrame, low: pd.DataFrame) -> pd.DataFrame:
    prev_high = high.shift(1)
    prev_low = low.shift(1)
    cond_up = (high + low) > (prev_high + prev_low)
    cond_dn = (high + low) < (prev_high + prev_low)
    mag = np.maximum((high - prev_high).abs(), (low - prev_low).abs())
    down = mag.where(cond_dn, np.nan).rolling(12, min_periods=1).sum()
    up = mag.where(cond_up, np.nan).rolling(12, min_periods=1).sum()
    return down / (down + up).replace(0.0, np.nan)


def _gtja_015(open_: pd.DataFrame, close: pd.DataFrame) -> pd.DataFrame:
    return open_ / close.shift(1) - 1.0


def _align(common_dates, common_cols, frames: dict) -> dict:
    out = {}
    for name, df in frames.items():
        df = df.reindex(index=common_dates, columns=common_cols)
        df.index.name = "date"
        df.columns.name = "ticker"
        out[name] = df
    return out


def _stack_named(df: pd.DataFrame, name: str) -> pd.Series:
    s = df.stack(dropna=False).rename(name)
    s.index = s.index.set_names(["date", "ticker"])
    return s


def stage_panel() -> None:
    t0 = time.time()
    DATA = resolve_path("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq")
    OUT = RES / "panel_warmup.parquet"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    START, END, EVAL_START = "2022-06-01", "2026-12-14", "2023-06-01"

    log("read 30m open/close/volume ...")
    close30 = _read_30m("close", DATA, START)
    open30 = _read_30m("open", DATA, START)
    volume30 = _read_30m("volume", DATA, START)
    log(f"  30m shape {close30.shape}")
    log("read daily amount / mktcap ...")
    daily_amount = _read_daily("total_turnover", DATA, START)
    daily_mktcap = _read_daily("market_cap", DATA, START)

    log("aggregate daily ...")
    daily_open = _at_time(open30, "10:00:00")
    daily_close = _at_time(close30, "15:00:00")
    daily_high = _agg(_read_30m("high", DATA, START), "max")
    daily_low = _agg(_read_30m("low", DATA, START), "min")
    daily_volume = _agg(volume30, "sum")

    snap_fields = {
        "c1100": _at_time(close30, "11:00:00"),
        "c1130": _at_time(close30, "11:30:00"),
        "c1330": _at_time(close30, "13:30:00"),
        "c1430": _at_time(close30, "14:30:00"),
        "c1500": _at_time(close30, "15:00:00"),
        "o1000": _at_time(open30, "10:00:00"),
        "v1430": _at_time(volume30, "14:30:00"),
    }

    common_dates = daily_open.index.intersection(daily_close.index).intersection(daily_high.index)
    common_dates = common_dates.intersection(daily_low.index).intersection(daily_volume.index)
    common_dates = common_dates.intersection(daily_amount.index).intersection(daily_mktcap.index)
    common_dates = common_dates.intersection(snap_fields["c1430"].index)
    common_dates = common_dates[(common_dates >= pd.Timestamp(START)) &
                                (common_dates <= pd.Timestamp(END))]

    common_cols = daily_open.columns.intersection(daily_close.columns)
    for df in (daily_high, daily_low, daily_volume, daily_amount, daily_mktcap):
        common_cols = common_cols.intersection(df.columns)
    log(f"aligned daily universe: {len(common_dates)} dates x {len(common_cols)} tickers")
    del close30, open30, volume30

    d = _align(common_dates, common_cols, {
        "open": daily_open, "close": daily_close, "high": daily_high,
        "low": daily_low, "volume": daily_volume, "amount": daily_amount,
        "mktcap": daily_mktcap,
    })
    vwap = d["amount"] / d["volume"].replace(0.0, np.nan)
    daily_ret = d["close"].pct_change(fill_method=None)

    log("compute GTJA first-batch factors ...")
    gtja = {
        "gtja_001": _gtja_001(d["open"], d["close"], d["volume"]).shift(1),
        "gtja_016": _gtja_016(d["volume"], vwap).shift(1),
        "gtja_049": _gtja_049(d["high"], d["low"]).shift(1),
        "gtja_057": _gtja_057(d["close"], d["high"], d["low"]).shift(1),
        "gtja_117": _gtja_117(d["close"], d["high"], d["low"], d["volume"]).shift(1),
        "gtja_015": _gtja_015(d["open"], d["close"]),
    }

    log("compute labels / PIT controls ...")
    labels = L.build_all(snap_fields)
    vol_ratio = pv.vol_ratio(snap_fields["v1430"])
    ret_20d = pv.ret_nd(snap_fields["c1430"], 20)
    amihud_lag = pv.amihud(daily_ret, d["amount"], lag=1)
    amt20_lag = pv.amt20_lag(d["amount"], lag=1)
    vol_20d = pv.vol_20d(daily_ret, lag=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        log_amt20 = np.log(amt20_lag.replace(0.0, np.nan))
        log_mktcap = np.log(d["mktcap"].shift(1).replace(0.0, np.nan))

    gap = snap_fields["o1000"] / snap_fields["c1500"].shift(1) - 1.0
    intraday = snap_fields["c1430"] / snap_fields["o1000"] - 1.0
    day_ret = (1.0 + gap) * (1.0 + intraday) - 1.0
    tradable = ((day_ret.abs() < 0.095)
                & (snap_fields["v1430"] > 0)
                & (amt20_lag > 5.0e7)).fillna(False)

    series = {
        **gtja,
        "vol_ratio": vol_ratio, "ret_20d": ret_20d, "amihud_lag": amihud_lag,
        "amt20_lag": amt20_lag, "vol_20d": vol_20d, "log_amt20": log_amt20,
        "log_mktcap": log_mktcap,
        **labels,
        "tradable": tradable,
    }

    log("stack & write ...")
    eval_dates = common_dates[common_dates >= pd.Timestamp(EVAL_START)]
    parts = []
    for name, df in series.items():
        df = df.reindex(index=eval_dates, columns=common_cols)
        parts.append(_stack_named(df, name))
    panel = pd.concat(parts, axis=1).reset_index()
    panel["date"] = pd.to_datetime(panel["date"])
    keep_cols = [c for c in panel.columns if c != "tradable"]
    panel = panel[panel[keep_cols].notna().any(axis=1)].reset_index(drop=True)
    panel = panel.sort_values(["date", "ticker"]).reset_index(drop=True)
    log(f"panel {panel.shape}: {panel['date'].min().date()} ~ {panel['date'].max().date()}")
    panel.to_parquet(OUT, index=False, compression="zstd")
    log(f"wrote {OUT}  ({time.time() - t0:.0f}s)")


def _gtja_001(open_: pd.DataFrame, close: pd.DataFrame, volume: pd.DataFrame) -> pd.DataFrame:
    data1 = _rank_pct_cross(volume.diff(1))
    data2 = _rank_pct_cross((close - open_) / open_)
    return -_rolling_corr(data1, data2, 6)


def _gtja_016(volume: pd.DataFrame, vwap: pd.DataFrame) -> pd.DataFrame:
    temp1 = _rank_pct_cross(volume)
    temp2 = _rank_pct_cross(vwap)
    corr = _rolling_corr(temp1, temp2, 5)
    return -corr.rolling(5, min_periods=5).max()


def _ts_rank(series: pd.DataFrame, window: int) -> pd.DataFrame:
    return series.rolling(window, min_periods=max(3, window // 2)).rank(pct=True)


def _gtja_057(close: pd.DataFrame, high: pd.DataFrame, low: pd.DataFrame) -> pd.DataFrame:
    hi = high.rolling(9, min_periods=9).max()
    lo = low.rolling(9, min_periods=9).min()
    pos = (close - lo) / (hi - lo).replace(0.0, np.nan)
    return pos.ewm(alpha=1.0 / 3.0, adjust=False).mean()


def _gtja_117(close: pd.DataFrame, high: pd.DataFrame, low: pd.DataFrame,
              volume: pd.DataFrame) -> pd.DataFrame:
    x1 = 1.0 - _ts_rank(close + high - low, 16)
    x2 = _ts_rank(volume, 32)
    ret = close / close.shift(1) - 1.0
    x3 = 1.0 - _ts_rank(ret, 32)
    return x1 * x2 * x3


# ============================================================================
# 信号构造
# ============================================================================
def _ts_z(x: pd.DataFrame, tradable: pd.DataFrame, window: int, minp: int,
          clip: float) -> pd.DataFrame:
    xm = x.where(tradable)
    prev = xm.shift(1)
    mu = prev.rolling(window, min_periods=minp).mean()
    sd = prev.rolling(window, min_periods=minp).std(ddof=1).replace(0.0, np.nan)
    return ((xm - mu) / sd).clip(-clip, clip).astype("float32")


def _xsec_z(arr: np.ndarray, pool: np.ndarray, tradable: np.ndarray, clip: float) -> np.ndarray:
    """按 (pool, date) 截面 Z；只用 pool∩tradable∩finite。"""
    out = np.full(arr.shape, np.nan, dtype="float32")
    for code in (1, 2):
        for i in range(arr.shape[0]):
            pi = pool[i]
            m = (pi == code) & tradable[i] & np.isfinite(arr[i])
            n = int(m.sum())
            if n < 2:
                continue
            v = arr[i, m]
            mu = float(v.mean())
            sd = float(v.std(ddof=1))
            if not np.isfinite(sd) or sd <= 0:
                continue
            out[i, m] = np.clip((v - mu) / sd, -clip, clip).astype("float32")
    return out


def _residualize(y: np.ndarray, controls: list[np.ndarray], pool: np.ndarray,
                 tradable: np.ndarray, min_names: int, clip: float) -> np.ndarray:
    """按 (pool, date) 对 controls 做含截距回归；残差 ÷ 总体std，截尾 ±clip；不足/缺失 -> 0。"""
    out = np.zeros(y.shape, dtype="float32")
    c0, c1, c2 = controls
    for i in range(y.shape[0]):
        pi = pool[i]
        ti = tradable[i]
        yi = y[i]
        for code in (1, 2):
            base = (pi == code) & ti
            if base.sum() < min_names:
                continue
            ok = base & np.isfinite(yi) & np.isfinite(c0[i]) & np.isfinite(c1[i]) & np.isfinite(c2[i])
            n = int(ok.sum())
            if n < min_names:
                continue
            X = np.column_stack([
                np.ones(n, dtype=np.float64),
                c0[i][ok].astype(np.float64),
                c1[i][ok].astype(np.float64),
                c2[i][ok].astype(np.float64),
            ])
            yv = yi[ok].astype(np.float64)
            beta, *_ = np.linalg.lstsq(X, yv, rcond=None)
            res = yv - X @ beta
            sd = float(res.std(ddof=0))
            if not np.isfinite(sd) or sd <= 0:
                continue
            out[i, ok] = np.clip(res / sd, -clip, clip).astype("float32")
    return out


def _build_raw(O: dict[str, dict[str, np.ndarray]]) -> dict[str, np.ndarray]:
    S = {}
    S["aq_r10_1"] = O["amihud_lag"]["d5"] * (O["amt20_lag"]["s5"] + O["g168"]["m5"])
    S["aq_r10_3"] = (O["amihud_lag"]["d5"] * O["amt20_lag"]["s5"]) - (
        O["gtja_049"]["m5"] + (O["vol_20d"]["s5"] - O["g093"]["d5"]))
    S["aq_r11_4"] = O["g152"]["d5"] * O["g145"]["s5"]
    S["aq_r11_5"] = O["g096"]["d5"] * O["g152"]["s5"]
    S["aq_r14_2"] = O["ret_20d"]["d1"] * (
        O["vol_ratio"]["m5"] - (O["gtja_015"]["m5"] + O["amihud_lag"]["m5"]))
    S["aq_r1_2"] = O["ret_20d"]["d1"] * O["vol_ratio"]["m5"]
    S["aq_r1_3"] = O["amt20_lag"]["s5"] - O["g093"]["m5"]
    S["aq_r1_4"] = O["g152"]["m5"] - O["g094"]["s5"]
    S["aq_r1_5"] = O["log_mktcap"]["m5"] - O["g096"]["d5"]
    S["aq_r2_5"] = O["log_mktcap"]["m5"] - (O["g096"]["m5"] * O["amihud_lag"]["m5"])
    S["aq_r3_2"] = (O["ret_20d"]["d1"] * O["vol_ratio"]["m5"]) * O["gtja_049"]["m5"]
    S["aq_r5_1"] = O["amihud_lag"]["d5"] * (O["amt20_lag"]["s5"] - O["vol_ratio"]["m5"])
    S["aq_r5_2"] = O["ret_20d"]["d1"] * (O["vol_ratio"]["m5"] - O["amihud_lag"]["m5"])
    S["aq_r5_3"] = O["amt20_lag"]["s5"] - (O["g093"]["d5"] * O["gtja_049"]["m5"])
    S["aq_r5_4"] = O["g152"]["m5"] - (O["g094"]["s5"] * O["vol_ratio"]["m5"])
    S["aq_r6_2"] = O["ret_20d"]["d1"] * (
        O["vol_ratio"]["m5"] - (O["amihud_lag"]["m5"] + O["vol_20d"]["s5"]))
    S["aq_r7_3"] = O["amt20_lag"]["d5"] * O["g110"]["s5"]
    S["aq_r7_5"] = O["g096"]["d5"] * O["g110"]["s5"]
    S["aq_r8_3"] = O["gtja_049"]["d5"] * O["g111"]["s5"]
    S["aq_r8_5"] = O["log_mktcap"]["m5"] - (
        (O["g096"]["m5"] + O["g110"]["m5"]) * (O["amihud_lag"]["m5"] + O["vol_20d"]["s5"]))
    S["aq_r9_2"] = O["ret_20d"]["d1"] * (
        O["vol_ratio"]["m5"] - (O["amihud_lag"]["m5"] * O["g168"]["m5"]))
    return {k: (v * SIG_DIR[k]).astype("float32") for k, v in S.items()}


def _pivot_field(pan: pd.DataFrame, dates, tickers, field: str) -> pd.DataFrame:
    return (pan.pivot(index="date", columns="ticker", values=field)
               .reindex(index=dates, columns=tickers))


def _row_ic(a: np.ndarray, lab: np.ndarray, mask: np.ndarray, dates_idx: np.ndarray,
            cols: np.ndarray, min_names: int = 30) -> pd.Series:
    ai = a[np.ix_(dates_idx, cols)]
    li = lab[np.ix_(dates_idx, cols)]
    mi = mask[np.ix_(dates_idx, cols)]
    valid = mi & np.isfinite(ai) & np.isfinite(li)
    n = valid.sum(axis=1)
    a2 = np.where(valid, ai, np.nan)
    l2 = np.where(valid, li, np.nan)
    ra = pd.DataFrame(a2).rank(axis=1).to_numpy(dtype="float64")
    rb = pd.DataFrame(l2).rank(axis=1).to_numpy(dtype="float64")
    nn = n.astype("float64")
    with np.errstate(divide="ignore", invalid="ignore"):
        ma = np.nansum(ra, axis=1) / nn
        mb = np.nansum(rb, axis=1) / nn
        cov = np.nansum(ra * rb, axis=1) / nn - ma * mb
        va = np.nansum(ra * ra, axis=1) / nn - ma * ma
        vb = np.nansum(rb * rb, axis=1) / nn - mb * mb
        ic = cov / np.sqrt(va * vb)
    ic = np.where(n >= min_names, ic, np.nan)
    return pd.Series(ic)


def stage_signals() -> None:
    t0 = time.time()
    RES.mkdir(parents=True, exist_ok=True)
    log("loading warmup panel ...")
    pan = pd.read_parquet(resolve_path(CFG["data"]["panel_warmup"]),
                          columns=["date", "ticker", "tradable"] + PANEL_FIELDS + LABELS)
    pan["date"] = pd.to_datetime(pan["date"])
    log(f"  panel {pan.shape}")
    extra = pd.read_parquet(resolve_path(CFG["data"]["extra"]),
                            columns=["date", "ticker"] + G_FIELDS)
    extra["date"] = pd.to_datetime(extra["date"])
    extra = extra[extra["date"] >= pan["date"].min()]
    pan = pan.merge(extra, on=["date", "ticker"], how="left")
    del extra
    dates = pd.DatetimeIndex(sorted(pan["date"].unique()))
    tickers = pd.Index(sorted(pan["ticker"].unique()))
    log(f"  {len(dates)} dates x {len(tickers)} tickers")

    log("pivot wide ...")
    W = {f: _pivot_field(pan, dates, tickers, f).astype("float32") for f in ALL_FIELDS}
    tradable = _pivot_field(pan, dates, tickers, "tradable").fillna(False).astype(bool)
    lab_wide = {lb: _pivot_field(pan, dates, tickers, lb).astype("float32") for lb in LABELS}
    del pan

    pool = _load_pool(dates, tickers)
    pool_arr = pool.to_numpy(dtype="int8")
    tradable_arr = tradable.to_numpy(dtype=bool)
    lab_arr = {k: v.to_numpy(dtype="float32") for k, v in lab_wide.items()}

    log("time-series Z (20 prior obs, clip ±8) ...")
    z = {}
    for f in ALL_FIELDS:
        z[f] = _ts_z(W[f], tradable, CFG["signal"]["ts_z_window"],
                     CFG["signal"]["ts_z_min_periods"], CFG["signal"]["ts_z_clip"])
    log_amt20_arr = W["log_amt20"].to_numpy(dtype="float32")
    vol_20d_arr = W["vol_20d"].to_numpy(dtype="float32")
    raw_v8 = {f: W[f].to_numpy(dtype="float32", na_value=np.nan)
              for f in ("vol_ratio", "amihud_lag", "ret_20d")}
    del W

    log("V8 components cross-section Z (raw fields!) ...")
    zv = _xsec_z(raw_v8["vol_ratio"], pool_arr, tradable_arr, CFG["signal"]["v8_component_clip"])
    za = _xsec_z(raw_v8["amihud_lag"], pool_arr, tradable_arr, CFG["signal"]["v8_component_clip"])
    zr = _xsec_z(raw_v8["ret_20d"], pool_arr, tradable_arr, CFG["signal"]["v8_component_clip"])
    del raw_v8
    v8_raw = (-zv + za - zr).astype("float32")
    v8_z = _xsec_z(v8_raw, pool_arr, tradable_arr, CFG["signal"]["v8_component_clip"])

    log("time-series ops ...")
    O = {}
    win = int(CFG["signal"]["op_window"])
    minp = int(CFG["signal"]["op_min_periods"])
    for f, needs in NEEDS.items():
        zf = z[f]
        d = {}
        if "d1" in needs:
            d["d1"] = zf.diff(1).to_numpy(dtype="float32", na_value=np.nan)
        if "d5" in needs:
            d["d5"] = zf.diff(5).to_numpy(dtype="float32", na_value=np.nan)
        if "m5" in needs:
            d["m5"] = zf.rolling(win, min_periods=minp).mean().to_numpy(dtype="float32", na_value=np.nan)
        if "s5" in needs:
            d["s5"] = zf.rolling(win, min_periods=minp).std(ddof=1).to_numpy(dtype="float32", na_value=np.nan)
        O[f] = d
    del z

    log("build 21 raw signals ...")
    RAWS = _build_raw(O)
    del O

    log("residualize (per pool/date, <30 -> 0, pop std, clip ±3) ...")
    controls = [v8_raw, log_amt20_arr, vol_20d_arr]
    RESID = {s: _residualize(RAWS[s], controls, pool_arr, tradable_arr,
                             int(CFG["signal"]["residual_min_names"]),
                             float(CFG["signal"]["residual_clip"]))
             for s in RAWS}

    log("compose 24 scores ...")
    w = float(CFG["signal"]["residual_weight"])
    SCORES = {"v8": v8_z}
    for exp, sigs in CFG["experiments"].items():
        if len(sigs) == 1:
            SCORES[exp] = (v8_z + w * RESID[sigs[0]]).astype("float32")
        else:
            SCORES[exp] = (v8_z + w * 0.5 * (RESID[sigs[0]] + RESID[sigs[1]])).astype("float32")
    log(f"  scores: {len(SCORES)}")

    # ---- save scores (pool rows, eval dates) ----
    log("save scores.parquet ...")
    full_start, full_end = WINDOWS["full"]
    date_ok = (dates >= full_start) & (dates <= full_end)
    row_mask = (pool_arr > 0) & np.asarray(date_ok)[:, None]
    ii, jj = np.where(row_mask)
    out = pd.DataFrame({
        "date": dates.to_numpy()[ii],
        "ticker": tickers.to_numpy()[jj],
        "pool": np.where(pool_arr[ii, jj] == 1, "mac", "min"),
        "tradable": tradable_arr[ii, jj],
        LABEL_W: lab_arr[LABEL_W][ii, jj],
        LABEL_P: lab_arr[LABEL_P][ii, jj],
    })
    for name, arr in SCORES.items():
        out[name] = arr[ii, jj]
    out.to_parquet(RES / "scores.parquet", index=False, compression="zstd")
    log(f"  wrote scores.parquet {out.shape}")
    del out, ii, jj

    # ---- IC ----
    log("IC (min & mac; labels 1115/1330; windows full/old/platform) ...")
    eval_rows = np.where((dates >= pd.Timestamp(CFG["sample"]["full"][0])) &
                         (dates <= pd.Timestamp(CFG["sample"]["full"][1])))[0]
    cols_by_pool = {}
    for code in (1, 2):
        any_pool = (pool_arr[eval_rows] == code).any(axis=0)
        cols_by_pool[code] = np.where(any_pool)[0]

    recs = []
    def add_factor(kind: str, name: str, arr: np.ndarray, extra_mask=None) -> None:
        for code, pool_name in ((1, "mac"), (2, "min")):
            base = (pool_arr == code) & tradable_arr
            if extra_mask is not None:
                base = base & extra_mask
            cols = cols_by_pool[code]
            for lname in LABELS:
                s = _row_ic(arr, lab_arr[lname], base, eval_rows, cols)
                s.index = dates[eval_rows]
                for wname, (ws, we) in WINDOWS.items():
                    x = s.loc[ws:we].dropna()
                    if len(x) == 0:
                        continue
                    recs.append({
                        "kind": kind, "factor": name, "pool": pool_name, "label": lname,
                        "window": wname, "n_days": len(x),
                        "mean_ic": round(float(x.mean()), 5),
                        "t_nw": round(float(newey_west_t(x, 20)), 2),
                        "pos_ratio": round(float((x > 0).mean()), 3),
                    })
    ctrl_ok = np.isfinite(v8_raw) & np.isfinite(log_amt20_arr) & np.isfinite(vol_20d_arr)
    for s in RAWS:
        add_factor("raw", s, RAWS[s])
    for s in RAWS:
        add_factor("resid", s, RESID[s], extra_mask=np.isfinite(RAWS[s]) & ctrl_ok)
    for s, arr in SCORES.items():
        add_factor("score", s, arr)
    ic = pd.DataFrame(recs)
    ic.to_csv(RES / "ic_summary.csv", index=False)
    log(f"  wrote ic_summary.csv {ic.shape}  ({time.time() - t0:.0f}s)")
    # console highlights
    show = ic[(ic["window"] == "full") & (ic["pool"] == "min") & (ic["label"] == LABEL_P)]
    print(show[show["kind"].isin(["score", "raw"])].sort_values("mean_ic", ascending=False).head(15).to_string(index=False))


def _load_pool(dates: pd.DatetimeIndex, tickers: pd.Index) -> pd.DataFrame:
    uni = pd.read_parquet(resolve_path(CFG["data"]["universe"]),
                          columns=["date", "order_book_id", "pool"])
    uni["date"] = pd.to_datetime(uni["date"])
    uni = uni[(uni["date"] >= dates.min()) & (uni["date"] <= dates.max())]
    uni = uni.rename(columns={"order_book_id": "ticker"})
    uni = uni.drop_duplicates(["date", "ticker"])
    uni["p"] = uni["pool"].map({"mac": 1, "min": 2}).astype("int8")
    w = (uni.pivot(index="date", columns="ticker", values="p")
            .reindex(index=dates, columns=tickers).fillna(0).astype("int8"))
    return w


# ============================================================================
# 组合层
# ============================================================================
def _tier_series() -> pd.Series:
    v = pd.read_parquet(resolve_path(CFG["data"]["index_volume"]))[CFG["portfolio"]["tier"]["index"]]
    v.index = pd.to_datetime(v.index)
    n = int(CFG["portfolio"]["tier"]["window"])
    xb = np.arange(float(n))
    xb = xb - xb.mean()
    den = float((xb ** 2).sum())
    sl = v.rolling(n, min_periods=n).apply(
        lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == CFG["portfolio"]["tier"]["bar"]].copy()
    at.index = at.index.normalize()
    sc = (at > 0).astype(float).where(at.notna())
    return sc.shift(1)


def _ann_from_net(net: pd.Series) -> float:
    if len(net) == 0:
        return float("nan")
    nav = (1.0 + net).cumprod()
    return float(nav.iloc[-1] ** (252.0 / len(net)) - 1.0)


def _window_metrics(df: pd.DataFrame, start, end, oos_start=None) -> dict:
    dw = df.loc[pd.Timestamp(start):pd.Timestamp(end)]
    valid = dw["net_std"].notna() & dw["net_act"].notna()
    dw = dw[valid]
    out = {k: float("nan") for k in [
        "days", "unit_bp", "unit_t", "net_ann_std_pct", "net_ann_act_pct",
        "sharpe_arith_std", "sharpe_comp_std", "sharpe_arith_act", "sharpe_comp_act",
        "mdd_std_pct", "mdd_act_pct", "drop5_std_pct", "drop5_act_pct",
        "cost_std_bp", "mean_exposure_pct", "turnover_actual_pct",
        "oos_net_ann_std_pct", "oos_net_ann_act_pct", "oos_unit_bp"]}
    if len(dw) == 0:
        return out
    out["days"] = len(dw)
    net = dw["net_std"]
    neta = dw["net_act"]
    ann = _ann_from_net(net)
    anna = _ann_from_net(neta)
    sd = float(net.std(ddof=1))
    sda = float(neta.std(ddof=1))
    out["net_ann_std_pct"] = round(ann * 100, 2)
    out["net_ann_act_pct"] = round(anna * 100, 2)
    if sd and sd > 0:
        out["sharpe_arith_std"] = round(float(net.mean() / sd * np.sqrt(252)), 2)
        out["sharpe_comp_std"] = round(float(ann / (sd * np.sqrt(252))), 2)
    if sda and sda > 0:
        out["sharpe_arith_act"] = round(float(neta.mean() / sda * np.sqrt(252)), 2)
        out["sharpe_comp_act"] = round(float(anna / (sda * np.sqrt(252))), 2)
    for nm, s in (("std", net), ("act", neta)):
        nav = (1.0 + s).cumprod()
        out[f"mdd_{nm}_pct"] = round(float((nav / nav.cummax() - 1.0).min()) * 100, 2)
        keep = s.sort_values(ascending=False).iloc[5:]
        out[f"drop5_{nm}_pct"] = round(_ann_from_net(keep) * 100, 2) if len(keep) else float("nan")
    hi = dw["mult"] > 0.5
    us = dw.loc[hi, "eq"].dropna()
    if len(us):
        out["unit_bp"] = round(float(us.mean()) * 1e4, 2)
        out["unit_t"] = round(float(newey_west_t(us, 20)), 2)
    out["cost_std_bp"] = round(float(dw["cost_std"].mean()) * 1e4, 2)
    out["mean_exposure_pct"] = round(float(dw["expo"].mean()) * 100, 2)
    tf = dw["turn_frac"].replace([np.inf, -np.inf], np.nan).dropna()
    if len(tf):
        out["turnover_actual_pct"] = round(float(tf.mean()) * 100, 2)
    if oos_start is not None and pd.Timestamp(oos_start) <= pd.Timestamp(end):
        do = df.loc[pd.Timestamp(oos_start):pd.Timestamp(end)]
        do = do[do["net_std"].notna() & do["net_act"].notna()]
        if len(do):
            out["oos_net_ann_std_pct"] = round(_ann_from_net(do["net_std"]) * 100, 2)
            out["oos_net_ann_act_pct"] = round(_ann_from_net(do["net_act"]) * 100, 2)
            uh = do.loc[do["mult"] > 0.5, "eq"].dropna()
            if len(uh):
                out["oos_unit_bp"] = round(float(uh.mean()) * 1e4, 2)
    return out


def stage_portfolio() -> None:
    t0 = time.time()
    log("loading scores.parquet ...")
    df = pd.read_parquet(RES / "scores.parquet")
    df["date"] = pd.to_datetime(df["date"])
    score_cols = ["v8"] + list(CFG["experiments"].keys())
    tier = _tier_series()
    cal = pd.DatetimeIndex(sorted(df["date"].unique()))
    split = pd.Timestamp(CFG["sample"]["split"])
    embargo = int(CFG["sample"]["embargo_days"])
    oos_idx = min(int(cal.searchsorted(split)) + embargo, len(cal) - 1)
    oos_start = cal[oos_idx]
    log(f"  {len(df)} rows, {len(cal)} dates, OOS start {oos_start.date()}")

    budget = float(CFG["portfolio"]["budget"])
    cost = float(CFG["portfolio"]["cost_one_way"])
    n_mac = int(CFG["portfolio"]["n_mac"])
    daily_rows = []
    rows = []
    for sc in score_cols:
        sub = df[df[sc].notna()].copy()
        sub["rk"] = sub.groupby(["pool", "date"], observed=True)[sc].rank(ascending=False)
        for n_min in CFG["portfolio"]["n_min"]:
            picks = sub[((sub["pool"] == "mac") & (sub["rk"] <= n_mac)) |
                        ((sub["pool"] == "min") & (sub["rk"] <= n_min))].copy()
            if len(picks) == 0:
                continue
            n_pick = picks.groupby("date")["ticker"].transform("size")
            picks["exp_w"] = 0.0
            for lb in LABELS:
                eq = picks.groupby("date")[lb].mean()
                mult = tier.reindex(eq.index)
                expo = budget * mult
                gross = eq * expo
                cost_std = cost * (expo + expo.shift(1).fillna(0.0))
                # actual turnover (FR 2026-12-15 口径)
                w = picks[["date", "ticker"]].copy()
                w["w"] = expo.reindex(picks["date"]).to_numpy() / n_pick.to_numpy()
                wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
                traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
                cost_act = cost * traded.reindex(gross.index).fillna(0.0)
                turn_frac = traded / (2.0 * budget * mult.reindex(traded.index).fillna(0.0)).replace(0.0, np.nan)
                d = pd.DataFrame({
                    "net_std": gross - cost_std,
                    "net_act": gross - cost_act,
                    "gross": gross, "eq": eq, "expo": expo, "mult": mult,
                    "cost_std": cost_std,
                    "cost_act": cost_act.reindex(gross.index),
                    "traded": traded.reindex(gross.index),
                    "turn_frac": turn_frac.reindex(gross.index),
                })
                for wn, (ws, we) in WINDOWS.items():
                    oos_arg = oos_start if wn in ("full", "old") else None
                    m = _window_metrics(d, ws, we, oos_start=oos_arg)
                    m.update({"score": sc, "n_min": n_min, "label": lb, "window": wn})
                    rows.append(m)
                # daily rows for portfolio n_min=4 only? keep both
                dd = d.reset_index().rename(columns={"index": "date"})
                if dd.columns[0] != "date":
                    dd = dd.rename(columns={dd.columns[0]: "date"})
                dd["score"] = sc
                dd["n_min"] = n_min
                dd["label"] = lb
                daily_rows.append(dd[["date", "score", "n_min", "label", "net_std", "net_act",
                                      "gross", "eq", "expo", "mult", "cost_std", "cost_act",
                                      "traded", "turn_frac"]])
    port = pd.DataFrame(rows)
    log("paired deltas vs V8 ...")
    daily = pd.concat(daily_rows, ignore_index=True)
    daily.to_parquet(RES / "daily_net.parquet", index=False, compression="zstd")
    # base lookup
    base = daily[daily["score"] == "v8"]
    deltas = []
    for wn, (ws, we) in WINDOWS.items():
        for lb in LABELS:
            for n_min in CFG["portfolio"]["n_min"]:
                b = base[(base["n_min"] == n_min) & (base["label"] == lb)].set_index("date")["net_std"]
                b = b.loc[pd.Timestamp(ws):pd.Timestamp(we)].dropna()
                ba = base[(base["n_min"] == n_min) & (base["label"] == lb)].set_index("date")["net_act"]
                ba = ba.loc[pd.Timestamp(ws):pd.Timestamp(we)].dropna()
                for sc in score_cols:
                    c = daily[(daily["score"] == sc) & (daily["n_min"] == n_min) & (daily["label"] == lb)]
                    c = c.set_index("date")["net_std"].loc[pd.Timestamp(ws):pd.Timestamp(we)].dropna()
                    ca = daily[(daily["score"] == sc) & (daily["n_min"] == n_min) & (daily["label"] == lb)]
                    ca = ca.set_index("date")["net_act"].loc[pd.Timestamp(ws):pd.Timestamp(we)].dropna()
                    diff = (c - b).dropna()
                    diffa = (ca - ba).dropna()
                    if len(diff):
                        mean_bp = float(diff.mean()) * 1e4
                        se = float(diff.std(ddof=1) / np.sqrt(len(diff))) * 1e4
                        lo, hi = mean_bp - 1.96 * se, mean_bp + 1.96 * se
                        t_nw = float(newey_west_t(diff, 20))
                    else:
                        mean_bp = lo = hi = t_nw = float("nan")
                    deltas.append({
                        "score": sc, "n_min": n_min, "label": lb, "window": wn,
                        "delta_std_bp_day": round(mean_bp, 2) if np.isfinite(mean_bp) else np.nan,
                        "delta_std_ci_lo": round(lo, 2) if np.isfinite(lo) else np.nan,
                        "delta_std_ci_hi": round(hi, 2) if np.isfinite(hi) else np.nan,
                        "delta_std_t_nw": round(t_nw, 2) if np.isfinite(t_nw) else np.nan,
                        "delta_act_bp_day": round(float(diffa.mean()) * 1e4, 2) if len(diffa) else np.nan,
                    })
    ddf = pd.DataFrame(deltas)
    port = port.merge(ddf, on=["score", "n_min", "label", "window"], how="left")
    port.to_csv(RES / "portfolio.csv", index=False)

    # 主网格的块自举 CI（full / 1330 / n_min=4）
    log("block bootstrap for main grid (full, 1330, n_min=4) ...")
    b = base[(base["n_min"] == 4) & (base["label"] == LABEL_P)].set_index("date")["net_std"]
    b = b.loc[WINDOWS["full"][0]:WINDOWS["full"][1]].dropna()
    boot = []
    for sc in score_cols:
        c = daily[(daily["score"] == sc) & (daily["n_min"] == 4) & (daily["label"] == LABEL_P)]
        c = c.set_index("date")["net_std"].loc[WINDOWS["full"][0]:WINDOWS["full"][1]].dropna()
        diff = (c - b).dropna()
        if len(diff) >= 60:
            lo, hi = bootstrap_mean_ci(diff, block=20, n=1000, seed=0)
        else:
            lo = hi = float("nan")
        boot.append({"score": sc, "mean_bp": round(float(diff.mean()) * 1e4, 2) if len(diff) else np.nan,
                     "ci_lo_bp": round(lo * 1e4, 2) if np.isfinite(lo) else np.nan,
                     "ci_hi_bp": round(hi * 1e4, 2) if np.isfinite(hi) else np.nan,
                     "n_days": len(diff)})
    pd.DataFrame(boot).to_csv(RES / "delta_bootstrap_main.csv", index=False)
    log(f"wrote portfolio.csv {port.shape}  ({time.time() - t0:.0f}s)")
    show = port[(port["window"] == "full") & (port["label"] == LABEL_P) &
                (port["n_min"] == 4)][["score", "unit_bp", "net_ann_std_pct", "sharpe_arith_std",
                                       "mdd_std_pct", "drop5_std_pct", "delta_std_bp_day",
                                       "delta_std_ci_lo", "delta_std_ci_hi", "oos_net_ann_std_pct"]]
    print(show.sort_values("delta_std_bp_day", ascending=False).head(15).to_string(index=False))


# ============================================================================
# 对齐
# ============================================================================
def stage_align() -> None:
    port = pd.read_csv(RES / "portfolio.csv")
    ic = pd.read_csv(RES / "ic_summary.csv")
    plat = pd.read_csv(resolve_path(CFG["data"]["platform_ranking"]))
    plat["score"] = plat["experiment"].replace({"i001": "v8"})
    ours = port[(port["window"] == "platform") & (port["label"] == LABEL_P) & (port["n_min"] == 4)].copy()
    cols = ["score", "unit_bp", "net_ann_std_pct", "sharpe_arith_std", "mdd_std_pct",
            "delta_std_bp_day", "delta_std_ci_lo", "delta_std_ci_hi", "days"]
    al = plat.merge(ours[cols], on="score", how="left", suffixes=("_plat", "_ours"))
    # platform's own interval
    al["platform_ci_low"] = al["ci_low"]
    al["platform_ci_high"] = al["ci_high"]
    al.to_csv(RES / "platform_alignment.csv", index=False)
    cand = al[al["score"] != "v8"]
    r_sharpe = cand[["arithmetic_sharpe", "sharpe_arith_std"]].dropna().corr(method="spearman").iloc[0, 1]
    r_net = cand[["cagr", "net_ann_std_pct"]].dropna().corr(method="spearman").iloc[0, 1]
    r_delta = cand[["delta_bp_day", "delta_std_bp_day"]].dropna().corr(method="spearman").iloc[0, 1]
    log(f"platform alignment: n={len(al)} spearman Sharpe={r_sharpe:.3f} net={r_net:.3f} delta={r_delta:.3f}")

    # ---- FR v9 旧结论对齐 ----
    old_ic_path = REPO / "research/2026-12_wpqc_v9/result/ic_summary.csv"
    old_port_path = REPO / "research/2026-12_wpqc_v9/result/portfolio.csv"
    rows = []
    if old_ic_path.exists():
        oic = pd.read_csv(old_ic_path)
        mapping = {
            "r5_1": ("raw", "aq_r5_1"), "r8_3": ("raw", "aq_r8_3"),
            "r5_3": ("raw", "aq_r5_3"), "r6_2": ("raw", "aq_r6_2"),
            "r5_1_res": ("resid", "aq_r5_1"), "r8_3_res": ("resid", "aq_r8_3"),
            "r5_3_res": ("resid", "aq_r5_3"), "r6_2_res": ("resid", "aq_r6_2"),
            "score_v8": ("score", "v8"), "score_i096": ("score", "i096"),
            "score_i216": ("score", "i216"),
        }
        for old_name, (kind, new_name) in mapping.items():
            o = oic[(oic["factor"] == old_name) & (oic["pool"] == "min")]
            for _, r in o.iterrows():
                n = ic[(ic["window"] == "old") & (ic["pool"] == "min") & (ic["label"] == r["label"]) &
                       (ic["kind"] == kind) & (ic["factor"] == new_name)]
                if not len(n):
                    continue
                nr = n.iloc[0]
                rows.append({
                    "item": f"ic:{old_name}", "label": r["label"], "old_value": r["ic"],
                    "new_value": nr["mean_ic"], "diff": round(nr["mean_ic"] - r["ic"], 5),
                    "old_t": r["t_nw"], "new_t": nr["t_nw"], "note": "old=FR v9 旧定义, new=平台定义",
                })
        pd.DataFrame(rows).to_csv(RES / "vs_fr_old_ic.csv", index=False)
    if old_port_path.exists():
        op = pd.read_csv(old_port_path)
        op["score"] = op["score"].replace({"score_v8": "v8", "score_i096": "i096", "score_i216": "i216"})
        np_ = port[(port["window"] == "old") & (port["label"] == LABEL_W) &
                   (port["n_min"].isin([4, 50]))]
        rows = []
        for _, r in op.iterrows():
            n = np_[(np_["score"] == r["score"]) & (np_["n_min"] == r["n_min"])]
            if not len(n):
                continue
            nr = n.iloc[0]
            rows.append({
                "item": f"portfolio:{r['score']}|n={r['n_min']}", "old_net_ann": r["net_ann_pct"],
                "new_net_ann_act": nr["net_ann_act_pct"], "old_unit_bp": r["unit_bp"],
                "new_unit_bp": nr["unit_bp"], "old_turnover": r["turnover_pct"],
                "new_turnover": nr["turnover_actual_pct"], "old_mdd": r["mdd_pct"],
                "new_mdd_act": nr["mdd_act_pct"], "old_drop5": r["ann_drop5_pct"],
                "new_drop5_act": nr["drop5_act_pct"], "old_oos_net": r["oos_net_ann_pct"],
                "new_oos_net_act": nr["oos_net_ann_act_pct"],
            })
        pd.DataFrame(rows).to_csv(RES / "vs_fr_old_portfolio.csv", index=False)

    # ---- 判据表（full, n_min=4, 13:30 主判据；11:15 参考）----
    rows = []
    for lb in LABELS:
        base_row = port[(port["window"] == "full") & (port["label"] == lb) &
                        (port["n_min"] == 4) & (port["score"] == "v8")]
        base_oos = float(base_row["oos_net_ann_std_pct"].iloc[0]) if len(base_row) else np.nan
        for sc in CFG["experiments"]:
            r = port[(port["window"] == "full") & (port["label"] == lb) &
                     (port["n_min"] == 4) & (port["score"] == sc)]
            if not len(r):
                continue
            r = r.iloc[0]
            f1 = not (r["delta_std_bp_day"] > 0 and r["delta_std_ci_lo"] > 0)
            f2 = not (r["drop5_std_pct"] > 0)
            f3 = not (r["oos_net_ann_std_pct"] > 0 and r["oos_net_ann_std_pct"] >= base_oos)
            f4 = not (r["unit_bp"] > 9.3)
            rows.append({
                "score": sc, "label": lb, "n_min": 4,
                "delta_bp": r["delta_std_bp_day"], "ci_lo": r["delta_std_ci_lo"],
                "ci_hi": r["delta_std_ci_hi"], "unit_bp": r["unit_bp"],
                "net_ann_std_pct": r["net_ann_std_pct"], "drop5_std_pct": r["drop5_std_pct"],
                "oos_net_ann_std_pct": r["oos_net_ann_std_pct"], "v8_oos": base_oos,
                "F1": f1, "F2": f2, "F3": f3, "F4": f4,
                "pass_all": not (f1 or f2 or f3 or f4),
            })
    crit = pd.DataFrame(rows)
    # 主判据（label=13:30, n_min=4）的 F1 用块自举 CI（delta_bootstrap_main.csv）
    bp = RES / "delta_bootstrap_main.csv"
    if bp.exists() and len(crit):
        boot = pd.read_csv(bp).rename(columns={"mean_bp": "boot_mean_bp",
                                               "ci_lo_bp": "boot_ci_lo",
                                               "ci_hi_bp": "boot_ci_hi"})
        crit = crit.merge(boot[["score", "boot_mean_bp", "boot_ci_lo", "boot_ci_hi"]],
                          on="score", how="left")
        m = crit["label"] == LABEL_P
        crit.loc[m, "F1"] = ~((crit.loc[m, "boot_mean_bp"] > 0) & (crit.loc[m, "boot_ci_lo"] > 0))
        crit["pass_all"] = ~(crit[["F1", "F2", "F3", "F4"]].any(axis=1))
    crit.to_csv(RES / "criteria_full.csv", index=False)
    if len(crit):
        main = crit[crit["label"] == LABEL_P]
        log(f"criteria (full, 1330): pass_all = {int(main['pass_all'].sum())}/{len(main)}")
        print(main[["score", "delta_bp", "ci_lo", "ci_hi", "drop5_std_pct", "oos_net_ann_std_pct",
                    "unit_bp", "F1", "F2", "F3", "F4", "pass_all"]].sort_values("delta_bp", ascending=False).to_string(index=False))

    # ---- summary ----
    v8p = ours[ours["score"] == "v8"]
    summary = {
        "platform_n": int(len(plat)),
        "platform_spearman_sharpe": float(r_sharpe),
        "platform_spearman_net": float(r_net),
        "platform_spearman_delta": float(r_delta),
        "our_v8_platform_window": v8p[["net_ann_std_pct", "sharpe_arith_std", "mdd_std_pct"]].to_dict(orient="records"),
    }
    try:
        pl = pd.read_csv(RES / "delta_bootstrap_main.csv")
        summary["main_bootstrap_rows"] = int(len(pl))
    except Exception:
        pass
    import json
    (RES / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    log("align done")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", required=True, choices=["panel", "signals", "portfolio", "align"])
    a = ap.parse_args()
    {"panel": stage_panel, "signals": stage_signals,
     "portfolio": stage_portfolio, "align": stage_align}[a.stage]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
