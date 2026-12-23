# 策略研究页（第一期：研究透明化）

日期：2026-12-23
状态：**设计完成，待实施**
上游文档：`YCU Space｜A 股策略研究与验证方案 v1.0`（2026-12-23）
关联 spec：
- `2026-12-09-strategy-regime-stratified-stats-design.md`（策略 × 市场状态分层）
- `2026-12-08-kelly-driven-stop-and-sizing-design.md`（凯利止损与仓位）

---

## 1. 目标

上游文档把 YCU Space 定义为「**自主投资研究与模拟决策系统**」，并给出了策略研究纪律：
状态机（§7）、门槛 + 排名（§7.1/§7.2）、胜率拆分（§4）、滚动样本外（§5.1）、
市场环境分层（§5.2）、防过拟合（§5.3）、决策快照（§9.2）、策略衰减监控（§9.3）、
`NO_TRADE`（§7.3）。

**当前站点完全没有这些。** 三页（`/` 每日机会、`/cb` 可转债、`/briefing` 每日简报）
只回答「今天买什么」，不回答「凭什么这么选」「这个策略现在还算数吗」「历史上错在哪」。

本 spec 的第一期目标：**把上游文档已有的研究纪律，变成用户可见、可复核的页面。**
不新增策略、不改选股逻辑，只做「研究透明化」。

**第二期**（另起 spec）才是实现 S001/S002/S003 三条基本面策略。

### 1.1 一期交付

1. `research/` 纯函数内核：策略规范化、状态机、指标、门槛、评分、样本外切分。
2. 真实基准指数落库（`index_prices`），换掉当前**方向相反**的假基准。
3. `daily_picks` 补 5 个溯源列，从今天起记录版本指纹。
4. 新增 `/research` 页，四个区块：策略总览 / 门槛与评分 / 胜率与风险 / 样本外与分层。
5. 五项前端既有 bug 顺手修复（§11）。

### 1.2 一期明确不做

| 不做 | 原因 |
|---|---|
| S001/S002/S003 策略实现 | 第二期；需先补时点化基本面与行业分类（§12） |
| `NO_TRADE` 判定与展示 | 一期无决策引擎（交易计划已下线），无法判定「应不交易」 |
| 实验记录页（§11 实验矩阵 E001–E009） | 需要真实跑实验才有内容；一期先落 `research_snapshots` 打基础 |
| 概率校准维度 | 无预测模型（上游文档 §8 属第二阶段） |
| 行业分层 | 行业分类数据 0/331（§3.3） |
| 前瞻决策快照页 | `daily_picks` 已存原始候选名单；一期补版本列即完成溯源主体 |

---

## 2. 现状盘点（设计的依据）

### 2.1 站点

| 页面 | 路由 | 内容 |
|---|---|---|
| 每日机会 | `/` | 选股榜单（4 组 kind）+ 策略胜率统计（凯利口径） |
| 可转债 | `/cb` | 转债榜单 / 持仓 / 预警 |
| 每日简报 | `/briefing` | 市场概况 + 选股解读 + 历史跟踪 |

导出链路：`export_json.py` 从 `hs300.db` 写 `site/data/*.json` → gh-pages → ycu.space。
Flask `app.py`（349 行、12 路由）供本地调试。

**已知的双出口漂移**：`export_json.py:202-220` 给策略加 `kelly` 字段，`app.py:356-360`
的 `/api/stats` **没有** ⇒ 本地 Flask 站 f*/建议止损/稳定性恒显示「—」。
⇒ 本设计从架构上消除这类漂移（§4）。

### 2.2 数据能力（实测）

| 项 | 实测 | 判定 |
|---|---|---|
| `daily_prices` | 167,870 行 / 330 只 / 540 交易日 / 2024-10-08 ~ 2026-12-23 | ✅ 够用 |
| `daily_picks` | 17,831 行 / 315 天 | ✅ 原始候选名单 |
| `pick_outcomes` | 20,723 行 / 306 天 / 已判定 19,947 | ✅ 后验样本 |
| `fundamentals` | 301 行，PE/PB/ROE/现金流/股息率全覆盖 | ⚠️ **单日快照**，见 §3.1 |
| `fundamentals_history` | **0 行** | ❌ 空表 |
| `hs300_metadata.industry` | **0/331 非空** | ❌ 无行业分类 |
| `market_regime_daily` | 691 行（2024-02-21 ~ 2026-12-23），只有标签 | ⚠️ 无指数收盘价 |
| 指数行情 | 腾讯 `sh000300` 实测可取 700 根（2024-01-31 ~ 2026-12-23） | ✅ 可落库 |
| 退市 / ST / 停牌 / 涨跌停 / 上市日期 | **全无** | ❌ |
| 成分股历史版本 | **无**（`hs300_constituents` 无日期列） | ❌ 幸存者偏差 |
| 复权因子 | **无**（只有 `adj_basis` 口径标签） | ❌ |
| 成交额 `amount` | **89.2% 的行为 0**（2025-12 前全无） | ⚠️ 仅最近 1 年可用 |
| 多重试验校正 | **无**（`--search-weights`/`--tune` 无校正） | ❌ |

### 2.3 策略实体

`daily_picks.strategy` 有 **62 个不同字符串**，绝大多数是同一个策略加了「（N次）」后缀
（如 `KDJ低位金叉（8次）`）。去掉该后缀后归并为 **15 个有历史产出的规范策略**。

但**代码里还有 6 个从未产出过选股的策略**（注册了、跑不出结果）。实测全集
= **代码侧名字字面量 ∪ 历史产出名 = 21 个**：

| 族 | 策略 | 有产出 | 从未产出 |
|---|---:|---:|---|
| 信号策略 | 箱体突破、新高突破、布林超卖反弹、KDJ低位金叉、量价齐升 | 2 | 箱体突破、新高突破 |
| 均线 | 多均线突破、多均线回踩、多均线趋势、均线观察、震荡市精准回踩、熊市超跌反弹 | 5 | 熊市超跌反弹 |
| 买入信号 | 回调买入、RSI超卖、MACD金叉、均线跌破、动量突破、均线突破、MACD死叉 | 5 | 均线跌破、MACD死叉 |
| 多因子 | 高股息+低波防御、医药多因子价值+质量、林园多因子 | 2 | 林园多因子 |

