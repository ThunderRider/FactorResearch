#!/usr/bin/env python3
"""头部收益分布 + 换手率能否加到 V10 上（快速初步）。"""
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


def metrics(s, tier, scorecol, n_min):
    s = s.copy()
    s["rk"] = s.groupby(["pool", "date"], observed=True)[scorecol].rank(ascending=False)
    picks = s[((s["pool"] == "mac") & (s["rk"] <= N_MAC)) | ((s["pool"] == "min") & (s["rk"] <= n_min))]
    eq = picks.groupby("date")[LABEL].mean()
    mult = tier.reindex(eq.index); expo = BUDGET * mult
    w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                     / picks.groupby("date")["ticker"].transform("size").to_numpy())
    wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
    traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
    net = (eq * expo - 0.001 * traded.reindex(eq.index).fillna(0.0)).dropna()
    hi = (mult > 0.5).fillna(False)
    unit = eq[hi].dropna()
    nav = (1 + net).cumprod(); ann = float(nav.iloc[-1] ** (252 / len(net)) - 1)
    sd = float(net.std(ddof=1))
    k5 = net.sort_values(ascending=False).iloc[5:]
    ann5 = float((1 + k5).prod() ** (252 / len(k5)) - 1)
    return dict(unit_bp=round(float(unit.mean()) * 1e4, 2), unit_t=round(newey_west_t(unit, 20), 2),
                net=round(ann * 100, 2), sharpe=round(ann / (sd * np.sqrt(252)), 2) if sd else np.nan,
                mdd=round(float((nav / nav.cummax() - 1).min()) * 100, 2), drop5=round(ann5 * 100, 2))


def main():
    sc = pd.read_parquet(HERE / "result" / "v10_scores.parquet")
    sc["date"] = pd.to_datetime(sc["date"])
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", "tradable", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    d = sc.merge(lab, on=["date", "ticker"], how="left")
    d = d[d[LABEL].notna() & (d["date"] >= pd.Timestamp("2023-09-11"))].copy()
    mn = d[d["pool"] == "min"].copy()
    mn["rk"] = mn.groupby("date")["v10_w0.25"].rank(ascending=False)

    print("=== A. 头部日收益分布（min 池，按 V10 排名）===")
    for name, lo, hi in [("top4", 1, 4), ("rank5-10", 5, 10), ("rank11-50", 11, 50), ("rank51-200", 51, 200)]:
        x = mn[(mn["rk"] >= lo) & (mn["rk"] <= hi)]
        ser = x.groupby("date")[LABEL].mean().dropna()
        print(f"{name:10s}: mean={ser.mean()*1e4:7.2f}bp  median={ser.median()*1e4:7.2f}bp  "
              f"std={ser.std()*1e4:6.1f}  p5={ser.quantile(0.05)*1e4:7.1f}  "
              f"win%={(ser > 0).mean()*100:4.1f}  < -9.8%:{(ser < -0.098).mean()*100:.2f}%")
    print("top4 剔除最差 5% 天后:", round(mn[(mn["rk"] <= 4)].groupby("date")[LABEL].mean().dropna().quantile(0.95) * 1e4, 1), "bp (95分位)")

    print("\n=== B. 换手率因子（sign=-1）加到 V10 的快速测试 ===")
    dates = pd.DatetimeIndex(sorted(d["date"].unique())); tickers = pd.Index(sorted(d["ticker"].unique()))
    ti = {t: i for i, t in enumerate(tickers)}; di = {x: i for i, x in enumerate(dates)}
    mc = pd.read_parquet(DATA / "cn_stock_market_cap_20200101_20261214.parquet"); mc.index = pd.to_datetime(mc.index)
    tt = pd.read_parquet(DATA / "cn_stock_total_turnover_20200101_20261214.parquet"); tt.index = pd.to_datetime(tt.index)
    turn = (tt.reindex(index=dates, columns=tickers).to_numpy("float32")
            / mc.reindex(index=dates, columns=tickers).to_numpy("float32"))
    tp = np.full_like(turn, np.nan); tp[1:] = turn[:-1]
    ii = d["date"].map(di).to_numpy(int); jj = d["ticker"].map(ti).to_numpy(int)
    d["turn"] = tp[ii, jj]
    d["turn"] = -d["turn"]
    # 截面 z
    d["zt"] = np.nan
    for code in ("mac", "min"):
        m = d["pool"] == code
        g = d[m].groupby("date")["turn"]
        d.loc[m, "zt"] = ((d.loc[m, "turn"] - g.transform("mean")) / g.transform("std")).clip(-3, 3)
    # 对 v10 残差化
    d["res_t"] = np.nan
    for code in ("mac", "min"):
        m = d["pool"] == code
        for dt, x in d[m].groupby("date"):
            ok = x["zt"].notna() & x["v10_w0.25"].notna()
            if ok.sum() < 30:
                continue
            X = np.column_stack([np.ones(ok.sum()), x.loc[ok, "v10_w0.25"].to_numpy(float)])
            y = x.loc[ok, "zt"].to_numpy(float)
            beta, *_ = np.linalg.lstsq(X, y, rcond=None)
            r = y - X @ beta
            r = r / (r.std() + 1e-12)
            idx = x.index[ok]
            d.loc[idx, "res_t"] = r
    d["v10_t025"] = d["v10_w0.25"] + 0.25 * d["res_t"]
    d["v10_t050"] = d["v10_w0.25"] + 0.50 * d["res_t"]
    # IC
    for k in ("v10_w0.25", "v10_t025", "v10_t050"):
        sub = d[d["pool"] == "min"]
        a = sub.pivot_table(index="date", columns="ticker", values=k, aggfunc="first")
        b = sub.pivot_table(index="date", columns="ticker", values=LABEL, aggfunc="first")
        valid = a.notna() & b.notna()
        ra = a.where(valid).rank(axis=1); rb = b.where(valid).rank(axis=1)
        n = valid.sum(axis=1); nn = n.where(n > 0)
        ma, mb = ra.sum(axis=1) / nn, rb.sum(axis=1) / nn
        cov = (ra * rb).sum(axis=1) / nn - ma * mb
        va = (ra * ra).sum(axis=1) / nn - ma ** 2
        vb = (rb * rb).sum(axis=1) / nn - mb ** 2
        covn = cov.to_numpy(float); van = va.to_numpy(float); vbn = vb.to_numpy(float)
        with np.errstate(invalid="ignore", divide="ignore"):
            ic = pd.Series(covn / np.sqrt(van * vbn), index=cov.index)
        ic = ic.where(n >= 30).dropna()
        print(f"IC(min 1115) {k}: {ic.mean():.5f}  t={newey_west_t(ic, 20):.2f}")

    tier = tier_mult()
    for k in ("v10_w0.25", "v10_t025", "v10_t050"):
        for n_min in (4, 10, 50):
            print(f"{k:10s} N={n_min:2d}: {metrics(d[d[k].notna()], tier, k, n_min)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
