# AI 研究 Agent 框架调研：Cairn × ARTEX × RD-Agent × AlphaAgent

> 这份文档回答一个问题：**这四个自主研究型 Agent 框架，能不能融入 FactorResearch 的因子研究工作流？**
> 结论先行：**能**。推荐路径是「Cairn 的图式搜索内核 + AlphaAgent 的评估躯体 + 本工作台七道门审计当终审」，
> 一周级可出 PoC；RD-Agent 作为终局回测信号的升级件，ARTEX 作为产品化形态的备选。
>
> 调研日期：2026-12-11。方法：四仓库 README 精读 + GitHub API 元数据 + 三个子代理对代码库的深潜
> （浅克隆至临时目录，未污染本仓库）+ Cairn 两份设计规范（server-protocol / dispatcher-design）逐条核对。
> 局限：**未实际部署运行**；stars 等元数据是调研当日快照。

---

## 0. 一句话结论

| 项目 | 它是什么 | 在融合里扮演什么 |
|---|---|---|
| **Cairn** | 通用状态空间搜索引擎（黑板 + 事实-意图图），渗透域验证过 | **搜索大脑**：多智能体协作搜索 + 全程可审计因果图 |
| **ARTEX** | 同一思想的产品化：AI 自主渗透系统（双图 + 工业设施） | 产品化形态参考（UI/多任务/人在环路），换域成本最高 |
| **RD-Agent** | 微软数据驱动 R&D 自动化框架（因子/模型自进化闭环） | **终局回测执行器**（Qlib 组合级 ARR），提议层可被替换 |
| **AlphaAgent** | A 股因子基础设施：面板 + DSL 因子库 + 秒级确定性评估 | **评估躯体**：廉价、确定、无前视的因子评分与查重入库 |

核心洞察：Cairn/ARTEX 证明了「图式多智能体搜索」在渗透域有效；RD-Agent/AlphaAgent 证明了量化域
「假设→实现→评估→反馈」的自动化。**量化域现在缺的恰恰是前者的搜索内核**——RD-Agent 的提议层是
硬编码启发式，AlphaAgent 的挖掘循环是扁平工具循环。融合 = 把搜索大脑接到评估躯体上。

---

## 1. 元数据快照（2026-12-11）