**没有「已退役」的策略** —— 历史产出集合 ⊆ 代码侧集合。
5 个零产出策略的原因各不相同，值得在页面上如实标注：

| 策略 | 为什么 0 产出 |
|---|---|
| 箱体突破 / 新高突破 | `strategies/` 里有 detect 函数，但未接进生产选股路径 |
| 熊市超跌反弹 | `candidate_rules.py:296` 定义了，但未触发 |
| 均线跌破 / MACD死叉 | `signal_rules.py` 里定义，未被买入信号板选中 |
| 林园多因子 | 依赖 `fundamentals_history`（**0 行**）+ 行业白名单（行业 0/331）⇒ 必然 0 产出 |

**同一策略可出现在多个 kind**（`布林超卖反弹` 同时在「信号策略」和「均线」板）
⇒ **kind 是属性，不是身份**；研究页以规范策略为键。

> ⚠️ **规范策略清单必须显式声明 + 测试锁定**，不能靠运行时扫描代码拼。
> `research/registry.py` 显式列出 21 个规范策略（id / 显示名 / 族 / 来源），
> 由 `test_research_registry.py` 断言两条覆盖：
> ① `daily_picks` 里出现的每个归一化名都在清单里；
> ② 策略模块（`strategies/`、`candidate_rules.py`、`signal_rules.py`、`pick_history.py`）
>    里的每个策略名字面量都在清单里。
> ⇒ 清单不会静默漂移，也不会漏掉「注册了但没跑」的策略。

### 2.4 策略已判定样本（`pick_outcomes`，真实数据）

| 策略 | 已判定 | 胜率 | 期望 |
|---|---:|---:|---:|
| 高股息+低波防御 | 5,807 | 46.5% | +0.00125% |
| 回调买入 | 3,554 | 44.3% | +0.00219% |
| 动量突破 | 1,422 | 46.3% | +0.00804% |
| RSI超卖 | 85 | 62.4% | +0.02130% |
| 医药多因子价值+质量 | 148 | 41.9% | −0.00699% |
| KDJ低位金叉 | 3,908 | 33.5% | −0.00396% |
| 量价齐升 | 1,397 | 28.6% | −0.01620% |

> 这些数字是**真实数据，不是 bug**。一期把它们如实呈现，不修饰、不粉饰。
>
> ⚠️ 注意口径：`pick_outcomes` 的 `MAX(date)` 是 **2026-12-07**，但那是**有行**的日期
> —— 最后一有**已判定**样本（`win IS NOT NULL AND exit_reason IS NOT NULL`）的日期是
> **2026-11-23**。中间 10 个交易日（11-24 ~ 12-07）有行但 `win=NULL`
> （`MAX_HOLD=10`，需要未来 10 根 K 线才能判定）。
> ⇒ **评估基准日 = 2026-11-23**，不是 12-07。

---

## 3. ⚠️ 实施前必读：三个会让结论失真的缺陷

这一节是整个设计的地基。**先读完再动手。**

### 3.1 回测基准是假的，且方向相反

`ma_backtest.py:356`：

```python
benchmark_daily_return = sum(stock.prices[end_idx+1]/stock.prices[end_idx]-1
                             for stock in aligned_stocks)/len(aligned_stocks)
```

即「前 50 只股票的等权均值」。`index_data_provider.py:16-20` 实测证伪：

| 同期 | 真实沪深300 | 等权均价 |
|---|---|---|
| 变动 | **−6.1%** | **+20.4%** |

⇒ **方向相反**。用等权均价当基准，任何「超额收益」结论都不可信。

**修法**：新增 `index_prices` 表落真实指数，`ma_backtest.py` 与一期新指标一律以
`sh000300` 为基准。

### 3.2 基本面回测带未来函数

`build_market_from_db(db_path, min_days, max_days, as_of=date)` 只对**价格**做了
`as_of` 截断；基本面取自 `get_fundamentals(conn)`，而 `fundamentals` 是：

```
301 行，全部 updated_at = '2026-10-25 08:40:04'
```

**单日快照，无 `available_at`/公告日**。⇒ 重算任意历史某天的选股，基本面因子都来自
2026-10-25 ⇒ 严重未来函数。

**一期对策**：不修数据（第二期做），但**在研究页显式降级标注**（§10.4）。
基本面策略的样本外结论一律带 caveat。

### 3.3 回测基准框架另有空壳

`backtest/config.py:28` 有 `suspended: Set[str]` 字段，但 `backtest/example.py:58`
永远传 `set()`；`backtest/engine.py:21` 的 `benchmark_data` 参数**无任何调用方**。
⇒ `backtest/` 目录当前没有生产价值，一期不基于它。

### 3.4 附带发现：5 个死因子在静默吃权重

`indicators.z_score_normalize` 对常量输入返回 `[50.0]*n`（`indicators.py:27`），
所以以下因子**不报错、零区分度**，但权重照算：

| 因子 | 恒定值 | 医药多因子权重 | 高股息权重 |
|---|---|---:|---:|
| `cash_div_ratio` | 0.0 | 10% | 5% |
| `ev_ebitda` | 0.0 | 10% | 0% |
| `rd_expense_ratio` | 0.0 | 5% | 0% |
| `dividend_payout_ratio` | 0.0 | — | 0% |
| `peg` | 1.0 | — | 0% |

⇒ 医药多因子 **25% 的权重是常量**。实测其 18 只候选的 score 只在 71.30~81.31 之间。

**一期对策**：不动策略权重（会改变选股结果，超出一期范围），但**在研究页显示
「该策略的因子中存在无效因子」**（由 `research/` 检测常量因子得出），列入 §9 的
数据质量警告。

---

## 4. 架构

```
              ┌──────────────────────────────────────────────┐
              │  research/   纯函数内核（无 IO、无 Flask 依赖）  │
              │                                               │
 hs300.db ────┤ registry.py  62 原始名 → 15 规范策略 + 族        │
 index_prices ┤ states.py    状态机推导 + 变更轨迹              │
 pick_outcomes┤ metrics.py   5 类胜率 + 风险指标                │
 daily_picks ─┤ gates.py     §7.1 六项门槛（三态判定）          │
 market_regime─┤ scoring.py   §7.2 五维评分 + 覆盖度             │
 strategy_conf─┤ oos.py       时间序切分 + purge/embargo        │
              │ thresholds.py 版本化阈值（research-v1）          │
              └───────────────────┬───────────────────────────┘
                                  │
              scripts/generate_research.py   （CI 每周 + 手动可跑）
                                  │
                   site/data/research.json   （策略级评估快照）
                         ┌────────┴─────────┐
                  Flask /research      静态站 /research.html
```

