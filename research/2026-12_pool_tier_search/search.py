#!/usr/bin/env python3
"""分池档位搜索：27 个候选指数，按原档位逻辑（30m 成交量 72-bar 斜率，14:30 取符号，lag 1）
分别对 mac 盘（mac top2）和 min 盘（min topN / skip2 版）的日收益做检验与排序。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path("/home/pl_ubuntu/my_quantproject/FactorResearch")
sys.path.insert(0, str(REPO / "src"))
OUT = REPO / "research" / "2026-12_pool_tier_search" / "result"
OUT.mkdir(parents=True, exist_ok=True)
LABEL = "ret_1445_next_1115"
EVAL0 = pd.Timestamp("2023-09-11")
IDXDIR = REPO / "data" / "curated" / "rq_pit"


def np_tier(vol: pd.Series) -> pd.Series:
    """原档位逻辑：72 根 30m 成交量线性回归斜率，14:30 取符号，shift(1)。"""
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = vol.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy()
    at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def nw_slope_t(y: np.ndarray, x: np.ndarray, lag: int = 20):
    """y ~ a + b·x 的 NW t（b 的 t 值）。"""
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


def main():
    # ---- legs ----
    sc = pd.read_parquet(REPO / "research/2026-12_v10_1/result/scores_v101.parquet",
                         columns=["date", "ticker", "pool", "v10_w0.25"])
    sc["date"] = pd.to_datetime(sc["date"])
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    m = sc.merge(lab, on=["date", "ticker"], how="left")
    m = m[m["date"] >= EVAL0].reset_index(drop=True)
    m["rk"] = m.groupby(["pool", "date"], observed=True)["v10_w0.25"].rank(ascending=False)
    dates = pd.DatetimeIndex(sorted(m["date"].unique()))
    legs = {
        "mac2": m[(m["pool"] == "mac") & (m["rk"] <= 2)],
        "min4": m[(m["pool"] == "min") & (m["rk"] <= 4)],
        "min10": m[(m["pool"] == "min") & (m["rk"] <= 10)],
        "min50": m[(m["pool"] == "min") & (m["rk"] <= 50)],
        "min10_skip2": m[(m["pool"] == "min") & (m["rk"] > 2) & (m["rk"] <= 12)],
        "min50_skip2": m[(m["pool"] == "min") & (m["rk"] > 2) & (m["rk"] <= 52)],
    }
    legser = {k: v.groupby("date")[LABEL].mean().reindex(dates) for k, v in legs.items()}
    print("legs:", {k: len(v.dropna()) for k, v in legser.items()}, "eval days", len(dates))

    # ---- tiers ----
    vol = pd.read_parquet(IDXDIR / "index_30m_volume.parquet")
    vol.index = pd.to_datetime(vol.index)
    oldvol = pd.read_parquet("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq/cn_index_30m_post_volume_20200101_20261214.parquet")
    oldvol.index = pd.to_datetime(oldvol.index)
    # 一致性：新拉的 399303 / 000300 vs 旧文件
    for c in ("399303.XSHE", "000300.XSHG"):
        a = vol[c].dropna(); b = oldvol[c].dropna()
        join = pd.concat([a, b], axis=1).dropna()
        print(f"consistency {c}: overlap {len(join)}, max|diff| {float((join.iloc[:,0]-join.iloc[:,1]).abs().max()):.3g}, "
              f"corr {join.corr().iloc[0,1]:.6f}")
    tiers = {}
    for c in vol.columns:
        t = np_tier(vol[c])
        tiers[c] = t.reindex(dates)
    T = pd.DataFrame(tiers)
    print("tier coverage (non-nan):", T.notna().sum().to_dict())
    # 与既有档位（399303 旧文件）一致性
    t_old = np_tier(oldvol["399303.XSHE"]).reindex(dates)
    print("399303 tier match old:", float((T["399303.XSHE"].fillna(-1) == t_old.fillna(-1)).mean()))

    # ---- evaluate each index x leg ----
    rows = []
    for c in T.columns:
        s = T[c].to_numpy()
        ok = ~np.isnan(s)
        for legname, r in legser.items():
            y = r.to_numpy()
            msk = ok & ~np.isnan(y)
            if msk.sum() < 100:
                continue
            ss, yy = s[msk], y[msk]
            n = len(yy); n1 = int((ss > 0.5).sum())
            if n1 < 20 or n - n1 < 20:
                continue
            r1 = yy[ss > 0.5]; r0 = yy[ss <= 0.5]
            mu1, mu0 = float(r1.mean()), float(r0.mean())
            b, t = nw_slope_t(yy, ss.astype(float))
            # tiered: 高景气日持有（96% 敞口）的毛收益序列
            tr = 0.96 * ss * yy
            ann = float(np.prod(1 + tr) ** (252 / n) - 1)
            sd = float(tr.std(ddof=1))
            sh = float(ann / (sd * np.sqrt(252))) if sd > 0 else np.nan
            nav = np.cumprod(1 + tr)
            mdd = float((nav / np.maximum.accumulate(nav) - 1).min())
            rows.append({"index": c, "leg": legname, "n": n, "hi_pct": round(n1 / n * 100, 1),
                         "mu_hi_bp": round(mu1 * 1e4, 2), "mu_lo_bp": round(mu0 * 1e4, 2),
                         "spread_bp": round((mu1 - mu0) * 1e4, 2), "t_nw": round(t, 2),
                         "tiered_ann_pct": round(ann * 100, 2), "tiered_sharpe": round(sh, 2),
                         "tiered_mdd_pct": round(mdd * 100, 2)})
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "tier_search.csv", index=False)
    print("rows:", len(out))

    # ---- 展示 ----
    for leg in ["mac2", "min10", "min50", "min4", "min10_skip2", "min50_skip2"]:
        d = out[out["leg"] == leg].sort_values("t_nw", ascending=False)
        print(f"\n=== {leg}：按 spread t 降序（前 12 + 399303 位置） ===")
        print(d.head(12)[["index", "hi_pct", "mu_hi_bp", "mu_lo_bp", "spread_bp", "t_nw",
                          "tiered_ann_pct", "tiered_sharpe", "tiered_mdd_pct"]].to_string(index=False))
        cur = d[d["index"] == "399303.XSHE"]
        print("  399303 当前档位:", cur[["hi_pct", "spread_bp", "t_nw", "tiered_ann_pct", "tiered_sharpe"]].round(2).to_dict("records"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
