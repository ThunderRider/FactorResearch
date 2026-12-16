#!/usr/bin/env python3
"""V10.3 设计前诊断：IS/OOS 因子 IC、分位、跳过头部(skip k) 的 OOS 表现。"""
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
RES = REPO / "research" / "2026-12_v10_3" / "result"
RES.mkdir(parents=True, exist_ok=True)
LABEL = "ret_1445_next_1115"
JUDGE, SPLIT, OOS0 = pd.Timestamp("2023-09-11"), pd.Timestamp("2024-12-31"), pd.Timestamp("2025-07-03")


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def tier_mult():
    v = pd.read_parquet(DATA / "cn_index_30m_post_volume_20200101_20261214.parquet")["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy(); at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def ic_of(sub, col, label=LABEL):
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
        ic = pd.Series(cov.to_numpy(float) / np.sqrt(va.to_numpy(float) * vb.to_numpy(float)), index=cov.index)
    return ic.where(n >= 30).dropna()


def main():
    t0 = time.time()
    log("加载 ...")
    sc = pd.read_parquet(REPO / "research/2026-12_v10_1/result/scores_v101.parquet")
    sc["date"] = pd.to_datetime(sc["date"])
    v10 = pd.read_parquet(REPO / "research/2026-12_asof1430_v10/result/v10_scores.parquet", columns=["date", "ticker", "v8"])
    v10["date"] = pd.to_datetime(v10["date"])
    m = sc.merge(v10, on=["date", "ticker"], how="left")
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet", columns=["date", "ticker", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    m = m.merge(lab, on=["date", "ticker"], how="left")
    m = m[m["date"] >= JUDGE].reset_index(drop=True)

    # 因子：从 rq_pit + data_rq 重建（同 pool_decomp）
    asof = pd.read_parquet(REPO / "research/2026-12_asof1430/result/asof1430_ext.parquet",
                           columns=["date", "ticker", "vol_ratio", "amihud_1430", "ret_20d", "log_amt20_1430", "vol_20d_1430"])
    asof["date"] = pd.to_datetime(asof["date"]).dt.normalize(); asof = asof[asof["date"].isin(m["date"].unique())]
    m = m.merge(asof, on=["date", "ticker"], how="left"); del asof
    ex = pd.read_parquet(PIT / "daily_extras.parquet"); ex["date"] = pd.to_datetime(ex["date"])
    ex["order_book_id"] = ex["order_book_id"].astype(str); ex = ex.rename(columns={"order_book_id": "ticker"})
    m = m.merge(ex[["date", "ticker", "prev_close"]], on=["date", "ticker"], how="left"); del ex
    au = pd.read_parquet(PIT / "open_auction.parquet"); au["date"] = pd.to_datetime(au["date"])
    au["order_book_id"] = au["order_book_id"].astype(str); au = au.rename(columns={"order_book_id": "ticker"})
    m = m.merge(au, on=["date", "ticker"], how="left")
    dates = pd.DatetimeIndex(sorted(m["date"].unique())); tickers = pd.Index(sorted(m["ticker"].unique()))
    av = au.pivot(index="date", columns="ticker", values="auction_volume").reindex(index=dates, columns=tickers)
    av.index.name = "date"; av.columns.name = "ticker"
    avr = (av / av.shift(1).rolling(20, min_periods=10).mean()).stack().rename("auc_vr").reset_index()
    m = m.merge(avr, on=["date", "ticker"], how="left"); del au, av, avr
    mc = pd.read_parquet(DATA / "cn_stock_market_cap_20200101_20261214.parquet"); mc.index = pd.to_datetime(mc.index)
    mc = mc.reindex(index=dates, columns=tickers).shift(1); mc.index.name = "date"; mc.columns.name = "ticker"
    m = m.merge(mc.stack().rename("mktcap").reset_index(), on=["date", "ticker"], how="left")
    tt = pd.read_parquet(DATA / "cn_stock_total_turnover_20200101_20261214.parquet"); tt.index = pd.to_datetime(tt.index)
    tt = tt.reindex(index=dates, columns=tickers).shift(1); tt.index.name = "date"; tt.columns.name = "ticker"
    m = m.merge(tt.stack().rename("turn_amt").reset_index(), on=["date", "ticker"], how="left"); del mc, tt
    m["turn"] = m["turn_amt"] / m["mktcap"]
    tw = m.pivot_table(index="date", columns="ticker", values="turn", aggfunc="first").reindex(index=dates, columns=tickers)
    t20 = tw.shift(1).rolling(20, min_periods=10).mean(); t20.index.name = "date"; t20.columns.name = "ticker"
    m = m.merge(t20.stack().rename("turn20").reset_index(), on=["date", "ticker"], how="left"); del tw, t20
    fin = pd.read_parquet(PIT / "financials_pit.parquet")
    fin = fin.sort_values(["order_book_id", "quarter", "info_date"])
    f = fin.drop_duplicates(["order_book_id", "quarter"], keep="first").copy()
    f["year"] = f["quarter"].astype(str).str[:4].astype(int); f["qnum"] = f["quarter"].astype(str).str[-1].astype(int)
    f = f.sort_values(["order_book_id", "year", "qnum"]).reset_index(drop=True)
    g = f.groupby("order_book_id", sort=False)
    for col in ["revenue", "net_profit", "gross_profit"]:
        prev = g[col].shift(1); sy = g["year"].shift(1) == f["year"]
        f[col + "_sq"] = np.where(f["qnum"] == 1, f[col], np.where(sy, f[col] - prev, np.nan))
    g = f.groupby("order_book_id", sort=False)
    for col in ["revenue", "net_profit", "gross_profit"]:
        f[col + "_ttm"] = g[col + "_sq"].rolling(4, min_periods=4).sum().reset_index(level=0, drop=True)
    g = f.groupby("order_book_id", sort=False)
    f["rev_g"] = f["revenue_ttm"] / g["revenue_ttm"].shift(4) - 1.0
    f["np_g"] = f["net_profit_ttm"] / g["net_profit_ttm"].shift(4) - 1.0
    f["avail"] = f["info_date"] + pd.Timedelta(days=1)
    f2 = f[["order_book_id", "avail", "revenue_ttm", "net_profit_ttm", "gross_profit_ttm", "total_assets",
            "total_equity", "total_liabilities", "rev_g", "np_g"]].rename(columns={"order_book_id": "ticker", "avail": "date"})
    f2["ticker"] = f2["ticker"].astype(str); m["ticker"] = m["ticker"].astype(str)
    m = pd.merge_asof(m.sort_values(["date", "ticker"]), f2.sort_values(["date", "ticker"]),
                      on="date", by="ticker", direction="backward"); del fin, f, f2
    m["ep"] = m["net_profit_ttm"] / m["mktcap"]; m["bp"] = m["total_equity"] / m["mktcap"]
    m["roe"] = m["net_profit_ttm"] / m["total_equity"]; m["gpm"] = m["gross_profit_ttm"] / m["revenue_ttm"]
    m["lev"] = m["total_liabilities"] / m["total_assets"]
    m["auc_ret"] = m["auction_open"] / m["prev_close"] - 1.0
    m["auc_amt"] = m["auction_turnover"] / m["mktcap"]
    for c in ["rev_g", "np_g", "bp", "ep", "roe", "gpm", "lev", "turn", "turn20"]:
        m[c] = m[c].replace([np.inf, -np.inf], np.nan)
    log(f"panel {m.shape} ({time.time()-t0:.0f}s)")

    cand = ["bp", "ep", "roe", "gpm", "lev", "rev_g", "np_g", "turn", "turn20", "auc_ret", "auc_vr", "auc_amt"]
    # ---- A. IS/OOS IC by pool ----
    print("\n=== A. IS/OOS 因子 IC（min 池 / mac 池）===")
    rows = []
    for fac in cand + ["v10_w0.25", "v8"]:
        for pn in ("min", "mac"):
            sub = m[m["pool"] == pn]
            for per, a, b in [("IS", JUDGE, SPLIT), ("OOS", OOS0, pd.Timestamp("2026-12-14"))]:
                x = sub[(sub["date"] >= a) & (sub["date"] <= b)]
                if len(x) == 0:
                    continue
                ic = ic_of(x, fac).loc[:]
                rows.append({"factor": fac, "pool": pn, "period": per,
                             "ic": round(float(ic.mean()), 4), "t": round(float(newey_west_t(ic, 20)), 2)})
    A = pd.DataFrame(rows).pivot(index=["factor", "pool"], columns="period", values=["ic", "t"])
    print(A.round(3).to_string())
    pd.DataFrame(rows).to_csv(RES / "is_oos_ic.csv", index=False)

    # ---- B. min 分位 IS/OOS ----
    print("\n=== B. min 分位收益 IS vs OOS（bp）===")
    d = m[m["pool"] == "min"].copy()
    d["rk"] = d.groupby("date")["v10_w0.25"].rank(ascending=False)
    out = []
    for a, b in [(1, 1), (2, 2), (3, 5), (6, 10), (11, 20), (21, 50), (51, 100), (101, 200)]:
        x = d[(d["rk"] >= a) & (d["rk"] <= b)]
        ser = x.groupby("date")[LABEL].mean().dropna()
        out.append({"rank": f"{a}-{b}", "IS_bp": round(float(ser.loc[:SPLIT].mean()) * 1e4, 2),
                    "OOS_bp": round(float(ser.loc[OOS0:].mean()) * 1e4, 2)})
    print(pd.DataFrame(out).to_string(index=False))

    # ---- C. skip-top-k：min 池从第 k+1 名开始选（mac 正常 top2）----
    print("\n=== C. 跳过 min 头部 k 名（V10 得分）全样本/IS/OOS ===")
    tier = tier_mult()
    out_rows = []
    for score in ("v10_w0.25", "v10_auc"):
        dd0 = m[m[score].notna()].copy()
        dd0["rk"] = dd0.groupby(["pool", "date"])[score].rank(ascending=False)
        for k in (0, 1, 2, 4, 8):
            for n_min in (4, 10, 50):
                mac = dd0[(dd0["pool"] == "mac") & (dd0["rk"] <= 2)]
                mn = dd0[(dd0["pool"] == "min") & (dd0["rk"] > k) & (dd0["rk"] <= k + n_min)]
                picks = pd.concat([mac, mn], ignore_index=True)
                eq = picks.groupby("date")[LABEL].mean()
                mult = tier.reindex(eq.index); expo = 0.96 * mult
                w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                                 / picks.groupby("date")["ticker"].transform("size").to_numpy())
                wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
                traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
                net = (eq * expo - 0.001 * traded.reindex(eq.index).fillna(0.0)).dropna()
                hi = (mult > 0.5).fillna(False)
                unit = eq[hi]

                def ann(s):
                    if len(s) < 10:
                        return np.nan
                    return round(float((1 + s).prod() ** (252 / len(s)) - 1) * 100, 2)

                def sr(s):
                    a = (1 + s).prod() ** (252 / len(s)) - 1
                    return round(float(a / (s.std(ddof=1) * np.sqrt(252))), 2)
                for per, a, b in [("full", JUDGE, pd.Timestamp("2026-12-14")), ("IS", JUDGE, SPLIT), ("OOS", OOS0, pd.Timestamp("2026-12-14"))]:
                    s = net[(net.index >= a) & (net.index <= b)]
                    u = unit[(unit.index >= a) & (unit.index <= b)]
                    out_rows.append({"score": score, "skip": k, "n_min": n_min, "period": per,
                                     "unit_bp": round(float(u.mean()) * 1e4, 2),
                                     "net": ann(s), "sharpe": sr(s) if len(s) > 10 else np.nan})
    C = pd.DataFrame(out_rows)
    C.to_csv(RES / "skip_head.csv", index=False)
    print(C[C["period"] == "OOS"].pivot_table(index=["score", "skip"], columns="n_min", values="net").round(2).to_string())
    print("\n  full:")
    print(C[C["period"] == "full"].pivot_table(index=["score", "skip"], columns="n_min", values="net").round(2).to_string())
    log("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
