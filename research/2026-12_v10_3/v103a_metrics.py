#!/usr/bin/env python3
"""V10.3a = V10(w0.25) + min 池跳过头部 2 名；算全样本/IS/OOS 完整指标。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path("/home/pl_ubuntu/my_quantproject/FactorResearch")
sys.path.insert(0, str(REPO / "src"))
from factorlab.eval.ic import newey_west_t  # noqa: E402

RES = REPO / "research" / "2026-12_v10_3" / "result"
LABEL = "ret_1445_next_1115"
JUDGE, SPLIT, OOS0 = pd.Timestamp("2023-09-11"), pd.Timestamp("2024-12-31"), pd.Timestamp("2025-07-03")
BUDGET, N_MAC = 0.96, 2


def tier_mult():
    v = pd.read_parquet("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq/cn_index_30m_post_volume_20200101_20261214.parquet")["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy(); at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def main():
    sc = pd.read_parquet(REPO / "research/2026-12_v10_1/result/scores_v101.parquet")
    sc["date"] = pd.to_datetime(sc["date"])
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet", columns=["date", "ticker", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    m = sc.merge(lab, on=["date", "ticker"], how="left")
    m = m[m["date"] >= JUDGE].reset_index(drop=True)
    tier = tier_mult()
    cal = pd.DatetimeIndex(sorted(m["date"].unique()))
    oos0 = cal[int(cal.searchsorted(SPLIT)) + 120]
    print("oos0:", oos0.date())

    def run(skip, n_min):
        d = m[m["v10_w0.25"].notna()].copy()
        d["rk"] = d.groupby(["pool", "date"], observed=True)["v10_w0.25"].rank(ascending=False)
        mac = d[(d["pool"] == "mac") & (d["rk"] <= N_MAC)]
        mn = d[(d["pool"] == "min") & (d["rk"] > skip) & (d["rk"] <= skip + n_min)]
        picks = pd.concat([mac, mn], ignore_index=True)
        eq = picks.groupby("date")[LABEL].mean()
        mult = tier.reindex(eq.index); expo = BUDGET * mult
        w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                         / picks.groupby("date")["ticker"].transform("size").to_numpy())
        wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
        traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
        net = (eq * expo - 0.001 * traded.reindex(eq.index).fillna(0.0)).dropna()
        hi = (mult > 0.5).fillna(False)
        unit = eq[hi]
        return net, unit, hi, traded, expo

    def stats(net, unit, hi, a, b):
        s = net[(net.index >= a) & (net.index <= b)]
        if len(s) < 10:
            return {}
        nav = (1 + s).cumprod()
        ann = float(nav.iloc[-1] ** (252 / len(s)) - 1)
        sd = float(s.std(ddof=1))
        k5 = s.sort_values(ascending=False).iloc[5:]
        ann5 = float((1 + k5).prod() ** (252 / len(k5)) - 1)
        u = unit[(unit.index >= a) & (unit.index <= b)]
        return {"unit_bp": round(float(u.mean()) * 1e4, 2), "unit_t": round(float(newey_west_t(u, 20)), 2),
                "net_ann": round(ann * 100, 2),
                "sharpe": round(ann / (sd * np.sqrt(252)), 2) if sd else np.nan,
                "mdd": round(float((nav / nav.cummax() - 1).min()) * 100, 2),
                "drop5": round(ann5 * 100, 2), "win_pct": round(float((s > 0).mean()) * 100, 1),
                "n": len(s)}

    rows = []
    for skip in (0, 2):
        for n_min in (4, 10, 50):
            net, unit, hi, traded, expo = run(skip, n_min)
            for per, a, b in [("full", JUDGE, pd.Timestamp("2026-12-14")), ("IS", JUDGE, SPLIT), ("OOS", oos0, pd.Timestamp("2026-12-14"))]:
                st = stats(net, unit, hi, a, b)
                rows.append({"variant": f"V10.3a(skip{skip})" if skip else "V10", "n_min": n_min, "period": per, **st})
    t = pd.DataFrame(rows)
    t.to_csv(RES / "v103a_metrics.csv", index=False)
    print(t.to_string(index=False))

    # OOS 回撤细节
    net, unit, hi, traded, expo = run(2, 50)
    s = net.loc[oos0:]
    nav = (1 + s).cumprod(); dd = nav / nav.cummax() - 1
    print("V10.3a N50 OOS: tot", round(float(nav.iloc[-1] - 1) * 100, 2), "mdd", round(float(dd.min()) * 100, 2),
          "trough", dd.idxmin().date(), "peak", nav.loc[:dd.idxmin()].idxmax().date())


if __name__ == "__main__":
    raise SystemExit(main())
