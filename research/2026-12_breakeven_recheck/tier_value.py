#!/usr/bin/env python3
"""补：tier 的价值在新成本口径下是否改变（档位 vs 常满仓）。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src" / "factorlab").is_dir())
sys.path.insert(0, str(REPO / "src"))

import yaml  # noqa: E402

CFG = yaml.safe_load((HERE / "config.yaml").read_text(encoding="utf-8"))
RES = HERE / "result"
BY = ("pool", "date")
LABEL = CFG["labels"]["primary"]
N_MAC, BUDGET, COST = 2, 0.96, 0.001


def z(df, col):
    g = df.groupby(list(BY), observed=True)[col]
    mu, sd = g.transform("mean"), g.transform("std")
    return ((df[col] - mu) / sd.replace(0.0, np.nan)).clip(-3, 3)


def tier_mult():
    v = pd.read_parquet(CFG["data"]["index_volume"])["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(
        lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy(); at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def run(p, tier, use_tier, n_min):
    d = p.assign(score=-p["z_vol_ratio"] + p["z_amihud"] - p["z_ret20"])
    d["rk"] = d.groupby(list(BY), observed=True)["score"].rank(ascending=False)
    picks = d[((d["pool"] == "mac") & (d["rk"] <= N_MAC))
              | ((d["pool"] == "min") & (d["rk"] <= n_min))]
    eq = picks.groupby("date")[LABEL].mean()
    if use_tier:
        mult = tier.reindex(eq.index)
    else:
        mult = pd.Series(1.0, index=eq.index)
    expo = BUDGET * mult
    w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                     / picks.groupby("date")["ticker"].transform("size").to_numpy())
    wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
    traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
    net = (eq * expo - COST * traded.reindex(eq.index).fillna(0.0)).dropna()
    nav = (1 + net).cumprod()
    ann = float(nav.iloc[-1] ** (252 / len(net)) - 1)
    return {"ann_pct": round(ann * 100, 2),
            "sharpe": round(ann / (float(net.std()) * np.sqrt(252)), 2),
            "mdd_pct": round(float((nav / nav.cummax() - 1).min()) * 100, 2),
            "exposure_avg": round(float(expo.mean()), 3)}


def main():
    p = pd.read_parquet(REPO / CFG["data"]["panel"],
                        columns=["date", "ticker", "pool", "tradable", LABEL,
                                 "vol_ratio", "amihud_lag", "ret_20d"])
    p["date"] = pd.to_datetime(p["date"])
    p = p[p["tradable"].fillna(False)].copy()
    p["z_vol_ratio"] = z(p, "vol_ratio")
    p["z_amihud"] = z(p, "amihud_lag")
    p["z_ret20"] = z(p, "ret_20d")
    tier = tier_mult()
    rows = []
    for n_min in (4, 50):
        for use in (True, False):
            r = run(p, tier, use, n_min)
            rows.append({"n_min": n_min, "档位": "真档位" if use else "常满仓",
                         **r})
    t = pd.DataFrame(rows)
    t.to_csv(RES / "tier_value.csv", index=False)
    print(t.to_string(index=False))


if __name__ == "__main__":
    main()
