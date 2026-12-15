# 架构与融合方案

设计稿 v0.1，2026-12-11。建议从原版 Cairn 的量化换域验证开始，围绕它构建领域控制器、工具服务和产品界面。

## 组件关系

```mermaid
flowchart TD
    U[研究者] --> UI[Web 工作台]
    UI --> API[平台 API]
    API --> C[研究控制器]
    C --> DB[(领域数据库)]
    C --> A[Cairn 适配器]
    A --> CS[Cairn Server]
    A --> D[Cairn Dispatcher]
    D --> W1[Worker 1]
    D --> W2[Worker 2]
    W1 --> T[量化工具服务]
    W2 --> T
    T --> E[评估任务执行器]
    E --> F[FactorResearch 适配器]
    F --> V[数据视图与策略仿真]
    E --> O[(证据工件)]
    E --> DB
    C --> G[七道门评估与判决]
    G --> O
    G --> DB
    DB --> S[事件同步与图投影]
    S --> CS
```

图中平台 API、控制器、工具服务和门禁均为拟建组件。Cairn 的实际接入方式在 M0 验证。Worker 通过受控工具访问量化数据，工具层负责开账、预算和权限校验。

## 组件职责

| 组件 | 职责 | 对外契约 |
|---|---|---|
| Web 工作台 | 场景编辑、进度、图、实验与判决 | 平台 REST 与事件流 |
| 研究控制器 | 生命周期、版本冻结、预算、收尾与恢复 | 项目命令与领域事件 |
| Cairn 适配器 | 创建项目、Hint、图引用、完成观察、reopen、运行实例管理 | 固定版本的上游协议 |
| Cairn Server / Dispatcher | 探索图与自身认领、推理及探索调度 | 上游原始契约 |
| Worker | 解释 Intent、提出假设、调用工具、解释证据 | 上游 JSON 输出与量化工具 |
| 量化工具服务 | 输入检查、数据范围、实验登记、任务提交 | [工具契约](04_contracts.md#量化工具接口) |
| 评估执行器 | 隔离执行、资源限额、结果及工件落盘 | 异步 job 与 attempt |
| 七道门服务 | 依政策核验检查项、冻结证据、生成 verdict | 版本化判决 |
| 同步服务 | outbox、Cairn 引用投影和差异对账 | event_id 与 graph_ref |

## 数据权威与持久化

| 数据 | 权威位置 | 其他位置的用途 |
|---|---|---|
| 场景、政策、候选版本、实验定义、预算 | 平台领域数据库 | 图中保存摘要和稳定引用 |
| Cairn Fact、Intent、Hint 与上游认领 | Cairn 数据库 | 平台保存引用及读取投影 |
| 测量指标、检查状态、判决 | 平台领域数据库与冻结结果 manifest | Cairn 中引用 result_id / verdict_id |
| 因子值、收益序列、订单、日志、代码快照 | 工件目录与校验和 | 数据库存储索引和访问范围 |
| 研究资源目录 | 平台版本化资源记录 | 现有 registry 通过适配器导入或导出 |
| 旧研究结果 | 原始研究目录与 manifest | 导入时注明历史来源及证据缺口 |

P0 建议将领域数据库使用 SQLite，放在本机 Linux 文件系统，启用外键和事务，并用单一写入服务提交预算与状态变更。Cairn 使用自己的数据库。Windows 界面通过平台服务访问文件与数据。多机、多项目写入与长期服务部署阶段依据负载迁移 PostgreSQL。

平台节点、边、资源引用可先采用关系表。边表达提出、派生、评估、反驳、替代与资源使用关系，语义限定为证据血缘。每条结论附场景、数据、样本、代码和政策作用域。

旧 `registry/factors.yaml` 与 CSV 试验账通过单写者适配导入导出。新平台的并发写入进入领域数据库，导出失败由同步状态标识并重试。

## Cairn 换域与完成语义

首版替换提示模板、Worker 执行环境与可用工具。量化 Worker 环境包含实际选择的编码 Agent 后端、数据视图客户端和工具 CLI。现有 Python 评估代码通过工具服务调用。具体 `prompt_group`、本地运行和容器配置在固定修订号下联调。

Cairn 的 bootstrap 与 reason 路径都可能调用 `client.complete`。平台监听该完成事件，将其解释为本轮探索的收尾请求，随后执行状态核对、待完成评估和门禁。平台状态仍由研究控制器管理。若需要继续探索，控制器在预算和新证据满足条件时调用 reopen，并回写继续原因。

上游完成之后进行检查并 reopen 属于事后协调。若产品后续要求上游 `complete` 自身携带门禁证明，需要在两个完成路径前增加钩子，或更换由平台授权的完成接口。这一改造由 M2 实测后决定。[完成路径](https://github.com/oritera/Cairn/blob/8e7e0ea67552383851dfcabfba0c4e9c8d007878/cairn/src/cairn/dispatcher/tasks/reason.py) · [bootstrap](https://github.com/oritera/Cairn/blob/8e7e0ea67552383851dfcabfba0c4e9c8d007878/cairn/src/cairn/dispatcher/tasks/bootstrap.py)

P0 建议仅运行一个活跃项目，由平台托管其 Dispatcher 运行实例。暂停先停止新的工具任务与调度入口，再收敛在途任务。适配器需要实测停止、重启与租约恢复，具体进程控制见[探索循环](03_search_loop.md#暂停恢复与异常)。

## 跨服务一致性

1. 评估完成后，先写工件到临时路径，校验后原子发布 manifest。
2. 同一领域事务内提交 result 索引、attempt 状态、预算结算和 outbox 事件。
3. 同步服务领取 outbox，把含 event_id、result_id 和作用域的摘要写入 Cairn。
4. 写入响应不确定时先查询并核对投影，再决定补写。上游可能存在重复摘要，领域结果按唯一 result_id 识别。
5. Cairn 已 completed 时，待同步事件留在平台队列，收尾或 reopen 后继续同步。

每个 Cairn 项目设置一个同步租约。平台崩溃后扫描未提交工件、未结算 attempt 与未确认 outbox。同步延迟显示在界面，门禁直接读取领域结果。跨数据库提交的恢复规则与验收见 [AC-04 和 AC-07](07_roadmap.md#验收用例)。

## 现有代码接入与差距

| 当前能力 | 接入位置 | 需要补齐或验证 |
|---|---|---|
| `rank_ic_series`、`newey_west_t`、`ic_summary` | 因子评估 | 样本、NW lag、覆盖率与指标版本 |
| `orthogonalize`、`retention_report` | 独立性 | 控制暴露时点、近零分母与符号处理 |
| `quantile_returns`、`long_short_spread` | 分层诊断 | 与可交易收益和成本口径对齐 |
| `composite`、`top_n`、`selection_overlap` | 策略构造 | 池版本、缺失值、可交易限制 |
| `backtest`、`equal_weight`、`summary` | 历史回归与初始基准 | 现有简化日频成本，需新建窗口执行与订单状态适配 |
| `perf`、`fragility_curve`、`block_bootstrap_metrics` | 稳定性 | 区分现有 CAGR/vol 指标与标准算术 Sharpe |
| `audit_panel`、`check_shift_version`、`check_truncation_invariance` | PIT 审计 | 声明检查、全权重和全因子截断对比、发布时间验证 |
| `log_trial` | 历史试验导出 | 当前 CSV 追加接口需由平台事务登记替代并发入口 |
| `deflated_sharpe`、`cscv_pbo` | 统计审计 | 试验族、真实选择历史、可解释 Sharpe 离散度 |
| `split_with_embargo` | 切分参考 | 标签事件重叠 purge 与拟合依赖追踪 |

对应代码位于[评估模块](../../src/factorlab/eval/)、[组合模块](../../src/factorlab/portfolio/)和[审计模块](../../src/factorlab/audit/)。PIT 方法见[仓库政策](../01_architecture/pit_policy.md)。

## 执行与数据边界

- Worker 仅挂载开发样本视图、代码工作区和已授权证据。终端留出数据由审计服务独立读取。
- 每个 experiment / attempt 使用独立工作目录，声明 CPU、内存、超时、网络和工件写入范围。
- 工具凭项目范围令牌校验场景、样本、允许字段与预算。服务端从冻结配置生成数据视图。
- 代码生成、开发集评估、审计执行使用不同能力凭据。Worker 的 shell 访问范围与挂载内容需要在 M0 实测。
- 任何外部代码、论文或 Agent 输出进入候选知识源时，记录来源，运行规则来自平台配置和接口校验。

## 上游复用与来源

下表修订号来自此前代码核查，实施时重新选择固定版本，记录依赖清单并运行接入测试。

| 项目及修订号 | 首版吸收内容 | 后续采用条件 | 许可证依据与处理 |
|---|---|---|---|
| Cairn `8e7e0ea67552383851dfcabfba0c4e9c8d007878` | 原版 Server、Dispatcher、图和 Worker 契约 | 完成、恢复、预算外围控制可验证 | AGPL-3.0，核对修改、分发与网络服务方式对应义务 |
| ARTEX `c556195791832f207986059bbac46abf7737696e` | 持久 Todo、过程轨迹、Hint 与产品交互设计 | 多步依赖或多场景运营确有需要 | AGPL-3.0，代码复用前核对适用义务 |
| RD-Agent `484776c211e4fbbeef03e0ec00d6bbee7362a4f4` | 单 Intent 的实现、运行、修复能力 | 证明优于现有 Worker 工具链 | MIT，保留适用声明 |
| AlphaAgent `b42cb397025510da44355db9dcf278304321f589` | DSL、算子目录、快速评估、去重设计 | 代码授权与数据条款明确后评估直接复用 | 核查时未找到标准 LICENSE，直接代码复用授权待明确 |
| OpenEvolve `e833158b1732a8cbad19eb1893212495ef9ff194` | 多样性与分层评估的设计参考 | 同预算基线证明探索效率提升 | Apache-2.0，直接复用时保留适用声明 |

商业模式确定时应复核各项目的实际许可证文本、依赖、修改与部署方式。实现公开协议的工作量、可用权利和产品集成义务需要分别核验。

### Cairn

量化接缝重点为 Worker 契约、调度循环和服务协议。首版技术验证必须覆盖 bootstrap 直接完成、reason 完成、Intent 认领、心跳过期和 reopen。[调度循环](https://github.com/oritera/Cairn/blob/8e7e0ea67552383851dfcabfba0c4e9c8d007878/cairn/src/cairn/dispatcher/scheduler/loop.py) · [Worker 契约](https://github.com/oritera/Cairn/blob/8e7e0ea67552383851dfcabfba0c4e9c8d007878/cairn/src/cairn/dispatcher/contracts.py) · [服务协议](https://github.com/oritera/Cairn/blob/8e7e0ea67552383851dfcabfba0c4e9c8d007878/docs/specs/server-protocol.md)

### ARTEX

参考资源与探索引用、过程检索和持久规划机制。量化资源可映射为数据集、字段、池、算子、候选与执行模型。按实际查询需求演进双图视图。[引擎](https://github.com/RuoJi6/ARTEX/blob/c556195791832f207986059bbac46abf7737696e/server/engine.go) · [数据库](https://github.com/RuoJi6/ARTEX/blob/c556195791832f207986059bbac46abf7737696e/db/schema.sql) · [Planner](https://github.com/RuoJi6/ARTEX/blob/c556195791832f207986059bbac46abf7737696e/agent/planner.go)

### RD-Agent

其提议器包含 LLM 推理、阶段提示和 Trace，具备因子与模型探索机制。集成时把一次指定实验的开发与执行封装为有界任务，平台保留研究方向、预算、试验族与发布决策。[RDLoop](https://github.com/microsoft/RD-Agent/blob/484776c211e4fbbeef03e0ec00d6bbee7362a4f4/rdagent/components/workflow/rd_loop.py) · [Trace 与提议对象](https://github.com/microsoft/RD-Agent/blob/484776c211e4fbbeef03e0ec00d6bbee7362a4f4/rdagent/core/proposal.py) · [量化提议](https://github.com/microsoft/RD-Agent/blob/484776c211e4fbbeef03e0ec00d6bbee7362a4f4/rdagent/scenarios/qlib/proposal/factor_proposal.py)

### AlphaAgent 与 OpenEvolve

AlphaAgent 的指标服务和 DSL 可指导低成本筛选与查重。其数据、标签和阈值需要按本平台场景重新校准。OpenEvolve 用于后续比较多样性保持与评估级联策略。[AlphaAgent 指标](https://github.com/RndmVariableQ/AlphaAgent/blob/b42cb397025510da44355db9dcf278304321f589/alphaagent/factor/metrics.py) · [评估服务](https://github.com/RndmVariableQ/AlphaAgent/blob/b42cb397025510da44355db9dcf278304321f589/alphaagent/factor/mining/service.py) · [OpenEvolve 数据库](https://github.com/algorithmicsuperintelligence/openevolve/blob/e833158b1732a8cbad19eb1893212495ef9ff194/openevolve/database.py) · [评估器](https://github.com/algorithmicsuperintelligence/openevolve/blob/e833158b1732a8cbad19eb1893212495ef9ff194/openevolve/evaluator.py)
