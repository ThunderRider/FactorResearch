# 2026-12_wpqc_platform24 · 平台 24 条对齐与 wpqc 规则回测

**问题**：外部平台在 2026-01-23~2026-12-11（214 天）筛出的 24 条「V8 + 0.25×残差信号」，
放到 FactorResearch 的真 PIT 数据 + wpqc 回测规则下，能否复现、能否成立、与 FR v9 结论差在哪。

- 假设 / 失败判据：[idea.md](idea.md)
- 参数：[config.yaml](config.yaml)
- 唯一入口：`python run.py --stage {panel,signals,factor,portfolio,align}`
- 产物：`result/`（gitignored）
- 判决：见 `conclusion.md`（跑完再写）

**结果（2026-12-15，主口径 mp3）**：full/13:30/2+4/标准成本 **0/24 通过**（F1 0/24、F2 0/24、F3 8/24、F4 24/24）；
最好 i278 对 V8 +1.78bp/日（块自举 CI [-0.12,4.07]），但剔最好 5 天后 -4.11%。
平台 214 天窗口 V8 基准近似复现（Sharpe 1.07 vs 0.99、净 10.16% vs 9.55%），但 24 条排序只弱相关（Spearman Sharpe 0.45），
i096/i216 的 Δ 没复现（+0.48/-0.84 vs +1.33/+0.58）。`op_min_periods=5` 敏感性下 F1 4/24 通过，但 F2 仍 0/24。
详见 [conclusion.md](conclusion.md)。

## 进度

- [x] 1. `idea.md`（含失败判据）
- [x] 2. `trials_log` 开账
- [x] 3. warmup 面板（`--stage panel`）
- [x] 4. 21 个信号 + 残差 + 24 条得分（`--stage signals`）
- [x] 5. 因子层 IC（`--stage signals`）
- [x] 6. 组合层（`--stage portfolio`）
- [x] 7. 对齐平台 / FR 旧结论（`--stage align`）
- [x] 8. `conclusion.md`

## 与 FR v9 旧实现的口径差异（本次要测）

| 项 | 平台 README | FR v9 旧实现（2026-12-15 之前） |
|---|---|---|
| 字段 Z | 个股过去 20 个观测的时序 Z，截尾 ±8 | 按 (pool, date) 截面 Z，截尾 ±3 |
| `r6_2` 的 ret_20d | Δ1 | Δ5（与 idea.md 的 Δ1 不一致） |
| 残差样本不足 | <30 → 0 残差 | <50 → NaN |
| 残差标准化 | ÷总体标准差（ddof=0） | 减均值 ÷样本标准差 |
| 残差缺失 | 0 残差 | NaN |
| 5 期窗 min_periods | 未写明 | 3 |
| 窗口 | 214 天（2026） | 637 天（2023-09~2026-05） |
| 换手 / 成本 | 费用 = 费率 × (今 + 昨 暴露)；turnover 只有代理值 | 实测 Σ|Δw|；已修正为 9.3bp 平衡线 |

*本目录只做对齐；不修改 `registry/factors.yaml` 的任何状态。*
