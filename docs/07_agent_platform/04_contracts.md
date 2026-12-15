# 数据与工具契约

设计稿 v0.1，2026-12-11。本文定义拟建平台的领域模型与接口，作为后续数据库、API 与工具实现的共同基准。下列 JSON 是说明性实例，资源 ID 需要由实施环境生成。

## 通用约定

- 标识使用 UUID 或 ULID，不编码可变业务属性。版本对象不可变，修改时创建新版本并保存 parent_version_id。
- 时间使用带时区的 ISO 8601，交易场景另存 IANA 时区和交易日历版本。
- 收益使用小数，0.001 表示 10bp。金额记录币种，持仓和换手声明单边或双边定义。
- 每个证据引用携带场景、数据快照、样本、代码、执行模型和政策版本。文件引用为 artifact_id，服务端解析实际路径。
- 模型、提示模板、算子、随机种子和评估器版本进入复现 manifest。
- 幂等键按项目与操作命名空间唯一。相同键和请求哈希返回原响应，相同键与不同请求哈希返回 409。

## 核心对象

| 对象 | 必需字段 | 关系或约束 |
|---|---|---|
| Project | project_id, title, status, active_scenario_version_id, created_at | 关联预算、研究分支与 Cairn 项目 |
| ScenarioVersion | scenario_version_id, scenario_spec, spec_hash, policy_version_id, sample_plan_id | 启动后冻结 |
| DataSnapshot | snapshot_id, catalog_version, manifest_artifact_id, content_hash | 字段、时点、池成分与价格口径可追溯 |
| SamplePlan | sample_plan_id, development_segments, terminal_holdout_ref, exposure_scope | 记录样本区间、切分和访问规则 |
| HypothesisVersion | hypothesis_version_id, mechanism, construction, expected_sign, predictions, fail_if | 测量前登记，变更新建版本 |
| CandidateVersion | candidate_version_id, kind, hypothesis_version_id, definition, definition_hash, parent_ids, status | kind 为 factor 或 strategy |
| Experiment | experiment_id, candidate_version_id, family_id, evaluation_spec, fingerprint, registered_at | 精确定义唯一，不随 attempt 改写 |
| Attempt | attempt_id, experiment_id, job_id, status, fencing_token, reserved_budget, actual_usage | 对应一次执行，保存 worker 与时间 |
| Result | result_id, experiment_id, accepted_attempt_id, metrics, manifest_artifact_id, result_hash | 完成后冻结，重测生成新结果或版本 |
| GateEvaluation | gate_evaluation_id, candidate_version_id, gate_no, checks, status, scope, evidence_refs | 绑定 policy 与 evidence_snapshot_id |
| Verdict | verdict_id, candidate_version_id, status, policy_version_id, evidence_snapshot_id, rationale, retire_if | active / watch / rejected / retired |
| BudgetEntry | entry_id, account_id, operation, resource, quantity, attempt_id, created_at | operation 为 reserve / settle / release / adjust |
| ExposureEvent | exposure_id, sample_ref, viewer_scope, artifact_id, purpose, visible_at | 覆盖人、Agent、项目及共享记忆 |
| OutboxEvent | event_id, aggregate_id, event_type, payload_hash, sync_status | 含 Cairn 投影引用与重试记录 |

候选定义包含其依赖因子、方向、参数、预处理、缺失值规则和策略构造。某个因子依赖的参数、样本拟合或实现改变时，所有相关证据需要按新版本重新确定适用性。

## 状态枚举

### 项目

`draft → preflight → ready → running → finalizing → completed`

允许 `preflight → completed` 并携带 data_unavailable 结论。预检阻断时保持 preflight，记录缺项，允许编辑新草稿后重检。

运行中允许 `running → pausing → paused → running`。finalizing 中的暂停也经 pausing，保存 resume_state。用户取消进入 cancelled，无法恢复的系统异常进入 failed。恢复 failed 项目先执行对账，再按检查点进入 paused。

