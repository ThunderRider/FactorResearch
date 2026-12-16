#!/usr/bin/env python3
"""检验 (a) 换手率因子；(b) 头部差是否由极端超跌导致（剔除 ret_20d<-30% 再选）。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path("/home/pl_ubuntu/my_quantproject/FactorResearch/research/2026-12_asof1430_v10")
REPO = Path("/home/pl_ubuntu/my_quantproject/FactorResearch")
sys.path.insert(0, str(REPO / "src"))
from factorlab.eval.ic import newey_west_t  # noqa: E402

DATA = Path("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq")
LABEL = "ret_1445_next_1115"
BUDGET, N_MAC = 0.96, 2


def tier_mult():
    v = pd.read_parquet(DATA / "cn_index_30m_post_volume_20200101_20261214.parquet")["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy(); at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def rank_ic_series(A, B, mask):
    valid = mask & np.isfinite(A) & np.isfinite(B)
    ra = pd.DataFrame(np.where(valid, A, np.nan)).rank(axis=1).to_numpy(float)
    rb = pd.DataFrame(np.where(valid, B, np.nan)).rank(axis=1).to_numpy(float)
    n = valid.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        ma = np.nansum(ra, 1) / n; mb = np.nansum(rb, 1) / n
        cov = np.nansum(ra * rb, 1) / n - ma * mb
        va = np.nansum(ra * ra, 1) / n - ma ** 2
        vb = np.nansum(rb * rb, 1) / n - mb ** 2
        ic = cov / np.sqrt(va * vb)
    return pd.Series(np.where(n >= 30, ic, np.nan), index=pd.DatetimeIndex(DATES))


def metrics(picks, tier):
    eq = picks.groupby("date")[LABEL].mean()
    mult = tier.reindex(eq.index); expo = BUDGET * mult
    w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                     / picks.groupby("date")["ticker"].transform("size").to_numpy())
    wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
    traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
    net = (eq * expo - 0.001 * traded.reindex(eq.index).fillna(0.0)).dropna()
    hi = (mult > 0.5).fillna(False)
    unit = eq[hi].dropna()
    nav = (1 + net).cumprod()
    ann = float(nav.iloc[-1] ** (252 / len(net)) - 1)
    sd = float(net.std(ddof=1))
    k5 = net.sort_values(ascending=False).iloc[5:]
    ann5 = float((1 + k5).prod() ** (252 / len(k5)) - 1)
    return dict(unit_bp=round(float(unit.mean()) * 1e4, 2), unit_t=round(newey_west_t(unit, 20), 2),
                net=round(ann * 100, 2), sharpe=round(ann / (sd * np.sqrt(252)), 2) if sd else np.nan,
                mdd=round(float((nav / nav.cummax() - 1).min()) * 100, 2), drop5=round(ann5 * 100, 2))


def main():
    global DATES
    sc = pd.read_parquet(HERE / "result" / "v10_scores.parquet")
    sc["date"] = pd.to_datetime(sc["date"])
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", "tradable", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    new = pd.read_parquet(REPO / "research/2026-12_asof1430/result/asof1430_ext.parquet",
                          columns=["date", "ticker", "ret_20d"])
    new["date"] = pd.to_datetime(new["date"]).dt.normalize()
    d = sc.merge(lab, on=["date", "ticker"], how="left").merge(new, on=["date", "ticker"], how="left")
    d = d[d[LABEL].notna() & (d["date"] >= pd.Timestamp("2023-09-11"))].copy()

    # 换手率 = 成交额 / 市值（前一日值，as-of 14:30 可取）
    dates = pd.DatetimeIndex(sorted(d["date"].unique()))
    tickers = pd.Index(sorted(d["ticker"].unique()))
    DATES = dates
    def wide(f):
        return f.reindex(index=dates, columns=tickers).to_numpy("float32")
    mc = pd.read_parquet(DATA / "cn_stock_market_cap_20200101_20261214.parquet"); mc.index = pd.to_datetime(mc.index)
    tt = pd.read_parquet(DATA / "cn_stock_total_turnover_20200101_20261214.parquet"); tt.index = pd.to_datetime(tt.index)
    mca = wide(mc); tta = wide(tt)
    turn = tta / mca
    turn_prev = np.full_like(turn, np.nan); turn_prev[1:] = turn[:-1]
    turn_ma20 = np.full_like(turn_prev, np.nan)
    s = pd.DataFrame(turn_prev)
    turn_ma20 = s.rolling(20, min_periods=10).mean().to_numpy("float32")
    # 拼回 long
    ti = {t: i for i, t in enumerate(tickers)}
    di = {x: i for i, x in enumerate(dates)}
    ii = d["date"].map(di).to_numpy(int); jj = d["ticker"].map(ti).to_numpy(int)
    d["turn"] = turn_prev[ii, jj]
    d["turn20"] = turn_ma20[ii, jj]

    mask_min = np.zeros((len(dates), len(tickers)), bool)
    sub = d[d["pool"] == "min"]
    mask_min[sub["date"].map(di).to_numpy(int), sub["ticker"].map(ti).to_numpy(int)] = True
    Y = wide(lab.pivot_table(index="date", columns="ticker", values=LABEL, aggfunc="first"))
    Tr = wide(d.pivot_table(index="date", columns="ticker", values="turn", aggfunc="first"))
    T20 = wide(d.pivot_table(index="date", columns="ticker", values="turn20", aggfunc="first"))
    Tr = np.where(mask_min, Tr, np.nan); T20 = np.where(mask_min, T20, np.nan)
    for nm, A in [("turn_prev", Tr), ("turn20", T20)]:
        ic = rank_ic_series(A, Y, mask_min & np.isfinite(Y)).loc["2023-09-11":]
        print(f"IC {nm} (min 1115): mean={ic.mean():.5f}  t={newey_west_t(ic, 20):.2f}")

    print("\n=== 换手率与头部的关系 ===")
    for nm, sub in [("top4", d[(d["pool"] == "min")].groupby("date", group_keys=False).apply(lambda x: x.nlargest(4, "v10_w0.25"))),
                    ("all min", d[d["pool"] == "min"])]:
        print(f"{nm}: turn={sub['turn'].mean():.4f}  turn20={sub['turn20'].mean():.4f}")

    print("\n=== 剔除极端超跌(ret_20d < -30%) 后再选 top N ===")
    tier = tier_mult()
    for label, df in [("baseline", d), ("exclude ret20<-0.30", d[~(d["ret_20d"] < -0.30)])]:
        s = df[df["v10_w0.25"].notna()].copy()
        s["rk"] = s.groupby(["pool", "date"], observed=True)["v10_w0.25"].rank(ascending=False)
        for n_min in (4, 10, 50):
            picks = s[((s["pool"] == "mac") & (s["rk"] <= 2)) | ((s["pool"] == "min") & (s["rk"] <= n_min))]
            print(f"{label:22s} N={n_min:2d}: {metrics(picks, tier)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
