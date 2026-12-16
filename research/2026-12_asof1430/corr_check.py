#!/usr/bin/env python3
"""日内特征与现有因子的截面秩相关（min 池，看是否只是旧因子的马甲）。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src" / "factorlab").is_dir())
RES = HERE / "result"

CTRL = ["vol_ratio", "vol_20d", "amihud_lag", "ret_20d"]
INTRADAY = ["tail_share", "intraday_vol", "bar_skew", "signed_vol", "gap",
            "vwap_dev", "first30_ret"]
NEWGTJA = ["gtja_168", "gtja_102", "gtja_001", "gtja_016", "gtja_049"]


def wide(df, col):
    d = df[df[col].notna()]
    return d.pivot_table(index="date", columns="ticker", values=col, aggfunc="first")


def row_rank_corr(A, B, min_names=30):
    valid = (A.notna() & B.notna())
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
        c = num.to_numpy(dtype=float) / np.sqrt(va.to_numpy(dtype=float) * vb.to_numpy(dtype=float))
    return pd.Series(c, index=valid.index).where(n >= min_names).dropna().mean()


def main():
    panel = pd.read_parquet(REPO / "research/2026-11_gtja191_first_batch/result/panel.parquet",
                            columns=["date", "ticker", "pool", "tradable"] + CTRL)
    panel["date"] = pd.to_datetime(panel["date"])
    new = pd.read_parquet(RES / "asof1430.parquet")
    new["date"] = pd.to_datetime(new["date"])
    new = new.rename(columns={c: f"a_{c}" for c in new.columns if c not in ("date", "ticker")})
    df = panel.merge(new, on=["date", "ticker"], how="left")
    df = df[(df["tradable"].fillna(False)) & (df["pool"] == "min")]

    W = {c: wide(df, c) for c in CTRL}
    W.update({c: wide(df, "a_" + c) for c in INTRADAY})
    for f in NEWGTJA:
        W["a_" + f] = wide(df, "a_" + f)

    print("日内特征 vs 现有因子（截面秩相关，min 池）")
    print("=" * 92)
    for f in INTRADAY:
        row = {c: round(row_rank_corr(W[f], W[c]), 3) for c in CTRL}
        print(f"{f:14s} " + "  ".join(f"{k}={v:+.3f}" for k, v in row.items()))
    print("\n新 GTJA(14:30) vs 旧控制变量")
    print("=" * 92)
    for f in NEWGTJA:
        row = {c: round(row_rank_corr(W["a_" + f], W[c]), 3) for c in CTRL}
        print(f"{f:14s} " + "  ".join(f"{k}={v:+.3f}" for k, v in row.items()))
    print("\n日内特征两两相关（抽样）")
    print("=" * 92)
    for i, a in enumerate(INTRADAY):
        for b in INTRADAY[i + 1:]:
            c = row_rank_corr(W[a], W[b])
            if abs(c) >= 0.3:
                print(f"  {a} vs {b}: {c:+.3f}")


if __name__ == "__main__":
    main()
