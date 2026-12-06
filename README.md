# A Finder CLI

## 使用 uv

```bash
uv venv
uv sync
```

## 中文使用说明

- 适用场景：查看概览、选股结果、单票信号，以及批量同步沪深 300 区间数据
- 快速开始：完成 uv 环境初始化后，直接运行常用命令即可
- 数据同步：默认会断点续传，可通过参数控制并发、限速与重试策略
- 日志查看：同步过程中会在 logs/ 目录生成成功与失败记录

常用命令说明：

- overview：输出总体概览
- picks：输出选股结果，可用 --top 控制数量
- signals：查询单票信号，可用 --code 指定股票代码
- ma-picks：基于均线条件输出选股结果，可加 --ui 启动界面
- buy-signals：在沪深300中筛选买入信号股票，按推荐优先级排序
- sync-hs300-meta：同步沪深 300 元数据（代码、名称、行业、地区）
- meta：按股票代码查询元数据
- ui：启动 Textual 美化界面，可用 --top / --code / --db 控制展示
- plan：交易计划（paper-trade 纸面交易），子命令 `build` [--capital] [--backfill]
- linyuan-picks：林园策略选股，财务质量主导（连续5年毛利率>40% ∧ 扣非ROE>15%），过滤医药/中药/食品饮料/高端制造
- sync-fundamentals-history：同步历年财务到 fundamentals_history
- sync-industry：从 akshare 拉行业回填 hs300_metadata.industry
- sync-hs300-range：同步沪深 300 区间数据，常用参数：
  - --start / --end：同步起止日期
  - --db：输出数据库文件
  - --concurrency：并发请求数量
  - --rate：每秒请求速率
  - --retries：失败重试次数
  - --backoff：重试退避系数
  - --no-resume：不使用断点续传
  - --only-failed：仅重试失败记录
  - --gap-fill：补齐缺口数据
  - --retry-gaps：重试缺口数据

```bash
uv run a-finder overview
uv run a-finder picks --top 5
uv run a-finder signals --code 600519
uv run a-finder ma-picks --top 5
uv run a-finder ma-picks --top 20 --ui
uv run a-finder buy-signals --top 30
uv run a-finder ui --top 10
uv run a-finder ui --code 600519
uv run a-finder plan build --capital 100000            # 默认 10W，校验 5 档（5/10/20/30/50W）
uv run a-finder plan build --capital 50000 --backfill   # 用 5W 重建历史交易计划
uv run a-finder plan build --portfolio 10W              # 指定持仓组合 label（默认 default）
uv run a-finder plan build-all                          # 一次性生成全部 10 档 plan（默认今日）
uv run a-finder plan build-all --tiers 50000,200000     # 仅生成指定档位
uv run a-finder plan build-all --backfill --since 2025-01-01   # 回填历史全档 plan
uv run a-finder plan build-all --strategy linyuan       # 指定策略（默认 linyuan）
uv run a-finder sync-hs300-meta --db hs300.db
uv run a-finder meta --code 600519 --db hs300.db
uv run a-finder sync-hs300-range --start 2025-01-01 --end 2026-03-12 --db hs300.db
uv run a-finder sync-hs300-range --start 2025-01-01 --end 2026-03-12 --db hs300.db --concurrency 6 --rate 8 --retries 4 --backoff 0.6
uv run a-finder sync-hs300-range --start 2025-01-01 --end 2026-03-12 --db hs300.db --no-resume
uv run a-finder sync-hs300-range --start 2025-01-01 --end 2026-03-12 --db hs300.db --only-failed
uv run a-finder sync-hs300-range --start 2025-01-01 --end 2026-03-12 --db hs300.db --gap-fill
uv run a-finder sync-hs300-range --start 2025-01-01 --end 2026-03-12 --db hs300.db --retry-gaps
uv run a-finder linyuan-picks --top 20
uv run a-finder linyuan-picks --top 20 --dry-run
uv run a-finder sync-industry --db hs300.db
uv run a-finder sync-fundamentals-history --db hs300.db --concurrency 6 --rate 5

# 可转债策略（独立转债仓，不走 plan_builder）
uv run a-finder cb-picks --top 20 [--dry-run] [--weights a=0.5,b=0.25,c=0.25]
uv run a-finder cb-add 113059 --shares 50 --price 108.5
uv run a-finder cb-positions
uv run a-finder cb-alerts [--json]
```