### 4.1 为什么是「纯函数 + 单一 JSON」

- **零漂移**：Flask 与静态站读**同一个文件**，结构上不可能出现 `/api/stats` 缺 kelly 那类问题。
- **可单测**：`research/` 里没有一个 `import sqlite3`、没有一个 `import flask`。
  输入是明确定义的数据结构，输出是明确定义的数据结构 ⇒ 测试不需要数据库。
  上游文档 §12 要求「每次实验均可由相同数据版本、代码版本、参数得到相同结果」——
  不可测就等于不可复现。
- **策略级而非日级**：研究指标是**慢变量**（策略规则、样本、样本外结果），
  不是每天重算的东西 ⇒ 产物是「评估快照」，带评估基准日。

### 4.2 模块职责

| 模块 | 职责 | 不负责 |
|---|---|---|
| `registry.py` | 原始名 → 规范策略 id/名称/族；列出全部候选（含 0 命中的） | 状态判定 |
| `states.py` | 从（注册表, 回测, OOS, 前向样本, 冠军配置）推导状态 + 证据 | 指标计算 |
| `metrics.py` | 5 类胜率、13 项风险指标 | 门槛、评分 |
| `gates.py` | §7.1 六项门槛的三态判定 | 评分 |
| `scoring.py` | §7.2 五维评分 + 覆盖度 | 门槛 |
| `oos.py` | 时间序切分、purge/embargo、分层（年份 / 市场状态） | 指标本身 |
| `thresholds.py` | 版本化阈值常量（`config_version` 写进产物） | 任何计算 |

---

## 5. 数据层改动

### 5.1 新增 `index_prices`

```sql
CREATE TABLE IF NOT EXISTS index_prices (
    code   TEXT NOT NULL,      -- 'sh000300'
    date   TEXT NOT NULL,
    close  REAL NOT NULL,
    source TEXT NOT NULL DEFAULT 'tencent_index',
    updated_at TEXT,
    PRIMARY KEY (code, date)
);
```

- 数据源：`index_data_provider.fetch_index_daily(count=700, code='sh000300')`（已实测可用）。
- 增量：每次 `a-finder.sh site` 的同步步骤更新；CI 同步跑。
- **同时修改** `ma_backtest.py:356`：等权均价基准 → `index_prices` 真实指数。
- `index_data_provider` 已规定「拿不到时抛异常而不是返回空 list」「禁止退回等权均价代理」，
  一期沿用这两条。

### 5.2 `daily_picks` 加 5 列

```sql
ALTER TABLE daily_picks ADD COLUMN dataset_version   TEXT;  -- 行情库指纹
ALTER TABLE daily_picks ADD COLUMN strategy_version  TEXT;  -- 策略版本
ALTER TABLE daily_picks ADD COLUMN parameters_hash   TEXT;  -- 策略参数 sha256
ALTER TABLE daily_picks ADD COLUMN universe_version  TEXT;  -- 股票池指纹
ALTER TABLE daily_picks ADD COLUMN benchmark_id      TEXT;  -- 'sh000300'
```

- 写入点：`pick_history.py` 的 `upsert_picks` 调用链 + `db_repository` 的插入函数。
- **历史行留 NULL**，不伪造。页面显示「溯源缺失（2026-12-23 起）」。
- 四个版本号的定义（写进 `research/` 与 `db_repository`）：
  - `dataset_version` = `MAX(trade_date)` + 覆盖股票数 + `daily_prices` 行数 + `adj_basis` 混合情况的哈希
  - `strategy_version` = 策略 `version`（代码常量）
  - `parameters_hash` = 策略配置参数的 sha256
  - `universe_version` = 成分股 code 列表的 sha256
  - `benchmark_id` = `'sh000300'`

### 5.3 新增 `strategy_registry`

```sql
CREATE TABLE IF NOT EXISTS strategy_registry (
    strategy_id      TEXT PRIMARY KEY,
    display_name     TEXT NOT NULL,
    family           TEXT NOT NULL,
    version          TEXT NOT NULL DEFAULT '1.0.0',
    params_hash      TEXT,
    state            TEXT NOT NULL,
    state_reason     TEXT,
    state_evidence   TEXT,          -- JSON：必须是可复核的数字
    state_changed_at TEXT,
    first_seen       TEXT,
    last_seen        TEXT,
    updated_at       TEXT
);

CREATE TABLE IF NOT EXISTS strategy_state_transitions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id   TEXT NOT NULL,
    from_state    TEXT,
    to_state      TEXT NOT NULL,
    reason        TEXT,
    evidence      TEXT,              -- JSON
    evaluated_at  TEXT NOT NULL,
    data_version  TEXT
);
```

### 5.4 新增 `research_snapshots`

```sql
CREATE TABLE IF NOT EXISTS research_snapshots (
    snapshot_id     TEXT PRIMARY KEY,   -- sha256(payload)[:16]
    as_of_date      TEXT NOT NULL,
    data_through    TEXT,
    dataset_version TEXT,
    code_version    TEXT,
    config_version  TEXT,
    benchmark_id    TEXT,
    payload         TEXT NOT NULL,      -- 完整 research.json
    created_at      TEXT NOT NULL
);
```

⇒ 上游文档 §12「每次实验均可由相同数据版本、代码版本、参数得到相同结果」的审计轨迹，
同时为第二期的实验记录页打基础。

### 5.5 迁移与执行顺序

1. 建 3 张新表 + 2 处加列（`db/migrations/2026_12_23_research_page.sql`）。
2. `index_prices` 首次回填（腾讯 700 根）。
3. `daily_picks` 溯源列从**今天起**才有值（历史 NULL）。
4. `scripts/generate_research.py` 首次生成 `research.json`。

> ⚠️ **迁移文件不得使用 SQLite ≥3.53 的语法**（`ALTER COLUMN` / `DROP COLUMN` /
> `RENAME COLUMN`）。CI runner 的 Python 链接的 SQLite 更老，用了会让**冷启动直接崩**。
> 本设计只加列（`ADD COLUMN`），旧 SQLite 支持。
> 参见 CLAUDE.md「两谱系分叉」一节的「坑：迁移用了新 SQLite 语法 ⇒ CI 冷启动直接崩」。

