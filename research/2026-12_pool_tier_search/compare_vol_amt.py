#!/usr/bin/env python3
"""成交额 vs 成交量档位：同一档位逻辑（30m 72-bar 斜率, 14:30 取符号, lag 1）用 total_turnover 重算，
与成交量版逐指数/逐腿对照。"""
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


def np_tier(s: pd.Series) -> pd.Series:
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = s.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy()
    at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def nw_b(y, x, lag=20):
    n = len(y)
    X = np.column_stack([np.ones(n), x])
    XtX_inv = np.linalg.inv(X.T @ X)
    b = XtX_inv @ X.T @ y
    e = y - X @ b
    u = X * e[:, None]
    S = u.T @ u
    for l in range(1, lag + 1):
        w = 1.0 - l / (lag + 1.0)
        G = u[l:].T @ u[:-l]
        S = S + w * (G + G.T)
    V = XtX_inv @ S @ XtX_inv
    return float(b[1]), float(b[1] / np.sqrt(max(V[1, 1], 1e-18)))


def evaluate(T, legser, dates):
    rows = []
    for c in T.columns:
        s = T[c].to_numpy()
        for leg, r in legser.items():
            y = r.to_numpy()
            msk = ~np.isnan(s) & ~np.isnan(y)
            ss, yy = s[msk], y[msk]
            if msk.sum() < 100 or (ss > 0.5).sum() < 20 or (ss <= 0.5).sum() < 20:
                continue
            r1, r0 = yy[ss > 0.5], yy[ss <= 0.5]
            b, t = nw_b(yy, ss)
            rows.append({"index": c, "leg": leg, "hi_pct": round(float((ss > 0.5).mean()) * 100, 1),
                         "mu_hi_bp": round(float(r1.mean()) * 1e4, 2), "mu_lo_bp": round(float(r0.mean()) * 1e4, 2),
                         "spread_bp": round(float((r1.mean() - r0.mean()) * 1e4), 2), "t_nw": round(t, 2)})
    return pd.DataFrame(rows)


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
    legs = {
        "mac2": m[(m["pool"] == "mac") & (m["rk"] <= 2)],
        "min4": m[(m["pool"] == "min") & (m["rk"] <= 4)],
        "min10": m[(m["pool"] == "min") & (m["rk"] <= 10)],
        "min50": m[(m["pool"] == "min") & (m["rk"] <= 50)],
        "min10_skip2": m[(m["pool"] == "min") & (m["rk"] > 2) & (m["rk"] <= 12)],
        "min50_skip2": m[(m["pool"] == "min") & (m["rk"] > 2) & (m["rk"] <= 52)],
    }
    legser = {k: v.groupby("date")[LABEL].mean().reindex(dates) for k, v in legs.items()}

    V = pd.read_parquet(IDXDIR / "index_30m_volume.parquet"); V.index = pd.to_datetime(V.index)
    A = pd.read_parquet(IDXDIR / "index_30m_turnover.parquet"); A.index = pd.to_datetime(A.index)
    Tv = pd.DataFrame({c: np_tier(V[c]).reindex(dates) for c in V.columns})
    Ta = pd.DataFrame({c: np_tier(A[c]).reindex(dates) for c in A.columns})

    ev = evaluate(Tv, legser, dates); ev["field"] = "volume"
    ea = evaluate(Ta, legser, dates); ea["field"] = "amount"
    both = pd.concat([ev, ea], ignore_index=True)
    both.to_csv(OUT / "tier_search_vol_amt.csv", index=False)

    # 档位信号一致性（vol vs amt）
    agree = {}
    for c in Tv.columns:
        ok = Tv[c].notna() & Ta[c].notna()
        agree[c] = round(float((Tv[c][ok] == Ta[c][ok]).mean()) * 100, 1)
    pd.Series(agree).sort_values(ascending=False).to_csv(OUT / "tier_vol_amt_agreement.csv")

    # 对照矩阵（t_nw）
    for leg in ["mac2", "min4", "min10", "min50", "min10_skip2", "min50_skip2"]:
        pv = both[both["leg"] == leg].pivot(index="index", columns="field", values="t_nw").round(2)
        pv["Δ(amount−vol)"] = (pv["amount"] - pv["volume"]).round(2)
        print(f"\n=== {leg}: t_nw 量 vs 额（按 amount 降序，前 12） ===")
        print(pv.sort_values("amount", ascending=False).head(12).to_string())

    print("\n=== 档位信号一致率（vol==amt 的天数占比 %）===")
    print(pd.Series(agree).sort_values(ascending=False).head(12).to_string())
    print("\n=== spread_bp 对照（mac2 / min10 / min50）===")
    for leg in ["mac2", "min10", "min50"]:
        pv = both[both["leg"] == leg].pivot(index="index", columns="field", values="spread_bp").round(1)
        print(f"\n-- {leg} --")
        print(pv.sort_values("amount", ascending=False).head(10).to_string())

    # IS/OOS（amount，关键候选）
    cand = ["399101.XSHE", "399102.XSHE", "932000.INDX", "399106.XSHE", "399303.XSHE",
            "000852.XSHG", "399005.XSHE", "399006.XSHE", "000300.XSHG", "399905.XSHE"]
    rows = []
    for c in cand:
        s = Ta[c].to_numpy()
        for legname in ("mac2", "min10", "min50"):
            y = legser[legname].to_numpy()
            for per, a, b in [("IS", EVAL0, SPLIT), ("OOS", OOS0, pd.Timestamp("2026-12-14"))]:
                msk = (dates >= a) & (dates <= b) & ~np.isnan(y) & ~np.isnan(s)
                ss, yy = s[msk], y[msk]
                if (ss > 0.5).sum() < 10:
                    continue
                b1, t1 = nw_b(yy, ss)
                r1, r0 = yy[ss > 0.5], yy[ss <= 0.5]
                rows.append({"index": c, "leg": legname, "period": per,
                             "spread_bp": round((r1.mean() - r0.mean()) * 1e4, 2), "t_nw": round(t1, 2)})
    ao = pd.DataFrame(rows)
    ao.to_csv(OUT / "tier_is_oos_amount.csv", index=False)
    print("\n=== 成交额档位 IS/OOS（spread_bp / t）===")
    for leg in ["mac2", "min10", "min50"]:
        x = ao[ao["leg"] == leg].pivot_table(index="index", columns="period", values=["spread_bp", "t_nw"])
        print(f"\n-- {leg} --")
        print(x.round(2).to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
