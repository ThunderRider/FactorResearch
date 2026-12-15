#!/usr/bin/env python3
"""wpqc v9：V8 + 0.25 × 双分支残差信号。

用法：
    python run.py --stage signals     # 构造四条信号 + 残差 + v9 得分
    python run.py --stage factor      # 门 3：IC / 方向 / 与 V8 的相关
    python run.py --stage portfolio   # 门 5：组合层 + 换手诊断
"""
from __future__ import annotations

import argparse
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
BY = tuple(CFG["z"]["by"])
CLIP = float(CFG["z"]["clip"])
WIN = int(CFG["window"]["roll"])
MINP = int(CFG["window"]["min_periods"])
W = float(CFG["residual"]["weight"])

RAW = ["vol_ratio", "amihud_lag", "ret_20d", "vol_20d", "log_amt20", "amt20_lag", "gtja_049"]
EXTRA = ["g093", "g111"]
SIGNALS = {
    "r5_1": +1.0,
    "r8_3": +1.0,
    "r5_3": +1.0,
    "r6_2": -1.0,
}


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


# --------------------------------------------------------------------------- 数据
def load_panel() -> pd.DataFrame:
    cols = (["date", "ticker", "pool", "tradable",
             CFG["labels"]["primary"], CFG["labels"]["platform"]] + RAW)
    p = pd.read_parquet(REPO / CFG["data"]["panel"], columns=cols)
    p["date"] = pd.to_datetime(p["date"])
    e = pd.read_parquet(REPO / CFG["data"]["extra"], columns=["date", "ticker"] + EXTRA)
    e["date"] = pd.to_datetime(e["date"])
    p = p.merge(e, on=["date", "ticker"], how="left")
    p = p[p["tradable"].fillna(False)].copy()
    return p.sort_values(["ticker", "date"]).reset_index(drop=True)


