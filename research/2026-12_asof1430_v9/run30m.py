#!/usr/bin/env python3
"""把平台流水线从日频改成 30m 频：字段在每个 bar 上重算 -> 140 点 Z -> 5 根 bar 算子 -> i096/i216。

设计（用户 2026-12-16 指示）：
  * 30m 的 7 根 bar（10:00..14:30）当作"可观测时点"，每个 bar 都重算一遍"日度字段"
    （用截至该 bar 的累积 OHLCV）；
  * 时序 Z 用前 140 个 30m 点（= 20 个交易日 × 7 根），ddof=1，截尾 ±8，min_periods=70；
  * delta / mean5 / std5 都用 **5 根 bar**（=2.5 小时）；
  * 截面 Z 与残差在 (pool, date, bar) 上做；
  * 最后在每个 bar 上都得到 v8 / i096 / i216 得分；评估时点取 14:30 那根。

字段（全部 as-of 该 bar）：
  vol_ratio = v_bar / mean(v 同 bar 前 20 日)
  ret_20d   = c_bar / c(20 交易日前同 bar) - 1
  amihud    = rolling20( |ret_tod| / amt_tod )        ret_tod = c_bar / 昨收 - 1, amt_tod = Σ(c×v)
  amt20     = rolling20( amt_tod ) ;  log_amt20 = log(amt20)
  vol_20d   = rolling20( ret_tod ).std()
  gtja_049 / g093 / g111 : 用截至该 bar 的日线 OHLCV（open=10:00 open, high/low=cummax/cummin,
                            close=c_bar, vol=Σv）在日轴上算原公式
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src" / "factorlab").is_dir())
DATA = Path("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq")
RES = HERE / "result"
RES.mkdir(parents=True, exist_ok=True)

START, END = "2023-06-01", "2026-12-14"
TIMES = ["10:00", "10:30", "11:00", "11:30", "13:30", "14:00", "14:30"]
K = len(TIMES)
Z_WIN, Z_MINP, Z_CLIP = 140, 70, 8.0
OP_WIN, OP_MINP = 5, 3


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def load(field: str) -> pd.DataFrame:
    d = pd.read_parquet(DATA / f"cn_stock_30m_post_{field}_20200101_20261214.parquet")
    d.index = pd.to_datetime(d.index)
    d = d[(d.index >= START) & (d.index <= pd.Timestamp(END) + pd.Timedelta(days=1))]
    return d.astype("float32")


def to3(d: pd.DataFrame, dates: pd.DatetimeIndex, cols: pd.Index, times) -> np.ndarray:
    """(bars, tickers) -> (dates, len(times), tickers)"""
    s = d.reindex(columns=cols)
    mask = s.index.normalize().isin(dates) & s.index.strftime("%H:%M").isin(times)
    x = s[mask].to_numpy("float32")
    return x.reshape(len(dates), len(times), len(cols))


def roll_days(x: np.ndarray, how: str, win=20, minp=10):
    """沿日期轴对每个 (bar, ticker) 滚动。x: (D,K,T)"""
    out = np.empty_like(x, dtype="float32")
    for k in range(x.shape[1]):
        s = pd.DataFrame(x[:, k, :])
        out[:, k, :] = getattr(s.rolling(win, min_periods=minp), how)().to_numpy("float32")
    return out


def main() -> int:
    t0 = time.time()
    log("读 30m ...")
    cl = load("close")
    dates = pd.DatetimeIndex(sorted(cl.index.normalize().unique()))
    cols = cl.columns
    log(f"  {len(dates)} dates x {cl.shape[1]} tickers")
    hi = to3(load("high"), dates, cols, TIMES)
    lo = to3(load("low"), dates, cols, TIMES)
    op = to3(load("open"), dates, cols, TIMES)
    vo = to3(load("volume"), dates, cols, TIMES)
    cl3 = to3(cl, dates, cols, TIMES)
    c15 = to3(cl, dates, cols, ["15:00"]).reshape(len(dates), len(cols))
    del cl

    log("构建 as-of 日线聚合 ...")
    h = np.maximum.accumulate(hi, axis=1)          # (D,K,T) 截至 k 的最高
    l = np.minimum.accumulate(lo, axis=1)
    vc = np.cumsum(vo, axis=1)
    ac = np.cumsum(cl3 * vo, axis=1)
    opn = op[:, 0, :][:, None, :]                  # 10:00 bar 的 open（9:30 开盘）
    del hi, lo, op

    prev_c15 = np.empty_like(c15)
    prev_c15[0] = np.nan
    prev_c15[1:] = c15[:-1]
    ret_tod = cl3 / prev_c15[:, None, :] - 1.0

    log("字段：vol_ratio / ret_20d / amihud / amt20 / log_amt20 / vol_20d ...")
    v20 = roll_days(vo, "mean", 20, 10)
    vol_ratio = vo / v20
    c20 = np.full_like(cl3, np.nan)
    c20[20:] = cl3[:-20]
    ret_20d = cl3 / c20 - 1.0
    amihud = roll_days(np.abs(ret_tod) / ac, "mean", 20, 10)
    amt20 = roll_days(ac, "mean", 20, 10)
    log_amt20 = np.log(amt20)
    vol_20d = roll_days(ret_tod, "std", 20, 10)

    log("字段：gtja_049 / g093 / g111（截至该 bar 的日线 OHLCV）...")
    def gtja_049(hh, ll):
        ph, pl = np.roll(hh, 1, axis=0), np.roll(ll, 1, axis=0)
        ph[0], pl[0] = np.nan, np.nan
        up = (hh + ll) > (ph + pl)
        dn = (hh + ll) < (ph + pl)
        mag = np.maximum(np.abs(hh - ph), np.abs(ll - pl))
        down = np.where(dn, mag, np.nan)
        upp = np.where(up, mag, np.nan)
        sdn = pd.DataFrame(down).rolling(12, min_periods=1).sum().to_numpy("float32")
        sup = pd.DataFrame(upp).rolling(12, min_periods=1).sum().to_numpy("float32")
        return (sdn / (sdn + sup)).astype("float32")

    def sma(x, n, m=1):
        a = m / float(n)
        return pd.DataFrame(x).ewm(alpha=a, adjust=False).mean().to_numpy("float32")

    gtja49 = np.empty_like(cl3)
    g093 = np.empty_like(cl3)
    g111 = np.empty_like(cl3)
    for k in range(K):
        gtja49[:, k, :] = gtja_049(h[:, k, :], l[:, k, :])
        opk = opn[:, 0, :]
        rec = np.where(opk < np.roll(opk, 1, axis=0), opk - l[:, k, :], 0.0)
        g093[:, k, :] = pd.DataFrame(rec).rolling(20, min_periods=20).sum().to_numpy("float32")
        rng = np.where((h[:, k, :] - l[:, k, :]) != 0, h[:, k, :] - l[:, k, :], np.nan)
        inner = vc[:, k, :] * ((cl3[:, k, :] - l[:, k, :]) - (h[:, k, :] - cl3[:, k, :])) / rng
        g111[:, k, :] = sma(inner, 11, 2) - sma(inner, 4, 2)

    log("平铺到 (D*K, T) ...")
    D, T = len(dates), len(cols)
    def flat(x):
        return x.reshape(D * K, T)
    F = {"vol_ratio": flat(vol_ratio), "ret_20d": flat(ret_20d), "amihud": flat(amihud),
         "amt20": flat(amt20), "log_amt20": flat(log_amt20), "vol_20d": flat(vol_20d),
         "gtja_049": flat(gtja49), "g093": flat(g093), "g111": flat(g111)}
    del v20, vol_ratio, c20, ret_20d, amihud, amt20, log_amt20, vol_20d, gtja49, g093, g111

    log("时序 Z（前 140 个 30m 点）...")
    Z = {}
    for f, x in F.items():
        s = pd.DataFrame(x)
        mu = s.shift(1).rolling(Z_WIN, min_periods=Z_MINP).mean()
        sd = s.shift(1).rolling(Z_WIN, min_periods=Z_MINP).std(ddof=1)
        Z[f] = ((s - mu) / sd).clip(-Z_CLIP, Z_CLIP).to_numpy("float32")
    log(f"  Z 完成 ({time.time()-t0:.0f}s)")

    log("5 根 bar 算子 ...")
    ops = {}
    for f in ["amihud", "amt20", "vol_ratio", "ret_20d", "vol_20d", "gtja_049", "g093", "g111"]:
        s = pd.DataFrame(Z[f])
        ops[f] = {
            "d1": s.diff(1).to_numpy("float32"),
            "d5": s.diff(5).to_numpy("float32"),
            "m5": s.rolling(OP_WIN, min_periods=OP_MINP).mean().to_numpy("float32"),
            "s5": s.rolling(OP_WIN, min_periods=OP_MINP).std(ddof=1).to_numpy("float32"),
        }
    O = ops
    S = {
        "aq_r5_1": O["amihud"]["d5"] * (O["amt20"]["s5"] - O["vol_ratio"]["m5"]),
        "aq_r8_3": O["gtja_049"]["d5"] * O["g111"]["s5"],
        "aq_r5_3": O["amt20"]["s5"] - (O["g093"]["d5"] * O["gtja_049"]["m5"]),
        "aq_r6_2": O["ret_20d"]["d1"] * (O["vol_ratio"]["m5"] - (O["amihud"]["m5"] + O["vol_20d"]["s5"])),
    }
    DIR = {"aq_r5_1": 1.0, "aq_r8_3": 1.0, "aq_r5_3": 1.0, "aq_r6_2": -1.0}
    for k in S:
        S[k] = (S[k] * DIR[k]).astype("float32")
    del ops, O

    log("池 / 可交易 ...")
    uni = pd.read_parquet(REPO / "data/curated/cn_index_pit_universe_20200102_20261214.parquet",
                          columns=["date", "order_book_id", "pool"])
    uni["date"] = pd.to_datetime(uni["date"])
    uni = uni.rename(columns={"order_book_id": "ticker"}).drop_duplicates(["date", "ticker"])
    uni["p"] = uni["pool"].map({"mac": 1, "min": 2}).astype("int8")
    pool = uni.pivot(index="date", columns="ticker", values="p").reindex(index=dates, columns=cols).fillna(0).astype("int8")
    pool_arr = np.repeat(pool.to_numpy("int8"), K, axis=0)

    pan = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", "tradable"])
    pan["date"] = pd.to_datetime(pan["date"])
    trad = pan.pivot(index="date", columns="ticker", values="tradable").reindex(index=dates, columns=cols).fillna(False).astype(bool)
    trad_arr = np.repeat(trad.to_numpy(bool), K, axis=0)
    del pan, pool, trad

    def xsec_z(arr, pool_arr, trad_arr, clip=3.0):
        out = np.full(arr.shape, np.nan, dtype="float32")
        for i in range(arr.shape[0]):
            for code in (1, 2):
                m = (pool_arr[i] == code) & trad_arr[i] & np.isfinite(arr[i])
                if m.sum() < 2:
                    continue
                v = arr[i, m]
                sd = v.std(ddof=1)
                if not np.isfinite(sd) or sd <= 0:
                    continue
                out[i, m] = np.clip((v - v.mean()) / sd, -clip, clip)
        return out

    zv = xsec_z(F["vol_ratio"], pool_arr, trad_arr)
    za = xsec_z(F["amihud"], pool_arr, trad_arr)
    zr = xsec_z(F["ret_20d"], pool_arr, trad_arr)
    v8_raw = (-zv + za - zr).astype("float32")
    v8_z = xsec_z(v8_raw, pool_arr, trad_arr)
    c0 = v8_raw
    c1 = F["log_amt20"]
    c2 = F["vol_20d"]

    def residualize(y, c0, c1, c2, pool_arr, trad_arr, min_names=30, clip=3.0):
        out = np.zeros(y.shape, dtype="float32")
        for i in range(y.shape[0]):
            for code in (1, 2):
                base = (pool_arr[i] == code) & trad_arr[i]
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

    log("残差 + 得分 ...")
    R = {k: residualize(S[k], c0, c1, c2, pool_arr, trad_arr) for k in S}
    w = 0.25
    SC = {"v8": v8_z,
          "i096": v8_z + w * 0.5 * (R["aq_r5_1"] + R["aq_r8_3"]),
          "i216": v8_z + w * 0.5 * (R["aq_r5_3"] + R["aq_r6_2"])}

    # 只用 14:30 那根 bar 做评估
    k1430 = TIMES.index("14:30")
    rows = np.arange(D * K)
    sel = (rows % K) == k1430
    log("保存 14:30 的得分 + 全部 bar 的 IC ...")
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", "ret_1445_next_1115", "ret_1445_next_1330"])
    lab["date"] = pd.to_datetime(lab["date"])
    labw = {c: lab.pivot(index="date", columns="ticker", values=c).reindex(index=dates, columns=cols).to_numpy("float32")
            for c in ("ret_1445_next_1115", "ret_1445_next_1330")}

    def row_ic(arr, label, mask, rows_idx, cols_idx, min_names=30):
        a = arr[np.ix_(rows_idx, cols_idx)]
        l = label[np.ix_(rows_idx, cols_idx)]
        m = mask[np.ix_(rows_idx, cols_idx)]
        valid = m & np.isfinite(a) & np.isfinite(l)
        n = valid.sum(axis=1).astype(float)
        ra = pd.DataFrame(np.where(valid, a, np.nan)).rank(axis=1).to_numpy(float)
        rb = pd.DataFrame(np.where(valid, l, np.nan)).rank(axis=1).to_numpy(float)
        with np.errstate(divide="ignore", invalid="ignore"):
            ma = np.nansum(ra, axis=1) / n
            mb = np.nansum(rb, axis=1) / n
            cov = np.nansum(ra * rb, axis=1) / n - ma * mb
            va = np.nansum(ra * ra, axis=1) / n - ma * ma
            vb = np.nansum(rb * rb, axis=1) / n - mb * mb
            ic = cov / np.sqrt(va * vb)
        return pd.Series(np.where(n >= min_names, ic, np.nan))

    # 只在 14:30 的 bar 上评估
    r1430 = np.arange(D * K)[sel]
    import sys
    sys.path.insert(0, str(REPO / "src"))
    from factorlab.eval.ic import newey_west_t
    out_rows = []
    r1430 = np.arange(D * K)[sel]
    for pool_code, pn in ((1, "mac"), (2, "min")):
        colsi = np.where((pool_arr == pool_code).any(axis=0))[0]
        m_rows = ((pool_arr == pool_code) & trad_arr)[r1430]
        for name, arr in list(SC.items()) + [("raw:" + k, v) for k, v in S.items()] + [("res:" + k, v) for k, v in R.items()]:
            A1430 = arr[r1430]
            for lb in ("ret_1445_next_1115", "ret_1445_next_1330"):
                ic = row_ic(A1430, labw[lb], m_rows, np.arange(D), colsi)
                s = pd.Series(ic.to_numpy(), index=dates).loc["2023-09-11":END].dropna()
                if len(s) < 50:
                    continue
                out_rows.append({"pool": pn, "label": lb, "factor": name, "n": len(s),
                                 "ic": round(float(s.mean()), 5),
                                 "t_nw": round(float(newey_west_t(s, 20)), 2)})
    tt = pd.DataFrame(out_rows)
    tt.to_csv(RES / "ic_30m.csv", index=False)
    print(tt.pivot_table(index="factor", columns=["pool", "label"], values=["ic", "t_nw"]).to_string())

    # 保存 14:30 的得分
    rows_sel = np.where(sel)[0]
    ii, jj = np.meshgrid(rows_sel, np.arange(T), indexing="ij")
    mask = (pool_arr[ii, jj] > 0)
    ii, jj = ii[mask], jj[mask]
    dts = dates[ii // K]
    o = pd.DataFrame({"date": dts, "ticker": cols.to_numpy()[jj],
                      "pool": np.where(pool_arr[ii, jj] == 1, "mac", "min"),
                      "tradable": trad_arr[ii, jj]})
    for k, v in SC.items():
        o[k] = v[ii, jj]
    for k, v in S.items():
        o[k] = v[ii, jj]
    for k, v in R.items():
        o[k + "_res"] = v[ii, jj]
    o.to_parquet(RES / "scores_30m_1430.parquet", index=False, compression="zstd")
    log(f"  wrote scores {o.shape}  ({time.time()-t0:.0f}s)")
    return 0


if __name__ == "__main__":
    main()
