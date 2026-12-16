#!/usr/bin/env python3
"""在 as-of-14:30 的字段上重算平台 i096 / i216（V8 + 0.25×残差信号）。

口径照 platform24（平台口径）：
  每字段 -> 个股时序 Z（前 20 观测、≥10、ddof=1、截尾 ±8，非可交易置空）
  -> delta / delta5 / mean5 / std5（5 日窗，min_periods=3）
  -> 方向
  -> 每 (pool,date) 对 [v8_raw, log_amt20, vol_20d] 做含截距回归
  -> 残差 ÷ 总体std、截尾 ±3；缺失/不足 30 置 0
  -> score = v8_z + 0.25 × mean(两个残差)
  v8_raw = -Z(vol_ratio) + Z(amihud) - Z(ret_20d)（截面 Z，截尾 ±3）

字段全部换成 as-of-14:30 版本（30m 截至 14:30 的 7 根 bar 聚合）。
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

CFG = yaml.safe_load((HERE / "config.yaml").read_text(encoding="utf-8"))
RES = HERE / "result"
RES.mkdir(parents=True, exist_ok=True)

LAB = "ret_1445_next_1115"


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


# ---------------------------------------------------------------- 平台口径
def ts_z(x, tradable, window=20, minp=10, clip=8.0):
    xm = x.where(tradable)
    prev = xm.shift(1)
    mu = prev.rolling(window, min_periods=minp).mean()
    sd = prev.rolling(window, min_periods=minp).std(ddof=1).replace(0.0, np.nan)
    return ((xm - mu) / sd).clip(-clip, clip)


def xsec_z(arr, pool, tradable, clip=3.0):
    out = np.full(arr.shape, np.nan, dtype="float32")
    for code in (1, 2):
        for i in range(arr.shape[0]):
            m = (pool[i] == code) & tradable[i] & np.isfinite(arr[i])
            if m.sum() < 2:
                continue
            v = arr[i, m]
            sd = v.std(ddof=1)
            if not np.isfinite(sd) or sd <= 0:
                continue
            out[i, m] = np.clip((v - v.mean()) / sd, -clip, clip)
    return out


def residualize(y, c0, c1, c2, pool, tradable, min_names=30, clip=3.0):
    out = np.zeros(y.shape, dtype="float32")
    for i in range(y.shape[0]):
        for code in (1, 2):
            base = (pool[i] == code) & tradable[i]
            if base.sum() < min_names:
                continue
            ok = base & np.isfinite(y[i]) & np.isfinite(c0[i]) & np.isfinite(c1[i]) & np.isfinite(c2[i])
            n = int(ok.sum())
            if n < min_names:
                continue
            X = np.column_stack([np.ones(n), c0[i][ok], c1[i][ok], c2[i][ok]])
            yv = y[i][ok].astype(float)
            beta, *_ = np.linalg.lstsq(X, yv, rcond=None)
            res = yv - X @ beta
            sd = res.std(ddof=0)
            if not np.isfinite(sd) or sd <= 0:
                continue
            out[i, ok] = np.clip(res / sd, -clip, clip)
    return out


def row_ic(a, label, mask, rows, cols, min_names=30):
    ai, li, mi = a[np.ix_(rows, cols)], label[np.ix_(rows, cols)], mask[np.ix_(rows, cols)]
    valid = mi & np.isfinite(ai) & np.isfinite(li)
    n = valid.sum(axis=1).astype(float)
    ra = pd.DataFrame(np.where(valid, ai, np.nan)).rank(axis=1).to_numpy(float)
    rb = pd.DataFrame(np.where(valid, li, np.nan)).rank(axis=1).to_numpy(float)
    with np.errstate(divide="ignore", invalid="ignore"):
        ma = np.nansum(ra, axis=1) / n
        mb = np.nansum(rb, axis=1) / n
        cov = np.nansum(ra * rb, axis=1) / n - ma * mb
        va = np.nansum(ra * ra, axis=1) / n - ma * ma
        vb = np.nansum(rb * rb, axis=1) / n - mb * mb
        ic = cov / np.sqrt(va * vb)
    return pd.Series(np.where(n >= min_names, ic, np.nan))


def main():
    log("加载 warmup panel + asof1430 ...")
    pan = pd.read_parquet(
        REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
        columns=["date", "ticker", "tradable", "ret_1445_next_1115", "ret_1445_next_1330"])
    pan["date"] = pd.to_datetime(pan["date"])
    new = pd.read_parquet(REPO / "research/2026-12_asof1430/result/asof1430_ext.parquet")
    new["date"] = pd.to_datetime(new["date"])
    new = new.rename(columns={"amihud_1430": "amihud", "amt20_1430": "amt20",
                              "log_amt20_1430": "log_amt20", "vol_20d_1430": "vol_20d",
                              "gtja_093": "g093", "gtja_111": "g111"})
    keep = ["date", "ticker", "vol_ratio", "ret_20d", "amihud", "amt20", "log_amt20",
            "vol_20d", "gtja_049", "g093", "g111"]
    pan = pan.merge(new[keep], on=["date", "ticker"], how="left")
    dates = pd.DatetimeIndex(sorted(pan["date"].unique()))
    tickers = pd.Index(sorted(pan["ticker"].unique()))
    log(f"  {len(dates)} dates x {len(tickers)} tickers")

    W = {}
    for f in keep[2:]:
        W[f] = pan.pivot(index="date", columns="ticker", values=f).reindex(index=dates, columns=tickers).astype("float32")
    tradable = pan.pivot(index="date", columns="ticker", values="tradable").reindex(index=dates, columns=tickers).fillna(False).astype(bool)
    lab_arr = {lb: pan.pivot(index="date", columns="ticker", values=lb).reindex(index=dates, columns=tickers).to_numpy("float32")
               for lb in ("ret_1445_next_1115", "ret_1445_next_1330")}

    pool = _load_pool(dates, tickers)
    pool_arr = pool.to_numpy("int8")
    trad_arr = tradable.to_numpy(bool)
    del pan

    log("时序 Z ...")
    Z = {f: ts_z(W[f], tradable) for f in W}
    log_amt20 = W["log_amt20"].to_numpy("float32")
    vol_20d = W["vol_20d"].to_numpy("float32")
    v8_raw = (-xsec_z(W["vol_ratio"].to_numpy("float32"), pool_arr, trad_arr)
              + xsec_z(W["amihud"].to_numpy("float32"), pool_arr, trad_arr)
              - xsec_z(W["ret_20d"].to_numpy("float32"), pool_arr, trad_arr)).astype("float32")
    v8_z = xsec_z(v8_raw, pool_arr, trad_arr)

    log("ops + 4 信号 ...")
    op = {}
    for f in ["amihud", "amt20", "vol_ratio", "ret_20d", "vol_20d", "gtja_049", "g093", "g111"]:
        zf = Z[f]
        op[f] = {"d1": zf.diff(1).to_numpy("float32"),
                 "d5": zf.diff(5).to_numpy("float32"),
                 "m5": zf.rolling(5, min_periods=3).mean().to_numpy("float32"),
                 "s5": zf.rolling(5, min_periods=3).std(ddof=1).to_numpy("float32")}
    O = op
    S = {
        "aq_r5_1": O["amihud"]["d5"] * (O["amt20"]["s5"] - O["vol_ratio"]["m5"]),
        "aq_r8_3": O["gtja_049"]["d5"] * O["g111"]["s5"],
        "aq_r5_3": O["amt20"]["s5"] - (O["g093"]["d5"] * O["gtja_049"]["m5"]),
        "aq_r6_2": O["ret_20d"]["d1"] * (O["vol_ratio"]["m5"] - (O["amihud"]["m5"] + O["vol_20d"]["s5"])),
    }
    SIG_DIR = {"aq_r5_1": 1.0, "aq_r8_3": 1.0, "aq_r5_3": 1.0, "aq_r6_2": -1.0}
    for k in S:
        S[k] = (S[k] * SIG_DIR[k]).astype("float32")

    log("残差 + 得分 ...")
    R = {k: residualize(S[k], v8_raw, log_amt20, vol_20d, pool_arr, trad_arr) for k in S}
    w = 0.25
    SC = {"v8": v8_z,
          "i096": v8_z + w * 0.5 * (R["aq_r5_1"] + R["aq_r8_3"]),
          "i216": v8_z + w * 0.5 * (R["aq_r5_3"] + R["aq_r6_2"])}

    # 保存
    log("保存 scores ...")
    ii, jj = np.where((pool_arr > 0) & (np.asarray(dates) >= np.datetime64("2023-06-01"))[:, None])
    out = pd.DataFrame({
        "date": dates.to_numpy()[ii], "ticker": tickers.to_numpy()[jj],
        "pool": np.where(pool_arr[ii, jj] == 1, "mac", "min"),
        "tradable": trad_arr[ii, jj],
        "ret_1445_next_1115": lab_arr["ret_1445_next_1115"][ii, jj],
        "ret_1445_next_1330": lab_arr["ret_1445_next_1330"][ii, jj],
    })
    for k, v in SC.items():
        out[k] = v[ii, jj]
    for k, v in R.items():
        out[k + "_res"] = v[ii, jj]
    for k, v in S.items():
        out[k] = v[ii, jj]
    out.to_parquet(RES / "scores_i096_i216.parquet", index=False, compression="zstd")
    log(f"  {out.shape}")

    # IC 表
    log("IC ...")
    rows = []
    for pool_code, pn in ((1, "mac"), (2, "min")):
        cols = np.where((pool_arr == pool_code).any(axis=0))[0]
        for name, arr in (list(SC.items())
                          + [("raw:" + k, v) for k, v in S.items()]
                          + [("res:" + k, v) for k, v in R.items()]):
            for lb in ("ret_1445_next_1115", "ret_1445_next_1330"):
                icv = row_ic(arr, lab_arr[lb], (pool_arr == pool_code) & trad_arr, np.arange(len(dates)), cols)
                s = pd.Series(icv.to_numpy(), index=dates)
                x = s.loc["2023-09-11":"2026-12-14"].dropna()
                if len(x) < 50:
                    continue
                rows.append({"pool": pn, "label": lb, "factor": name, "n": len(x),
                             "ic": round(float(x.mean()), 5),
                             "t_nw": round(float(newey_west_t(x, 20)), 2)})
    t = pd.DataFrame(rows)
    t.to_csv(RES / "ic_1430_v9.csv", index=False)
    print(t.pivot_table(index="factor", columns=["pool", "label"], values=["ic", "t_nw"]).to_string())
    return 0


def _load_pool(dates, tickers):
    uni = pd.read_parquet(REPO / CFG["data"]["universe"], columns=["date", "order_book_id", "pool"])
    uni["date"] = pd.to_datetime(uni["date"])
    uni = uni[(uni["date"] >= dates.min()) & (uni["date"] <= dates.max())]
    uni = uni.rename(columns={"order_book_id": "ticker"}).drop_duplicates(["date", "ticker"])
    uni["p"] = uni["pool"].map({"mac": 1, "min": 2}).astype("int8")
    return uni.pivot(index="date", columns="ticker", values="p").reindex(index=dates, columns=tickers).fillna(0).astype("int8")


if __name__ == "__main__":
    sys.exit(main())