日志输出：

```bash
logs/fetch_success.log
logs/fetch_failed.log
```

如果提示找不到 a-finder：

```bash
uv sync --reinstall
```

## 直接运行

```bash
python3 stock_cli.py overview
python3 stock_cli.py buy-signals --db hs300.db --top 30
```

## 买入信号筛选

`buy-signals` 在沪深300中筛出买入信号股票，并按推荐优先级排序：
买入信号数 → 策略优先级（均线突破 > 动量突破 > 回调买入 > MACD金叉 > RSI超卖）→ 20日动量。
**每个触发过买信号的策略至少保留 1 个名额**：否则优先级最低、动量天然为负的
RSI超卖 会在候选数 ≥ top 时被整天挤掉，页面看起来像「这个策略没有数据」
（2026-11-12 实测：4 只 RSI(14)<30 的票在 67 个候选里排 64~67，买入信号榜 0 条，
但信号其实已经触发）。

```bash
python3 stock_cli.py buy-signals --db hs300.db --top 30
```

## 数据源稳定性

- 成分股列表：Eastmoney `RPT_INDEX_COMPONENT`（`columns=ALL`）。
- 日K线：Eastmoney `push2his` 为主，腾讯 `fqkline` 前复权为自动备源。
- 重试：仅对网络类异常重试（指数退避 + 抖动），HTTP 4xx 不重试。

## 均线策略与回测

`ma_backtest.py` 输出均线选股结果并回测一年收益，支持参数寻优与稳健性验证：

```bash
python3 ma_backtest.py --db hs300.db --top 10 --days 240            # 默认策略回测
python3 ma_backtest.py --db hs300.db --top 10 --days 240 --tune     # 搜索回测参数
python3 ma_backtest.py --db hs300.db --top 10 --days 240 --walk-forward  # 滚动训练/验证寻优
python3 ma_backtest.py --db hs300.db --top 10 --days 240 --robust   # 固定留出 + 随机切分稳健性验证
python3 ma_backtest.py --db hs300.db --top 10 --days 240 --search-weights  # 搜索评分权重
python3 ma_backtest.py --db hs300.db --top 10 --days 240 --search-quota   # 搜索形态配额
```

当前固化策略（240 天回测窗口、沪深 300 中 297 只足历史股票）：

| 指标 | 结果 |
|---|---|
| 策略累计收益 | +67.90% |
| 超额收益 | +52.59% |
| 随机切分验证中位超额 | +32.18% |
| 正超额窗口占比 | 100%（10/10） |
| 平均仓位 | 80.59% |

关键参数：形态配额 突破 75% / 回踩 25% / 趋势 0%；趋势对齐深度 2；评分权重 `slope200=3.0`、`momentum20=200`、`momentum10=50`、`volume_bonus=12`。

## 区间同步一键运行

```bash
bash a-finder.sh sync-range
bash a-finder.sh sync-range 2025-01-01 2026-09-07 hs300.db --concurrency 6 --rate 8 --retries 4 --backoff 0.6
bash a-finder.sh sync-range 2025-01-01 2026-09-07 hs300.db --gap-fill
bash a-finder.sh sync-range 2025-01-01 2026-09-07 hs300.db --retry-gaps
```

## 元数据 + 行情一键更新

```bash
bash a-finder.sh sync-all
bash a-finder.sh sync-all 2025-01-01 2026-09-07 hs300.db
bash a-finder.sh sync-all 2025-01-01 2026-09-07 hs300.db --concurrency 6 --rate 8 --retries 4 --backoff 0.6
```

