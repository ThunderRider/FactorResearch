#!/usr/bin/env python3
"""V10.2 = V10 + auc_ret残差；头部过滤（亏损 ∪ 高估）只应用于 min 池。
全面回测：全样本 / IS / OOS，N=4/10/50，多基准对照，稳健性、归因、成本。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path("/home/pl_ubuntu/my_quantproject/FactorResearch")
sys.path.insert(0, str(REPO / "src"))
from factorlab.eval.ic import newey_west_t  # noqa: E402

RES = REPO / "research" / "2026-12_v10_2" / "result"
RES.mkdir(parents=True, exist_ok=True)
LABEL = "ret_1445_next_1115"
JUDGE = pd.Timestamp("2023-09-11")
SPLIT = pd.Timestamp("2024-12-31")
EMBARGO = 120
BUDGET, N_MAC = 0.96, 2


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def tier_mult():
    v = pd.read_parquet("/home/pl_ubuntu/my_quantproject/wpqc_factor/data_rq/cn_index_30m_post_volume_20200101_20261214.parquet")["399303.XSHE"]
    v.index = pd.to_datetime(v.index)
    xb = np.arange(72.0); xb = xb - xb.mean(); den = float((xb ** 2).sum())
    sl = v.rolling(72, min_periods=72).apply(lambda y: float((xb * (y - y.mean())).sum()) / den, raw=True)
    at = sl[sl.index.strftime("%H:%M") == "14:30"].copy(); at.index = at.index.normalize()
    return (at > 0).astype(float).where(at.notna()).shift(1)


def main():
    t0 = time.time()
    log("加载 ...")
    sc = pd.read_parquet(REPO / "research/2026-12_v10_1/result/scores_v101.parquet")
    sc["date"] = pd.to_datetime(sc["date"])
    v10 = pd.read_parquet(REPO / "research/2026-12_asof1430_v10/result/v10_scores.parquet",
                          columns=["date", "ticker", "v8"])
    v10["date"] = pd.to_datetime(v10["date"])
    m = sc.merge(v10, on=["date", "ticker"], how="left")
    lab = pd.read_parquet(REPO / "research/2026-12_wpqc_platform24/result/panel_warmup.parquet",
                          columns=["date", "ticker", LABEL])
    lab["date"] = pd.to_datetime(lab["date"])
    m = m.merge(lab, on=["date", "ticker"], how="left")
    m = m[m["date"] >= JUDGE].reset_index(drop=True)
    log(f"  panel {m.shape} ({time.time()-t0:.0f}s)")

    tier = tier_mult()
    cal = pd.DatetimeIndex(sorted(m["date"].unique()))
    i_split = int(cal.searchsorted(SPLIT))
    oos_start = cal[i_split + EMBARGO]
    log(f"  cal {len(cal)} 天; IS 起 {JUDGE.date()} ~ {cal[i_split].date()}; OOS 起 {oos_start.date()}")

    # ---- 过滤 mask ----
    head = m["loss"] | m["exp"]
    min_head = (m["pool"] == "min") & head
    min_exp = (m["pool"] == "min") & m["exp"]
    min_loss = (m["pool"] == "min") & m["loss"]
    both_head = head
    both_exp = m["exp"]
    lim = m["lim_up"]

    variants = {
        "V8":               ("v8",        None,  None),
        "V10":              ("v10_w0.25", None,  None),
        "V10+F_HEAD_min":   ("v10_w0.25", min_head, None),      # 不带 auc tilt 的消融
        "V10.1 (auc+exp两池)": ("v10_auc", both_exp, lim),
        "V10.2 (auc+minFHEAD)": ("v10_auc", min_head, lim),       # 主
        "V10.2b (auc+minFEXP)": ("v10_auc", min_exp, lim),
        "V10.2c (auc+minFLOSS)": ("v10_auc", min_loss, lim),
    }

    def build(score, excl, lim_mask=None, cost=0.001):
        d = m[m[score].notna()].copy()
        if excl is not None:
            d = d[~excl.reindex(d.index).fillna(False).to_numpy()]
        if lim_mask is not None:
            d = d[~lim_mask.reindex(d.index).fillna(False).to_numpy()]
        d = d[d[LABEL].notna()].copy()
        out = {}
        for n_min in (4, 10, 50):
            dd = d.copy()
            dd["rk"] = dd.groupby(["pool", "date"], observed=True)[score].rank(ascending=False)
            picks = dd[((dd["pool"] == "mac") & (dd["rk"] <= N_MAC))
                       | ((dd["pool"] == "min") & (dd["rk"] <= n_min))]
            eq = picks.groupby("date")[LABEL].mean()
            mult = tier.reindex(eq.index)
            expo = BUDGET * mult
            w = picks.assign(w=expo.reindex(picks["date"]).to_numpy()
                             / picks.groupby("date")["ticker"].transform("size").to_numpy())
            wp = w.pivot_table(index="date", columns="ticker", values="w", aggfunc="sum").fillna(0.0)
            traded = wp.diff().abs().sum(axis=1).fillna(wp.iloc[0].abs().sum())
            net = (eq * expo - cost * traded.reindex(eq.index).fillna(0.0)).dropna()
            out[n_min] = dict(eq=eq, net=net, expo=expo, traded=traded, mult=mult,
                              picks=picks, n_names=picks.groupby("date").size().mean())
        return out

    _cache = {}

    def get(vname, cost=0.001):
        k = (vname, cost)
        if k not in _cache:
            scol, excl, lim_mask = variants[vname]
            _cache[k] = build(scol, excl, lim_mask, cost=cost)
        return _cache[k]

    def stats(ser, mask, hi=None):
        """ser: daily net or eq series; mask: bool Series over dates."""
        s = ser[mask.reindex(ser.index).fillna(False).to_numpy()]
        if len(s) < 10:
            return {}
        nav = (1 + s).cumprod()
        ann = float(nav.iloc[-1] ** (252 / len(s)) - 1)
        sd = float(s.std(ddof=1))
        mdd = float((nav / nav.cummax() - 1).min())
        k5 = s.sort_values(ascending=False).iloc[5:]
        ann5 = float((1 + k5).prod() ** (252 / len(k5)) - 1)
        k10 = s.sort_values(ascending=False).iloc[10:]
        ann10 = float((1 + k10).prod() ** (252 / len(k10)) - 1)
        return dict(n_days=len(s), mean_bp=round(float(s.mean()) * 1e4, 2),
                    net_ann=round(ann * 100, 2),
                    sharpe=round(ann / (sd * np.sqrt(252)), 2) if sd else np.nan,
                    mdd=round(mdd * 100, 2),
                    calmar=round(ann / abs(mdd), 2) if mdd < 0 else np.nan,
                    win_pct=round(float((s > 0).mean()) * 100, 1),
                    drop5=round(ann5 * 100, 2), drop10=round(ann10 * 100, 2))

    masks = {
        "full": pd.Series(True, index=cal),
        "IS": pd.Series(cal <= SPLIT, index=cal),
        "OOS": pd.Series(cal >= oos_start, index=cal),
    }

    # ---------- 1) 全样本 / IS / OOS 表 ----------
    rows = []
    for vname, (scol, excl, lim_mask) in variants.items():
        res = get(vname)
        for n_min in (4, 10, 50):
            r = res[n_min]
            hi = (r["mult"] > 0.5).fillna(False)
            unit = r["eq"][hi]
            base = {"variant": vname, "n_min": n_min}
            for mname, msk in masks.items():
                st = stats(r["net"], msk)
                if not st:
                    continue
                for k, v in st.items():
                    base[f"{mname}_{k}"] = v
                # unit (高景气日) stats in mask
                um = unit[msk.reindex(unit.index).fillna(False).to_numpy()]
                base[f"{mname}_unit_bp"] = round(float(um.mean()) * 1e4, 2)
                base[f"{mname}_unit_t"] = round(float(newey_west_t(um, 20)), 2)
            base["tau"] = round(float(((r["traded"] / 2) / r["expo"].reindex(r["traded"].index).replace(0.0, np.nan)).mean()), 3)
            base["avg_names"] = round(float(r["n_names"]), 1)
            rows.append(base)
    mt = pd.DataFrame(rows)
    mt.to_csv(RES / "v102_metrics.csv", index=False)
    cols = ["variant", "n_min", "full_unit_bp", "full_unit_t", "full_net_ann", "full_sharpe",
            "full_mdd", "full_drop5", "full_drop10", "full_win_pct", "tau",
            "IS_net_ann", "IS_sharpe", "IS_mdd", "IS_drop5",
            "OOS_unit_bp", "OOS_unit_t", "OOS_net_ann", "OOS_sharpe", "OOS_mdd", "OOS_drop5", "OOS_win_pct"]
    print("\n=== 1. 全样本 / IS / OOS ===")
    print(mt[cols].to_string(index=False))

    # ---------- 2) 年度 ----------
    print("\n=== 2. 年度净收益（%）===")
    yrows = []
    for vname in ("V8", "V10", "V10.1 (auc+exp两池)", "V10.2 (auc+minFHEAD)", "V10.2b (auc+minFEXP)", "V10.2c (auc+minFLOSS)"):
        scol, excl, lim_mask = variants[vname]
        res = get(vname)
        for n_min in (4, 10, 50):
            net = res[n_min]["net"]
            r = {"variant": vname, "n_min": n_min}
            for y in (2023, 2024, 2025, 2026):
                s = net[net.index.year == y]
                r[str(y)] = round(float((1 + s).prod() ** (252 / len(s)) - 1) * 100, 2) if len(s) > 5 else np.nan
            yrows.append(r)
    yd = pd.DataFrame(yrows)
    yd.to_csv(RES / "v102_yearly.csv", index=False)
    print(yd.to_string(index=False))

    # ---------- 3) 成本 0.15%/边 ----------
    print("\n=== 3. 0.15%/边 敏感性 ===")
    crows = []
    for vname in ("V10", "V10.1 (auc+exp两池)", "V10.2 (auc+minFHEAD)", "V10.2b (auc+minFEXP)", "V10.2c (auc+minFLOSS)"):
        scol, excl, lim_mask = variants[vname]
        res = get(vname, 0.0015)
        for n_min in (4, 10, 50):
            r = res[n_min]
            for mname, msk in masks.items():
                st = stats(r["net"], msk)
                if st:
                    crows.append({"variant": vname, "n_min": n_min, "period": mname,
                                  "net_ann": st["net_ann"], "sharpe": st["sharpe"],
                                  "mdd": st["mdd"], "drop5": st["drop5"], "drop10": st["drop10"]})
    cd = pd.DataFrame(crows)
    cd.to_csv(RES / "v102_cost015.csv", index=False)
    print(cd.to_string(index=False))

    # ---------- 4) 分池归因（V10.2）----------
    print("\n=== 4. V10.2 分池归因（高景气日单位 bp；全样本 / OOS）===")
    scol, excl, lim_mask = variants["V10.2 (auc+minFHEAD)"]
    res = get("V10.2 (auc+minFHEAD)")
    arows = []
    for n_min in (4, 10, 50):
        r = res[n_min]
        pk = r["picks"]
        mac = pk[pk["pool"] == "mac"].groupby("date")[LABEL].mean()
        mn = pk[pk["pool"] == "min"].groupby("date")[LABEL].mean()
        hi = (r["mult"] > 0.5).fillna(False)
        for mname, msk in masks.items():
            mm = msk.reindex(mac.index).fillna(False).to_numpy() & hi.reindex(mac.index).fillna(False).to_numpy()
            arows.append({"n_min": n_min, "period": mname,
                          "mac_unit_bp": round(float(mac[mm].mean()) * 1e4, 2),
                          "min_unit_bp": round(float(mn[mm].mean()) * 1e4, 2),
                          "mac_weight_pct": round(2 / (2 + n_min) * 100, 1)})
    print(pd.DataFrame(arows).to_string(index=False))

    # ---------- 5) 日常序列保存 ----------
    dser = pd.DataFrame(index=cal)
    for vname in ("V8", "V10", "V10.1 (auc+exp两池)", "V10.2 (auc+minFHEAD)"):
        scol, excl, lim_mask = variants[vname]
        res = get(vname)
        for n_min in (4, 10, 50):
            dser[f"{vname}_N{n_min}"] = res[n_min]["net"].reindex(cal)
    dser.to_csv(RES / "v102_daily_net.csv")
    log("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
