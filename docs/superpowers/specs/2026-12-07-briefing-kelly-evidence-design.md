# 每日简报接入凯利证据层（2026-12-07 设计）

## 1. 背景与目标

凯利公式模块（`kelly.py`）已在系统里，但**每日简报完全没用它**。
简报当前的策略维度信息只有「今日各策略选了几只 + 历史胜率」，而且这段
（`picks_insight.strategy_mix`）**前端根本不渲染** —— 只进 LLM prompt。

目标：把凯利公式的**证据质量**结论接进简报，让读者看到「今天这些策略的历史
证据强不强、止损该给多宽」。

非目标：**不用凯利决定仓位**（理由见 §4）。

## 2. 现状

### 2.1 凯利已有的三处用法

| 用途 | 位置 | 是否默认生效 |
|---|---|---|
| 展示层 | `export_json._export_stats()` → `stats.json` 的 `strategies[].kelly` | 是 |
| 反推止损 | `plan_builder._build_buy_rows()` → `rationale.implied_stop_pct` | 否（`KELLY_STOP_OVERRIDE=False`） |
| 稳定性降权 | `evolution/allocator.next_config()` | 是 |

`kelly.py` 是纯函数模块（无 IO、无 DB）：

- `kelly_params(rows, cfg) -> Dict[str, KellyParams]`
- `stability(rows, cfg) -> Dict[str, bool]`
- `implied_stop(p, b, cfg, l=None) -> Optional[float]`

`KellyParams` 字段：`strategy, n, p, b, l, expectancy, f_star, f_star_adj,`
`enough_samples, stable, implied_stop`。均为**小数**（0.05 = +5%）。

### 2.2 简报现状

`picks_insight.strategy_mix` 由 `scripts/generate_briefing_input.py::_strategy_mix()` 产出，
每项 5 个字段：`strategy, count, avg_score, hist_win_rate, hist_n`。

`static/js/briefing.js::renderInsight()` 只渲染三样：叙事、指标条、今日亮点卡。
**没有任何策略表** —— `strategy_mix` 是有数据但无人看见的状态。

## 3. 实测基线（2026-12-07，`hs300.db`）

19,947 条已判定样本。17 个策略。

### 3.1 今日 20 只票涉及的 5 个策略

| 策略 | 只数 | n | 胜率 | 期望 | f* | 建议止损 | 稳定 | 够样本 |
|---|---|---|---|---|---|---|---|---|
| 回调买入 | 7 | 3541 | 44.3% | +0.214% | 0.797 | 4.80% | ✗ | ✓ |
| 动量突破 | 6 | 1424 | 46.3% | +0.802% | 1.050 | 8.86% | ✗ | ✓ |
| 均线突破 | 5 | 688 | 40.8% | −0.067% | −0.238 | None | ✗ | ✓ |
| MACD金叉 | 1 | 166 | 50.6% | +0.550% | 2.556 | 5.27% | ✗ | ✓ |
| RSI超卖 | 1 | 83 | 62.7% | +2.147% | 17.563 | 8.22% | ✓ | ✗ |

### 3.2 三个支撑决策的实测事实

**事实 1：`f*` 在当前口径下不可解读。**

`b`（平均盈利幅度）只有 **2.79%–10.32%**（最小 箱体突破、最大 动量突破），
`l`（平均亏损幅度）**2.49%–10.48%**。
凯利公式在这种「小幅度、高胜率」下给出的理论仓位会爆表：
RSI超卖 `f*` = **17.563（= 1756%）**，半凯利仍有 **8.781（= 878%）**。
把 `f*` 印在简报上，读者要么当「满仓干」，要么当 bug。

**事实 2：`implied_stop` 却很有意义。**

它给出 **3.06%–8.86%**，**正好落在系统实际使用的 4–8% 止损区间**。

更关键的是：经 17/17 逐策略核对，**`implied_stop is None` ⇔ `expectancy <= 0`**，
零例外。所以「建议止损 = —」可以放心地当作「负期望，不宜开仓」的同义表达，
不需要另加一个字段来说明。

**事实 3：没有任何策略同时满足「正期望 ∧ 稳定 ∧ 样本充足」。**

7 个正期望策略中，0 个通过三门槛。稳定（前后半段期望同号）的策略恰恰是
负期望的那几个（KDJ低位金叉 −0.393%、量价齐升 −1.471%、布林超卖反弹 −1.062%）。
唯一「稳定 ∧ 正期望」的 RSI超卖，样本仅 83 < 150 门槛。

### 3.3 `hist_n` 与凯利 `n` 是一致的

逐策略比对 17/17 完全一致；`hist_win_rate` 就是 `round(p * 100, 1)`。
⇒ `_strategy_mix` 当前在重复实现凯利已经在算的东西，可以收敛。

### 3.4 性能

`fetch_pick_outcomes(judged_only=True)` 0.059s + `kelly_params` 0.019s +
`stability` 0.014s = **约 0.09s**。简报生成不是性能敏感路径，可放心每轮重算，
不做缓存。