---

## 6. 策略状态机（上游文档 §7）

### 6.1 状态集合与优先级

```
REJECTED / SUSPENDED  >  DEGRADED  >  ACTIVE  >  PAPER_TRADING
        >  OOS_VALIDATED  >  BACKTESTED  >  DISCOVERED
```

### 6.2 推导判据（全部来自库内数据，**不手工维护**）

| 状态 | 判据 |
|---|---|
| `DISCOVERED` | 策略在注册表中存在（**无论是否产出过选股**）⇒ 6 个零产出策略停在这一状态 |
| `BACKTESTED` | `strategies/report.json` 或回测产出覆盖该策略 |
| `OOS_VALIDATED` | 有滚动样本外结果，且 OOS 段通过硬门槛 |
| `PAPER_TRADING` | 有 `pick_outcomes.source='live'` 的前向样本，且前向表现未触发衰减 |
| `ACTIVE` | 在 `strategy_config.active` 中 |
| `DEGRADED` | `ACTIVE` 但前向表现跌破衰减阈值 |
| `SUSPENDED` | 曾 `PAPER_TRADING`/`ACTIVE`，触发暂停（样本不足 / 数据异常 / 衰减） |
| `REJECTED` | 曾 `BACKTESTED` 但未通过硬门槛 |

### 6.3 状态必须带可复核的证据

`state_evidence` 是 JSON，**必须包含数字**。禁止描述性字符串。

```
✅ {"live_samples": 5807, "judged": 5807, "win_rate": 0.465, "threshold": 0.38}
✅ {"oos_excess": 0.008, "threshold": 0.0, "oos_from": "2026-09-08"}
❌ "表现不佳"
❌ "近期效果不好"
```

有测试锁死（§9 `test_research_states.py`）。

### 6.4 阈值（版本化）

复用 `evolution/champion.py` 现有常量，移入 `research/thresholds.py`：

| 常量 | 值 | 用途 |
|---|---:|---|
| `MIN_GATE_SAMPLES` | 100 | 门禁评估最小样本量 |
| `WINRATE_MARGIN` | 0.01 | 胜率超基准 +1pp 直接晋升 |
| `TIE_BAND` | 0.005 | 胜率 ±0.5pp 内视为持平 |
| `ROLLBACK_MIN_LIVE` | 20 | 回滚判定的真实成交最小样本 |
| `ROLLBACK_DROP` | 0.05 | 真实胜率低于晋升基线 5pp → 回滚 |
| `EMBARGO_DAYS` | 10 | 样本外切分边界 purge（= `evolution/labeling.MAX_HOLD`） |

> 上游文档 §7.1 明确说：「具体数值门槛应在第一轮回测后依据基准分布制定并版本化，
> **不在没有数据的情况下虚构一个「胜率必须达到 70%」之类的标准**」。
> ⇒ 以上是 **v1 初值**（`config_version = "research-v1"`），页面必须标注「初值」，
> 且全部集中在 `research/thresholds.py` 便于后续基于基准分布调整。

---

## 7. 指标定义（上游文档 §4）

### 7.1 五类胜率

| 指标 | 定义 | 一期可得 |
|---|---|:-:|
| 股票正收益率 | 被选股票在持有期内收益率 > 0 的比例 | ✅ |
| 股票超额胜率 | 被选股票同期收益 > 基准指数收益的比例 | ✅（需 `index_prices`） |
| 组合正收益期比例 | 非重叠评估期间组合收益 > 0 的比例 | ✅ |
| 组合超额胜率 | 非重叠期间组合收益 > 基准的比例 | ✅ |
| 预测概率校准 | 预测 60% 的样本长期实际成功比例 | ❌ 无模型 |

**基准一律用 `sh000300`**（§3.1）。

⚠️ **「超额」必须是同持有期比较**：`outcome_pct` 是 10 日持有期收益
（`evolution/labeling.py` 判定），所以基准收益也必须取**同一个持有窗口**
（信号日 → `exit_date` 的指数涨跌）—— 不是「当天指数日收益」。
拿 10 日个股收益比 1 日指数收益会把超额胜率抬到接近 100%。

**组合评估期（cohort）**：把准封存期的交易日按**每 10 个交易日一段**切成互不重叠的 cohort。
每期的 `return` = 该 cohort 内所有已判定样本 outcome_pct 的均值；
`benchmark_return` = 该 cohort 内样本「同持有期指数收益」的均值。
年化/Shaper/Sortino 的期数用 `252 / 10 = 25.2` 期/年（不是 252）—— 否则 0.5%/10日
会被年化成 +250% 而不是约 +13%。

### 7.2 持有周期

上游文档要求 20/60/120/250 交易日。**一期只有 10 日**（`evolution/labeling.MAX_HOLD = 10`，
胜利用「10 日内触止损记负 / 触目标记胜 / 否则第 10 日收盘市价出场」判定）。

⇒ 一期页面只展示 **10 日持有周期**的指标，并在页面注明「本期仅 10 日口径；
20/60/120/250 日为第二期扩展（需要新的标注器与更长样本）」。

### 7.3 13 项风险指标

年化收益、年化超额收益、累计收益、最大回撤、年化波动率、Sharpe、Sortino、Calmar、
换手率、交易成本、容量近似、最差年度、回撤恢复时间。

- **容量近似**：无市值字段 ⇒ 用成交额近似。`amount` 89.2% 为 0（2025-12 前全无）
  ⇒ 容量指标**仅在有 amount 的区间可得**，其余标记不可得。
- **回撤恢复时间**：从最大回撤谷底回到前高的交易日数；未恢复则记 `null` 并标「未恢复」。

---

## 8. 门槛与评分（上游文档 §7.1 / §7.2）

### 8.1 门槛：三态判定

判定结果有四态：`PASS` / `FAIL` / `PARTIAL`（部分子项不可得）/ `UNAVAILABLE`（整体无法判定）。

**只有 `FAIL` 排除出排名。** `PARTIAL` 与 `UNAVAILABLE` 都不排除 —— 不可得是
「没数据可判」，FAIL 是「判了不通过」，两者绝不能混同。