## 增量更新 + 选股一键运行

```bash
bash a-finder.sh sync-incremental
bash a-finder.sh sync-incremental hs300.db 20 ma-picks
bash a-finder.sh sync-incremental hs300.db 15 picks --limit 100 --log-level INFO
```

参数说明：

- 第 1 个参数：数据库路径，默认 `hs300.db`
- 第 2 个参数：选股数量 top，默认 `10`
- 第 3 个参数：选股模式，支持 `pick-history` / `picks` / `ma-picks`，默认 `pick-history`（写入 `daily_picks` 表供看板/静态站点使用）
- 第 4 个及之后参数：`picks`/`ma-picks` 模式下透传给对应 `a-finder` 子命令（如 `--limit`、`--log-level`）；`pick-history` 模式忽略

## 林园策略 / LinYuan

财务质量主导的选股策略：行业白名单 + 连续 5 年毛利率/扣非 ROE 双门槛。

| 维度 | 阈值 |
|---|---|
| 行业 | 医药生物 / 中药 / 食品饮料 / 机械设备 / 电力设备 / 汽车整车 |
| 毛利率（连续 5 年） | > 40% |
| 扣非 ROE（连续 5 年） | > 15% |

**数据底座**：先用 `sync-industry` 回填 `hs300_metadata.industry`，再 `sync-fundamentals-history` 拉历年财务指标到 `fundamentals_history`。两表缺一不可。

```bash
uv run a-finder sync-industry --db hs300.db                     # 一次性回填行业
uv run a-finder sync-fundamentals-history --db hs300.db         # 拉历年财务
uv run a-finder linyuan-picks --top 20                          # 跑林园策略
```

输出落在终端表格；`--dry-run` 仅打印候选不写库。

## 可转债策略 / Convertible Bond（独立转债仓）

与股票体系完全隔离：独立 `cb_` 前缀表、独立风控参数、不经过 `plan_builder`。转债整手为 **10 张（面值 100 元）**。

```bash
# 每日榜单：债底 40% / 股性 30% / 条款 30% 三组因子加权打分
uv run a-finder cb-picks --top 20
uv run a-finder cb-picks --top 20 --dry-run                  # 只打印不落库
uv run a-finder cb-picks --top 20 --weights a=0.5,b=0.25,c=0.25   # 调权重

# 持仓登记 + 退出预警（强赎/止损/回售/止盈）
uv run a-finder cb-add 113059 --shares 50 --price 108.5
uv run a-finder cb-positions
uv run a-finder cb-alerts
uv run a-finder cb-alerts --json
```

**因子构成**（每组内等权，缺失因子按剩余因子重新归一化，不填 0）：

| 组 | 权重 | 因子 |
|---|---|---|
| 债底防守 | 40% | 纯债价值保护、债现价、到期税前收益、信用评级、剩余年限 |
| 股性进攻 | 30% | 转股溢价率、平价度、跟涨弹性*、正股20日动量* |
| 条款风险 | 30% | 强赎触发距离、回售触发距离、下修次数 |

\* 跟涨弹性与正股20日动量第一期无数据源，**不参与计分**（B 组按剩余 2 因子）。

**硬性剔除**（风险闸门，命中即出局）：已公告强赎 / 强赎距离<3% / 评级含B·CC·C / 正股ST / 剩余规模<0.5亿 / 转股价值<60 / 债现价∉[80,200]

**风控**：单只上限15%、最多10只、止损-8%、止盈+20%、10张整手。
榜单附**入选理由**（自动）与**风险提示**（剩余规模偏小 / 转股价值偏低 / 已进入回售区）。

数据源：akshare `bond_zh_cov`（全市场清单）→ `bond_zh_cov_info`（单只条款，裸 6 位代码）→ `bond_cb_redeem_jsl`（强赎状态）。单源失败降级读当日快照，全失败告警。

**本期不做**：转债回测（历史行情无可靠全量源）、自动交易（只记录持仓+预警）、盘中盯盘。