| 字段 | 取值 |
|---|---|
| Project.status | draft, preflight, ready, running, pausing, paused, finalizing, completed, failed, cancelled |
| Project.outcome | qualified, no_qualified_candidate, evidence_insufficient, budget_exhausted, data_unavailable，收尾前为空 |
| CandidateVersion.status | draft, registered, screening, finalist, active, watch, rejected, retired |
| Attempt.status | queued, running, succeeded, failed, timed_out, cancelled, lost |
| GateEvaluation.status | pass, fail, inconclusive, not_evaluated, not_applicable |
| OutboxEvent.sync_status | pending, sending, confirmed, uncertain, failed |

候选由 draft 登记到 registered，进入评估后为 screening，达到入围条件进入 finalist。门禁发布形成 active、watch 或 rejected。active 的后续观察可生成 watch 或 retired 判决。历史判决保留，界面状态为最新有效判决的投影。

实验执行成功由 Attempt.status 表示。候选是否通过由 GateEvaluation 和 Verdict 表示。一个 succeeded 的回测可以得到 fail 检查结果。

## 场景示例

以下为产品模板。ID、费用与预算需要由预检生成或在启动时配置，例子通过引用方式绑定。

```json
{
  "schema_version": "0.1",
  "scenario_version_id": "scn_example_v1",
  "market": "CN_A",
  "timezone": "Asia/Shanghai",
  "calendar_ref": "calendar_example_v1",
  "data_snapshot_id": "data_example_v1",
  "universe_ref": "universe_example_v1",
  "decision": {"time": "14:30:00", "availability_policy_ref": "pit_example_v1"},
  "entry": {"day_offset": 0, "start": "14:35:00", "end": "14:45:00"},
  "exit": {"day_offset": 1, "start": "11:20:00", "end": "11:30:00"},
  "portfolio": {
    "side": "long_only",
    "capital_ref": "capital_example_v1",
    "constraints_ref": "constraints_example_v1"
  },
  "execution_model_ref": "execution_example_v1",
  "cost_model_ref": "cost_example_v1",
  "baseline_ref": "baseline_example_v1",
  "sample_plan_id": "samples_example_v1",
  "policy_version_id": "policy_example_v1",
  "budget_account_id": "budget_example_v1",
  "allowed_search_dimensions": {
    "signal": {"operator_catalog_ref": "operators_example_v1"},
    "combination": ["equal_weight_rank", "normalized_linear"],
    "holding_count": [20, 50, 100],
    "filters_ref": "filters_example_v1"
  }
}
```

字段依赖声明必须包括观察时点、known_at 或发布时间、供应商可用时间、延迟、修订口径和使用所需的 lookback。所有时间在决策时点检查。盘中尚未完成的日线收盘值不能成为该时点可见特征。

## 因子与策略定义

因子规格包含 DSL AST 或冻结代码 artifact_id、字段依赖、输出类型、频率、lookback、方向、预处理与空值规则。算子检查覆盖输入类型、窗口边界、除零、排序方向和时间依赖。公式规范化哈希用于精确查重，开发样本上的值相关性用于语义查重。

策略规格至少包含 signal_refs、组合算子及参数、股票池过滤、选股规则、持仓上限、再平衡时点、进出场执行模型、不可成交处理、成本和基准。候选依赖的因子版本全部冻结。

语义相近候选保存 related_candidate_refs 和相似度证据。模型可据此关闭重复分支或开展对照，阈值变化进入查重策略版本。

## 实验与重复执行

experiment fingerprint 由规范化的候选定义、数据快照、样本、评估类型与配置、代码、执行与成本模型、随机种子、基准和指标版本计算。政策阈值变化可以复用适用的原始测量并生成新的门禁评价，若检查方法或所需测量改变则新建实验。

同 fingerprint 的并发请求在事务中返回同一 experiment / job。显式 replay 创建新的 attempt，并标明 purpose 为 reproducibility。变更参数、种子或代码会产生不同 fingerprint，是否计入新增研究试验由实际选择用途确定。

试验账同时记录 family_id、selection_event、parent_experiment_ids、sample_exposure_refs 和 count_policy_version。工程修复重试保留全部日志。如果修复改变了经济构造或产生了供选择比较的新变体，应建立新的候选和试验记录。

