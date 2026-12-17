#!/usr/bin/env python3
"""V10.4 = V10.3d（walk-forward tilt + 滚动 skip-k + 动态 mac 开关）+ 分池档位。

权重口径（与 V10.3d 兼容）：
  每天 picks = mac top2（仅 mac_on 日）+ min 排名 (skip+1..skip+N)；
  count = 当日 picks 数（2+N 或 N，mac 关时 N）；
  w_name = 0.96 × tier_leg(date) / count，其中 tier_leg 按池取（mac→mac_idx, min→min_idx）。
  → 两腿同指数且 tier 相同时退化为 V10.3d。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path("/home/pl_ubuntu/my_quantproject/FactorResearch")
sys.path.insert(0, str(REPO / "src"))
OUT = REPO / "research" / "2026-12_v10_4" / "result"
OUT.mkdir(parents=True, exist_ok=True)
IDXDIR = REPO / "data" / "curated" / "rq_pit"
LABEL = "ret_1445_next_1115"
EVAL0, SPLIT, OOS0 = pd.Timestamp("2023-09-11"), pd.Timestamp("2024-12-31"), pd.Timestamp("2025-07-03")
BUDGET, COST = 0.96, 0.001
WF = REPO / "research" / "2026-12_v10_3" / "result" / "wf_panel.parquet"


def np_tier(s: pd.Series) -> pd.Series:
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = s.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy()
    at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def nw_t(x, lag=20):
    x = np.asarray(x, dtype=float)
    n = len(x); m = x.mean(); e = x - m
    S = float((e * e).sum())
    for l in range(1, lag + 1):
        w = 1.0 - l / (lag + 1.0)
        S += 2.0 * w * float((e[l:] * e[:-l]).sum())
    se = np.sqrt(S) / n
    return float(m / se) if se > 0 else np.nan


def main():
    p = pd.read_parquet(WF)
    p["date"] = pd.to_datetime(p["date"])
    dates = pd.DatetimeIndex(sorted(p["date"].unique()))
    print("panel", p.shape, "dates", len(dates), dates[0].date(), "~", dates[-1].date())
    p["score"] = p["v10_w0.25"] + p["tilt"]
    p["rk"] = p.groupby(["pool", "date"], observed=True)["score"].rank(ascending=False)
    p["mac_on"] = p["mac_on"].fillna(False).astype(bool)
    p["skip"] = p["skip"].fillna(0).astype(int)

    vol = pd.read_parquet(IDXDIR / "index_30m_volume.parquet")
    vol.index = pd.to_datetime(vol.index)
    T = {c: np_tier(vol[c]).reindex(dates).fillna(0.0).to_numpy() for c in
         ["399303.XSHE", "399101.XSHE", "399102.XSHE", "399106.XSHE", "932000.INDX", "399005.XSHE"]}
    tmap = {c: pd.Series(v, index=dates) for c, v in T.items()}

    def portfolio(mac_idx, min_idx, n_min):
        mac_on_day = p.groupby("date")["mac_on"].first()
        sel = p[((p["pool"] == "mac") & p["mac_on"] & (p["rk"] <= 2)) |
                ((p["pool"] == "min") & (p["rk"] > p["skip"]) & (p["rk"] <= p["skip"] + n_min))].copy()
        # 当日 picks 数（按全部选中的票数；含 label 缺失的日期不影响）
        cnt = sel.groupby("date")["ticker"].transform("size")
        tm = sel["date"].map(tmap[mac_idx]); tn = sel["date"].map(tmap[min_idx])
        tier_sel = np.where(sel["pool"] == "mac", tm, tn)
        sel["w"] = BUDGET * tier_sel / cnt
        # 权重矩阵（含权重为 0 的行，用于换手）
        wp = sel.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
        wp = wp.reindex(index=dates).fillna(0.0)
        # 日收益：Σ w·r（含 label 缺失 → NaN）
        r = sel.pivot_table(index="date", columns="ticker", values=LABEL, aggfunc="first")
        r = r.reindex(index=dates, columns=wp.columns)
        eq = (wp * r).sum(axis=1, min_count=1).where(r.notna().any(axis=1))
        traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
        expo = wp.sum(axis=1)
        net = (eq - COST * traded).dropna()
        return eq, net, expo

    def st(eq, net, expo, a, b):
        s = net[(net.index >= a) & (net.index <= b)]
        if len(s) < 10:
            return {}
        nav = (1 + s).cumprod()
        ann = float(nav.iloc[-1] ** (252 / len(s)) - 1)
        sd = float(s.std(ddof=1))
        k5 = s.sort_values(ascending=False).iloc[5:]
        ann5 = float((1 + k5).prod() ** (252 / len(k5)) - 1)
        e = eq[(eq.index >= a) & (eq.index <= b)].fillna(0.0)
        x = expo[(expo.index >= a) & (expo.index <= b)].fillna(0.0)
        unitw = float((e * x).sum() / x.sum()) * 1e4 if x.sum() > 0 else np.nan
        return {"n": len(s), "mean_bp": round(float(s.mean()) * 1e4, 2), "net_ann": round(ann * 100, 2),
                "sharpe": round(ann / (sd * np.sqrt(252)), 2) if sd else np.nan,
                "mdd": round(float((nav / nav.cummax() - 1).min()) * 100, 2),
                "drop5": round(ann5 * 100, 2), "win_pct": round(float((s > 0).mean()) * 100, 1),
                "unit_bp": round(unitw, 2), "expo_avg": round(float(x.mean()), 3)}

    variants = [
        ("V10.3d (single 399303)", "399303.XSHE", "399303.XSHE"),
        ("V10.4 = mac 399101 + min 399303", "399101.XSHE", "399303.XSHE"),
        ("V10.4b = mac 399101 + min 932000", "399101.XSHE", "932000.INDX"),
        ("V10.4c = mac 399101 + min 399101", "399101.XSHE", "399101.XSHE"),
        ("V10.4d = mac 399101 + min 399102", "399101.XSHE", "399102.XSHE"),
        ("V10.4e = mac 399102 + min 399303", "399102.XSHE", "399303.XSHE"),
        ("V10.4f = mac 399106 + min 399303", "399106.XSHE", "399303.XSHE"),
        ("V10.4g = mac 399303 + min 399101", "399303.XSHE", "399101.XSHE"),
        ("V10.4h = mac 399303 + min 932000", "399303.XSHE", "932000.INDX"),
        ("V10.4i = single 399101", "399101.XSHE", "399101.XSHE"),
    ]
    rows = []
    for name, mi, ni in variants:
        for n_min in (4, 10, 50):
            eq, net, expo = portfolio(mi, ni, n_min)
            for per, a, b in [("full", EVAL0, pd.Timestamp("2026-12-14")), ("IS", EVAL0, SPLIT),
                              ("OOS", OOS0, pd.Timestamp("2026-12-14"))]:
                x = st(eq, net, expo, a, b)
                if x:
                    rows.append({"variant": name, "n_min": n_min, "period": per, **x})
    d = pd.DataFrame(rows)
    d.to_csv(OUT / "v104_metrics.csv", index=False)

    for per in ("full", "IS", "OOS"):
        print(f"\n=== {per} ===")
        print(d[d["period"] == per].pivot_table(index="variant", columns="n_min",
                                                values=["net_ann", "sharpe", "mdd", "drop5"]).round(2).to_string())
    print("\n=== unit_bp / expo_avg（full）===")
    print(d[d["period"] == "full"].pivot_table(index="variant", columns="n_min",
                                               values=["unit_bp", "expo_avg"]).round(2).to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