## 交易计划 / Trade Plan

`plan build` 从 `daily_picks` 出发，按技术指标 + 风险预算生成当日 **paper-trade 纸面交易计划**，写入 `trade_plan` 表；持仓跟踪通过 `open_positions` / `trade_events` 自动串联，形成端到端的"选股 → 计划 → 持仓 → PnL"闭环。

### 资金档位（A 股 100 股一手）

| 档位 | 金额 | 档位 | 金额 |
|---|---|---|---|
| 5W  | 50,000 元  | 30W | 300,000 元 |
| 10W | 100,000 元（**默认**） | 35W | 350,000 元 |
| 15W | 150,000 元 | 40W | 400,000 元 |
| 20W | 200,000 元 | 45W | 450,000 元 |
| 25W | 250,000 元 | 50W | 500,000 元 |

5W → 50W 每 5W 一档共 **10 档**；CLI `--capital` 与 plan 页 btn-group 切换器同源。

按资金算股数采用向下取整的纯函数：

```
shares = floor(capital × size_pct / (price × 100)) × 100
```

不足一手的标的返回 0 股，UI 标记为 **"资金不足一手"**（跳过建仓，paper-trade 也不会模拟成交）。每只票独立算股数，**不做总仓缩放**——`params_hash` 包含 capital，换档重建会覆盖原 shares（`INSERT ... ON CONFLICT DO UPDATE`）。

非法档位（如 `--capital 999999`）回退到默认 10W；`--backfill` 会对历史日期重新生成 plan。

## Web 看板

Flask 后端 + Bootstrap/jQuery（CDN）单页看板，展示每日选股、涨跌表现与历史胜率统计：

```bash
bash a-finder.sh web start                    # 默认 http://127.0.0.1:8000
DB=hs300.db PORT=8080 TOP=20 bash a-finder.sh web start
```

- 日期选择：下拉框列出可用交易日，默认最新交易日（选股页取 `daily_picks`，计划页取 `trade_plan`）
- 「涨跌%」列：**榜单交易日当天的涨跌幅**（红涨绿跌），移动端卡片同步展示。优先用库里的
  `pct_change`；整天全 0 视为备源缺字段（新浪只给 OHLC/成交量），改用「收盘/前收盘」自算
- 「收益%」列：最新收盘价相对买入价的涨跌幅。**榜单日就是最新行情日时收益必然为 0**
  （买入价 == 当天收盘，还没有「之后」的收盘），这种情况显示「—」而不是 0.00%；
  看当日表现请用「涨跌%」列
- 「策略胜率统计」：基于 `pick_outcomes` 历史标注样本，展示每策略样本数/胜率/期望收益，及月度胜率趋势
- 「重算榜单」：不联网，仅重算 `daily_picks`（走 `pick_history.run_picks` 的 `do_sync=False`）
- 「同步行情并重算」：先增量同步沪深300行情再重算榜单（较慢，依赖网络）
- 交易计划页 `/plan`：顶部标题带 `paper` 徽标；筛选支持「含 failed」「只显示可建仓」两个复选框（后者按当前资金档位筛掉「0 股 资金不足一手」行）+ 「档位筛选（交集）」多选下拉（勾哪几档就只保留那些档位都能建仓的票，label 显示如「5W+10W」或「不限」）；表格列包含 **代码 / 名称 / 方向 / 策略 / 计划价 / 仓位 / 股数 / 止损 / 止盈 / RR / 状态 / 理由**；理由列折叠面板里附「各档股数 5W-50W」子表，每只 buy 票一次性展示 10 档位的可建仓股数（hold/exit 不渲染），方便跨档位选股；摘要卡显示资金档位 + 已用/现金/利用率（>100% 高亮红）+ 买入合计仓位与股数；点 5W/10W/15W/20W/25W/30W/35W/40W/45W/50W 按钮即时按当前资金重算每行股数与汇总；下方「持仓跟踪」展示 open_positions 的浮动盈亏与止损/止盈预期

