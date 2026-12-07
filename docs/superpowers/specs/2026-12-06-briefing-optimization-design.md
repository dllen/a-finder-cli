# 每日简报优化设计（2026-12-06）

## 1. 背景与问题

### 1.1 用户诉求

用户要求「优化每日简报」，并选择方向 **A：恢复叙事能力** —— 给简报接上真正的新数据源，
让 LLM 叙事有东西可写，不再是空壳。

### 1.2 现状诊断（已核实，非推测）

ETF 资金看板于 2026-12-06 下线后，每日简报变成空壳，原因分三层：

**表层**：`intraday` 恒为 `null`、`recent_events` 恒为 `[]`，插件 prompt 要求的
「盘中节奏」「事件回顾」两大块永久消失。2026-12-04 的 LLM 叙事版根本没有生成。

**中层（真问题）**：简报的数据源只剩下「买卖建议」，而买卖建议在 `/`（每日机会）与
`/cb` 页面已各有一份 —— 简报页没有独立信息价值。

**深层**：简报原本是「数据的叙事层」，用 LLM 把确定性数据讲成有洞察的话。
2026-11-24 那份产出说明了这种能力的上限：

> 「尾盘最后半小时加速放量…这**不是抄底信号** —— 全日净赎回 118.7 亿说明尾盘放量
> 主要是赎回盘集中兑现，而非新增申购。」

这种「区分表象与资金实质」的洞察是规则代码写不出来的。ETF 下线后没了数据源，能力闲置。

### 1.3 三个断链（本次一并修）

| 断链 | 证据 |
|---|---|
| `picks_highlight` 产出即丢弃 | `grep -rn picks_highlight static/js/` → 0 命中；CSS 里 `.pick-card` 样式已写好却从没用过 |
| LLM 叙事没生成 | 12-04 无 `briefing-2026-12-04.json`；`logs/a-finder-sync.log` 中 briefing 记录数 = 0 |
| **样式回归（本项目引入）** | 删除 `static/css/etf-dashboard.css` 时连带删掉了 `briefing.js` 仍在用的 `.etf-tag` / `.etf-up` / `.etf-down` / `.etf-flat` / `.etf-source` 定义 |

样式回归的影响面已核实**仅限简报页**（`/` 与 `/cb` 用 `table.js`，不依赖这些类）：
「上涨空间」列失去红字、日期/版本标签失去胶囊样式、转债预警类型失去绿字。
线上 4 个 CSS 文件中 `etf-` 出现次数均为 0，确认已失效。

### 1.4 核心设计原则：用「相对表现」替代「绝对行情」

ETF 提供的是**绝对量**（成交额、净流入）。本项目没有 ETF，但有**相对量**：

| 原 ETF 数据 | 替代品 | 数据来源 |
|---|---|---|
| 全天成交 / 净流入 | 涨跌家数 + 分布 + 均幅 | `daily_prices` |
| 资金流向板块 | 选股榜相对大盘的强度 | `daily_picks` + `daily_prices` |
| 放量日 / 缩量日 | 成交额相对前 20 日均量 | `daily_prices` |
| 主题 ETF 分时 | 选股当日跑赢大盘比例 | `daily_picks` + `daily_prices` |
| 两融资金 | 策略历史胜率 × 当日分布 | `pick_outcomes` |

**核心叙事由此而来**（2026-12-04 实测）：

> 大盘 −1.87%、207 家下跌 / 91 家上涨、96 只跌超 3%，
> 而选股榜 17 只有效样本中 **16 只跑赢大盘（94.1%）、15 只上涨（88.2%）**。

这不是「今天跌了」，而是「**跌这么惨，选股还扛住了**」—— 这才是简报存在的理由。

## 2. 范围

### 2.1 做

- 市场概况（宽度、涨跌分布、量能分位）
- 选股解读（相对大盘的表现、超额收益）
- 今日亮点（启用已有但未使用的 `.pick-card` 样式）
- 历史跟踪（近 30 个交易日的已判定样本命中率）
- 策略表现（今日策略分布 × 各策略历史胜率）
- 类名迁移（修 §1.3 的样式回归 + 清理 ETF 遗留命名）
- 简报页日期筛选（复用 `date_filter` 组件）

