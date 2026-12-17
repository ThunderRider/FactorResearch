#!/usr/bin/env python3
"""分池档位：IS/OOS 稳定性 + 组合层预览（V10 base 2腿，每腿 96%×tier_leg/(2+N) 权重）。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path("/home/pl_ubuntu/my_quantproject/FactorResearch")
sys.path.insert(0, str(REPO / "src"))
OUT = REPO / "research" / "2026-12_pool_tier_search" / "result"
LABEL = "ret_1445_next_1115"
EVAL0, SPLIT, OOS0 = pd.Timestamp("2023-09-11"), pd.Timestamp("2024-12-31"), pd.Timestamp("2025-07-03")
IDXDIR = REPO / "data" / "curated" / "rq_pit"


def np_tier(vol: pd.Series) -> pd.Series:
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = vol.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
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

    legs = {"mac2": m[(m["pool"] == "mac") & (m["rk"] <= 2)],
            "min4": m[(m["pool"] == "min") & (m["rk"] <= 4)],
            "min10": m[(m["pool"] == "min") & (m["rk"] <= 10)],
            "min50": m[(m["pool"] == "min") & (m["rk"] <= 50)]}

    vol = pd.read_parquet(IDXDIR / "index_30m_volume.parquet"); vol.index = pd.to_datetime(vol.index)
    T = pd.DataFrame({c: np_tier(vol[c]).reindex(dates) for c in vol.columns})

    # ---- 1) IS/OOS 稳定性：关键候选 ----
    cand = ["399101.XSHE", "399102.XSHE", "932000.INDX", "399106.XSHE", "399303.XSHE",
            "000852.XSHG", "399005.XSHE", "399006.XSHE", "000300.XSHG", "399905.XSHE"]
    rows = []
    for c in cand:
        s = T[c].to_numpy()
        for legname, d in legs.items():
            r = d.groupby("date")[LABEL].mean().reindex(dates)
            y = r.to_numpy()
            for per, a, b in [("IS", EVAL0, SPLIT), ("OOS", OOS0, pd.Timestamp("2026-12-14"))]:
                msk = (dates >= a) & (dates <= b) & ~np.isnan(y) & ~np.isnan(s)
                ss, yy = s[msk], y[msk]
                if (ss > 0.5).sum() < 10:
                    continue
                b1, t1 = nw_b(yy, ss)
                r1 = yy[ss > 0.5]; r0 = yy[ss <= 0.5]
                rows.append({"index": c, "leg": legname, "period": per,
                             "n_hi": int((ss > 0.5).sum()), "spread_bp": round((r1.mean() - r0.mean()) * 1e4, 2),
                             "t_nw": round(t1, 2)})
    sio = pd.DataFrame(rows)
    sio.to_csv(OUT / "tier_is_oos.csv", index=False)
    print("=== IS / OOS 稳定性（spread_bp / t_nw）===")
    for leg in ["mac2", "min10", "min50"]:
        x = sio[sio["leg"] == leg].pivot_table(index="index", columns="period", values=["spread_bp", "t_nw"])
        print(f"\n-- {leg} --")
        print(x.round(2).to_string())

    # ---- 2) 组合层预览：分池档位 ----
    BUDGET, COST = 0.96, 0.001
    tier = {c: T[c].reindex(dates).fillna(0.0).to_numpy() for c in T.columns}

    def portfolio(mac_idx, min_idx, n_min):
        # 选股：mac top2 + min topN（V10 得分）
        sel = m[((m["pool"] == "mac") & (m["rk"] <= 2)) |
                ((m["pool"] == "min") & (m["rk"] <= n_min))].copy()
        pdate = pd.DatetimeIndex(sorted(sel["date"].unique()))
        tmap_mac = pd.Series(tier[mac_idx], index=dates).reindex(pdate).fillna(0.0)
        tmap_min = pd.Series(tier[min_idx], index=dates).reindex(pdate).fillna(0.0)
        sel["t"] = np.where(sel["pool"] == "mac", sel["date"].map(tmap_mac), sel["date"].map(tmap_min))
        sel["w"] = BUDGET * sel["t"] / (2 + n_min)
        wp = sel.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
        wp = wp.reindex(index=dates).fillna(0.0)
        r = sel.pivot_table(index="date", columns="ticker", values=LABEL, aggfunc="first")
        r = r.reindex(index=dates, columns=wp.columns).fillna(0.0)
        eq = (wp * r).sum(axis=1)
        traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
        net = (eq - COST * traded).dropna()
        expo = wp.sum(axis=1)
        return net, expo

    def st(net, expo, a, b):
        s = net[(net.index >= a) & (net.index <= b)]
        if len(s) < 10:
            return {}
        nav = (1 + s).cumprod()
        ann = float(nav.iloc[-1] ** (252 / len(s)) - 1)
        sd = float(s.std(ddof=1))
        k5 = s.sort_values(ascending=False).iloc[5:]
        ann5 = float((1 + k5).prod() ** (252 / len(k5)) - 1)
        return {"net_ann": round(ann * 100, 2), "sharpe": round(ann / (sd * np.sqrt(252)), 2),
                "mdd": round(float((nav / nav.cummax() - 1).min()) * 100, 2), "drop5": round(ann5 * 100, 2),
                "expo_avg": round(float(expo.reindex(s.index).mean()), 3)}

    pairs = [("399303.XSHE", "399303.XSHE"),  # 当前单档位
             ("399101.XSHE", "932000.INDX"), ("399101.XSHE", "399101.XSHE"),
             ("399102.XSHE", "932000.INDX"), ("399102.XSHE", "399102.XSHE"),
             ("399101.XSHE", "399303.XSHE"), ("399101.XSHE", "399102.XSHE"),
             ("399106.XSHE", "932000.INDX"), ("399303.XSHE", "932000.INDX")]
    rows = []
    for mi, ni in pairs:
        for n_min in (4, 10, 50):
            net, expo = portfolio(mi, ni, n_min)
            for per, a, b in [("full", EVAL0, pd.Timestamp("2026-12-14")), ("IS", EVAL0, SPLIT),
                              ("OOS", OOS0, pd.Timestamp("2026-12-14"))]:
                x = st(net, expo, a, b)
                if x:
                    rows.append({"mac_idx": mi, "min_idx": ni, "n_min": n_min, "period": per, **x})
    pv = pd.DataFrame(rows)
    pv.to_csv(OUT / "pool_tier_preview.csv", index=False)
    print("\n=== 组合预览（V10 base，每腿 96%×tier_leg/(2+N)；净年化 % / Sharpe / 剔5天）===")
    for per in ("full", "IS", "OOS"):
        print(f"\n-- {per} --")
        print(pv[pv["period"] == per].pivot_table(index=["mac_idx", "min_idx"], columns="n_min",
                                                   values=["net_ann", "sharpe", "drop5"]).round(2).to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