def zscore_by(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    g = df.groupby(list(BY), observed=True)
    for c in cols:
        mu = g[c].transform("mean")
        sd = g[c].transform("std")
        df[c + "_z"] = ((df[c] - mu) / sd.replace(0.0, np.nan)).clip(-CLIP, CLIP)
    return df


def ts_ops(df: pd.DataFrame, col: str) -> pd.DataFrame:
    """按 ticker 的交易日序列算 Δ5 / mean5 / σ5。"""
    gt = df.groupby("ticker", observed=True, sort=False)
    df["d5_" + col] = df[col] - gt[col].shift(CFG["window"]["delta"])
    r = gt[col].rolling(WIN, min_periods=MINP)
    df["m5_" + col] = r.mean().reset_index(level=0, drop=True).sort_index()
    df["s5_" + col] = r.std().reset_index(level=0, drop=True).sort_index()
    return df


# --------------------------------------------------------------------------- 残差
def residualize(df: pd.DataFrame, col: str, controls: list[str]) -> pd.Series:
    """逐 (pool, date) 截面：col 对 controls 回归，返回标准化残差。"""
    out = pd.Series(np.nan, index=df.index, dtype="float64")
    keys = list(BY)
    for _, idx in df.groupby(keys, observed=True).groups.items():
        sub = df.loc[idx]
        y = sub[col].to_numpy(dtype=float)
        X = np.column_stack([np.ones(len(sub))] + [sub[c].to_numpy(dtype=float) for c in controls])
        ok = np.isfinite(y) & np.isfinite(X).all(axis=1)
        if ok.sum() < 50:
            continue
        beta, *_ = np.linalg.lstsq(X[ok], y[ok], rcond=None)
        res = np.full(len(sub), np.nan)
        res[ok] = y[ok] - X[ok] @ beta
        out.loc[sub.index] = res
    g = df.groupby(list(BY), observed=True)
    mu = out.groupby([df["pool"], df["date"]]).transform("mean")
    sd = out.groupby([df["pool"], df["date"]]).transform("std")
    return ((out - mu) / sd.replace(0.0, np.nan)).clip(-CLIP, CLIP)


# --------------------------------------------------------------------------- 构造
def build() -> pd.DataFrame:
    RES.mkdir(parents=True, exist_ok=True)
    log("加载面板 ...")
    df = load_panel()
    log(f"  {df.shape}")

    log("截面 z-score ...")
    df = zscore_by(df, RAW + EXTRA)
    log("时序 Δ5 / mean5 / σ5 ...")
    for c in ["amihud_lag", "amt20_lag", "vol_ratio", "gtja_049", "g111", "g093", "ret_20d", "vol_20d"]:
        df = ts_ops(df, c + "_z")

    log("四条信号 ...")
    df["r5_1"] = df["d5_amihud_lag_z"] * (df["s5_amt20_lag_z"] - df["m5_vol_ratio_z"])
    df["r8_3"] = df["d5_gtja_049_z"] * df["s5_g111_z"]
    df["r5_3"] = df["s5_amt20_lag_z"] - df["d5_g093_z"] * df["m5_gtja_049_z"]
    df["r6_2"] = df["d5_ret_20d_z"] * (
        df["m5_vol_ratio_z"] - (df["m5_amihud_lag_z"] + df["s5_vol_20d_z"]))

    log("V8 合成并标准化 ...")
    df["v8_raw"] = -df["vol_ratio_z"] + df["amihud_lag_z"] - df["ret_20d_z"]
    df = zscore_by(df, ["v8_raw"])
    df.rename(columns={"v8_raw_z": "v8_z"}, inplace=True)

    log("四条信号对 [v8_z, log_amt20_z, vol_20d_z] 取残差 ...")
    ctrl = ["v8_z", "log_amt20_z", "vol_20d_z"]
    for s in SIGNALS:
        df[s + "_res"] = residualize(df, s, ctrl)

    log("v9 得分 ...")
    for name, parts in CFG["variants"].items():
        blend = sum(df[s + "_res"] * SIGNALS[s] for s in parts) / len(parts)
        df["score_" + name] = df["v8_z"] + W * blend
    df["score_v8"] = df["v8_z"]

    keep = (["date", "ticker", "pool",
             CFG["labels"]["primary"], CFG["labels"]["platform"],
             "v8_z", "score_v8"] + list(SIGNALS)
            + [s + "_res" for s in SIGNALS]
            + ["score_" + k for k in CFG["variants"]])
    out = df[keep].copy()
    out.to_parquet(RES / "signals.parquet", index=False, compression="zstd")
    log(f"写出 {RES/'signals.parquet'}  {out.shape}")
    return out


# --------------------------------------------------------------------------- 门 3
def row_ic(A: pd.DataFrame, B: pd.DataFrame, min_names=30) -> pd.Series:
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
        c = pd.Series(num.to_numpy(dtype=float)
                      / np.sqrt(va.to_numpy(dtype=float) * vb.to_numpy(dtype=float)),
                      index=valid.index)
    return c.where(n >= min_names).dropna()


def wide(df, col, pool):
    d = df[(df["pool"] == pool) & df[col].notna()]
    return d.pivot_table(index="date", columns="ticker", values=col, aggfunc="first")


def stage_factor() -> None:
    df = pd.read_parquet(RES / "signals.parquet")
    cols = list(SIGNALS) + [s + "_res" for s in SIGNALS] + ["score_v8"] + \
           ["score_" + k for k in CFG["variants"]]
    rows = []
    for pool in ("min", "mac"):
        sub = df[df["pool"] == pool]
        for lab in (CFG["labels"]["primary"], CFG["labels"]["platform"]):
            L = wide(sub, lab, pool)
            for c in cols:
                F = wide(sub, c, pool)
                ic = row_ic(F, L)
                if len(ic) < 50:
                    continue
                rows.append({"pool": pool, "label": lab, "factor": c,
                             "n": len(ic), "ic": round(float(ic.mean()), 5),
                             "t_nw": round(newey_west_t(ic, 20), 2),
                             "pos": round(float((ic > 0).mean()), 3)})
    t = pd.DataFrame(rows)
    t.to_csv(RES / "ic_summary.csv", index=False)
    for lab in (CFG["labels"]["primary"], CFG["labels"]["platform"]):
        print("\n" + "=" * 96)
        print(f"[{lab}]")
        print(t[t.label == lab].pivot_table(index="factor", columns="pool",
                                            values=["ic", "t_nw"]).to_string())
    # 残差与 V8 的相关（验证"残差真的残"）
    print("\n残差与 v8_z 的截面相关（应 < 0.3）：")
    for pool in ("min",):
        sub = df[df["pool"] == pool]
        v = wide(sub, "v8_z", pool)
        for s in SIGNALS:
            print(f"  {s}_res: {float(row_ic(wide(sub, s + '_res', pool), v).mean()):+.3f}")


# --------------------------------------------------------------------------- 门 5
def tier_mult() -> pd.Series:
    v = pd.read_parquet(CFG["data"]["index_volume"])[CFG["portfolio"]["tier"]["index"]]
    v.index = pd.to_datetime(v.index)
    n = int(CFG["portfolio"]["tier"]["window"])
    xb = np.arange(float(n)); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(n, min_periods=n).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == CFG["portfolio"]["tier"]["bar"]].copy()
    at.index = at.index.normalize()
    sc = (at > 0).astype(float).where(at.notna())
    return sc.shift(1)