> ⚠️ **这条曾写成「只有 PASS 才进入排名」，是错的**：门槛 3（行业）、门槛 5（容量）
> 对**所有**策略都是 PARTIAL，门槛 1 对基本面策略是 PARTIAL
> ⇒ 那条规则会让**整页一条都排不出来**。
> 正确规则：`eligible = (没有任何门槛项为 FAIL)`。

| # | 门槛 | 一期判定 | 不可得时 |
|---|---|---|---|
| 1 | 数据质量与时点检查通过 | 量价策略 PASS；**基本面策略 PARTIAL**（行情时点可判、基本面时点无 `available_at`） | 理由 + 需要什么数据 |
| 2 | 扣成本后封存样本外有经济意义 | PASS/FAIL（基准 `sh000300`） | — |
| 3 | 不依赖单一年份/行业/少数个股 | 年份 ✅ / 行业 ❌ / 剔除 top1 贡献后仍为正 ✅ | PARTIAL |
| 4 | 参数稍作变化结论不翻转 | ±20% 权重扰动 | 无法扰动 ⇒ 不可得 |
| 5 | 组合容量与换手可行 | 换手 ✅ / 容量 ❌（无市值 + amount 缺口） | PARTIAL |
| 6 | 无未解释的重大回测异常 | 人工标记位（`research_snapshots` 里记录） | — |

**PARTIAL 的策略仍进排名**，但：门槛格显示 `◐`、展开行写明缺什么数据、
策略卡片带 PARTIAL 标记。**不可得项不折算成 0 分** —— 它只是让覆盖度下降。

### 8.2 评分：五维 + 覆盖度

```python
total    = sum(d.weight * (d.score or 0) for d in dimensions)     # 不重归一化
coverage = sum(d.weight * d.coverage for d in dimensions)         # 加权覆盖率
```

| §7.2 维度 | 权重 | 一期 coverage | 不可得原因 |
|---|---:|---|---|
| 样本外风险调整后收益 | 30% | 1.0 | — |
| 跨年份/**行业**/市场状态稳定性 | 25% | **2/3** | 行业分类 0/331 |
| 最大回撤与下行风险 | 20% | 1.0 | — |
| 前瞻预测表现与概率校准 | 15% | **0** | 无预测模型（上游 §8） |
| 换手、成本与**容量** | 10% | **2/3** | 无市值字段 |

**每个维度的子项与一期可得性**：

| 维度 | 子项 | 一期可得 | 不可得原因 |
|---|---|---|---|
| 样本外风险调整后收益 | 样本外超额收益、样本外 Sharpe | ✅ 2/2 | — |
| 跨年份/行业/市场状态稳定性 | 分年份胜率、分市场状态胜率、**行业分层** | ⚠️ 2/3 | 行业分类 0/331 |
| 最大回撤与下行风险 | 最大回撤、Sortino、回撤恢复天数 | ✅ 3/3 | — |
| 前瞻预测表现与概率校准 | Brier、Log Loss | ❌ 0/2 | 无预测模型（上游 §8） |
| 换手、成本与容量 | 换手率、交易成本、**容量** | ⚠️ 2/3 | 无市值字段 |

**「恒不可得」的子项**（行业分层 / 容量 / Brier / Log Loss）由代码声明，
**无论计算时有没有数据都置为不可得** —— 它们的缺失是数据源问题，
不是本次计算的问题。

**换手率** = 相邻调仓日「卖出 + 买入」只数的一半 ÷ 上期持仓数（按调仓日平均）。
**交易成本** = 换手率 ×（佣金 + 滑点）+ 卖出比例 × 印花税。
⚠️ **已知近似**：费率用的是 `backtest/config.py` 的**当前默认值**
（佣金 0.00025 / 印花税 0.001 / 滑点 0.001）**回填全部历史** ——
上游文档 §5.4 明确要求「使用按交易日期生效的佣金、印花税、过户费等参数，
不将当前费率回填全部历史年份」。⇒ 页面上必须标注这个口径。

**维度的 `score`** = 该维度**可得子项**的加权均值，归一到 0–100
（子项按策略间的百分位排名归一，不设绝对阈值 —— 上游 §7.2 说这个分
「用于同类候选策略排序，不代表未来收益概率」）。
**维度的 `coverage`** = 可得子项占该维度全部子项的比例。

⇒ **覆盖度上限 = 0.30×1 + 0.25×(2/3) + 0.20×1 + 0.15×0 + 0.10×(2/3) = 0.7333**
（概率校准整个维度拿不到，稳定性与换手成本容量各缺 1/3 子项）。
产物里写 `max_possible_coverage: 0.7333`，页面必须显示这个上限，
否则用户会以为「62 分」是满分 62/100 而不是 62/73.3。

> ⚠️ **覆盖度只反映「数据不可得」，不反映「数据被污染」。**
> 基本面策略的样本外结论被 2026-10-25 快照污染 —— 那是**污染**不是**缺失**，
> 由门槛 1 的 PARTIAL + 策略卡片的 caveat 标签表达，不折进 coverage。

### 8.3 排序规则

1. 先按门槛：`eligible = true`（门槛无 FAIL）的策略才进排名。
2. 再按 `total` 降序。
3. **不同覆盖度的总分不可直接比** ⇒ 按覆盖度分组：
   `≥70%` / `50–70%` / `<50%`，**组内排名**，页面标注组名。
   （分组边界按 `max_possible_coverage = 0.7333` 校准，不是随手取的整数。）
4. 覆盖度相同则按 `total`，再按已判定样本数（样本多者更可信）。

> 有测试断言「缺维度不会让总分变高」（反重归一化锁）：同样其余条件，
> 少一个维度的策略总分必须 **≤** 多一个维度的。

---

## 9. 样本外切分与分层（上游文档 §5）

### 9.1 切分点：2026-09-08

`git log` 实测：`strategies/`、`candidate_rules.py`、`signal_rules.py`、
`market_data.py`、`indicators.py`、`market_regime.py` 的**最后一次改动是 2026-09-08**
（此后只有 2026-10-24 两个提交碰了 `strategies/convertible.py`，那是可转债，与选股无关）。

⇒ 策略规则自 2026-09-08 起**一行未改** ⇒ 这是真实的冻结点。