## 量化工具接口

所有工具携带 project_id、scenario_version_id、调用者能力令牌和 idempotency_key。服务端补全预算账户、可用数据视图与冻结配置。

| 工具 | 主要输入 | 返回 | 侧效应 |
|---|---|---|---|
| inspect_data | 数据引用、字段与场景时点 | preflight_report_id, resources, blockers | 保存预检与可用性证据 |
| search_research | 查询、资源范围、样本可见性 | evidence_refs, exposure_warnings | 返回授权摘要并登记暴露 |
| evaluate_factor | candidate_version_id, evaluation_profile_ref, sample_segment_ref | experiment_id, job_id 或已有 result_id | 开账、查重、预留预算、提交任务 |
| evaluate_strategy | candidate_version_id, evaluation_profile_ref, sample_segment_ref | experiment_id, job_id 或已有 result_id | 执行策略仿真与对照 |
| run_audit | candidate_version_id, check_refs, evidence_snapshot_id | job_ids, gate_evaluation_refs | 验证审计权限并登记 |
| submit_candidate | candidate_version_id, evidence_refs, submission_reason | candidate_version_id, missing_checks | 登记入围请求并触发确定性校验 |
| get_job | job_id | attempt_status, progress, result_id, error | 只读状态 |
| get_evidence | artifact_id, requested_view | 经授权的结构化摘要或下载引用 | 访问审计与暴露登记 |

Worker 的 run_audit 能力只覆盖获准的开发审计。终端留出由 finalizing 控制器凭独立能力启动。submit_candidate 形成评审请求，active 写入由发布事务完成。

### 异步请求示例

```json
{
  "tool": "evaluate_strategy",
  "project_id": "proj_example",
  "scenario_version_id": "scn_example_v1",
  "idempotency_key": "intent_example_eval_1",
  "candidate_version_id": "strategy_example_v1",
  "evaluation_profile_ref": "strategy_development_v1",
  "sample_segment_ref": "development_validation_v1"
}
```

```json
{
  "experiment_id": "exp_example",
  "job_id": "job_example",
  "attempt_id": "attempt_example_1",
  "attempt_status": "queued",
  "reused": false,
  "result_id": null
}
```

错误统一包含 code、message、retryable 和 evidence_refs。错误码至少包括 INVALID_SCENARIO、DATA_UNAVAILABLE、VISIBILITY_DENIED、BUDGET_EXHAUSTED、IDEMPOTENCY_CONFLICT、STALE_FENCING_TOKEN、DEPENDENCY_MISSING、EXECUTION_FAILED 和 EVIDENCE_INCOMPLETE。

## 并发、租约与结果提交

任务领取通过事务 CAS 更新，携带递增 fencing_token、worker_id、lease_expires_at。续租只接受当前 token。结果提交检查 experiment、attempt、token 和内容哈希，工件发布后才提交结果索引。

租约丢失的旧 Worker 即使继续运行，其结果也进入隔离审计区，控制器可在核验后创建明确的导入记录。预算按实际消耗对账，避免遗漏孤立进程成本。替代 attempt 领取前需要确认执行资源与预留额度。

领域事务保证单次结果接受和预算账一致。外部执行器、模型服务和 Cairn 的响应按 at-least-once 交付、幂等和对账处理。

## 指标契约

| 指标 | 定义 | 必须附带的配置 |
|---|---|---|
| rank_ic_mean | 每个截面 Spearman 相关后按规定权重汇总 | pool、label、缺失处理、有效天数 |
| nw_t | 指定序列的 Newey-West t 值 | lag、样本量、序列定义 |
| arithmetic_sharpe | mean(净日收益) / std(净日收益, ddof=1) × sqrt(年交易日数) | 年化天数、无风险收益、频率 |
| cagr | 净值复合增长按实际交易日年化 | 初始净值、年化天数、现金收益 |
| legacy_cagr_over_vol | 现有历史评估器的 CAGR / 年化波动 | legacy 计算器版本 |
| max_drawdown | 净值相对历史峰值的最小跌幅，使用负数 | 资金流和净值口径 |
| turnover_one_way | 当期买卖绝对名义金额之和 / (2 × 参考 NAV) | 参考 NAV 时点、跨日持仓处理 |
| gross_bp_per_unit_exposure | 10000 × 按日计算的毛损益 / 当日建仓总名义敞口，再按已声明方法汇总 | 分母定义、零敞口处理、有效天数、日等权或资本加权方法 |
| breakeven_cost | 在冻结订单与成交路径上，使净累计收益归零的费率或成本金额 | 费用模型、买卖边、数量和单位 |
| dsr | 指定 Sharpe 口径下的多重试验调整概率 | N 来源、sigma 来源、偏度、峰度、频率 |
| pbo | 选择流程在指定 CSCV 方案下的退化比例 | 策略矩阵、分块、选择函数、切分策略 |

