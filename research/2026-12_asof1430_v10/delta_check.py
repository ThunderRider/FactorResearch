#!/usr/bin/env python3
"""V10 vs V8 增量显著性：ΔIC 配对 NW t + Δnet 日收益配对 t（N=50, cost 0.1%）。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path("/home/pl_ubuntu/my_quantproject/FactorResearch/research/2026-12_asof1430_v10")
REPO = Path("/home/pl_ubuntu/my_quantproject/FactorResearch")
sys.path.insert(0, str(REPO / "src"))
from factorlab.eval.ic import newey_west_t  # noqa: E402

LABEL = "ret_1445_next_1115"


def main():
    sc = pd.read_parquet(HERE / "result" / "v10_scores.parquet")
    sc["date"] = pd.to_datetime(sc["date"])
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    d = sc.merge(lab, on=["date", "ticker"], how="left")
    d = d[d[LABEL].notna()].copy()

    mn = d[d["pool"] == "min"].copy()
    ics = {}
    b = mn.pivot_table(index="date", columns="ticker", values=LABEL, aggfunc="first")
    for k in ("v8", "v10_w0.25", "v10_w0.5", "v10_w1.0"):
        a = mn.pivot_table(index="date", columns="ticker", values=k, aggfunc="first")
        valid = a.notna() & b.notna()
        ra = a.where(valid).rank(axis=1)
        rb = b.where(valid).rank(axis=1)
        n = valid.sum(axis=1)
        nn = n.where(n > 0)
        ma, mb = ra.sum(axis=1) / nn, rb.sum(axis=1) / nn
        cov = (ra * rb).sum(axis=1) / nn - ma * mb
        va = (ra * ra).sum(axis=1) / nn - ma ** 2
        vb = (rb * rb).sum(axis=1) / nn - mb ** 2
        with np.errstate(invalid="ignore", divide="ignore"):
            ic = pd.Series(cov.to_numpy(float) / np.sqrt(va.to_numpy(float) * vb.to_numpy(float)), index=cov.index)
        ics[k] = ic.where(n >= 30).dropna().loc["2023-09-11":]
    for k in ("v10_w0.25", "v10_w0.5", "v10_w1.0"):
        diff = (ics[k] - ics["v8"]).dropna()
        print(f"ΔIC {k} - v8: mean={diff.mean():.5f}  NW t={newey_west_t(diff, 20):.2f}  n={len(diff)}")

    v = pd.read_parquet("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq/cn_index_30m_post_volume_20200101_20261214.parquet")["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy(); at.index = at.index.normalize()
    tier = (at > 0).astype(float).where(at.notna()).shift(1)
    nets = {}
    for k in ("v8", "v10_w0.25", "v10_w0.5", "v10_w1.0"):
        s = d[["date", "ticker", "pool", LABEL, k]].dropna()
        s["rk"] = s.groupby(["pool", "date"])[k].rank(ascending=False)
        picks = s[((s["pool"] == "mac") & (s["rk"] <= 2)) | ((s["pool"] == "min") & (s["rk"] <= 50))]
        eq = picks.groupby("date")[LABEL].mean()
        mult = tier.reindex(eq.index); expo = 0.96 * mult
        w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                         / picks.groupby("date")["ticker"].transform("size").to_numpy())
        wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
        traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
        net = (eq * expo - 0.001 * traded.reindex(eq.index).fillna(0.0)).dropna().loc["2023-09-11":]
        nets[k] = net
    a0 = float((1 + nets["v8"]).prod() ** (252 / len(nets["v8"])) - 1)
    for k in ("v10_w0.25", "v10_w0.5", "v10_w1.0"):
        a1 = float((1 + nets[k]).prod() ** (252 / len(nets[k])) - 1)
        diff = (nets[k] - nets["v8"]).dropna()
        print(f"Δnet {k} - v8: 年化 {a1*100:.2f}% vs {a0*100:.2f}%  Δ={100*(a1-a0):+.2f}pp  "
              f"日均Δ={diff.mean()*1e4:+.2f}bp  NW t={newey_west_t(diff, 20):.2f}")


if __name__ == "__main__":
    main()
