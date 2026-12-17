#!/usr/bin/env python3
"""成交额档位组合预览：与成交量档位推荐配置对比。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path("/home/pl_ubuntu/my_quantproject/FactorResearch")
sys.path.insert(0, str(REPO / "src"))
OUT = REPO / "research" / "2026-12_pool_tier_search" / "result"
IDXDIR = REPO / "data" / "curated" / "rq_pit"
LABEL = "ret_1445_next_1115"
EVAL0, SPLIT, OOS0 = pd.Timestamp("2023-09-11"), pd.Timestamp("2024-12-31"), pd.Timestamp("2025-07-03")
BUDGET, COST = 0.96, 0.001


def np_tier(s: pd.Series) -> pd.Series:
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = s.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy()
    at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def main():
    sc = pd.read_parquet(REPO / "research/2026-12_v10_1/result/scores_v101.parquet",
                         columns=["date", "ticker", "pool", "v10_w0.25"])
    sc["date"] = pd.to_datetime(sc["date"])
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    m = sc.merge(lab, on=["date", "ticker"], how="left")
    m = m[m["date"] >= EVAL0].reset_index(drop=True)
    dates = pd.DatetimeIndex(sorted(m["date"].unique()))
    m["rk"] = m.groupby(["pool", "date"], observed=True)["v10_w0.25"].rank(ascending=False)

    V = pd.read_parquet(IDXDIR / "index_30m_volume.parquet"); V.index = pd.to_datetime(V.index)
    A = pd.read_parquet(IDXDIR / "index_30m_turnover.parquet"); A.index = pd.to_datetime(A.index)
    tiers = {}
    for c in V.columns:
        tiers[("vol", c)] = np_tier(V[c]).reindex(dates).fillna(0.0).to_numpy()
    for c in A.columns:
        tiers[("amt", c)] = np_tier(A[c]).reindex(dates).fillna(0.0).to_numpy()

    def portfolio(mac_key, min_key, n_min):
        sel = m[((m["pool"] == "mac") & (m["rk"] <= 2)) |
                ((m["pool"] == "min") & (m["rk"] <= n_min))].copy()
        sel["t"] = np.where(sel["pool"] == "mac",
                            sel["date"].map(pd.Series(tiers[mac_key], index=dates)),
                            sel["date"].map(pd.Series(tiers[min_key], index=dates)))
        sel["w"] = BUDGET * sel["t"] / (2 + n_min)
        wp = sel.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
        r = sel.pivot_table(index="date", columns="ticker", values=LABEL, aggfunc="first")
        wp = wp.reindex(index=dates).fillna(0.0)
        r = r.reindex(index=dates, columns=wp.columns).fillna(0.0)
        eq = (wp * r).sum(axis=1)
        traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
        return (eq - COST * traded).dropna()

    def st(net, a, b):
        s = net[(net.index >= a) & (net.index <= b)]
        if len(s) < 10:
            return {}
        nav = (1 + s).cumprod()
        ann = float(nav.iloc[-1] ** (252 / len(s)) - 1)
        sd = float(s.std(ddof=1))
        k5 = s.sort_values(ascending=False).iloc[5:]
        ann5 = float((1 + k5).prod() ** (252 / len(k5)) - 1)
        return {"net_ann": round(ann * 100, 2), "sharpe": round(ann / (sd * np.sqrt(252)), 2),
                "mdd": round(float((nav / nav.cummax() - 1).min()) * 100, 2), "drop5": round(ann5 * 100, 2)}

    pairs = [
        ("vol 399303 | vol 399303（现状）", ("vol", "399303.XSHE"), ("vol", "399303.XSHE")),
        ("vol 399101 | vol 399303（推荐）", ("vol", "399101.XSHE"), ("vol", "399303.XSHE")),
        ("vol 399101 | amt 932000", ("vol", "399101.XSHE"), ("amt", "932000.INDX")),
        ("vol 399101 | amt 399102", ("vol", "399101.XSHE"), ("amt", "399102.XSHE")),
        ("amt 932000 | amt 932000", ("amt", "932000.INDX"), ("amt", "932000.INDX")),
        ("amt 932000 | vol 399303", ("amt", "932000.INDX"), ("vol", "399303.XSHE")),
        ("amt 399102 | amt 932000", ("amt", "399102.XSHE"), ("amt", "932000.INDX")),
        ("amt 399101 | amt 399303", ("amt", "399101.XSHE"), ("amt", "399303.XSHE")),
        ("vol 399101 | amt 399006", ("vol", "399101.XSHE"), ("amt", "399006.XSHE")),
    ]
    rows = []
    for name, mk, nk in pairs:
        for n_min in (4, 10, 50):
            net = portfolio(mk, nk, n_min)
            for per, a, b in [("full", EVAL0, pd.Timestamp("2026-12-14")), ("IS", EVAL0, SPLIT),
                              ("OOS", OOS0, pd.Timestamp("2026-12-14"))]:
                x = st(net, a, b)
                if x:
                    rows.append({"config": name, "n_min": n_min, "period": per, **x})
    pv = pd.DataFrame(rows)
    pv.to_csv(OUT / "pool_tier_preview_amt.csv", index=False)
    for per in ("full", "IS", "OOS"):
        print(f"\n=== {per} ===")
        print(pv[pv["period"] == per].pivot_table(index="config", columns="n_min",
                                                   values=["net_ann", "sharpe", "drop5"]).round(2).to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