| 区间 | 起止 | 说明 |
|---|---|---|
| 开发期 | 2025-08-28 ~ **2026-08-24** | 策略被创建与修改；末 10 个交易日因 purge 被剔除 |
| 准封存期 | 2026-09-08 ~ **2026-11-23** | 策略代码零改动；末日 = 最后一个有已判定样本的交易日 |

- **purge / embargo**：开发期的**最后 10 个交易日样本被剔除** —— 它们的 10 日持有窗口
  与准封存期重叠，会造成标签泄漏（上游文档 §5.1 要求的 purge/embargo）。
  `EMBARGO_DAYS = 10` = `evolution/labeling.MAX_HOLD`。
- 切分点写进 `research/thresholds.py` 并版本化，**不事后移动**（上游 §5.1）。
- **评估基准日 `as_of_date` = 2026-11-23**（最后一个有已判定样本的交易日，
  不是 `pick_outcomes.MAX(date)` = 2026-12-07 —— 那个日期的样本尚未判定）。
- `data_through` = 2026-12-23（行情最新日）。两者不同，页面上要分开显示。

### 9.2 两条必须展示的 caveat

1. **配额被调整过**：`strategy_config` v1（2026-09-07）→ v2（2026-10-25）
   改了策略配额。⇒ **策略级信号评估干净，榜单级评估不干净**。页面注明。
2. **基本面策略在准封存期仍用 2026-10-25 快照** ⇒ 基本面策略的样本外结论
   **降级标注**，页面在策略卡片与展开行都显示 caveat 标签。

### 9.3 分层

| 分层 | 一期 | 说明 |
|---|---|---|
| 分年份 | ✅ | 2025 / 2026 |
| 分市场状态 | ✅ | `market_regime_daily`（bull 262 / sideways 363 / bear 66，2024-02-21 起） |
| 分行业 | ❌ | 行业分类 0/331 ⇒ 整块显示「不可得 —— 行业分类 0/331」 |
| 分市值 | ❌ | 无市值字段 |

> 上游文档 §5.2 额外要求「大盘股、中小盘股」与「不同交易制度阶段」——
> 一期不可得（无市值、无历史制度数据），在页面上列为不可得项。

### 9.4 数据质量警告必须上页面

生成产物前先做窗口内数据体检：评估窗口内任一交易日 `daily_prices` 覆盖 < 280 只
⇒ 写入 `data_warnings` 并在页头显示。

> 实测当前就有一例：`2026-12-22` / `2026-12-23` 只有 **118/300** 只
> （同步在字母序中途被打断），而 2026-12-23 的榜单 58 只票里只有 15 只有当天行情。
> 这条与本设计无关（是独立事故），但**研究页必须能显示这类警告** —— 它正是
> 上游文档 §12「失败也要保留记录」的精神。

---

## 10. 页面规格

### 10.1 路由与导航

- 新增 `/research`（Flask）与 `/research.html`（静态站），顶栏加第 4 个入口「策略研究」。
- 现有 `nav.html` 的 `active_page` 机制扩展一个取值。
- 静态站的 `.html` 改写由 `api.js:126-137` 统一处理 ⇒ 新页面沿用同一约定
  （**不要**自己另写一套路径改写）。

### 10.2 四个区块

```
┌────────────────────────────────────────────────────────────────────┐
│ 策略研究                                                            │
│ 评估基准日 2026-11-23 · 数据截至 2026-12-23 · 数据版本 2026.12.23-3 │
│ 代码版本 66a0a96 · 配置版本 research-v1 · 基准 沪深300(sh000300)     │
│ ⚠ 评估窗口内 2026-12-22 / 12-23 行情不完整（118/300 只）            │
├────────────────────────────────────────────────────────────────────┤
│ ① 策略总览 · 21 个                                                  │
│   卡片：名称 · 族 · 状态徽章 · 总分 · 覆盖度 · 样本数 · 状态理由      │
├────────────────────────────────────────────────────────────────────┤
│ ② 门槛与评分（表格，点行展开）                                       │
│   策略 │ 状态 │ 门槛1..6 │ 总分 │ 覆盖度 │ [展开]                    │
│   门槛格：✓ PASS / ✗ FAIL / ◐ PARTIAL / — 不可得                     │
│   展开：5 维度的 权重 / score / coverage / 不可得子项及原因           │
├────────────────────────────────────────────────────────────────────┤
│ ③ 胜率与风险（表格，列可排序）                                       │
│   5 类胜率 + 13 项风险指标                                           │
├────────────────────────────────────────────────────────────────────┤
│ ④ 样本外与分层                                                       │
│   开发期 ▸ 准封存期 对比条（标注 purge 10 日）                         │
│   分年份表 · 分市场状态表 · 行业分层「不可得」                        │
└────────────────────────────────────────────────────────────────────┘
```

### 10.3 状态徽章颜色

| 状态 | 色 |
|---|---|
| `ACTIVE` | 绿 |
| `PAPER_TRADING` | 橙 |
| `OOS_VALIDATED` | 蓝 |
| `BACKTESTED` / `DISCOVERED` | 灰 |
| `DEGRADED` | 黄 |
| `REJECTED` / `SUSPENDED` | 红 |

> ⚠️ `tokens.css:21-22` 把「涨」绑在 `--color-bad`（红）上 —— 状态色**必须**用独立的
> 语义 token（新增 `--color-state-*`），不要复用涨跌色。

### 10.4 不可得项的渲染

不可得项渲染为 **「不可得 + 原因」**，不是 `0`、不是空白、不是 `—`（`—` 只用于表格对齐，
且必须带 `title`/说明文字）。

```
容量        不可得 —— 无市值字段
行业分层    不可得 —— 行业分类 0/331
概率校准    不可得 —— 无预测模型（上游文档 §8，第二期）
```

### 10.5 移动端

- ≤48rem：表格复用**现有** `static/js/table.js` 的卡片式渲染（该文件已有
  table + 移动卡片两套渲染，`table.js:69-78` 与 `:82-102`）—— **不要新造一套**。
- 断点用 `tokens.css` 现有 token，不要引入新魔法值
  （现状：`base.css` 60/40rem、`app.css` 60/48/48.0625/24rem、`date-filter.css` 48rem、
  `briefing.css` 40rem —— 一期沿用 48rem，不新增）。

### 10.6 前端实现约束（来自既有 bug 教训）