### 2.2 不做（YAGNI）

- ❌ **板块 / 行业分析** —— 无数据支撑。`fundamentals.sector` 仅 18/301 有值，
  `hs300_metadata.industry` 为 0/331（全空串）。原计划的「领涨领跌板块」必须去掉。
- ❌ **LLM 生成的「市场原因」归因** —— 本项目没有宏观数据源，LLM 编出的归因是幻觉。
  prompt 明确禁止。
- ❌ PDF / 推送通知 / 实时盘中更新（原设计即排除）
- ❌ 历史跟踪的完整回测与归因（只报命中率与均收益）
- ❌ 改动 `validateBriefingOutput()` 的必填项 —— 只**放宽**（新字段可选），旧文件仍合法

## 3. 数据层设计

### 3.1 `briefing-input.json` 新增三块

全部来自已有表，**零新增数据源、零联网**。

```jsonc
{
  // ...现有字段不动（intraday/sectors/recent_events 保持空结构以兼容 schema）

  "market_overview": {
    "trade_date": "2026-12-04",
    "advancing": 91, "declining": 207, "unchanged": 2,
    "avg_pct": -1.87,          // 全市场等权均幅
    "median_pct": -1.44,
    "up_3pct": 9,              // 涨超 3% 家数
    "down_3pct": 96,           // 跌超 3% 家数
    "distribution": [          // 涨跌幅分档（按此顺序渲染）
      {"label": ">=+3%",  "count": 9},
      {"label": "+1~+3%", "count": 39},
      {"label": "0~+1%",  "count": 43},
      {"label": "-1~0%",  "count": 45},
      {"label": "-3~-1%", "count": 68},
      {"label": "<=-3%",  "count": 96}
    ],
    "volume_ratio_20d": 0.87,  // 当日总成交额 / 前 20 个交易日均额
    "turnover_yi": 8642.5      // 当日总成交额（亿元）
  },

  "picks_insight": {
    "total": 20,               // 买入榜总数
    "priced": 17,              // 其中有当日行情的
    "unpriced": 3,             // 无当日行情（停牌/退市）
    "beat_market": 16,         // 跑赢大盘均幅的只数
    "beat_market_pct": 94.1,   // beat_market / priced
    "positive_pct": 88.2,      // 当日上涨的只数占 priced 的比例
    "avg_day_pct": 1.46,       // 选股榜等权当日均幅（仅 priced）
    "avg_day_pct_vs_market": 3.34,  // 超额收益 = avg_day_pct - avg_pct
    "top_picks": [             // 亮点候选（确定性排序后交给 LLM 挑）
      {"code":"600809","name":"山西汾酒","strategy":"动量突破",
       "score":55.6,"day_pct":4.96,"beat_market":true,"stale":false}
    ],
    "strategy_mix": [          // 今日策略分布 × 各策略历史胜率
      {"strategy":"回调买入","count":12,"avg_score":83.9,
       "hist_win_rate":44.3,"hist_n":3541}
    ]
  },

  "track_record": {
    "window_trades": 30,       // 近 30 个交易日
    "samples": 45,             // 已判定样本数
    "hit_rate": 51.1,          // 按 outcome_pct 符号算的胜率
    "avg_pct": 0.42,           // 平均收益
    "best": {...}, "worst": {...}
    "note": "近 30 个交易日已判定样本"
  }
}
```

### 3.2 关键设计决策（均由实测倒逼）

#### ① 停牌股必须排除出统计，否则指标虚高

2026-12-04 有 3 只票的最新行情停在 2026-11-27（600570 恒生电子、300413 芒果超媒、
301236 软通动力）—— 停牌/退市，不是数据 bug。`daily_picks.buy` 正确地用了它们最后一根
K 线的收盘价（600570 的 buy=20.05 正是 11-27 收盘）。

但它们**没有当日涨跌**，若不排除会污染均幅：

| 口径 | 结果 |
|---|---|
| 不排除停牌（错） | 17 只中 16 只跑赢 → 94% |
| **排除停牌（对）** | **17 只有效样本，16 只跑赢（94.1%），15 只上涨（88.2%）** |

