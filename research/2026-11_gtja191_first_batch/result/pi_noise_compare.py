#!/usr/bin/env python3
"""只跑 base + 两种 noise 口径，比较标准化本身有没有影响。

旧口径（等价于"不标准化"，也是修复前会 KeyError 的那条路）：
    直接把原始 N(0,1) 写进 ``__noise___z``，跳过按组标准化。
新口径（修复后）：
    ``zscore(frame, ["__noise__"], by=("pool","date"), clip=3.0)``。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "src"))

from factorlab.audit import permutation as PI  # noqa: E402
from factorlab.portfolio import backtest, select  # noqa: E402

cfg = yaml.safe_load((HERE / "config.yaml").read_text(encoding="utf-8"))
t0 = time.time()
print("load panel ...", flush=True)
panel = pd.read_parquet(REPO / cfg["data"]["panel"])
panel["date"] = pd.to_datetime(panel["date"])

keep = {"gtja_057": -1.0, "gtja_001": 1.0, "gtja_117": 1.0}
factors = {f["id"]: float(f["direction"]) for f in cfg["factors"] if f["id"] in keep}
pf, label, by = cfg["portfolio"], cfg["labels"]["primary"], ("pool", "date")

z = select.zscore(panel, list(factors), by=by, clip=pf["z_clip"])
if "tradable" in z.columns:
    z = z[z["tradable"].fillna(False)].copy()
z_cols = {f + "_z": w for f, w in factors.items()}
cols = list(z_cols)


def run_backtest(scored):
    picks = select.top_n(scored, n=pf["n_picks_per_pool"], by=by,
                         eligible="tradable" if "tradable" in scored.columns else None)
    picks = backtest.equal_weight(picks, by=by, budget=pf["budget"], cap=pf["max_weight"])
    return backtest.backtest(picks, label=label, cost_one_way=pf["cost_one_way"])["net"]


def sr(scored):
    return PI._sharpe(run_backtest(scored))


base = sr(select.composite(z, z_cols))
print(f"base = {base:.4f}  ({time.time()-t0:.0f}s)", flush=True)

N = 10
rng = np.random.default_rng(0)
# 复刻 run_pi 的 rng 消耗顺序：先 3 组 shuffle × N
for _ in range(3 * N):
    rng.standard_normal(1)

res = [{"variant": "base", "sharpe": base}]

# 旧口径：原始 N(0,1) 直接当 __noise___z（跳过标准化）
sims = []
for _ in range(N):
    f = z.copy()
    f["__noise___z"] = rng.standard_normal(len(f))
    w = dict(z_cols); w.pop(cols[-1]); w["__noise__"] = z_cols[cols[-1]]
    sims.append(sr(select.composite(f, w)))
res.append({"variant": "noise 不标准化", "sharpe": float(np.nanmean(sims)),
            "std": float(np.nanstd(sims))})
print(f"noise 不标准化 = {res[-1]['sharpe']:.4f} ± {res[-1]['std']:.4f}  "
      f"({time.time()-t0:.0f}s)", flush=True)

# 新口径：按组 zscore + clip
sims = []
for _ in range(N):
    f = z.copy()
    f["__noise__"] = rng.standard_normal(len(f))
    f = select.zscore(f, ["__noise__"], by=by, clip=3.0)
    w = dict(z_cols); w.pop(cols[-1]); w["__noise__"] = z_cols[cols[-1]]
    sims.append(sr(select.composite(f, w)))
res.append({"variant": "noise 按组标准化", "sharpe": float(np.nanmean(sims)),
            "std": float(np.nanstd(sims))})
print(f"noise 按组标准化 = {res[-1]['sharpe']:.4f} ± {res[-1]['std']:.4f}  "
      f"({time.time()-t0:.0f}s)", flush=True)

df = pd.DataFrame(res)
df["delta_vs_base"] = (base - df["sharpe"]).round(4)
out = HERE / "result" / "pi_noise_compare.csv"
df.to_csv(out, index=False)
print("\n" + "=" * 80)
print(df.to_string(index=False))
print(f"\n两口径差 = {res[1]['sharpe'] - res[2]['sharpe']:+.4f} "
      f"（组内 std 各为 {res[1]['std']:.4f} / {res[2]['std']:.4f}）")
print(f"写出 {out}")