## 4. 关键决策：不做仓位，也不展示 f*

### 4.1 不展示 f*

由 §3.2 事实 1。补充两条工程理由：

1. **数据一旦进 JSON，下游就会用** —— LLM 会复述它，将来有人会拿它做决策。
2. 用户要求的语义是「证据质量 + 建议止损」，`f*` 两个都不属于。

⇒ **payload 里不出现 `f_star` / `f_star_adj`**。这是硬约束，有测试锁死。

### 4.2 不把期望值翻译成仓位建议

期望是「每笔平均收益」的统计量，不是仓位。简报 prompt 里明确禁止
「建议加到 X% 仓位」这类表述。

## 5. 数据契约

### 5.1 `_strategy_mix()` 改造

删除自带的历史统计 SQL（`SELECT strategy, COUNT(*), SUM(win) FROM pick_outcomes`），
改为调用 `kelly.kelly_params()`。每个条目从 5 字段扩到 **9 字段**（新增 4 个）：

| 字段 | 类型 | 含义 | 来源 |
|---|---|---|---|
| `strategy` | str | 策略名 | 今日选股 |
| `count` | int | 今日入选只数 | 今日选股 |
| `avg_score` | float \| None | 今日平均评分 | 今日选股 |
| `hist_n` | int | 历史已判定样本数 | 凯利 `n` |
| `hist_win_rate` | float \| None | 历史胜率（%），n < 30 时为 None | 凯利 `p * 100` |
| `expectancy_pct` | float \| None | 期望（%），如 +0.214 | 凯利 `expectancy * 100` |
| `stable` | bool | 前后半段期望同号 | 凯利 `stable` |
| `enough_samples` | bool | n ≥ 150 | 凯利 `enough_samples` |
| `implied_stop_pct` | float \| None | 建议止损（%），None = 负期望 | 凯利 `implied_stop * 100` |

> 单位约定：payload 里所有百分比字段用「百分数」（`0.214` 表示 0.214%），
> 与既有 `avg_day_pct` / `beat_market_pct` 一致。凯利的内部小数值在此层转换。

### 5.2 两个门槛必须分开，不能合并

| 门槛 | 常量 | 值 | 作用 |
|---|---|---|---|
| 胜率可信 | `HIST_MIN_SAMPLES` | 30 | `hist_win_rate` 是否为 None |
| 期望可信 | `KELLY_MIN_SAMPLES` | 150 | `enough_samples` |

**保留 `hist_win_rate` 的 30 门槛**（不改既有行为、不动 prompt 与既有测试）。
`enough_samples` 是独立维度：胜率能给但期望不可信是常见状态（今日 RSI超卖就是这样）。

### 5.3 数值精度

- `expectancy_pct` / `implied_stop_pct`：`round(x, 2)`
- `hist_win_rate`：`round(x, 1)`（沿用现状）
- `avg_score`：`round(x, 1)`（沿用现状）

### 5.4 序列化要求

`NaN` / `Infinity` 不得进入 JSON（`json.dumps` 默认会写出非法字面量）。
`p`、`b`、`l` 任一为 0 或退化时，`f*` 是 0.0 哨兵（本设计不展示），
而 `expectancy` 与 `implied_stop` 按凯利原语义处理。

## 6. 渲染契约

### 6.1 位置

在 `renderInsight()` 内部，**指标条之后、今日亮点之前**插入「策略证据」小节。
它属于「选股解读」的一部分，不单独开一块。

### 6.2 表格

复用既有 `.advice-table-wrap` / `.advice-table` / `.num` 样式（`.num` 已带
`tabular-nums`，数字列对齐）。列定义：

| 列 | 对齐 | 内容 |
|---|---|---|
| 策略 | 左 | `strategy` |
| 只数 | 右 | `count` |
| 历史胜率 | 右 | `hist_win_rate` + 「%」，None → `—` |
| 期望 | 右 | 带符号 + 「%」，正 `briefing-up` / 负 `briefing-down`，None → `—` |
| 稳定性 | 中 | `stable` ? 「稳定」: 「不稳定」 |
| 建议止损 | 右 | `implied_stop_pct` + 「%」，None → `—` |

**不渲染的字段**：`hist_n` 与 `avg_score` 只进 payload（供 LLM 参考），不上表格 ——
7 列在手机上已经过挤。样本量是否足够由 `enough_samples` 的「样本少」标注表达（§6.3）。

### 6.3 三条呈现规则

1. **建议止损为 `—` 时加 `title`**：`负期望，按凯利口径不宜开仓`。
   不能只显示破折号而不解释，否则读者以为是缺数据。
2. **`enough_samples=false` 的行，期望值后缀「样本少」**（小字、`briefing-muted`）。
   理由：今日 RSI超卖是唯一「稳定」且期望最高的行，但 n=83；不标注会被误读成最优。
3. **表下一行脚注**：`今日 N 个策略中 K 个同时满足 正期望 ∧ 稳定 ∧ 样本充足`。
   今日实测 K=0 —— 这句是整节最重要的结论。

