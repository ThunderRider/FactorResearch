#!/usr/bin/env python3
"""档位版：V8 vs gtja_001 / 057 / 102 的 IS/OOS 拆分（只挑了关键几个组合）。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src" / "factorlab").is_dir())
sys.path.insert(0, str(REPO / "src"))
from factorlab.eval.ic import newey_west_t  # noqa: E402

DATA = Path("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq")
OUT = HERE if HERE.name == "result" else HERE / "result"
BY = ("pool", "date")
LABEL = "ret_1445_next_1115"
BUDGET, COST, LOW = 0.96, 0.001, 0.01
JUDGE = pd.Timestamp("2023-09-11")
SPLIT = pd.Timestamp("2024-12-31")

V8 = {"vol_ratio": -1.0, "amihud_lag": 1.0, "ret_20d": -1.0}
COMBOS = {
    "V8 三因子": V8,
    "gtja_001 单独": {"gtja_001": 1.0},
    "gtja_057 单独": {"gtja_057": -1.0},
    "gtja_102 单独": {"gtja_102": -1.0},
    "V8 + gtja_001": {**V8, "gtja_001": 1.0},
}


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def tier_mult():
    v = pd.read_parquet(DATA / "cn_index_30m_post_volume_20200101_20260518.parquet")["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(
        lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy(); at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def main() -> int:
    panel = pd.read_parquet(OUT / "panel.parquet",
                            columns=["date", "ticker", "pool", "tradable", LABEL]
                            + list(V8) + ["gtja_057", "gtja_001"])
    panel["date"] = pd.to_datetime(panel["date"])
    ex = pd.read_parquet(OUT / "extra_factors.parquet", columns=["date", "ticker", "g102"])
    panel = panel.merge(ex.rename(columns={"g102": "gtja_102"}), on=["date", "ticker"], how="left")
    panel = panel[panel["tradable"].fillna(False)].copy()
    log(f"panel {panel.shape}")

    names = sorted({k for c in COMBOS.values() for k in c})
    z = panel[["date", "ticker", "pool", LABEL]].copy()
    g = panel.groupby(list(BY), observed=True)
    for n in names:
        mu, sd = g[n].transform("mean"), g[n].transform("std")
        z[n + "_z"] = ((panel[n] - mu) / sd.replace(0.0, np.nan)).clip(-3, 3)
    log("z ok")

    tier = tier_mult()
    cal = pd.DatetimeIndex(sorted(z["date"].unique()))
    oos_start = cal[int(cal.searchsorted(SPLIT)) + 120]
    log(f"OOS 起 {oos_start.date()}")

    rows = []
    for n_min in (4, 50):
        for tag, w in COMBOS.items():
            sc = sum(z[f"{k}_z"] * v for k, v in w.items())
            zz = z.assign(score=sc)
            zz = zz[zz["score"].notna()]
            zz["rk"] = zz.groupby(list(BY), observed=True)["score"].rank(ascending=False)
            picks = zz[((zz["pool"] == "mac") & (zz["rk"] <= 2))
                       | ((zz["pool"] == "min") & (zz["rk"] <= n_min))]
            eq = picks.groupby("date")[LABEL].mean()
            mult = tier.reindex(eq.index)
            expo = BUDGET * mult
            net = (eq * expo - COST * (expo.fillna(0) + expo.shift(1).fillna(0.0))).dropna()
            hi = (mult > 0.5).fillna(False)
            for win, lo, hi_dt in (("ALL", JUDGE, net.index.max()),
                                   ("IS", JUDGE, SPLIT),
                                   ("OOS", oos_start, net.index.max())):
                s = net.loc[lo:hi_dt]
                u = eq[hi].loc[lo:hi_dt].dropna()
                if len(s) < 20:
                    continue
                nav = (1 + s).cumprod()
                rows.append({
                    "combo": tag, "N_min": n_min, "window": win, "n": len(s),
                    "unit_bp": round(float(u.mean()) * 1e4, 2) if len(u) else np.nan,
                    "unit_t": round(newey_west_t(u, 20), 2) if len(u) > 20 else np.nan,
                    "net_ann_pct": round(float(nav.iloc[-1] ** (252 / len(s)) - 1) * 100, 2),
                    "sharpe": round(float((nav.iloc[-1] ** (252 / len(s)) - 1)
                                          / (float(s.std()) * np.sqrt(252))), 2) if s.std() else np.nan,
                    "mdd_pct": round(float((nav / nav.cummax() - 1).min()) * 100, 2),
                })
    t = pd.DataFrame(rows)
    t.to_csv(OUT / "tier_is_oos.csv", index=False)
    for n_min in (4, 50):
        print("\n" + "=" * 110)
        print(f"[N_min = {n_min}]")
        print(t[t.N_min == n_min].pivot_table(
            index="combo", columns="window", values=["unit_bp", "net_ann_pct"]).to_string())
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