⚠️ 其中 **600570 是 rank=1** —— 停牌票在榜上很靠前，不是边角情况。

**规则**：`unpriced` 计入总数，但**不**计入 `priced` / `beat_market` / `positive_pct` /
`avg_day_pct` / `avg_day_pct_vs_market`。

#### ①-bis 涨跌分档与「平」的归属

分档边界（`BUCKET_EDGES`）与「平」的判定（`FLAT_EPS = 0.005`）**必须一致**：

- `abs(pct_change) <= 0.005` 算「平」（不计入涨、不计入跌）
- 分档时 `0~+1%` 用 `[0.005, 1)`，`-1~0%` 用 `[-1, 0.005)`
  ⇒ **两只 `pct_change` 恰为 0.000000 的平盘票落在 `-1~0%` 档**，
  所以 2026-12-04 的分布是 `0~+1% = 43`、`-1~0% = 45`（不是 45/43）

⚠️ 别用「四舍五入到 2 位再分档」—— 那会把平盘票算进 `0~+1%`，
与「涨/跌/平」的三分类自相矛盾。

#### ② 量能分位用「全市场成交额 ÷ 前 20 个交易日均额」

不用单只股票的成交量 —— 单只票受停牌/新股干扰；全市场口径稳定，且能替代原 ETF 的
「放量/缩量日」叙事。**窗口按交易日**（用 `daily_picks` 的日期序列），避开节假日与长假的
自然日失真。

#### ③ 策略历史胜率直接读 `pick_outcomes`，不读 `stats.json`

`stats.json` 是导出产物（`site/` 下），简报脚本运行时未必存在；且其 `expectancy` 是
百分比，而简报需要任意窗口。直接查 `pick_outcomes` 可算任意窗口。

**窗口口径：近 30 个交易日**（非自然日）。样本数 < 30 时 `hist_win_rate` 置 `null`。

#### ④ `hist_win_rate` 样本不足时置 `null`，不置 0

0 会被 LLM 当成「这个策略很差」并写进叙事。`null` 表示「数据不足，不评价」。

#### ⑤ `track_record` 命中率按 `outcome_pct` 符号算，不按 `exit_reason` 分类

这是凯利那轮踩过的坑：**time（10 日到期）出场占样本 62%，且是赢家的聚集地**
（胜率 54.2%）。按 `exit_reason` 分类统计会得出完全不同的结论。

#### ⑥ 板块分析因无数据而移除

见 §2.2。

### 3.2.1 两个窗口的口径定义

窗口定义表：

| 窗口 | 定义 | 用途 |
|---|---|---|
| **近 20 个交易日** | 取 `daily_picks` 的日期序列中最近 20 个**有选股记录的交易日**，不含当前日；分母为该窗口内每日总成交额的均值 | `volume_ratio_20d` |
| **近 30 个交易日** | 同上口径，取最近 30 个交易日 | `track_record` 的样本窗口 |

两个窗口都**不含当前日** —— 当前日的成交额会自我比较，导致分位恒等于 1。
用 `daily_picks` 的日期序列而非自然日 —— 避开节假日与长假造成的窗口失真。

### 3.3 降级原则

| 情况 | 行为 |
|---|---|
| 某块取数失败 | 该块为空结构，**不抛异常** |
| 当日无行情（非交易日） | `market_overview` 为空，`picks_insight` 为空 |
| 停牌票 | 计入 `unpriced`，不计入任何均值/比例 |
| 策略样本 < 30 | `hist_win_rate` = `null` |
| `track_record` 无已判定样本 | `samples` = 0，`hit_rate` = `null` |

## 4. Prompt 与输出 Schema

### 4.1 新输出 Schema

```jsonc
{
  "date": "2026-12-04",
  "market_summary": "2-4 句市场解读",
  "picks_commentary": "2-4 句选股解读",
  "intraday_nodes": [],        // 保留键位（ETF 已下线，恒空）
  "events": [],                // 保留键位（恒空）
  "picks_highlight": [ {code,name,strategy,day_pct,reason} ],
  "track_record": { "recent_n": 45, "hit_rate": 51.1, "avg_pct": 0.42, "note": "..." }
}
```