| 仓库 | Stars | Forks | 语言 | 许可证 | 最近推送 | 定位 |
|---|---|---|---|---|---|---|
| [oritera/Cairn](https://github.com/oritera/Cairn) | 7,126 | 1,704 | Python | AGPL-3.0 | 2026-09-07 | 通用 AI 状态空间搜索引擎，首个验证域为自主渗透 |
| [RuoJi6/ARTEX](https://github.com/RuoJi6/ARTEX) | 3,626 | 2,110 | Go | AGPL-3.0 | 2026-12-09 | AI 自主渗透测试系统；Fork 自 Autumn-27/ARTEX，ChainReactors 维护 |
| [microsoft/RD-Agent](https://github.com/microsoft/RD-Agent) | 15,698 | 2,109 | Python | MIT | 2026-12-10 | 数据驱动 R&D 自动化框架（R 提想法 / D 实现） |
| [RndmVariableQ/AlphaAgent](https://github.com/RndmVariableQ/AlphaAgent) | 447 | 80 | Python | 代码开源* | 2026-07-03 | A 股多因子研究框架（面板 / DSL / 评估 / LLM 挖掘） |

\* AlphaAgent 仓库未标 license；README 声明代码开源、行情与财务数据源自 Tushare Pro，数据包再分发须遵守 Tushare 条款，仅限研究用途。

---

## 2. 四个项目

### 2.1 Cairn — 通用状态空间搜索引擎

#### 定位

> "It defines no roles, no workflows. Given an origin and a goal, it searches for a path through an unknown state space."
> （README）——渗透、漏洞研究、数学证明、CTF 都属于「起点明确 + 终点明确 + 路径未知」的一类问题，
> Cairn 为这类问题而生，渗透测试只是它第一个被验证的域。

#### 原理：黑板架构（Blackboard Architecture）

- **三个原语**：
  - `Fact`：板上已确认的客观结论，**只增不改**，永久保留；
  - `Intent`：声明但尚未执行的探索方向；在图上是一条**超边**（`from` 可为多个 Fact，共享一条意图指向一个结论 Fact）；
  - `Hint`：人工在任何时刻注入的策略输入，Agent 下次读图时吸收。
- **协作方式 = Stigmergy（信息素机制）**：Agent 之间不直接通信、没有固定角色、没有信息孤岛；
  每个 Agent 跑 OODA 循环（读全图 → 判断 → 声明意图 → 执行 → 写回 Fact）。图同时是知识库与推理路径的审计日志。
- **状态变化的表达**：Fact 只增不改——"shell 断了"作为新 Fact 追加，时序本身携带状态信息，不修改历史。

#### 引擎架构与任务闭环

```
Cairn Server（FastAPI + SQLite，端口 8000）   ← 只维护图一致性，不做任何推理
        ▲ Read/Write API
Cairn Dispatcher                              ← 读图、调度任务、管理容器、唯一协议写者
        ├── Bootstrap：项目初始态，直接尝试解题（产出 fact + complete）
        ├── Reason：读全图，判目标是否达成 / 下一步探索什么（complete | 新 Intents | 空转）
        └── Explore：认领一条 Intent，执行并产出一个 Fact 结论
        ▲ 每项目一个 Worker 容器，内含多个并发 Agent Worker
```

- **调度是纯图状态驱动的轮询**：初始态（仅 origin+goal）→ bootstrap；图有变化（新 fact/hint 或
  open intents 归零）→ reason；否则领取最新未认领 Intent → explore。
- **一致性状态机在服务端**：active 项目才允许写（403）、Intent 认领互斥（409）、心跳超时清空 worker、
  conclude 原子落定、`complete`→`completed`、**`reopen`** 撤销完成态继续。
- **并发与成本控制**：三级并发上限（全局 `max_workers` / `max_running_projects` / `max_project_workers`）、
  每任务超时 + 双阶段 conclude 收尾（主阶段超时后用同一 session 要求"只输出已确认结论"抢救事实）、
  reason 单次产出 Intent 数上限（`max_intents`）。**无 token/金额级预算**（需要自己加轮次上限）。
- 已知限制：**单 Dispatcher 实例假设**（个人研究够用，多机调度需改）。

#### Worker 契约 = 换域的唯一接口（关键）

Agent 不是协议参与者："Worker 只接收 prompt、返回结构化 JSON，Dispatcher 决定如何写图"。接口只有一条：

- **输入**：markdown 提示模板渲染的纯文本；全图 YAML 快照写入容器内文件、prompt 里引用路径（不塞进上下文）。
  占位符固定：reason=`{graph_yaml}{fact_ids}{open_intents}{max_intents}`，explore=`{graph_yaml}{intent_id}{intent_description}`，
  bootstrap=`{origin}{goal}{hints}`。
- **输出**：唯一 JSON 对象（宽松手写 schema 校验）：
  `{"accepted":true,"data":{...}}`——reason 给 `complete{from[],description}` 或 `intents[]` 或空；
  explore 给 `description`（即新 Fact 全文）；bootstrap 给 `fact + complete`。
- **工具即环境**：无工具注入。Worker 是编码型 Agent（后端：Claude Code / Codex / Pi，另有 mock driver 用于协议联调），
  能力完全取决于容器/宿主机环境里的 shell 与命令。

#### 域耦合度评估（代码实证）

| 层 | 通用 / 绑定 |
|---|---|
| server（模型 / SQLite / 一致性路由） | **100% 通用**——grep 验证引擎源码零安全域词汇 |
| dispatcher（调度 / 任务 / 契约 / 解析） | **100% 通用** |
| `prompts/default/*.md` 提示模板 | 通用骨架，仅 2 处 CTF 举例 |
| `container/Dockerfile` | **重度绑定**：Kali + nuclei/impacket/chisel/ysoserial + TSEC |
| `container/AGENTS.md` + `tsec-actions` skill | **重度绑定**：渗透作战指南、flag 提交 |
| `dispatch.yaml` 的 env | 安全域（`TSEC_SERVER_HOST` 等），但配置结构本身通用 |

**结论**：安全域假设全部被封存在可替换的「容器镜像 + 提示文本 + env」三层里，而 `prompt_group`、
镜像可换、local 模式、`common_env` 恰好就是官方预留的换域接缝。**换域 = 换提示组 + 换执行环境，引擎代码 0 行改动。**

#### 战绩与应用场景

- 腾讯云黑客松 AI 渗透挑战赛（第 2 届，610 队 / 1,345 人）：**54/54 唯一全解（AK）**，总排名第 3；
  赛前从未整机测试、零 MCP、零 RAG、零预定义角色。
- 应用场景：自主渗透、CTF、漏洞研究、安全评估；作者定位为通用问题求解引擎。

#### 许可证

AGPL-3.0（个人与教育使用）；商用闭源需联系作者购买商业授权。协议本身无专利，**自行重实现
Fact/Intent DAG + 认领/结论/complete 状态机只需几天**（设计规范公开）。

---

### 2.2 ARTEX — 同一思想的工业化产品

#### 定位

AI 自主渗透测试系统：Go 单体后端（内嵌 Next.js 前端）+ PostgreSQL，LLM 多 Agent 由
[`norma`](https://github.com/Autumn-27/norma) SDK 驱动（agentcore/tool/permission/harness/memory/transcript）。
README 明确**引用了 Cairn 作为参考**——两者同源同脉：Cairn 是最小通用内核，ARTEX 是重工业化的领域应用。

#### 双图架构（核心资产）

- **资产图（Asset Graph，全局共享真值库）**：节点 `root_domain/subdomain/ip/service/app/endpoint`，
  父子关系与去重键全部由代码计算（partial unique index + `ON CONFLICT` 幂等 upsert），agent 只提交原始信息。
- **探索图（Exploration Graph，每任务独立的推进链）**：节点 `goal/intent/fact/finding/hint/digest`（digest 为冷节点压缩），
  payload 为自由 JSONB；边 `spawns/derived_from/yields/proves/covers` 构成血缘链；
  **锚点表 `exploration_anchors(node_id, asset_id)`** 把探索方向锚定到具体资产，支撑"资产测试覆盖度"视图。
- 边沿驱动 + 每任务一轮计数器（`round_no`）、frontier 按 `priority` 排序、每种节点有自己的状态机
  （intent: open→running→done/blocked/exhausted；goal: open/met/abandoned；fact: confirmed/dismissed/origin）。

#### 引擎闭环（可泛化部分）

- 每任务一个 plannerLoop：图变化通知（800ms debounce 合并）+ 心跳 timer 双触发；
- planner 判态势、只在有未覆盖新方向时派 Intent 进 frontier；worker goroutine 用
  `UPDATE ... WHERE state='open'` 原子 CAS 认领，执行后写回 fact/asset/finding，唤醒 planner——直到 `prove_goal`。
- **两个自主性机制**：
  1. **worker 间过程级信息交换**（`search_all_worker_traces(q)` / `get_worker_trace`）——执行过程中的
     有价值观察不必写成正式 fact 也能被后续 worker 检索复用；
  2. **planner 跨唤醒持久共享的 todolist（TodoStore）**——多步依赖链（发现注入点→拿凭据→横向→提权）
     只记录一次、按依赖逐步派发，不重复不错序。
- 无 open goal 时走纯 Go 逻辑直接判 frontier 抽干，不烧 LLM。

#### 工具层与人在环路

- Worker 工具：`record_fact` / `record_intelligence` / `insert_assets` / `add_finding` / `list_assets` /
  `search_all_worker_traces` / `get_worker_trace` / `node_detail` + norma 通用工具（Read/Write/Edit/Bash/WebFetch…）。
- Planner 工具：`add_intent` / `prove_goal` / `goal_met` / `kill_work` / `steer_work` / `add_finding` /
  范围与资产查询。MainAgent 工具：`add_hint` / `set_goals` / `set_constraints` / `steer_work`（人机协同面）。
- **提示词全部 DB 可编辑**（agent_prompts 表 + 版本）；tools 表可改描述/schema/默认值（handler 在代码）；
  `customtool.go` 支持 command/Python/HTTP 三类自定义工具；MCP 客户端接入外部服务。
- 工业设施：guard/intercept 审批门、出口黑名单、MITM 流量录制、sandbox、代理池、skills 目录、
  **MCP 服务端**（`/mcp`，工具：list_tasks/get_task_graph/spawn_task/pause_task/resume_task/add_task_hint，
  Bearer 令牌 + 权限范围 + 调用审计）、REST + SSE 实时活动流、内嵌 Web UI、备份迁移与在线升级。

#### 域耦合度评估（对照 Cairn）

| 部分 | 结论 |
|---|---|
| 引擎闭环（plannerLoop/workerLoop/claim/debounce/心跳/暂停） | **几乎零渗透色彩，可直接复用** |
| 探索图 schema（goal/intent/fact/finding/hint，JSONB 自由 payload） | **通用**，prove_goal 收官机制通用 |
| Agent 目录/提示词版本/工具绑定、MCP/REST/SSE、TodoStore、kill/steer | **通用** |
| assets 表 type 枚举、去重索引、company_scope/task_scope 的 kind | **必须整体替换**（换成数据集/股票池/字段/因子域） |
| findings/retests/case-review/coverage 表 | **必须替换**（换成因子评估/IC/分层/回测记录） |
| insert_assets / add_finding / 渗透 skills / goals-planner-worker 内置提示词 seed | **内容换，机制复用** |
| guard/intercept 出口黑名单、traffic MITM | **保留机制，规则换成"禁前视/禁未来数据/只读行情"** |

#### 应用场景与许可证

- 应用场景：渗透测试/攻击面管理自动化产品；对我们是"如何把图式搜索内核包装成多租户运营系统"的参考实现。
- 许可证：AGPL-3.0（fork 自 Autumn-27/ARTEX，ChainReactors 维护），商用需商业授权。

---

### 2.3 RD-Agent — 数据驱动 R&D 自动化框架

#### 定位与战绩

微软开源（MIT）。"R 提想法 + D 实现"的通用 R&D 自动化：因子挖掘、模型挖掘、研报自动读与实现、
Kaggle、LLM 微调（FT-Agent）等场景。量化场景 RD-Agent(Q)（arXiv 2505.15155）：成本 <10 美元，
达到基准因子库约 **2× ARR、少用 70% 因子**；同时是 MLE-bench 上排名第一的 ML 工程 Agent。

#### RDLoop 六阶段与组件注入点（对接的关键面）

`rdagent/components/workflow/rd_loop.py` 的状态机：**propose → exp_gen → coding → running → feedback → record**。
全部组件经**环境变量类路径注入**（`app/qlib_rd_loop/conf.py`）：

```
QLIB_FACTOR_SCEN / QLIB_FACTOR_HYPOTHESIS_GEN / QLIB_FACTOR_HYPOTHESIS2EXPERIMENT
QLIB_FACTOR_CODER / QLIB_FACTOR_RUNNER / QLIB_FACTOR_SUMMARIZER
```

→ **外部搜索引擎只需实现 `HypothesisGen` 类并改一个环境变量，即可替换提议层而保留实现/执行/反馈全链路。**

#### 关键组件

- **提议器**（`scenarios/qlib/proposal/factor_proposal.py`）：从 `trace.hist` 拼上下文；其 RAG 字段是
  **硬编码课程式启发式**（前 15 轮"先试最简单因子"，之后"转高 IC/机器学习类"）——最宜被外部规划器取代。
- **实现层 Co-STEER**（`components/coder/factor_coder/evolving_strategy.py`）：对每个 FactorTask 检索
  相似成功/失败知识，LLM 写 `factor.py`，执行重试上限 10 次。
- **执行层**（`scenarios/qlib/developer/factor_runner.py`）：新因子与 SOTA 因子拼接、按截面相关性 >0.99 去重、
  写 `combined_factors_df.parquet`，在 Qlib Docker 里回测；结果经 `read_exp_res.py` 从 mlflow recorder 导出 `qlib_res.csv`。
- **反馈契约**（`developer/feedback.py`）：只比较 `IMPORTANT_METRICS = [IC, 年化超额（含成本）, 最大回撤]`，
  把 current vs SOTA 差异喂给 LLM，JSON 返回 Observations / Feedback / New Hypothesis / Replace Best 决策。
  **决策由 LLM 而非规则给出**——外部搜索器可复用同一契约、把 decision 换成自己的价值函数。
- **Trace 本身是 DAG**（`core/proposal.py`）：`dag_parent` / `current_selection` / `CheckpointSelector`（任意节点分叉回溯）、
  `get_sota_hypothesis_and_experiment`——分支/合并/检查点原语已具备，是图搜索最自然的挂载面。
- **bandit**（`scenarios/qlib/proposal/bandit.py`）：用 `Metrics(ic, icir, rank_ic, rank_icir, arr, ir, mdd, sharpe)`
  向量做因子/模型双臂选择——现成的多臂搜索策略，可换成图搜索。
- LLM 抽象：litellm 后端；停止条件 `step_n/loop_n/all_duration`；UI 三层（Vue + FastAPI + Streamlit）。

#### 弱点（= 融合机会）

提议是硬编码启发式、决策靠 LLM 拍板、反馈只看三个 Qlib 指标。**搜索智能是它的短板，执行与回测是它的长板。**

---

### 2.4 AlphaAgent — A 股因子基础设施

#### 数据层

Tushare 构建 **CSI1000（ZZ1000）并集**日频面板：2015-01 ~ 2026-06，约 2,757 只、620 万行。
输出列含 OHLC 与后复权 `adj_*`、13 个 daily_basic 列（turnover/pe/pb/dv_ratio…）、
`ret/vwap/adj_vwap` 及**无前视标签**：`label_1d/10d/20d_close_to_close`（T+1 收盘 → T+N+1 收盘），
1d 适合价量因子、10d/20d 适合基本面因子。面板与原始缓存不进 git（开源数据包或 Tushare token 两种获取方式）。

#### DSL 因子体系

- 语法（pyparsing）：变量 `$close`（可带频率后缀 `@1w`）、四则与比较运算、`&& ||`、三元 `? :`。
- 算子库：时序（DELTA/DELAY/TS_PCTCHANGE/EMA/WMA/SMA/TS_MIN/TS_MEAN/TS_STD/SLOPE…）、
  截面（RANK/CS_ZSCORE/CS_DEMEAN/CS_WINSORIZE/CS_BUCKET/CS_NEUTRALIZE）、筹码分布（CHIP_*）；
  另有 `catalog.md` 自动生成给 LLM 的算子目录。
- 物化：float32 numpy **memmap 因子库**（按因子存储 + 抽样摘要矩阵），表达式以 `.dsl` 文本进 git
  做团队同步；入库管线 = DSL 求值 → 对齐 → 1%/99% clip → 按策略算指标 → 写 memmap 与注册表。

#### 评估层（融合的"廉价仿真器"）

`factor/metrics.py` 纯函数式、**毫秒~秒级、不依赖 LLM**：coverage、逐日截面 Pearson IC、
Spearman RankIC、ICIR、lag-1 截面自相关、十分组均值单调性、MLS-FMB；`evaluate_on_panel(values, panel, label_col)`
即取即用，`eval_factor.py --report` 出报告。**这是外部搜索器理想的低成本反馈信号。**

#### 挖掘 agent（可选）

OpenAI 工具调用循环（`run_trajectory`：max_turns=16、每轮 ≤8 次调用、4 线程、≥3 轮工具调用后才允许停，
全程 JSONL 轨迹）。只有三个工具：`eval_on_train_set`（2018-2020）、`eval_on_val_set`（2021-2023，
带 expected_sign 泛化校验）、`submit_factor`（写 `.dsl` + 注册表，查重 = 与已有因子相关性 `max_cs_corr=0.8, top_k=3`）。
保留门槛硬编码（`mining/prompts.py`）：|IC|≥0.005、|ICIR|>0.1、lag-1 自相关 >0.6、coverage>0.9、
月度 IC 正占比 >0.7、十分组单调、MLS-FMB 过 p25（阈值按已入库因子校准）。

与 RD-Agent **零耦合**；AgentScope 变体只是流式外壳，工具语义相同。

---

## 3. 四者关系图谱

```
Cairn ──(思想源头)──> ARTEX          ← 同一血脉：目标-意图-事实图搜索
  │                        │
  │ 最小通用内核             │ 工业化产品（双图 + UI + 运营设施）
  │ 换域成本最低             │ 换域成本最高（资产图/报告体系要重写）
  ▼                        ▼
        (可替换的搜索/编排层)
              │
              ▼
RD-Agent ──────────────  AlphaAgent
  │ 长板：Co-STEER 编码、        │ 长板：A 股面板、无前视标签、
  │ Qlib Docker 回测、Trace DAG  │ DSL→memmap、秒级确定性评估、查重注册
  │ 短板：提议是硬编码启发式      │ 短板：挖掘循环扁平、无搜索结构
```

---

## 4. 融合可行性分析

### 4.1 概念映射表（搜索引擎语言 ↔ FactorResearch 语言）

| Cairn/ARTEX 概念 | 因子研究映射 | 落地位置 |
|---|---|---|
| Project（origin + goal） | 一次因子立项：origin = 数据/股票池/标签口径；goal = 立项验收标准 | `research/<新项目>/idea.md` 的机器可读版 |
| Fact | 一条已复现的实证结论（"反转因子 val 集 IC=0.045，t=3.2，正交化后 ICIR 保留"） | 试验记账（`result/` 结论的增量式版） |
| Intent | 一条待验证假设方向（"测波动率缩放动量""对市值正交后重测"） | 假设分支，防止重复劳动 |
| Hint | 研究员约束注入：**三条铁律、PIT/前视禁令、正交化要求** | 项目创建时写入，不可被 Agent 覆盖 |
| complete / reopen | **七道门审计**：过门 = complete，驳回 = reopen 继续 | `overfitting_controls.md` 的审计即终审官 |
| Asset Graph（ARTEX） | 数据目录图：数据集/股票池/字段/已入库因子（全局真值库） | 相当于 registry + factor_zoo 的图化 |
| worker 过程检索（ARTEX） | 复用别人执行过程里的观察，不必等正式结论 | 团队协作的"过程知识" |
| planner todolist（ARTEX） | 多步依赖研究链（构造数据→算因子→正交→组合回测）逐步派发 | 研究流程的阶段依赖 |
| guard/intercept 约束 | 禁前视、禁未来数据、只读行情（task_constraints 机制通用） | `pit_policy.md` 的运行时强制版 |

### 4.2 方案 A：Cairn 搜索大脑 × AlphaAgent 评估躯体（推荐，可行性最高）

- **做法**：
  1. Cairn 引擎零改动，写一组 `quant/` 提示词组（`prompt_group` 切换），约定 Fact 粒度
     =「因子 + 指标 + 数据集 + 窗口 + PIT 状态」，大结果落文件、描述引路径（协议原生支持）；
  2. local 模式 worker 直接跑在本工作台环境（数据/回测工具都在宿主机），后端用 claudecode
     接现有模型（Cairn 示例配置自带 DeepSeek Anthropic 兼容端点写法）；
  3. 写一个**确定性目标评估器**（独立 consumer 小脚本，不碰引擎代码）：用 AlphaAgent 的
     `evaluate_on_panel` 产出 IC/RankIC/ICIR 等硬指标判 complete/reopen，替代 Cairn 目前
     "LLM 拍板"的完成判定；终局把七道门审计接进去——**过审计才 complete**；
  4. 项目 seed 时把三条铁律、禁前视要求写入 Hints。
- **成本**：提示词组 + 环境 1-2 天；确定性评估器 2-3 天；引擎代码 0 行。**总工期约 1 周出 PoC。**
- **收益**：多智能体并行因子搜索 + **全程可审计因果图**（哪个结论派生自哪个试验、哪个方向被证伪都留痕）
  + 人工 Hint 随时纠偏。这是本工作台"试验记账"诉求的自动化版本。
- **风险**：Fact 是自由文本（无结构化指标字段，靠提示纪律维持）；无 token 预算（自己加轮次上限）；
  单 Dispatcher 假设（个人研究够用）。

### 4.3 方案 B：Cairn 搜索层替换 RD-Agent 提议层（可行性中，接口干净）

- **做法**：实现 `HypothesisGen` 类路径注入（`QLIB_FACTOR_HYPOTHESIS_GEN=...`），由 Cairn 图驱动输出
  `Hypothesis` 六元组；保留 Co-STEER 编码器 + Qlib Docker 回测 + 反馈 JSON 契约；把搜索节点的
  分支/回退映射到 RD-Agent Trace DAG 的 `CheckpointSelector`。
- **收益**：终局信号从"因子 IC"升级为 Qlib 组合级回测（ARR/回撤），更接近实盘。
- **代价**：双循环双 DAG，必须明确单一事实源——建议「Cairn 图为主、RD-Agent 为执行与反馈提供者」，
  否则审计价值被稀释。适合 A 方案跑通后的第二阶段。

### 4.4 方案 C：ARTEX 换域改造成"量化研究运营台"（可行性中低，产品形态最完整）

- **做法**：资产图重建为"数据目录图"（数据集/股票池/字段/因子库），findings 表换成因子评估报告，
  guard 规则换成"禁未来数据/只读行情"约束，重写 DB 可编辑的提示词 seed。
- **代价**：Go 侧 schema + 工具 + 提示词都要动，三案中工程量最大（数周级）；它的价值在
  UI/多任务管理/人在环路/SSE 运营面，**搜索内核并不比 Cairn 强多少**。
- **适用**：未来要做团队共享的"因子研究运营平台"时值得；自用性价比低。

### 4.5 方案 D：全套杂糅（不推荐直接上）

Cairn 调度 + ARTEX 式双图 + RD-Agent 回测 + AlphaAgent 评估全部接上 = 集成噩梦。**先不做。**

### 4.6 推荐路线（两阶段）

| 阶段 | 内容 | 产出 | 工期 |
|---|---|---|---|
| **一（PoC）** | 方案 A：Cairn local 模式 + quant 提示组 + 确定性评估器（阈值化 complete/reopen） | 能自动并行搜因子、留因果图、受铁律约束的最小闭环 | 1-2 周 |
| **二（升级）** | 方案 B 接入 RD-Agent Qlib 回测作终局校验；评估器升级为 DSR/PBO/禁运审计 | 组合层验证过的因子搜索流水线 | 视 PoC 效果 2-4 周 |

### 4.7 风险与合规

1. **防过拟合（最重要的风险）**：LLM 驱动搜索 + 廉价 IC 评估 = 多重检验的天然放大器。
   终端门槛必须是带禁运/DSR 审计的硬门（complete 只能由确定性评估器发出），train/val 切分沿用
   AlphaAgent 语义。这正是"确定性评估器 + reopen 驳回"机制存在的意义。
2. **许可证**：Cairn 与 ARTEX 均为 **AGPL-3.0**（商用闭源需联系作者；自用研究不分发无碍）。
   RD-Agent 是 MIT；AlphaAgent 代码开源但数据受 Tushare 条款约束。若将来商业化，最干净路径是
   **自行重实现 Cairn 图协议**（Fact/Intent DAG + 认领/结论/complete 状态机，设计规范公开，几天工作量）。
3. **项目出身**：两个搜索引擎来自安全圈，README 自带合规免责声明；换到量化域后安全工具体系整个不装，
   风险面主要在"使用 AGPL 代码"本身而非功能。
4. **Cairn 已知短板**（对照 ARTEX）：事实自由文本无结构化查询、完成判定靠 LLM、无成本预算——
   方案 A 里用提示纪律 + 确定性评估器 + 轮次上限补齐。

---

## 5. 与本工作台现有资产的衔接

| 工作台资产 | 融合后的角色 |
|---|---|
| `docs/02_methods/overfitting_controls.md`（DSR/PBO/禁运） | **终审官**：确定性评估器的审计门，过门才 complete |
| `docs/01_architecture/pit_policy.md` | Hints/约束的默认内容：禁前视、PIT 口径 |
| `docs/02_methods/research_workflow.md`（立项→评估→归档） | 搜索 Project 的生命周期模板（origin/goal 的种子来源） |
| `docs/03_knowledge/factor_zoo.md` + `falsified.md` | 评估器的查重底库与"别再试"方向清单（Hint 注入） |
| `registry/` | 确定性评估器的入库落点（submit 动作） |

---

## 6. 附录

### 6.1 各仓库关键文件（深潜时核对过）

**Cairn**（`cairn/src/cairn/`）：
`docs/specs/server-protocol.md`（协议与设计哲学）、`docs/specs/dispatcher-design.md`、
`dispatcher/scheduler/loop.py`（调度/任务生成）、`dispatcher/tasks/{bootstrap,reason,explore}.py`、
`dispatcher/contracts.py`（Worker 输出契约）、`dispatcher/prompts/default/*.md`（域适配面）、
`dispatcher/workers/base.py` + `adapters/{claudecode,codex,pi,mock}.py`、`server/{models,db,services}.py`、
`container/Dockerfile`（安全域耦合所在地）。

**ARTEX**：`db/schema.sql`（双图落地）、`server/engine.go`（plannerLoop/workerLoop）、
`agent/{planner,worker,goals,tools,tools_insert,toolcatalog}.go`、`db/exploration.go`、
`server/mcp_server_tools.go`、`guard/guard.go`、`cmd/artex/main.go`。

**RD-Agent**：`rdagent/components/workflow/rd_loop.py`（六阶段）、`rdagent/core/proposal.py`（Trace DAG）、
`rdagent/app/qlib_rd_loop/conf.py`（组件注入点）、`rdagent/scenarios/qlib/proposal/{factor_proposal,bandit}.py`、
`rdagent/scenarios/qlib/developer/{feedback,factor_runner}.py`、
`rdagent/components/coder/factor_coder/evolving_strategy.py`。

**AlphaAgent**：`alphaagent/data/panel.py` + `core/types.py`（面板与无前视标签）、
`alphaagent/dsl/core/{parser,operators}.py`、`alphaagent/factor/zoo/zoo.py` + `factor/ingest.py`、
`alphaagent/factor/{metrics,report}.py`、`alphaagent/factor/mining/{loop,tools,prompts}.py`。

### 6.2 参考链接

- 项目仓库：[Cairn](https://github.com/oritera/Cairn) · [ARTEX](https://github.com/RuoJi6/ARTEX) ·
  [RD-Agent](https://github.com/microsoft/RD-Agent) · [AlphaAgent](https://github.com/RndmVariableQ/AlphaAgent)
- 论文/报告：[RD-Agent 技术报告](https://arxiv.org/abs/2505.14738) ·
  [RD-Agent-Quant](https://arxiv.org/abs/2505.15155) ·
  [RD-Agent(Q) 在线演示](https://rdagent.azurewebsites.net/)
- Cairn 复盘：[腾讯黑客松 AK 唯一队伍复盘](https://mp.weixin.qq.com/s/DlpEH7bVr0xi0VawPJs3XA) ·
  [从渗透测试到通用问题求解](https://mp.weixin.qq.com/s/2rEqFLvkxvYWM3gW170C2w)
- 上游：[Autumn-27/ARTEX](https://github.com/Autumn-27/ARTEX) · [norma SDK](https://github.com/Autumn-27/norma) ·
  [Qlib](http://github.com/microsoft/qlib)

### 6.3 证据等级与局限

- 元数据与目录结构：GitHub API 当日快照（会过期）。
- 架构与契约结论：基于代码深潜 + 设计规范逐条核对，置信度高；**未实际部署运行**，
  "一周 PoC"的工期估计基于接口分析而非实操。
- 量化效果数字（RD-Agent 2× ARR 等）引用自官方论文/README，未经本工作台独立复现。
- 更新：两个安全系仓库迭代很快（ARTEX 甚至在我调研期间的结构与旧文档就有出入），
  动手前以仓库当前 master 为准。