def stage_portfolio() -> None:
    df = pd.read_parquet(RES / "signals.parquet")
    pf = CFG["portfolio"]
    tier = tier_mult()
    lab = CFG["labels"]["primary"]
    cal = pd.DatetimeIndex(sorted(df["date"].unique()))
    split = pd.Timestamp(CFG["sample"]["split"])
    oos_start = cal[int(cal.searchsorted(split)) + int(CFG["sample"]["embargo_days"])]

    rows = []
    for score_col in ["score_v8"] + ["score_" + k for k in CFG["variants"]]:
        for n_min in pf["n_min"]:
            sub = df[df[score_col].notna()].copy()
            sub["rk"] = sub.groupby(list(BY), observed=True)[score_col].rank(ascending=False)
            picks = sub[((sub["pool"] == "mac") & (sub["rk"] <= pf["n_mac"]))
                        | ((sub["pool"] == "min") & (sub["rk"] <= n_min))]
            eq = picks.groupby("date")[lab].mean()
            mult = tier.reindex(eq.index)
            expo = pf["budget"] * mult
            gross = eq * expo
            # 实际换手：Σ|Δw|
            w = picks.assign(w=expo.reindex(picks["date"]).to_numpy() / picks.groupby("date")["ticker"].transform("size").to_numpy())
            wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
            traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
            cost = pf["cost_one_way"] * traded
            net = (gross - cost.reindex(gross.index).fillna(0.0)).dropna()
            hi = (mult > 0.5).fillna(False)
            unit = eq[hi].dropna()
            nav = (1 + net).cumprod()
            ann = float(nav.iloc[-1] ** (252 / len(net)) - 1)
            sd = float(net.std(ddof=1))
            turn = traded / (2 * pf["budget"] * mult.reindex(traded.index).fillna(0.0)).replace(0.0, np.nan)
            # 脆弱性
            keep5 = net.sort_values(ascending=False).iloc[5:]
            ann5 = float((1 + keep5).prod() ** (252 / len(keep5)) - 1)
            # IS/OOS
            o = net.loc[oos_start:]
            o_ann = float((1 + o).prod() ** (252 / len(o)) - 1) if len(o) > 20 else np.nan
            o_u = eq[hi].loc[oos_start:].dropna()
            rows.append({
                "score": score_col, "n_min": n_min,
                "unit_bp": round(float(unit.mean()) * 1e4, 2),
                "unit_t": round(newey_west_t(unit, 20), 2),
                "turnover_pct": round(float(turn.mean()) * 100, 2),
                "net_ann_pct": round(ann * 100, 2),
                "sharpe": round(ann / (sd * np.sqrt(252)), 2) if sd else np.nan,
                "mdd_pct": round(float((nav / nav.cummax() - 1).min()) * 100, 2),
                "ann_drop5_pct": round(ann5 * 100, 2),
                "oos_unit_bp": round(float(o_u.mean()) * 1e4, 2) if len(o_u) else np.nan,
                "oos_net_ann_pct": round(o_ann * 100, 2) if np.isfinite(o_ann) else np.nan,
            })
    t = pd.DataFrame(rows)
    t.to_csv(RES / "portfolio.csv", index=False)
    print("\n" + "=" * 130)
    print(t.to_string(index=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", required=True, choices=["signals", "factor", "portfolio"])
    a = ap.parse_args()
    {"signals": build, "factor": stage_factor, "portfolio": stage_portfolio}[a.stage]()
