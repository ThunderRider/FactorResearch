#!/usr/bin/env python3
"""V8 / V9(i096) / V10 / V10.3d 同协议对比 + 分档（档位）核查。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path("/home/pl_ubuntu/my_quantproject/FactorResearch")
sys.path.insert(0, str(REPO / "src"))
from factorlab.eval.ic import newey_west_t  # noqa: E402

OUT = REPO / "research" / "2026-12_version_compare" / "result"
OUT.mkdir(parents=True, exist_ok=True)
LABEL = "ret_1445_next_1115"
EVAL0, SPLIT, EMBARGO = pd.Timestamp("2023-09-11"), pd.Timestamp("2024-12-31"), 120
BUDGET, COST = 0.96, 0.001


def tier_mult():
    v = pd.read_parquet("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq/cn_index_30m_post_volume_20200101_20261214.parquet")["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy(); at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def main():
    s9 = pd.read_parquet(REPO / "research/2026-12_asof1430_v9/result/scores_i096_i216.parquet",
                         columns=["date", "ticker", "pool", "i096"])
    s10 = pd.read_parquet(REPO / "research/2026-12_asof1430_v10/result/v10_scores.parquet",
                          columns=["date", "ticker", "pool", "v8", "v10_w0.25"])
    for x in (s9, s10):
        x["date"] = pd.to_datetime(x["date"])
    m = s9.merge(s10, on=["date", "ticker", "pool"], how="inner")
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    m = m.merge(lab, on=["date", "ticker"], how="left")
    print("merged dates", m["date"].min().date(), "~", m["date"].max().date(), "rows", len(m))
    m = m[m["date"] >= EVAL0].reset_index(drop=True)
    tier = tier_mult()
    cal = pd.DatetimeIndex(sorted(m["date"].unique()))
    i_split = int(cal.searchsorted(SPLIT)); oos0 = cal[i_split + EMBARGO]
    hi = (tier.reindex(cal) > 0.5)
    print(f"eval days {len(cal)} ({cal[0].date()}~{cal[-1].date()}); IS ~{cal[i_split].date()} n={i_split}; "
          f"OOS {oos0.date()}~ n={len(cal)-i_split-EMBARGO}; 高档日 {int(hi.sum())} ({hi.mean()*100:.1f}%)")

    def run(score_col, n_min, use_tier=True, cost=COST):
        d = m[m[score_col].notna()].copy()
        d["rk"] = d.groupby(["pool", "date"], observed=True)[score_col].rank(ascending=False)
        picks = d[((d["pool"] == "mac") & (d["rk"] <= 2)) | ((d["pool"] == "min") & (d["rk"] <= n_min))]
        eq = picks.groupby("date")[LABEL].mean()
        mult = tier.reindex(eq.index).fillna(0.0)
        expo = BUDGET * (mult if use_tier else pd.Series(1.0, index=eq.index))
        w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                         / picks.groupby("date")["ticker"].transform("size").to_numpy())
        wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
        traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
        net = (eq * expo - cost * traded.reindex(eq.index).fillna(0.0)).dropna()
        unit = eq[hi.reindex(eq.index).fillna(False)]
        return net, unit, traded, expo

    def stats(net, unit, a, b):
        s = net[(net.index >= a) & (net.index <= b)]
        if len(s) < 10:
            return {}
        nav = (1 + s).cumprod()
        ann = float(nav.iloc[-1] ** (252 / len(s)) - 1)
        sd = float(s.std(ddof=1))
        k5 = s.sort_values(ascending=False).iloc[5:]
        ann5 = float((1 + k5).prod() ** (252 / len(k5)) - 1)
        u = unit[(unit.index >= a) & (unit.index <= b)]
        return {"n": len(s), "unit_bp": round(float(u.mean()) * 1e4, 2),
                "unit_t": round(float(newey_west_t(u, 20)), 2),
                "net_ann": round(ann * 100, 2),
                "sharpe": round(ann / (sd * np.sqrt(252)), 2) if sd else np.nan,
                "mdd": round(float((nav / nav.cummax() - 1).min()) * 100, 2),
                "drop5": round(ann5 * 100, 2), "win_pct": round(float((s > 0).mean()) * 100, 1)}

    rows = []
    for vname, col in [("V8", "v8"), ("V9 (i096)", "i096"), ("V10", "v10_w0.25")]:
        for n_min in (4, 10, 50):
            for mode, ut in [("tier", True), ("always_on", False)]:
                net, unit, traded, expo = run(col, n_min, use_tier=ut)
                for per, a, b in [("full", EVAL0, pd.Timestamp("2026-12-14")),
                                  ("IS", EVAL0, SPLIT),
                                  ("OOS", oos0, pd.Timestamp("2026-12-14"))]:
                    st = stats(net, unit, a, b)
                    if st:
                        st.update(variant=vname, n_min=n_min, mode=mode, period=per)
                        rows.append(st)
    wf = pd.read_csv(REPO / "research/2026-12_v10_3/result/wf_metrics.csv")
    print("wf variants:", list(wf["variant"].unique()))
    d3 = wf[wf["variant"].str.contains("V10.3d")].copy()
    for _, r in d3.iterrows():
        rows.append({"variant": "V10.3d", "n_min": int(r["n_min"]), "mode": "tier", "period": r["period"],
                     "n": int(r["n"]), "unit_bp": r["unit_bp"], "unit_t": r["unit_t"],
                     "net_ann": r["net_ann"], "sharpe": r["sharpe"], "mdd": r["mdd"],
                     "drop5": r["drop5"], "win_pct": r["win_pct"]})
    t = pd.DataFrame(rows)
    t["order"] = t["variant"].map({"V8": 0, "V9 (i096)": 1, "V10": 2, "V10.3d": 3})
    t = t.sort_values(["order", "n_min", "mode", "period"]).drop(columns=["order"])
    t.to_csv(OUT / "compare_v8_v9_v10_v103d.csv", index=False)

    print("\n=== A. N=50 主对比（tier 口径）===")
    a = t[(t["n_min"] == 50) & (t["mode"] == "tier")]
    print(a.pivot_table(index="variant", columns="period",
                        values=["unit_bp", "unit_t", "net_ann", "sharpe", "mdd", "drop5"]).round(2).to_string())
    print("\n=== B. N=10 ===")
    b = t[(t["n_min"] == 10) & (t["mode"] == "tier")]
    print(b.pivot_table(index="variant", columns="period",
                        values=["unit_bp", "unit_t", "net_ann", "sharpe", "mdd", "drop5"]).round(2).to_string())
    print("\n=== C. N=4 ===")
    c = t[(t["n_min"] == 4) & (t["mode"] == "tier")]
    print(c.pivot_table(index="variant", columns="period",
                        values=["unit_bp", "unit_t", "net_ann", "sharpe", "mdd", "drop5"]).round(2).to_string())
    print("\n=== D. 分档 vs 常满仓（N=50）===")
    d = t[(t["n_min"] == 50)]
    print(d.pivot_table(index=["variant", "mode"], columns="period",
                        values=["net_ann", "sharpe", "mdd", "drop5"]).round(2).to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
