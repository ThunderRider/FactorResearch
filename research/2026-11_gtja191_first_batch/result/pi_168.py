#!/usr/bin/env python3
"""gtja_168 与 V8 三因子的组合测试：置换重要性（含噪声对照）。

问题：168 与 vol_ratio 同族（秩相关 -0.47），一起进组合会不会互相吃掉？

  1. 直接比较：V8 三因子 / V8+168 / 168 单独 / V8+168(168 权重×2)
  2. 对 V8+168 做 PI（n_perm=20，噪声替换最后一个槽 = 168）
     vol_ratio 的 ΔSharpe 若在加入 168 后下降 → 两者在吃同一块信息

设定沿用 run_pi.py：两池各 20 只、budget 0.48、cap 0.19、成本 0.1%/边、label 1445→1115。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "src"))

from factorlab.audit import permutation as PI  # noqa: E402
from factorlab.portfolio import backtest, select  # noqa: E402

OUT = HERE / "result"
BY = ("pool", "date")
LABEL = "ret_1445_next_1115"
N_PICK, BUDGET, CAP, COST = 20, 0.48, 0.19, 0.0010
N_PERM = 20

V8 = {"vol_ratio": -1.0, "amihud_lag": 1.0, "ret_20d": -1.0}
V8_168 = {**V8, "gtja_168": 1.0}
ONLY_168 = {"gtja_168": 1.0}
V8_168x2 = {**V8, "gtja_168": 2.0}


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def main() -> int:
    log("加载 panel + extra ...")
    cols = ["date", "ticker", "pool", "tradable", LABEL] + list(V8)
    panel = pd.read_parquet(OUT / "panel.parquet", columns=cols)
    panel["date"] = pd.to_datetime(panel["date"])
    extra = pd.read_parquet(OUT / "extra_factors.parquet", columns=["date", "ticker", "g168"])
    panel = panel.merge(extra.rename(columns={"g168": "gtja_168"}),
                        on=["date", "ticker"], how="left")
    panel = panel[panel["tradable"].fillna(False)].copy()
    log(f"  {panel.shape}")

    def run_backtest(scored: pd.DataFrame) -> pd.Series:
        picks = select.top_n(scored, n=N_PICK, by=BY,
                             eligible="tradable" if "tradable" in scored.columns else None)
        picks = backtest.equal_weight(picks, by=BY, budget=BUDGET, cap=CAP)
        return backtest.backtest(picks, label=LABEL, cost_one_way=COST)["net"]

    def scored_frame(weights: dict[str, float]) -> pd.DataFrame:
        names = list(weights)
        z = select.zscore(panel, names, by=BY, clip=3.0)
        z = z[z["tradable"].fillna(False)].copy()
        return select.composite(z, {f"{n}_z": w for n, w in weights.items()})

    def evaluate(weights, tag):
        net = run_backtest(scored_frame(weights)).dropna()
        sr = PI._sharpe(net)
        ann = float((1 + net).prod() ** (252 / len(net)) - 1)
        log(f"    {tag}: sharpe {sr:.4f}  net {ann * 100:.2f}%")
        return {"组合": tag, "sharpe": round(sr, 4), "net_ann_pct": round(ann * 100, 2)}

    log("1) 直接比较 ...")
    rows = [evaluate(w, t) for w, t in (
        (V8, "V8 三因子"),
        (V8_168, "V8 + 168"),
        (ONLY_168, "168 单独"),
        (V8_168x2, "V8 + 168(权重x2)"),
    )]
    cmp_df = pd.DataFrame(rows)
    cmp_df.to_csv(OUT / "pi168_composites.csv", index=False)

    log(f"2) PI on V8+168（n_perm={N_PERM}）...")
    names = list(V8_168)
    z = select.zscore(panel, names, by=BY, clip=3.0)
    z = z[z["tradable"].fillna(False)].copy()
    zc = {f"{n}_z": w for n, w in V8_168.items()}
    log(f"   z_cols = {zc}  last = {list(zc)[-1]}")
    pi = PI.permutation_importance(z, factor_z_cols=zc, run_backtest=run_backtest,
                                   by=BY, n_perm=N_PERM, include_noise_control=True)
    pi = PI.net_information(pi)
    pi.to_csv(OUT / "pi168_permutation.csv", index=False)

    print("\n" + "=" * 92)
    print("[1] composites")
    print(cmp_df.to_string(index=False))
    print("\n" + "=" * 92)
    print("[2] permutation importance (V8+168; noise replaces gtja_168 slot)")
    print(pi.to_string(index=False, float_format=lambda x: f"{x: .4f}"))
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