| 约束 | 原因 |
|---|---|
| 自由文本进 `innerHTML` 前**必须**走 `static/js/dom.js` 的 `esc` | `briefing.js:284/308/327/357/374` 有一半没转义（XSS） |
| 错误提示必须有承接元素 | `cb.html` 没有 `#status`，`dom.js:41` 静默 `return`，错误被吞 |
| 加载态用**现有** `dom.js:76-87` 的 skeleton | `briefing.js` 自造一套，`cb.js:174-179` 又造一套 |
| 模块 import 用**单引号** | `export_json.py:441-445` 的 `?v=` 正则只匹配单引号，双引号会漏 cache-bust（整页空白） |
| 不重复实现 `dom.js` / `table.js` 已有的东西 | `briefing.js` 自造 `$` 与 `escapeHtml`，`cb.js` 手写了一遍 table |

### 10.7 产物数据契约 `research.json`

Flask 与静态站**读同一份** `site/data/research.json`（§4.1）。

```jsonc
{
  "schema_version": "1.0",
  "generated_at": "2026-12-23T17:14:42+08:00",
  "as_of_date": "2026-11-23",          // 评估基准日 = 最后一个有已判定样本的交易日
  "data_through": "2026-12-23",        // 行情最新日
  "dataset_version": "2026.12.23-3",
  "code_version": "66a0a96",
  "config_version": "research-v1",
  "benchmark": { "id": "sh000300", "name": "沪深300", "source": "tencent_index" },
  "oos_split": {
    "dev":     { "from": "2025-08-28", "to": "2026-08-24" },
    "holdout": { "from": "2026-09-08", "to": "2026-11-23" },
    "embargo_days": 10,
    "caveat": "策略代码自 2026-09-08 起未改动；期间配额被进化机制调整（strategy_config v1→v2）"
  },
  "max_possible_coverage": 0.7333,
  "data_warnings": [
    { "date": "2026-12-22", "issue": "行情不完整：118/300 只" },
    { "date": "2026-12-08", "issue": "复权口径混用：none 126 + qfq 174" }
  ],
  "strategies": [
    {
      "strategy_id": "dividend_lowvol_defensive",
      "display_name": "高股息+低波防御",
      "family": "多因子",
      "raw_name_variants": ["高股息+低波防御"],
      "state": "PAPER_TRADING",
      "state_reason": "前向 5807 样本胜率 46.5%，未在冠军配置中",
      "state_evidence": { "live_samples": 5807, "win_rate": 0.465, "threshold": 0.38 },
      "sample": { "live": 5807, "replay": 0, "judged": 5807,
                  "since": "2025-08-28", "until": "2026-11-23" },
      "gates": [
        { "id": "data_quality", "result": "PARTIAL",
          "reason": "基本面无 available_at，时点不可验证",
          "needs": "财务公告日时点化" }
      ],
      "gate_summary": { "pass": 4, "fail": 0, "partial": 1, "unavailable": 1, "eligible": true },
      "score": {
        "total": 62.4,
        "coverage": 0.7333,
        "dimensions": [
          { "id": "stability", "weight": 0.25, "score": 41, "coverage": 0.667,
            "unavailable_sub": ["行业分层"],
            "needs": "行业分类数据（当前 0/331）" }
        ]
      },
      "win_rates": {
        "stock_positive": 0.465,
        "stock_excess": 0.512,
        "portfolio_positive_period": 0.481,
        "portfolio_excess": 0.527,
        "probability_calibration": null,
        "calibration_note": "不可得：无预测模型（上游文档 §8）"
      },
      "risk": {
        "annual_return": 0.031, "annual_excess": 0.008,
        "max_drawdown": -0.124, "annual_vol": 0.152,
        "sharpe": 0.14, "sortino": 0.21, "calmar": 0.25,
        "turnover": 0.18, "cost": 0.0031,
        "capacity": null, "capacity_note": "不可得：无市值字段",
        "worst_year": "2026-05", "drawdown_recovery_days": null
      },
      "oos": {
        "dev": {}, "holdout": {},
        "by_year": [], "by_regime": [],
        "by_industry": null,
        "by_industry_note": "不可得：行业分类 0/331"
      },
      "caveats": ["基本面因子为 2026-10-25 单日快照，准封存区间内未更新"]
    }
  ]
}
```

**契约规则**：

1. `unavailable` 的值一律 `null` + 同级的 `*_note` / `reason` / `needs` 说明。
   **禁止用 `0` 冒充不可得。**
2. `state_evidence` 必须是含数字的 JSON 对象（§6.3）。
3. `gates[]` 长度 = 6，每项有 `id` 与 `result`（`PASS`/`FAIL`/`PARTIAL`/`UNAVAILABLE`）。
4. `score.dimensions` 长度 = 5，每项有 `weight` / `score` / `coverage`。
5. `score.total` 与 `score.coverage` 必须能由 `dimensions` 重算出来（测试断言）。

---

## 11. 顺手修复（5 项）

都是已确认的真 bug，独立于本设计主体，但属于「改进网站」的一部分。

| # | 问题 | 位置 | 修法 |
|---|---|---|---|
| 1 | 「高胜率」组永远不渲染（280/315 个导出文件含该 kind） | `static/js/table.js:49` 硬编码 4 个 kind 白名单 | kind 列表改为从数据取 |
| 2 | 双引号 import 漏 `?v=` cache-bust ⇒ 整页空白风险 | `export_json.py:441-445` 正则只匹配单引号 | 正则同时支持双引号 |
| 3 | LLM 产物直接进 `innerHTML`（XSS） | `static/js/briefing.js:284/308/327/357/374` | 全量走 `dom.js` 的 `esc` |
| 4 | 4 天历史简报是空页（市场概况/建议全空） | `briefing-input.json` 只存当天一份；`briefing.js:393-402` 用 `input.date === date` 把门 | 按日期归档 + 合并时不看该条件 |
| 5 | CB 页错误提示被静默吞掉 | `cb.html` 未 include `status_bar.html`；`dom.js:41` `if (!el) return;` | 补元素或改 `dom.js` |

---

## 12. 第二期接口与前置

### 12.1 第一期留给第二期的接口

- `research/registry.py` —— 策略注册表，第二期新增 S001/S002/S003 时只加条目。
- `research/gates.py` / `scoring.py` —— 门槛与评分框架，第二期直接复用。
- `research_snapshots` 表 —— 第二期「实验记录页」的存储底座。
- `research.json` 的 `schema_version` —— 第二期扩字段时递增。

