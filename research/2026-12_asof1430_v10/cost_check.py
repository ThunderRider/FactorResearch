#!/usr/bin/env python3
"""V10 成本敏感性：0.1%/边 vs 0.15%/边（门 5 第三条）。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src" / "factorlab").is_dir())
RES = HERE / "result"
LABEL = "ret_1445_next_1115"
BUDGET = 0.96
N_MAC = 2


def tier_mult():
    v = pd.read_parquet("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq/cn_index_30m_post_volume_20200101_20261214.parquet")["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy()
    at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def main():
    sc = pd.read_parquet(RES / "v10_scores.parquet")
    sc["date"] = pd.to_datetime(sc["date"])
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    d = sc.merge(lab, on=["date", "ticker"], how="left")
    d = d[d[LABEL].notna() & (d["date"] >= pd.Timestamp("2023-09-11"))].copy()
    tier = tier_mult()
    cal = pd.DatetimeIndex(sorted(d["date"].unique()))
    oos_start = cal[int(cal.searchsorted(pd.Timestamp("2024-12-31"))) + 120]
    scores = ["v8", "v10_w0.25", "v10_w0.5", "v10_w1.0", "v10_top3"]
    rows = []
    for cost in (0.001, 0.0015):
        for k in scores:
            sub = d[["date", "ticker", "pool", LABEL, k]].dropna()
            sub["rk"] = sub.groupby(["pool", "date"])[k].rank(ascending=False)
            for n_min in (4, 50):
                picks = sub[((sub["pool"] == "mac") & (sub["rk"] <= N_MAC))
                            | ((sub["pool"] == "min") & (sub["rk"] <= n_min))]
                eq = picks.groupby("date")[LABEL].mean()
                mult = tier.reindex(eq.index)
                expo = BUDGET * mult
                w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                                 / picks.groupby("date")["ticker"].transform("size").to_numpy())
                wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
                traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
                net = (eq * expo - cost * traded.reindex(eq.index).fillna(0.0)).dropna()
                hi = (mult > 0.5).fillna(False)
                unit = eq[hi].dropna()
                nav = (1 + net).cumprod()
                ann = float(nav.iloc[-1] ** (252 / len(net)) - 1)
                sd = float(net.std(ddof=1))
                keep5 = net.sort_values(ascending=False).iloc[5:]
                ann5 = float((1 + keep5).prod() ** (252 / len(keep5)) - 1)
                o = net.loc[oos_start:]
                o_ann = float((1 + o).prod() ** (252 / len(o)) - 1) if len(o) > 20 else np.nan
                rows.append({"cost": cost, "score": k, "n_min": n_min,
                             "unit_bp": round(float(unit.mean()) * 1e4, 2),
                             "net_ann_pct": round(ann * 100, 2),
                             "sharpe": round(ann / (sd * np.sqrt(252)), 2) if sd else np.nan,
                             "mdd_pct": round(float((nav / nav.cummax() - 1).min()) * 100, 2),
                             "drop5_pct": round(ann5 * 100, 2),
                             "oos_ann_pct": round(o_ann * 100, 2) if np.isfinite(o_ann) else np.nan})
    t = pd.DataFrame(rows)
    t.to_csv(RES / "v10_cost_sensitivity.csv", index=False)
    print(t.to_string(index=False))


if __name__ == "__main__":
    main()
