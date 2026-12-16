#!/usr/bin/env python3
"""把 30m 的 7 根 bar 聚成「14:30 日线」，在它上面重建 GTJA191 与基础因子。

关键点（2026-12-16，用户指出）：
  * 30m 有 8 根 bar（10:00, 10:30, 11:00, 11:30, 13:30, 14:00, 14:30, 15:00）。
  * 14:30 决策时，15:00 那根还没发生 -> 只能用前 7 根。
  * 用这 7 根聚出 open/high/low/close/volume/amount：
        open   = 10:00 bar 的 open（即 9:30 开盘）
        high   = 7 根 high 的最大
        low    = 7 根 low 的最小
        close  = 14:30 bar 的 close
        volume = 7 根 volume 之和
        amount = Σ(close_bar × volume_bar)   ← 30m 没有 amount 字段，只能近似
  * 这份「日线」在 T 日 14:30 就完全已知，所以 GTJA / amihud / amt20 都**不需要 shift(1)**。

另外算 5 个日内特征：
  尾盘占比 = v14:30 / Σv(10:00..14:30)
  VWAP 偏离 = c14:30 / vwap - 1
  首 30 分钟 = c10:00 / 昨收盘 - 1（含隔夜）
  隔夜跳空 = o10:00 / 昨收盘 - 1
  日内偏度 = skew of 7 根 bar 收益
  量方向代理 = Σ sign(bar_ret)×v / Σv
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src" / "factorlab").is_dir())
sys.path.insert(0, str(REPO / "src"))

DATA = Path("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq")
RES = HERE / "result"
RES.mkdir(parents=True, exist_ok=True)

TIMES = ["10:00", "10:30", "11:00", "11:30", "13:30", "14:00", "14:30"]
FIELDS = ["open", "high", "low", "close", "volume"]


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


# ---------------------------------------------------------------- 工具
def rank_pct_cross(df):
    return df.rank(axis=1, pct=True)


def rolling_corr(a, b, window):
    cov = a.rolling(window, min_periods=window).cov(b)
    sa = a.rolling(window, min_periods=window).std(ddof=0)
    sb = b.rolling(window, min_periods=window).std(ddof=0)
    return cov / (sa * sb).replace(0.0, np.nan)


def ts_rank(series, window):
    return series.rolling(window, min_periods=max(3, window // 2)).rank(pct=True)


def sma(s, n, m=1):
    return s.ewm(alpha=m / float(n), adjust=False).mean()


# ---------------------------------------------------------------- 读 + 聚合
def build_daily():
    log("读 30m OHLCV ...")
    data = {}
    for f in FIELDS:
        d = pd.read_parquet(DATA / f"cn_stock_30m_post_{f}_20200101_20261214.parquet")
        d.index = pd.to_datetime(d.index)
        data[f] = d
    log(f"  close shape {data['close'].shape}")

    idx = data["close"].index
    mask = idx.strftime("%H:%M").isin(TIMES)
    log(f"  过滤到 <=14:30 的 {int(mask.sum())} 个时点")
    day = idx.normalize()

    out = {}
    out["open"] = data["open"][mask].groupby(day[mask]).first()
    out["high"] = data["high"][mask].groupby(day[mask]).max()
    out["low"] = data["low"][mask].groupby(day[mask]).min()
    out["close"] = data["close"][mask].groupby(day[mask]).last()
    out["volume"] = data["volume"][mask].groupby(day[mask]).sum()
    out["amount"] = (data["close"][mask] * data["volume"][mask]).groupby(day[mask]).sum()

    # 日内特征所需的快照
    out["v1430"] = data["volume"][mask].groupby(day[mask]).last()
    snap = {t: (data["close"][idx.strftime("%H:%M") == t].set_index(
        day[idx.strftime("%H:%M") == t]) if t in idx.strftime("%H:%M") else None)
        for t in ("10:00", "14:30")}
    out["c1000"] = snap["10:00"]
    out["o1000"] = data["open"][idx.strftime("%H:%M") == "10:00"].set_index(
        day[idx.strftime("%H:%M") == "10:00"])
    out["c1430"] = snap["14:30"]
    # 昨日 15:00 收盘（隔夜/首 30 分钟参考）
    c15 = data["close"][idx.strftime("%H:%M") == "15:00"].set_index(
        day[idx.strftime("%H:%M") == "15:00"])
    out["prev_close"] = c15.shift(1).reindex(out["close"].index)

    # 日内偏度 / 量方向（用 7 根 bar 的收益）
    r = data["close"][mask].pct_change()
    first = pd.Series(~pd.Index(day[mask]).duplicated(keep="first"), index=r.index)
    r = r.where(~first, np.nan)
    out["bar_skew"] = r.groupby(day[mask]).skew()
    sv = np.sign(r) * data["volume"][mask]
    out["signed_vol"] = sv.groupby(day[mask]).sum() / out["volume"].replace(0.0, np.nan)
    out["intraday_vol"] = r.groupby(day[mask]).std()

    return out


# ---------------------------------------------------------------- 因子
def compute(out):
    d = out
    vwap = d["amount"] / d["volume"].replace(0.0, np.nan)
    ret1 = d["close"] / d["close"].shift(1) - 1.0

    f = {}
    f["vol_ratio"] = d["v1430"] / d["v1430"].rolling(20, min_periods=10).mean()
    f["ret_20d"] = d["close"] / d["close"].shift(20) - 1.0
    f["amihud_1430"] = (ret1.abs() / d["amount"].replace(0.0, np.nan)).rolling(
        20, min_periods=10).mean()
    amt20 = d["amount"].rolling(20, min_periods=10).mean()
    f["amt20_1430"] = amt20
    f["log_amt20_1430"] = np.log(amt20.replace(0.0, np.nan))
    f["vol_20d_1430"] = ret1.rolling(20, min_periods=10).std()

    # 日内特征
    f["tail_share"] = d["v1430"] / d["volume"].replace(0.0, np.nan)
    f["vwap_dev"] = d["c1430"] / vwap.replace(0.0, np.nan) - 1.0
    f["first30_ret"] = d["c1000"] / d["prev_close"].replace(0.0, np.nan) - 1.0
    f["gap"] = d["o1000"] / d["prev_close"].replace(0.0, np.nan) - 1.0
    f["bar_skew"] = d["bar_skew"]
    f["signed_vol"] = d["signed_vol"]
    f["intraday_vol"] = d["intraday_vol"]

    # GTJA（在 14:30 日线上，no shift）
    op, hi, lo, cl, vol = d["open"], d["high"], d["low"], d["close"], d["volume"]

    # 001: -corr(rank(delta(vol,1)), rank((close-open)/open), 6)
    f["gtja_001"] = -rolling_corr(
        rank_pct_cross(vol.diff()), rank_pct_cross((cl - op) / op.replace(0.0, np.nan)), 6)

    # 016: -max(corr(rank(vol), rank(vwap), 5), 5)
    f["gtja_016"] = -rolling_corr(rank_pct_cross(vol), rank_pct_cross(vwap), 5).rolling(
        5, min_periods=5).max()

    # 049
    ph, pl = hi.shift(1), lo.shift(1)
    mag = np.maximum((hi - ph).abs(), (lo - pl).abs())
    up = mag.where((hi + lo) > (ph + pl), np.nan).rolling(12, min_periods=1).sum()
    dn = mag.where((hi + lo) < (ph + pl), np.nan).rolling(12, min_periods=1).sum()
    f["gtja_049"] = dn / (dn + up).replace(0.0, np.nan)

    # 057
    r9 = hi.rolling(9, min_periods=9).max()
    l9 = lo.rolling(9, min_periods=9).min()
    f["gtja_057"] = ((cl - l9) / (r9 - l9).replace(0.0, np.nan)).ewm(alpha=1 / 3, adjust=False).mean()

    # 117
    f["gtja_117"] = ((1 - ts_rank(cl + hi - lo, 16)) * ts_rank(vol, 32)
                     * (1 - ts_rank(cl / cl.shift(1) - 1, 32)))

    # 015
    # 隔夜跳空：今开 / 昨日 15:00 收盘（昨日 15:00 在今日 14:30 已知）
    f["gtja_015"] = op / d["prev_close"].replace(0.0, np.nan) - 1.0

    # 168: -vol / mean(vol,20)
    f["gtja_168"] = -vol / vol.rolling(20, min_periods=20).mean()

    # 093
    rec = (op - lo).where(op < op.shift(1), 0.0)
    f["gtja_093"] = rec.rolling(20, min_periods=20).sum()

    # 111
    rng = (hi - lo).replace(0.0, np.nan)
    inner = vol * ((cl - lo) - (hi - cl)) / rng
    f["gtja_111"] = sma(inner, 11, 2) - sma(inner, 4, 2)

    # 102
    dv = vol - vol.shift(1)
    f["gtja_102"] = sma(dv.clip(lower=0), 6, 1) / sma(dv.abs(), 6, 1).replace(0.0, np.nan) * 100

    return f


def main() -> int:
    out = build_daily()
    log("算因子 ...")
    f = compute(out)

    log("落盘 ...")
    parts = []
    for name, df in f.items():
        s = df.stack(future_stack=True)
        s.name = name
        s.index = s.index.set_names(["date", "ticker"])
        parts.append(s)
    long = pd.concat(parts, axis=1).reset_index()
    long["date"] = pd.to_datetime(long["date"])
    long.to_parquet(RES / "asof1430_ext.parquet", index=False, compression="zstd")
    log(f"写出 {RES/'asof1430_ext.parquet'}  {long.shape}")
    print("\n覆盖率:")
    print(long.drop(columns=["date", "ticker"]).notna().mean().round(3).to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
