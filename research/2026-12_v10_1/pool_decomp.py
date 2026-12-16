#!/usr/bin/env python3
"""V10 分池细化：mac / min 日收益分解、分位、年度、因子 IC 分池、逐因子 tilt 与过滤对两池的提升。"""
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
LABEL = "ret_1445_next_1115"
JUDGE = pd.Timestamp("2023-09-11")


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def tier_mult():
    v = pd.read_parquet(DATA / "cn_index_30m_post_volume_20200101_20261214.parquet")["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy(); at.index = at.index.normalize()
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


def main():
    t0 = time.time()
    log("加载 ...")
    sc = pd.read_parquet(RES / "scores_v101.parquet")
    sc["date"] = pd.to_datetime(sc["date"])
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    m = sc.merge(lab, on=["date", "ticker"], how="left")
    dates = pd.DatetimeIndex(sorted(m["date"].unique()))
    tickers = pd.Index(sorted(m["ticker"].unique()))

    # controls
    asof = pd.read_parquet(REPO / "research/2026-12_asof1430/result/asof1430_ext.parquet",
                           columns=["date", "ticker", "vol_ratio", "amihud_1430", "ret_20d",
                                    "log_amt20_1430", "vol_20d_1430"])
    asof["date"] = pd.to_datetime(asof["date"]).dt.normalize()
    asof = asof[asof["date"].isin(dates)]
    m = m.merge(asof, on=["date", "ticker"], how="left"); del asof

    # auction / prev_close / mktcap / turnover
    ex = pd.read_parquet(PIT / "daily_extras.parquet")
    ex["date"] = pd.to_datetime(ex["date"]); ex["order_book_id"] = ex["order_book_id"].astype(str)
    ex = ex.rename(columns={"order_book_id": "ticker"})
    m = m.merge(ex[["date", "ticker", "prev_close", "limit_up", "limit_down"]], on=["date", "ticker"], how="left"); del ex

    au = pd.read_parquet(PIT / "open_auction.parquet")
    au["date"] = pd.to_datetime(au["date"]); au["order_book_id"] = au["order_book_id"].astype(str)
    au = au.rename(columns={"order_book_id": "ticker"})
    m = m.merge(au, on=["date", "ticker"], how="left")
    av = au.pivot(index="date", columns="ticker", values="auction_volume").reindex(index=dates, columns=tickers)
    av.index.name = "date"; av.columns.name = "ticker"
    avr = (av / av.shift(1).rolling(20, min_periods=10).mean()).stack().rename("auc_vr").reset_index()
    m = m.merge(avr, on=["date", "ticker"], how="left"); del au, av, avr

    mc = pd.read_parquet(DATA / "cn_stock_market_cap_20200101_20261214.parquet")
    mc.index = pd.to_datetime(mc.index)
    mc = mc.reindex(index=dates, columns=tickers).shift(1)
    mc.index.name = "date"; mc.columns.name = "ticker"
    m = m.merge(mc.stack().rename("mktcap").reset_index(), on=["date", "ticker"], how="left")
    tt = pd.read_parquet(DATA / "cn_stock_total_turnover_20200101_20261214.parquet")
    tt.index = pd.to_datetime(tt.index)
    tt = tt.reindex(index=dates, columns=tickers).shift(1)
    tt.index.name = "date"; tt.columns.name = "ticker"
    m = m.merge(tt.stack().rename("turn_amt").reset_index(), on=["date", "ticker"], how="left")
    del mc, tt
    m["turn"] = m["turn_amt"] / m["mktcap"]
    # turn20: 20日均换手
    tw = m.pivot_table(index="date", columns="ticker", values="turn", aggfunc="first").reindex(index=dates, columns=tickers)
    t20 = tw.shift(1).rolling(20, min_periods=10).mean()
    t20.index.name = "date"; t20.columns.name = "ticker"
    m = m.merge(t20.stack().rename("turn20").reset_index(), on=["date", "ticker"], how="left")
    del tw, t20

    # PIT 财务
    fin = pd.read_parquet(PIT / "financials_pit.parquet")
    fin = fin.sort_values(["order_book_id", "quarter", "info_date"])
    f = fin.drop_duplicates(["order_book_id", "quarter"], keep="first").copy()
    f["year"] = f["quarter"].astype(str).str[:4].astype(int)
    f["qnum"] = f["quarter"].astype(str).str[-1].astype(int)
    f = f.sort_values(["order_book_id", "year", "qnum"]).reset_index(drop=True)
    g = f.groupby("order_book_id", sort=False)
    for col in ["revenue", "net_profit", "gross_profit", "cash_flow_from_operating_activities"]:
        prev = g[col].shift(1); same_year = g["year"].shift(1) == f["year"]
        f[col + "_sq"] = np.where(f["qnum"] == 1, f[col], np.where(same_year, f[col] - prev, np.nan))
    g = f.groupby("order_book_id", sort=False)
    for col in ["revenue", "net_profit", "gross_profit", "cash_flow_from_operating_activities"]:
        f[col + "_ttm"] = g[col + "_sq"].rolling(4, min_periods=4).sum().reset_index(level=0, drop=True)
    g = f.groupby("order_book_id", sort=False)
    f["rev_g"] = f["revenue_ttm"] / g["revenue_ttm"].shift(4) - 1.0
    f["np_g"] = f["net_profit_ttm"] / g["net_profit_ttm"].shift(4) - 1.0
    f["avail"] = f["info_date"] + pd.Timedelta(days=1)
    f2 = f[["order_book_id", "avail", "revenue_ttm", "net_profit_ttm", "gross_profit_ttm",
            "total_assets", "total_equity", "total_liabilities", "rev_g", "np_g"]].rename(
        columns={"order_book_id": "ticker", "avail": "date"})
    f2["ticker"] = f2["ticker"].astype(str); m["ticker"] = m["ticker"].astype(str)
    m = m.sort_values(["date", "ticker"]); f2 = f2.sort_values(["date", "ticker"])
    m = pd.merge_asof(m, f2, on="date", by="ticker", direction="backward"); del fin, f, f2

    m["ep"] = m["net_profit_ttm"] / m["mktcap"]
    m["bp"] = m["total_equity"] / m["mktcap"]
    m["roe"] = m["net_profit_ttm"] / m["total_equity"]
    m["gpm"] = m["gross_profit_ttm"] / m["revenue_ttm"]
    m["lev"] = m["total_liabilities"] / m["total_assets"]
    m["auc_ret"] = m["auction_open"] / m["prev_close"] - 1.0
    m["auc_amt"] = m["auction_turnover"] / m["mktcap"]
    for c in ["rev_g", "np_g", "bp", "ep", "roe", "gpm", "lev", "turn", "turn20"]:
        m[c] = m[c].replace([np.inf, -np.inf], np.nan)
    g = m.groupby(["pool", "date"])
    for c in ["vol_ratio", "amihud_1430", "ret_20d", "log_amt20_1430", "vol_20d_1430"]:
        m["z_" + c] = ((m[c] - g[c].transform("mean")) / g[c].transform("std")).clip(-3, 3)
    m["v8_raw"] = -m["z_vol_ratio"] + m["z_amihud_1430"] - m["z_ret_20d"]
    m = m[m["date"] >= JUDGE].reset_index(drop=True)
    log(f"panel {m.shape} ({time.time()-t0:.0f}s)")

    tier = tier_mult()
    hi_days = set(tier[tier > 0.5].index)

    def sel_daily(score, pool_code, n, excl=None, hi=False):
        d = m[(m["pool"] == pool_code) & m[score].notna()].copy()
        if excl is not None:
            d = d[~excl.reindex(d.index).fillna(False).to_numpy()]
        d["rk"] = d.groupby("date")[score].rank(ascending=False)
        s = d[d["rk"] <= n].groupby("date")[LABEL].mean()
        s = s[s.index >= JUDGE]
        if hi:
            s = s[s.index.isin(hi_days)]
        return s

    def stat(s):
        return round(float(s.mean()) * 1e4, 2), round(float(newey_west_t(s, 20)), 2), round(float((s > 0).mean()) * 100, 1)

    # ---- 1) 分池日收益 ----
    print("\n=== 1. V10 分池日收益（bp）===")
    rows = []
    for name, pc, n in [("mac top2", "mac", 2), ("min top4", "min", 4), ("min top10", "min", 10),
                        ("min top50", "min", 50), ("min top100", "min", 100)]:
        for hi in (True, False):
            s = sel_daily("v10_w0.25", pc, n, hi=hi)
            mu, t, win = stat(s)
            rows.append({"pool": name, "high_tier": hi, "mean_bp": mu, "t": t, "win_pct": win,
                         "std_bp": round(float(s.std()) * 1e4, 1), "n_days": len(s)})
    pool_d = pd.DataFrame(rows)
    pool_d.to_csv(RES / "pool_daily.csv", index=False)
    print(pool_d.to_string(index=False))

    # 组合拆分（高景气日）
    mac2 = sel_daily("v10_w0.25", "mac", 2, hi=True)
    for n_min in (4, 10, 50):
        mn = sel_daily("v10_w0.25", "min", n_min, hi=True)
        idx = mac2.index.intersection(mn.index)
        combo = (2 * mac2[idx] + n_min * mn[idx]) / (2 + n_min)
        print(f"  拆分 N={n_min}: 组合 {combo.mean()*1e4:.2f}bp = {2/(2+n_min)*100:.1f}%×mac({mac2[idx].mean()*1e4:.2f}) + "
              f"{n_min/(2+n_min)*100:.1f}%×min({mn[idx].mean()*1e4:.2f})")

    # ---- 2) 年度 ----
    print("\n=== 2. 分池年度（高景气日，bp/日均）===")
    yr = []
    for name, pc, n in [("mac2", "mac", 2), ("min4", "min", 4), ("min10", "min", 10), ("min50", "min", 50)]:
        s = sel_daily("v10_w0.25", pc, n, hi=True)
        for y in (2023, 2024, 2025, 2026):
            ss = s[s.index.year == y]
            if len(ss) > 5:
                yr.append({"pool": name, "year": y, "mean_bp": round(float(ss.mean()) * 1e4, 2), "n": len(ss)})
    yrd = pd.DataFrame(yr).pivot(index="pool", columns="year", values="mean_bp")
    print(yrd.to_string())

    # ---- 3) 分位（两个池）----
    print("\n=== 3. 分位收益（V10，全部日期，bp）===")
    for pc in ("mac", "min"):
        d = m[m["pool"] == pc].copy()
        d["rk"] = d.groupby("date")["v10_w0.25"].rank(ascending=False)
        out = []
        for a, b in [(1, 1), (2, 2), (3, 5), (6, 10), (11, 20), (21, 50), (51, 100), (101, 200), (201, 5000)]:
            x = d[(d["rk"] >= a) & (d["rk"] <= b)]
            if len(x) == 0:
                continue
            s = x.groupby("date")[LABEL].mean().dropna()
            out.append({"pool": pc, "rank": f"{a}-{b}", "mean_bp": round(float(s.mean()) * 1e4, 2),
                        "t": round(float(newey_west_t(s, 20)), 2)})
        print(pd.DataFrame(out).to_string(index=False))

    # ---- 4) 因子 IC 分池 ----
    cand = ["bp", "ep", "roe", "gpm", "lev", "rev_g", "np_g", "turn", "turn20",
            "auc_ret", "auc_vr", "auc_amt"]
    print("\n=== 4. 因子 IC（min vs mac）===")
    ic_rows = []
    for fac in cand + ["v10_w0.25"]:
        for pn in ("min", "mac"):
            ic = ic_of(m, fac, pool=pn)
            ic_rows.append({"factor": fac, "pool": pn, "ic": round(float(ic.mean()), 5),
                            "t": round(float(newey_west_t(ic, 20)), 2)})
    icd = pd.DataFrame(ic_rows)
    piv = icd.pivot(index="factor", columns="pool", values=["ic", "t"])
    print(piv.round(3).to_string())
    icd.to_csv(RES / "pool_ic.csv", index=False)

    # ---- 5) 逐因子 tilt：对 mac2 / min4 / min10 / min50 的高景气日均值变化 ----
    print("\n=== 5. 逐因子 tilt（V10 + 0.25×残差；对 [v8_raw,z(log_amt20),z(vol_20d)] 正交）===")
    ctrls = ["v8_raw", "z_log_amt20_1430", "z_vol_20d_1430"]
    base = {"mac2": mac2.mean() * 1e4, "min4": sel_daily("v10_w0.25", "min", 4, hi=True).mean() * 1e4,
            "min10": sel_daily("v10_w0.25", "min", 10, hi=True).mean() * 1e4,
            "min50": sel_daily("v10_w0.25", "min", 50, hi=True).mean() * 1e4}
    print("  base:", {k: round(v, 2) for k, v in base.items()})
    tilt_rows = []
    for fac in cand:
        gg = m.groupby(["pool", "date"])[fac]
        z = ((m[fac] - gg.transform("mean")) / gg.transform("std")).clip(-3, 3)
        m["_z"] = z
        m["_r"] = residualize(m, "_z", ctrls)
        # 各池 IC 符号
        for pn in ("min", "mac"):
            ic = ic_of(m, fac, pool=pn)
            sg = 1.0 if ic.mean() >= 0 else -1.0
            m["_s_" + pn] = m["_r"] * sg
        # 用各池自己的符号 tilt
        m["_v10_pool"] = m["v10_w0.25"] + 0.25 * np.where(m["pool"] == "min", m["_s_min"], m["_s_mac"])
        res = {"factor": fac}
        for pn, n, key in [("mac", 2, "mac2"), ("min", 4, "min4"), ("min", 10, "min10"), ("min", 50, "min50")]:
            s = sel_daily("_v10_pool", pn, n, hi=True)
            res[key] = round(float(s.mean()) * 1e4, 2)
            res["d_" + key] = round(float(s.mean()) * 1e4 - base[key], 2)
        tilt_rows.append(res)
    tilt = pd.DataFrame(tilt_rows)
    tilt.to_csv(RES / "pool_tilt.csv", index=False)
    print(tilt[["factor", "mac2", "d_mac2", "min4", "d_min4", "min10", "d_min10", "min50", "d_min50"]].to_string(index=False))

    # ---- 6) 过滤对两池 ----
    print("\n=== 6. 过滤对两池（高景气日均值 bp，括号内为相对 base 变化）===")
    flt_rows = []
    for name, excl in [("F_EXP", m["exp"]), ("F_LOSS", m["loss"]), ("F_HEAD", m["loss"] | m["exp"]),
                       ("F_LIMIT", m["lim_up"])]:
        r = {"filter": name}
        for pn, n, key in [("mac", 2, "mac2"), ("min", 4, "min4"), ("min", 10, "min10"), ("min", 50, "min50")]:
            s = sel_daily("v10_w0.25", pn, n, excl=excl, hi=True)
            r[key] = round(float(s.mean()) * 1e4, 2)
            r["d_" + key] = round(float(s.mean()) * 1e4 - base[key], 2)
        flt_rows.append(r)
    fld = pd.DataFrame(flt_rows)
    fld.to_csv(RES / "pool_filters.csv", index=False)
    print(fld.to_string(index=False))
    log("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