### 12.2 第二期的前置条件（**缺一不可**）

| 前置 | 现状 | 需要 |
|---|---|---|
| **基本面时点化** | `fundamentals` 单日快照（2026-10-25），无 `available_at` | 带公告日的时序表；`build_market_from_db` 的基本面也要做 `as_of` 截断 |
| **行业分类** | 0/331 | 覆盖全部 331 只的申万/中证行业；解锁行业内分位与行业权重上限 |
| **死因子** | 5 个恒定因子占 25%/5% 权重 | 补字段或从权重里移除（**两者都要在页面上说明**） |
| **成分历史版本** | 无 ⇒ 幸存者偏差 | 历史成分快照，否则低波/价值类策略的结论系统性高估 |
| **退市/ST/停牌** | 全无 | 否则 §6 的不可妥协偏差控制第 2 条无法满足 |
| **多重试验校正** | 无 | 第二期要同时验证三类策略 × 多组权重 ⇒ 必须有 BH-FDR 或至少报告试验次数 N |

### 12.3 第二期策略映射（上游文档 §3）

| 上游 | 现状 | 第二期动作 |
|---|---|---|
| S001 低波动价值 | **不存在** | 新建。原料齐备：`volatility_120d` / `max_drawdown_1y` + `pe` / `pb` / `dividend_yield` |
| S002 高股息质量 | 部分存在：`高股息+低波防御`（5,807 已判定样本，胜率 46.5%） | 按上游权重重构；去掉死因子；补分红连续性（`fundamentals_history` 现为 0 行） |
| S003 质量价值 | 部分存在：`医药多因子价值+质量`（仅 148 样本，每天出 2 只） | 先解行业过滤与合并截断问题；补 `available_at` |

---

## 13. 诚实性红线（写进代码注释与测试）

1. **算不出来就 `null` + `reason` + `needs`，禁止用 `0` 冒充。** `0` 只表示「真的是 0」。
2. **覆盖度必须与总分同屏**，并显示 `max_possible_coverage`（0.7333）。
3. **不同覆盖度的总分不可直接比** ⇒ 分组排名，页面标注组名与「该名次在 X% 覆盖下得出」。
4. **基本面策略的样本外结论必须带 caveat 标签**（无 `available_at`）。
5. **数据质量事故必须上页面**（覆盖 < 280 只、复权口径混用、无效因子）。
6. **阈值是 v1 初值**，页面注明，且集中在 `research/thresholds.py` 可版本化调整。
7. **「超额」一律以 `sh000300` 计算**，禁止使用等权均价代理。
8. **失败策略也保留记录**，不从产物里删除（上游文档 §12）。
9. **收益为负就显示负值**。上游文档 §4：「胜率不能脱离盈亏比解释」；
   CLAUDE.md 已记录 precedent —— `track_record` 命中率 37.8% / 均收益 −0.0082%
   是**真实数据不是 bug**，不许在实现时「修好看」。

---

## 14. 测试

| 文件 | 锁住什么 |
|---|---|
| `test_research_registry.py` | 62 原始名 → 21 规范策略；「（N次）」后缀归并；同一策略跨 kind 归一；**清单覆盖 `daily_picks` 全部归一化名 + 策略模块全部名字面量**（双向，防漂移）；0 产出的 6 个策略也在列表里 |
| `test_research_states.py` | 状态推导；优先级；**`state_evidence` 必须含数字**（禁描述性字符串） |
| `test_research_metrics.py` | 5 类胜率定义；「超额」基准是 `sh000300` 而非等权均价；Sharpe/Sortino/Calmar；回撤恢复时间未恢复时为 `null` |
| `test_research_scoring.py` | 覆盖度公式；不可得维度贡献 0；**缺维度不会让总分变高**；分组规则 |
| `test_research_gates.py` | 门槛三态；PARTIAL 与 FAIL 的区分；`eligible` 只由 FAIL 决定 |
| `test_research_oos.py` | 切分点固定；purge 10 日；train/test 不重叠；切分点来自配置而非硬编码散落 |
| `test_research_export.py` | `research.json` 必填字段；页面引用的每条 JSON 路径都存在 |
| `test_research_page.py` | 不可得项渲染成「不可得 + 原因」而非 0/空白；**escapeHtml 全覆盖**；错误提示有承接元素 |
| `test_index_prices.py` | 指数同步与增量；`ma_backtest.py` 不再引用等权均价基准 |
| `test_tip_feature.py`（已有） | 不回归 —— 导出仍须拷 `static/images/` |

**风格要求**：`research/` 的测试**不建数据库**，用固定 fixture 喂纯函数。

---

## 15. 交付分批

### 第一期（本 spec）

| 步骤 | 内容 |
|---|---|
| 1 | 迁移：3 张新表 + `daily_picks` 5 列 + `index_prices` |
| 2 | `index_prices` 首次回填 + `ma_backtest.py` 基准替换 |
| 3 | `research/` 六个模块 + `thresholds.py` |
| 4 | `scripts/generate_research.py` → `site/data/research.json` + `research_snapshots` |
| 5 | `/research` 页（模板 + JS + CSS）+ 导航入口 |
| 6 | 顺手修复 5 项（§11） |
| 7 | 测试 9 个文件 + 跑全量 `pytest tests/` |
| 8 | CI 接入：每周生成一次研究快照（`weekly-evolve.yml` 或新 workflow） |

### 第二期（另起 spec）

S001/S002/S003 基本面策略 + 前置数据补齐（§12.2）+ 实验记录页 + `NO_TRADE`。

---

## 16. 参考

1. 上游：`YCU Space｜A 股策略研究与验证方案 v1.0`（2026-12-23）——
   本设计的 §6/§7/§8/§9 分别对应其 §7 / §4 / §7.1–7.2 / §5。
2. `docs/superpowers/specs/2026-12-09-strategy-regime-stratified-stats-design.md` ——
   市场状态口径（指数时间序列 vs 横截面）与 `market_regime_daily` 的用法。
3. `docs/superpowers/specs/2026-12-08-kelly-driven-stop-and-sizing-design.md` ——
   凯利参数口径（`time` 出场必须计入等三条硬约束）。
4. CLAUDE.md —— CI 谱系、迁移 SQLite 版本门禁、ETF/计划下线史、诚实性 precedent。
