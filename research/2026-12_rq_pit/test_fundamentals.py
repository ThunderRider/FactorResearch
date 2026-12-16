#!/usr/bin/env python3
"""用 rq_pit 的 PIT 财务数据构建基本面因子，测试对 V10（尤其头部）是否有帮助。

PIT 约定：只用 info_date < 当前交易日 的财报记录（严格，公告次日才可用）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path("/home/pl_ubuntu/my_quantproject/FactorResearch")
sys.path.insert(0, str(REPO / "src"))
from factorlab.eval.ic import newey_west_t  # noqa: E402

PIT = REPO / "data" / "curated" / "rq_pit"
V10 = REPO / "research" / "2026-12_asof1430_v10"
LABEL = "ret_1445_next_1115"


def main():
    print("=== 加载 PIT 财务 ===")
    fin = pd.read_parquet(PIT / "financials_pit.parquet")
    print("  ", fin.shape, "info_date range:", fin["info_date"].min().date(), fin["info_date"].max().date())

    # 每个 (股票, 季度) 取最早一条（原始披露），避免用重述后的数据
    fin = fin.sort_values(["order_book_id", "quarter", "info_date"])
    f = fin.drop_duplicates(["order_book_id", "quarter"], keep="first").copy()
    f["year"] = f["quarter"].astype(str).str[:4].astype(int)
    f["qnum"] = f["quarter"].astype(str).str[-1].astype(int)
    f = f.sort_values(["order_book_id", "year", "qnum"]).reset_index(drop=True)
    g = f.groupby("order_book_id", sort=False)

    # 单季值（累计值差分）
    for col in ["revenue", "net_profit", "net_profit_parent_company", "gross_profit",
                "cash_flow_from_operating_activities"]:
        prev = g[col].shift(1)
        same_year = g["year"].shift(1) == f["year"]
        f[col + "_sq"] = np.where(f["qnum"] == 1, f[col],
                                  np.where(same_year, f[col] - prev, np.nan))
    # TTM
    g = f.groupby("order_book_id", sort=False)
    for col in ["revenue", "net_profit", "net_profit_parent_company", "gross_profit",
                "cash_flow_from_operating_activities"]:
        f[col + "_ttm"] = g[col + "_sq"].rolling(4, min_periods=4).sum().reset_index(level=0, drop=True)
    # TTM 同比需要 4 季前
    g = f.groupby("order_book_id", sort=False)
    f["rev_g"] = f["revenue_ttm"] / g["revenue_ttm"].shift(4) - 1.0
    f["np_g"] = f["net_profit_ttm"] / g["net_profit_ttm"].shift(4) - 1.0

    # 每天可用：取 info_date < 当日 的最近一期
    f["avail"] = f["info_date"] + pd.Timedelta(days=1)   # 公告次日起可用（保守）

    # ---- 股票池 + 标签 ----
    sc = pd.read_parquet(V10 / "result" / "v10_scores.parquet",
                         columns=["date", "ticker", "pool", "v8", "v10_w0.25", "v10_w0.5"])
    sc["date"] = pd.to_datetime(sc["date"])
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    sc = sc.merge(lab, on=["date", "ticker"], how="left")
    sc = sc[sc[LABEL].notna()].copy()
    print("  panel:", sc.shape)

    # 市值（前一日，14:30 已知）
    dates = pd.DatetimeIndex(sorted(sc["date"].unique()))
    tickers = pd.Index(sorted(sc["ticker"].unique()))
    mc = pd.read_parquet("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq/cn_stock_market_cap_20200101_20261214.parquet")
    mc.index = pd.to_datetime(mc.index)
    mc = mc.reindex(index=dates, columns=tickers).shift(1)
    mc_long = mc.stack().rename("mktcap").reset_index()
    mc_long.columns = ["date", "ticker", "mktcap"]
    sc = sc.merge(mc_long, on=["date", "ticker"], how="left")

    # ---- as-of merge（merge_asof：每只股票取 avail <= date 的最后一条）----
    cols = ["revenue_ttm", "net_profit_ttm", "net_profit_parent_company_ttm", "gross_profit_ttm",
            "cash_flow_from_operating_activities_ttm", "total_assets", "total_equity",
            "total_liabilities", "rev_g", "np_g"]
    f2 = f[["order_book_id", "avail"] + cols].rename(columns={"order_book_id": "ticker"})
    f2["ticker"] = f2["ticker"].astype(str)
    sc["ticker"] = sc["ticker"].astype(str)
    f2 = f2.rename(columns={"avail": "date"}).sort_values(["date", "ticker"])
    sc = sc.sort_values(["date", "ticker"])
    # 严格 info_date < date -> avail = info_date+1day <= date 即 info_date < date
    m = pd.merge_asof(sc, f2, on="date", by="ticker", direction="backward")
    del f2, f
    print("  merged:", m.shape, " 基本面覆盖(非空 total_equity):", round(m["total_equity"].notna().mean(), 3))

    # ---- 因子 ----
    m["ep"] = m["net_profit_ttm"] / m["mktcap"]
    m["bp"] = m["total_equity"] / m["mktcap"]
    m["sp"] = m["revenue_ttm"] / m["mktcap"]
    m["roe"] = m["net_profit_ttm"] / m["total_equity"]
    m["gpm"] = m["gross_profit_ttm"] / m["revenue_ttm"]
    m["lev"] = m["total_liabilities"] / m["total_assets"]
    m["cfp"] = m["cash_flow_from_operating_activities_ttm"] / m["mktcap"]
    facs = ["ep", "bp", "sp", "roe", "gpm", "lev", "cfp", "rev_g", "np_g"]

    # ---- IC（按日 rank IC，min 池，1115）----
    print("\n=== 基本面因子 IC（min 池，1115）===")
    mn = m[m["pool"] == "min"].copy()
    ic_rows = []
    for fac in facs:
        sub = mn[["date", "ticker", fac, LABEL]].dropna()
        A = sub.pivot_table(index="date", columns="ticker", values=fac, aggfunc="first")
        B = sub.pivot_table(index="date", columns="ticker", values=LABEL, aggfunc="first")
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
        ic = ic.where(n >= 30).dropna()
        ic_rows.append({"factor": fac, "ic": round(float(ic.mean()), 5),
                        "t_nw": round(float(newey_west_t(ic, 20)), 2), "n": len(ic)})
    icd = pd.DataFrame(ic_rows).sort_values("ic", key=lambda x: x.abs(), ascending=False)
    print(icd.to_string(index=False))

    # ---- 头部画像 ----
    print("\n=== 头部（V10 top4）vs 中段 vs 全池：基本面均值 ===")
    mn["rk"] = mn.groupby("date")["v10_w0.25"].rank(ascending=False)
    out = []
    for name, sub in [("top4", mn[mn["rk"] <= 4]), ("rank11-50", mn[(mn["rk"] > 10) & (mn["rk"] <= 50)]),
                      ("all", mn)]:
        r = {"group": name, "n": len(sub)}
        for fac in facs:
            r[fac] = round(float(sub[fac].mean()), 4)
        out.append(r)
    print(pd.DataFrame(out).to_string(index=False))

    # top4 中的亏损股比例
    print("top4 中 net_profit_ttm<0 占比:", round(float((mn[mn["rk"] <= 4]["net_profit_ttm"] < 0).mean()), 3),
          " 全池:", round(float((mn["net_profit_ttm"] < 0).mean()), 3))

    # ---- 快速融合：把每个基本面因子残差化后加到 V10 ----
    print("\n=== 快速测试：基本面因子残差化后加到 V10（w=0.25） ===")
    for fac in ["ep", "bp", "roe", "rev_g", "np_g", "lev"]:
        s = m[["date", "ticker", "pool", "v10_w0.25", fac, LABEL]].dropna().copy()
        # 截面 z
        for c in (fac,):
            g = s.groupby("date")[c]
            s["z"] = ((s[c] - g.transform("mean")) / g.transform("std")).clip(-3, 3)
        res = np.full(len(s), np.nan)
        for dt, x in s.groupby("date"):
            X = np.column_stack([np.ones(len(x)), x["v10_w0.25"].to_numpy(float)])
            y = x["z"].to_numpy(float)
            beta, *_ = np.linalg.lstsq(X, y, rcond=None)
            r = y - X @ beta
            r = r / (np.nanstd(r) + 1e-12)
            s.loc[x.index, 'res'] = r
        s["sc2"] = s["v10_w0.25"] + 0.25 * s["res"]
        mm = s[s["pool"] == "min"]
        A = mm.pivot_table(index="date", columns="ticker", values="sc2", aggfunc="first")
        B = mm.pivot_table(index="date", columns="ticker", values=LABEL, aggfunc="first")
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
        ic = ic.where(n >= 30).dropna()
        print(f"  +{fac}: IC {ic.mean():.5f} (t {newey_west_t(ic,20):.2f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
