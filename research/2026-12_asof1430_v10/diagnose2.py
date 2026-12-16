#!/usr/bin/env python3
"""补充诊断：V8 头部；ret_20d 极值；头部市值/换手画像。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path("/home/pl_ubuntu/my_quantproject/FactorResearch/research/2026-12_asof1430_v10")
REPO = Path("/home/pl_ubuntu/my_quantproject/FactorResearch")
sys.path.insert(0, str(REPO / "src"))
from factorlab.eval.ic import newey_west_t  # noqa: E402

DATA = Path("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq")
LABEL = "ret_1445_next_1115"


def main():
    sc = pd.read_parquet(HERE / "result" / "v10_scores.parquet")
    sc["date"] = pd.to_datetime(sc["date"])
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    d = sc.merge(lab, on=["date", "ticker"], how="left")
    d = d[d[LABEL].notna() & (d["date"] >= pd.Timestamp("2023-09-11"))].copy()
    mn = d[d["pool"] == "min"].copy()

    print("=== A. V8 的分位收益（min，全部日期）===")
    mn["rk8"] = mn.groupby("date")["v8"].rank(ascending=False)
    for a, b in [(1, 1), (2, 2), (3, 3), (4, 4), (5, 10), (11, 20), (21, 50), (51, 100), (101, 200), (201, 5000)]:
        x = mn[(mn["rk8"] >= a) & (mn["rk8"] <= b)]
        ser = x.groupby("date")[LABEL].mean().dropna()
        print(f"rank {a}-{b}: {ser.mean()*1e4:7.2f}bp  t={newey_west_t(ser,20):5.2f}")

    print("\n=== B. 前 4 名 vs 其余：V10 得分 & 原始字段 ===")
    mn["rk"] = mn.groupby("date")["v10_w0.25"].rank(ascending=False)
    new = pd.read_parquet(REPO / "research/2026-12_asof1430/result/asof1430_ext.parquet")
    new["date"] = pd.to_datetime(new["date"]).dt.normalize()
    mm = mn.merge(new[["date", "ticker", "ret_20d", "vol_ratio", "tail_share", "bar_skew",
                        "signed_vol", "gtja_168", "gtja_102", "intraday_vol"]],
                  on=["date", "ticker"], how="left")
    mc = pd.read_parquet(DATA / "cn_stock_market_cap_20200101_20261214.parquet")
    mc.index = pd.to_datetime(mc.index)
    mcl = mc.stack().rename("mktcap").reset_index(); mcl.columns = ["date", "ticker", "mktcap"]
    tt = pd.read_parquet(DATA / "cn_stock_total_turnover_20200101_20261214.parquet")
    tt.index = pd.to_datetime(tt.index)
    tl = tt.stack().rename("amt").reset_index(); tl.columns = ["date", "ticker", "amt"]
    mm = mm.merge(mcl, on=["date", "ticker"], how="left").merge(tl, on=["date", "ticker"], how="left")
    mm["mktcap_yi"] = mm["mktcap"] / 1e8
    mm["turn_pct"] = mm["amt"] / mm["mktcap"] * 100
    for name, sub in [("top4", mm[mm["rk"] <= 4]), ("rank5-10", mm[(mm["rk"] > 4) & (mm["rk"] <= 10)]),
                      ("top50", mm[mm["rk"] <= 50]), ("all", mm)]:
        print(f"{name:8s} n={len(sub):7d}  mktcap(亿)={sub['mktcap_yi'].mean():8.1f}  "
              f"turn%={sub['turn_pct'].mean():6.2f}  ret20={sub['ret_20d'].mean():7.3f}  "
              f"vol_ratio={sub['vol_ratio'].mean():6.2f}")

    print("\n=== C. 按 ret_20d 分位的前瞻收益（min 池）===")
    mm["r20rk"] = mm.groupby("date")["ret_20d"].rank(pct=True)
    for a, b, name in [(0.0, 0.01, "0-1%"), (0.01, 0.05, "1-5%"), (0.05, 0.2, "5-20%"),
                       (0.2, 0.5, "20-50%"), (0.5, 0.8, "50-80%"), (0.8, 0.95, "80-95%"),
                       (0.95, 0.99, "95-99%"), (0.99, 1.0, "99-100%")]:
        x = mm[(mm["r20rk"] >= a) & (mm["r20rk"] < b)]
        ser = x.groupby("date")[LABEL].mean().dropna()
        print(f"ret20 pct {name:8s}: {ser.mean()*1e4:7.2f}bp  t={newey_west_t(ser,20):5.2f}")

    print("\n=== D. top4 的 ret_20d 分布 ===")
    print(mm[mm["rk"] <= 4]["ret_20d"].describe().round(3).to_string())
    print("top4 中 ret_20d < -0.3 占比:", round((mm[mm["rk"] <= 4]["ret_20d"] < -0.3).mean(), 3))
    print("all 中 ret_20d < -0.3 占比:", round((mm["ret_20d"] < -0.3).mean(), 3))
    return 0


if __name__ == "__main__":
    sys.exit(main())