## ETF 资金看板（已下线 / retired 2026-12-06）

原本有一个 `/etf` 页面复刻外部「重点 ETF 资金看板」（盘中分钟观测、放量信号对比、
日度资金全景、ETF 两融资金、主题分时五部分），数据由
`scripts/fetch_etf_dashboard.py` 抓外部看板快照落在 `data/etf/*.json`。

**已按用户要求整体下线**，与它一起移除的还有：

- 页面与路由：`/etf`、`/api/etf/*`（7 个端点）
- 资产：`templates/etf.html`、`static/js/etf-dashboard.js`、
  `static/css/etf-dashboard.css`、`static/vendor/echarts.min.js`（仅该页使用）
- 抓取器与数据：`scripts/fetch_etf_dashboard.py`、`data/etf/`
- 流水线：`a-finder.sh site` 的 ETF 抓取步骤与 `--no-etf`（5 步 → 4 步）
- 插件：`dsh-a-finder-sync` 的 `etf` 参数、状态行 ETF 段、`readEtfLatestDate`

**每日简报的连带影响**：简报原有「盘中资金流 / 板块净流入 / 放量事件」三块
全部来自 ETF 快照，已一并移除（`intraday: null`、`sectors` 与
`recent_events` 为空结构）。简报现在只保留**选股买入建议**与
**可转债建议/预警**这两块 —— 它们来自我们自己的 SQLite，不依赖任何外部看板。

⚠️ 老产物清理：`export_json.py` 的 `OBSOLETE_PAGES` / `OBSOLETE_DATA_DIRS` /
`OBSOLETE_STATIC_FILES` 会在每次导出时**主动删除** `etf.html`、`data/etf/`
与那三个静态资源，否则 gh-pages 上会继续留着一整页看板（站点等于没下线）。

## 每日简报 / Daily Briefing

同步完成后自动生成时间流简报（`/briefing`），覆盖选股买入建议、可转债建议/预警
（ETF 资金流那一块随看板下线，2026-12-06）。

- 数据版永远可用（Python 提取结构化摘要）
- LLM 叙事版由 DSH 插件在同步后自动投递给 agent 生成
- 非交易日不生成

```bash
# 手动生成简报输入（通常由 site 流水线自动调用）
python3 scripts/generate_briefing_input.py --db hs300.db
```


## 持仓组合 / Portfolio Tiers

按资金档位（5W-50W 共 10 档）独立跟踪 paper-trade 组合：

- 每个 tier 独立 plan / open_positions / trade_events（schema 隔离）
- 共享同一组 `daily_picks`，按 capital 等权分配
- 累计收益 + 持仓跟踪 + drill-down 详情：`http://127.0.0.1:8000/portfolio`

### 一次性生成全档 plan

```bash
uv run a-finder plan build-all                          # 一次性生成全部 10 档（默认今日）
uv run a-finder plan build-all --db hs300.db --strategy linyuan
uv run a-finder plan build-all --db hs300.db --tiers 50000,200000
uv run a-finder plan build-all --db hs300.db --backfill --since 2025-01-01
```

输出格式：

```
[  0%] plan build-all starting: tiers=10
[ 10%] 5W done picks=8
[ 20%] 10W done picks=8
...
[100%] 50W done picks=8
DONE plan_date=2026-09-07 tiers=10 ok=10/10
```

### 数据流

1. 本地 `a-finder.sh site --push`（launchd 工作日 15:30）同步 → picks → plan → **plan build-all (10 tiers)** → export → 推送 gh-pages；CI `fetch-data.yml` 仅刷新缓存 DB（不部署）
2. Flask `/api/portfolio/summary` 提供给 web 页面
3. 静态导出到 `site/data/portfolio/{summary.json, <label>.json}` + `site/portfolio.html`

## 一键管理

```bash
bash a-finder.sh daemon status
bash a-finder.sh daemon start overview
bash a-finder.sh daemon stop
bash a-finder.sh daemon restart picks --top 5
```
