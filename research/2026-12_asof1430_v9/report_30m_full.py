#!/usr/bin/env python3
"""读 scores_30m_full.parquet：IC + 门4 保留率 + 门5 组合层（24 候选）。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src" / "factorlab").is_dir())
sys.path.insert(0, str(REPO / "src"))
from factorlab.eval.ic import newey_west_t  # noqa: E402

RES = HERE / "result"
END = "2026-12-14"
COST, BUDGET, N_MAC = 0.001, 0.96, 2
JUDGE = pd.Timestamp("2023-09-11")


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def row_ic(A, B, min_names=30):
    valid = A.notna() & B.notna()
    n = valid.sum(axis=1)
    ra = A.where(valid).rank(axis=1)
    rb = B.where(valid).rank(axis=1)
    nn = n.where(n > 0)
    ma, mb = ra.sum(axis=1) / nn, rb.sum(axis=1) / nn
    num = (ra * rb).sum(axis=1) / nn - ma * mb
    va = (ra * ra).sum(axis=1) / nn - ma ** 2
    vb = (rb * rb).sum(axis=1) / nn - mb ** 2
    numv, vav, vbv = num.to_numpy(float), va.to_numpy(float), vb.to_numpy(float)
    with np.errstate(invalid="ignore", divide="ignore"):
        c = pd.Series(numv / np.sqrt(vav * vbv), index=valid.index)
    return c.where(n >= min_names).dropna()


def tier_mult():
    v = pd.read_parquet(
        "/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq/cn_index_30m_post_volume_20200101_20261214.parquet")["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy()
    at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def main():
    log("加载 scores ...")
    d = pd.read_parquet(RES / "scores_30m_full.parquet")
    d["date"] = pd.to_datetime(d["date"])
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", "ret_1445_next_1115", "ret_1445_next_1330"])
    lab["date"] = pd.to_datetime(lab["date"])
    d = d.merge(lab, on=["date", "ticker"], how="left")
    d = d[d["tradable"]].copy()
    log(f"  {d.shape}")

    exp = ["i096", "i216", "i039", "i149", "i204", "i022", "i331", "i362", "i283", "i515",
           "i203", "i492", "i361", "i278", "i334", "i332", "i070", "i067", "i110", "i126",
           "i124", "i114", "i231", "i347"]
    raw = [c for c in d.columns if c.startswith("aq_") and not c.endswith("_res")]
    res = [c + "_res" for c in raw]

    rows = []
    for pool_name in ("min", "mac"):
        sub = d[d["pool"] == pool_name]
        for lb in ("ret_1445_next_1115", "ret_1445_next_1330"):
            B = sub.pivot_table(index="date", columns="ticker", values=lb, aggfunc="first")
            for f in ["v8"] + raw + res + exp:
                A = sub.pivot_table(index="date", columns="ticker", values=f, aggfunc="first")
                c = row_ic(A, B).loc[JUDGE:END]
                if len(c) < 50:
                    continue
                rows.append({"pool": pool_name, "label": lb, "factor": f, "n": len(c),
                             "ic": round(float(c.mean()), 5),
                             "t_nw": round(float(newey_west_t(c, 20)), 2)})
    t = pd.DataFrame(rows)
    t.to_csv(RES / "ic_30m_full.csv", index=False)
    print("\n=== IC (min, 1115)：scores ===")
    print(t[(t.pool == "min") & (t.label == "ret_1445_next_1115") & (t.factor.isin(["v8"] + exp))]
          .sort_values("ic", ascending=False).to_string(index=False))

    # 门4 保留率（min 1115）
    piv = t[(t.pool == "min") & (t.label == "ret_1445_next_1115")].set_index("factor")
    ret_rows = []
    for f in raw:
        if f + "_res" not in piv.index:
            continue
        r0, r1 = piv.loc[f, "ic"], piv.loc[f + "_res", "ic"]
        ratio = (r1 / r0) if r0 != 0 else np.nan
        ret_rows.append({"signal": f, "raw_ic": round(float(r0), 5),
                         "res_ic": round(float(r1), 5), "retention": round(float(ratio), 3),
                         "pass_60": bool(ratio >= 0.6) if np.isfinite(ratio) else False})
    rt = pd.DataFrame(ret_rows).sort_values("retention", ascending=False)
    rt.to_csv(RES / "retention_30m_full.csv", index=False)
    print("\n=== 门4 保留率（min 1115）===")
    print(rt.to_string(index=False))
    print(f"\n通过 ≥60%: {int(rt['pass_60'].sum())}/{len(rt)}")

    # 门5 组合层
    log("组合层 ...")
    tier = tier_mult()
    cal = pd.DatetimeIndex(sorted(d["date"].unique()))
    oos_start = cal[int(cal.searchsorted(pd.Timestamp("2024-12-31"))) + 120]
    pf_rows = []
    for score in ["v8"] + exp:
        sub = d[d[score].notna()].copy()
        sub["rk"] = sub.groupby(["pool", "date"], observed=True)[score].rank(ascending=False)
        for n_min in (4, 50):
            picks = sub[((sub["pool"] == "mac") & (sub["rk"] <= N_MAC))
                        | ((sub["pool"] == "min") & (sub["rk"] <= n_min))]
            eq = picks.groupby("date")["ret_1445_next_1115"].mean()
            mult = tier.reindex(eq.index)
            expo = BUDGET * mult
            w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                             / picks.groupby("date")["ticker"].transform("size").to_numpy())
            wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
            traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
            net = (eq * expo - COST * traded.reindex(eq.index).fillna(0.0)).dropna()
            hi = (mult > 0.5).fillna(False)
            unit = eq[hi].dropna()
            tau = float(((traded / 2) / expo.reindex(traded.index).replace(0.0, np.nan)).mean())
            nav = (1 + net).cumprod()
            ann = float(nav.iloc[-1] ** (252 / len(net)) - 1)
            sd = float(net.std(ddof=1))
            keep5 = net.sort_values(ascending=False).iloc[5:]
            ann5 = float((1 + keep5).prod() ** (252 / len(keep5)) - 1)
            pf_rows.append({"score": score, "n_min": n_min,
                            "unit_bp": round(float(unit.mean()) * 1e4, 2),
                            "unit_t": round(float(newey_west_t(unit, 20)), 2),
                            "tau": round(tau, 3),
                            "net_ann_pct": round(ann * 100, 2),
                            "sharpe": round(ann / (sd * np.sqrt(252)), 2) if sd else np.nan,
                            "mdd_pct": round(float((nav / nav.cummax() - 1).min()) * 100, 2),
                            "drop5_pct": round(ann5 * 100, 2)})
    pf = pd.DataFrame(pf_rows)
    pf.to_csv(RES / "portfolio_30m_full.csv", index=False)
    print("\n=== 门5 组合层（N=4, 按净年化排序）===")
    print(pf[pf.n_min == 4].sort_values("net_ann_pct", ascending=False).head(12).to_string(index=False))
    print("\n=== N=50 前 10 ===")
    print(pf[pf.n_min == 50].sort_values("net_ann_pct", ascending=False).head(10).to_string(index=False))
    log("done")
    return 0


if __name__ == "__main__":
    main()
