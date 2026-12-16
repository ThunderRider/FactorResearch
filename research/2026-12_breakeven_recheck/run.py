#!/usr/bin/env python3
"""按订正后的盈亏平衡线（2×单边成本×τ）重判 watch 因子。

做法：把同一批构造放到新线下重读，不调权重、不换构造。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src" / "factorlab").is_dir())
sys.path.insert(0, str(REPO / "src"))
from factorlab.eval.ic import newey_west_t  # noqa: E402

RES = HERE / "result"
CFG = yaml.safe_load((HERE / "config.yaml").read_text(encoding="utf-8"))
BY = ("pool", "date")
LABEL = CFG["labels"]["primary"]
N_MAC, BUDGET, COST = 2, 0.96, 0.001
OOS_SPLIT = pd.Timestamp(CFG["sample"]["split"])
EMBARGO = int(CFG["sample"]["embargo_days"])
JUDGE = pd.Timestamp(CFG["sample"]["start"])


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def z(df, col):
    g = df.groupby(list(BY), observed=True)[col]
    mu, sd = g.transform("mean"), g.transform("std")
    return ((df[col] - mu) / sd.replace(0.0, np.nan)).clip(-3, 3)


def tier_mult() -> pd.Series:
    v = pd.read_parquet(CFG["data"]["index_volume"])["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(
        lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy(); at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def main() -> int:
    log("加载 ...")
    cols = ["date", "ticker", "pool", "tradable", LABEL,
            "vol_ratio", "amihud_lag", "ret_20d", "gtja_001", "gtja_057"]
    p = pd.read_parquet(REPO / CFG["data"]["panel"], columns=cols)
    p["date"] = pd.to_datetime(p["date"])
    ex = pd.read_parquet(REPO / CFG["data"]["extra"], columns=["date", "ticker", "g168"])
    ex["date"] = pd.to_datetime(ex["date"])
    p = p.merge(ex.rename(columns={"g168": "gtja_168"}), on=["date", "ticker"], how="left")
    p = p[p["tradable"].fillna(False)].copy()
    sig = pd.read_parquet(REPO / CFG["data"]["signals"],
                          columns=["date", "ticker", "score_v8", "score_i096"])
    sig["date"] = pd.to_datetime(sig["date"])
    p = p.merge(sig, on=["date", "ticker"], how="left")
    log(f"  {p.shape}")

    p["z_vol_ratio"] = z(p, "vol_ratio")
    p["z_amihud"] = z(p, "amihud_lag")
    p["z_ret20"] = z(p, "ret_20d")
    p["z_gtja001"] = z(p, "gtja_001")
    p["z_gtja057"] = z(p, "gtja_057")
    p["z_gtja168"] = z(p, "gtja_168")

    scores = {
        "v8 三因子": -p["z_vol_ratio"] + p["z_amihud"] - p["z_ret20"],
        "vol_ratio 单独": -p["z_vol_ratio"],
        "amihud_lag 单独": p["z_amihud"],
        "ret_20d 单独": -p["z_ret20"],
        "gtja_001": p["z_gtja001"],
        "gtja_057": -p["z_gtja057"],
        "gtja_168": p["z_gtja168"],
        "v9 i096": p["score_i096"],
    }

    tier = tier_mult()
    cal = pd.DatetimeIndex(sorted(p["date"].unique()))
    oos_start = cal[int(cal.searchsorted(OOS_SPLIT)) + EMBARGO]
    log(f"  OOS 起 {oos_start.date()}")

    rows = []
    for name, sc in scores.items():
        d = p.assign(score=sc)
        d = d[d["score"].notna()]
        if len(d) < 1000:
            continue
        d["rk"] = d.groupby(list(BY), observed=True)["score"].rank(ascending=False)
        for n_min in CFG["portfolio"]["n_min"]:
            picks = d[((d["pool"] == "mac") & (d["rk"] <= N_MAC))
                      | ((d["pool"] == "min") & (d["rk"] <= n_min))]
            if picks.empty:
                continue
            eq = picks.groupby("date")[LABEL].mean()
            mult = tier.reindex(eq.index)
            expo = BUDGET * mult
            gross = eq * expo
            w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                             / picks.groupby("date")["ticker"].transform("size").to_numpy())
            wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
            traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
            cost_act = COST * traded
            net = (gross - cost_act.reindex(gross.index).fillna(0.0)).dropna()
            tau = float(((traded / 2) / expo.reindex(traded.index).replace(0.0, np.nan)).mean())
            line = 2 * COST * tau
            hi = (mult > 0.5).fillna(False)
            unit = eq[hi].dropna()
            nav = (1 + net).cumprod()
            ann = float(nav.iloc[-1] ** (252 / len(net)) - 1)
            keep5 = net.sort_values(ascending=False).iloc[5:]
            ann5 = float((1 + keep5).prod() ** (252 / len(keep5)) - 1)
            o = net.loc[oos_start:]
            o_ann = float((1 + o).prod() ** (252 / len(o)) - 1) if len(o) > 20 else np.nan
            rows.append({
                "score": name, "n_min": n_min,
                "unit_bp": round(float(unit.mean()) * 1e4, 2),
                "unit_t": round(newey_west_t(unit, 20), 2),
                "tau": round(tau, 3),
                "line_bp": round(line * 1e4, 2),
                "line_with_cushion": round(line * 1.25 * 1e4, 2),
                "pass_line": bool(float(unit.mean()) > line * 1.25),
                "net_ann_pct": round(ann * 100, 2),
                "drop5_ann_pct": round(ann5 * 100, 2),
                "pass_k5": bool(ann5 > 0),
                "oos_ann_pct": round(o_ann * 100, 2) if np.isfinite(o_ann) else np.nan,
                "oos_unit_bp": round(float(eq[hi].loc[oos_start:].dropna().mean()) * 1e4, 2),
                "mdd_pct": round(float((nav / nav.cummax() - 1).min()) * 100, 2),
            })
    t = pd.DataFrame(rows)
    t.to_csv(RES / "recheck.csv", index=False)
    print("\n" + "=" * 132)
    print(t.to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
