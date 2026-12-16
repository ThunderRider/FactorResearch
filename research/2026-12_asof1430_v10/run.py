#!/usr/bin/env python3
"""V10 = V8(as-of 14:30) + 残差化的 as-of 14:30 新因子（numpy 向量化版）。"""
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
RES.mkdir(parents=True, exist_ok=True)
CFG = yaml.safe_load((HERE / "config.yaml").read_text(encoding="utf-8"))
LABEL = "ret_1445_next_1115"
LABEL2 = "ret_1445_next_1330"
JUDGE = pd.Timestamp("2023-09-11")
END = pd.Timestamp("2026-12-14")

CAND = ["gtja_001", "gtja_016", "gtja_049", "gtja_057", "gtja_015",
        "gtja_168", "gtja_102", "tail_share", "bar_skew",
        "signed_vol", "intraday_vol"]
RENAME = {"amihud_1430": "amihud", "amt20_1430": "amt20",
          "log_amt20_1430": "log_amt20", "vol_20d_1430": "vol_20d"}
COST = float(CFG["portfolio"]["cost_one_way"])
BUDGET = float(CFG["portfolio"]["budget"])
N_MAC = int(CFG["portfolio"]["n_mac"])


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def xsec_z(x, pool, trad, clip=3.0):
    out = np.full(x.shape, np.nan, dtype="float32")
    for code in (1, 2):
        m = (pool == code) & trad & np.isfinite(x)
        xm = np.where(m, x, np.nan)
        with np.errstate(invalid="ignore"):
            mu = np.nanmean(xm, axis=1)
            sd = np.nanstd(xm, axis=1, ddof=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            z = np.clip((x - mu[:, None]) / sd[:, None], -clip, clip)
        out = np.where(m, z, out)
    return out.astype("float32")


def resid_batch(y, ctrls, pool, trad, min_names=30, clip=3.0):
    """逐 (pool,date) OLS：y ~ 1 + ctrls。返回标准化残差 (D,T)。"""
    D, T = y.shape
    out = np.full((D, T), np.nan, dtype="float32")
    for code in (1, 2):
        ok = (pool == code) & trad & np.isfinite(y)
        for c in ctrls:
            ok &= np.isfinite(c)
        n = ok.sum(axis=1)
        p = 1 + len(ctrls)
        X = np.zeros((D, T, p), dtype=np.float64)
        X[:, :, 0] = 1.0
        for i, c in enumerate(ctrls):
            X[:, :, i + 1] = np.where(ok, c, 0.0)
        X = np.where(ok[:, :, None], X, 0.0)
        yy = np.where(ok, y, 0.0).astype(np.float64)
        XtX = np.einsum("dti,dtj->dij", X, X) + np.eye(p)[None] * 1e-6
        Xty = np.einsum("dti,dt->di", X, yy)
        beta = np.linalg.solve(XtX, Xty)
        res = yy - np.einsum("dti,di->dt", X, beta)
        sd = np.sqrt((np.where(ok, res, 0.0) ** 2).sum(axis=1) / np.maximum(n, 1))
        with np.errstate(invalid="ignore", divide="ignore"):
            z = np.clip(res / sd[:, None], -clip, clip)
        good = ok & (n[:, None] >= min_names) & (sd[:, None] > 0)
        out = np.where(good, z, out)
    return out


def rank_ic(A, B, mask, min_names=30):
    """A,B: (D,T); mask: (D,T) bool → (D,) IC 序列。"""
    valid = mask & np.isfinite(A) & np.isfinite(B)
    ra = pd.DataFrame(np.where(valid, A, np.nan)).rank(axis=1).to_numpy(float)
    rb = pd.DataFrame(np.where(valid, B, np.nan)).rank(axis=1).to_numpy(float)
    n = valid.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        ma = np.nansum(ra, axis=1) / n
        mb = np.nansum(rb, axis=1) / n
        cov = np.nansum(ra * rb, axis=1) / n - ma * mb
        va = np.nansum(ra * ra, axis=1) / n - ma ** 2
        vb = np.nansum(rb * rb, axis=1) / n - mb ** 2
        ic = cov / np.sqrt(va * vb)
    return pd.Series(np.where(n >= min_names, ic, np.nan), index=pd.DatetimeIndex(DATES))


def tier_mult():
    v = pd.read_parquet(CFG["data"]["index_volume"])["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy()
    at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def main():
    global DATES
    log("加载 ...")
    pan = pd.read_parquet(CFG["data"]["warmup"],
                          columns=["date", "ticker", "tradable", LABEL, LABEL2])
    pan["date"] = pd.to_datetime(pan["date"])
    new = pd.read_parquet(CFG["data"]["asof"])
    new["date"] = pd.to_datetime(new["date"]).dt.normalize()
    new = new.rename(columns=RENAME)
    uni = pd.read_parquet(CFG["data"]["universe"], columns=["date", "order_book_id", "pool"])
    uni["date"] = pd.to_datetime(uni["date"])
    uni = uni.rename(columns={"order_book_id": "ticker"})
    dates = pd.DatetimeIndex(sorted(pan["date"].unique()))
    tickers = pd.Index(sorted(pan["ticker"].unique()))
    DATES = dates
    D, T = len(dates), len(tickers)
    log(f"  {D} dates x {T} tickers")

    def piv(df, val):
        return df.pivot_table(index="date", columns="ticker", values=val, aggfunc="first") \
                 .reindex(index=dates, columns=tickers).to_numpy("float32")

    trad = piv(pan, "tradable").astype(bool)
    y1 = piv(pan, LABEL)
    y2 = piv(pan, LABEL2)
    pv = uni.pivot_table(index="date", columns="ticker", values="pool", aggfunc="first") \
           .reindex(index=dates, columns=tickers)
    pool = np.where(pv.to_numpy() == "mac", 1, np.where(pv.to_numpy() == "min", 2, 0)).astype("int8")

    W = {}
    for c in ["vol_ratio", "ret_20d", "amihud", "log_amt20", "vol_20d"] + CAND:
        W[c] = piv(new, c)
    log(f"  载入完成 {time.time():.0f}")

    Zm = {c: xsec_z(W[c], pool, trad) for c in W}
    log("  xsec z 完成")
    v8_raw = (-Zm["vol_ratio"] + Zm["amihud"] - Zm["ret_20d"]).astype("float32")
    v8_z = xsec_z(v8_raw, pool, trad)
    ctrls = [v8_raw, Zm["log_amt20"], Zm["vol_20d"]]

    # 方向：用 min 池 1115 的 rank IC 符号
    sign = {}
    for f in CAND:
        ic = rank_ic(Zm[f], y1, (pool == 2) & trad).loc[JUDGE:END]
        sign[f] = 1.0 if ic.mean() >= 0 else -1.0
        log(f"    {f}: ic={ic.mean():.4f} sign={int(sign[f])}")

    Zs = {f: (Zm[f] * sign[f]).astype("float32") for f in CAND}
    R = {f: resid_batch(Zs[f], ctrls, pool, trad) for f in CAND}
    log("  残差完成")

    # 门 4
    g4 = []
    for f in CAND:
        icr = rank_ic(Zs[f], y1, (pool == 2) & trad).loc[JUDGE:END]
        icq = rank_ic(R[f], y1, (pool == 2) & trad).loc[JUDGE:END]
        g4.append({"factor": f, "sign": sign[f],
                   "raw_ic": round(float(icr.mean()), 5),
                   "raw_t": round(float(newey_west_t(icr, 20)), 2),
                   "res_ic": round(float(icq.mean()), 5),
                   "res_t": round(float(newey_west_t(icq, 20)), 2),
                   "retention": round(float(icq.mean()) / float(icr.mean()), 3) if icr.mean() else np.nan,
                   "pass60": bool(icq.mean() / icr.mean() >= 0.6) if icr.mean() else False})
    g4d = pd.DataFrame(g4).sort_values("retention", ascending=False)
    g4d.to_csv(RES / "v10_gate4.csv", index=False)
    print("\n=== 门 4 ===")
    print(g4d.to_string(index=False))

    surv = g4d.loc[g4d["pass60"], "factor"].tolist()
    print("\n留存:", surv)
    if not surv:
        return 0
    blend = sum(R[f] for f in surv) / len(surv)
    scores = {"v8": v8_z}
    for w in (0.25, 0.5, 1.0):
        scores[f"v10_w{w}"] = (v8_z + w * blend).astype("float32")
    top3 = g4d.sort_values("res_ic", ascending=False).head(3)["factor"].tolist()
    scores["v10_top3"] = (v8_z + 0.25 * sum(R[f] for f in top3) / 3).astype("float32")
    print("top3(残差IC):", top3)

    # 全 IC
    ic_rows = []
    for k, arr in scores.items():
        for pool_code, pn in ((2, "min"), (1, "mac")):
            for lname, y in ((LABEL, y1), (LABEL2, y2)):
                ic = rank_ic(arr, y, (pool == pool_code) & trad).loc[JUDGE:END]
                ic_rows.append({"score": k, "pool": pn, "label": lname, "n": len(ic),
                                "ic": round(float(ic.mean()), 5),
                                "t_nw": round(float(newey_west_t(ic, 20)), 2)})
    ict = pd.DataFrame(ic_rows)
    ict.to_csv(RES / "v10_ic.csv", index=False)
    print("\n=== IC ===")
    print(ict.to_string(index=False))

    # 组合层
    log("组合层 ...")
    tier = tier_mult()
    cal = pd.DatetimeIndex(sorted(pd.Index(dates)))
    oos_start = cal[int(cal.searchsorted(pd.Timestamp("2024-12-31"))) + 120]
    # 长表骨架：只保留池内行
    ii, jj = np.where(pool > 0)
    pf_rows = []
    for k, arr in scores.items():
        s = arr[ii, jj]
        bb = pd.DataFrame({"date": dates[ii], "ticker": tickers[jj],
                           "pool": pool[ii, jj], "y": y1[ii, jj], "score": s})
        bb = bb[bb["y"].notna() & bb["score"].notna() & (bb["date"] >= JUDGE)].copy()
        bb["rk"] = bb.groupby(["pool", "date"], observed=True)["score"].rank(ascending=False)
        for n_min in CFG["portfolio"]["n_min"]:
            picks = bb[((bb["pool"] == 1) & (bb["rk"] <= N_MAC)) | ((bb["pool"] == 2) & (bb["rk"] <= n_min))]
            eq = picks.groupby("date")["y"].mean()
            mult = tier.reindex(eq.index)
            expo = BUDGET * mult
            w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                             / picks.groupby("date")["ticker"].transform("size").to_numpy())
            wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
            traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
            net = (eq * expo - COST * traded.reindex(eq.index).fillna(0.0)).dropna()
            hi = (mult > 0.5).fillna(False)
            unit = eq[hi].dropna()
            tau = float(((traded / 2) / expo.reindex(traded.index).replace(0.0, np.nan)).mean())
            nav = (1 + net).cumprod()
            ann = float(nav.iloc[-1] ** (252 / len(net)) - 1)
            sd = float(net.std(ddof=1))
            keep5 = net.sort_values(ascending=False).iloc[5:]
            ann5 = float((1 + keep5).prod() ** (252 / len(keep5)) - 1)
            o = net.loc[oos_start:]
            o_ann = float((1 + o).prod() ** (252 / len(o)) - 1) if len(o) > 20 else np.nan
            pf_rows.append({"score": k, "n_min": n_min,
                            "unit_bp": round(float(unit.mean()) * 1e4, 2),
                            "unit_t": round(float(newey_west_t(unit, 20)), 2),
                            "tau": round(tau, 3),
                            "net_ann_pct": round(ann * 100, 2),
                            "sharpe": round(ann / (sd * np.sqrt(252)), 2) if sd else np.nan,
                            "mdd_pct": round(float((nav / nav.cummax() - 1).min()) * 100, 2),
                            "drop5_pct": round(ann5 * 100, 2),
                            "oos_ann_pct": round(o_ann * 100, 2) if np.isfinite(o_ann) else np.nan})
    pf = pd.DataFrame(pf_rows)
    pf.to_csv(RES / "v10_portfolio.csv", index=False)
    print("\n=== 组合层 ===")
    print(pf.to_string(index=False))

    # 保存得分（只存池内行）
    out = pd.DataFrame({"date": dates[ii], "ticker": tickers[jj],
                        "pool": np.where(pool[ii, jj] == 1, "mac", "min")})
    for k, arr in scores.items():
        out[k] = arr[ii, jj]
    out.to_parquet(RES / "v10_scores.parquet", index=False, compression="zstd")
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
