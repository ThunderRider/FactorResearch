# 2026-12 · RQData 数据探查 → PIT 落盘 → 基本面初测

环境：`~/miniforge3/envs/rq`（rqdatac **3.3.2**，init 用 `wpqc_factor/config.yaml` 的 license/key）。
脚本：`fetch.py`（拉取+落盘）、`test_fundamentals.py`（初测）。

## 1. 数据端能拿什么（拿 `000001.XSHE` 实测）

接口清单与[文档](https://www.ricequant.com/doc/rqdata/python/stock-mod)一致；以下均为实测返回：

| 类别 | 接口 | 返回 | 实测（000001.XSHE） |
|---|---|---|---|
| 基础信息 | `all_instruments(type='CS')` | 22 列：行业/板块/上市日/状态/涨跌停规则等 | 5587 只 A 股 |
| 日行情 | `get_price(1d)` | open/high/low/close/volume/**total_turnover/num_trades/prev_close/limit_up/limit_down** | 31 行 |
| 分钟行情 | `get_price(1m/5m/30m)` | OHLCV+成交额+笔数 | 1m 480 行/2日，30m 16，5m 96 → **有分钟权限** |
| 换手率 | `get_turnover_rate` | today/week/month/year/current_year | 31 行 |
| 因子 | `get_factor` / `get_all_factor_names` | 因子名数千个（技术+财务+估值）；`market_cap` 可用 | market_cap 31 行 |
| **PIT 财务** | `get_pit_financials_ex` | 三大表 200+ 字段 + **info_date / if_adjusted / rice_create_tm**；`statements='all'` 含重述记录 | 2024q4–2025q2 11 条 |
| 行业 | `get_instrument_industry` / `get_industry` | 一级/二级行业 | 银行 |
| 一致预期 | `get_consensus_comp_indicators` | 69 列：PE/PB/PS/ROE/增速/目标价等 | 31 行 |
| 风格暴露 | `get_factor_exposure` | 42 列：10 个 Barra 风格 + 行业哑变量 | 31 行 |
| 描述子 | `get_descriptor_exposure` | 16 列：换手/杠杆/成长/E-P/B-P/波动等 | 31 行 |
| 集合竞价 | `get_open_auction_info` | 31 列：open/last/volume/turnover + 5 档买卖盘 | 31 行（9:25 可知） |
| 资金流 | `get_capital_flow` | buy/sell volume/value | 2 行 |
| 大宗交易 | `get_block_trade` | price/volume/turnover/buyer/seller | 2 行 |
| 异动 | `get_abnormal_stocks` | 全市场 743 行（含原因） | |
| 审计意见 | `get_audit_opinion` | 4 行 | |
| 财报预约披露日 | `get_forecast_report_date` | 8 行 | |
| 融资标的 | `get_margin_stocks` | 标的列表 | |
| 其他 | `get_dividend / get_holder_number / get_main_shareholder / get_leader_shares_change / get_buy_back / get_allotment / get_close_auction_info` | 该窗口内返回 None（部分需更长窗口/权限，未逐一排查） | |

## 2. 落盘（`data/curated/rq_pit/`，parquet + zstd，float32/category）

| 文件 | 内容 | 行数 | 股票数 | 时间 | 体积 |
|---|---|---|---|---|---|
| `financials_pit.parquet` | PIT 财务 13 字段 + `info_date`/`if_adjusted`/`rice_create_tm`，2022q1–2026q3 | 255,240 | 5,449 | info_date 2022-04-02~2026-12-15 | **12.8 MB** |
| `daily_extras.parquet` | `prev_close / limit_up / limit_down / num_trades` | 4,407,664 | 5,369 | 2023-06-01~2026-12-14 | **52.0 MB** |
| `open_auction.parquet` | `auction_open / auction_volume / auction_turnover`（9:25 集合竞价） | 4,397,245 | 5,361 | 2023-06-01~2026-12-14 | **34.7 MB** |

合计 **≈100 MB**（约 3.5 年 × 5300 只）；sha256 已写进 `data/MANIFEST.csv`。
**PIT 处理：**
- 财务：保留所有披露记录及 `info_date`，测试时按 **`info_date < 当日`** 截断（公告次日才可用，保守口径）；
- 日频字段（prev_close/limit）与集合竞价（9:25）为当日盘中可知，直接按日对齐；
- 没有丢弃时间戳列，未来可以换别的约定（如 `info_date <= 当日`）。

## 3. 基本面初测（PIT，min 池 1115，n≈856）

构造：每 (股票, 季度) 取**最早披露**一条；单季值 = 累计值差分；TTM = 连续 4 季单季和；
`merge_asof` 按 `info_date+1天` 对齐到日；市值用前一日收盘市值。
因子：`ep = TTM净利/市值`，`bp = 净资产/市值`，`sp = TTM营收/市值`，`cfp = TTM经营现金流/市值`，
`roe`，`gpm`，`lev = 总负债/总资产`，`rev_g / np_g`（TTM 同比）。

| 因子 | IC | NW t |
|---|---|---|
| **bp** | **0.03209** | **4.63** |
| sp | 0.02073 | 3.67 |
| cfp | 0.01694 | 3.29 |
| ep | 0.01678 | 2.79 |
| gpm | −0.00387 | −1.33 |
| roe | 0.00268 | 0.54 |
| np_g | 0.00206 | 0.75 |
| rev_g | 0.00191 | 0.39 |
| lev | 0.00108 | 0.37 |

**头部画像（V10 top4 vs 全池）：**

| | ep | bp | sp | roe | 亏损占比 |
|---|---|---|---|---|---|
| top4 | −0.0159 | 0.4398 | 0.4356 | −1.759 | **35.9%** |
| 全池 | 0.0150 | 0.5184 | 0.6324 | 0.0145 | 22.2% |

→ **V10 头部确实更"垃圾"**：亏损股占比 35.9%（全池 22.2%）、更贵（bp 0.44 vs 0.52）、
EP 为负、ROE 均值 −1.76（个别净资产趋近 0 的壳）。这与上一轮的画像（小市值/缩量/深跌）一致。

**快速融合（截面 z → 对 V10 残差化 → V10 + 0.25×残差，IC of composite）：**

| 加入因子 | 复合 IC | 基线 V10 0.07335 |
|---|---|---|
| **+bp** | **0.07593** | +0.00258 |
| +ep | 0.07461 | +0.00126 |
| +np_g | 0.07436 | +0.00101 |
| +roe | 0.07237 | −0.001 |
| +rev_g | 0.06775 | −0.0056 |
| +lev | 0.07208 | −0.0013 |

→ **BP/EP 有一点点增量**（+0.0026 / +0.0013 IC），但只测了 IC，**尚未过门 4 / 门 5**。

## 4. 下一步

1. 把 BP/EP 按标准门 4（保留率 + 置换噪声）和门 5（组合层、N=4/50、脆弱性）跑一遍；
   并看它能不能**修头部**（例如把亏损/高估的 top4 剔掉，或作为过滤条件）。
2. 用 `open_auction`（9:25 可知）做当日特征（竞价量比、竞价涨幅、竞价金额占比），
   用 `limit_up/limit_down` 做"涨停买不到/跌停卖不掉"过滤；
3. 一致预期（`get_consensus_comp_indicators`）和 Barra/描述子暴露可选拉取（体积大，需再筛字段）。
