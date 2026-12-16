#!/usr/bin/env python3
"""（1）N=4/6/8/10/20/50 广度测试；（2）为什么最前面几只反而差：mac/min 拆解 + 分位收益 + 头部画像。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src" / "factorlab").is_dir())
sys.path.insert(0, str(REPO / "src"))
from factorlab.eval.ic import newey_west_t  # noqa: E402

RES = HERE / "result"
LABEL = "ret_1445_next_1115"
BUDGET = 0.96
N_MAC = 2


def tier_mult():
    v = pd.read_parquet("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq/cn_index_30m_post_volume_20200101_20261214.parquet")["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy(); at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def metrics(picks, tier, label=LABEL):
    eq_all = picks.groupby("date")[label].mean()
    mult = tier.reindex(eq_all.index)
    expo = BUDGET * mult
    w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                     / picks.groupby("date")["ticker"].transform("size").to_numpy())
    wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
    traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
    net = (eq_all * expo - 0.001 * traded.reindex(eq_all.index).fillna(0.0)).dropna()
    hi = (mult > 0.5).fillna(False)
    unit = eq_all[hi].dropna()
    tau = float(((traded / 2) / expo.reindex(traded.index).replace(0.0, np.nan)).mean())
    nav = (1 + net).cumprod()
    ann = float(nav.iloc[-1] ** (252 / len(net)) - 1)
    sd = float(net.std(ddof=1))
    keep5 = net.sort_values(ascending=False).iloc[5:]
    ann5 = float((1 + keep5).prod() ** (252 / len(keep5)) - 1)
    cal = pd.DatetimeIndex(sorted(eq_all.index))
    oos_start = cal[int(cal.searchsorted(pd.Timestamp("2024-12-31"))) + 120]
    o = net.loc[oos_start:]
    o_ann = float((1 + o).prod() ** (252 / len(o)) - 1) if len(o) > 20 else np.nan
    return {"unit_bp": float(unit.mean()) * 1e4, "unit_t": newey_west_t(unit, 20),
            "tau": tau, "net_ann_pct": ann * 100,
            "sharpe": ann / (sd * np.sqrt(252)) if sd else np.nan,
            "mdd_pct": float((nav / nav.cummax() - 1).min()) * 100,
            "drop5_pct": ann5 * 100, "oos_ann_pct": o_ann * 100}


def main():
    sc = pd.read_parquet(RES / "v10_scores.parquet")
    sc["date"] = pd.to_datetime(sc["date"])
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    d = sc.merge(lab, on=["date", "ticker"], how="left")
    d = d[d[LABEL].notna() & (d["date"] >= pd.Timestamp("2023-09-11"))].copy()
    tier = tier_mult()

    print("=== A. 广度测试（mac 2 固定；N = min 池只数）===")
    rows = []
    for score in ("v8", "v10_w0.25", "v10_w0.5"):
        s = d[d[score].notna()].copy()
        s["rk"] = s.groupby(["pool", "date"], observed=True)[score].rank(ascending=False)
        for n_min in (4, 6, 8, 10, 20, 50):
            picks = s[((s["pool"] == "mac") & (s["rk"] <= N_MAC))
                      | ((s["pool"] == "min") & (s["rk"] <= n_min))]
            m = metrics(picks, tier)
            rows.append({"score": score, "n_min": n_min, **{k: round(v, 2) for k, v in m.items()}})
    t = pd.DataFrame(rows)
    t.to_csv(RES / "breadth_test.csv", index=False)
    print(t.to_string(index=False))

    print("\n=== B. 为什么头部差：mac / min 拆解（unit, 仅高景气日）===")
    s = d[d["v10_w0.25"].notna()].copy()
    s["rk"] = s.groupby(["pool", "date"], observed=True)["v10_w0.25"].rank(ascending=False)
    hi_days = tier[tier > 0.5].index
    dec = []
    for n_min in (4, 6, 10, 50):
        p = s[((s["pool"] == "mac") & (s["rk"] <= N_MAC)) | ((s["pool"] == "min") & (s["rk"] <= n_min))]
        p = p[p["date"].isin(hi_days)]
        mac = p[p["pool"] == "mac"].groupby("date")[LABEL].mean()
        mn = p[p["pool"] == "min"].groupby("date")[LABEL].mean()
        allp = p.groupby("date")[LABEL].mean()
        dec.append({"n_min": n_min,
                    "mac_unit_bp": round(float(mac.mean()) * 1e4, 2),
                    "min_unit_bp": round(float(mn.mean()) * 1e4, 2),
                    "combo_unit_bp": round(float(allp.mean()) * 1e4, 2),
                    "mac_weight": round(2 / (2 + n_min) * 100, 1)})
    print(pd.DataFrame(dec).to_string(index=False))

    print("\n=== C. 分位收益（min 池，V10 得分，全部日期）===")
    mn = d[d["pool"] == "min"].copy()
    mn["rk"] = mn.groupby("date")["v10_w0.25"].rank(ascending=False)
    bins = [(1, 1), (2, 2), (3, 3), (4, 4), (5, 6), (7, 8), (9, 10), (11, 20),
            (21, 50), (51, 100), (101, 200), (201, 5000)]
    out = []
    for a, b in bins:
        x = mn[(mn["rk"] >= a) & (mn["rk"] <= b)]
        ser = x.groupby("date")[LABEL].mean().dropna()
        out.append({"rank": f"{a}-{b}", "mean_bp": round(ser.mean() * 1e4, 2),
                    "t": round(newey_west_t(ser, 20), 2), "n_days": len(ser)})
    print(pd.DataFrame(out).to_string(index=False))

    print("\n=== D. 头部画像：V10 前 4 名 vs 前 50 名 vs 全池（min 池）===")
    new = pd.read_parquet(REPO / "research/2026-12_asof1430/result/asof1430_ext.parquet")
    new["date"] = pd.to_datetime(new["date"]).dt.normalize()
    cols = ["vol_ratio", "ret_20d", "amihud_1430", "vol_20d_1430", "tail_share",
            "intraday_vol", "bar_skew", "signed_vol", "gtja_168", "gtja_102", "gtja_016", "gtja_049"]
    cols = [c for c in cols if c in new.columns]
    mm = mn.merge(new[["date", "ticker"] + cols], on=["date", "ticker"], how="left")
    prof = []
    for name, sub in [("top4", mm[mm["rk"] <= 4]), ("rank5-10", mm[(mm["rk"] > 4) & (mm["rk"] <= 10)]),
                      ("top50", mm[mm["rk"] <= 50]), ("all", mm)]:
        r = {"group": name, "n_rows": len(sub)}
        for c in cols:
            r[c] = round(float(sub[c].mean()), 4)
        prof.append(r)
    print(pd.DataFrame(prof).to_string(index=False))

    print("\n=== E. 头部收益分布 ===")
    for a, b in [(1, 1), (2, 2), (3, 3), (4, 4), (5, 10), (11, 50)]:
        x = mn[(mn["rk"] >= a) & (mn["rk"] <= b)]
        ser = x.groupby("date")[LABEL].mean().dropna()
        print(f"rank {a}-{b}: mean={ser.mean()*1e4:.2f}bp  std={ser.std()*1e4:.1f}bp  t={newey_west_t(ser,20):.2f}  win%={(ser>0).mean()*100:.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