### 6.4 安全

所有来自数据源的字符串经 `escapeHtml()`（`renderInsight` 已有此约定）。
不得像 `renderAdvice()` 那样直接拼模板字符串。

### 6.5 样式

新增 `.briefing-muted`：更小字号 + `--color-muted`。
（2026-12-07 已核实：当前 `briefing.css` 里**没有**这个类，需新增。）

复用 `.briefing-up` / `.briefing-down`（注意 A 股语义：`--color-up` 是**红**）。

## 7. Prompt 契约

在插件 `buildBriefingPrompt()` 的「选股解读」要求里加一段：

1. **要求**：可用「证据质量」措辞描述（如「动量突破期望最高但前后半段不稳定」），
   依据为 `strategy_mix` 的 `expectancy_pct` / `stable` / `enough_samples` / `implied_stop_pct`。
2. **禁止**把期望或建议止损转成仓位建议（「建议加到 X% 仓位」这类）。
3. **禁止**编造 `f*` 或任何未在数据里给出的凯利数值。
4. **要求**：`enough_samples=false` 的策略必须提到样本量不足，不得只夸期望高。

`validateBriefingOutput()` **不改** —— 本节只影响 prompt 措辞，不新增输出字段。

## 8. 降级与错误处理

| 场景 | 行为 |
|---|---|
| `kelly_params` 抛异常 | `strategy_mix` 只输出旧 5 字段；渲染层缺字段即跳过对应单元格 |
| 某策略在凯利结果里缺失 | 该行新字段全部 None / False，渲染显示 `—` |
| `pick_outcomes` 为空 | 凯利返回空 dict ⇒ 全部走上一行 |
| `picks_insight` 整体失败 | 沿用现有约定：返回空结构，整块不渲染 |

新增字段**全部可选**：旧版 payload（没有这些字段）必须仍能正常渲染。
这条是硬要求，有测试锁死。

## 9. 测试策略

### 9.1 数据层（`tests/test_briefing.py`）

- 九个字段齐全且类型正确（`strategy/count/avg_score/hist_n/hist_win_rate/expectancy_pct/stable/enough_samples/implied_stop_pct`）
- `hist_win_rate` 在 n<30 时为 None（不回归）
- `enough_samples` 在 n<150 时为 False，且与 `hist_win_rate` 门槛**互不干扰**
- `implied_stop_pct` 在负期望时为 None
- **`f_star` / `f_star_adj` 不出现在 payload 里**（`json.dumps` 后断言不含这两个键）
- 凯利抛异常时不崩，仍返回旧字段

### 9.2 前端（`tests/test_briefing_frontend.py`）

- 表格渲染出 6 列表头
- `implied_stop_pct=None` 渲染为 `—` 且有 `title`
- `enough_samples=false` 的行含「样本少」
- 脚注计数正确（用造的数据：2 个策略，1 个通过三门槛 → 断言 K=1）
- 旧 payload（无新字段）不报错、表格降级或跳过

### 9.3 Prompt（`tests/test_plugin_cb_sync.py`）

- prompt 含 `expectancy_pct` / `stable` / `implied_stop_pct` 三个字段名
- prompt 含两条禁令关键词

### 9.4 变异验证（强制）

每条关键断言都要做：改坏实现 → 确认测试红 → 用**备份副本**恢复（不用 git checkout）。
变异后必须 `grep` 回读确认改动真的生效 —— 否则「变异没生效、测试仍绿」会被误判成验证通过。

## 10. 不做的事

- **不做仓位建议**：不输出任何「建议仓位 X%」字段或句式。
- **不展示 `f*`**：见 §4.1。
- **不改 `KELLY_STOP_OVERRIDE`**：仍为 `False`，凯利不覆盖系统既有止损。
- **不改 `stats.json`**：它已经有凯利字段，本次只动简报链路。
- **不引入新依赖**：只用 `kelly.py` 与既有表。
- **不做全策略排行**：只展示「今日选股涉及的策略」，不做 17 个策略的排行榜
  （那会偏离简报的「今日」定位）。

## 11. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 读者把「期望 +2.15%」当成「当天能赚 2.15%」 | 表头写明「期望」并加脚注说明是历史每笔均值；prompt 要求措辞准确 |
| RSI超卖那行被误读成最优（唯一稳定 + 期望最高） | `enough_samples=false` 强制标注「样本少」 |
| 未来有人图省事把 `f*` 加回来 | 有测试断言 payload 不含 `f_star` |
| 凯利实现变更导致简报静默变化 | `hist_n` 与 `p` 与既有字段同源，测试锁住 n 一致 |

## 12. 附：为什么 `implied_stop` 是「该放多宽」而不是「该收紧」

`f*` 对 `l` **单调递减** ⇒ 解出的 `l*` 越大表示**止损该放更宽**，不是收紧。
等价读法：`l*` 是「单笔亏损 = 仓位 × l* 恰好等于风险预算 1%」的宽度。
简报脚注不解释这层，但**列名用「建议止损」而非「止损上限」**，避免方向误读。

