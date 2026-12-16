#!/usr/bin/env python3
"""门 5：30m 频率得分的组合层（14:30 bar）。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src" / "factorlab").is_dir())
sys.path.insert(0, str(REPO / "src"))
from factorlab.eval.ic import newey_west_t  # noqa: E402

CFG = yaml.safe_load((HERE / "config.yaml").read_text(encoding="utf-8"))
RES = HERE / "result"
LABEL = "ret_1445_next_1115"
COST, BUDGET, N_MAC = 0.001, 0.96, 2
JUDGE = pd.Timestamp("2023-09-11")


def tier_mult():
    v = pd.read_parquet(CFG["data"]["index_volume"])[CFG["portfolio"]["tier"]["index"]]
    v.index = pd.to_datetime(v.index)
    n = int(CFG["portfolio"]["tier"]["window"])
    xb = np.arange(float(n)); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(n, min_periods=n).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == CFG["portfolio"]["tier"]["bar"]].copy()
    at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def main():
    d = pd.read_parquet(RES / "scores_30m_1430.parquet")
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", "ret_1445_next_1115"])
    lab["date"] = pd.to_datetime(lab["date"]); d["date"] = pd.to_datetime(d["date"])
    if LABEL not in d.columns:
        d = d.merge(lab, on=["date", "ticker"], how="left")
    d = d[(d["tradable"]) & (d["date"] >= JUDGE)].copy()
    tier = tier_mult()
    cal = pd.DatetimeIndex(sorted(d["date"].unique()))
    split = pd.Timestamp(CFG["portfolio"]["split"])
    oos_start = cal[int(cal.searchsorted(split)) + int(CFG["portfolio"]["embargo_days"])]

    rows = []
    for score in ("v8", "i096", "i216"):
        sub = d[d[score].notna()].copy()
        sub["rk"] = sub.groupby(["pool", "date"], observed=True)[score].rank(ascending=False)
        for n_min in CFG["portfolio"]["n_min"]:
            picks = sub[((sub["pool"] == "mac") & (sub["rk"] <= N_MAC))
                        | ((sub["pool"] == "min") & (sub["rk"] <= n_min))]
            eq = picks.groupby("date")[LABEL].mean()
            mult = tier.reindex(eq.index)
            expo = BUDGET * mult
            w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                             / picks.groupby("date")["ticker"].transform("size").to_numpy())
            wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
            traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
            net = (eq * expo - COST * traded.reindex(eq.index).fillna(0.0)).dropna()
            hi = (mult > 0.5).fillna(False)
            unit = eq[hi].dropna()
            tau = float(((traded / 2) / expo.reindex(traded.index).replace(0.0, np.nan)).mean())
            nav = (1 + net).cumprod()
            ann = float(nav.iloc[-1] ** (252 / len(net)) - 1)
            sd = float(net.std(ddof=1))
            keep5 = net.sort_values(ascending=False).iloc[5:]
            ann5 = float((1 + keep5).prod() ** (252 / len(keep5)) - 1)
            o = net.loc[oos_start:]
            o_ann = float((1 + o).prod() ** (252 / len(o)) - 1) if len(o) > 20 else np.nan
            rows.append({
                "score": score, "n_min": n_min,
                "unit_bp": round(float(unit.mean()) * 1e4, 2),
                "unit_t": round(newey_west_t(unit, 20), 2),
                "tau": round(tau, 3),
                "net_ann_pct": round(ann * 100, 2),
                "sharpe": round(ann / (sd * np.sqrt(252)), 2) if sd else np.nan,
                "mdd_pct": round(float((nav / nav.cummax() - 1).min()) * 100, 2),
                "drop5_pct": round(ann5 * 100, 2),
                "oos_ann_pct": round(o_ann * 100, 2) if np.isfinite(o_ann) else np.nan,
            })
    t = pd.DataFrame(rows)
    t.to_csv(RES / "portfolio_30m.csv", index=False)
    print(t.to_string(index=False))


if __name__ == "__main__":
    main()