标准 Sharpe 的默认无风险日收益为 0，场景可显式配置其他口径。历史指标导入保留原名和定义，映射时保存 conversion_ref。禁止将 legacy 指标直接传入要求标准算术 Sharpe 的新审计。

### 结果示例

以下数字仅展示数据结构，未代表任何实际策略结果。

```json
{
  "result_id": "res_example",
  "experiment_id": "exp_example",
  "accepted_attempt_id": "attempt_example_1",
  "metrics": {
    "net_cagr": {"value": 0.012, "unit": "ratio", "definition_ref": "cagr_v1"},
    "arithmetic_sharpe": {"value": 0.21, "unit": "ratio", "definition_ref": "sharpe_daily_v1"},
    "max_drawdown": {"value": -0.18, "unit": "ratio", "definition_ref": "mdd_v1"}
  },
  "manifest_artifact_id": "artifact_manifest_example",
  "result_hash": "illustrative_hash",
  "scope": {
    "scenario_version_id": "scn_example_v1",
    "data_snapshot_id": "data_example_v1",
    "sample_segment_ref": "development_validation_v1",
    "code_ref": "code_example_v1",
    "execution_model_ref": "execution_example_v1",
    "cost_model_ref": "cost_example_v1",
    "policy_version_id": "policy_example_v1"
  }
}
```

## 工件 manifest

manifest 至少保存 schema_version、项目与实验标识、attempt、输入哈希、所有依赖版本、随机种子、环境与依赖锁、启动命令、开始与结束时间、指标定义、输出文件相对路径及 SHA256、日志引用、样本暴露与执行精度声明。

目录建议为 `artifacts/agent_platform/<project_id>/<experiment_id>/<attempt_id>/`，包含 manifest.json、metrics.json、代码快照、日志和所需的 parquet / csv。临时结果位于 attempt 专属 staging 目录，发布后禁止原地覆盖。敏感数据按资源授权决定可导出的内容。

## 产品 API 与事件流

| API | 语义 |
|---|---|
| POST /projects | 创建草稿 |
| POST /projects/{id}/scenario-versions | 新建场景版本 |
| POST /projects/{id}/preflight | 执行预检并保存报告 |
| POST /projects/{id}/start | 检查 ready、冻结引用并启动 |
| POST /projects/{id}/pause | 请求收敛至 paused |
| POST /projects/{id}/resume | 对账后恢复检查点 |
| POST /projects/{id}/cancel | 取消并结清在途任务 |
| POST /projects/{id}/hints | 保存 Hint 及应用范围 |
| GET /projects/{id}/graph | 读取授权图投影 |
| GET /projects/{id}/experiments | 查询与比较实验 |
| GET /candidates/{id}/gates | 返回政策、检查项、状态与证据 |
| POST /candidates/{id}/review | 请求门禁评价与入围 |
| GET /projects/{id}/events | 带游标的 SSE 事件流 |

事件至少包含 event_id、project_id、sequence、event_type、occurred_at 和 payload_ref。sequence 在项目内递增，前端按 event_id 去重，断线后从 Last-Event-ID 补齐，游标过期时重新读取快照。

active 发布事务校验当前候选版本、全部适用检查、证据哈希、终端留出和政策版本，并写入 Verdict 与 outbox。版本冲突返回 409，已有相同判决返回原 verdict_id。
