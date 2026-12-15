#!/usr/bin/env python3
"""方向复核 + v9 更新候选：在残差层（真正进入得分的那一层）看方向。

平台 sign 作用在**残差**上（run.py: blend = sum(res * SIGNALS[s])），因此方向必须
在残差层判断；原始信号 IC 只作为构造自检。

产出：
  result/sign_direction.csv   四个信号 raw / residual 在 min/mac × 两个标签上的 IC
  result/v9_variants.csv      更新候选得分的 IC 与组合层指标（仓库标准成本）
"""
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
BY = tuple(CFG["z"]["by"])
pf = CFG["portfolio"]
LAB = CFG["labels"]["primary"]
LAB_P = CFG["labels"]["platform"]
SIGS = ["r5_1", "r8_3", "r5_3", "r6_2"]


def row_ic(A, B, min_names=30):
    valid = (A.notna() & B.notna()).where(lambda x: x.notna(), False).astype(bool)
    n = valid.sum(axis=1).astype(float)
    ra = A.where(valid).rank(axis=1); rb = B.where(valid).rank(axis=1)
    nn = n.where(n > 0)
    ma, mb = ra.sum(axis=1) / nn, rb.sum(axis=1) / nn
    num = (ra * rb).sum(axis=1) / nn - ma * mb
    va = (ra * ra).sum(axis=1) / nn - ma ** 2
    vb = (rb * rb).sum(axis=1) / nn - mb ** 2
    with np.errstate(invalid="ignore", divide="ignore"):
        c = pd.Series(num.to_numpy(float) / np.sqrt(va.to_numpy(float) * vb.to_numpy(float)),
                      index=valid.index)
    return c.where(n >= min_names).dropna()


def wide(d, col, pool):
    x = d[(d["pool"] == pool) & d[col].notna()]
    return x.pivot_table(index="date", columns="ticker", values=col, aggfunc="first")


def tier_mult():
    v = pd.read_parquet(CFG["data"]["index_volume"])[pf["tier"]["index"]]
    v.index = pd.to_datetime(v.index)
    n = int(pf["tier"]["window"])
    xb = np.arange(float(n)); xb -= xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(n, min_periods=n).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == pf["tier"]["bar"]].copy()
    at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def portfolio(df, score_col, n_min, tier):
    sub = df[df[score_col].notna()].copy()
    sub["rk"] = sub.groupby(list(BY), observed=True)[score_col].rank(ascending=False)
    picks = sub[((sub["pool"] == "mac") & (sub["rk"] <= pf["n_mac"])) |
                ((sub["pool"] == "min") & (sub["rk"] <= n_min))]
    eq = picks.groupby("date")[LAB].mean()
    mult = tier.reindex(eq.index)
    expo = pf["budget"] * mult
    gross = eq * expo
    cost = pf["cost_one_way"] * (expo.fillna(0.0) + expo.shift(1).fillna(0.0))
    net = (gross - cost).dropna()
    hi = (mult > 0.5).fillna(False)
    unit = eq[hi].dropna()
    nav = (1 + net).cumprod()
    ann = float(nav.iloc[-1] ** (252 / len(net)) - 1)
    cal = pd.DatetimeIndex(sorted(df["date"].unique()))
    split = pd.Timestamp(CFG["sample"]["split"])
    oos_start = cal[int(cal.searchsorted(split)) + int(CFG["sample"]["embargo_days"])]
    o = net.loc[oos_start:]; o_u = eq[hi].loc[oos_start:].dropna()
    keep5 = net.sort_values(ascending=False).iloc[5:]
    return {
        "n_min": n_min,
        "unit_bp": round(float(unit.mean()) * 1e4, 2),
        "unit_t": round(newey_west_t(unit, 20), 2),
        "net_ann_pct": round(ann * 100, 2),
        "sharpe": round(ann / (net.std(ddof=1) * np.sqrt(252)), 2),
        "mdd_pct": round(float((nav / nav.cummax() - 1).min()) * 100, 2),
        "drop5_pct": round(float((1 + keep5).prod() ** (252 / len(keep5)) - 1) * 100, 2),
        "oos_unit_bp": round(float(o_u.mean()) * 1e4, 2),
        "oos_net_pct": round(float((1 + o).prod() ** (252 / len(o)) - 1) * 100, 2) if len(o) > 20 else np.nan,
        "days": len(net),
    }


