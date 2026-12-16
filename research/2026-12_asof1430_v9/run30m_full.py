#!/usr/bin/env python3
"""30m 全流水线：8 个字段补齐 + 21 条信号 + 24 个候选，算子 = 5 日（同 bar 跨日）。"""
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
RES = HERE / "result"
START, END = "2023-06-01", "2026-12-14"
TIMES = ["10:00", "10:30", "11:00", "11:30", "13:30", "14:00", "14:30"]
K = len(TIMES)
Z_WIN, Z_MINP, Z_CLIP = 140, 70, 8.0
OP_WIN, OP_MINP = 5, 3
W = 0.25

SIG_DIR = {
    "aq_r10_1": 1.0, "aq_r10_3": 1.0, "aq_r11_4": 1.0, "aq_r11_5": -1.0,
    "aq_r14_2": -1.0, "aq_r1_2": -1.0, "aq_r1_3": 1.0, "aq_r1_4": 1.0,
    "aq_r1_5": -1.0, "aq_r2_5": -1.0, "aq_r3_2": -1.0, "aq_r5_1": 1.0,
    "aq_r5_2": -1.0, "aq_r5_3": 1.0, "aq_r5_4": 1.0, "aq_r6_2": -1.0,
    "aq_r7_3": 1.0, "aq_r7_5": -1.0, "aq_r8_3": 1.0, "aq_r8_5": -1.0,
    "aq_r9_2": -1.0,
}
EXPERIMENTS = {
    "i096": ["aq_r5_1", "aq_r8_3"], "i216": ["aq_r5_3", "aq_r6_2"],
    "i039": ["aq_r8_3"], "i149": ["aq_r10_1", "aq_r7_3"],
    "i204": ["aq_r14_2", "aq_r5_3"], "i022": ["aq_r7_5"],
    "i331": ["aq_r11_4", "aq_r9_2"], "i362": ["aq_r10_3", "aq_r14_2"],
    "i283": ["aq_r14_2", "aq_r1_3"], "i515": ["aq_r5_4", "aq_r6_2"],
    "i203": ["aq_r5_2", "aq_r5_3"], "i492": ["aq_r1_4", "aq_r6_2"],
    "i361": ["aq_r10_3", "aq_r9_2"], "i278": ["aq_r2_5", "aq_r5_1"],
    "i334": ["aq_r11_4", "aq_r11_5"], "i332": ["aq_r11_4", "aq_r14_2"],
    "i070": ["aq_r3_2"], "i067": ["aq_r1_2"],
    "i110": ["aq_r1_2", "aq_r5_1"], "i126": ["aq_r11_4", "aq_r1_2"],
    "i124": ["aq_r1_2", "aq_r1_3"], "i114": ["aq_r8_3", "aq_r8_5"],
    "i231": ["aq_r11_4", "aq_r5_2"], "i347": ["aq_r14_2", "aq_r1_5"],
}
NEEDS = {
    "amihud": ["d5", "m5"], "amt20": ["s5", "d5"], "vol_ratio": ["m5"],
    "ret_20d": ["d1"], "vol_20d": ["s5"], "log_mktcap": ["m5"],
    "gtja_049": ["m5", "d5"], "gtja_015": ["m5"], "g168": ["m5"],
    "g093": ["d5", "m5"], "g096": ["d5", "m5"], "g110": ["s5", "m5"],
    "g111": ["s5"], "g145": ["s5"], "g152": ["d5", "m5", "s5"], "g094": ["s5"],
}
FIELDS = list(NEEDS)


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def load30(field):
    d = pd.read_parquet(DATA / f"cn_stock_30m_post_{field}_20200101_20261214.parquet")
    d.index = pd.to_datetime(d.index)
    d = d[(d.index >= START) & (d.index <= pd.Timestamp(END) + pd.Timedelta(days=1))]
    return d.astype("float32")


def sma(x, n, m=1):
    return pd.DataFrame(x).ewm(alpha=m / float(n), adjust=False).mean().to_numpy("float32")


