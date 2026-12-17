#!/usr/bin/env python3
"""V10.4 差异诊断：mac 399101 在 V10.3d 上为什么不改善 OOS；差异是否显著。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path("/home/pl_ubuntu/my_quantproject/FactorResearch")
OUT = REPO / "research" / "2026-12_v10_4" / "result"
IDXDIR = REPO / "data" / "curated" / "rq_pit"
LABEL = "ret_1445_next_1115"
EVAL0, SPLIT, OOS0 = pd.Timestamp("2023-09-11"), pd.Timestamp("2024-12-31"), pd.Timestamp("2025-07-03")
BUDGET, COST = 0.96, 0.001
WF = REPO / "research" / "2026-12_v10_3" / "result" / "wf_panel.parquet"


def np_tier(s):
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = s.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy(); at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def nw_t(x, lag=20):
    x = np.asarray(x, dtype=float); n = len(x); m = x.mean(); e = x - m
    S = float((e * e).sum())
    for l in range(1, lag + 1):
        w = 1.0 - l / (lag + 1.0); S += 2.0 * w * float((e[l:] * e[:-l]).sum())
    se = np.sqrt(S) / n
    return float(m / se) if se > 0 else np.nan


def main():
    p = pd.read_parquet(WF); p["date"] = pd.to_datetime(p["date"])
    dates = pd.DatetimeIndex(sorted(p["date"].unique()))
    p["score"] = p["v10_w0.25"] + p["tilt"]
    p["rk"] = p.groupby(["pool", "date"], observed=True)["score"].rank(ascending=False)
    p["mac_on"] = p["mac_on"].fillna(False).astype(bool)
    p["skip"] = p["skip"].fillna(0).astype(int)
    vol = pd.read_parquet(IDXDIR / "index_30m_volume.parquet"); vol.index = pd.to_datetime(vol.index)
    T = {c: pd.Series(np_tier(vol[c]).reindex(dates).fillna(0.0).to_numpy(), index=dates) for c in
         ["399303.XSHE", "399101.XSHE", "399102.XSHE", "399106.XSHE", "932000.INDX"]}

    def net_of(mi, ni, n_min, cost=COST):
        sel = p[((p["pool"] == "mac") & p["mac_on"] & (p["rk"] <= 2)) |
                ((p["pool"] == "min") & (p["rk"] > p["skip"]) & (p["rk"] <= p["skip"] + n_min))].copy()
        cnt = sel.groupby("date")["ticker"].transform("size")
        tm = sel["date"].map(T[mi]); tn = sel["date"].map(T[ni])
        sel["w"] = BUDGET * np.where(sel["pool"] == "mac", tm, tn) / cnt
        wp = sel.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0).reindex(index=dates).fillna(0.0)
        r = sel.pivot_table(index="date", columns="ticker", values=LABEL, aggfunc="first").reindex(index=dates, columns=wp.columns)
        eq = (wp * r).sum(axis=1, min_count=1).where(r.notna().any(axis=1))
        traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
        expo = wp.sum(axis=1)
        return (eq - cost * traded).dropna(), expo

    base50, _ = net_of("399303.XSHE", "399303.XSHE", 50)
    v4_50, _ = net_of("399101.XSHE", "399303.XSHE", 50)
    e50, _ = net_of("399102.XSHE", "399303.XSHE", 50)

    print("=== 差异（OOS；日均 bp 差 / NW t / 累计差）===")
    for nm, x in [("V10.4 - V10.3d (N50)", v4_50), ("V10.4e - V10.3d (N50)", e50)]:
        d = (x - base50).dropna().loc[OOS0:]
        nnz = int((d.abs() > 1e-12).sum())
        print(f"{nm}: n={len(d)}, 有差异天数={nnz}, 日均差={d.mean()*1e4:+.2f}bp, t={nw_t(d):.2f}, 累计差={(1+d).prod()-1:+.2%}, 年化差≈{((1+d).prod()**(252/len(d))-1)*100:+.2f}pp")

    # 三档 N 的差异显著性
    print("\n=== 各 N 的 OOS 差异（V10.4 - V10.3d / V10.4e - V10.3d）===")
    for n_min in (4, 10, 50):
        b, _ = net_of("399303.XSHE", "399303.XSHE", n_min)
        v4, _ = net_of("399101.XSHE", "399303.XSHE", n_min)
        v4e, _ = net_of("399102.XSHE", "399303.XSHE", n_min)
        for nm, x in [("V10.4", v4), ("V10.4e", v4e)]:
            d = (x - b).dropna().loc[OOS0:]
            print(f"  N={n_min:2d} {nm}: 日均差 {d.mean()*1e4:+.2f}bp, t={nw_t(d):+.2f}")

    # 分歧日：mac tier 399101 vs 399303 在 OOS 的差异日
    print("\n=== mac tier 分歧日（OOS，399101 vs 399303）===")
    t101 = T["399101.XSHE"]; t303 = T["399303.XSHE"]
    oos_dates = dates[dates >= OOS0]
    diffd = oos_dates[(t101.reindex(oos_dates) != t303.reindex(oos_dates)).to_numpy()]
    print(f"  OOS {len(oos_dates)} 天中 tier 不一致 {len(diffd)} 天；其中 399101=1,399303=0 的天数="
          f"{int((t101.reindex(diffd) > 0.5).sum())}, 399101=0,399303=1 的天数={int((t303.reindex(diffd) > 0.5).sum())}")
    # 这些天里 mac 腿（top2）的日均收益
    mac = p[(p["pool"] == "mac") & (p["rk"] <= 2)].groupby("date")[LABEL].mean().reindex(dates)
    d_on = diffd[(t101.reindex(diffd) > 0.5).to_numpy()]
    d_off = diffd[(t303.reindex(diffd) > 0.5).to_numpy()]
    print(f"  分歧日 mac2 日均: 399101=1 的 {len(d_on)} 天 = {float(mac.reindex(d_on).mean())*1e4:+.1f}bp; "
          f"399303=1 的 {len(d_off)} 天 = {float(mac.reindex(d_off).mean())*1e4:+.1f}bp")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
