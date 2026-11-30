#!/usr/bin/env python3
"""before/after 对照：permutation.py 的 noise control 加 zscore 前后差多少。

复刻 run_pi.py 的设定（gtja_057/001/117，两池 20 只），
只替换 noise control 的两种实现：
  旧（无 zscore）：__noise__ = N(0,1) 直接进 composite
  新（有 zscore）：__noise__ 再按 (pool,date) 标准化 + 截尾 ±3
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
print(f"  {panel.shape}  {time.time()-t0:.0f}s  labels={cfg['labels']['primary']}", flush=True)

keep = {"gtja_057": -1.0, "gtja_001": 1.0, "gtja_117": 1.0}
factors = {f["id"]: float(f["direction"]) for f in cfg["factors"] if f["id"] in keep}
pf = cfg["portfolio"]
label = cfg["labels"]["primary"]
by = ("pool", "date")

z = select.zscore(panel, list(factors), by=by, clip=pf["z_clip"])
if "tradable" in z.columns:
    z = z[z["tradable"].fillna(False)].copy()
print(f"  z cols={list(z.columns)}  tradable 后 {z.shape}", flush=True)
z_cols = {f + "_z": w for f, w in factors.items()}
cols = list(z_cols)
print("  factor_z_cols =", z_cols, " last =", cols[-1], flush=True)


def run_backtest(scored: pd.DataFrame) -> pd.Series:
    picks = select.top_n(scored, n=pf["n_picks_per_pool"], by=by,
                         eligible="tradable" if "tradable" in scored.columns else None)
    picks = backtest.equal_weight(picks, by=by, budget=pf["budget"], cap=pf["max_weight"])
    return backtest.backtest(picks, label=label, cost_one_way=pf["cost_one_way"])["net"]


def sr(scored):
    return PI._sharpe(run_backtest(scored))


print("base ...", flush=True)
base = sr(select.composite(z, z_cols))
print(f"  base sharpe = {base:.4f}  ({time.time()-t0:.0f}s)", flush=True)

N = 10
rows = [{"variant": "base", "sharpe": base}]

# shuffle 三个因子（与 run_pi 同样的 rng 顺序）
rng = np.random.default_rng(0)
for c in cols:
    sims = []
    for _ in range(N):
        f = z.copy()
        f[c] = PI.shuffle_within_groups(f, c, by=by, rng=rng)
        sims.append(sr(select.composite(f, z_cols)))
    rows.append({"variant": f"shuffle:{c}", "sharpe": float(np.nanmean(sims)),
                 "std": float(np.nanstd(sims))})
    print(f"  shuffle:{c} = {rows[-1]['sharpe']:.4f} ({time.time()-t0:.0f}s)", flush=True)

# ---- noise：旧口径（不 zscore）----
sims_old = []
for _ in range(N):
    f = z.copy()
    f["__noise__"] = rng.standard_normal(len(f))
    w = dict(z_cols); w.pop(cols[-1]); w["__noise__"] = z_cols[cols[-1]]
    sims_old.append(sr(select.composite(f, w)))
rows.append({"variant": "noise 旧口径(不 zscore)", "sharpe": float(np.nanmean(sims_old)),
             "std": float(np.nanstd(sims_old))})
print(f"  noise old = {rows[-1]['sharpe']:.4f} ({time.time()-t0:.0f}s)", flush=True)

# ---- noise：新口径（zscore + clip）----
sims_new = []
for _ in range(N):
    f = z.copy()
    f["__noise__"] = rng.standard_normal(len(f))
    f = select.zscore(f, ["__noise__"], by=by, clip=3.0)
    w = dict(z_cols); w.pop(cols[-1]); w["__noise__"] = z_cols[cols[-1]]
    sims_new.append(sr(select.composite(f, w)))
rows.append({"variant": "noise 新口径(zscore)", "sharpe": float(np.nanmean(sims_new)),
             "std": float(np.nanstd(sims_new))})
print(f"  noise new = {rows[-1]['sharpe']:.4f} ({time.time()-t0:.0f}s)", flush=True)

res = pd.DataFrame(rows)
res["delta_vs_base"] = (base - res["sharpe"]).round(4)
out = HERE / "result" / "pi_before_after.csv"
res.to_csv(out, index=False)
print("\n" + "=" * 90)
print(res.to_string(index=False))
print(f"\n旧 − 新 的 noise sharpe 差 = {rows[-2]['sharpe'] - rows[-1]['sharpe']:+.4f}")
print(f"噪声两口径的 std（10 次）= {rows[-2]['std']:.4f} / {rows[-1]['std']:.4f}")
print(f"写出 {out}")