def roll_day3(x, how, win, minp):
    out = np.empty_like(x)
    for k in range(x.shape[1]):
        out[:, k, :] = getattr(
            pd.DataFrame(x[:, k, :]).rolling(win, min_periods=minp), how)().to_numpy("float32")
    return out


def shift_day(x, n):
    out = np.full_like(x, np.nan)
    if n > 0:
        out[n:] = x[:-n]
    else:
        out[:] = x
    return out


def main():
    t0 = time.time()
    log("读 30m ...")
    cl = load30("close")
    dates = pd.DatetimeIndex(sorted(cl.index.normalize().unique()))
    cols = cl.columns
    D, T = len(dates), len(cols)
    log(f"  {D} dates x {T} tickers")

    def to3(d):
        s = d.reindex(columns=cols)
        mask = s.index.normalize().isin(dates) & s.index.strftime("%H:%M").isin(TIMES)
        return s[mask].to_numpy("float32").reshape(D, K, T)

    hi = to3(load30("high"))
    lo = to3(load30("low"))
    op = to3(load30("open"))
    vo = to3(load30("volume"))
    cl3 = to3(cl)
    c15 = cl[cl.index.strftime("%H:%M") == "15:00"].reindex(columns=cols).to_numpy("float32")
    del cl

    log("as-of 日线聚合 ...")
    h = np.maximum.accumulate(hi, axis=1)
    l = np.minimum.accumulate(lo, axis=1)
    vc = np.cumsum(vo, axis=1)
    ac = np.cumsum(cl3 * vo, axis=1)
    opn = op[:, 0, :]
    prev_c15 = np.full_like(c15, np.nan)
    prev_c15[1:] = c15[:-1]
    ret_tod = cl3 / prev_c15[:, None, :] - 1.0
    del hi, lo, op

    log("字段 ...")
    F = {}
    F["vol_ratio"] = vo / roll_day3(vo, "mean", 20, 10)
    F["ret_20d"] = cl3 / shift_day(cl3, 20) - 1.0
    F["amihud"] = roll_day3(np.abs(ret_tod) / ac, "mean", 20, 10)
    F["amt20"] = roll_day3(ac, "mean", 20, 10)
    F["log_amt20"] = np.log(F["amt20"])
    F["vol_20d"] = roll_day3(ret_tod, "std", 20, 10)

    mc = pd.read_parquet(DATA / "cn_stock_market_cap_20200101_20261214.parquet")
    mc.index = pd.to_datetime(mc.index)
    mca = mc.reindex(index=dates, columns=cols).to_numpy("float32")
    lm = np.full_like(mca, np.nan)
    lm[1:] = np.log(mca[:-1])
    F["log_mktcap"] = np.repeat(lm[:, None, :], K, axis=1)
    del mc, mca, lm

    log("  gtja 族 ...")
    h9 = roll_day3(h, "max", 9, 9)
    l9 = roll_day3(l, "min", 9, 9)
    gtja49 = np.empty_like(cl3); g093 = np.empty_like(cl3); g111 = np.empty_like(cl3)
    g096 = np.empty_like(cl3); g110 = np.empty_like(cl3); g145 = np.empty_like(cl3)
    g152 = np.empty_like(cl3); g094 = np.empty_like(cl3); g168 = np.empty_like(cl3)
    gtja15 = np.empty_like(cl3)

    for k in range(K):
        hk, lk, ck, vk = h[:, k, :], l[:, k, :], cl3[:, k, :], vc[:, k, :]
        ph, pl = shift_day(hk, 1), shift_day(lk, 1)
        up = (hk + lk) > (ph + pl); dn = (hk + lk) < (ph + pl)
        mag = np.maximum(np.abs(hk - ph), np.abs(lk - pl))
        dns = pd.DataFrame(np.where(dn, mag, np.nan)).rolling(12, min_periods=1).sum().to_numpy("float32")
        ups = pd.DataFrame(np.where(up, mag, np.nan)).rolling(12, min_periods=1).sum().to_numpy("float32")
        gtja49[:, k, :] = dns / (dns + ups)

        rec = np.where(opn < shift_day(opn, 1), opn - lk, 0.0)
        g093[:, k, :] = pd.DataFrame(rec).rolling(20, min_periods=20).sum().to_numpy("float32")

        rng = np.where((hk - lk) != 0, hk - lk, np.nan)
        inner = vk * ((ck - lk) - (hk - ck)) / rng
        g111[:, k, :] = sma(inner, 11, 2) - sma(inner, 4, 2)

        pos9 = (ck - l9[:, k, :]) / np.where((h9[:, k, :] - l9[:, k, :]) != 0, h9[:, k, :] - l9[:, k, :], np.nan)
        g096[:, k, :] = sma(sma(pos9 * 100.0, 3, 1), 3, 1)

        upv = np.maximum(hk - prev_c15, 0.0); dnv = np.maximum(prev_c15 - lk, 0.0)
        g110[:, k, :] = (pd.DataFrame(upv).rolling(20, min_periods=20).sum().to_numpy("float32")
                         / pd.DataFrame(dnv).rolling(20, min_periods=20).sum().to_numpy("float32"))

        g145[:, k, :] = ((pd.DataFrame(vk).rolling(9, min_periods=9).mean().to_numpy("float32")
                          - pd.DataFrame(vk).rolling(26, min_periods=26).mean().to_numpy("float32"))
                         / pd.DataFrame(vk).rolling(12, min_periods=12).mean().to_numpy("float32"))

        base = ck / shift_day(ck, 9) - 1.0
        b = shift_day(base, 1)
        s9 = pd.DataFrame(sma(b, 9, 1)).shift(1).to_numpy("float32")
        d1 = pd.DataFrame(s9).rolling(12, min_periods=12).mean().to_numpy("float32")
        d2 = pd.DataFrame(s9).rolling(26, min_periods=26).mean().to_numpy("float32")
        g152[:, k, :] = sma(d1 - d2, 9, 1)

        signed = np.where(ck > prev_c15, vk, np.where(ck < prev_c15, -vk, 0.0))
        g094[:, k, :] = pd.DataFrame(signed).rolling(30, min_periods=30).sum().to_numpy("float32")
        g168[:, k, :] = -vk / pd.DataFrame(vk).rolling(20, min_periods=20).mean().to_numpy("float32")
        gtja15[:, k, :] = opn / prev_c15 - 1.0

    F.update({"gtja_049": gtja49, "g093": g093, "g111": g111, "g096": g096,
              "g110": g110, "g145": g145, "g152": g152, "g094": g094, "g168": g168,
              "gtja_015": gtja15})
    for k in list(F):
        F[k] = np.asarray(F[k], dtype="float32")

    log(f"字段完成 {time.time()-t0:.0f}s; 时序 Z ...")
    Z = {}
    for f in FIELDS:
        s = pd.DataFrame(F[f].reshape(D * K, T))
        mu = s.shift(1).rolling(Z_WIN, min_periods=Z_MINP).mean()
        sd = s.shift(1).rolling(Z_WIN, min_periods=Z_MINP).std(ddof=1)
        Z[f] = ((s - mu) / sd).clip(-Z_CLIP, Z_CLIP).to_numpy("float32")
    log(f"  Z 完成 {time.time()-t0:.0f}s; 5 日算子 ...")

    O = {}
    for f, needs in NEEDS.items():
        z3 = Z[f].reshape(D, K, T)
        O[f] = {}
        for op in needs:
            if op == "d1":
                v = z3 - shift_day(z3, 1)
            elif op == "d5":
                v = z3 - shift_day(z3, 5)
            elif op == "m5":
                v = roll_day3(z3, "mean", OP_WIN, OP_MINP)
            else:
                v = roll_day3(z3, "std", OP_WIN, OP_MINP)
            O[f][op] = v.reshape(D * K, T)
    del Z
    log(f"  ops 完成 {time.time()-t0:.0f}s; 21 信号 ...")

    S = {}
    S["aq_r10_1"] = O["amihud"]["d5"] * (O["amt20"]["s5"] + O["g168"]["m5"])
    S["aq_r10_3"] = (O["amihud"]["d5"] * O["amt20"]["s5"]) - (
        O["gtja_049"]["m5"] + (O["vol_20d"]["s5"] - O["g093"]["d5"]))
    S["aq_r11_4"] = O["g152"]["d5"] * O["g145"]["s5"]
    S["aq_r11_5"] = O["g096"]["d5"] * O["g152"]["s5"]
    S["aq_r14_2"] = O["ret_20d"]["d1"] * (
        O["vol_ratio"]["m5"] - (O["gtja_015"]["m5"] + O["amihud"]["m5"]))
    S["aq_r1_2"] = O["ret_20d"]["d1"] * O["vol_ratio"]["m5"]
    S["aq_r1_3"] = O["amt20"]["s5"] - O["g093"]["m5"]
    S["aq_r1_4"] = O["g152"]["m5"] - O["g094"]["s5"]
    S["aq_r1_5"] = O["log_mktcap"]["m5"] - O["g096"]["d5"]
    S["aq_r2_5"] = O["log_mktcap"]["m5"] - (O["g096"]["m5"] * O["amihud"]["m5"])
    S["aq_r3_2"] = (O["ret_20d"]["d1"] * O["vol_ratio"]["m5"]) * O["gtja_049"]["m5"]
    S["aq_r5_1"] = O["amihud"]["d5"] * (O["amt20"]["s5"] - O["vol_ratio"]["m5"])
    S["aq_r5_2"] = O["ret_20d"]["d1"] * (O["vol_ratio"]["m5"] - O["amihud"]["m5"])
    S["aq_r5_3"] = O["amt20"]["s5"] - (O["g093"]["d5"] * O["gtja_049"]["m5"])
    S["aq_r5_4"] = O["g152"]["m5"] - (O["g094"]["s5"] * O["vol_ratio"]["m5"])
    S["aq_r6_2"] = O["ret_20d"]["d1"] * (O["vol_ratio"]["m5"] - (O["amihud"]["m5"] + O["vol_20d"]["s5"]))
    S["aq_r7_3"] = O["amt20"]["d5"] * O["g110"]["s5"]
    S["aq_r7_5"] = O["g096"]["d5"] * O["g110"]["s5"]
    S["aq_r8_3"] = O["gtja_049"]["d5"] * O["g111"]["s5"]
    S["aq_r8_5"] = O["log_mktcap"]["m5"] - (
        (O["g096"]["m5"] + O["g110"]["m5"]) * (O["amihud"]["m5"] + O["vol_20d"]["s5"]))
    S["aq_r9_2"] = O["ret_20d"]["d1"] * (O["vol_ratio"]["m5"] - (O["amihud"]["m5"] * O["g168"]["m5"]))
    for k in S:
        S[k] = (S[k] * SIG_DIR[k]).astype("float32")
    del O
    log(f"  21 信号完成 {time.time()-t0:.0f}s")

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
    del uni, pan, pool, trad

    def xsec_z(arr, clip=3.0):
        out = np.full(arr.shape, np.nan, dtype="float32")
        for i in range(arr.shape[0]):
            for code in (1, 2):
                m = (pool_arr[i] == code) & trad_arr[i] & np.isfinite(arr[i])
                if m.sum() < 2:
                    continue
                v = arr[i, m]; sd = v.std(ddof=1)
                if not np.isfinite(sd) or sd <= 0:
                    continue
                out[i, m] = np.clip((v - v.mean()) / sd, -clip, clip)
        return out

    zv = xsec_z(F["vol_ratio"].reshape(D * K, T))
    za = xsec_z(F["amihud"].reshape(D * K, T))
    zr = xsec_z(F["ret_20d"].reshape(D * K, T))
    v8_raw = (-zv + za - zr).astype("float32")
    v8_z = xsec_z(v8_raw)
    c1 = F["log_amt20"].reshape(D * K, T)
    c2 = F["vol_20d"].reshape(D * K, T)
    del F, zv, za, zr
    log(f"  v8 完成 {time.time()-t0:.0f}s; 残差 ...")

    def residualize(y, min_names=30, clip=3.0):
        out = np.zeros(y.shape, dtype="float32")
        for i in range(y.shape[0]):
            for code in (1, 2):
                base = (pool_arr[i] == code) & trad_arr[i]
                ok = base & np.isfinite(y[i]) & np.isfinite(v8_raw[i]) & np.isfinite(c1[i]) & np.isfinite(c2[i])
                n = int(ok.sum())
                if n < min_names:
                    continue
                X = np.column_stack([np.ones(n), v8_raw[i][ok], c1[i][ok], c2[i][ok]])
                yv = y[i][ok].astype(float)
                beta, *_ = np.linalg.lstsq(X, yv, rcond=None)
                res = yv - X @ beta
                sd = res.std(ddof=0)
                if not np.isfinite(sd) or sd <= 0:
                    continue
                out[i, ok] = np.clip(res / sd, -clip, clip)
        return out

    R = {}
    for k in S:
        R[k] = residualize(S[k])
    log(f"  residual 完成 {time.time()-t0:.0f}s")

    k1430 = TIMES.index("14:30")
    r1430 = np.arange(D * K)[(np.arange(D * K) % K) == k1430]
    ii, jj = np.meshgrid(r1430, np.arange(T), indexing="ij")
    m = pool_arr[ii, jj] > 0
    ii, jj = ii[m], jj[m]
    out = pd.DataFrame({"date": dates[ii // K], "ticker": cols.to_numpy()[jj],
                        "pool": np.where(pool_arr[ii, jj] == 1, "mac", "min"),
                        "tradable": trad_arr[ii, jj]})
    out["v8"] = v8_z[ii, jj]
    for k, v in S.items():
        out[k] = v[ii, jj]
    for k, v in R.items():
        out[k + "_res"] = v[ii, jj]
    for exp, sigs in EXPERIMENTS.items():
        part = sum(R[s] for s in sigs) / len(sigs)
        out[exp] = (v8_z + W * part)[ii, jj]
    out.to_parquet(RES / "scores_30m_full.parquet", index=False, compression="zstd")
    log(f"  写出 scores_30m_full {out.shape} ({time.time()-t0:.0f}s)")

    # ---- IC ----
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", "ret_1445_next_1115", "ret_1445_next_1330"])
    lab["date"] = pd.to_datetime(lab["date"])
    d = out.merge(lab, on=["date", "ticker"], how="left")
    d = d[d["tradable"]]
    facs = ["v8"] + list(S) + [k + "_res" for k in S] + list(EXPERIMENTS)
    rows = []
    for pool_name in ("min", "mac"):
        sub = d[d["pool"] == pool_name]
        for lb in ("ret_1445_next_1115", "ret_1445_next_1330"):
            for f in facs:
                A = sub.pivot_table(index="date", columns="ticker", values=f, aggfunc="first")
                B = sub.pivot_table(index="date", columns="ticker", values=lb, aggfunc="first")
                valid = A.notna() & B.notna()
                n = valid.sum(axis=1)
                ra = A.where(valid).rank(axis=1); rb = B.where(valid).rank(axis=1)
                nn = n.where(n > 0)
                ma, mb = ra.sum(axis=1) / nn, rb.sum(axis=1) / nn
                num = (ra * rb).sum(axis=1) / nn - ma * mb
                va = (ra * ra).sum(axis=1) / nn - ma ** 2
                vb = (rb * rb).sum(axis=1) / nn - mb ** 2
                num_np = num.to_numpy(dtype=float)
                va_np = va.to_numpy(dtype=float)
                vb_np = vb.to_numpy(dtype=float)
                with np.errstate(invalid="ignore", divide="ignore"):
                    c = pd.Series(num_np / np.sqrt(va_np * vb_np), index=valid.index)
                c = c.where(n >= 30).dropna()
                c = c.loc["2023-09-11":END]
                if len(c) < 50:
                    continue
                rows.append({"pool": pool_name, "label": lb, "factor": f, "n": len(c),
                             "ic": round(float(c.mean()), 5),
                             "t_nw": round(float(newey_west_t(c, 20)), 2)})
    t = pd.DataFrame(rows)
    t.to_csv(RES / "ic_30m_full.csv", index=False)
    print(t[t.label == "ret_1445_next_1115"].pivot_table(index="factor", columns="pool", values=["ic", "t_nw"]).to_string())
    log("done")
    return 0


if __name__ == "__main__":
    main()
