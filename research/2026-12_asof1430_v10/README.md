# 2026-12 · V10 = V8(as-of 14:30) + 残差化的新因子

状态：有条件通过（N=50、0.1%/边）；N=4 与 0.15% 成本下脆弱性不过。见 [conclusion.md](conclusion.md)。

一句话：把 as-of 14:30 的 5 个留存因子（tail_share、signed_vol、gtja_102、gtja_168、bar_skew）
做成残差、以 0.25 权重加到 V8 上，min 池 IC 从 0.06668 升到 0.07335（ΔIC t=12.05）；
N=50 组合净年化 +10.54% → +11.75%，Sharpe 0.81→0.90，剔5天 +1.18%→+2.17%，
但组合层增量 t 只有 1.72，N=4 仍不过脆弱性。

文件：`run.py`（主流程）、`cost_check.py`（0.1%/0.15% 成本敏感性）、`delta_check.py`（ΔIC/Δnet 显著性）。