def main():
    df = pd.read_parquet(HERE / "result/signals.parquet")
    rows = []
    for lab in (LAB, LAB_P):
        for pool in ("min", "mac"):
            sub = df[df["pool"] == pool]
            L = wide(sub, lab, pool)
            for s in SIGS:
                for kind, col in (("raw", s), ("resid", s + "_res")):
                    ic = row_ic(wide(sub, col, pool), L)
                    if len(ic) < 50:
                        continue
                    rows.append({"label": lab, "pool": pool, "factor": col, "kind": kind,
                                 "ic": round(float(ic.mean()), 5), "t_nw": round(newey_west_t(ic, 20), 2),
                                 "n": len(ic)})
    d = pd.DataFrame(rows)
    d.to_csv(HERE / "result/sign_direction.csv", index=False)
    print("\n== 原始信号 vs 残差信号 IC（min 池） ==")
    print(d[(d["pool"] == "min")].pivot_table(index=["label", "factor"], columns="kind",
                                               values=["ic", "t_nw"]).to_string())

    # 更新候选：符号取残差层 IC 的符号
    sign = {}
    for s in SIGS:
        v = d[(d.pool == "min") & (d.label == LAB) & (d.factor == s + "_res")]["ic"].iloc[0]
        sign[s] = 1.0 if v >= 0 else -1.0
    print("\n残差层方向 ->", sign)

    variants = {
        "v9_i096(原)": (["r5_1", "r8_3"], [1.0, 1.0]),
        "v9_i216(原)": (["r5_3", "r6_2"], [1.0, -1.0]),
        "v9_r83": (["r8_3"], [1.0]),
        "v9_r83_r53": (["r8_3", "r5_3"], [1.0, 1.0]),
        "v9_i216_fix": (["r5_3", "r6_2"], [1.0, 1.0]),
        "v9_all4_fix": (["r5_1", "r8_3", "r5_3", "r6_2"],
                        [sign["r5_1"], sign["r8_3"], sign["r5_3"], sign["r6_2"]]),
    }
    for name, (parts, sg) in variants.items():
        blend = sum(df[s + "_res"] * w for s, w in zip(parts, sg)) / len(parts)
        df[name] = df["v8_z"] + float(CFG["residual"]["weight"]) * blend
    df["score_v8"] = df["v8_z"]

    out = []
    label_rows = []
    for name in ["score_v8"] + list(variants):
        sub = df[df[name].notna()]
        L = wide(sub, LAB, "min")
        ic = row_ic(wide(sub, name, "min"), L)
        label_rows.append({"score": name, "ic": round(float(ic.mean()), 5),
                           "t_nw": round(newey_west_t(ic, 20), 2), "n": len(ic)})
        for nm in (4, 50):
            r = portfolio(df, name, nm, tier_mult())
            r["score"] = name
            out.append(r)
    p = pd.DataFrame(out)
    p.to_csv(HERE / "result/v9_variants.csv", index=False)
    print("\n== 候变得分 IC（min, %s） ==" % LAB)
    print(pd.DataFrame(label_rows).to_string(index=False))
    print("\n== 组合层（仓库标准成本：单边×(今敞口+昨敞口)） ==")
    print(p[["score", "n_min", "unit_bp", "unit_t", "net_ann_pct", "sharpe", "mdd_pct",
             "drop5_pct", "oos_unit_bp", "oos_net_pct"]].to_string(index=False))


if __name__ == "__main__":
    main()
