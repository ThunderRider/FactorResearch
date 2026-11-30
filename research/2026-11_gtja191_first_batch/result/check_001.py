#!/usr/bin/env python3
"""gtja_001 的成色检验：t 值、分年、脆弱性（剔除最好的 k 天）、集中度。"""
from __future__ import annotations

import sys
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
BUDGET, COST = 0.96, 0.001
JUDGE, SPLIT = pd.Timestamp("2023-09-11"), pd.Timestamp("2024-12-31")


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
                            columns=["date", "ticker", "pool", "tradable", LABEL, "gtja_001"])
    panel["date"] = pd.to_datetime(panel["date"])
    panel = panel[panel["tradable"].fillna(False)].copy()
    g = panel.groupby(list(BY), observed=True)
    mu, sd = g["gtja_001"].transform("mean"), g["gtja_001"].transform("std")
    panel["z"] = ((panel["gtja_001"] - mu) / sd.replace(0.0, np.nan)).clip(-3, 3)
    panel = panel[panel["z"].notna()]
    panel["rk"] = panel.groupby(list(BY), observed=True)["z"].rank(ascending=False)

    tier = tier_mult()
    cal = pd.DatetimeIndex(sorted(panel["date"].unique()))
    oos_start = cal[int(cal.searchsorted(SPLIT)) + 120]

    for n_min in (4, 50):
        picks = panel[((panel["pool"] == "mac") & (panel["rk"] <= 2))
                      | ((panel["pool"] == "min") & (panel["rk"] <= n_min))]
        eq = picks.groupby("date")[LABEL].mean()
        mult = tier.reindex(eq.index)
        expo = BUDGET * mult
        net = (eq * expo - COST * (expo.fillna(0) + expo.shift(1).fillna(0.0))).dropna()
        hi = (mult > 0.5).fillna(False)
        print("\n" + "=" * 100)
        print(f"gtja_001 单独，N_min={n_min}")
        for win, lo, hi_dt in (("ALL", JUDGE, net.index.max()), ("OOS", oos_start, net.index.max())):
            s = net.loc[lo:hi_dt]
            u = eq[hi].loc[lo:hi_dt].dropna()
            nav = (1 + s).cumprod()
            ann = float(nav.iloc[-1] ** (252 / len(s)) - 1)
            line = (f"  {win}: 高档日 {len(u)}  单位敞口 {float(u.mean())*1e4:+.2f}bp "
                    f"(t={newey_west_t(u,20):.2f})  净年化 {ann*100:+.2f}%  "
                    f"MDD {float((nav/nav.cummax()-1).min())*100:.1f}%")
            print(line)
            # 脆弱性
            for k in (1, 3, 5, 10):
                keep = s.sort_values(ascending=False).iloc[k:]
                a = float((1 + keep).prod() ** (252 / len(keep)) - 1)
                print(f"      剔最好 {k:2d} 天 -> 净年化 {a*100:+.2f}%")
            top = float(s.nlargest(10).sum() / s.sum()) if s.sum() else np.nan
            print(f"      前 10 天占累计收益 {top:.2f}x")
        by = net.loc[JUDGE:].groupby(net.loc[JUDGE:].index.year).apply(
            lambda s: round(float(((1 + s).prod() - 1) * 100), 2))
        print("  分年:", dict(by))
    return 0


if __name__ == "__main__":
    sys.exit(main())