⚠️ **保留 `intraday_nodes` / `events` 键位**：前端与 `validateBriefingOutput()` 都在读，
删了会破坏兼容 —— 这是 ETF 下线时定的「保留键位」原则。

### 4.2 Prompt 要点

```
你是 a-finder 每日简报生成器。根据以下市场数据，写一段有洞察的市场解读。

要求：
1. 「市场概况」（market_summary）：2-4 句，讲清今天的**市场整体**。
   必须基于 market_overview 的真实数字：涨跌家数、均幅、成交额分位。
   要点出**性质**而非罗列数字，例如「普跌」「分化」「放量杀跌」，
   并对比**近 20 个交易日成交量分位**说明是放量还是缩量。
   ⚠️ 不要写板块/行业结论 —— 本项目没有行业分类数据，写了就是编造。

2. 「选股解读」（picks_commentary）：2-4 句，讲清**我们的选股在大盘里的表现**。
   核心是**相对表现**：用 beat_market / beat_market_pct 说明多少只跑赢大盘，
   用 avg_day_pct_vs_market 说明超额收益。
   如果 beat_market_pct 高，要点出「在大盘 X% 的情况下仍跑赢」这个结论。

3. 「亮点说明」（picks_highlight）：3 只票，每只一句**为什么值得注意**。
   必须基于 top_picks 里的真实数据（当日涨跌、评分、策略）。
   如果某只当日无涨跌（stale=true），就说明它停牌/无当日行情，不要编造涨跌。

4. 「历史跟踪」（track_record）：1-2 句，说明**近期推荐的实际结果**。
   数据在 track_record 里（近 30 个交易日已判定的样本）。按 outcome_pct 符号算命中率，
   ⚠️ 不要按 exit_reason 分类 —— time（10日到期）出场是赢家的聚集地。

5. 语气：客观、简洁、有洞察。不用感叹号，不用「值得关注」这类空话。
   ⚠️ 数据为空时该段输出空数组，不要编造。
```

### 4.3 校验器放宽

`validateBriefingOutput()` 只**新增可选**校验：

- `market_summary`：存在时必须是字符串
- `picks_commentary`：存在时必须是字符串
- `track_record`：存在时必须是对象

旧文件（只有 `intraday_nodes`/`events`/`picks_highlight`）**仍须通过校验**。

## 5. 渲染层设计

### 5.1 类名迁移（修 §1.3 回归）

| 现状（已失效） | 新名 | 颜色 |
|---|---|---|
| `.etf-tag` / `.etf-tag--ok` | `.briefing-chip` / `.briefing-chip--ok` | `--color-ok` |
| `.etf-up` | `.briefing-up` | `--color-up`（**红**，涨） |
| `.etf-down` | `.briefing-down` | `--color-down`（**绿**，跌） |
| `.etf-flat` | `.briefing-flat` | `--color-muted` |
| `.etf-source` | `.briefing-source` | `--color-muted` |

⚠️ **颜色语义**：A 股「涨红跌绿」，`--color-up` 已定义为 `var(--color-bad)`（红）。
旧 `.etf-up` 用 `--chart-up`（同为红），**语义一致**。**不要用 `--color-ok` 表达上涨** ——
那会让 A 股用户看到绿色涨停。

### 5.2 信息架构

```
每日简报  [12-04（周五）] [LLM 叙事版]
┌────────────────────────────────────────────────┐
│ ① 市场概况        ← 新增                       │
│   「普跌的一天：207 家下跌、91 家上涨，         │
│     全市场均幅 -1.87%，成交额较近 20 个交易日均量缩 13%」│
│   [涨9 跌207 平2]  ← 宽度可视化条（红绿分段）  │
│   分布: >=+3% 9 | +1~3% 39 | 0~1% 43 | ...    │
├────────────────────────────────────────────────┤
│ ② 选股解读        ← 新增                       │
│   「大盘 -1.87% 的环境下，20 只买入信号中        │
│     17 只有效、16 只跑赢大盘（94%）」           │
│   [超额 +3.34%  跑赢 94%  上涨 88%]  ← 指标条  │
├────────────────────────────────────────────────┤
│ ③ 今日亮点        ← 启用已有 .pick-card 样式    │
│   [卡片] [卡片] [卡片]                         │
├────────────────────────────────────────────────┤
│ ④ 股票买入建议    ← 保留现有表格               │
├────────────────────────────────────────────────┤
│ ⑤ 可转债建议      ← 保留现有表格               │
└────────────────────────────────────────────────┘
```

