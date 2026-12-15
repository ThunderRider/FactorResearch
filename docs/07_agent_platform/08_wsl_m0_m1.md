# M0–M1 本地运行与验收

## Ubuntu 启动

在 WSL Ubuntu 的 Linux 文件系统中执行。脚本为评估服务和固定版本 Cairn 分别创建 Python 3.10、3.12 运行环境。已有 Miniforge 路径为默认值，也可以通过 `FACTOR_PLATFORM_PYTHON` 和 `CAIRN_PLATFORM_PYTHON` 指定解释器。

```bash
cd /home/pl_ubuntu/my_quantproject/FactorResearch
bash scripts/setup-platform-wsl.sh
export PYTHONPATH="$PWD/src"
py=.venv/factor-platform/bin/python
"$py" -m factorlab.platform serve
```

第二个 WSL 终端使用同一个 `PYTHONPATH` 和 `py`。状态和证据默认写到 `artifacts/results/agent-platform`。用全局参数 `--state /path` 启动独立项目实例，本地 Unix socket 路径需少于 108 字节。服务状态、数据库和工件留在 Linux 文件系统。

```bash
"$py" -m factorlab.platform preflight gtja191_historical_v1
"$py" -m factorlab.platform preflight mac_5m_preflight_v1
"$py" -m factorlab.platform evaluate_strategy gtja191_historical_v1 --key gtja191-replay
"$py" -m factorlab.platform evaluate_factor gtja191_development_v1 --factors gtja_001
"$py" -m factorlab.platform evaluate_strategy gtja191_development_v1 --factors gtja_001
"$py" -m factorlab.platform get_job "$job_id"
"$py" -m factorlab.platform get_evidence "$artifact_id" --out report.csv
"$py" -m factorlab.platform replay "$experiment_id" --key reproduce-1
"$py" -m factorlab.platform budget
```

提交返回 `job_id` 和 `experiment_id`。完成后，从 `get_job` 的 artifacts 取文件 ID。终端运行本地 JSON 接口示例。

```bash
"$py" -m factorlab.platform call evaluate_strategy '{
  "profile_id": "gtja191_development_v1",
  "idempotency_key": "single-001-negative",
  "candidate": {"factors": ["gtja_001"], "weights": {"gtja_001": -1}}
}'
```

本地 Worker 使用 `POST /v1/tools/{operation}`，请求体与 `call` 相同。令牌由服务生成，`--token-file` 可供仅持有 Worker 凭证的调用方使用。Worker profile 由操作者通过配置显式授予。调用可附 `project_id`、`scenario_version_id` 和 `sample_segment_ref`，服务检查与冻结引用的一致性。证据通过 artifact ID 查找，读取时重新校验 SHA-256。相同幂等键对应不同请求时返回 409，重复评估复用原 job。显式 replay 重新消耗一个 attempt，并保留原 experiment。版本校验需要相同输入快照、源文件和 Python 依赖。

## 数据口径与执行接口

| Profile | 适用范围 | 输出 |
|---|---|---|
| `gtja191_historical_v1` | 已暴露的 `mac + min` 历史面板 | 固定七门摘要、历史输出与逐文件对比 |
| `gtja191_development_v1` | 同一历史面板上的已登记字段、因子和选股对照 | IC、分层、覆盖率、正交或模拟组合证据 |
| `mac_5m_preflight_v1` | `mac` 复权 OHLCV 与 PIT 成分 | 文件哈希、观测交易日、逐日报价完整性和执行缺项 |

历史取价使用 30 分钟 bar 的均价代理，固定使用冻结切点的试验数 `N=1089` 和历史 DSR 默认 sigma。CSV 比较有序检查列、行数、空值、键和离散判定，浮点容差为 `atol=1e-12`、`rtol=1e-9`。文本比较统一行尾。面板文件若只有 LFS 指针，需要用 Git LFS 拉取对应的 Parquet 对象。历史输出中的组合门失败、DSR 的 sigma 缺口，以及 PBO 和截断重算未执行的状态分别记录。

新场景的执行接口输入为冻结的 `DataSnapshot`、PIT 池和交易日历版本、逐证券决策快照、买卖窗口和成本及资金模型。5 分钟 bar 采用右端标记。以 14:35–14:45 为例，完整窗口使用 14:40 和 14:45 两根 bar，决策字段按 14:30 的已知时点检查。成交模拟接入时记录每笔请求和成交的交易日、证券、方向、数量、时间、原始价格、费用、未成交原因和次日持仓。未能卖出的仓位延续至下一个可执行窗口，保存状态和原因。

拥有复权 OHLCV 时预检能够测量报价和正成交量覆盖。委托和成交仿真仍需要权威日历、供应商可见时间、证券交易状态、涨跌停、未复权价格、资金和分日期费用。当前 profile 阻断精确执行，只返回观测报价证据。从约 20 个观测交易日看到的报价完整性仅适用于该窗口抽样和池版本。

组合开发评估沿用既有的全换手成本代理。标准算术 Sharpe 与 CAGR/年化波动的历史比值分别保存，日均单边换手也是同口径估算。七道门摘要用于追溯现有证据，发布与真实终端留出由后续阶段实现。

## 故障恢复和 Cairn 验证

```bash
"$py" -m pytest tests -o addopts=
.venv/cairn-platform/bin/python -m pytest artifacts/cache/platform/cairn/cairn/tests

# WSL 需支持用户、挂载和网络 namespace。bwrap 取 Ubuntu 的 bubblewrap。
FACTOR_PLATFORM_CAIRN=1 \
FACTOR_PLATFORM_BWRAP="$(command -v bwrap)" \
FACTOR_PLATFORM_CAIRN_REPORT=artifacts/reports/agent-platform/cairn-integration.json \
"$py" -m pytest tests/platform/test_platform_cairn.py -o addopts=
```

原版 Cairn Server 和 Dispatcher 在独立测试库验证 bootstrap、reason、reopen 和租约过期。专用的确定性 Worker 通过 bubblewrap 仅获得 Python 运行时、Worker 令牌和工具 socket，使用合成面板完成一次评估与 Fact 回写。测试同时确认 Worker 读不到终端样本哨兵文件，工具拒绝请求并登记访问事件。Cairn 和平台继续各自持有数据库。生产 Worker、outbox 投影同步及恢复控制器在 M2 接入。Cairn 固定版本使用 AGPL-3.0，发布或对外部署的义务按实际分发和部署形态核查。 [上游许可证](https://github.com/oritera/Cairn/blob/8e7e0ea67552383851dfcabfba0c4e9c8d007878/LICENSE)

平台在原子发布工件后提交结果、预算和 outbox。重启时完整工件可补提交，破损工件进入 `quarantine`。验收测试覆盖并发去重、重放、耗尽预算、超时、样本越权和发布后落账前崩溃。attempt 计量包含失败、超时和中断，提交前拒绝的请求不扣减预算。
