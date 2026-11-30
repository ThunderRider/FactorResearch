#!/usr/bin/env python3
"""筛选 12 个 GTJA 候选：IC（门 3）+ 与现有因子的截面秩相关（马甲判定）。

输出 result/gtja_screen.csv，并对每个因子给一个 triage 结论。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "src"))
from factorlab.eval.ic import newey_west_t  # noqa: E402

OUT = HERE / "result"
pd.set_option("display.width", 240)
pd.set_option("display.max_columns", 40)

CANDS = ["g117", "g152", "g168", "g094", "g102", "g110", "g145",
         "g105", "g093", "g118", "g096", "g111"]
NAMES = {"g117": "117 时序排名复合", "g152": "152 9日收益均线差", "g168": "168 -量/MA20",
         "g094": "94 带符号成交量", "g102": "102 量增不对称", "g110": "110 涨跌力度比",
         "g145": "145 量能趋势", "g105": "105 开量秩相关", "g093": "93 跳空恢复",
         "g118": "118 上下影比", "g096": "96 KDJ位置", "g111": "111 量加权位置差"}
CONTROLS = ["vol_ratio", "ret_20d", "amihud_lag", "vol_20d"]


def wide(df, col, pool):
    d = df[(df["pool"] == pool) & df[col].notna()]
    return d.pivot_table(index="date", columns="ticker", values=col, aggfunc="first")


def row_corr(A: pd.DataFrame, B: pd.DataFrame, min_names=30) -> pd.Series:
    """逐日截面 Spearman。"""
    valid = (A.notna() & B.notna()).fillna(False).astype(bool)
    n = valid.sum(axis=1).astype("float64")
    ra = A.where(valid).rank(axis=1)
    rb = B.where(valid).rank(axis=1)
    nn = n.where(n > 0)
    ma, mb = ra.sum(axis=1) / nn, rb.sum(axis=1) / nn
    num = (ra * rb).sum(axis=1) / nn - ma * mb
    va = (ra * ra).sum(axis=1) / nn - ma ** 2
    vb = (rb * rb).sum(axis=1) / nn - mb ** 2
    num = num.to_numpy(dtype=float)
    va = va.to_numpy(dtype=float)
    vb = vb.to_numpy(dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        c = pd.Series(num / np.sqrt(va * vb), index=A.index)
    return c.where(n >= min_names).dropna()


def main() -> int:
    print("加载 panel ...", flush=True)
    panel = pd.read_parquet(REPO / "research/2026-11_gtja191_first_batch/result/panel.parquet",
                            columns=["date", "ticker", "pool", "ret_1445_next_1115"]
                            + CONTROLS + ["tradable"])
    extra = pd.read_parquet(OUT / "extra_factors.parquet", columns=["date", "ticker"] + CANDS)
    print(f"  panel {panel.shape}   extra {extra.shape}", flush=True)
    df = panel.merge(extra, on=["date", "ticker"], how="left")
    df = df[df["tradable"].fillna(False)]
    print(f"  合并后（仅可交易）{df.shape}", flush=True)

    rows = []
    for pool in ("min", "mac"):
        sub = df[df["pool"] == pool]
        lab = wide(sub, "ret_1445_next_1115", pool)
        ctrl = {c: wide(sub, c, pool) for c in CONTROLS}
        for f in CANDS:
            F = wide(sub, f, pool)
            if F.empty:
                continue
            ic = row_corr(F, lab)
            rec = {"pool": pool, "factor": f, "name": NAMES[f],
                   "n_days": len(ic), "mean_ic": round(float(ic.mean()), 4),
                   "t_nw": round(newey_west_t(ic, 20), 2),
                   "pos_ratio": round(float((ic > 0).mean()), 3)}
            for c in CONTROLS:
                rec[f"corr_{c}"] = round(float(row_corr(F, ctrl[c]).mean()), 3)
            rec["max_abs_corr"] = round(max(abs(rec[f"corr_{c}"]) for c in CONTROLS), 3)
            rows.append(rec)
    res = pd.DataFrame(rows)
    res.to_csv(OUT / "gtja_screen.csv", index=False)

    # triage
    def verdict(r):
        if abs(r["t_nw"]) < 3:
            return "因子层不过"
        if r["max_abs_corr"] >= 0.7:
            return "马甲（与现有因子高度重叠）"
        if r["max_abs_corr"] >= 0.5:
            return "疑似重叠，需正交"
        return "独立候选 ✅"

    res["triage"] = res.apply(verdict, axis=1)

    for pool in ("min", "mac"):
        print("\n" + "=" * 120)
        print(f"【{pool} 池】")
        t = res[res["pool"] == pool]
        cols = ["factor", "name", "n_days", "mean_ic", "t_nw", "pos_ratio",
                "corr_vol_ratio", "corr_ret_20d", "corr_amihud_lag", "corr_vol_20d", "triage"]
        print(t[cols].to_string(index=False))
    print(f"\n产物：{OUT/'gtja_screen.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
