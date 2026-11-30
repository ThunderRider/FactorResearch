#!/usr/bin/env python3
"""加上斜率档位后，分别测 V8 与 GTJA191 的有效因子。

档位（照 V8）：399303 30m 成交量 72 根线性回归斜率 > 0 → 1.0，否则 0.01，取前一日。
组合：mac 2 只 + min N 只；每只 = 0.96 × 档位 / (2+N)；成本 0.1%/边 × (今昨敞口)。

测的因子集（"191 的有效因子" = 通过门 3+4 的四个）：
  V8 三因子：vol_ratio(-) / amihud_lag(+) / ret_20d(-)
  191 有效：gtja_057(-) / gtja_001(+) / gtja_168(+) / gtja_102(-)

比较对象（每个都跑 N_min = 4 与 50 两种宽度）：
  1. V8 三因子
  2. 191 四因子等权
  3. V8 + 191（七因子等权）
  4. 191 每个单独（看谁有用）
"""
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

DATA = Path("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq")
OUT = HERE if HERE.name == "result" else HERE / "result"
BY = ("pool", "date")
LABEL = "ret_1445_next_1115"
BUDGET, COST, LOW = 0.96, 0.001, 0.01
JUDGE = pd.Timestamp("2023-09-11")

V8 = {"vol_ratio": -1.0, "amihud_lag": 1.0, "ret_20d": -1.0}
G191 = {"gtja_057": -1.0, "gtja_001": 1.0, "gtja_168": 1.0, "gtja_102": -1.0}
ALL7 = {**V8, **G191}


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def tier_mult() -> pd.Series:
    v = pd.read_parquet(DATA / "cn_index_30m_post_volume_20200101_20260518.parquet")["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0)
    xb = xb - xb.mean()
    den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(
        lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy()
    at.index = at.index.normalize()
    score = (at > 0).astype(float).where(at.notna())
    return score.shift(1)


def perf(net: pd.Series):
    s = pd.Series(net).dropna()
    if len(s) < 30:
        return {}
    nav = (1 + s).cumprod()
    ann = float(nav.iloc[-1] ** (252 / len(s)) - 1)
    vol = float(s.std(ddof=1)) * np.sqrt(252)
    return {"net_ann_pct": round(ann * 100, 2),
            "sharpe": round(ann / vol, 2) if vol else np.nan,
            "mdd_pct": round(float((nav / nav.cummax() - 1).min()) * 100, 2)}


def main() -> int:
    log("加载 ...")
    panel = pd.read_parquet(OUT / "panel.parquet",
                            columns=["date", "ticker", "pool", "tradable", LABEL]
                            + list(V8) + ["gtja_057", "gtja_001"])
    panel["date"] = pd.to_datetime(panel["date"])
    extra = pd.read_parquet(OUT / "extra_factors.parquet",
                            columns=["date", "ticker", "g168", "g102"])
    extra = extra.rename(columns={"g168": "gtja_168", "g102": "gtja_102"})
    panel = panel.merge(extra, on=["date", "ticker"], how="left")
    panel = panel[panel["tradable"].fillna(False)].copy()
    log(f"  {panel.shape}")

    # z 分数（一次算好 7 个）
    names = list(ALL7)
    z = panel[["date", "ticker", "pool", "tradable", LABEL]].copy()
    g = panel.groupby(list(BY), observed=True)
    for n in names:
        mu = g[n].transform("mean")
        sd = g[n].transform("std")
        z[n + "_z"] = ((panel[n] - mu) / sd.replace(0.0, np.nan)).clip(-3, 3)
    log("  z 完成")

    tier = tier_mult()
    log(f"  档位高档日占比 {float((tier > 0.5).mean()):.3f}，"
        f"高档日 {int((tier > 0.5).sum())}/{int(tier.notna().sum())}")

    def run(weights: dict, n_min: int) -> dict:
        cols = [f"{k}_z" for k in weights]
        sc = sum(z[c] * w for c, w in zip(cols, weights.values()))
        zz = z.assign(score=sc)
        zz = zz[zz["score"].notna()]
        zz["rk"] = zz.groupby(list(BY), observed=True)["score"].rank(ascending=False)
        n_mac = 2
        keep = ((zz["pool"] == "mac") & (zz["rk"] <= n_mac)) | \
               ((zz["pool"] == "min") & (zz["rk"] <= n_min))
        picks = zz[keep]
        npick = picks.groupby("date").size()
        eq = picks.groupby("date")[LABEL].mean()
        mult = tier.reindex(eq.index)
        expo = BUDGET * mult
        gross = eq * expo
        cost = COST * (expo.fillna(0.0) + expo.shift(1).fillna(0.0))
        net = (gross - cost).dropna()
        # 单位敞口（仅高档日）
        hi = (mult > 0.5).fillna(False)
        unit = eq[hi].dropna()
        out = {"N_min": n_min, "n_picks_med": int(npick.median())}
        out.update(perf(net))
        out.update({"unit_bp": round(float(unit.mean()) * 1e4, 2) if len(unit) else np.nan,
                    "unit_t": round(newey_west_t(unit, 20), 2) if len(unit) > 20 else np.nan,
                    "high_days": int(hi.sum())})
        # 分年
        by = net.groupby(net.index.year).apply(
            lambda s: round(float(((1 + s).prod() - 1) * 100), 1))
        for k, v in by.items():
            out[f"y{k}"] = v
        return out

    rows = []
    combos = [("V8 三因子", V8), ("191 四因子", G191), ("七因子等权", ALL7)]
    combos += [(f"191 单独: {k}", {k: v}) for k, v in G191.items()]
    for n_min in (4, 50):
        for tag, w in combos:
            log(f"  {tag}  N_min={n_min}")
            r = run(w, n_min)
            rows.append({"组合": tag, **r})
    res = pd.DataFrame(rows)
    res.to_csv(OUT / "tier_compare.csv", index=False)

    show = ["组合", "N_min", "unit_bp", "unit_t", "net_ann_pct", "sharpe", "mdd_pct", "high_days"]
    print("\n" + "=" * 118)
    print("加上斜率档位后的对比（高档日单位敞口 = 与 20bp 盈亏线比的核心指标）")
    print(res[show].to_string(index=False))
    print("\n分年净收益（%）：")
    ycols = [c for c in res.columns if c.startswith("y2")]
    print(res[["组合", "N_min"] + ycols].to_string(index=False))
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