### 5.3 CSS

**复用（已存在，零新增）**：`.briefing-picks` / `.pick-cards` / `.pick-card` /
`.pick-card__name` / `.pick-card__code` / `.pick-card__strategy` / `.pick-card__pct`。

**新增（约 40 行）**：`.briefing-overview` / `.breadth-bar`（红绿分段条）/
`.briefing-metrics`（指标块）/ `.briefing-chip` 等迁移后的类。

### 5.4 降级渲染

| 情况 | 行为 |
|---|---|
| `market_overview` 为空 | 整块不渲染（沿用 ETF 下线时定的「不占版面」原则） |
| `picks_insight` 为空 | 整块不渲染 |
| `picks_highlight` 为空 | 整块不渲染 |
| 个别票 `day_pct` 为 `null` | 显示「无」+ `flat` 样式（沿用 `/` 页 `table.js:20` 的约定） |

## 6. 日期筛选

简报页已有 `briefing-dates.json`（多日期）与 `/api/briefing/<date>` 路由，但**页面无日期
选择器** —— 用户只能看最新一天。复用 `templates/components/date_filter.html`
（`cb.html` 已用），`compact=true`。

放在最后实施，可独立验收，不阻塞其它任务。

## 7. 测试策略

沿用项目现有做法（`tests/test_briefing.py` 纯函数测试 + `tests/test_plugin_cb_sync.py`
用 node 跑插件 JS）。

| 测试 | 锁住什么 |
|---|---|
| `test_briefing.py::test_market_overview_from_prices` | 宽度统计正确（涨跌家数、均幅、分布分档） |
| `test_briefing.py::test_volume_ratio_20d` | 成交量分位算法（含**分母为 0** 的边界） |
| `test_briefing.py::test_picks_insight_excludes_stale` | **停牌票不计入 `priced`/`beat_market`/`avg_day_pct`** |
| `test_briefing.py::test_picks_insight_beat_market` | 逆势度量正确 |
| `test_briefing.py::test_strategy_mix_with_min_sample` | n<30 时 `hist_win_rate` 为 `None`（**不是 0**） |
| `test_briefing.py::test_track_record_uses_outcome_sign` | 命中率按 `outcome_pct` 符号算，**不按 exit_reason** |
| `test_briefing.py::test_degrades_without_data` | 数据缺失时返回空结构，**不抛异常** |
| `test_briefing.py::test_new_blocks_in_schema` | 新字段在 schema 里 |
| `test_briefing_frontend.py`（新增） | `node --check` + **无 `etf-` 残留** + 类名迁移完整性 |
| `test_plugin_cb_sync.py::test_prompt_requires_new_sections` | prompt 含新段落要求 |
| `test_plugin_cb_sync.py::test_validate_accepts_new_schema` | 校验器接受新字段，且**旧文件仍合法** |

### 7.1 变异验证（强制）

这类测试最容易写成「看着对但抓不到 bug」。实施时对每个关键断言做**变异验证**：
故意改坏实现，确认测试报红。这在本项目凯利那轮已被验证有效。

### 7.2 回归锁

沿用 `tests/test_export_static.py::test_export_deletes_preexisting_etf_artifacts` 的模式
（先造出旧产物再验证被删），适用于「类名迁移后产物里不得残留 `etf-`」。

## 8. 实施拆分

5 个可独立验收的任务：

