#!/usr/bin/env python3
"""V10.1 = V10 + 基本面头部过滤(亏损/高估) + 14:30 涨停过滤 (+ BP/EP 残差叠加，若过门4)。

同时完成：
  Step 1: BP/EP 的门 4（保留率）与门 5（独立组合 + 头部过滤）；
  Step 2: 9:25 集合竞价特征（竞价涨幅/竞价量比/竞价金额占比）IC 与门 4。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path("/home/pl_ubuntu/my_quantproject/FactorResearch")
sys.path.insert(0, str(REPO / "src"))
from factorlab.eval.ic import newey_west_t  # noqa: E402

DATA = Path("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq")
PIT = REPO / "data" / "curated" / "rq_pit"
RES = REPO / "research" / "2026-12_v10_1" / "result"
RES.mkdir(parents=True, exist_ok=True)
LABEL = "ret_1445_next_1115"
JUDGE = pd.Timestamp("2023-09-11")
COST, BUDGET, N_MAC = 0.001, 0.96, 2


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def tier_mult():
    v = pd.read_parquet(DATA / "cn_index_30m_post_volume_20200101_20261214.parquet")["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy()
    at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def ic_of(df, col, pool="min", label=LABEL):
    sub = df[df["pool"] == pool][["date", "ticker", col, label]].dropna()
    if len(sub) == 0:
        return pd.Series(dtype=float)
    A = sub.pivot_table(index="date", columns="ticker", values=col, aggfunc="first")
    B = sub.pivot_table(index="date", columns="ticker", values=label, aggfunc="first")
    valid = A.notna() & B.notna()
    ra = A.where(valid).rank(axis=1); rb = B.where(valid).rank(axis=1)
    n = valid.sum(axis=1); nn = n.where(n > 0)
    ma, mb = ra.sum(axis=1) / nn, rb.sum(axis=1) / nn
    cov = (ra * rb).sum(axis=1) / nn - ma * mb
    va = (ra * ra).sum(axis=1) / nn - ma ** 2
    vb = (rb * rb).sum(axis=1) / nn - mb ** 2
    with np.errstate(invalid="ignore", divide="ignore"):
        ic = pd.Series(cov.to_numpy(float) / np.sqrt(va.to_numpy(float) * vb.to_numpy(float)),
                       index=cov.index)
    return ic.where(n >= 30).dropna().loc[JUDGE:]


def residualize(df, col, ctrls, min_names=30, clip=3.0):
    out = np.full(len(df), np.nan, dtype="float32")
    for _, x in df.groupby(["pool", "date"], sort=False):
        ok = x[col].notna() & x[ctrls].notna().all(axis=1)
        n = int(ok.sum())
        if n < min_names:
            continue
        X = np.column_stack([np.ones(n)] + [x.loc[ok, c].to_numpy(float) for c in ctrls])
        y = x.loc[ok, col].to_numpy(float)
        beta, *_ = np.linalg.lstsq(X, y, rcond=None)
        r = y - X @ beta
        sd = r.std()
        if sd <= 0:
            continue
        out[x.index[ok]] = np.clip(r / sd, -clip, clip)
    return pd.Series(out, index=df.index)


def pf_metrics(m, score, n_min, exclude=None, cost=COST, tier=None):
    d = m[m[score].notna()].copy()
    if exclude is not None:
        d = d[~exclude.reindex(d.index).fillna(False).to_numpy()]
    d = d[d[LABEL].notna()].copy()
    d = d[d["date"] >= JUDGE].copy()
    d["rk"] = d.groupby(["pool", "date"], observed=True)[score].rank(ascending=False)
    picks = d[((d["pool"] == "mac") & (d["rk"] <= N_MAC))
              | ((d["pool"] == "min") & (d["rk"] <= n_min))]
    if len(picks) == 0:
        return {}
    eq = picks.groupby("date")[LABEL].mean()
    mult = tier.reindex(eq.index)
    expo = BUDGET * mult
    w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                     / picks.groupby("date")["ticker"].transform("size").to_numpy())
    wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
    traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
    net = (eq * expo - cost * traded.reindex(eq.index).fillna(0.0)).dropna()
    hi = (mult > 0.5).fillna(False)
    unit = eq[hi].dropna()
    tau = float(((traded / 2) / expo.reindex(traded.index).replace(0.0, np.nan)).mean())
    nav = (1 + net).cumprod()
    ann = float(nav.iloc[-1] ** (252 / len(net)) - 1)
    sd = float(net.std(ddof=1))
    k5 = net.sort_values(ascending=False).iloc[5:]
    ann5 = float((1 + k5).prod() ** (252 / len(k5)) - 1)
    cal = pd.DatetimeIndex(sorted(eq.index))
    oos_start = cal[int(cal.searchsorted(pd.Timestamp("2024-12-31"))) + 120]
    o = net.loc[oos_start:]
    o_ann = float((1 + o).prod() ** (252 / len(o)) - 1) if len(o) > 20 else np.nan
    return dict(unit_bp=round(float(unit.mean()) * 1e4, 2),
                unit_t=round(float(newey_west_t(unit, 20)), 2),
                tau=round(tau, 3), net_ann=round(ann * 100, 2),
                sharpe=round(ann / (sd * np.sqrt(252)), 2) if sd else np.nan,
                mdd=round(float((nav / nav.cummax() - 1).min()) * 100, 2),
                drop5=round(ann5 * 100, 2),
                oos=round(o_ann * 100, 2) if np.isfinite(o_ann) else np.nan,
                n_days=len(net))


def main():
    t0 = time.time()
    log("加载 v10 scores + labels ...")
    sc = pd.read_parquet(REPO / "research/2026-12_asof1430_v10/result/v10_scores.parquet",
                         columns=["date", "ticker", "pool", "v8", "v10_w0.25", "v10_w0.5"])
    sc["date"] = pd.to_datetime(sc["date"])
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    m = sc.merge(lab, on=["date", "ticker"], how="left")
    dates = pd.DatetimeIndex(sorted(m["date"].unique()))
    tickers = pd.Index(sorted(m["ticker"].unique()))
    log(f"  {m.shape}, {len(dates)} dates x {len(tickers)} tickers")

    # ---- 控制变量字段 ----
    log("合并 asof 字段/日频 extras/竞价/14:30 收盘/市值/财务 ...")
    asof = pd.read_parquet(REPO / "research/2026-12_asof1430/result/asof1430_ext.parquet",
                           columns=["date", "ticker", "vol_ratio", "amihud_1430", "ret_20d",
                                    "log_amt20_1430", "vol_20d_1430"])
    asof["date"] = pd.to_datetime(asof["date"]).dt.normalize()
    asof = asof[asof["date"].isin(dates)]
    m = m.merge(asof, on=["date", "ticker"], how="left")
    del asof

    ex = pd.read_parquet(PIT / "daily_extras.parquet")
    ex["date"] = pd.to_datetime(ex["date"]); ex["order_book_id"] = ex["order_book_id"].astype(str)
    ex = ex.rename(columns={"order_book_id": "ticker"})
    m = m.merge(ex[["date", "ticker", "prev_close", "limit_up", "limit_down", "num_trades"]],
                on=["date", "ticker"], how="left")
    del ex

    au = pd.read_parquet(PIT / "open_auction.parquet")
    au["date"] = pd.to_datetime(au["date"]); au["order_book_id"] = au["order_book_id"].astype(str)
    au = au.rename(columns={"order_book_id": "ticker"})
    m = m.merge(au, on=["date", "ticker"], how="left")
    av = au.pivot(index="date", columns="ticker", values="auction_volume").reindex(index=dates, columns=tickers)
    av.index.name = "date"; av.columns.name = "ticker"
    avr = (av / av.shift(1).rolling(20, min_periods=10).mean()).stack().rename("auc_vr").reset_index()
    m = m.merge(avr, on=["date", "ticker"], how="left")
    del au, av, avr

    cl30 = pd.read_parquet(DATA / "cn_stock_30m_post_close_20200101_20261214.parquet")
    cl30.index = pd.to_datetime(cl30.index)
    cl30 = cl30[cl30.index.strftime("%H:%M") == "14:30"].reindex(index=dates, columns=tickers)
    cl30.index.name = "date"; cl30.columns.name = "ticker"
    m = m.merge(cl30.stack().rename("close_1430").reset_index(), on=["date", "ticker"], how="left")
    del cl30

    mc = pd.read_parquet(DATA / "cn_stock_market_cap_20200101_20261214.parquet")
    mc.index = pd.to_datetime(mc.index)
    mc = mc.reindex(index=dates, columns=tickers).shift(1)
    mc.index.name = "date"; mc.columns.name = "ticker"
    m = m.merge(mc.stack().rename("mktcap").reset_index(), on=["date", "ticker"], how="left")
    del mc
    log(f"  merge 基础字段完成 ({time.time()-t0:.0f}s)")

    # ---- PIT 财务 → ep / bp ----
    log("PIT 财务 ...")
    fin = pd.read_parquet(PIT / "financials_pit.parquet")
    fin = fin.sort_values(["order_book_id", "quarter", "info_date"])
    f = fin.drop_duplicates(["order_book_id", "quarter"], keep="first").copy()
    f["year"] = f["quarter"].astype(str).str[:4].astype(int)
    f["qnum"] = f["quarter"].astype(str).str[-1].astype(int)
    f = f.sort_values(["order_book_id", "year", "qnum"]).reset_index(drop=True)
    g = f.groupby("order_book_id", sort=False)
    for col in ["revenue", "net_profit", "gross_profit", "cash_flow_from_operating_activities"]:
        prev = g[col].shift(1)
        same_year = g["year"].shift(1) == f["year"]
        f[col + "_sq"] = np.where(f["qnum"] == 1, f[col], np.where(same_year, f[col] - prev, np.nan))
    g = f.groupby("order_book_id", sort=False)
    for col in ["revenue", "net_profit", "gross_profit", "cash_flow_from_operating_activities"]:
        f[col + "_ttm"] = g[col + "_sq"].rolling(4, min_periods=4).sum().reset_index(level=0, drop=True)
    f["avail"] = f["info_date"] + pd.Timedelta(days=1)
    f2 = f[["order_book_id", "avail", "revenue_ttm", "net_profit_ttm", "gross_profit_ttm",
            "cash_flow_from_operating_activities_ttm", "total_assets", "total_equity",
            "total_liabilities"]].rename(columns={"order_book_id": "ticker", "avail": "date"})
    f2["ticker"] = f2["ticker"].astype(str)
    m["ticker"] = m["ticker"].astype(str)
    m = m.sort_values(["date", "ticker"])
    f2 = f2.sort_values(["date", "ticker"])
    m = pd.merge_asof(m, f2, on="date", by="ticker", direction="backward")
    del fin, f, f2
    log(f"  PIT 财务 merge 完成 ({time.time()-t0:.0f}s)")

    # ---- 派生 ----
    m["ep"] = m["net_profit_ttm"] / m["mktcap"]
    m["bp"] = m["total_equity"] / m["mktcap"]
    m["auc_ret"] = m["auction_open"] / m["prev_close"] - 1.0
    m["auc_amt"] = m["auction_turnover"] / m["mktcap"]
    m["lim_up"] = (m["close_1430"] >= (m["limit_up"] - 1e-3)).fillna(False)
    m["lim_dn"] = (m["close_1430"] <= (m["limit_down"] + 1e-3)).fillna(False)
    m["loss"] = (m["net_profit_ttm"] < 0).fillna(False)

    # 控制变量 z
    g = m.groupby(["pool", "date"])
    for c in ["vol_ratio", "amihud_1430", "ret_20d", "log_amt20_1430", "vol_20d_1430"]:
        m["z_" + c] = ((m[c] - g[c].transform("mean")) / g[c].transform("std")).clip(-3, 3)
    m["v8_raw"] = -m["z_vol_ratio"] + m["z_amihud_1430"] - m["z_ret_20d"]
    m["bp_pct"] = m.groupby(["pool", "date"])["bp"].rank(pct=True)
    m["exp"] = (m["bp_pct"] < 0.2).fillna(False)     # 最贵 20%
    m["head"] = m["loss"] | m["exp"]
    log(f"  派生完成 ({time.time()-t0:.0f}s)")

    # ---- 门 3 / 门 4：新信号 ----
    print("\n=== 门 3/4：新信号（min 池 1115）===")
    ctrls = ["v8_raw", "z_log_amt20_1430", "z_vol_20d_1430"]
    rows = []
    for fac in ["bp", "ep", "auc_ret", "auc_vr", "auc_amt"]:
        gg = m.groupby(["pool", "date"])[fac]
        z = ((m[fac] - gg.transform("mean")) / gg.transform("std")).clip(-3, 3)
        m["z_" + fac] = z
        ic_raw = ic_of(m, "z_" + fac)
        sign = 1.0 if ic_raw.mean() >= 0 else -1.0
        m["s_" + fac] = z * sign
        res = residualize(m, "s_" + fac, ctrls)
        m["r_" + fac] = res
        ic_res = ic_of(m, "r_" + fac)
        rows.append({"factor": fac, "sign": sign,
                     "raw_ic": round(float(ic_raw.mean()), 5),
                     "raw_t": round(float(newey_west_t(ic_raw, 20)), 2),
                     "res_ic": round(float(ic_res.mean()), 5),
                     "res_t": round(float(newey_west_t(ic_res, 20)), 2),
                     "retention": round(float(ic_res.mean()) / float(ic_raw.mean()), 3) if ic_raw.mean() else np.nan,
                     "pass60": bool(ic_res.mean() / ic_raw.mean() >= 0.6) if ic_raw.mean() else False})
    g4 = pd.DataFrame(rows).sort_values("retention", ascending=False)
    g4.to_csv(RES / "v101_gate4.csv", index=False)
    print(g4.to_string(index=False))
    print(f"  lim_up 占比(全样本): {m['lim_up'].mean():.4f}  lim_dn: {m['lim_dn'].mean():.4f}  loss: {m['loss'].mean():.4f}  exp: {m['exp'].mean():.4f}")

    # ---- 门 5：过滤器 & 独立因子 ----
    tier = tier_mult()
    print("\n=== 门 5：V10 + 各过滤器（N=4 / N=50）===")
    variant_defs = {
        "v10_base": (None, None),
        "F_LOSS": (m["loss"], None),
        "F_EXP": (m["exp"], None),
        "F_HEAD": (m["head"], None),
        "F_LIMIT": (m["lim_up"], None),
        "F_HEAD+LIMIT": (m["head"] | m["lim_up"], None),
    }
    out_rows = []
    for name, (excl, _) in variant_defs.items():
        for n_min in (4, 10, 50):
            mm = pf_metrics(m, "v10_w0.25", n_min, exclude=excl, tier=tier)
            out_rows.append({"variant": name, "n_min": n_min, **mm})
    flt = pd.DataFrame(out_rows)
    flt.to_csv(RES / "v101_filters.csv", index=False)
    print(flt.to_string(index=False))

    # BP/EP 独立组合（门 5）
    print("\n=== 门 5：BP / EP 独立作为得分（只做趋势参考）===")
    ind = []
    for fac in ["bp", "ep"]:
        for n_min in (4, 10, 50):
            mm = pf_metrics(m, fac, n_min, tier=tier)
            ind.append({"factor": fac, "n_min": n_min, **mm})
    print(pd.DataFrame(ind).to_string(index=False))

    # ---- 残差叠加 ----
    print("\n=== 残差叠加：V10 + 0.25×残差 ===")
    m["v10_bp"] = m["v10_w0.25"] + 0.25 * m["r_bp"]
    m["v10_ep"] = m["v10_w0.25"] + 0.25 * m["r_ep"]
    m["v10_bp_ep"] = m["v10_w0.25"] + 0.25 * (m["r_bp"] + m["r_ep"]) / 2
    m["v10_auc"] = m["v10_w0.25"] + 0.25 * m["r_auc_ret"]
    for col in ["v10_w0.25", "v10_bp", "v10_ep", "v10_bp_ep", "v10_auc"]:
        ic = ic_of(m, col)
        print(f"  IC(min 1115) {col}: {ic.mean():.5f} (t {newey_west_t(ic, 20):.2f})")

    # ---- V10.1 候选 ----
    print("\n=== V10.1 候选（过滤 + 可选残差）===")
    v101 = []
    cand = [
        ("V10.1a = V10 + F_HEAD+LIMIT", "v10_w0.25", m["head"] | m["lim_up"]),
        ("V10.1b = V10 + F_HEAD+LIMIT + bp残差", "v10_bp", m["head"] | m["lim_up"]),
        ("V10.1c = V10 + F_HEAD+LIMIT + bp&ep残差", "v10_bp_ep", m["head"] | m["lim_up"]),
        ("V10.1d = V10 + F_LOSS+LIMIT + bp&ep残差", "v10_bp_ep", m["loss"] | m["lim_up"]),
        ("V10.1e = V10 + auc_ret残差", "v10_auc", None),
        ("V10.1f = V10 + auc_ret残差 + F_EXP", "v10_auc", m["exp"]),
        ("V10.1g = V10 + auc_ret残差 + F_LOSS", "v10_auc", m["loss"]),
        ("V10.1h = V10 + auc_ret残差 + F_HEAD", "v10_auc", m["head"]),
        ("V10.1i = V10 + auc_ret残差 + F_EXP + LIMIT", "v10_auc", m["exp"] | m["lim_up"]),
        ("V10.1j = V10 + F_EXP", "v10_w0.25", m["exp"]),
        ("V10.1k = V10 + F_LOSS", "v10_w0.25", m["loss"]),
        ("V10.1l = V10 + F_HEAD", "v10_w0.25", m["head"]),
    ]
    for name, col, excl in cand:
        for n_min in (4, 10, 50):
            mm = pf_metrics(m, col, n_min, exclude=excl, tier=tier)
            v101.append({"variant": name, "n_min": n_min, **mm})
    v101d = pd.DataFrame(v101)
    v101d.to_csv(RES / "v101_portfolio.csv", index=False)
    print(v101d.to_string(index=False))

    # ---- V10.1 最终候选：V10 + auc_ret残差 + F_EXP (+LIMIT) 的 IC 与 0.15% 成本 ----
    print("\n=== V10.1 最终候选（V10 + auc_ret残差 + F_EXP）IC & 0.15%/边 ===")
    for nm, cond, col in [("V10 (全样本)", pd.Series(True, index=m.index), "v10_w0.25"),
                          ("V10.1f (剔除F_EXP)", ~m["exp"], "v10_auc")]:
        ic = ic_of(m[cond], col)
        print(f"  IC(min 1115) {nm}: {ic.mean():.5f} (t {newey_west_t(ic, 20):.2f})")
    for nm, col, excl in [("V10 base", "v10_w0.25", None),
                          ("V10.1f", "v10_auc", m["exp"])]:
        for n_min in (4, 10, 50):
            mm = pf_metrics(m, col, n_min, exclude=excl, cost=0.0015, tier=tier)
            print(f"  0.15%/边 {nm} N={n_min}: {mm}")

    # 保存 V10.1 分数
    out = m[["date", "ticker", "pool", "v10_w0.25", "v10_auc", "loss", "exp", "lim_up"]].copy()
    out.to_parquet(RES / "scores_v101.parquet", index=False, compression="zstd")
    log("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
