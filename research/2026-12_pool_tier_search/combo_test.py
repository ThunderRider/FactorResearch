#!/usr/bin/env python3
"""量额组合档位：AND（量、额斜率都>0）/ OR（任一>0）vs 仅量 / 仅额。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path("/home/pl_ubuntu/my_quantproject/FactorResearch")
IDXDIR = REPO / "data" / "curated" / "rq_pit"
OUT = REPO / "research" / "2026-12_pool_tier_search" / "result"
LABEL = "ret_1445_next_1115"
EVAL0, SPLIT, OOS0 = pd.Timestamp("2023-09-11"), pd.Timestamp("2024-12-31"), pd.Timestamp("2025-07-03")


def np_tier(s):
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = s.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy(); at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def nw_b(y, x, lag=20):
    n = len(y); X = np.column_stack([np.ones(n), x])
    Xi = np.linalg.inv(X.T @ X); b = Xi @ X.T @ y; e = y - X @ b
    u = X * e[:, None]; S = u.T @ u
    for l in range(1, lag + 1):
        w = 1.0 - l / (lag + 1.0); G = u[l:].T @ u[:-l]; S = S + w * (G + G.T)
    V = Xi @ S @ Xi
    return float(b[1]), float(b[1] / np.sqrt(max(V[1, 1], 1e-18)))


def main():
    sc = pd.read_parquet(REPO / "research/2026-12_v10_1/result/scores_v101.parquet",
                         columns=["date", "ticker", "pool", "v10_w0.25"])
    sc["date"] = pd.to_datetime(sc["date"])
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    m = sc.merge(lab, on=["date", "ticker"], how="left"); m = m[m["date"] >= EVAL0].reset_index(drop=True)
    dates = pd.DatetimeIndex(sorted(m["date"].unique()))
    m["rk"] = m.groupby(["pool", "date"], observed=True)["v10_w0.25"].rank(ascending=False)
    legs = {"mac2": m[(m["pool"] == "mac") & (m["rk"] <= 2)],
            "min10": m[(m["pool"] == "min") & (m["rk"] <= 10)],
            "min50": m[(m["pool"] == "min") & (m["rk"] <= 50)]}
    legser = {k: v.groupby("date")[LABEL].mean().reindex(dates).to_numpy() for k, v in legs.items()}
    V = pd.read_parquet(IDXDIR / "index_30m_volume.parquet"); V.index = pd.to_datetime(V.index)
    A = pd.read_parquet(IDXDIR / "index_30m_turnover.parquet"); A.index = pd.to_datetime(A.index)

    rows = []
    for c in ["399101.XSHE", "399303.XSHE", "932000.INDX", "399102.XSHE", "399106.XSHE", "399005.XSHE"]:
        tv = np_tier(V[c]).reindex(dates).to_numpy()
        ta = np_tier(A[c]).reindex(dates).to_numpy()
        ok = ~np.isnan(tv) & ~np.isnan(ta)
        signs = {"vol": np.where(ok, tv, np.nan), "amt": np.where(ok, ta, np.nan),
                 "AND": np.where(ok, (tv > 0.5) & (ta > 0.5), np.nan).astype(float),
                 "OR": np.where(ok, (tv > 0.5) | (ta > 0.5), np.nan).astype(float)}
        for leg, y in legser.items():
            for name, s in signs.items():
                for per, a, b in [("full", EVAL0, pd.Timestamp("2026-12-14")), ("IS", EVAL0, SPLIT),
                                  ("OOS", OOS0, pd.Timestamp("2026-12-14"))]:
                    msk = (dates >= a) & (dates <= b) & ~np.isnan(s) & ~np.isnan(y)
                    ss, yy = s[msk], y[msk]
                    if (ss > 0.5).sum() < 10:
                        continue
                    b1, t1 = nw_b(yy, ss)
                    rows.append({"index": c, "leg": leg, "tier": name, "period": per,
                                 "hi_pct": round(float((ss > 0.5).mean()) * 100, 1),
                                 "spread_bp": round(float((yy[ss > 0.5].mean() - yy[ss <= 0.5].mean()) * 1e4), 1),
                                 "t_nw": round(t1, 2)})
    d = pd.DataFrame(rows)
    d.to_csv(OUT / "tier_vol_amt_combo.csv", index=False)
    for leg in ["mac2", "min10", "min50"]:
        print(f"\n=== {leg} ===")
        print(d[d["leg"] == leg].pivot_table(index="index", columns=["tier", "period"],
                                             values="t_nw").round(2).to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
