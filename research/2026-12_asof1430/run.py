#!/usr/bin/env python3
"""对比：旧口径（日线 lag1） vs 新口径（14:30 聚合、no shift）的 IC。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src" / "factorlab").is_dir())
sys.path.insert(0, str(REPO / "src"))
from factorlab.eval.ic import newey_west_t  # noqa: E402

CFG = yaml.safe_load((HERE / "config.yaml").read_text(encoding="utf-8"))
RES = HERE / "result"
LABEL = CFG["labels"]["primary"]

OLD = ["vol_ratio", "ret_20d", "amihud_lag", "amt20_lag", "log_amt20", "vol_20d",
       "gtja_001", "gtja_016", "gtja_049", "gtja_057", "gtja_117", "gtja_015"]
EXTRA = ["g168", "g102", "g093", "g111"]
PAIRS = [("vol_ratio", "vol_ratio"), ("ret_20d", "ret_20d"),
         ("amihud_lag", "amihud_1430"), ("amt20_lag", "amt20_1430"),
         ("log_amt20", "log_amt20_1430"), ("vol_20d", "vol_20d_1430"),
         ("gtja_001", "gtja_001"), ("gtja_016", "gtja_016"), ("gtja_049", "gtja_049"),
         ("gtja_057", "gtja_057"), ("gtja_117", "gtja_117"), ("gtja_015", "gtja_015"),
         ("gtja_168", "gtja_168"), ("gtja_102", "gtja_102"),
         ("gtja_093", "gtja_093"), ("gtja_111", "gtja_111")]
INTRADAY = ["tail_share", "vwap_dev", "first30_ret", "gap", "bar_skew", "signed_vol", "intraday_vol"]


def wide(df, col, pool):
    d = df[(df["pool"] == pool) & df[col].notna()]
    return d.pivot_table(index="date", columns="ticker", values=col, aggfunc="first")


def row_ic(A, B, min_names=30):
    valid = A.notna() & B.notna()
    valid = valid.where(valid.notna(), False).astype(bool)
    n = valid.sum(axis=1).astype("float64")
    ra = A.where(valid).rank(axis=1)
    rb = B.where(valid).rank(axis=1)
    nn = n.where(n > 0)
    ma, mb = ra.sum(axis=1) / nn, rb.sum(axis=1) / nn
    num = (ra * rb).sum(axis=1) / nn - ma * mb
    va = (ra * ra).sum(axis=1) / nn - ma ** 2
    vb = (rb * rb).sum(axis=1) / nn - mb ** 2
    with np.errstate(invalid="ignore", divide="ignore"):
        c = pd.Series(num.to_numpy(dtype=float)
                      / np.sqrt(va.to_numpy(dtype=float) * vb.to_numpy(dtype=float)),
                      index=valid.index)
    return c.where(n >= min_names).dropna()


def main() -> int:
    print("加载 ...", flush=True)
    panel = pd.read_parquet(REPO / CFG["data"]["panel"],
                            columns=["date", "ticker", "pool", "tradable", LABEL] + OLD)
    panel["date"] = pd.to_datetime(panel["date"])
    ex = pd.read_parquet(REPO / "research/2026-11_gtja191_first_batch/result/extra_factors.parquet",
                         columns=["date", "ticker"] + EXTRA)
    ex["date"] = pd.to_datetime(ex["date"])
    panel = panel.merge(ex, on=["date", "ticker"], how="left").rename(
        columns={"g168": "gtja_168", "g102": "gtja_102", "g093": "gtja_093", "g111": "gtja_111"})

    new = pd.read_parquet(RES / "asof1430.parquet")
    new["date"] = pd.to_datetime(new["date"])
    new = new.rename(columns={c: f"a_{c}" for c in new.columns if c not in ("date", "ticker")})
    df = panel.merge(new, on=["date", "ticker"], how="left")
    df = df[df["tradable"].fillna(False)].copy()
    print(f"  {df.shape}", flush=True)

    rows = []
    for pool in ("min", "mac"):
        sub = df[df["pool"] == pool]
        L = wide(sub, LABEL, pool)
        for old, newn in PAIRS:
            for tag, col in (("old", old), ("new", "a_" + newn)):
                F = wide(sub, col, pool)
                ic = row_ic(F, L)
                if len(ic) < 50:
                    continue
                rows.append({"pool": pool, "factor": old, "tag": tag, "n": len(ic),
                             "ic": round(float(ic.mean()), 5),
                             "t_nw": round(newey_west_t(ic, 20), 2)})
        for f in INTRADAY:
            F = wide(sub, "a_" + f, pool)
            ic = row_ic(F, L)
            if len(ic) < 50:
                continue
            rows.append({"pool": pool, "factor": f, "tag": "intraday", "n": len(ic),
                         "ic": round(float(ic.mean()), 5),
                         "t_nw": round(newey_west_t(ic, 20), 2)})
    t = pd.DataFrame(rows)
    t.to_csv(RES / "ic_compare.csv", index=False)

    for pool in ("min", "mac"):
        print("\n" + "=" * 100)
        print(f"[{pool}] old vs new vs intraday")
        p = t[t.pool == pool].pivot_table(index="factor", columns="tag", values=["ic", "t_nw"])
        print(p.to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
