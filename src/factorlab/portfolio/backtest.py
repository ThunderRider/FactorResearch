"""组合构建与回测：权重分配、成本、净值、单位敞口日收益。

**第一原则（见 docs/02_methods/portfolio_eval.md §1）**：
别看年化收益，看 **每单位敞口的日收益** vs 盈亏平衡线 `2 × 单边成本 × τ`
（τ = 单边换手/敞口；每日全换时 τ=1 → 0.200%，实测 A 股日频 τ≈0.47~0.58 → 9.3~11.6bp）。

    年化收益 = 选股质量 × 仓位大小 − 成本 × 换手

三个东西混在一个数里；必须拆开。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from factorlab.eval.stability import perf

BUDGET = 0.96
MAX_WEIGHT = 0.19
# 每日全换（τ = 1.0）时的**上界**：单边 0.1% × 两条腿。
# 真实判定线取决于换手率，请用 breakeven_per_unit()；见 docs/02_methods/portfolio_eval.md
BREAKEVEN_DAILY_PER_UNIT = 0.002


def breakeven_per_unit(turnover_ratio: float, cost_one_way: float = 0.0010) -> float:
    """每单位敞口的盈亏平衡日收益 = ``2 × 单边成本 × τ``。

    ``turnover_ratio`` τ = 单边换手 / 敞口。每日全换时 τ = 1.0（= 0.200%）。
    实测 A 股日频组合 τ ≈ 0.47（N=50）/ 0.58（N=4）→ 9.3bp / 11.6bp。

    > 2026-12-15 订正：旧版把 0.200% 当常数，等于假设每天都全换仓，
    > 会把真正盈利的构造判成"勉强过线"。
    """
    return 2.0 * float(cost_one_way) * float(turnover_ratio)


# ---------------------------------------------------------------- 权重
def allocate(n: int, budget: float, cap: float = MAX_WEIGHT) -> np.ndarray:
    """等权 + 单票上限，超额在组内再分配；全部触顶则留现金。"""
    if n <= 0:
        return np.zeros(0)
    w = np.full(n, budget / n, dtype=float)
    for _ in range(20):
        over = w > cap + 1e-12
        if not over.any():
            break
        excess = float((w[over] - cap).sum())
        w[over] = cap
        free = ~over
        if free.sum() == 0:
            break
        w[free] += excess / free.sum()
    return w


def equal_weight(picks: pd.DataFrame, *, by: tuple[str, ...] = ("date", "pool"),
                 budget: float = BUDGET, cap: float = MAX_WEIGHT,
                 weight_col: str = "weight") -> pd.DataFrame:
    """组内等权，带单票上限。"""
    d = picks.copy()

    def _one(g: pd.DataFrame) -> pd.Series:
        return pd.Series(allocate(len(g), budget, cap), index=g.index)

    d[weight_col] = (d.groupby(list(by), observed=True, group_keys=False)
                      .apply(_one, include_groups=False)
                      .reindex(d.index))
    return d


# ---------------------------------------------------------------- 回测
def backtest(
    picks: pd.DataFrame,
    *,
    label: str = "ret_1445_next_1115",
    weight_col: str = "weight",
    cost_one_way: float = 0.0010,
    date_col: str = "date",
) -> pd.DataFrame:
    """逐日组合收益与净值。

    ``cost = 单边 × (今日敞口 + 昨日敞口)`` —— 这是**每日全换**的保守口径。

    若传入的 ``picks`` 含 ``ticker`` 列，另算实测换手：
    ``traded = Σ|Δw|``（两腿合计）、``cost_actual = 单边 × traded``、``net_actual``。

    返回列：``exposure, gross, cost, net, nav_gross, nav_net, n_miss, n_picks, per_unit``
    （含 ticker 时另有 ``traded, cost_actual, net_actual``）
    """
    d = picks.copy()
    d["_wr"] = d[weight_col] * d[label]
    d["_miss"] = d[label].isna()

    daily = (d.groupby(date_col, observed=True)
               .agg(exposure=(weight_col, "sum"),
                    gross=("_wr", "sum"),
                    n_miss=("_miss", "sum"),
                    n_picks=(weight_col, "size"))
               .sort_index())

    prev_exposure = daily["exposure"].shift(1).fillna(0.0)
    daily["cost"] = cost_one_way * (daily["exposure"] + prev_exposure)
    daily["net"] = daily["gross"] - daily["cost"]

    # 实测换手（可选，需要 ticker 列）：Σ|Δw| 为两腿合计的名义换手。
    # 与上面"每日全换"的保守口径并列输出，不改变 cost 的含义。
    if "ticker" in d.columns:
        w = (d.pivot_table(index=date_col, columns="ticker", values=weight_col, aggfunc="sum")
              .fillna(0.0))
        traded = w.diff().abs().sum(axis=1)
        if len(traded):
            traded.iloc[0] = float(w.iloc[0].abs().sum())
        daily["traded"] = traded.reindex(daily.index).fillna(daily["exposure"])
        daily["cost_actual"] = cost_one_way * daily["traded"]
        daily["net_actual"] = daily["gross"] - daily["cost_actual"]
    daily["nav_gross"] = (1 + daily["gross"]).cumprod()
    daily["nav_net"] = (1 + daily["net"]).cumprod()

    # 每单位敞口的日收益（把选股质量与仓位大小分开）
    exposure_safe = daily["exposure"].replace(0.0, np.nan)
    daily["per_unit"] = daily["gross"] / exposure_safe
    return daily


def per_unit_metrics(daily: pd.DataFrame, cost_one_way: float = 0.0010) -> dict:
    """单位敞口日收益 + 是否过盈亏平衡线。

    ``breakeven`` / ``passes`` 是**全换（τ=1）的保守上界**；
    若 ``daily`` 含 ``traded`` 列，另给 ``breakeven_actual`` / ``passes_actual``（按实测换手）。
    """
    pu = daily["per_unit"].dropna()
    mean_pu = float(pu.mean()) if len(pu) else np.nan
    out = {
        "per_unit_daily": mean_pu,
        "breakeven": BREAKEVEN_DAILY_PER_UNIT,
        "margin": None if np.isnan(mean_pu) else mean_pu - BREAKEVEN_DAILY_PER_UNIT,
        "passes": bool(mean_pu > BREAKEVEN_DAILY_PER_UNIT) if not np.isnan(mean_pu) else False,
        "avg_exposure": float(daily["exposure"].mean()),
        "avg_cost": float(daily["cost"].mean()),
    }
    if "traded" in daily.columns:
        expo = daily["exposure"].replace(0.0, np.nan)
        tau_s = (daily["traded"] / 2.0) / expo
        tau = float(tau_s.replace([np.inf, -np.inf], np.nan).dropna().mean())
        be = breakeven_per_unit(tau, cost_one_way)
        out.update({
            "turnover_ratio": tau,
            "breakeven_actual": be,
            "margin_actual": None if np.isnan(mean_pu) else mean_pu - be,
            "passes_actual": bool(mean_pu > be) if not np.isnan(mean_pu) else False,
            "avg_traded": float(daily["traded"].mean()),
        })
    return out


# ---------------------------------------------------------------- 汇总
def summary(daily: pd.DataFrame, cost_levels: tuple[float, ...] = ()) -> dict:
    """组合层一页报告的关键数字（模板见 portfolio_eval.md §9）。"""
    out = {
        "gross": perf(daily["gross"]),
        "net": perf(daily["net"]),
        "per_unit": per_unit_metrics(daily),
        "n_days": int(len(daily)),
        "n_miss_total": int(daily["n_miss"].sum()),
    }
    if cost_levels:
        out["cost_sensitivity"] = {}
        exposure = daily["exposure"]
        prev = exposure.shift(1).fillna(0.0)
        for c in cost_levels:
            net_c = daily["gross"] - c * (exposure + prev)
            out["cost_sensitivity"][f"{c:.4f}"] = perf(net_c)
    return out


def format_summary(s: dict) -> str:
    """把 ``summary()`` 打印成人读的几行。"""
    g, n, pu = s["gross"], s["net"], s["per_unit"]
    lines = [
        f"{'':<14}{'毛':>10}{'净':>10}",
        f"{'年化':<12}{g['ann']:>10.2%}{n['ann']:>10.2%}",
        f"{'Sharpe':<12}{g['sharpe']:>10.2f}{n['sharpe']:>10.2f}",
        f"{'MDD':<12}{g['mdd']:>10.2%}{n['mdd']:>10.2%}",
        f"{'胜率':<12}{g['win']:>10.1%}{n['win']:>10.1%}",
        f"每单位敞口日收益 {pu['per_unit_daily']:.4%} "
        + (f"（全换线 {pu['breakeven']:.3%} {'PASS' if pu['passes'] else 'FAIL'}；"
           f"实测 τ={pu['turnover_ratio']:.2f} 线 {pu['breakeven_actual']:.4%} "
           f"{'PASS' if pu['passes_actual'] else 'FAIL'}）"
           if "turnover_ratio" in pu else
           f"（全换线 {pu['breakeven']:.3%}，{'PASS' if pu['passes'] else 'FAIL'}）"),
        f"日均敞口 {pu['avg_exposure']:.1%}   日均成本 {pu['avg_cost']:.4%}   "
        f"缺失 {s['n_miss_total']} 行   {s['n_days']} 天",
    ]
    return "\n".join(lines)
