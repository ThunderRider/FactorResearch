#!/usr/bin/env python3
"""对筛出的独立候选做门 4（正交保留率）：控制 log_amt20 / log_mktcap / vol_20d / ret_20d。"""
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
SURV = ["g168", "g094", "g102", "g145", "g105", "g152"]
CTRL = ["log_amt20", "log_mktcap", "vol_20d", "ret_20d"]


def wide(df, col, pool):
    d = df[(df["pool"] == pool) & df[col].notna()]
    return d.pivot_table(index="date", columns="ticker", values=col, aggfunc="first")


def rank_pct(A):
    return A.rank(axis=1, pct=True)


def resid_ic(F, L, Cs):
    """逐日：rank(F) 对 rank(controls) 回归取残差，再与 rank(L) 求相关。"""
    rf = rank_pct(F)
    rl = rank_pct(L)
    rcs = [rank_pct(c) for c in Cs]
    out_raw, out_res = [], []
    for d in rf.index:
        y = rf.loc[d]
        lg = rl.loc[d]
        xs = [c.loc[d] for c in rcs]
        ok = y.notna() & lg.notna()
        for x in xs:
            ok &= x.notna()
        y, lg = y[ok], lg[ok]
        n = len(y)
        if n < 40:
            continue
        X = np.column_stack([np.ones(n)] + [x[ok].to_numpy() for x in xs])
        yv = y.to_numpy()
        beta, *_ = np.linalg.lstsq(X, yv, rcond=None)
        res = yv - X @ beta
        out_raw.append(pd.Series(y.to_numpy()).corr(pd.Series(lg.to_numpy())))
        out_res.append(pd.Series(res).corr(pd.Series(lg.to_numpy())))
    raw, res = pd.Series(out_raw), pd.Series(out_res)
    return raw.dropna(), res.dropna()


def main() -> int:
    print("加载 ...", flush=True)
    panel = pd.read_parquet(HERE / "result" / "panel.parquet",
                            columns=["date", "ticker", "pool", "ret_1445_next_1115",
                                     "tradable"] + CTRL)
    extra = pd.read_parquet(OUT / "extra_factors.parquet", columns=["date", "ticker"] + SURV)
    df = panel.merge(extra, on=["date", "ticker"], how="left")
    df = df[df["tradable"].fillna(False)]

    rows = []
    for pool in ("min", "mac"):
        sub = df[df["pool"] == pool]
        L = wide(sub, "ret_1445_next_1115", pool)
        Cs = [wide(sub, c, pool) for c in CTRL]
        for f in SURV:
            F = wide(sub, f, pool)
            raw, res = resid_ic(F, L, Cs)
            if len(raw) < 50:
                continue
            keep = float(res.mean() / raw.mean()) if raw.mean() else np.nan
            rows.append({"pool": pool, "factor": f, "n_days": len(raw),
                         "raw_ic": round(float(raw.mean()), 4),
                         "resid_ic": round(float(res.mean()), 4),
                         "retention": round(keep, 3),
                         "raw_t": round(newey_west_t(raw, 20), 2),
                         "resid_t": round(newey_west_t(res, 20), 2),
                         "pass_60": "PASS" if keep >= 0.60 else "FAIL"})
    t = pd.DataFrame(rows)
    t.to_csv(OUT / "gtja_orth.csv", index=False)
    print(t.to_string(index=False))
    print("\n(判定线：正交后 IC 保留率 >= 0.60)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
