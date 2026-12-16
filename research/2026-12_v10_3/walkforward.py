#!/usr/bin/env python3
"""V10.3 walk-forward：滚动 250d IC 选因子 tilt（逐池）+ 滚动 skip-k + 动态 mac 权重。

协议：
  * 所有规则只用 rebalance 日 t 之前的数据（rolling 250 交易日；不足 40 天不 tilt）
  * 因子候选池固定 {turn20, auc_amt, auc_vr, auc_ret, bp, ep}
  * 逐池：trailing IC 的 t 统计 |t|>=2 -> 取 |t| 前 <=3 -> sign=trailing IC 符号 -> 等权 0.25/k
  * tilt 用「对 v10_w0.25 残差化后的 z」叠加
  * skip-k：trailing 30d min 池 rank1-2 日均 <0 -> k=2 否则 k=0
  * mac_on：trailing 60d mac top2 日均 <0 -> 关闭 mac（只买 min）
  * 评估：2023-09-11~2026-12-14，IS<=2024-12-31，OOS>=2025-07-03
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
RES = REPO / "research" / "2026-12_v10_3" / "result"
LABEL = "ret_1445_next_1115"
EVAL_START = pd.Timestamp("2023-09-11")
SPLIT = pd.Timestamp("2024-12-31")
EMBARGO = 120
BUDGET, N_MAC = 0.96, 2
CAND = ["turn20", "auc_amt", "auc_vr", "auc_ret", "bp", "ep"]
WIN, REBAL = 250, 20


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def tier_mult():
    v = pd.read_parquet(DATA / "cn_index_30m_post_volume_20200101_20261214.parquet")["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy(); at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def rank_ic(A, B, min_names=30):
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
    return ic.where(n >= min_names).dropna()


def main():
    t0 = time.time()
    log("加载 + 构建面板 ...")
    sc = pd.read_parquet(REPO / "research/2026-12_v10_1/result/scores_v101.parquet")
    sc["date"] = pd.to_datetime(sc["date"])
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    m = sc.merge(lab, on=["date", "ticker"], how="left")
    log(f"  scores {m.shape}; dates {m['date'].min().date()}~{m['date'].max().date()}")

    # ---- 因子 ----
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
    for col in ["revenue", "net_profit"]:
        prev = g[col].shift(1); sy = g["year"].shift(1) == f["year"]
        f[col + "_sq"] = np.where(f["qnum"] == 1, f[col], np.where(sy, f[col] - prev, np.nan))
    g = f.groupby("order_book_id", sort=False)
    for col in ["revenue", "net_profit"]:
        f[col + "_ttm"] = g[col + "_sq"].rolling(4, min_periods=4).sum().reset_index(level=0, drop=True)
    f["avail"] = f["info_date"] + pd.Timedelta(days=1)
    f2 = f[["order_book_id", "avail", "revenue_ttm", "net_profit_ttm", "total_assets", "total_equity"]].rename(
        columns={"order_book_id": "ticker", "avail": "date"})
    f2["ticker"] = f2["ticker"].astype(str); m["ticker"] = m["ticker"].astype(str)
    m = pd.merge_asof(m.sort_values(["date", "ticker"]), f2.sort_values(["date", "ticker"]),
                      on="date", by="ticker", direction="backward"); del fin, f, f2
    m["ep"] = m["net_profit_ttm"] / m["mktcap"]; m["bp"] = m["total_equity"] / m["mktcap"]
    m["auc_ret"] = m["auction_open"] / m["prev_close"] - 1.0
    m["auc_amt"] = m["auction_turnover"] / m["mktcap"]
    for c in ["ep", "bp", "turn", "turn20", "auc_ret", "auc_vr", "auc_amt"]:
        m[c] = m[c].replace([np.inf, -np.inf], np.nan)
    m = m.sort_values(["date", "ticker"]).reset_index(drop=True)
    log(f"  factors ready ({time.time()-t0:.0f}s)")

    # ---- 残差化 z：对 v10_w0.25 逐 (pool,date) 回归 ----
    grp = ["pool", "date"]
    v = m["v10_w0.25"]
    mv = m.groupby(grp)["v10_w0.25"].transform("mean")
    vv = m.groupby(grp)["v10_w0.25"].transform("var")
    for fa in CAND:
        gg = m.groupby(grp)[fa]
        z = ((m[fa] - gg.transform("mean")) / gg.transform("std")).clip(-3, 3)
        m["_z"] = z
        mz = m.groupby(grp)["_z"].transform("mean")
        cov = (m["_z"] * v).groupby([m["pool"], m["date"]]).transform("mean") - mz * mv
        beta = cov / (vv + 1e-12)
        m["r_" + fa] = ((m["_z"] - mz) - beta * (v - mv)).clip(-3, 3).fillna(0)
    m.drop(columns=["_z"], inplace=True)
    log(f"  tilt residuals ready ({time.time()-t0:.0f}s)")

    # ---- 日度 IC（用于选因子）----
    ic_ser = {}
    for pool in ("mac", "min"):
        sub = m[m["pool"] == pool]
        B = sub.pivot_table(index="date", columns="ticker", values=LABEL, aggfunc="first")
        for fa in CAND:
            A = sub.pivot_table(index="date", columns="ticker", values=fa, aggfunc="first")
            ic_ser[(fa, pool)] = rank_ic(A, B)
    log("  daily IC ready")

    # ---- 滚动规则所需的日度收益 ----
    rk_all = m.groupby(["pool", "date"])["v10_w0.25"].rank(ascending=False)
    m["_rk"] = rk_all
    min_r12 = m[(m["pool"] == "min") & (m["_rk"] <= 2)].groupby("date")[LABEL].mean()
    mac2_d = m[(m["pool"] == "mac") & (m["_rk"] <= 2)].groupby("date")[LABEL].mean()

    # ---- walk-forward blocks ----
    m_eval = m[m["date"] >= EVAL_START].copy().reset_index(drop=True)
    cal = pd.DatetimeIndex(sorted(m_eval["date"].unique()))
    rebal_dates = cal[::REBAL]
    all_dates = pd.DatetimeIndex(sorted(m["date"].unique()))
    log(f"  eval {cal[0].date()}~{cal[-1].date()} ({len(cal)}d), rebalance blocks {len(rebal_dates)}")

    blocks = []
    for t in rebal_dates:
        hist = all_dates[all_dates < t][-WIN:]
        tilt = {"mac": [], "min": []}
        if len(hist) >= 40:
            for pool in ("mac", "min"):
                st = []
                for fa in CAND:
                    s = ic_ser[(fa, pool)].reindex(hist).dropna()
                    if len(s) < 40:
                        continue
                    mu, sd = float(s.mean()), float(s.std(ddof=1))
                    tt = mu / (sd / np.sqrt(len(s))) if sd > 0 else 0.0
                    st.append((fa, mu, tt))
                sel = [x for x in st if abs(x[2]) >= 2.0]
                sel.sort(key=lambda x: -abs(x[2]))
                sel = sel[:3]
                if sel:
                    tilt[pool] = [(fa, (1.0 if mu >= 0 else -1.0), 0.25 / len(sel)) for fa, mu, tt in sel]
        r12 = min_r12.reindex(hist[-30:]).mean()
        skip = 2 if (pd.notna(r12) and r12 < 0) else 0
        m60 = mac2_d.reindex(hist[-60:]).mean()
        mac_on = bool(pd.isna(m60) or m60 >= 0)
        blocks.append({"date": t, "tilt": tilt, "skip": skip, "mac_on": mac_on,
                       "r12": None if pd.isna(r12) else float(r12),
                       "m60": None if pd.isna(m60) else float(m60)})

    # 摘要
    print("\n=== 0. walk-forward 规则摘要 ===")
    cnt = {(p, fa): 0 for p in ("mac", "min") for fa in CAND}
    for b in blocks:
        for p in ("mac", "min"):
            for fa, _, _ in b["tilt"][p]:
                cnt[(p, fa)] += 1
    nb = len(blocks)
    print("  blocks:", nb, "  skip=2 占比:", round(sum(1 for b in blocks if b["skip"] == 2) / nb, 2),
          "  mac_on 占比:", round(sum(1 for b in blocks if b["mac_on"]) / nb, 2))
    for p in ("mac", "min"):
        print(f"  {p} 选中次数:", {fa: cnt[(p, fa)] for fa in CAND})
    print("  前 5 block:", [(str(b["date"].date()), b["skip"], b["mac_on"],
                            [(x[0], x[1]) for x in b["tilt"]["mac"]], [(x[0], x[1]) for x in b["tilt"]["min"]])
                           for b in blocks[:5]])
    pd.DataFrame([{"date": b["date"], "skip": b["skip"], "mac_on": b["mac_on"],
                   "mac_tilt": ";".join(f"{f}:{s:+.0f}" for f, s, _ in b["tilt"]["mac"]),
                   "min_tilt": ";".join(f"{f}:{s:+.0f}" for f, s, _ in b["tilt"]["min"])} for b in blocks]
                 ).to_csv(RES / "wf_blocks.csv", index=False)

    # ---- 构建每行 tilt 分数 + 每日期 skip/mac_on ----
    d2blk = {}
    for i, t in enumerate(rebal_dates):
        end = rebal_dates[i + 1] if i + 1 < len(rebal_dates) else cal[-1] + pd.Timedelta(days=1)
        for dd in cal[(cal >= t) & (cal < end)]:
            d2blk[dd] = i
    m_eval["bidx"] = m_eval["date"].map(d2blk)
    tilt_arr = np.zeros(len(m_eval), dtype="float32")
    for bi, b in enumerate(blocks):
        bm = (m_eval["bidx"] == bi).to_numpy()
        for pool in ("mac", "min"):
            pm = bm & (m_eval["pool"] == pool).to_numpy()
            if not pm.any() or not b["tilt"][pool]:
                continue
            s = np.zeros(pm.sum(), dtype="float32")
            for fa, sgn, w in b["tilt"][pool]:
                s += (w * sgn) * m_eval.loc[pm, "r_" + fa].to_numpy()
            tilt_arr[pm] = s
    m_eval["tilt"] = tilt_arr
    blk_skip = np.array([b["skip"] for b in blocks], dtype="int64")
    blk_mac = np.array([bool(b["mac_on"]) for b in blocks])
    print("  DIAG bidx nan:", int(m_eval["bidx"].isna().sum()))
    bi = m_eval["bidx"].to_numpy(dtype="int64")
    m_eval["skip"] = blk_skip[bi]
    m_eval["mac_on"] = blk_mac[bi]
    print("  DIAG skip counts:", m_eval["skip"].value_counts(dropna=False).to_dict(),
          "dtype:", m_eval["skip"].dtype)
    print("  DIAG mac_on counts:", m_eval["mac_on"].value_counts(dropna=False).to_dict(),
          "dtype:", m_eval["mac_on"].dtype)
    m_eval[["date", "ticker", "pool", "v10_w0.25", "tilt", "skip", "mac_on", LABEL]].to_parquet(
        RES / "wf_panel.parquet", index=False, compression="zstd")
    log(f"  tilt scores ready ({time.time()-t0:.0f}s)")

    tier = tier_mult()
    i_split = int(cal.searchsorted(SPLIT))
    oos0 = cal[i_split + EMBARGO]
    print(f"  IS ~{cal[i_split].date()} ; OOS {oos0.date()}~ (cal split idx {i_split})")

    def stats(s):
        if len(s) < 10:
            return {}
        nav = (1 + s).cumprod()
        ann = float(nav.iloc[-1] ** (252 / len(s)) - 1)
        sd = float(s.std(ddof=1))
        k5 = s.sort_values(ascending=False).iloc[5:]
        ann5 = float((1 + k5).prod() ** (252 / len(k5)) - 1)
        return {"n": len(s), "mean_bp": round(float(s.mean()) * 1e4, 2), "net_ann": round(ann * 100, 2),
                "sharpe": round(ann / (sd * np.sqrt(252)), 2) if sd else np.nan,
                "mdd": round(float((nav / nav.cummax() - 1).min()) * 100, 2),
                "drop5": round(ann5 * 100, 2), "win_pct": round(float((s > 0).mean()) * 100, 1)}

    def run_variant(use_tilt, use_skip, use_macsw, n_min, skip_override=None, cost=0.001):
        d = m_eval
        score = d["v10_w0.25"] + (d["tilt"] if use_tilt else 0.0)
        rk = score.groupby([d["pool"], d["date"]]).rank(ascending=False)
        if skip_override is not None:
            skip = pd.Series(skip_override, index=d.index)
        else:
            skip = d["skip"] if use_skip else pd.Series(0, index=d.index)
        mac_on = d["mac_on"] if use_macsw else pd.Series(True, index=d.index)
        picks = d[((d["pool"] == "mac") & mac_on & (rk <= N_MAC))
                  | ((d["pool"] == "min") & (rk > skip) & (rk <= skip + n_min))].copy()
        eq = picks.groupby("date")[LABEL].mean()
        mult = tier.reindex(eq.index); expo = BUDGET * mult
        w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                         / picks.groupby("date")["ticker"].transform("size").to_numpy())
        wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
        traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
        net = (eq * expo - cost * traded.reindex(eq.index).fillna(0.0)).dropna()
        hi = (mult > 0.5).fillna(False)
        unit = eq[hi]
        return net, unit

    variants = [
        ("V10 (base)", False, False, False),
        ("V10.3a = skip-wf", False, True, False),
        ("V10.3b = tilt-wf", True, False, False),
        ("V10.3c = tilt-wf + skip-wf", True, True, False),
        ("V10.3e = skip-wf + macsw", False, True, True),
        ("V10.3d = tilt-wf + skip-wf + macsw", True, True, True),
        ("V10.3f = tilt-wf + macsw", True, False, True),
        ("V10.3a_static_skip2", False, True, False, 2),
    ]
    rows = []
    for nm, ut, us, um, *rest in variants:
        so = rest[0] if rest else None
        for n_min in (4, 10, 50):
            net, unit = run_variant(ut, us, um, n_min, skip_override=so)
            for per, a, b in [("full", EVAL_START, pd.Timestamp("2026-12-14")),
                              ("IS", EVAL_START, SPLIT),
                              ("OOS", oos0, pd.Timestamp("2026-12-14"))]:
                s = net[(net.index >= a) & (net.index <= b)]
                u = unit[(unit.index >= a) & (unit.index <= b)]
                st = stats(s)
                if st:
                    st["unit_bp"] = round(float(u.mean()) * 1e4, 2)
                    st["unit_t"] = round(float(newey_west_t(u, 20)), 2)
                    rows.append({"variant": nm, "n_min": n_min, "period": per, **st})
    t = pd.DataFrame(rows)
    t.to_csv(RES / "wf_metrics.csv", index=False)

    cols = ["unit_bp", "unit_t", "net_ann", "sharpe", "mdd", "drop5"]
    for per in ("full", "IS", "OOS"):
        print(f"\n=== {per} ===")
        print(t[t["period"] == per].pivot_table(index="variant", columns="n_min", values=cols).round(2).to_string())
    log("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