| # | 任务 | 产出 | 验收 |
|---|---|---|---|
| **T1** | 数据层：`generate_briefing_input.py` 加三块 | 新字段 + 单测 | pytest 绿；真实库跑出的 12-04 数字与手工核对一致 |
| **T2** | 样式修复 + 类名迁移 | `briefing.css` 补定义；JS/HTML 改名 | 线上简报页红字/胶囊恢复；**全仓无 `etf-` 残留** |
| **T3** | 渲染层：新增两块 + 启用 `.pick-card` | 新 DOM + CSS | 页面出现新板块；`picks_highlight` 真的被渲染 |
| **T4** | Prompt 重写 | 新 prompt + 校验器放宽 | node 测试绿；**手动跑一次 agent 生成真实叙事** |
| **T5** | 日期筛选 | `date_filter` 接入 | 能切到 11-25 并正常渲染 |

**排序理由**：T1 先做（数据是基础）→ T2 独立（修 bug，可单独合并）→ T3 依赖 T1 →
T4 依赖 T1 → T5 最后（可独立验收）。每个任务都能独立合并与回滚。

## 9. 已知风险

| 风险 | 缓解 |
|---|---|
| **LLM 叙事质量不可控** —— 新 prompt 可能产出空洞套话 | prompt 给死「必须基于哪个字段」；T4 手动跑一次真实生成验收 |
| **`track_record` 口径分歧** | **按交易日**（用 `daily_picks` 日期序列，避开节假日） |
| 停牌票的 `buy` 价是旧价，可能被误解 | 前端显示「无」；`picks_insight.unpriced` 显式计数 |
| T2 动 CSS 可能影响其他页面 | 只改简报页用到的类；`/`、`/cb` 用 `table.js` 不依赖它们 |

## 10. 数据可用性实测记录（2026-12-06）

设计所依赖的事实，全部在 `hs300.db` 上实测确认：

```
daily_prices: 2024-10-08 ~ 2026-12-04, 527 个交易日, 300 只
  pct_change 非空率 300/300（12-04 当日）
  全市场 12-04: 91 涨 / 207 跌 / 2 平, 均幅 -1.8739%, 中位数 -1.44%
  分布: >=+3% 9 | +1~3% 39 | 0~1% 43 | -1~0% 45 | -3~-1% 68 | <=-3% 96

daily_picks: 305 个日期（12-04 有 64 行, kind: 买入信号20/信号策略20/多因子20/高胜率3/均线1）

pick_outcomes: 19,947 条已判定（live 16,342 / replay 4,145）
  覆盖 297 个日期，与 daily_picks 的 305 个日期交集 = 297
  ⇒ 历史跟踪几乎完全可行

2026-12-04 买入榜 20 只：17 只有当日行情，3 只行情停在 11-27（停牌/退市）
  其中 600570 是 rank=1

sector/industry: fundamentals.sector 18/301, hs300_metadata.industry 0/331
  ⇒ 板块分析不可行，已从范围移除
```

### 10.0 schema 里的示例数字来源

§3.1 的 JSON 示例中，`market_overview` 与 `picks_insight` 的数字**全部是 2026-12-04 的
真实实测值**（已由测试与手工核对双重确认），不是示意值：

```
大盘均幅 -1.8739  → avg_pct = -1.87
中位数 -1.44      → median_pct = -1.44
选股等权均幅 1.4625 → avg_day_pct = 1.46
超额 1.4625 - (-1.8739) = 3.3364 → avg_day_pct_vs_market = 3.34
跑赢 16/17 = 94.1%，上涨 15/17 = 88.2%
```

唯一非实测项是 `track_record`（示例值 45 样本 / 51.1% 命中率）—— 该数字随日期滚动，
示例仅示意结构，**实现时以实际计算为准**。

### 10.1 历史跟踪的可行性验证（2026-11-20 买入榜）

```
601888 XD中国中  均线突破        buy 51.30  exit 11-23  49.52  -3.47%  stop
601088 中国神华  回调买入        buy 50.82  exit 12-04  49.66  -2.28%  time
000651 格力电器  高股息+低波防御  buy 40.86  exit 12-04  40.60  -0.64%  time
```

⚠️ `exit_reason` 里 `time` 占多数 —— 见 §3.2 ⑤。

## 11. 恢复与回滚

T1–T5 各自独立，可单独 `git revert`。T2 修的是回归，**建议优先合并**。

若要完全回退到「ETF 下线后」的状态：revert 5 个提交即可，数据层的新字段是纯增量
（`briefing-input.json` 多几个键，旧消费方不受影响）。
