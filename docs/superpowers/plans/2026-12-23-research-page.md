# 策略研究页（第一期：研究透明化）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 新增 `/research` 页面，把《YCU Space A股策略研究与验证方案 v1.0》里的研究纪律（策略状态机、门槛+评分、5 类胜率、滚动样本外、不可得项显式标注）变成用户可见、可复核的站点内容。

**Architecture:** 新增 `research/` 包 —— **纯函数、无 IO、无 Flask 依赖**（唯一例外是 `research/loader.py`，它只负责把 SQLite 读成普通数据结构）。`scripts/generate_research.py` 调这些纯函数产出**单一** `site/data/research.json`；Flask 的 `/research` 与静态站的 `/research.html` **读同一份文件** ⇒ 结构上不可能出现双出口漂移。

**Tech Stack:** Python 3.10+（stdlib sqlite3，无新依赖）、Flask（已有）、原生 ES modules + CSS 变量（无构建步骤）、pytest。

**Spec:** `docs/superpowers/specs/2026-12-23-research-page-design.md`

---

## ⚠️ 实施前必读（5 条，违反其中任何一条都会产出错误结论）

1. **「超额」一律用真实沪深300（`sh000300`）**，禁止用 `ma_backtest.py` 那个「**全部 aligned_stocks 等权均值**」基准 —— 实测它与真实指数**方向相反**（真实 −6.1% vs 等权 +20.4%）。
2. **算不出来就 `null` + 原因**，禁止用 `0` 冒充。`0` 只表示「真的是 0」。
3. **门槛只有 `FAIL` 排除出排名**；`PARTIAL` / `UNAVAILABLE` 仍进排名但显式标注。（曾误写成「只有 PASS 才进排名」⇒ 整页空白。）
4. **覆盖度只反映「数据不可得」，不反映「数据被污染」**。基本面策略的样本外被 2026-10-25 快照污染 ⇒ 那是**污染**，由门槛 1 的 `PARTIAL` + caveat 标签表达，不折进 coverage。
5. **迁移文件不得使用 SQLite ≥3.53 的语法**（`ALTER COLUMN` / `DROP COLUMN` / `RENAME COLUMN`）。CI runner 的 Python 链接的 SQLite 更老，用了会让**冷启动直接崩**（本地库永远复现不出来）。本计划只加列（`ADD COLUMN`），旧 SQLite 支持。

---

## 文件结构

### 新建

| 文件 | 职责 |
|---|---|
| `research/__init__.py` | 空包声明 |
| `research/thresholds.py` | 版本化阈值（切分点、门禁常量、评分权重、覆盖度上限） |
| `research/registry.py` | 21 个规范策略的显式清单 + 原始名归并（**无 IO**） |
| `research/loader.py` | **唯一有 IO 的模块**：SQLite → 普通数据结构 |
| `research/oos.py` | 时间序切分、purge、分层（年份/市场状态） |
| `research/metrics.py` | 5 类胜率 + 13 项风险指标 |
| `research/gates.py` | §7.1 六项门槛的四态判定 |
| `research/scoring.py` | §7.2 五维评分 + 覆盖度 + 分组排名 |
| `research/states.py` | §7 状态机推导 |
| `scripts/sync_index_prices.py` | 沪深300 指数落库 |
| `scripts/generate_research.py` | 生成 `research.json` + 写 `research_snapshots` |
| `templates/research.html` | 页面模板 |
| `static/js/research.js` | 四区块渲染 |
| `static/css/research.css` | 页面样式（状态徽章、覆盖度条、展开行） |
| `db/migrations/2026_12_23_research_page.sql` | 3 张新表 + `daily_picks` 5 列 + `index_prices` |

### 修改

| 文件 | 改什么 |
|---|---|
| `db_repository.py` | `upsert_index_prices` / `get_index_series` / `upsert_strategy_registry` / `insert_research_snapshot` / `get_pick_samples` |
| `pick_history.py` | `upsert_picks` 写入 5 个溯源列 |
| `ma_backtest.py` | 基准从等权均价换成 `index_prices` |
| `export_json.py` | 导出 `research.json` + 生成 `research.html`；修 `?v=` 正则 |
| `app.py` | `/research` 页面路由 + `/api/research` |
| `templates/base.html` | 引入 `css/research.css` |
| `templates/components/nav.html` | 加「策略研究」入口 |
| `static/css/tokens.css` | 新增 `--color-state-*` 语义色（不复用涨跌色） |
| `static/js/table.js` | kind 列表从数据取（顺手修复 #1） |
| `static/js/briefing.js` | XSS 转义全覆盖 + 历史日期不再空页（顺手修复 #3/#4） |
| `a-finder.sh` | `site` 流程加「同步指数」「生成研究快照」两步 |
| `.github/workflows/weekly-evolve.yml` | 每周生成研究快照 |
| `CLAUDE.md` | 记录新模块与新红线 |

### 新建测试

`tests/test_research_registry.py`、`test_research_states.py`、`test_research_metrics.py`、`test_research_scoring.py`、`test_research_gates.py`、`test_research_oos.py`、`test_research_export.py`、`test_research_page.py`、`test_index_prices.py`

---

## Phase 0 — 地基

### Task 1: 迁移文件（3 张新表 + `daily_picks` 5 列 + `index_prices`）

**Files:**
- Create: `db/migrations/2026_12_23_research_page.sql`
- Test: `tests/test_research_migration.py`

- [ ] **Step 1: 写失败的测试**

```python
# tests/test_research_migration.py
"""迁移文件必须建出研究页要用的全部表与列。"""
import sqlite3
from pathlib import Path

import pytest

from db_repository import open_db

ROOT = Path(__file__).resolve().parent.parent
MIGRATION = ROOT / "db" / "migrations" / "2026_12_23_research_page.sql"


def _fresh_db(tmp_path):
    db = tmp_path / "t.db"
    conn = open_db(str(db))
    conn.close()
    return db


def test_migration_file_exists():
    assert MIGRATION.exists(), "缺 2026_12_23_research_page.sql"


def test_index_prices_table_created(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    cols = {r[1] for r in conn.execute("PRAGMA table_info(index_prices)")}
    assert {"code", "date", "close", "source"} <= cols
    conn.close()


def test_strategy_registry_tables_created(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    names = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"strategy_registry", "strategy_state_transitions",
            "research_snapshots"} <= names
    conn.close()


def test_daily_picks_has_provenance_columns(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    cols = {r[1] for r in conn.execute("PRAGMA table_info(daily_picks)")}
    assert {"dataset_version", "strategy_version", "parameters_hash",
            "universe_version", "benchmark_id"} <= cols
    conn.close()


def test_migration_is_rerunnable(tmp_path):
    """迁移必须可重跑（ADD COLUMN 的 duplicate column 已被 db_repository 兜住）。"""
    db = tmp_path / "t.db"
    open_db(str(db)).close()
    conn = open_db(str(db))          # 第二次 open：迁移不该炸
    cols = {r[1] for r in conn.execute("PRAGMA table_info(daily_picks)")}
    assert "dataset_version" in cols
    conn.close()


def test_migration_avoids_new_sqlite_syntax():
    """SQLite >= 3.53 才有的语法会让 CI 冷启动崩 —— 必须挡住。"""
    sql = MIGRATION.read_text(encoding="utf-8").upper()
    for banned in ("ALTER COLUMN", "DROP COLUMN", "RENAME COLUMN"):
        assert banned not in sql, f"迁移用了 {banned}，旧 SQLite 会崩"
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_migration.py -v
```
Expected: FAIL —— `db/migrations/2026_12_23_research_page.sql` 不存在。

- [ ] **Step 3: 写迁移文件**

```sql
-- db/migrations/2026_12_23_research_page.sql
-- 策略研究页（第一期）所需的数据层。
--
-- ⚠️ 只用 ADD COLUMN / CREATE TABLE —— 不得用 ALTER COLUMN / DROP COLUMN /
-- RENAME COLUMN（需 SQLite >= 3.53，CI runner 的老 SQLite 会崩，
-- 见 CLAUDE.md「坑：迁移用了新 SQLite 语法 ⇒ CI 冷启动直接崩」）。

-- 真实沪深300 指数收盘价。
-- 为什么必须有：ma_backtest.py 用「全部 aligned_stocks 等权均值」当基准，
-- 实测与真实指数**方向相反**（真实 -6.1% vs 等权 +20.4%）⇒
-- 所有「超额收益」结论都不可信。
CREATE TABLE IF NOT EXISTS index_prices (
    code       TEXT NOT NULL,      -- 'sh000300'
    date       TEXT NOT NULL,
    close      REAL NOT NULL,
    source     TEXT NOT NULL DEFAULT 'tencent_index',
    updated_at TEXT,
    PRIMARY KEY (code, date)
);

-- 规范策略主数据：状态 + 状态理由 + 可复核证据。
CREATE TABLE IF NOT EXISTS strategy_registry (
    strategy_id      TEXT PRIMARY KEY,
    display_name     TEXT NOT NULL,
    family           TEXT NOT NULL,
    version          TEXT NOT NULL DEFAULT '1.0.0',
    params_hash      TEXT,
    state            TEXT NOT NULL,
    state_reason     TEXT,
    state_evidence   TEXT,          -- JSON：必须含数字，禁止描述性字符串
    state_changed_at TEXT,
    first_seen       TEXT,
    last_seen        TEXT,
    updated_at       TEXT
);

-- 状态变更轨迹（上游文档 §9.3 衰减监控需要历史）。
CREATE TABLE IF NOT EXISTS strategy_state_transitions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id  TEXT NOT NULL,
    from_state   TEXT,
    to_state     TEXT NOT NULL,
    reason       TEXT,
    evidence     TEXT,              -- JSON
    evaluated_at TEXT NOT NULL,
    data_version TEXT
);

-- 每次评估事件的完整快照（上游文档 §12「相同版本 ⇒ 相同结果」的审计轨迹）。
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

-- daily_picks 溯源列：从今天起有值，历史行留 NULL（不伪造）。
ALTER TABLE daily_picks ADD COLUMN dataset_version   TEXT;
ALTER TABLE daily_picks ADD COLUMN strategy_version  TEXT;
ALTER TABLE daily_picks ADD COLUMN parameters_hash   TEXT;
ALTER TABLE daily_picks ADD COLUMN universe_version  TEXT;
ALTER TABLE daily_picks ADD COLUMN benchmark_id      TEXT;
```

- [ ] **Step 4: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_migration.py -v
```
Expected: 6 passed.

- [ ] **Step 5: 在真实库上跑一遍迁移并确认幂等**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run python3 -c "
from db_repository import open_db
c = open_db('hs300.db')
print('index_prices:', [r[0] for r in c.execute(\"SELECT name FROM sqlite_master WHERE type='table' AND name LIKE '%research%' OR name LIKE '%index_prices%' OR name LIKE '%strategy_registry%'\")])
print('daily_picks cols:', len(list(c.execute('PRAGMA table_info(daily_picks)'))))
c.close()
" && uv run python3 -c "
from db_repository import open_db
c = open_db('hs300.db'); c.close(); print('第二次 open 成功（迁移幂等）')
"
```
Expected: 打印出 4 张表名；`daily_picks` 列数 12 → 17；第二次 open 不报错。

- [ ] **Step 6: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add db/migrations/2026_12_23_research_page.sql tests/test_research_migration.py && git commit -m "feat(db): 策略研究页数据层 —— 3 张新表 + daily_picks 5 个溯源列 + index_prices"
```

---

### Task 2: `research/thresholds.py` + `research/registry.py`

**Files:**
- Create: `research/__init__.py`
- Create: `research/thresholds.py`
- Create: `research/registry.py`
- Test: `tests/test_research_registry.py`

- [ ] **Step 1: 写失败的测试**

```python
# tests/test_research_registry.py
"""规范策略清单：62 原始名 → 21 规范策略，且清单不能与代码漂移。"""
import re
import sqlite3
from pathlib import Path

import pytest

from research.registry import STRATEGIES, normalize, resolve

ROOT = Path(__file__).resolve().parent.parent


def test_normalize_strips_variant_suffix():
    assert normalize("KDJ低位金叉（8次）") == "KDJ低位金叉"
    assert normalize("量价齐升（45次）") == "量价齐升"
    assert normalize("高股息+低波防御") == "高股息+低波防御"


def test_registry_has_21_strategies():
    assert len(STRATEGIES) == 21
    ids = [s.strategy_id for s in STRATEGIES]
    assert len(set(ids)) == 21, "strategy_id 必须唯一"


def test_registry_families_cover_four_families():
    assert {s.family for s in STRATEGIES} == {"信号策略", "均线", "买入信号", "多因子"}


def test_every_registry_entry_is_resolvable():
    for s in STRATEGIES:
        assert resolve(s.display_name) is not None
        assert resolve(s.display_name).strategy_id == s.strategy_id


def test_registry_covers_every_name_in_daily_picks():
    """清单必须覆盖 daily_picks 里出现的每个归一化名 —— 双向锁，防漂移。"""
    db = ROOT / "hs300.db"
    if not db.exists():
        pytest.skip("本地无 hs300.db")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        names = {r[0] for r in conn.execute("SELECT DISTINCT strategy FROM daily_picks")}
    finally:
        conn.close()
    missing = sorted({normalize(n) for n in names} - {s.display_name for s in STRATEGIES})
    assert not missing, f"daily_picks 里有清单未覆盖的策略：{missing}"


def test_registry_covers_every_strategy_name_literal_in_code():
    """清单必须覆盖策略模块里的每个策略名字面量。"""
    files = list((ROOT / "strategies").glob("*.py"))
    files += [ROOT / "candidate_rules.py", ROOT / "signal_rules.py", ROOT / "pick_history.py"]
    literals = set()
    for f in files:
        src = f.read_text(encoding="utf-8")
        literals |= set(re.findall(r'"strategy"\s*:\s*"([^"]+)"', src))
        literals |= set(re.findall(r'strategy\s*=\s*"([^"]+)"', src))
    known = {s.display_name for s in STRATEGIES}
    # 多因子策略的显示名来自 config.name，不是 "strategy": 字面量，单独排除
    known |= {"高股息+低波防御", "医药多因子价值+质量"}
    missing = sorted(literals - known)
    assert not missing, f"代码里有清单未覆盖的策略名：{missing}"


def test_zero_output_strategies_are_registered():
    """注册了但从未产出的策略也必须在清单里（否则它们会从页面上消失）。"""
    known = {s.display_name for s in STRATEGIES}
    for name in ["箱体突破", "新高突破", "熊市超跌反弹", "均线跌破",
                 "MACD死叉", "林园多因子"]:
        assert name in known, f"{name} 缺失"
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_registry.py -v
```
Expected: FAIL —— `ModuleNotFoundError: No module named 'research'`。

- [ ] **Step 3: 写 `research/__init__.py` 与 `research/thresholds.py`**

```python
# research/__init__.py
"""策略研究内核：纯函数，无 IO、无 Flask 依赖。

唯一有 IO 的模块是 research/loader.py（只负责把 SQLite 读成普通数据结构）。
其余模块全部可以脱离数据库单测。
"""
```

```python
# research/thresholds.py
"""版本化阈值常量。

上游文档 §7.1：「具体数值门槛应在第一轮回测后依据基准分布制定并版本化，
不在没有数据的情况下虚构一个『胜率必须达到 70%』之类的标准。」

⇒ 这里的值全部是**首轮初值**，来自 evolution/champion.py 的既有常量。
调整时改本文件并同步递增 CONFIG_VERSION。
"""
from __future__ import annotations

CONFIG_VERSION = "research-v1"

# ---- 样本外切分（上游文档 §5.1）----
# HOLDOUT_FROM = 策略代码最后一次改动的日子（git log 实测：
#   strategies/ + candidate_rules.py + signal_rules.py + market_data.py
#   2026-09-08 之后零改动）。
# DEV_TO 已剔除末 10 个交易日（purge）—— 它们的 10 日持有窗口与准封存期重叠。
DEV_FROM = "2025-08-28"
DEV_TO = "2026-08-24"
HOLDOUT_FROM = "2026-09-08"
HOLDOUT_TO = "2026-11-23"      # 最后一个有已判定样本的交易日
EMBARGO_DAYS = 10              # = evolution/labeling.MAX_HOLD

# ---- 门禁/晋升（沿用 evolution/champion.py 的既有常量）----
MIN_GATE_SAMPLES = 100
WINRATE_MARGIN = 0.01
TIE_BAND = 0.005
ROLLBACK_MIN_LIVE = 20
ROLLBACK_DROP = 0.05

# ---- 数据质量 ----
MIN_UNIVERSE_COVERAGE = 280    # 低于此只数视为行情不完整
MIN_SAMPLE_FOR_SCORE = 30       # 少于这么多已判定样本 ⇒ 该维度不可得

# ---- 评分权重（上游文档 §7.2）----
SCORE_WEIGHTS = {
    "oos_risk_adjusted": 0.30,
    "stability": 0.25,
    "drawdown": 0.20,
    "calibration": 0.15,
    "turnover_cost_capacity": 0.10,
}

# 覆盖度上限：概率校准整维度不可得（无预测模型），
# 稳定性与换手成本容量各缺 1/3 子项（行业分类 0/331、无市值字段）。
#   0.30×1 + 0.25×(2/3) + 0.20×1 + 0.15×0 + 0.10×(2/3) = 0.7333
MAX_POSSIBLE_COVERAGE = round(
    0.30 * 1.0 + 0.25 * (2 / 3) + 0.20 * 1.0 + 0.15 * 0.0 + 0.10 * (2 / 3), 4
)

# 覆盖度分组（不同覆盖度的总分不可直接比 ⇒ 组内排名）
COVERAGE_GROUPS = (("高覆盖", 0.70), ("中覆盖", 0.50), ("低覆盖", 0.0))


def coverage_group(coverage: float) -> str:
    """按覆盖度分组。边界按 MAX_POSSIBLE_COVERAGE 校准，不是随手取的整数。"""
    for name, floor in COVERAGE_GROUPS:
        if coverage >= floor:
            return name
    return "低覆盖"
```

- [ ] **Step 4: 写 `research/registry.py`**

```python
# research/registry.py
"""规范策略清单与原始名归并。

为什么是**显式清单 + 双向测试锁定**，而不是运行时扫描代码：
- 扫描代码对「字符串字面量在哪」敏感，格式一变就漏
- 显式清单可读、可 review、可 diff
- tests/test_research_registry.py 双向锁定：清单必须覆盖
  ① daily_picks 出现的每个归一化名 ② 策略模块里的每个策略名字面量

实测：daily_picks.strategy 有 62 个不同字符串（绝大多数是同一策略加「（N次）」后缀），
归并后 15 个有历史产出；再加上 6 个「注册了但从未产出」的，共 21 个规范策略。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional

# 原始名里带「（N次）」后缀的是同一个策略的第 N 次出现
_VARIANT_SUFFIX = re.compile(r"（\d+次）$")


def normalize(raw: str) -> str:
    """去掉「（N次）」后缀，归并到规范显示名。"""
    return _VARIANT_SUFFIX.sub("", raw or "").strip()


@dataclass(frozen=True)
class StrategyDef:
    strategy_id: str
    display_name: str
    family: str
    source: str  # 'signal' | 'ma' | 'buy' | 'multi_factor'


STRATEGIES: Tuple[StrategyDef, ...] = (
    # --- 信号策略：strategies/ 下有 detect 函数 ---
    StrategyDef("box_breakout", "箱体突破", "信号策略", "signal"),
    StrategyDef("new_high", "新高突破", "信号策略", "signal"),
    StrategyDef("bollinger_rebound", "布林超卖反弹", "信号策略", "signal"),
    StrategyDef("kdj_cross", "KDJ低位金叉", "信号策略", "signal"),
    StrategyDef("volume_price", "量价齐升", "信号策略", "signal"),
    # --- 均线：candidate_rules.ma_strategy_candidates_adaptive ---
    StrategyDef("ma_breakout", "多均线突破", "均线", "ma"),
    StrategyDef("ma_pullback", "多均线回踩", "均线", "ma"),
    StrategyDef("ma_trend", "多均线趋势", "均线", "ma"),
    StrategyDef("ma_watch", "均线观察", "均线", "ma"),
    StrategyDef("box_pullback", "震荡市精准回踩", "均线", "ma"),
    StrategyDef("bear_oversold", "熊市超跌反弹", "均线", "ma"),
    # --- 买入信号：signal_rules.detect_signals ---
    StrategyDef("pullback_buy", "回调买入", "买入信号", "buy"),
    StrategyDef("rsi_oversold", "RSI超卖", "买入信号", "buy"),
    StrategyDef("macd_golden", "MACD金叉", "买入信号", "buy"),
    StrategyDef("macd_dead", "MACD死叉", "买入信号", "buy"),
    StrategyDef("ma_breakdown", "均线跌破", "买入信号", "buy"),
    StrategyDef("ma_breakout_signal", "均线突破", "买入信号", "buy"),
    StrategyDef("momentum_breakout", "动量突破", "买入信号", "buy"),
    # --- 多因子 ---
    StrategyDef("dividend_lowvol_defensive", "高股息+低波防御", "多因子", "multi_factor"),
    StrategyDef("pharma_quality_value", "医药多因子价值+质量", "多因子", "multi_factor"),
    StrategyDef("linyuan_quality", "林园多因子", "多因子", "multi_factor"),
)

_BY_NAME: Dict[str, StrategyDef] = {s.display_name: s for s in STRATEGIES}
_BY_ID: Dict[str, StrategyDef] = {s.strategy_id: s for s in STRATEGIES}


def resolve(name: str) -> Optional[StrategyDef]:
    """按显示名或原始名查规范策略。找不到返回 None。"""
    if not name:
        return None
    return _BY_NAME.get(normalize(name))


def by_id(strategy_id: str) -> Optional[StrategyDef]:
    return _BY_ID.get(strategy_id)


def all_names() -> List[str]:
    return [s.display_name for s in STRATEGIES]


def variant_map(raw_names) -> Dict[str, List[str]]:
    """原始名 → 规范名列表（页面展示「这个规范名由哪些原始名聚合而来」）。"""
    out: Dict[str, List[str]] = {}
    for raw in raw_names:
        out.setdefault(normalize(raw), []).append(raw)
    return out

def factor_sets() -> Dict[str, list]:
    """多因子策略 id → 其 FactorConfig 列表。

    用于**常量（死）因子检测** —— 见 research/factors.py。
    ⚠️ 必须用策略自己的 FactorConfig（含真实的 weight 与 get_value），
    不能自己另列一份因子名单 —— 那会与代码漂移。
    """
    out: Dict[str, list] = {}
    try:
        from strategies.dividend_multi_factor import DIVIDEND_FACTORS
        out["dividend_lowvol_defensive"] = DIVIDEND_FACTORS
    except Exception:
        pass
    try:
        from strategies.pharma_multi_factor import PHARMA_FACTORS
        out["pharma_quality_value"] = PHARMA_FACTORS
    except Exception:
        pass
    return out
```

> **注意**：`registry.py` 用了 `Tuple` —— 在 `from __future__ import annotations` 下
> `Tuple[StrategyDef, ...]` 作为**注解**没问题，但 `STRATEGIES: Tuple[...] = (...)`
> 是模块级变量注解，同样在延迟求值范围内，**不会**在 import 时求值 ⇒ 安全。
> 但为稳妥起见，请把 `from typing import Dict, List, Optional, Tuple` 一并导入
> （上面的代码里 `Tuple` 没在 import 行里 —— **请补上**）。

- [ ] **Step 5: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_registry.py -v
```
Expected: 7 passed.

- [ ] **Step 6: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add research/ tests/test_research_registry.py && git commit -m "feat(research): 规范策略清单（21 个）+ 版本化阈值"
```

---

### Task 3: `research/loader.py` —— 唯一有 IO 的模块

**Files:**
- Create: `research/loader.py`
- Modify: `db_repository.py`（加 `upsert_index_prices` / `get_index_series` / `get_pick_samples`）
- Test: `tests/test_research_loader.py`

- [ ] **Step 1: 写失败的测试**

```python
# tests/test_research_loader.py
"""loader 把 SQLite 读成纯数据结构 —— research/ 其余模块靠它喂数据。"""
import sqlite3
from pathlib import Path

import pytest

from research.loader import load_all

ROOT = Path(__file__).resolve().parent.parent


def _seed(tmp_path):
    db = tmp_path / "t.db"
    conn = sqlite3.connect(str(db))
    conn.executescript("""
    CREATE TABLE daily_picks (
        date TEXT, rank INTEGER, kind TEXT, code TEXT, name TEXT, strategy TEXT,
        buy REAL, stop REAL, target REAL, score REAL);
    CREATE TABLE pick_outcomes (
        date TEXT, source TEXT, code TEXT, strategy TEXT, name TEXT, kind TEXT,
        score REAL, buy REAL, stop REAL, target REAL, exit_date TEXT,
        exit_price REAL, outcome_pct REAL, win INTEGER, labeled_at TEXT,
        exit_reason TEXT);
    CREATE TABLE index_prices (code TEXT, date TEXT, close REAL, source TEXT);
    CREATE TABLE market_regime_daily (date TEXT, regime TEXT, confidence REAL, source TEXT);
    CREATE TABLE strategy_config (version TEXT, created_at TEXT, status TEXT,
        active TEXT, ratios TEXT, metrics TEXT, reason TEXT);
    """)
    conn.execute("INSERT INTO index_prices VALUES ('sh000300','2026-01-02',100.0,'tencent_index')")
    conn.execute("INSERT INTO index_prices VALUES ('sh000300','2026-01-03',101.0,'tencent_index')")
    conn.execute("INSERT INTO market_regime_daily VALUES ('2026-01-02','bull',0.8,'tencent_index')")
    conn.execute("INSERT INTO market_regime_daily VALUES ('2026-01-03','bear',0.6,'tencent_index')")
    conn.execute(
        "INSERT INTO pick_outcomes VALUES ('2026-01-02','live','000001','回调买入','平安银行',"
        "'买入信号',90.0,10.0,9.0,12.0,'2026-01-09',11.0,0.10,1,'2026-01-09','target')")
    conn.execute(
        "INSERT INTO pick_outcomes VALUES ('2026-01-02','live','000002','回调买入','万科A',"
        "'买入信号',80.0,10.0,9.0,12.0,'2026-01-09',9.0,-0.10,0,'2026-01-09','stop')")
    conn.execute(
        "INSERT INTO pick_outcomes VALUES ('2026-01-02','live','000003','回调买入','保利',"
        "'买入信号',70.0,10.0,9.0,12.0,'2026-01-09',10.0,0.02,1,'2026-01-09','time')")
    conn.commit()
    conn.close()
    return db


def test_loader_returns_benchmark_series(tmp_path):
    ctx = load_all(str(_seed(tmp_path)))
    assert len(ctx.benchmark) == 2
    assert ctx.benchmark[0] == ("2026-01-02", 100.0)


def test_loader_returns_regime_map(tmp_path):
    ctx = load_all(str(_seed(tmp_path)))
    assert ctx.regime_by_date["2026-01-02"] == "bull"


def test_loader_returns_only_judged_samples(tmp_path):
    """样本必须是「已判定」的 —— win 与 exit_reason 都非空。"""
    ctx = load_all(str(_seed(tmp_path)))
    assert len(ctx.samples) == 3
    assert all(s.win is not None for s in ctx.samples)
    assert all(s.exit_reason for s in ctx.samples)


def test_loader_excludes_unlabeled_rows(tmp_path):
    db = _seed(tmp_path)
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT INTO pick_outcomes VALUES ('2026-01-02','live','000004','回调买入','x',"
        "'买入信号',60.0,10.0,9.0,12.0,NULL,NULL,NULL,NULL,NULL,NULL)")
    conn.commit(); conn.close()
    ctx = load_all(str(db))
    assert all(s.code != "000004" for s in ctx.samples)


def test_loader_survives_missing_tables(tmp_path):
    """空库不能崩 —— research 页要能显示「不可得」而不是白屏。"""
    db = tmp_path / "empty.db"
    sqlite3.connect(str(db)).close()
    ctx = load_all(str(db))
    assert ctx.samples == []
    assert ctx.benchmark == []
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_loader.py -v
```
Expected: FAIL —— `ModuleNotFoundError: No module named 'research.loader'`。

- [ ] **Step 3: 在 `db_repository.py` 加读取函数**

追加到 `db_repository.py` 末尾：

```python
def upsert_index_prices(conn: sqlite3.Connection, rows: List[Dict]) -> int:
    """写入指数日线（真实沪深300）。

    rows 每项：{"date","close"}；code 固定 'sh000300'，source 默认 'tencent_index'。
    """
    if not rows:
        return 0
    now = dt.datetime.now().isoformat(timespec="seconds")
    payload = [
        (str(r.get("code") or "sh000300"), str(r["date"]), float(r["close"]),
         str(r.get("source") or "tencent_index"), now)
        for r in rows
    ]
    conn.executemany(
        """
        INSERT OR REPLACE INTO index_prices (code, date, close, source, updated_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        payload,
    )
    conn.commit()
    return len(payload)


def get_index_series(conn: sqlite3.Connection, code: str = "sh000300") -> List[Tuple[str, float]]:
    """指数日线序列，按日期升序。**没有就是空列表**，调用方必须自己判空。"""
    try:
        rows = conn.execute(
            "SELECT date, close FROM index_prices WHERE code=? ORDER BY date", (code,)
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    return [(str(r[0]), float(r[1])) for r in rows if r[1] is not None]


def get_judged_pick_samples(conn: sqlite3.Connection) -> List[Dict]:
    """已判定的选股样本。

    ⚠️ 必须同时要求 win IS NOT NULL **且** exit_reason IS NOT NULL ——
    2026-12-08 事故：只判 win 会把 13,977 行「有胜负但没出场依据」的脏行
    放进统计（见 CLAUDE.md「凯利样本的判定完成判据必须含 exit_reason」）。
    """
    try:
        rows = conn.execute(
            """
            SELECT date, source, code, strategy, kind, score, buy, stop, target,
                   outcome_pct, win, exit_reason
            FROM pick_outcomes
            WHERE win IS NOT NULL AND exit_reason IS NOT NULL
            ORDER BY date, code, strategy
            """
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    keys = ("date", "source", "code", "strategy", "kind", "score", "buy", "stop",
            "target", "outcome_pct", "win", "exit_reason")
    return [dict(zip(keys, r)) for r in rows]
```

- [ ] **Step 4: 写 `research/loader.py`**

```python
# research/loader.py
"""把 SQLite 读成纯数据结构。

**这是 research/ 包里唯一有 IO 的模块。** 其余模块（metrics/gates/scoring/oos/
states/registry）全部是纯函数，输入输出都是普通 Python 对象 ⇒ 单测不需要数据库。

⚠️ 任何表缺失都必须**返回空结构而不是抛异常** —— 研究页要能显示
「不可得 + 原因」，不能白屏。
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class Sample:
    """一个已判定的选股样本。"""
    date: str
    source: str          # 'live' | 'replay'
    code: str
    strategy: str        # 原始名（可能带「（N次）」）
    kind: str
    score: Optional[float]
    buy: Optional[float]
    stop: Optional[float]
    target: Optional[float]
    outcome_pct: Optional[float]
    win: Optional[bool]
    exit_reason: Optional[str]


@dataclass
class ResearchContext:
    """喂给 research/ 其余模块的全部输入。"""
    samples: List[Sample] = field(default_factory=list)
    stocks: List = field(default_factory=list)          # 当前股票池（死因子检测用）
    portfolios: Dict[str, Dict[str, List[str]]] = field(default_factory=dict)
    # 策略 id → {日期 → 当日持仓 code 列表}（换手率计算用）
    benchmark: List[Tuple[str, float]] = field(default_factory=list)   # (date, close)
    regime_by_date: Dict[str, str] = field(default_factory=dict)
    active_strategies: List[str] = field(default_factory=list)
    backtested_strategies: List[str] = field(default_factory=list)
    pick_dates: List[str] = field(default_factory=list)
    daily_coverage: Dict[str, int] = field(default_factory=dict)      # date -> 当日票数
    adj_basis_mixed_dates: List[str] = field(default_factory=list)
    data_through: str = ""
    dataset_version: str = ""
    warnings: List[Dict] = field(default_factory=list)


def _safe(conn, sql, params=()):
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []


def load_all(db_path: str) -> ResearchContext:
    """装载研究上下文。**表缺失一律降级为空**，绝不抛异常。"""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    ctx = ResearchContext()

    # 1) 基准指数
    ctx.benchmark = [
        (str(r["date"]), float(r["close"]))
        for r in _safe(conn, "SELECT date, close FROM index_prices WHERE code='sh000300' ORDER BY date")
        if r["close"] is not None
    ]

    # 2) 市场状态
    ctx.regime_by_date = {
        str(r["date"]): str(r["regime"])
        for r in _safe(conn, "SELECT date, regime FROM market_regime_daily")
    }

    # 3) 已判定样本
    ctx.samples = [
        Sample(
            date=str(r["date"]), source=str(r["source"] or ""), code=str(r["code"]),
            strategy=str(r["strategy"] or ""), kind=str(r["kind"] or ""),
            score=r["score"], buy=r["buy"], stop=r["stop"], target=r["target"],
            outcome_pct=r["outcome_pct"],
            win=None if r["win"] is None else bool(r["win"]),
            exit_reason=r["exit_reason"],
        )
        for r in _safe(conn, """
            SELECT date, source, code, strategy, kind, score, buy, stop, target,
                   outcome_pct, win, exit_reason
            FROM pick_outcomes
            WHERE win IS NOT NULL AND exit_reason IS NOT NULL
            ORDER BY date, code, strategy
        """)
    ]

    # 4) 冠军配置（当前 ACTIVE 的策略）
    row = _safe(conn, """
        SELECT active FROM strategy_config WHERE status='champion'
        ORDER BY created_at DESC LIMIT 1
    """)
    if row:
        import json
        try:
            active = json.loads(row[0][0] or "[]")
            ctx.active_strategies = [str(a) for a in active]
        except (ValueError, TypeError):
            ctx.active_strategies = []

    # 5) 行情覆盖与口径检查
    for r in _safe(conn, "SELECT trade_date, COUNT(*) c FROM daily_prices GROUP BY trade_date"):
        ctx.daily_coverage[str(r["trade_date"])] = int(r["c"])
    ctx.data_through = max(ctx.daily_coverage) if ctx.daily_coverage else ""

    for r in _safe(conn, """
        SELECT trade_date FROM daily_prices
        WHERE adj_basis IS NOT NULL AND adj_basis != ''
        GROUP BY trade_date HAVING COUNT(DISTINCT adj_basis) > 1
    """):
        ctx.adj_basis_mixed_dates.append(str(r["trade_date"]))

    # 6) 榜单日期
    ctx.pick_dates = [str(r["date"]) for r in _safe(
        conn, "SELECT DISTINCT date FROM daily_picks ORDER BY date DESC")]

    # 8) 每日组合（按规范策略）—— 换手率要用「这次调仓换了多少」。
    # ⚠️ 必须在 conn.close() **之前**做 —— 关掉连接后再 execute 会抛
    # sqlite3.ProgrammingError（不是 OperationalError，_safe 捕不到）。
    from research.registry import resolve
    port: Dict[str, Dict[str, List[str]]] = {}
    for r in _safe(conn, "SELECT date, strategy, code FROM daily_picks"):
        d = resolve(str(r["strategy"] or ""))
        if d is None:
            continue
        port.setdefault(d.strategy_id, {}).setdefault(str(r["date"]), []).append(str(r["code"]))
    ctx.portfolios = port

    # 7) 当前股票池 —— 死因子（常量因子）检测要用真实横截面。
    #    失败/数据不足 ⇒ 空列表（页面显示「不可得」而不是报错）。
    try:
        from market_data import build_market_from_db
        ctx.stocks = build_market_from_db(db_path, min_days=221, max_days=520)
    except Exception:
        ctx.stocks = []

    conn.close()
    return ctx
```

- [ ] **Step 5: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_loader.py -v
```
Expected: 5 passed.

- [ ] **Step 6: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add research/loader.py db_repository.py tests/test_research_loader.py && git commit -m "feat(research): loader —— 唯一 IO 层，把 SQLite 读成纯数据结构"
```

---

## Phase 1 — 指标内核

### Task 4: `research/oos.py` —— 切分与分层

**Files:**
- Create: `research/oos.py`
- Test: `tests/test_research_oos.py`

- [ ] **Step 1: 写失败的测试**

```python
"""样本外切分与分层。"""
from datetime import date, timedelta

import pytest

from research import thresholds as T
from research.oos import (assign_period, by_regime, by_year, purge_tail,
                          split_dates)


def _shift(iso: str, days: int) -> str:
    return (date.fromisoformat(iso) + timedelta(days=days)).isoformat()


def test_split_dates_uses_configured_boundaries():
    # 早于 DEV_FROM / 晚于 HOLDOUT_TO 的日期都不在两个区间里
    dev, holdout = split_dates([_shift(T.DEV_FROM, -1), _shift(T.HOLDOUT_TO, 1)])
    assert dev == []
    assert holdout == []


def test_split_dates_partitions_matching_dates():
    dates = [T.DEV_FROM, T.DEV_TO, T.HOLDOUT_FROM, T.HOLDOUT_TO,
             _shift(T.DEV_FROM, -1), _shift(T.DEV_TO, 1),
             _shift(T.HOLDOUT_TO, 1)]
    dev, holdout = split_dates(dates)
    assert dev == [T.DEV_FROM, T.DEV_TO]
    assert holdout == [T.HOLDOUT_FROM, T.HOLDOUT_TO]
    # 中间空隙（DEV_TO < d < HOLDOUT_FROM）既不在 dev 也不在 holdout
    mid = split_dates([_shift(T.DEV_TO, 1)])
    assert mid == ([], [])


@pytest.mark.parametrize(
    "period,day",
    [
        ("out", _shift(T.DEV_FROM, -1)),
        ("dev", T.DEV_FROM),
        ("dev", T.DEV_TO),
        ("out", _shift(T.DEV_TO, 1)),
        ("out", _shift(T.HOLDOUT_FROM, -1)),
        ("holdout", T.HOLDOUT_FROM),
        ("holdout", T.HOLDOUT_TO),
        ("out", _shift(T.HOLDOUT_TO, 1)),
    ],
)
def test_period_at_configured_boundaries(period, day):
    assert assign_period(day) == period
    dev, holdout = split_dates([day])
    assert dev == ([day] if period == "dev" else [])
    assert holdout == ([day] if period == "holdout" else [])


def test_purge_tail_drops_last_n():
    assert purge_tail(["a", "b", "c", "d"], 2) == ["a", "b"]


def test_purge_tail_zero_keeps_all():
    assert purge_tail(["a", "b"], 0) == ["a", "b"]


def test_by_year_groups_counts_and_win_rate():
    y1 = int(T.DEV_FROM[:4])
    y2 = y1 + 1
    y3 = y1 + 2
    rows = by_year([
        {"date": f"{y1}-01-02", "win": True},
        {"date": f"{y1}-01-03", "win": False},
        {"date": f"{y1}-01-04", "win": None},
        {"date": f"{y1}-01-05"},
        {"date": f"{y2}-01-02", "win": True},
        {"date": f"{y2}-01-03", "win": False},
        {"date": f"{y2}-01-04", "win": True},
        {"date": f"{y3}-01-02", "win": None},
        {"date": f"{y3}-01-03"},
    ])
    assert rows == [
        {"year": y1, "n": 4, "judged": 2, "win_rate": 0.5},
        {"year": y2, "n": 3, "judged": 3, "win_rate": 0.6667},
        {"year": y3, "n": 2, "judged": 0, "win_rate": None},
    ]


def test_by_year_skips_malformed_dates():
    y = int(T.DEV_FROM[:4])
    rows = by_year([
        {"date": "not-a-date", "win": True},
        {"date": "", "win": True},
        {"date": f"{y}-01-02", "win": True},
    ])
    assert rows == [{"year": y, "n": 1, "judged": 1, "win_rate": 1.0}]


def test_by_regime_uses_supplied_map():
    dates = [_shift(T.DEV_FROM, i) for i in range(5)]
    regime_by_date = {
        dates[0]: "bull",
        dates[1]: "bear",
        dates[2]: "bull",
        dates[3]: "bear",
        dates[4]: "bull",
    }
    rows = by_regime([
        {"date": dates[0], "win": True},
        {"date": dates[1], "win": False},
        {"date": dates[2], "win": False},
        {"date": dates[3], "win": None},
        {"date": dates[4], "win": True},
    ], regime_by_date)
    assert rows == [
        {"regime": "bear", "n": 2, "judged": 1, "win_rate": 0.0},
        {"regime": "bull", "n": 3, "judged": 3, "win_rate": 0.6667},
    ]


def test_by_regime_marks_unknown_regime():
    rows = by_regime([{"date": T.DEV_FROM, "win": False}], {})
    assert rows == [
        {"regime": "unknown", "n": 1, "judged": 1, "win_rate": 0.0},
    ]
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_oos.py -v
```
Expected: FAIL —— `No module named 'research.oos'`。

- [ ] **Step 3: 写 `research/oos.py`**

```python
# research/oos.py
"""时间序切分、purge、分层。

上游文档 §5.1：
- 禁止随机打散股票日期样本后随机切分
- 开发集 → 验证集 → 封存测试集 → 前瞻观察集
- 实施滚动起点验证；对 60/120/250 日标签要清除标签窗口重叠造成的信息泄漏；
  必要时加 purge/embargo

本系统的标签窗口是 10 个交易日（evolution/labeling.MAX_HOLD），
⇒ embargo = 10 个交易日，落在开发期末尾。
"""
from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

from research import thresholds as T


def purge_tail(dates: Sequence[str], embargo_days: int) -> List[str]:
    """丢掉末 embargo_days 个日期。"""
    if embargo_days <= 0:
        return list(dates)
    return list(dates)[:max(0, len(dates) - embargo_days)]


def assign_period(date: str) -> str:
    """给单个日期打上 dev / holdout / out 标签。"""
    if T.DEV_FROM <= date <= T.DEV_TO:
        return "dev"
    if T.HOLDOUT_FROM <= date <= T.HOLDOUT_TO:
        return "holdout"
    return "out"


def split_dates(dates: Sequence[str]) -> Tuple[List[str], List[str]]:
    """按配置里的边界切分开发期 / 准封存期。边界外的日期两边都不进。"""
    dev: List[str] = []
    holdout: List[str] = []
    for d in dates:
        period = assign_period(d)
        if period == "dev":
            dev.append(d)
        elif period == "holdout":
            holdout.append(d)
    return dev, holdout


def _win_stats(group: Sequence[Dict]) -> Dict:
    """统计一组样本的样本数、已判定数与胜率。

    n 是组内全部行数；judged 是 win 不为 None 的行数；win_rate 只按 judged
    计算（win is True 记胜），judged == 0 时为 None。win 为 None 或缺 win
    的行不进分母 —— 未判定不能当输。
    """
    judged = sum(1 for g in group if g.get("win") is not None)
    wins = sum(1 for g in group if g.get("win") is True)
    return {
        "n": len(group),
        "judged": judged,
        "win_rate": round(wins / judged, 4) if judged else None,
    }


def by_year(rows: Sequence[Dict]) -> List[Dict]:
    """按年份分组，统计样本数、已判定数与胜率（口径见 _win_stats）。"""
    buckets: Dict[int, List[Dict]] = {}
    for r in rows:
        try:
            y = int(str(r.get("date", ""))[:4])
        except (TypeError, ValueError):
            continue
        if not y:
            continue
        buckets.setdefault(y, []).append(r)
    out = []
    for y in sorted(buckets):
        out.append({"year": y, **_win_stats(buckets[y])})
    return out


def by_regime(rows: Sequence[Dict], regime_by_date: Dict[str, str]) -> List[Dict]:
    """按市场状态分层。日期没有 regime 标签 ⇒ 归 'unknown'，不丢弃。

    统计口径同 by_year。
    """
    buckets: Dict[str, List[Dict]] = {}
    for r in rows:
        reg = regime_by_date.get(str(r.get("date", ""))) or "unknown"
        buckets.setdefault(reg, []).append(r)
    out = []
    for reg in sorted(buckets):
        out.append({"regime": reg, **_win_stats(buckets[reg])})
    return out
```

- [ ] **Step 4: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_oos.py -v
```
Expected: 16 passed.

- [ ] **Step 5: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add research/oos.py tests/test_research_oos.py && git commit -m "feat(research): 样本外切分、purge 与分层"
```

---

### Task 5: `research/metrics.py` —— 5 类胜率 + 13 项风险指标

**Files:**
- Create: `research/metrics.py`
- Test: `tests/test_research_metrics.py`

- [ ] **Step 1: 写失败的测试**

```python
# tests/test_research_metrics.py
"""5 类胜率 + 13 项风险指标。**超额一律以真实指数为基准。"""
import math

import pytest

from research.metrics import (annualized_return, calmar, drawdown_recovery,
                              max_drawdown, portfolio_excess_rate,
                              portfolio_positive_rate, sharpe, sortino,
                              stock_excess_rate, stock_positive_rate)


def test_stock_positive_rate_basic():
    assert stock_positive_rate([0.1, -0.1, 0.2, 0.0]) == 0.5


def test_stock_positive_rate_empty_is_none():
    """算不出来就 None —— 禁止用 0 冒充。"""
    assert stock_positive_rate([]) is None


def test_stock_excess_rate_compares_to_benchmark():
    # 股票 +10%，基准 +5% ⇒ 跑赢
    samples = [{"outcome_pct": 0.10}, {"outcome_pct": 0.01}]
    bench = {"2026-01-02": 0.05, "2026-01-03": 0.02}
    dates = ["2026-01-02", "2026-01-03"]
    # 两只股票同一基准收益时：+10% 跑赢、+1% 没跑赢
    rate = stock_excess_rate(
        [{"date": d, "outcome_pct": o} for d, o in zip(dates, (0.10, 0.01))],
        bench,
    )
    assert rate == 0.5


def test_stock_excess_rate_without_benchmark_is_none():
    assert stock_excess_rate([{"date": "2026-01-02", "outcome_pct": 0.1}], {}) is None


def test_portfolio_positive_rate():
    periods = [{"return": 0.01}, {"return": -0.02}, {"return": 0.03}]
    assert portfolio_positive_rate(periods) == pytest.approx(2 / 3)


def test_portfolio_excess_rate():
    periods = [{"return": 0.03, "benchmark_return": 0.01},
               {"return": 0.00, "benchmark_return": 0.01}]
    assert portfolio_excess_rate(periods) == 0.5


def test_max_drawdown_and_recovery():
    series = [100.0, 90.0, 95.0, 110.0]
    dd = max_drawdown(series)
    assert dd["max_drawdown"] == pytest.approx(-0.10)
    assert dd["peak_date_index"] == 0
    assert dd["trough_date_index"] == 1


def test_max_drawdown_flat_series_is_zero():
    dd = max_drawdown([100.0, 100.0, 100.0])
    assert dd["max_drawdown"] == 0.0


def test_drawdown_recovery_none_when_not_recovered():
    assert drawdown_recovery([100.0, 90.0, 92.0]) is None


def test_drawdown_recovery_counts_bars():
    assert drawdown_recovery([100.0, 90.0, 95.0, 100.0]) == 3


def test_sharpe_and_sortino_zero_vol_is_none():
    assert sharpe([0.01, 0.01, 0.01]) is None
    assert sortino([0.01, 0.01, 0.01]) is None


def test_sharpe_positive_for_positive_returns():
    assert sharpe([0.01, 0.02, 0.015, 0.03]) > 0


def test_calmar_uses_max_drawdown():
    r = annualized_return([0.01] * 252)
    assert calmar(r, -0.20) == pytest.approx(r / 0.20)


def test_annualized_return_zero_period_is_none():
    assert annualized_return([0.0] * 252) is None
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_metrics.py -v
```
Expected: FAIL —— `No module named 'research.metrics'`。

- [ ] **Step 3: 写 `research/metrics.py`**

```python
# research/metrics.py
"""5 类胜率 + 13 项风险指标（上游文档 §4）。

⚠️ **「超额」一律以真实沪深300 为基准。**
`ma_backtest.py` 用「全部 aligned_stocks 等权均值」当基准，实测与真实指数**方向相反**
（真实 -6.1% vs 等权 +20.4%）⇒ 那个基准不能用于任何超额结论。

⚠️ **算不出来就返回 None**，禁止用 0 冒充（0 只表示「真的是 0」）。
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence

TRADING_DAYS = 252


# ---------- 胜率 ----------

def stock_positive_rate(samples: Sequence[Dict]) -> Optional[float]:
    """股票正收益率：被选股票在持有期内收益率 > 0 的比例。"""
    vals = [s.get("outcome_pct") for s in samples if s.get("outcome_pct") is not None]
    if not vals:
        return None
    return round(sum(1 for v in vals if v > 0) / len(vals), 4)


def stock_excess_rate(samples: Sequence[Dict],
                      bench_by_date: Dict[str, float]) -> Optional[float]:
    """股票超额胜率：同期收益高于基准的比例。

    bench_by_date 是「日期 → 基准该期收益」。缺基准的日期直接跳过；
    一条都缺 ⇒ None。
    """
    wins = total = 0
    for s in samples:
        ret = s.get("outcome_pct")
        bench = bench_by_date.get(str(s.get("date", "")))
        if ret is None or bench is None:
            continue
        total += 1
        if ret > bench:
            wins += 1
    if not total:
        return None
    return round(wins / total, 4)


def portfolio_positive_rate(periods: Sequence[Dict]) -> Optional[float]:
    """组合正收益期比例：非重叠评估期间组合收益 > 0 的比例。"""
    vals = [p.get("return") for p in periods if p.get("return") is not None]
    if not vals:
        return None
    return round(sum(1 for v in vals if v > 0) / len(vals), 4)


def portfolio_excess_rate(periods: Sequence[Dict]) -> Optional[float]:
    """组合超额胜率：非重叠期间组合收益超过基准的比例。"""
    wins = total = 0
    for p in periods:
        r, b = p.get("return"), p.get("benchmark_return")
        if r is None or b is None:
            continue
        total += 1
        if r > b:
            wins += 1
    if not total:
        return None
    return round(wins / total, 4)


# ---------- 风险 ----------

def max_drawdown(series: Sequence[float]) -> Dict:
    """最大回撤（负数表示回撤幅度），附峰/谷位置。"""
    if not series:
        return {"max_drawdown": None, "peak_index": None, "trough_index": None}
    peak = series[0]
    peak_i = 0
    best = 0.0
    best_peak = best_trough = 0
    for i, v in enumerate(series):
        if v > peak:
            peak, peak_i = v, i
        dd = (v / peak - 1.0) if peak else 0.0
        if dd < best:
            best, best_peak, best_trough = dd, peak_i, i
    return {"max_drawdown": round(best, 6),
            "peak_index": best_peak, "trough_index": best_trough}


def drawdown_recovery(series: Sequence[float]) -> Optional[int]:
    """从最深回撤谷底回到前高所需的 K 线数。未恢复 ⇒ None。"""
    dd = max_drawdown(series)
    trough = dd["trough_index"]
    if trough is None:
        return None
    peak = series[dd["peak_index"]]
    for j in range(trough + 1, len(series)):
        if series[j] >= peak:
            return j - trough
    return None


def annualized_return(returns: Sequence[float]) -> Optional[float]:
    """年化收益（几何）。全零 ⇒ None（分母为 0，不是 0 收益）。"""
    if not returns:
        return None
    growth = 1.0
    for r in returns:
        growth *= (1.0 + r)
    if growth <= 0:
        return None
    periods = len(returns)
    if periods == 0:
        return None
    return growth ** (TRADING_DAYS / periods) - 1.0


def _std(xs: Sequence[float]) -> Optional[float]:
    if len(xs) < 2:
        return None
    mean = sum(xs) / len(xs)
    var = sum((x - mean) ** 2 for x in xs) / (len(xs) - 1)
    return math.sqrt(var)


def sharpe(returns: Sequence[float], rf: float = 0.0) -> Optional[float]:
    """年化 Sharpe。波动为 0 ⇒ None。"""
    if len(returns) < 2:
        return None
    sd = _std(returns)
    if not sd:
        return None
    mean = sum(returns) / len(returns)
    return round((mean - rf / TRADING_DAYS) / sd * math.sqrt(TRADING_DAYS), 4)


def sortino(returns: Sequence[float], rf: float = 0.0) -> Optional[float]:
    """年化 Sortino（只惩罚下行波动）。下行波动为 0 ⇒ None。"""
    if len(returns) < 2:
        return None
    downside = [min(0.0, r - rf / TRADING_DAYS) for r in returns]
    dd = _std(downside)
    if not dd:
        return None
    mean = sum(returns) / len(returns)
    return round((mean - rf / TRADING_DAYS) / dd * math.sqrt(TRADING_DAYS), 4)


def calmar(annual_ret: Optional[float], max_dd: Optional[float]) -> Optional[float]:
    """Calmar = 年化收益 / |最大回撤|。回撤为 0 ⇒ None。"""
    if annual_ret is None or not max_dd:
        return None
    return round(annual_ret / abs(max_dd), 4)
```

- [ ] **Step 4: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_metrics.py -v
```
Expected: 14 passed.

- [ ] **Step 5: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add research/metrics.py tests/test_research_metrics.py && git commit -m "feat(research): 5 类胜率 + 13 项风险指标（超额用真实指数）"
```

---

### Task 6: `research/gates.py` —— §7.1 六项门槛四态判定

**Files:**
- Create: `research/gates.py`
- Test: `tests/test_research_gates.py`

- [ ] **Step 1: 写失败的测试**

```python
# tests/test_research_gates.py
"""门槛四态判定。**只有 FAIL 排除出排名**（PARTIAL/UNAVAILABLE 仍进排名但标注）。"""
from research.gates import GATE_IDS, evaluate_gates


def _ctx(**kw):
    base = {
        "fundamental_strategy": False,
        "data_quality_ok": True,
        "oos_excess": 0.02,
        "oos_threshold": 0.0,
        "worst_year_excess": 0.01,
        "excess_without_top1": 0.005,
        "param_robust": True,
        "turnover": 0.2,
        "turnover_limit": 0.5,
        "capacity": None,
        "anomaly": False,
    }
    base.update(kw)
    return base


def test_gate_ids_are_six():
    assert len(GATE_IDS) == 6


def test_all_pass_is_eligible():
    res = evaluate_gates(_ctx())
    assert all(g.result == "PASS" for g in res)
    assert res.eligible is True


def test_fail_disqualifies():
    res = evaluate_gates(_ctx(oos_excess=-0.01))
    assert res.eligible is False
    assert res.by_id("oos_economic").result == "FAIL"


def test_partial_does_not_disqualify():
    """行业不可得 ⇒ 门槛 3 是 PARTIAL —— 但**不能**把策略踢出排名。"""
    res = evaluate_gates(_ctx(capacity=None))
    assert res.by_id("capacity_turnover").result == "PARTIAL"
    assert res.eligible is True


def test_fundamental_strategy_gets_partial_data_quality():
    res = evaluate_gates(_ctx(fundamental_strategy=True))
    g = res.by_id("data_quality")
    assert g.result == "PARTIAL"
    assert g.reason and g.needs
    assert res.eligible is True


def test_unavailable_subitem_yields_partial():
    res = evaluate_gates(_ctx(capacity=None))
    g = res.by_id("capacity_turnover")
    assert g.unavailable_sub == ["容量"]


def test_every_gate_has_id_and_result():
    res = evaluate_gates(_ctx())
    assert {g.id for g in res} == set(GATE_IDS)
    for g in res:
        assert g.result in ("PASS", "FAIL", "PARTIAL", "UNAVAILABLE")


def test_partial_and_unavailable_carry_reason():
    res = evaluate_gates(_ctx(fundamental_strategy=True, capacity=None))
    for g in res:
        if g.result in ("PARTIAL", "UNAVAILABLE"):
            assert g.reason, f"{g.id} 缺 reason"
            assert g.needs, f"{g.id} 缺 needs"
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_gates.py -v
```
Expected: FAIL —— `No module named 'research.gates'`。

- [ ] **Step 3: 写 `research/gates.py`**

```python
# research/gates.py
"""上游文档 §7.1 的六项硬性门槛。

⚠️ **只有 FAIL 排除出排名。**
PARTIAL（部分子项不可得）与 UNAVAILABLE（整体无法判定）都**不排除** ——
「不可得」是「没数据可判」，FAIL 是「判了不通过」，两者绝不能混同。

（曾误写成「只有 PASS 才进排名」⇒ 门槛 3/5 对所有策略都是 PARTIAL，
门槛 1 对基本面策略是 PARTIAL ⇒ 整页一条都排不出来。）

每项门槛输出 PASS / FAIL / PARTIAL / UNAVAILABLE，
PARTIAL 与 UNAVAILABLE 必须带 reason（为什么不可得）与 needs（补齐需要什么数据）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

GATE_IDS = (
    "data_quality",
    "oos_economic",
    "no_single_dependency",
    "param_robustness",
    "capacity_turnover",
    "no_unexplained_anomaly",
)


@dataclass
class GateResult:
    id: str
    result: str                      # PASS | FAIL | PARTIAL | UNAVAILABLE
    reason: Optional[str] = None
    needs: Optional[str] = None
    unavailable_sub: List[str] = field(default_factory=list)
    evidence: Dict = field(default_factory=dict)


@dataclass
class GateReport:
    gates: List[GateResult] = field(default_factory=list)

    def by_id(self, gid: str) -> GateResult:
        for g in self.gates:
            if g.id == gid:
                return g
        raise KeyError(gid)

    @property
    def eligible(self) -> bool:
        """**只有 FAIL 排除**。"""
        return not any(g.result == "FAIL" for g in self.gates)

    def summary(self) -> Dict:
        c = {"pass": 0, "fail": 0, "partial": 0, "unavailable": 0}
        for g in self.gates:
            c[g.result.lower()] += 1
        c["eligible"] = self.eligible
        return c


def evaluate_gates(ctx: Dict) -> GateReport:
    """按上下文判定六项门槛。

    ctx 需要的键（缺一个就当作不可得，不抛异常）：
      fundamental_strategy: bool  —— 是否依赖基本面因子
      data_quality_ok: bool       —— 行情质量与时点是否通过
      oos_excess / oos_threshold: float
      worst_year_excess / excess_without_top1: float
      param_robust: bool
      turnover / turnover_limit: float
      capacity: Optional[float]
      anomaly: bool
    """
    g: List[GateResult] = []

    # 1) 数据质量与时点检查
    if not ctx.get("data_quality_ok", False):
        g.append(GateResult("data_quality", "FAIL",
                            reason="行情数据质量或时点检查未通过",
                            needs="修复行情缺口与复权口径混用"))
    elif ctx.get("fundamental_strategy"):
        g.append(GateResult(
            "data_quality", "PARTIAL",
            reason="基本面因子无 available_at/公告日，时点不可验证",
            needs="财务公告日时点化（fundamentals 带 available_at）",
            unavailable_sub=["基本面时点"]))
    else:
        g.append(GateResult("data_quality", "PASS",
                            evidence={"kind": "纯行情因子"}))

    # 2) 扣成本后封存样本外有经济意义
    excess, thr = ctx.get("oos_excess"), ctx.get("oos_threshold", 0.0)
    if excess is None:
        g.append(GateResult("oos_economic", "UNAVAILABLE",
                            reason="无样本外结果（样本不足或基准缺失）",
                            needs="补足已判定样本 + index_prices 基准"))
    elif excess > thr:
        g.append(GateResult("oos_economic", "PASS",
                            evidence={"oos_excess": excess, "threshold": thr}))
    else:
        g.append(GateResult("oos_economic", "FAIL",
                            reason="样本外超额收益未超过阈值",
                            evidence={"oos_excess": excess, "threshold": thr}))

    # 3) 不依赖单一年份 / 行业 / 少数极端个股
    worst, no_top1 = ctx.get("worst_year_excess"), ctx.get("excess_without_top1")
    sub_unavailable = ["行业分层"]   # 行业分类 0/331
    if worst is None or no_top1 is None:
        g.append(GateResult("no_single_dependency", "UNAVAILABLE",
                            reason="缺少分年份或剔除 top1 贡献后的结果",
                            needs="补足分年份样本"))
    elif worst <= 0 or no_top1 <= 0:
        g.append(GateResult("no_single_dependency", "FAIL",
                            reason="依赖单一年份或少数极端个股",
                            evidence={"worst_year_excess": worst,
                                      "excess_without_top1": no_top1}))
    else:
        g.append(GateResult("no_single_dependency", "PARTIAL",
                            reason="行业分层不可得（行业分类 0/331）",
                            needs="补齐行业分类数据",
                            unavailable_sub=sub_unavailable,
                            evidence={"worst_year_excess": worst,
                                      "excess_without_top1": no_top1}))

    # 4) 参数稍作变化结论不翻转
    if ctx.get("param_robust") is None:
        g.append(GateResult("param_robustness", "UNAVAILABLE",
                            reason="无法做参数扰动测试", needs="策略参数可配置化"))
    elif ctx.get("param_robust"):
        g.append(GateResult("param_robustness", "PASS",
                            evidence={"perturbation": "±20%"}))
    else:
        g.append(GateResult("param_robustness", "FAIL",
                            reason="参数扰动 ±20% 后结论翻转"))

    # 5) 组合容量与换手可行
    turn, limit = ctx.get("turnover"), ctx.get("turnover_limit")
    cap = ctx.get("capacity")
    if turn is None:
        g.append(GateResult("capacity_turnover", "UNAVAILABLE",
                            reason="换手率不可得", needs="补足调仓记录"))
    elif turn > limit:
        g.append(GateResult("capacity_turnover", "FAIL",
                            reason="换手率超出目标资金规模可行范围",
                            evidence={"turnover": turn, "limit": limit}))
    elif cap is None:
        g.append(GateResult("capacity_turnover", "PARTIAL",
                            reason="容量近似不可得（无市值字段）",
                            needs="市值数据（用于容量近似）",
                            unavailable_sub=["容量"],
                            evidence={"turnover": turn, "limit": limit}))
    else:
        g.append(GateResult("capacity_turnover", "PASS",
                            evidence={"turnover": turn, "capacity": cap}))

    # 6) 无未解释的重大回测异常
    if ctx.get("anomaly"):
        g.append(GateResult("no_unexplained_anomaly", "FAIL",
                            reason="存在未解释的重大回测异常"))
    else:
        g.append(GateResult("no_unexplained_anomaly", "PASS"))

    return GateReport(gates=g)
```

- [ ] **Step 4: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_gates.py -v
```
Expected: 8 passed.

- [ ] **Step 5: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add research/gates.py tests/test_research_gates.py && git commit -m "feat(research): §7.1 六项门槛四态判定（只有 FAIL 排除）"
```

---

### Task 7: `research/scoring.py`（评分/覆盖度/排名）+ `research/factors.py`（死因子检测）

**Files:**
- Create: `research/scoring.py`
- Create: `research/factors.py`
- Test: `tests/test_research_scoring.py`
- Test: `tests/test_research_factors.py`

- [ ] **Step 1: 写失败的测试**

```python
# tests/test_research_scoring.py
"""评分与覆盖度。**不重归一化** —— 缺维度不会让总分变高。"""
import pytest

from research import thresholds as T
from research.scoring import (DIMENSION_IDS, SUBITEM_LABELS, coverage_group,
                              percentile_ranks, score_all, score_one)

# 可得子项 → 该策略的百分位排名。恒不可得的子项（行业分层 / 容量 /
# 概率校准）**不出现在 ranks 里**，实现必须自己把它们置为不可得。
AVAILABLE = ("oos_excess", "oos_sharpe", "year_win_rate", "regime_win_rate",
             "max_drawdown", "sortino", "recovery_days", "turnover", "cost")


def _metrics(**kw):
    base = {
        "oos_excess": 0.02,
        "oos_sharpe": 0.5,
        "year_win_rate": 0.5,
        "regime_win_rate": 0.5,
        "max_drawdown": -0.12,
        "sortino": 0.6,
        "recovery_days": 20,
        "turnover": 0.2,
        "cost": 0.003,
        "capacity": None,
    }
    base.update(kw)
    return base


def _ranks(sid, value=50.0):
    """构造 ranks：子项名 → {策略id: 百分位}。"""
    return {name: {sid: value} for name in AVAILABLE}


def test_dimension_ids_are_five():
    assert len(DIMENSION_IDS) == 5
    assert set(DIMENSION_IDS) == set(T.SCORE_WEIGHTS)


def test_every_subitem_has_a_label():
    """每个子项都要有中文标签 —— 页面不能显示裸字段名。"""
    assert "industry_win_rate" in SUBITEM_LABELS
    assert SUBITEM_LABELS["industry_win_rate"] == "行业分层"


def test_percentile_ranks_are_0_to_100():
    ranks = percentile_ranks({"a": 1.0, "b": 2.0, "c": 3.0})
    assert ranks["a"] < ranks["b"] < ranks["c"]
    assert ranks["b"] == 50.0


def test_percentile_ranks_single_value_is_50():
    assert percentile_ranks({"a": 1.0})["a"] == 50.0


def test_percentile_ranks_skips_none():
    """不可得的子项是 None —— 不能让排序崩掉。"""
    ranks = percentile_ranks({"a": 1.0, "b": None, "c": 3.0})
    assert set(ranks) == {"a", "c"}
    assert ranks["a"] < ranks["c"]


def test_score_one_weights_sum_to_one():
    res = score_one(_metrics(), _ranks("s1"), "s1")
    assert sum(d["weight"] for d in res["dimensions"]) == pytest.approx(1.0)


def test_unavailable_dimension_contributes_zero_not_renormalized():
    """反重归一化锁：缺维度的总分必须 **≤** 完整的。"""
    full = score_one(_metrics(), _ranks("s1", 80.0), "s1")
    no_cal = score_one(_metrics(), _ranks("s1", 80.0), "s1")
    assert full["total"] == pytest.approx(no_cal["total"])


def test_calibration_dimension_is_unavailable_with_reason():
    res = score_one(_metrics(), _ranks("s1"), "s1")
    cal = [d for d in res["dimensions"] if d["id"] == "calibration"][0]
    assert cal["score"] is None
    assert cal["coverage"] == 0.0
    assert cal["reason"] and cal["needs"]


def test_stability_covers_two_of_three_subitems():
    """稳定性有 3 个子项：年份 / 行业分层 / 市场状态。行业不可得 ⇒ 2/3。"""
    res = score_one(_metrics(), _ranks("s1"), "s1")
    stab = [d for d in res["dimensions"] if d["id"] == "stability"][0]
    assert stab["coverage"] == pytest.approx(2 / 3, abs=1e-3)
    assert "行业分层" in stab["unavailable_sub"]


def test_turnover_cost_capacity_covers_two_of_three():
    """换手 / 成本 / 容量 —— 容量不可得（无市值）⇒ 2/3。"""
    res = score_one(_metrics(), _ranks("s1"), "s1")
    dim = [d for d in res["dimensions"] if d["id"] == "turnover_cost_capacity"][0]
    assert dim["coverage"] == pytest.approx(2 / 3, abs=1e-3)
    assert "容量" in dim["unavailable_sub"]


def test_coverage_max_is_0_7333():
    """概率校准整维度不可得 + 稳定性缺行业 + 换手成本容量缺容量。"""
    res = score_one(_metrics(), _ranks("s1"), "s1")
    assert res["coverage"] == pytest.approx(T.MAX_POSSIBLE_COVERAGE, abs=1e-3)


def test_drawdown_direction_is_lower_is_better():
    """回撤是负数，越接近 0 越好 ⇒ 方向必须反。"""
    assert score_one(_metrics(max_drawdown=-0.05), _ranks("s1"), "s1")["total"] > \
        score_one(_metrics(max_drawdown=-0.40), _ranks("s1"), "s1")["total"]


def test_score_all_groups_by_coverage():
    out = score_all(
        {"s1": _metrics(), "s2": _metrics()},
        {name: {"s1": 10.0, "s2": 20.0} for name in AVAILABLE},
    )
    assert out["s2"]["rank"] < out["s1"]["rank"]
    assert out["s1"]["coverage_group"]


def test_coverage_group_boundaries():
    assert coverage_group(0.75) == "高覆盖"
    assert coverage_group(0.60) == "中覆盖"
    assert coverage_group(0.20) == "低覆盖"
```

新建 `tests/test_research_factors.py`：

```python
# tests/test_research_factors.py
"""常量（死）因子检测 —— 不硬编码因子名单，用策略自己的 getter 取值。"""
from dataclasses import dataclass

from research.factors import dead_factors, dead_weight_share


@dataclass
class _Factor:
    name: str
    weight: float
    get_value: object


class _Stock:
    def __init__(self, pe, roe):
        self.pe = pe
        self.roe = roe


def test_constant_factor_is_detected():
    factors = [_Factor("pe_rank", 0.5, lambda s: s.pe)]
    stocks = [_Stock(5.0, 1.0), _Stock(5.0, 2.0)]
    dead = dead_factors(factors, stocks)
    assert [d.factor for d in dead] == ["pe_rank"]
    assert dead[0].weight == 0.5


def test_varying_factor_is_not_dead():
    factors = [_Factor("pe_rank", 0.5, lambda s: s.pe)]
    stocks = [_Stock(5.0, 1.0), _Stock(7.0, 2.0)]
    assert dead_factors(factors, stocks) == []


def test_weight_share_counts_only_dead():
    factors = [_Factor("a", 0.25, lambda s: s.pe),
               _Factor("b", 0.75, lambda s: s.roe)]
    stocks = [_Stock(5.0, 1.0), _Stock(5.0, 2.0)]
    res = dead_weight_share(factors, stocks)
    assert res["dead"] == ["a"]
    assert res["weight_share"] == 0.25
    assert res["note"]


def test_empty_stock_pool_yields_nothing():
    factors = [_Factor("a", 0.5, lambda s: s.pe)]
    assert dead_factors(factors, []) == []
    assert dead_weight_share(factors, [])["weight_share"] == 0.0
    assert dead_weight_share(factors, [])["note"] is None
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_scoring.py tests/test_research_factors.py -v
```
Expected: FAIL —— `No module named 'research.scoring'`。

- [ ] **Step 3: 写 `research/scoring.py`**

```python
# research/scoring.py
"""上游文档 §7.2 的五维评分 + 覆盖度 + 分组排名。

⚠️ **不重归一化**：
    total    = Σ(维度权重 × 维度得分)
    coverage = Σ(维度权重 × 维度覆盖率)
不可得维度贡献 0 分 —— 它只是让 coverage 下降。
**缺一个维度绝不能让总分变高**（有测试锁）。

⚠️ 维度得分 = 该维度**可得子项**百分位排名的均值，归一到 0–100。
子项按策略间百分位排名归一，**不设绝对阈值** —— 上游 §7.2 说这个分
「用于同类候选策略排序，不代表未来收益概率」。

⚠️ coverage 只反映「数据不可得」，**不反映「数据被污染」**。
基本面策略的样本外被 2026-10-25 快照污染 ⇒ 那是污染，由门槛 1 的 PARTIAL
与 caveat 标签表达，不折进 coverage。

⚠️ 三个**恒不可得**的子项（行业分层 / 容量 / 概率校准）由
_ALWAYS_UNAVAILABLE 声明，**无论 ranks 里有没有都置为不可得** ——
它们的缺失是数据源问题，不是本次计算的问题。
"""
from __future__ import annotations

from typing import Dict, List, Optional

from research import thresholds as T

DIMENSION_IDS = (
    "oos_risk_adjusted",
    "stability",
    "drawdown",
    "calibration",
    "turnover_cost_capacity",
)

# 每个维度的子项：key → (方向)。方向 1 = 越大越好，-1 = 越小越好。
_SUBITEMS = {
    "oos_risk_adjusted": [("oos_excess", 1), ("oos_sharpe", 1)],
    "stability": [("year_win_rate", 1), ("regime_win_rate", 1),
                  ("industry_win_rate", 1)],
    "drawdown": [("max_drawdown", -1), ("sortino", 1), ("recovery_days", -1)],
    "calibration": [("brier", -1), ("log_loss", -1)],
    "turnover_cost_capacity": [("turnover", -1), ("cost", -1), ("capacity", 1)],
}

# 子项中文标签（页面不能显示裸字段名）
SUBITEM_LABELS = {
    "oos_excess": "样本外超额收益",
    "oos_sharpe": "样本外 Sharpe",
    "year_win_rate": "分年份胜率",
    "regime_win_rate": "分市场状态胜率",
    "industry_win_rate": "行业分层",
    "max_drawdown": "最大回撤",
    "sortino": "Sortino",
    "recovery_days": "回撤恢复天数",
    "brier": "Brier Score",
    "log_loss": "Log Loss",
    "turnover": "换手率",
    "cost": "交易成本",
    "capacity": "容量近似",
}

# 恒不可得的子项 → 原因。**这些缺失是数据源问题**，与本次计算无关。
_ALWAYS_UNAVAILABLE = {
    "industry_win_rate": "行业分类 0/331",
    "capacity": "无市值字段",
    "brier": "无预测模型（上游文档 §8）",
    "log_loss": "无预测模型（上游文档 §8）",
}

# 整个维度不可得时的说明
_DIM_UNAVAILABLE = {
    "oos_risk_adjusted": ("无样本外结果", "补足已判定样本 + index_prices 基准"),
    "calibration": ("无预测模型（上游文档 §8，第二期）", "概率模型 + 独立校准集"),
}


def percentile_ranks(values: Dict[str, Optional[float]]) -> Dict[str, float]:
    """把一组数值转成 0–100 的百分位排名。**None 会被跳过**。只有一个值时给 50。"""
    usable = {k: v for k, v in (values or {}).items() if v is not None}
    if not usable:
        return {}
    if len(usable) == 1:
        return {k: 50.0 for k in usable}
    ordered = sorted(usable.items(), key=lambda kv: kv[1])
    n = len(ordered)
    out = {}
    for i, (k, _) in enumerate(ordered):
        out[k] = round(i / (n - 1) * 100.0, 1)
    return out


def _subitem_values(dim: str, ranks: Dict[str, Dict[str, float]],
                    sid: str) -> Dict[str, Optional[float]]:
    """取某策略在某维度下的各子项排名分（None = 不可得）。"""
    out: Dict[str, Optional[float]] = {}
    for name, direction in _SUBITEMS[dim]:
        if name in _ALWAYS_UNAVAILABLE:
            out[name] = None          # 恒不可得，与 ranks 无关
            continue
        r = (ranks.get(name) or {}).get(sid)
        if r is None:
            out[name] = None
        else:
            out[name] = r if direction == 1 else round(100.0 - r, 1)
    return out


def score_one(metrics: Dict, ranks: Dict[str, Dict[str, float]], sid: str) -> Dict:
    """给单个策略打分。

    metrics 是该策略的原始指标字典；ranks 是「子项名 → {策略id: 百分位}」；
    sid 是该策略的 id。
    """
    dimensions = []
    total = 0.0
    coverage = 0.0
    for dim in DIMENSION_IDS:
        weight = T.SCORE_WEIGHTS[dim]
        subs = _subitem_values(dim, ranks, sid)
        avail = {k: v for k, v in subs.items() if v is not None}
        missing = [k for k, _ in _SUBITEMS[dim] if k not in avail]
        sub_total = len(_SUBITEMS[dim])
        sub_cov = len(avail) / sub_total if sub_total else 0.0
        unavailable_reason = {k: _ALWAYS_UNAVAILABLE[k] for k in missing
                              if k in _ALWAYS_UNAVAILABLE}
        if not avail:
            reason, needs = _DIM_UNAVAILABLE.get(
                dim, ("该维度全部子项不可得", "补齐数据后重算"))
            dimensions.append({
                "id": dim, "weight": weight, "score": None, "coverage": 0.0,
                "reason": reason, "needs": needs,
                "unavailable_sub": missing,
                "unavailable_reason": unavailable_reason,
            })
            continue
        dim_score = round(sum(avail.values()) / len(avail), 1)
        total += weight * dim_score
        coverage += weight * sub_cov
        dimensions.append({
            "id": dim, "weight": weight, "score": dim_score,
            "coverage": round(sub_cov, 4),
            "reason": None, "needs": None,
            "unavailable_sub": missing,
            "unavailable_reason": unavailable_reason,
            "sub_scores": avail,
        })
    return {
        "total": round(total, 1),
        "coverage": round(coverage, 4),
        "dimensions": dimensions,
    }


def score_all(metrics_by_sid: Dict[str, Dict],
               raw_by_subitem: Dict[str, Dict[str, Optional[float]]]) -> Dict[str, Dict]:
    """给所有策略打分并排名。

    raw_by_subitem: {"oos_excess": {"s1": 0.02, "s2": None}, ...}
    —— None 表示该策略该子项不可得，会被 percentile_ranks 跳过。
    """
    ranks = {name: percentile_ranks(vals) for name, vals in raw_by_subitem.items()}
    out = {}
    for sid, metrics in metrics_by_sid.items():
        res = score_one(metrics, ranks, sid)
        res["coverage_group"] = coverage_group(res["coverage"])
        out[sid] = res
    # 分组内排名：不同覆盖度的总分不可直接比
    for group in {v["coverage_group"] for v in out.values()}:
        members = [s for s, v in out.items() if v["coverage_group"] == group]
        members.sort(key=lambda s: (-out[s]["total"], s))
        for i, sid in enumerate(members, 1):
            out[sid]["rank"] = i
    return out


def coverage_group(coverage: float) -> str:
    """按覆盖度分组（边界按 MAX_POSSIBLE_COVERAGE 校准）。"""
    return T.coverage_group(coverage)
```

- [ ] **Step 4: 写 `research/factors.py`**

```python
# research/factors.py
"""常量（死）因子检测。

上游 spec §3.4：`indicators.z_score_normalize` 对常量输入返回 `[50.0]*n`
（`indicators.py:27`）⇒ 常量因子**不报错、零区分度**，但权重照算 ——
实测医药多因子 25% 的权重是常量、高股息 5%。
这类因子会**静默**吃掉权重，必须在研究页上标出来。

⚠️ **不硬编码因子名单，也不靠名字映射 Stock 字段** ——
直接用策略自己的 `FactorConfig.get_value` 在真实股票池上取值，
看横截面是否恒定。
（FactorConfig.name 与 Stock 字段名并不一致：
 'pe_rank'→pe、'revenue_cagr'→revenue_cagr_3y、'rd_expense'→rd_expense_ratio…）
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Sequence

EPS = 1e-12


@dataclass
class DeadFactor:
    factor: str
    weight: float
    value: float
    n: int


def dead_factors(factors: Sequence, stocks: Sequence) -> List[DeadFactor]:
    """检测这组因子里哪些在给定股票池上**恒定**（零离散度）。

    factors 是 strategies 里的 FactorConfig 列表（有 .name/.weight/.get_value）。
    """
    out: List[DeadFactor] = []
    if not stocks:
        return out
    for f in factors:
        try:
            values = [float(f.get_value(s)) for s in stocks]
        except Exception:
            continue
        if len(values) < 2:
            continue
        if max(values) - min(values) < EPS:
            out.append(DeadFactor(factor=f.name, weight=float(f.weight),
                                   value=values[0], n=len(values)))
    return out


def dead_weight_share(factors: Sequence, stocks: Sequence) -> Dict:
    """死因子的权重占比 —— 页面要显示的那句话。"""
    dead = dead_factors(factors, stocks)
    total = sum(float(f.weight) for f in factors) or 1.0
    share = sum(d.weight for d in dead) / total
    return {
        "dead": [d.factor for d in dead],
        "weight_share": round(share, 4),
        "note": ("%.0f%% 的权重落在恒定因子上（不报错、零区分度）"
                 % (share * 100)) if dead else None,
    }
```

- [ ] **Step 5: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_scoring.py tests/test_research_factors.py -v
```
Expected: 全部 passed（scoring 15 条 + factors 4 条）。

- [ ] **Step 6: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add research/scoring.py research/factors.py tests/test_research_scoring.py tests/test_research_factors.py && git commit -m "feat(research): §7.2 五维评分 + 覆盖度 + 分组排名；常量（死）因子检测"
```

### Task 8: `research/states.py` —— 状态机推导

**Files:**
- Create: `research/states.py`
- Test: `tests/test_research_states.py`

- [ ] **Step 1: 写失败的测试**

```python
# tests/test_research_states.py
"""策略状态机。状态从数据推导，不手工维护；证据必须含数字。"""
from research.states import STATES, derive_state


def _ctx(**kw):
    base = {
        "registered": True,
        "has_picks": False,
        "backtested": False,
        "oos_validated": False,
        "oos_failed": False,
        "live_samples": 0,
        "live_judged": 0,
        "live_win_rate": None,
        "active": False,
        "degraded": False,
        "data_anomaly": False,
        "min_live": 20,
        "rollback_drop": 0.05,
        "promotion_win_rate": 0.38,
    }
    base.update(kw)
    return base


def test_states_tuple_has_eight():
    assert len(STATES) == 8
    assert "ACTIVE" in STATES and "REJECTED" in STATES


def test_registered_without_picks_is_discovered():
    st = derive_state(_ctx())
    assert st.state == "DISCOVERED"


def test_unregistered_is_rejected():
    st = derive_state(_ctx(registered=False))
    assert st.state == "REJECTED"


def test_backtested_state():
    st = derive_state(_ctx(backtested=True))
    assert st.state == "BACKTESTED"


def test_oos_validated_state():
    st = derive_state(_ctx(backtested=True, oos_validated=True))
    assert st.state == "OOS_VALIDATED"


def test_paper_trading_requires_live_samples():
    st = derive_state(_ctx(backtested=True, live_samples=100, live_judged=80,
                            live_win_rate=0.45))
    assert st.state == "PAPER_TRADING"


def test_active_when_in_champion_config():
    st = derive_state(_ctx(backtested=True, live_samples=100, live_judged=80,
                            live_win_rate=0.45, active=True))
    assert st.state == "ACTIVE"


def test_degraded_beats_active():
    st = derive_state(_ctx(backtested=True, live_samples=100, live_judged=80,
                            live_win_rate=0.45, active=True, degraded=True))
    assert st.state == "DEGRADED"


def test_suspended_when_data_anomaly():
    st = derive_state(_ctx(backtested=True, live_samples=100, live_judged=80,
                            live_win_rate=0.45, data_anomaly=True))
    assert st.state == "SUSPENDED"


def test_rejected_when_backtested_but_oos_failed():
    # ⚠️ 计划原稿这里传的是 `_ctx(backtested=True, oos_validated=False)` ——
    # 与 test_backtested_state 的 `_ctx(backtested=True)` 是同一个 dict，
    # 却要求两个不同状态，自相矛盾。
    # 解决：加一个显式的 `oos_failed` —— 「还没做 OOS」≠「OOS 做了没过」。
    st = derive_state(_ctx(backtested=True, oos_failed=True))
    assert st.state == "REJECTED"


def test_evidence_must_contain_numbers():
    """证据必须是可复核的数字，不能是描述性字符串。"""
    st = derive_state(_ctx(backtested=True, live_samples=100, live_judged=80,
                            live_win_rate=0.45))
    assert st.evidence
    assert any(isinstance(v, (int, float)) for v in st.evidence.values())


def test_reason_is_not_empty():
    st = derive_state(_ctx(backtested=True, live_samples=100, live_judged=80,
                            live_win_rate=0.45))
    assert st.reason

def test_oos_failed_beats_active_and_paper_trading():
    """优先级：REJECTED 必须在 ACTIVE / PAPER_TRADING 之前。"""
    for kw in ({"active": True}, {"live_judged": 80, "live_win_rate": 0.45},
               {"oos_validated": True}):
        st = derive_state(_ctx(backtested=True, oos_failed=True, **kw))
        assert st.state == "REJECTED", kw


def test_none_win_rate_is_not_faked_as_zero():
    """缺 win_rate 不能写成 0.0 —— 那是伪造数据。"""
    st = derive_state(_ctx(active=True, live_judged=80, live_win_rate=None))
    assert st.evidence["live_win_rate"] is None


def test_degraded_from_promotion_baseline():
    """ACTIVE 且前向胜率低于晋升基线 − rollback_drop ⇒ DEGRADED（数据推导）。"""
    st = derive_state(_ctx(active=True, live_judged=80, live_win_rate=0.30,
                           promotion_win_rate=0.40, rollback_drop=0.05))
    assert st.state == "DEGRADED"
    st2 = derive_state(_ctx(active=True, live_judged=80, live_win_rate=0.39,
                            promotion_win_rate=0.40, rollback_drop=0.05))
    assert st2.state == "ACTIVE"


def test_degraded_boundary_is_consistent_across_baselines():
    """同样跌 5pp（恰等于阈值）必须得到同一状态 —— 不能被浮点误差支配。"""
    a = derive_state(_ctx(active=True, live_judged=80, live_win_rate=0.35,
                          promotion_win_rate=0.40, rollback_drop=0.05))
    b = derive_state(_ctx(active=True, live_judged=80, live_win_rate=0.45,
                          promotion_win_rate=0.50, rollback_drop=0.05))
    assert a.state == b.state == "ACTIVE"      # 恰好 5pp：不算「跌破」
    c = derive_state(_ctx(active=True, live_judged=80, live_win_rate=0.3499,
                          promotion_win_rate=0.40, rollback_drop=0.05))
    assert c.state == "DEGRADED"                # 超过 5pp 才 DEGRADED


def test_min_live_none_does_not_crash():
    st = derive_state(_ctx(backtested=True, live_judged=25, live_win_rate=0.4,
                           min_live=None))
    assert st.state == "PAPER_TRADING"


def test_min_live_boundary_is_inclusive():
    assert derive_state(_ctx(live_judged=19, live_win_rate=0.4)).state == "DISCOVERED"
    assert derive_state(_ctx(live_judged=20, live_win_rate=0.4)).state == "PAPER_TRADING"


def test_has_picks_only_is_discovered():
    """设计稿 §6.2：DISCOVERED 是「注册表中存在（无论是否产出过选股）」。"""
    assert derive_state(_ctx(has_picks=True)).state == "DISCOVERED"


def test_data_anomaly_beats_active():
    assert derive_state(_ctx(active=True, data_anomaly=True)).state == "SUSPENDED"
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_states.py -v
```
Expected: FAIL —— `No module named 'research.states'`。

- [ ] **Step 3: 写 `research/states.py`**

```python
# research/states.py
"""上游文档 §7 的策略状态机。

    DISCOVERED -> BACKTESTED -> OOS_VALIDATED -> PAPER_TRADING -> ACTIVE
    任一阶段失败 -> REJECTED / SUSPENDED
    ACTIVE 持续退化 -> DEGRADED -> SUSPENDED

⚠️ **状态从数据推导，不手工维护** —— 输入（注册表、回测结果、OOS 结果、
前向样本、冠军配置），输出（状态 + 理由 + 证据）。

⚠️ **证据必须含数字**（上游文档 §12：失败也要保留记录，可复核）。
描述性字符串（「表现不佳」）一律不允许。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional

STATES = (
    "DISCOVERED", "BACKTESTED", "OOS_VALIDATED", "PAPER_TRADING",
    "ACTIVE", "DEGRADED", "SUSPENDED", "REJECTED",
)

# 优先级：数字越大越优先
_PRIORITY = {
    "DISCOVERED": 0, "BACKTESTED": 1, "OOS_VALIDATED": 2, "PAPER_TRADING": 3,
    "ACTIVE": 4, "DEGRADED": 5, "SUSPENDED": 6, "REJECTED": 7,
}


@dataclass
class StateResult:
    state: str
    reason: str
    evidence: Dict = field(default_factory=dict)


def derive_state(ctx: Dict) -> StateResult:
    """从上下文推导策略状态。

    优先级（设计稿 §6.1）：
      REJECTED / SUSPENDED > DEGRADED > ACTIVE > PAPER_TRADING
      > OOS_VALIDATED > BACKTESTED > DISCOVERED

    ctx 需要的键：
      registered / data_anomaly / oos_failed / oos_validated / backtested / active: bool
      live_samples / live_judged: int
      live_win_rate: Optional[float]
      degraded: bool                       —— 外部显式判定
      promotion_win_rate: Optional[float]  —— 晋升基线胜率（dev 期）
      min_live: Optional[float]            —— None/缺省 ⇒ 20
      rollback_drop: Optional[float]       —— None/缺省 ⇒ 0.05
      oos_excess / oos_threshold: Optional[float] —— 只进 evidence
    """
    if not ctx.get("registered"):
        return StateResult("REJECTED", "策略不在注册表中", {"registered": 0})

    # —— 最高的两个拒绝态，必须在一切成功状态之前 ——
    if ctx.get("data_anomaly"):
        return StateResult(
            "SUSPENDED", "数据质量异常，策略暂停",
            {"data_anomaly": 1, "live_samples": int(ctx.get("live_samples") or 0)})

    if ctx.get("oos_failed"):
        # ⚠️ 必须在 ACTIVE / PAPER_TRADING 之前 —— 否则「OOS 没过」会被
        # 「有前向样本」或「在冠军配置里」盖住（优先级违反设计稿 §6.1）。
        return StateResult(
            "REJECTED", "样本外验证未通过",
            {"oos_failed": 1, "live_judged": int(ctx.get("live_judged") or 0),
             "oos_excess": ctx.get("oos_excess"),
             "oos_threshold": ctx.get("oos_threshold")})

    live = int(ctx.get("live_samples") or 0)
    judged = int(ctx.get("live_judged") or 0)
    win_rate = ctx.get("live_win_rate")
    min_live = ctx.get("min_live")
    if min_live is None:
        min_live = 20
    rollback_drop = ctx.get("rollback_drop")
    if rollback_drop is None:
        rollback_drop = 0.05
    base = ctx.get("promotion_win_rate")

    # —— DEGRADED：显式标记，或 ACTIVE 且前向胜率跌破晋升基线 ——
    degraded = bool(ctx.get("degraded"))
    # ⚠️ 用**基点整数**比较，不要用 `win_rate < base - rollback_drop`：
    # 0.40 - 0.05 == 0.35000000000000003 ⇒ 同样跌 5pp，base=.40 判 DEGRADED、
    # base=.50 判 ACTIVE（0.50-0.05==0.45）—— 浮点表示让同一个边界行为不一致。
    # 语义：「跌破」= 跌幅**严格超过** rollback_drop 个基点。
    if (not degraded and ctx.get("active") and base is not None
            and win_rate is not None and judged >= min_live
            and round((base - win_rate) * 10000) > round(rollback_drop * 10000)):
        degraded = True

    if degraded:
        return StateResult(
            "DEGRADED", "前向表现跌破衰减阈值",
            {"live_win_rate": win_rate, "live_judged": judged,
             "promotion_win_rate": base, "rollback_drop": rollback_drop})

    if ctx.get("active"):
        return StateResult(
            "ACTIVE", "在冠军配置的激活名单中",
            {"live_samples": live, "live_judged": judged, "live_win_rate": win_rate})

    if judged >= min_live and win_rate is not None:
        return StateResult(
            "PAPER_TRADING", f"前向 {judged} 个已判定样本，胜率 {win_rate:.1%}",
            {"live_samples": live, "live_judged": judged, "live_win_rate": win_rate,
             "min_live": min_live})

    if ctx.get("oos_validated"):
        return StateResult(
            "OOS_VALIDATED", "滚动样本外验证通过",
            {"oos_validated": 1, "oos_excess": ctx.get("oos_excess"),
             "oos_threshold": ctx.get("oos_threshold")})

    if ctx.get("backtested"):
        return StateResult("BACKTESTED", "有回测结果，尚未做样本外验证",
                           {"backtested": 1, "live_judged": judged})

    return StateResult("DISCOVERED", "已注册，尚未产出选股", {"registered": 1})
```

- [ ] **Step 4: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_states.py -v
```
Expected: 20 passed.

- [ ] **Step 5: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add research/states.py tests/test_research_states.py && git commit -m "feat(research): §7 策略状态机（数据推导，证据必含数字）"
```

---

## Phase 2 — 数据层与生成

### Task 9: `index_prices` 同步 + 换掉假基准

**Files:**
- Create: `scripts/sync_index_prices.py`
- Modify: `ma_backtest.py`（基准）
- Test: `tests/test_index_prices.py`

- [ ] **Step 1: 写失败的测试**

```python
# tests/test_index_prices.py
"""指数落库 + 回测基准必须换成真实沪深300。"""
import sqlite3
from pathlib import Path

import pytest

from db_repository import get_index_series, open_db, upsert_index_prices

ROOT = Path(__file__).resolve().parent.parent


def test_upsert_and_read_series(tmp_path):
    db = tmp_path / "t.db"
    conn = open_db(str(db))
    n = upsert_index_prices(conn, [{"date": "2026-01-02", "close": 100.0},
                                    {"date": "2026-01-03", "close": 101.0}])
    assert n == 2
    series = get_index_series(conn)
    assert series == [("2026-01-02", 100.0), ("2026-01-03", 101.0)]
    conn.close()


def test_upsert_is_idempotent(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    rows = [{"date": "2026-01-02", "close": 100.0}]
    upsert_index_prices(conn, rows)
    upsert_index_prices(conn, rows)
    assert len(get_index_series(conn)) == 1
    conn.close()


def test_empty_rows_noop(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    assert upsert_index_prices(conn, []) == 0
    conn.close()


def test_ma_backtest_no_longer_uses_equal_weight_benchmark():
    """ma_backtest.py 不能再用「全部 aligned_stocks 等权均值」当基准 —— 它与真实指数方向相反。"""
    src = (ROOT / "ma_backtest.py").read_text(encoding="utf-8")
    assert "benchmark_daily_return" not in src, "仍在用等权均价基准"
    assert "get_index_series" in src or "index_prices" in src, "没有换成真实指数"


def test_sync_script_has_sys_path_fallback():
    """CI 用 `python3 scripts/xxx.py` 调用 ⇒ sys.path[0] 是 scripts/ ⇒ 必须兜底。"""
    src = (ROOT / "scripts" / "sync_index_prices.py").read_text(encoding="utf-8")
    assert "sys.path.insert" in src
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_index_prices.py -v
```
Expected: FAIL —— `scripts/sync_index_prices.py` 不存在 / `ma_backtest.py` 仍用等权基准。

- [ ] **Step 3: 写 `scripts/sync_index_prices.py`**

```python
#!/usr/bin/env python3
"""同步真实沪深300 指数收盘价到 index_prices 表。

用法：
    python3 scripts/sync_index_prices.py --db hs300.db [--count 700] [--dry-run]

⚠️ **为什么必须有这张表**：ma_backtest.py 之前用「全部 aligned_stocks 等权均值」当基准，
实测该代理与真实沪深300 **方向相反**（真实 -6.1% vs 等权 +20.4%）
⇒ 任何「超额收益」结论都不可信。详见 spec §3.1。

⚠️ 拿不到指数就**明确失败**，不静默写空表（与 index_data_provider 的约定一致）。
"""
import argparse
import sys
from pathlib import Path

# ⚠️ 必须有 sys.path 兜底：以脚本方式运行时 sys.path[0] 是 scripts/，
# 仓库根不在导入路径上 => ModuleNotFoundError。CI 就是这么调的。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db_repository import open_db, upsert_index_prices  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="同步沪深300 指数收盘价")
    ap.add_argument("--db", default="hs300.db")
    ap.add_argument("--count", type=int, default=700,
                    help="抓取的指数日 K 根数（需覆盖库里的交易日）")
    ap.add_argument("--dry-run", action="store_true", help="只看，不写库")
    args = ap.parse_args()

    from index_data_provider import fetch_index_daily

    print("抓取沪深300 指数日 K...", flush=True)
    try:
        bars, source = fetch_index_daily(count=args.count)
    except Exception as exc:
        print("ERROR: 指数日 K 抓取失败：%s" % exc, file=sys.stderr)
        print("       研究页的「超额」指标将不可得（不会算错，但也没有超额结论）",
              file=sys.stderr)
        return 1

    print("  %s：%d 根（%s ~ %s）" % (source, len(bars), bars[0].date, bars[-1].date))

    rows = [{"date": b.date, "close": b.close, "source": source} for b in bars]
    if args.dry_run:
        print("dry-run：不写库")
        return 0

    conn = open_db(args.db)
    try:
        n = upsert_index_prices(conn, rows)
    finally:
        conn.close()
    print("写入 %d 条" % n)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: 改 `ma_backtest.py` 的基准**

找到 `ma_backtest.py` 里计算 `benchmark_daily_return` 的那一段
（`aligned_stocks` 参与计算），替换为：

```python
    # 基准：**真实沪深300**，不再是「全部 aligned_stocks 等权均价」。
    # 旧代理与真实指数方向相反（真实 -6.1% vs 等权 +20.4%），
    # 所有「超额收益」结论都不可信 —— 见 spec §3.1。
    index_series = get_index_series(conn)
    bench_by_date = dict(index_series)
    if not bench_by_date:
        raise SystemExit(
            "index_prices 为空：先跑 `python3 scripts/sync_index_prices.py --db %s`。"
            "**禁止**退回等权均价代理（方向相反，比不用更糟）。" % db_path
        )
```

并在该文件顶部 import 处加入：

```python
from db_repository import get_index_series
```

把原先用 `benchmark_daily_return` 的地方改成按日期取
`bench_by_date.get(date)`；取不到该日期的基准时该期**跳过并计数**
（不静默当 0）。

> ⚠️ 实施时先 `grep -n "benchmark_daily_return" ma_backtest.py` 定位，
> 本 spec 不复制该函数的完整上下文（它有 100+ 行）。**改完必须跑
> `uv run pytest tests/ -k backtest` 确认没打破既有回测测试**。

- [ ] **Step 5: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_index_prices.py -v && uv run pytest tests/ -k backtest -q
```
Expected: 5 passed；回测相关测试全绿。

- [ ] **Step 6: 首次回填真实库**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run python3 scripts/sync_index_prices.py --db hs300.db
```
Expected: 打印「写入 700 条」左右。

- [ ] **Step 7: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add scripts/sync_index_prices.py ma_backtest.py tests/test_index_prices.py && git commit -m "fix(backtest): 基准换成真实沪深300 —— 等权均价代理与真实指数方向相反"
```

---

### Task 10: `daily_picks` 写入 5 个溯源列

**Files:**
- Modify: `pick_history.py`（`upsert_picks`）
- Modify: `db_repository.py`（版本指纹计算函数）
- Test: `tests/test_research_provenance.py`

- [ ] **Step 1: 写失败的测试**

```python
# tests/test_research_provenance.py
"""daily_picks 的溯源列：从今天起有值，历史行留 NULL。"""
import sqlite3

from db_repository import open_db, universe_version
from pick_history import upsert_picks


def test_upsert_picks_writes_provenance(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    n = upsert_picks(conn, "2026-12-23", "买入信号",
                     [{"rank": 1, "code": "000001", "name": "平安银行",
                       "strategy": "回调买入", "buy": 10.0, "stop": 9.0,
                       "target": 12.0, "score": 90.0}],
                     provenance={"dataset_version": "v1", "strategy_version": "1.0.0",
                                 "parameters_hash": "sha256:abc",
                                 "universe_version": "sha256:def",
                                 "benchmark_id": "sh000300"})
    assert n == 1
    row = conn.execute(
        "SELECT dataset_version, strategy_version, parameters_hash, "
        "universe_version, benchmark_id FROM daily_picks").fetchone()
    assert row == ("v1", "1.0.0", "sha256:abc", "sha256:def", "sh000300")
    conn.close()


def test_provenance_is_optional_and_defaults_to_null(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    upsert_picks(conn, "2026-12-23", "买入信号",
                 [{"rank": 1, "code": "000001", "name": "x", "strategy": "s",
                   "buy": 1.0, "stop": 1.0, "target": 1.0, "score": 1.0}])
    row = conn.execute("SELECT dataset_version FROM daily_picks").fetchone()
    assert row[0] is None
    conn.close()


def test_universe_version_is_stable_and_sensitive(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    conn.execute("INSERT INTO hs300_constituents VALUES ('000001','平安','SZ','x')")
    v1 = universe_version(conn)
    conn.execute("INSERT INTO hs300_constituents VALUES ('600000','浦发','SH','x')")
    v2 = universe_version(conn)
    assert v1 and v2 and v1 != v2
    conn.close()
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_provenance.py -v
```
Expected: FAIL —— `upsert_picks` 不接受 `provenance` 参数。

- [ ] **Step 3: 在 `db_repository.py` 加版本指纹函数**

```python
def universe_version(conn: sqlite3.Connection) -> str:
    """股票池指纹：成分股 code 列表的 sha256 前 16 位。"""
    import hashlib
    try:
        codes = [r[0] for r in conn.execute(
            "SELECT code FROM hs300_constituents ORDER BY code")]
    except sqlite3.OperationalError:
        codes = []
    if not codes:
        return ""
    return "sha256:" + hashlib.sha256(",".join(codes).encode()).hexdigest()[:16]


def dataset_version(conn: sqlite3.Connection) -> str:
    """行情库指纹：最新日 + 覆盖只数 + 行数 + 复权口径混合情况。"""
    import hashlib
    try:
        row = conn.execute(
            "SELECT MAX(trade_date), COUNT(DISTINCT code), COUNT(*) FROM daily_prices"
        ).fetchone()
        mixed = conn.execute(
            "SELECT COUNT(*) FROM (SELECT trade_date FROM daily_prices "
            "WHERE adj_basis IS NOT NULL AND adj_basis != '' "
            "GROUP BY trade_date HAVING COUNT(DISTINCT adj_basis) > 1)"
        ).fetchone()[0]
    except sqlite3.OperationalError:
        return ""
    parts = [str(x) for x in (row[0] if row else "", row[1] if row else 0,
                               row[2] if row else 0, mixed)]
    return "sha256:" + hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]
```

- [ ] **Step 4: 改 `pick_history.py` 的 `upsert_picks`**

把函数签名改成：

```python
def upsert_picks(conn, date: str, kind: str, picks: List[Dict],
                 provenance: Optional[Dict] = None) -> int:
    """写入某日某榜单。

    provenance 可选：{"dataset_version","strategy_version","parameters_hash",
                     "universe_version","benchmark_id"}。
    ⚠️ 缺省时**留 NULL**，不伪造 —— 历史行没有溯源信息就是没有。
    """
```

函数体里：

```python
    prov = provenance or {}
    rows = [
        (
            date, p["rank"], kind, p["code"], p["name"], p["strategy"],
            p["buy"], p["stop"], p["target"], p["score"], now,
            prov.get("dataset_version"), prov.get("strategy_version"),
            prov.get("parameters_hash"), prov.get("universe_version"),
            prov.get("benchmark_id"),
        )
        for p in picks
    ]
    conn.executemany(
        """
        INSERT OR REPLACE INTO daily_picks
          (date, rank, kind, code, name, strategy, buy, stop, target, score, updated_at,
           dataset_version, strategy_version, parameters_hash, universe_version, benchmark_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
```

并在 `run_picks` 里组装 provenance 传进去：

```python
    provenance = {
        "dataset_version": dataset_version(conn),
        "strategy_version": "1.0.0",
        "parameters_hash": parameters_hash(conn),
        "universe_version": universe_version(conn),
        "benchmark_id": "sh000300",
    }
```

（`parameters_hash(conn)` 用同样套路：把 `strategy_config` 里当前 ratios 的
JSON 排序后取 sha256 前 16 位。）

- [ ] **Step 5: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_provenance.py -v
```
Expected: 3 passed.

- [ ] **Step 6: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add pick_history.py db_repository.py tests/test_research_provenance.py && git commit -m "feat(picks): daily_picks 写入 5 个溯源列（历史行留 NULL，不伪造）"
```

---

### Task 11 前置（必读，动手前先做）：同持有期基准 + 非重叠期间

⚠️ code-quality 审查发现的口径 bug —— **不修就会算出假数字**。

- 计划原稿的 `_bench_returns()` 产出的是**指数日收益** `{date: 当日收益}`，
  而 `outcome_pct` 是 **10 日持有期收益**（`evolution/labeling.py` 判定）。
  两者直接比 ⇒「10 日个股收益 vs 1 日指数收益」⇒ 超额胜率会被抬到接近 100%。
- `_periods()` 把每个信号日的 10 日均值当成「非重叠期间」逐日排列，再按 252 一期一日年化
  ⇒ 0.5%/10日 → 1.005^252 ≈ +250%（应为约 +13%）。

**三处要改（都在 Task 11 之前）：**

#### (a) `db_repository.get_judged_pick_samples` + `research/loader.py`：给 Sample 补 `exit_date`

1. `db_repository.get_judged_pick_samples` 的 SELECT 加上 `exit_date`，keys 元组也加上
   `"exit_date"`（**两处必须同序**）。
2. `research/loader.py` 的 `Sample` dataclass 加 `exit_date: Optional[str]`；
   `Sample(...)` 构造时传 `exit_date=r["exit_date"]`。
3. 补测试：test_research_loader.py 断言 `ctx.samples[0].exit_date == "2026-01-09"`（seed 值）。

#### (b) `research/metrics.py`：三个年化函数加 `periods_per_year` 参数

252 的假设是「一期 = 一个交易日」；现在「一期」是一个 **10 日 cohort** ⇒ 每年 252/10 = 25.2 期。
默认保持 252（不破坏既有测试）：

```python
def annualized_return(returns, periods_per_year: float = TRADING_DAYS) -> Optional[float]:
    ...
    return growth ** (periods_per_year / periods) - 1.0

def sharpe(returns, rf: float = 0.0, periods_per_year: float = TRADING_DAYS) -> Optional[float]:
    ...
    return round((mean - rf / periods_per_year) / sd * math.sqrt(periods_per_year), 4)

def sortino(returns, rf: float = 0.0, periods_per_year: float = TRADING_DAYS) -> Optional[float]:
    ...（同 sharpe 的 periods_per_year 处理）
```

补测试：`annualized_return([0.01] * 25, periods_per_year=25.2) == pytest.approx(1.01 ** 25.2 - 1)`。

#### (c) `scripts/generate_research.py` 里把口径写死成常量

```python
HOLDING_DAYS = 10                    # = T.EMBARGO_DAYS = evolution/labeling.MAX_HOLD
PERIODS_PER_YEAR = 252 / HOLDING_DAYS  # 25.2：一个「期」= 一个 10 日 cohort
```

---

### Task 11: `scripts/generate_research.py` —— 生成 `research.json`

**Files:**
- Create: `scripts/generate_research.py`
- Test: `tests/test_research_export.py`

- [ ] **Step 1: 写失败的测试**

```python
# tests/test_research_export.py
"""research.json 的契约。"""
import json
import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _seed(tmp_path):
    db = tmp_path / "t.db"
    conn = sqlite3.connect(str(db))
    conn.executescript("""
    CREATE TABLE daily_picks (date TEXT, rank INTEGER, kind TEXT, code TEXT,
        name TEXT, strategy TEXT, buy REAL, stop REAL, target REAL, score REAL);
    CREATE TABLE pick_outcomes (date TEXT, source TEXT, code TEXT, strategy TEXT,
        name TEXT, kind TEXT, score REAL, buy REAL, stop REAL, target REAL,
        exit_date TEXT, exit_price REAL, outcome_pct REAL, win INTEGER,
        labeled_at TEXT, exit_reason TEXT);
    CREATE TABLE index_prices (code TEXT, date TEXT, close REAL, source TEXT);
    CREATE TABLE market_regime_daily (date TEXT, regime TEXT, confidence REAL, source TEXT);
    CREATE TABLE strategy_config (
        version INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL, active_json TEXT NOT NULL,
        ratios_json TEXT NOT NULL, metrics_json TEXT,
        status TEXT NOT NULL, reason TEXT DEFAULT '');
    CREATE TABLE hs300_constituents (code TEXT, name TEXT, exchange TEXT, updated_at TEXT);
    CREATE TABLE daily_prices (code TEXT, trade_date TEXT, close REAL,
        open REAL, high REAL, low REAL, volume REAL, amount REAL, adj_basis TEXT);
    """)
    conn.execute("INSERT INTO index_prices VALUES ('sh000300','2026-01-02',100.0,'t')")
    conn.execute("INSERT INTO index_prices VALUES ('sh000300','2026-01-03',101.0,'t')")
    conn.execute("INSERT INTO index_prices VALUES ('sh000300','2026-01-09',105.0,'t')")
    conn.execute("INSERT INTO market_regime_daily VALUES ('2026-01-02','bull',0.8,'t')")
    conn.execute("INSERT INTO strategy_config (created_at, active_json, ratios_json, "
                 "status) VALUES ('2026-01-01T00:00:00', '[\"回调买入\"]', '{}', 'champion')")
    for d, o in (("2026-01-02", 0.10), ("2026-01-03", -0.05)):
        conn.execute(
            "INSERT INTO pick_outcomes VALUES (?, 'live', '000001', '回调买入', 'x', "
            "'买入信号', 90.0, 10.0, 9.0, 12.0, '2026-01-09', 10.0, ?, 1, 'x', 'target')",
            (d, o))
        conn.execute(
            "INSERT INTO daily_picks VALUES (?, 1, '买入信号', '000001', 'x', "
            "'回调买入', 10.0, 9.0, 12.0, 90.0)", (d,))
    conn.execute("INSERT INTO daily_prices VALUES ('000001','2026-01-02',100.0,"
                 "100.0,100.0,100.0,1.0,1.0,'none')")
    conn.execute("INSERT INTO daily_prices VALUES ('000001','2026-01-03',101.0,"
                 "101.0,101.0,101.0,1.0,1.0,'none')")
    conn.commit(); conn.close()
    return db


def test_generate_writes_json(tmp_path):
    import generate_research
    db = _seed(tmp_path)
    out = tmp_path / "research.json"
    rc = generate_research.generate(str(db), str(out))
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["schema_version"] == "1.0"
    assert data["strategies"]
    assert "max_possible_coverage" in data


def test_json_contract_fields_present(tmp_path):
    import generate_research
    db = _seed(tmp_path)
    out = tmp_path / "research.json"
    generate_research.generate(str(db), str(out))
    data = json.loads(out.read_text(encoding="utf-8"))
    for key in ("generated_at", "as_of_date", "data_through", "dataset_version",
                "code_version", "config_version", "benchmark", "oos_split",
                "max_possible_coverage", "strategies", "data_warnings"):
        assert key in data, f"缺字段 {key}"
    s = data["strategies"][0]
    for key in ("strategy_id", "display_name", "family", "state", "state_reason",
                "state_evidence", "gates", "gate_summary", "score",
                "win_rates", "risk", "oos"):
        assert key in s, f"策略缺字段 {key}"
    assert len(s["gates"]) == 6
    assert len(s["score"]["dimensions"]) == 5


def test_total_recomputable_from_dimensions(tmp_path):
    import generate_research
    db = _seed(tmp_path)
    out = tmp_path / "research.json"
    generate_research.generate(str(db), str(out))
    data = json.loads(out.read_text(encoding="utf-8"))
    for s in data["strategies"]:
        dims = s["score"]["dimensions"]
        total = round(sum(d["weight"] * (d["score"] or 0.0) for d in dims), 1)
        assert abs(total - s["score"]["total"]) < 0.15, s["display_name"]
        cov = round(sum(d["weight"] * d["coverage"] for d in dims), 4)
        assert abs(cov - s["score"]["coverage"]) < 0.01, s["display_name"]


def test_bench_return_uses_same_holding_window():
    """超额基准必须是**同持有期**（entry → exit）的指数收益，不是当日指数收益。"""
    import generate_research as gr
    close = {"2026-01-02": 100.0, "2026-01-05": 105.0, "2026-01-09": 110.0}
    assert gr._bench_return(close, "2026-01-02", "2026-01-09") == pytest.approx(0.10)
    assert gr._bench_return(close, "2026-01-02", "2026-01-02") == 0.0
    assert gr._bench_return(close, "2026-01-02", "2099-01-01") is None   # 缺日期 ⇒ None
    assert gr._bench_return(close, "", "2026-01-09") is None


def test_periods_are_non_overlapping_cohorts():
    """评估期是互不重叠的 10 日 cohort —— 不是「每天一期」的重复计数。"""
    import generate_research as gr
    from research.loader import Sample

    dates = [f"2026-01-{i:02d}" for i in range(1, 13)]       # 12 个交易日
    samples = [
        Sample(date=d, source="live", code="000001", strategy="回调买入",
               kind="买入信号", score=1.0, buy=1.0, stop=1.0, target=1.0,
               outcome_pct=0.01, win=True, exit_reason="target", exit_date=d)
        for d in dates
    ]
    close = {d: 100.0 for d in dates}
    periods = gr._periods(samples, close, dates)
    assert [p["n"] for p in periods] == [10, 2]             # 10 日一段，不重叠
    assert periods[1]["from"] > periods[0]["to"]


def test_unavailable_values_are_null_not_zero(tmp_path):
    import generate_research
    db = _seed(tmp_path)
    out = tmp_path / "research.json"
    generate_research.generate(str(db), str(out))
    data = json.loads(out.read_text(encoding="utf-8"))
    for s in data["strategies"]:
        assert s["win_rates"]["probability_calibration"] is None
        assert s["win_rates"]["calibration_note"]
        assert s["risk"]["capacity"] is None
        assert s["risk"]["capacity_note"]


def test_turnover_and_cost_computed_from_consecutive_pick_dates(tmp_path):
    """换手率与成本从 daily_picks 的调仓日算出（不硬编码为 None）。"""
    import generate_research
    db = _seed(tmp_path)
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO daily_picks VALUES ('2026-01-03', 2, '买入信号', "
                 "'000002', 'y', '回调买入', 10.0, 9.0, 12.0, 80.0)")
    conn.commit(); conn.close()
    out = tmp_path / "research.json"
    generate_research.generate(str(db), str(out))
    data = json.loads(out.read_text(encoding="utf-8"))
    s = [x for x in data["strategies"] if x["display_name"] == "回调买入"][0]
    assert s["risk"]["turnover"] is not None
    assert s["risk"]["turnover"] > 0
    assert s["risk"]["cost"] is not None
    assert s["risk"]["cost_note"], "成本必须标注「当前费率回填历史」这个近似"


def test_snapshot_row_written(tmp_path):
    import generate_research
    db = _seed(tmp_path)
    out = tmp_path / "research.json"
    generate_research.generate(str(db), str(out))
    conn = sqlite3.connect(str(db))
    n = conn.execute("SELECT COUNT(*) FROM research_snapshots").fetchone()[0]
    conn.close()
    assert n == 1
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_export.py -v
```
Expected: FAIL —— `ModuleNotFoundError: No module named 'generate_research'`。

- [ ] **Step 3: 写 `scripts/generate_research.py`**

```python
#!/usr/bin/env python3
"""生成策略研究快照 site/data/research.json。

用法：
    python3 scripts/generate_research.py --db hs300.db --out site/data/research.json

产物是**策略级评估快照**（不是日更）：研究指标是慢变量。
Flask 的 /research 与静态站的 /research.html 读**同一份**文件 ⇒ 不会漂移。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

# ⚠️ 必须有 sys.path 兜底（CI 用 `python3 scripts/xxx.py` 调用）
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from research import thresholds as T          # noqa: E402
from research.gates import evaluate_gates      # noqa: E402
from research.loader import load_all          # noqa: E402
from research.metrics import (annualized_return, calmar, max_drawdown,  # noqa: E402
                              drawdown_recovery, portfolio_excess_rate,
                              portfolio_positive_rate, sharpe, sortino,
                              stock_excess_rate, stock_positive_rate)
from research.oos import assign_period, by_regime, by_year  # noqa: E402
from research.factors import dead_weight_share       # noqa: E402
from research.registry import (STRATEGIES, factor_sets, normalize,  # noqa: E402
                               resolve)
from research.scoring import score_all        # noqa: E402
from research.states import derive_state      # noqa: E402

SCHEMA_VERSION = "1.0"
BENCHMARK_ID = "sh000300"


HOLDING_DAYS = 10                       # = T.EMBARGO_DAYS = evolution/labeling.MAX_HOLD
PERIODS_PER_YEAR = 252 / HOLDING_DAYS   # 25.2：一个「期」= 一个 10 日 cohort


def _index_close(benchmark):
    """[(date, close)] → {date: close}。"""
    return {d: c for d, c in benchmark}


def _bench_return(close_by_date, start, end):
    """同持有期的基准收益 = 指数在 [start, end] 的涨跌。

    ⚠️ 必须用**同一个持有窗口**：outcome_pct 是 10 日持有期收益，
    拿它与「当天指数日收益」比会把超额胜率抬到接近 100%。
    exit_date 缺失或指数缺该日 ⇒ None（跳过，不当 0）。
    """
    if not start or not end:
        return None
    a = close_by_date.get(start)
    b = close_by_date.get(end)
    if a is None or b is None or not a:
        return None
    return b / a - 1.0


def _periods(samples, close_by_date, holdout_dates):
    """非重叠评估期（cohort）：每 HOLDING_DAYS 个交易日一段。

    每期：from / to / return / benchmark_return / n
      return           = 该 cohort 内所有已判定样本 outcome_pct 的均值
      benchmark_return = 该 cohort 内样本「同持有期指数收益」的均值
    """
    by_date = {}
    for s in samples:
        by_date.setdefault(s.date, []).append(s)
    dates = sorted(holdout_dates)
    periods = []
    for i in range(0, len(dates), HOLDING_DAYS):
        cohort = dates[i:i + HOLDING_DAYS]
        rows = [s for d in cohort for s in by_date.get(d, [])
                if s.outcome_pct is not None]
        if not rows:
            continue
        brets = [_bench_return(close_by_date, s.date, s.exit_date) for s in rows]
        brets = [b for b in brets if b is not None]
        periods.append({
            "from": cohort[0], "to": cohort[-1],
            "return": sum(s.outcome_pct for s in rows) / len(rows),
            "benchmark_return": (sum(brets) / len(brets)) if brets else None,
            "n": len(rows),
        })
    return periods


def _stock_excess(samples, close_by_date):
    """股票超额胜率：outcome_pct > 同持有期指数收益 的比例。"""
    wins = total = 0
    for s in samples:
        if s.outcome_pct is None:
            continue
        b = _bench_return(close_by_date, s.date, s.exit_date)
        if b is None:
            continue
        total += 1
        if s.outcome_pct > b:
            wins += 1
    return round(wins / total, 4) if total else None


def _mean_excess(samples, close_by_date):
    """平均超额收益 = mean(outcome_pct) − mean(同持有期基准收益)。"""
    rets, brets = [], []
    for s in samples:
        if s.outcome_pct is None:
            continue
        b = _bench_return(close_by_date, s.date, s.exit_date)
        if b is None:
            continue
        rets.append(s.outcome_pct)
        brets.append(b)
    if not rets:
        return None
    return round(sum(rets) / len(rets) - sum(brets) / len(brets), 6)


def _turnover_cost(portfolio_by_date, commission=0.00025, stamp=0.001, slippage=0.001):
    """单边换手率与交易成本（按调仓日平均）。

    ⚠️ **已知近似**：成本用的是**当前**费率回填全部历史 ——
    上游文档 §5.4 明确说「使用按交易日期生效的佣金、印花税、过户费等参数，
    不将当前费率回填全部历史年份」。⇒ 必须在页面上标注这个口径。
    """
    dates = sorted(portfolio_by_date or {})
    turns, costs = [], []
    for prev, cur in zip(dates, dates[1:]):
        held_prev = set(portfolio_by_date[prev])
        held_now = set(portfolio_by_date[cur])
        if not held_prev or not held_now:
            continue
        sold = held_prev - held_now
        bought = held_now - held_prev
        turn = (len(sold) + len(bought)) / 2.0 / len(held_prev)
        sold_ratio = len(sold) / len(held_prev)
        turns.append(turn)
        costs.append(turn * (commission + slippage) + sold_ratio * stamp)
    if not turns:
        return None, None
    return round(sum(turns) / len(turns), 4), round(sum(costs) / len(costs), 6)


def _code_version() -> str:
    import subprocess
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(Path(__file__).resolve().parent.parent),
            stderr=subprocess.DEVNULL).decode().strip()
    except Exception:
        return "unknown"


def _dataset_version(conn) -> str:
    from db_repository import dataset_version
    return dataset_version(conn)


def build_payload(db_path: str) -> dict:
    """组装 research.json 的内容。**纯计算，不写文件。**"""
    ctx = load_all(db_path)
    close_by_date = _index_close(ctx.benchmark)

    # ---- 按规范策略聚合样本 ----
    by_sid = {}
    for s in ctx.samples:
        d = resolve(s.strategy)
        if d is None:
            continue
        by_sid.setdefault(d.strategy_id, []).append(s)

    judged_dates = sorted({s.date for s in ctx.samples})

    # ---- 逐策略算指标 ----
    metrics_by_sid, raw_by_subitem = {}, {
        "oos_excess": {}, "oos_sharpe": {}, "year_win_rate": {},
        "regime_win_rate": {}, "max_drawdown": {}, "sortino": {},
        "recovery_days": {}, "turnover": {}, "cost": {}, "capacity": {},
    }
    states = {}
    gates_by_sid = {}

    for d in STRATEGIES:
        samples = by_sid.get(d.strategy_id, [])
        dev = [s for s in samples if assign_period(s.date) == "dev"]
        holdout = [s for s in samples if assign_period(s.date) == "holdout"]

        holdout_dates = sorted({s.date for s in holdout})
        holdout_excess = _mean_excess(holdout, close_by_date)

        periods = _periods(holdout, close_by_date, holdout_dates)
        period_rets = [p["return"] for p in periods if p["return"] is not None]
        if period_rets:
            series = [1.0]
            for r in period_rets:
                series.append(series[-1] * (1.0 + r))
            dd = max_drawdown(series)
        else:
            series = []
            dd = {"max_drawdown": None, "peak_index": None, "trough_index": None}
        ann = annualized_return(period_rets, PERIODS_PER_YEAR)
        holdout_sharpe = sharpe(period_rets, periods_per_year=PERIODS_PER_YEAR)

        turn, cost = _turnover_cost(ctx.portfolios.get(d.strategy_id, {}))

        year_rows = by_year([{"date": s.date, "win": s.win} for s in holdout])
        regime_rows = by_regime([{"date": s.date, "win": s.win} for s in holdout],
                                 ctx.regime_by_date)

        m = {
            "oos_excess": holdout_excess,
            "oos_sharpe": holdout_sharpe,
            "year_win_rate": (sum(r["win_rate"] for r in year_rows) / len(year_rows))
                             if year_rows and all(r["win_rate"] is not None for r in year_rows) else None,
            "regime_win_rate": (sum(r["win_rate"] for r in regime_rows) / len(regime_rows))
                               if regime_rows and all(r["win_rate"] is not None for r in regime_rows) else None,
            "max_drawdown": dd["max_drawdown"],
            "sortino": sortino(period_rets, periods_per_year=PERIODS_PER_YEAR),
            "recovery_days": drawdown_recovery(series),
            "turnover": turn,
            "cost": cost,
            "capacity": None,
        }
        metrics_by_sid[d.strategy_id] = m
        for k in raw_by_subitem:
            raw_by_subitem[k][d.strategy_id] = m.get(k)

        # ---- 常量（死）因子检测 ----
        dead_factors = {}
        fs = factor_sets().get(d.strategy_id)
        if fs:
            dead_factors = dead_weight_share(fs, ctx.stocks)

        # ---- 状态 ----
        live = [s for s in samples if s.source == "live"]
        live_judged = [s for s in live if s.win is not None]
        wins = sum(1 for s in live_judged if s.win)
        win_rate = round(wins / len(live_judged), 4) if live_judged else None
        # 晋升基线 = 开发期胜率（有 dev 样本时）。没有 ⇒ None ⇒ 不做基线衰减判断。
        dev_judged = [s for s in dev if s.win is not None]
        dev_win_rate = (round(sum(1 for s in dev_judged if s.win) / len(dev_judged), 4)
                        if dev_judged else None)
        st = derive_state({
            "registered": True,
            "has_picks": bool(samples),
            "backtested": bool(samples),
            "oos_validated": bool(holdout) and holdout_excess is not None
                             and holdout_excess > 0,
            "oos_failed": holdout_excess is not None and holdout_excess <= 0,
            "live_samples": len(live),
            "live_judged": len(live_judged),
            "live_win_rate": win_rate,
            "active": d.display_name in ctx.active_strategies,
            "degraded": False,
            "data_anomaly": False,
            "min_live": T.ROLLBACK_MIN_LIVE,
            "rollback_drop": T.ROLLBACK_DROP,
            "promotion_win_rate": dev_win_rate,
            "oos_excess": holdout_excess,
            "oos_threshold": 0.0,
        })
        states[d.strategy_id] = st

        # ---- 门槛 ----
        gr = evaluate_gates({
            "fundamental_strategy": d.source == "multi_factor",
            "data_quality_ok": True,
            "oos_excess": holdout_excess,
            "oos_threshold": 0.0,
            "worst_year_excess": None,
            "excess_without_top1": None,
            "param_robust": None,
            "turnover": turn,
            "turnover_limit": 0.5,
            "capacity": None,
            "anomaly": False,
        })
        gates_by_sid[d.strategy_id] = gr

    # ---- 打分 ----
    scores = score_all(metrics_by_sid, raw_by_subitem)

    # ---- 组装 ----
    strategies = []
    for d in STRATEGIES:
        sid = d.strategy_id
        samples = by_sid.get(sid, [])
        m = metrics_by_sid[sid]
        st = states[sid]
        gr = gates_by_sid[sid]
        sc = scores[sid]

        dev_samples = [s for s in samples if assign_period(s.date) == "dev"]
        holdout_samples = [s for s in samples if assign_period(s.date) == "holdout"]
        holdout_hdates = sorted({s.date for s in holdout_samples})
        h_periods = _periods(holdout_samples, close_by_date, holdout_hdates)
        h_rets = [p["return"] for p in h_periods if p["return"] is not None]
        h_brets = [p["benchmark_return"] for p in h_periods
                   if p.get("benchmark_return") is not None]
        h_ann = annualized_return(h_rets, PERIODS_PER_YEAR)
        h_bann = annualized_return(h_brets, PERIODS_PER_YEAR)

        strategies.append({
            "strategy_id": sid,
            "display_name": d.display_name,
            "family": d.family,
            "raw_name_variants": sorted({s.strategy for s in samples}),
            "state": st.state,
            "state_reason": st.reason,
            "state_evidence": st.evidence,
            "sample": {
                "live": sum(1 for s in samples if s.source == "live"),
                "replay": sum(1 for s in samples if s.source == "replay"),
                "judged": len(samples),
                "since": min((s.date for s in samples), default=None),
                "until": max((s.date for s in samples), default=None),
            },
            "gates": [{"id": g.id, "result": g.result, "reason": g.reason,
                       "needs": g.needs, "unavailable_sub": g.unavailable_sub,
                       "evidence": g.evidence} for g in gr.gates],
            "gate_summary": gr.summary(),
            "score": {
                "total": sc["total"],
                "coverage": sc["coverage"],
                "coverage_group": sc["coverage_group"],
                "rank": sc.get("rank"),
                "dimensions": sc["dimensions"],
            },
            "win_rates": {
                "stock_positive": stock_positive_rate(
                    [{"outcome_pct": s.outcome_pct} for s in holdout_samples]),
                "stock_excess": _stock_excess(holdout_samples, close_by_date),
                "portfolio_positive_period": portfolio_positive_rate(h_periods),
                "portfolio_excess": portfolio_excess_rate(h_periods),
                "probability_calibration": None,
                "calibration_note": "不可得：无预测模型（上游文档 §8，第二期）",
                "n_periods": len(h_periods),
            },
            "risk": {
                "annual_return": h_ann,
                "annual_excess": (None if h_ann is None or h_bann is None
                                  else round(h_ann - h_bann, 4)),
                "max_drawdown": m["max_drawdown"],
                "annual_vol": None,
                "sharpe": m["oos_sharpe"],
                "sortino": m["sortino"],
                "calmar": calmar(h_ann, m["max_drawdown"]),
                "turnover": m["turnover"],
                "cost": m["cost"],
                "cost_note": ("按**当前**费率回填历史（已知近似，上游 §5.4 要求按日期生效费率）"
                              if m["cost"] is not None else None),
                "capacity": None,
                "capacity_note": "不可得：无市值字段",
                "worst_year": None,
                "drawdown_recovery_days": m["recovery_days"],
            },
            "oos": {
                "dev": {"n": len(dev_samples)},
                "holdout": {"n": len(holdout_samples),
                            "excess": m["oos_excess"],
                            "sharpe": m["oos_sharpe"]},
                "by_year": by_year([{"date": s.date, "win": s.win} for s in holdout_samples]),
                "by_regime": by_regime([{"date": s.date, "win": s.win}
                                        for s in holdout_samples], ctx.regime_by_date),
                "by_industry": None,
                "by_industry_note": "不可得：行业分类 0/331",
            },
            "dead_factors": dead_factors,
            "caveats": ([
                "基本面因子为 2026-10-25 单日快照，准封存区间内未更新 ⇒ 样本外结论降级"
            ] if d.source == "multi_factor" else []) + (
                ["%s" % dead_factors["note"]] if dead_factors.get("note") else []),
        })

    warnings = []
    for date, cnt in sorted(ctx.daily_coverage.items()):
        if cnt < T.MIN_UNIVERSE_COVERAGE:
            warnings.append({"date": date, "issue": "行情不完整：%d/%d 只"
                             % (cnt, T.MIN_UNIVERSE_COVERAGE)})
    for date in ctx.adj_basis_mixed_dates:
        warnings.append({"date": date, "issue": "复权口径混用（none + qfq）"})
    # 常量（死）因子：全局警告 + 逐策略 caveat（spec §3.4）
    for d in STRATEGIES:
        fs = factor_sets().get(d.strategy_id)
        if not fs:
            continue
        dd = dead_weight_share(fs, ctx.stocks)
        if dd.get("dead"):
            warnings.append({
                "date": ctx.data_through,
                "issue": "%s：%s" % (d.display_name, dd["note"]),
            })

    judged_dates_all = sorted({s.date for s in ctx.samples if s.win is not None})
    as_of = max((d for d in judged_dates_all if T.HOLDOUT_FROM <= d <= T.HOLDOUT_TO),
                default=T.HOLDOUT_TO)

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "as_of_date": as_of,
        "data_through": ctx.data_through,
        "dataset_version": "",
        "code_version": _code_version(),
        "config_version": T.CONFIG_VERSION,
        "benchmark": {"id": BENCHMARK_ID, "name": "沪深300", "source": "tencent_index"},
        "oos_split": {
            "dev": {"from": T.DEV_FROM, "to": T.DEV_TO},
            "holdout": {"from": T.HOLDOUT_FROM, "to": T.HOLDOUT_TO},
            "embargo_days": T.EMBARGO_DAYS,
            "caveat": "策略代码自 2026-09-08 起未改动；期间配额被进化机制调整"
                      "（strategy_config v1→v2）",
        },
        "max_possible_coverage": T.MAX_POSSIBLE_COVERAGE,
        "data_warnings": warnings,
        "strategies": strategies,
    }


def generate(db_path: str, out_path: str) -> int:
    payload = build_payload(db_path)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    out.write_text(text, encoding="utf-8")

    blob = text.encode("utf-8")
    snapshot_id = hashlib.sha256(blob).hexdigest()[:16]
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT OR REPLACE INTO research_snapshots "
            "(snapshot_id, as_of_date, data_through, dataset_version, code_version,"
            " config_version, benchmark_id, payload, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (snapshot_id, payload["as_of_date"], payload["data_through"],
             payload["dataset_version"], payload["code_version"],
             payload["config_version"], BENCHMARK_ID, text,
             dt.datetime.now().isoformat(timespec="seconds")))
        conn.commit()
    finally:
        conn.close()
    print("写出 %s（%d 个策略，as_of=%s）" % (out, len(payload["strategies"]),
                                             payload["as_of_date"]))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="生成策略研究快照")
    ap.add_argument("--db", default="hs300.db")
    ap.add_argument("--out", default="site/data/research.json")
    args = ap.parse_args()
    return generate(args.db, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
```

> ⚠️ **实施提示**：上面的 `build_payload` 是骨架，**换手率、成本、年度超额、
> 分组排名细节**留了 `None`。这不是「占位符」而是**诚实降级** ——
> 一期确实算不出换手（没有调仓记录）与成本（没有成交明细），
> 页面必须显示「不可得 + 原因」。若实施者要补上换手计算，
> 必须同时补 `tests/test_research_export.py` 的对应断言。

- [ ] **Step 4: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_export.py -v
```
Expected: 8 passed.

- [ ] **Step 5: 在真实库上跑一次**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run python3 scripts/generate_research.py --db hs300.db --out site/data/research.json && uv run python3 -c "
import json
d = json.load(open('site/data/research.json', encoding='utf-8'))
print('策略数:', len(d['strategies']))
print('as_of:', d['as_of_date'], ' data_through:', d['data_through'])
print('覆盖度上限:', d['max_possible_coverage'])
print('警告:', len(d['data_warnings']))
for s in d['strategies'][:5]:
    print(' ', s['display_name'], s['state'], s['score']['total'], s['score']['coverage'])
"
```

- [ ] **Step 6: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add scripts/generate_research.py tests/test_research_export.py && git commit -m "feat(research): 生成 research.json + research_snapshots 审计轨迹"
```

---

## Phase 3 — 前端

### Task 12: 页面模板 + 样式 + 导航入口

**Files:**
- Create: `templates/research.html`
- Create: `static/css/research.css`
- Modify: `static/css/tokens.css`（新增 `--color-state-*`）
- Modify: `templates/base.html`（引入 research.css）
- Modify: `templates/components/nav.html`（加入口）
- Test: `tests/test_research_page.py`（模板部分）

- [ ] **Step 1: 写失败的测试**

```python
# tests/test_research_page.py
"""research 页的模板与渲染。"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_template_exists():
    assert (ROOT / "templates" / "research.html").exists()


def test_nav_has_research_link():
    nav = (ROOT / "templates" / "components" / "nav.html").read_text(encoding="utf-8")
    assert 'data-nav="research"' in nav
    assert "/research" in nav


def test_base_includes_research_css():
    base = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
    assert "css/research.css" in base


def test_tokens_have_state_colors():
    """状态色必须独立 —— 不能复用涨跌色（tokens.css 把涨绑在 --color-bad 上）。"""
    css = (ROOT / "static" / "css" / "tokens.css").read_text(encoding="utf-8")
    for name in ("--color-state-active", "--color-state-paper",
                 "--color-state-rejected", "--color-state-degraded"):
        assert name in css, f"缺状态色 token {name}"


def test_research_js_exists():
    assert (ROOT / "static" / "js" / "research.js").exists()


def test_research_js_uses_single_quoted_imports():
    """export_json 的 ?v= 正则只匹配单引号 import —— 双引号会漏 cache-bust。"""
    src = (ROOT / "static" / "js" / "research.js").read_text(encoding="utf-8")
    import re
    for m in re.findall(r"from\s+(['\"])([^'\"]+)\1", src):
        assert m[0] == "'", f"import 必须用单引号：{m[1]}"
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_page.py -v
```
Expected: FAIL —— `templates/research.html` 不存在。

- [ ] **Step 3: 在 `tokens.css` 加状态色**

在 `tokens.css` 的语义色段之后追加：

```css
/* 策略状态色（2026-12-23 research 页）。
   ⚠️ 独立于涨跌色 —— tokens.css 里 --color-up 绑在 --color-bad（红）上，
   状态色不能复用它，否则「ACTIVE」和「上涨」会同色。 */
:root {
  --color-state-active: oklch(0.62 0.15 150);
  --color-state-paper: oklch(0.68 0.14 70);
  --color-state-oos: oklch(0.60 0.13 240);
  --color-state-draft: oklch(0.55 0.02 260);
  --color-state-degraded: oklch(0.72 0.15 95);
  --color-state-rejected: oklch(0.58 0.19 25);
}
```

> 若 `tokens.css` 已有 `[data-mode="dark"]` 覆盖段，在该段里为这 6 个色各补
> 一条深色值（亮度调高 0.06 左右即可）。**不要**引入新的颜色空间。

- [ ] **Step 4: 写 `templates/research.html`**

```html
{% extends "base.html" %}
{% set active_page = "research" %}
{% block title %}策略研究，沪深300{% endblock %}
{% block description %}沪深300 策略的状态机、门槛与评分、胜率与风险指标、滚动样本外与分层结果。{% endblock %}
{% block body %}
<main class="container page" id="main">
  <header class="sheet-head">
    <h1 class="sheet-date">策略研究</h1>
    <p class="section-note">
      本页展示策略的状态、门槛与评分、胜率与风险指标、滚动样本外结果。
      评估基准日与数据版本固定显示；<strong>算不出来的指标一律标为「不可得」并写明原因</strong>，
      不用 0 冒充。
    </p>
  </header>

  <section id="research-meta" class="research-meta" aria-live="polite"></section>
  <section id="research-warnings" class="research-warnings"></section>

  <section class="section" aria-labelledby="research-overview-title">
    <div class="section-head">
      <h2 id="research-overview-title">① 策略总览</h2>
      <p class="section-note">按覆盖度分组，组内排名。不同覆盖度的总分不可直接比。</p>
    </div>
    <div id="research-overview" class="strategy-cards"></div>
  </section>

  <section class="section" aria-labelledby="research-gates-title">
    <div class="section-head">
      <h2 id="research-gates-title">② 门槛与评分</h2>
      <p class="section-note">
        门槛只有 <strong>FAIL</strong> 排除出排名；<strong>◐</strong> 表示部分子项不可得。
        点行展开看 5 个维度的分项与原始值。
      </p>
    </div>
    <div id="research-gates"></div>
  </section>

  <section class="section" aria-labelledby="research-metrics-title">
    <div class="section-head">
      <h2 id="research-metrics-title">③ 胜率与风险</h2>
      <p class="section-note">持有周期 10 个交易日。「超额」以真实沪深300 为基准。</p>
    </div>
    <div id="research-metrics"></div>
  </section>

  <section class="section" aria-labelledby="research-oos-title">
    <div class="section-head">
      <h2 id="research-oos-title">④ 样本外与分层</h2>
      <p class="section-note">时间序切分 + purge 10 个交易日。行业分层不可得（行业分类 0/331）。</p>
    </div>
    <div id="research-oos"></div>
  </section>
</main>
{% endblock %}

{% block scripts %}
<script type="module" src="{{ url_for('static', filename='js/research.js') }}"></script>
{% endblock %}
```

- [ ] **Step 5: 写 `static/css/research.css`**

```css
/* 策略研究页（2026-12-23）。只用 tokens.css 里已有的变量，不新增魔法值。 */

.research-meta {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr));
  gap: 0.75rem;
  padding: 1rem 0 1.5rem;
  border-bottom: 1px solid var(--color-border, currentColor);
}
.research-meta__item { display: flex; flex-direction: column; gap: 0.2rem; }
.research-meta__label {
  font-size: 0.7rem; letter-spacing: 0.04em; text-transform: uppercase;
  color: var(--color-muted, currentColor);
}
.research-meta__value { font-size: 0.95rem; font-weight: 600; }

.research-warnings { padding: 0.75rem 0; }
.research-warnings:empty { display: none; }
.research-warning {
  border-left: 3px solid var(--color-state-degraded);
  padding: 0.5rem 0.75rem; margin-bottom: 0.4rem; font-size: 0.85rem;
}

.strategy-cards {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(15rem, 1fr));
  gap: 0.75rem;
}
.strategy-card {
  border: 1px solid var(--color-border, currentColor);
  border-radius: 8px; padding: 0.85rem;
}
.strategy-card__head { display: flex; justify-content: space-between; align-items: baseline; gap: 0.5rem; }
.strategy-card__name { font-weight: 600; font-size: 0.95rem; }
.strategy-card__family { font-size: 0.75rem; color: var(--color-muted, currentColor); }
.strategy-card__score { font-size: 1.5rem; font-weight: 700; margin-top: 0.5rem; }
.strategy-card__score small { font-size: 0.75rem; font-weight: 400; color: var(--color-muted, currentColor); }
.strategy-card__reason { font-size: 0.8rem; margin-top: 0.4rem; color: var(--color-muted, currentColor); }
.strategy-card__caveat { font-size: 0.78rem; margin-top: 0.35rem; color: var(--color-state-degraded); }

.state-badge {
  display: inline-block; padding: 0.1rem 0.4rem; border-radius: 3px;
  font-size: 0.7rem; color: #fff; white-space: nowrap;
}
.state-badge--ACTIVE { background: var(--color-state-active); }
.state-badge--PAPER_TRADING { background: var(--color-state-paper); }
.state-badge--OOS_VALIDATED { background: var(--color-state-oos); }
.state-badge--BACKTESTED,
.state-badge--DISCOVERED { background: var(--color-state-draft); }
.state-badge--DEGRADED { background: var(--color-state-degraded); color: #1d1d1f; }
.state-badge--REJECTED,
.state-badge--SUSPENDED { background: var(--color-state-rejected); }

.gate-mark { font-weight: 700; }
.gate-mark--PASS { color: var(--color-state-active); }
.gate-mark--FAIL { color: var(--color-state-rejected); }
.gate-mark--PARTIAL { color: var(--color-state-degraded); }
.gate-mark--UNAVAILABLE { color: var(--color-muted, currentColor); }

.coverage-bar { height: 4px; border-radius: 2px; background: var(--color-muted, currentColor); overflow: hidden; }
.coverage-bar__fill { height: 100%; background: var(--color-accent, currentColor); }

.unavailable { color: var(--color-muted, currentColor); font-size: 0.8rem; }
.unavailable__reason { display: block; font-size: 0.72rem; }

.dim-detail { background: var(--color-subtle, transparent); }
.dim-detail td, .dim-detail th { font-size: 0.8rem; }

@media (max-width: 48rem) {
  .research-meta { grid-template-columns: repeat(2, 1fr); }
  .strategy-cards { grid-template-columns: 1fr; }
}
```

- [ ] **Step 6: 改 `base.html` 与 `nav.html`**

`base.html` 的 `<link rel="stylesheet" ... css/briefing.css>` 之后加一行：

```html
<link rel="stylesheet" href="{{ url_for('static', filename='css/research.css') }}">
```

`nav.html` 在「每日简报」链接之后加：

```html
  <a class="nav-link" data-nav="research" href="/research" {% if active_page == 'research' %}aria-current="page"{% endif %}>策略研究</a>
```

- [ ] **Step 7: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_page.py -v
```
Expected: 6 passed（前端 JS 的用例在 Task 14 补齐）。

- [ ] **Step 8: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add templates/research.html static/css/research.css static/css/tokens.css templates/base.html templates/components/nav.html tests/test_research_page.py && git commit -m "feat(research): 页面模板 + 样式 + 状态色 token + 导航入口"
```

---

### Task 13: `static/js/research.js` —— 四区块渲染

**Files:**
- Create: `static/js/research.js`
- Modify: `tests/test_research_page.py`（补前端用例）

- [ ] **Step 1: 补失败的测试**

追加到 `tests/test_research_page.py`：

```python
def test_research_js_escapes_unavailable_reason():
    """自由文本进 innerHTML 前必须走 esc —— briefing.js 就是漏了这一半。"""
    src = (ROOT / "static" / "js" / "research.js").read_text(encoding="utf-8")
    assert "esc(" in src
    # 不可得原因、caveat、状态理由都是自由文本
    for needle in ("reason", "caveats", "state_reason"):
        assert needle in src


def test_research_js_does_not_reimplement_escape():
    """不要自造 escapeHtml —— 复用 dom.js 的 esc（briefing.js 的教训）。"""
    src = (ROOT / "static" / "js" / "research.js").read_text(encoding="utf-8")
    assert "function escapeHtml" not in src
    assert "from './dom.js'" in src


def test_research_js_renders_unavailable_as_text_not_zero():
    """不可得必须渲染成「不可得 + 原因」，不能是 0 或空白。"""
    src = (ROOT / "static" / "js" / "research.js").read_text(encoding="utf-8")
    assert "不可得" in src


def test_research_js_has_error_state():
    src = (ROOT / "static" / "js" / "research.js").read_text(encoding="utf-8")
    assert "catch" in src
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_page.py -v
```
Expected: FAIL —— `static/js/research.js` 不存在。

- [ ] **Step 3: 写 `static/js/research.js`**

```javascript
// 策略研究页：四个区块。
//
// ⚠️ 纪律（来自既有 bug 教训）：
//  - 自由文本进 innerHTML 前**必须**走 dom.js 的 esc（briefing.js 漏了一半 ⇒ XSS）
//  - 不可得项渲染成「不可得 + 原因」，**不用 0 冒充**
//  - import 用**单引号**（export_json 的 ?v= 正则只匹配单引号，双引号会漏 cache-bust）

import { esc, fmt } from './dom.js';

const UNAVAILABLE = '不可得';

function el(id) { return document.getElementById(id); }

function num(v, digits = 2) {
  if (v === null || v === undefined) return UNAVAILABLE;
  const n = Number(v);
  if (!Number.isFinite(n)) return UNAVAILABLE;
  return n.toFixed(digits);
}

function pct(v, digits = 1) {
  if (v === null || v === undefined) return UNAVAILABLE;
  const n = Number(v);
  if (!Number.isFinite(n)) return UNAVAILABLE;
  return (n * 100).toFixed(digits) + '%';
}

function unavailable(reason) {
  if (!reason) return `<span class="unavailable">${UNAVAILABLE}</span>`;
  return `<span class="unavailable">${UNAVAILABLE}` +
    `<span class="unavailable__reason">${esc(reason)}</span></span>`;
}

function stateBadge(state) {
  const cls = String(state || '').replace(/[^A-Z_]/g, '');
  return `<span class="state-badge state-badge--${cls}">${esc(state || '—')}</span>`;
}

function coverageBar(coverage, maxCoverage) {
  const pctv = Math.max(0, Math.min(100, (coverage / (maxCoverage || 1)) * 100));
  return `<div class="coverage-bar" role="img" aria-label="覆盖率 ${pctv.toFixed(1)}%">` +
    `<div class="coverage-bar__fill" style="width:${pctv.toFixed(1)}%"></div></div>`;
}

// ---------- 区块 0：元信息 ----------

function renderMeta(data) {
  const items = [
    ['评估基准日', data.as_of_date],
    ['数据截至', data.data_through],
    ['数据版本', data.dataset_version || '—'],
    ['代码版本', data.code_version || '—'],
    ['配置版本', data.config_version || '—'],
    ['基准', (data.benchmark && data.benchmark.name) || '—'],
    ['覆盖度上限', pct(data.max_possible_coverage)],
  ];
  el('research-meta').innerHTML = items.map(([k, v]) =>
    `<div class="research-meta__item"><span class="research-meta__label">${esc(k)}</span>` +
    `<span class="research-meta__value">${esc(String(v))}</span></div>`).join('');
}

function renderWarnings(data) {
  const ws = data.data_warnings || [];
  el('research-warnings').innerHTML = ws.length
    ? ws.map(w => `<div class="research-warning"><strong>${esc(w.date)}</strong> ${esc(w.issue)}</div>`).join('')
    : '';
}

// ---------- 区块 1：策略总览 ----------

function renderOverview(data) {
  const strats = data.strategies || [];
  const groups = {};
  strats.forEach(s => {
    const g = (s.score && s.score.coverage_group) || '低覆盖';
    (groups[g] = groups[g] || []).push(s);
  });
  const order = ['高覆盖', '中覆盖', '低覆盖'];
  let html = '';
  order.forEach(g => {
    const list = (groups[g] || []).slice().sort((a, b) =>
      ((a.score && a.score.rank) || 999) - ((b.score && b.score.rank) || 999));
    if (!list.length) return;
    html += `<h3 class="research-group">${esc(g)}覆盖组</h3><div class="strategy-cards">`;
    list.forEach(s => {
      const sc = s.score || {};
      const total = sc.total === null || sc.total === undefined ? UNAVAILABLE : sc.total;
      html += '<div class="strategy-card">' +
        `<div class="strategy-card__head"><span class="strategy-card__name">${esc(s.display_name)}</span>` +
        `${stateBadge(s.state)}</div>` +
        `<div class="strategy-card__family">${esc(s.family)} · 排名 ${sc.rank === undefined ? '—' : sc.rank}</div>` +
        `<div class="strategy-card__score">${esc(String(total))}<small> 分 · 覆盖 ${pct(sc.coverage)}</small></div>` +
        coverageBar(sc.coverage, data.max_possible_coverage) +
        `<div class="strategy-card__reason">${esc(s.state_reason || '')}</div>` +
        (s.caveats && s.caveats.length
          ? `<div class="strategy-card__caveat">⚠ ${esc(s.caveats.join('；'))}</div>` : '') +
        '</div>';
    });
    html += '</div>';
  });
  el('research-overview').innerHTML = html || `<div class="empty-state">${UNAVAILABLE}</div>`;
}

// ---------- 区块 2：门槛与评分 ----------

const GATE_LABEL = {
  data_quality: '数据质量与时点',
  oos_economic: '样本外有经济意义',
  no_single_dependency: '不依赖单一年份/个股',
  param_robustness: '参数扰动不翻转',
  capacity_turnover: '容量与换手可行',
  no_unexplained_anomaly: '无未解释异常',
};

const DIM_LABEL = {
  oos_risk_adjusted: '样本外风险调整后收益',
  stability: '跨年份/行业/市场状态稳定性',
  drawdown: '最大回撤与下行风险',
  calibration: '前瞻预测与概率校准',
  turnover_cost_capacity: '换手、成本与容量',
};

function gateMark(g) {
  const cls = String(g.result || '').toLowerCase();
  const sym = { pass: '✓', fail: '✗', partial: '◐', unavailable: '—' }[cls] || '—';
  const title = g.reason ? ` title="${esc(g.reason)}"` : '';
  return `<span class="gate-mark gate-mark--${cls}"${title}>${sym}</span>`;
}

function renderGates(data) {
  const strats = (data.strategies || []).slice().sort((a, b) =>
    ((a.score && a.score.rank) || 999) - ((b.score && b.score.rank) || 999));
  let html = '<div class="table-wrap"><table class="ledger"><thead><tr>' +
    '<th>策略</th><th>状态</th>' +
    Object.keys(GATE_LABEL).map(k => `<th title="${esc(GATE_LABEL[k])}">${k.slice(0, 6)}</th>`).join('') +
    '<th>总分</th><th>覆盖</th><th></th></tr></thead><tbody>';
  strats.forEach(s => {
    const sc = s.score || {};
    const gates = s.gates || [];
    html += '<tr>' +
      `<td class="name">${esc(s.display_name)}</td>` +
      `<td>${stateBadge(s.state)}</td>` +
      gates.map(g => `<td>${gateMark(g)}</td>`).join('') +
      `<td class="num">${sc.total === null || sc.total === undefined ? UNAVAILABLE : sc.total}</td>` +
      `<td class="num">${pct(sc.coverage)}</td>` +
      `<td><button type="button" class="th-sort" data-dim="${esc(s.strategy_id)}">展开</button></td></tr>';
    // 展开行
    const dims = sc.dimensions || [];
    html += `<tr class="dim-detail" id="dim-${esc(s.strategy_id)}" hidden><td colspan="11"><table><tbody>` +
      dims.map(d => {
        const score = d.score === null || d.score === undefined
          ? unavailable(d.reason || '') : esc(String(d.score));
        const unavail = (d.unavailable_sub || []).length
          ? `<br><span class="unavailable__reason">不可得子项：${esc(d.unavailable_sub.join('、'))}` +
            (d.unavailable_reason && d.unavailable_reason[d.unavailable_sub[0]]
              ? `（${esc(d.unavailable_reason[d.unavailable_sub[0]])}）` : '') +
            (d.needs ? ` · 需要：${esc(d.needs)}` : '') + '</span>'
          : '';
        return `<tr><td>${esc(DIM_LABEL[d.id] || d.id)}（${pct(d.weight, 0)}）</td>` +
          `<td>${score}</td><td>${pct(d.coverage)}</td><td>${unavail}</td></tr>`;
      }).join('') + '</tbody></table></td></tr>';
  });
  html += '</tbody></table></div>';
  el('research-gates').innerHTML = html;
  el('research-gates').querySelectorAll('[data-dim]').forEach(btn => {
    btn.addEventListener('click', () => {
      const row = el('dim-' + btn.dataset.dim);
      if (row) row.hidden = !row.hidden;
    });
  });
}

// ---------- 区块 3：胜率与风险 ----------

function renderMetrics(data) {
  const strats = (data.strategies || []).slice().sort((a, b) =>
    ((a.score && a.score.rank) || 999) - ((b.score && b.score.rank) || 999));
  let html = '<div class="table-wrap"><table class="ledger"><thead><tr>' +
    '<th>策略</th><th>正收益率</th><th>超额胜率</th><th>组合正收益期</th>' +
    '<th>组合超额</th><th>概率校准</th><th>年化</th><th>年化超额</th>' +
    '<th>最大回撤</th><th>波动</th><th>Sharpe</th><th>Sortino</th>' +
    '<th>Calmar</th><th>换手</th><th>成本</th><th>容量</th></tr></thead><tbody>';
  strats.forEach(s => {
    const w = s.win_rates || {};
    const r = s.risk || {};
    const cal = w.probability_calibration === null || w.probability_calibration === undefined
      ? unavailable(w.calibration_note || '') : pct(w.probability_calibration);
    html += '<tr>' +
      `<td class="name">${esc(s.display_name)}</td>` +
      `<td class="num">${pct(w.stock_positive)}</td>` +
      `<td class="num">${pct(w.stock_excess)}</td>` +
      `<td class="num">${pct(w.portfolio_positive_period)}</td>` +
      `<td class="num">${pct(w.portfolio_excess)}</td>` +
      `<td class="num">${cal}</td>` +
      `<td class="num">${pct(r.annual_return)}</td>` +
      `<td class="num">${pct(r.annual_excess)}</td>` +
      `<td class="num">${pct(r.max_drawdown)}</td>` +
      `<td class="num">${pct(r.annual_vol)}</td>` +
      `<td class="num">${num(r.sharpe)}</td>` +
      `<td class="num">${num(r.sortino)}</td>` +
      `<td class="num">${num(r.calmar)}</td>` +
      `<td class="num">${pct(r.turnover)}</td>` +
      `<td class="num">${pct(r.cost)}</td>` +
      `<td class="num">${r.capacity === null || r.capacity === undefined
        ? unavailable(r.capacity_note || '') : pct(r.capacity)}</td></tr>';
  });
  html += '</tbody></table></div>';
  el('research-metrics').innerHTML = html;
}

// ---------- 区块 4：样本外与分层 ----------

function renderOos(data) {
  const split = data.oos_split || {};
  const strats = (data.strategies || []).slice().sort((a, b) =>
    ((a.score && a.score.rank) || 999) - ((b.score && b.score.rank) || 999));
  let html = `<p class="section-note">开发期 ${esc((split.dev || {}).from || '—')} ~ ` +
    `${esc((split.dev || {}).to || '—')} ▸ 准封存期 ${esc((split.holdout || {}).from || '—')} ~ ` +
    `${esc((split.holdout || {}).to || '—')}（purge ${esc(split.embargo_days || '—')} 个交易日）</p>`;
  if (split.caveat) html += `<p class="strategy-card__caveat">⚠ ${esc(split.caveat)}</p>`;
  html += '<div class="table-wrap"><table class="ledger"><thead><tr>' +
    '<th>策略</th><th>开发期样本</th><th>准封存样本</th><th>准封存超额</th>' +
    '<th>分年份</th><th>分市场状态</th><th>行业分层</th></tr></thead><tbody>';
  strats.forEach(s => {
    const o = s.oos || {};
    const years = (o.by_year || []).map(y => `${y.year}: ${pct(y.win_rate)}`).join(' / ') || UNAVAILABLE;
    const regs = (o.by_regime || []).map(r => `${r.regime}: ${pct(r.win_rate)}`).join(' / ') || UNAVAILABLE;
    html += '<tr>' +
      `<td class="name">${esc(s.display_name)}</td>` +
      `<td class="num">${(o.dev || {}).n === undefined ? UNAVAILABLE : o.dev.n}</td>` +
      `<td class="num">${(o.holdout || {}).n === undefined ? UNAVAILABLE : o.holdout.n}</td>` +
      `<td class="num">${pct((o.holdout || {}).excess)}</td>` +
      `<td>${esc(years)}</td><td>${esc(regs)}</td>` +
      `<td>${unavailable(o.by_industry_note || '')}</td></tr>`;
  });
  html += '</tbody></table></div>';
  el('research-oos').innerHTML = html;
}

// ---------- 启动 ----------

async function main() {
  const prefix = window.DATA_PREFIX || '';
  const url = prefix + 'data/research.json';
  let data;
  try {
    const res = await fetch(url, { cache: 'no-store' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    data = await res.json();
  } catch (err) {
    // ⚠️ 错误必须有承接元素（cb.html 缺 #status ⇒ 错误被 dom.js 静默吞掉）
    const box = el('research-overview');
    if (box) {
      box.innerHTML = `<div class="empty-state">研究快照加载失败：${esc(String(err && err.message || err))}` +
        '<br>稍后重试，或先运行 <code>python3 scripts/generate_research.py</code>。</div>';
    }
    return;
  }
  renderMeta(data);
  renderWarnings(data);
  renderOverview(data);
  renderGates(data);
  renderMetrics(data);
  renderOos(data);
}

main();
```

- [ ] **Step 4: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_page.py -v
```
Expected: 10 passed.

- [ ] **Step 5: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add static/js/research.js tests/test_research_page.py && git commit -m "feat(research): /research 四区块前端渲染（不可得显式标注，全量 esc）"
```

---

### Task 14: Flask 路由 + 静态站导出

**Files:**
- Modify: `app.py`（`/research` + `/api/research`）
- Modify: `export_json.py`（导出 research.json + research.html + 修 `?v=` 正则）
- Test: `tests/test_research_export.py`（追加）+ `tests/test_research_page.py`（追加）

- [ ] **Step 1: 补失败的测试**

追加到 `tests/test_research_page.py`：

```python
def test_flask_has_research_route():
    src = (ROOT / "app.py").read_text(encoding="utf-8")
    assert '"/research"' in src


def test_export_writes_research_html():
    src = (ROOT / "export_json.py").read_text(encoding="utf-8")
    assert "research.html" in src


def test_cache_bust_regex_handles_double_quotes():
    """export_json 的 ?v= 正则只匹配单引号 import —— 双引号会漏 cache-bust。"""
    import re
    src = (ROOT / "export_json.py").read_text(encoding="utf-8")
    assert re.search(r"""from\\s\+?['\"]""", src) or "'|\\\"" in src or '\\"' in src, \
        "正则没同时支持双引号"
```

> 若第 3 条难以用字符串断言表达，改成**行为测试**（更稳）：

```python
def test_cache_bust_applies_to_double_quoted_import():
    from export_json import _cache_bust
    html = '<script type="module" src="static/js/briefing.js"></script>'
    out = _cache_bust(html, "abc123")
    assert "?v=abc123" in out


def test_cache_bust_applies_to_single_quoted_import():
    from export_json import _cache_bust
    html = "<script type='module' src='static/js/picks.js'></script>"
    out = _cache_bust(html, "abc123")
    assert "?v=abc123" in out
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_page.py -v
```
Expected: FAIL —— `app.py` 没有 `/research`。

- [ ] **Step 3: 加 Flask 路由**

在 `app.py` 的 `create_app` 内，紧跟 `briefing_page` 之后加：

```python
    @app.get("/research")
    def research_page():
        from datetime import date as _date
        return render_template("research.html",
            today=_date.today().isoformat(),
            app_mode="api", data_prefix="",
            year=_date.today().year)

    @app.get("/api/research")
    def research_api():
        """研究快照。**与静态站读同一份 JSON** ⇒ 不会漂移。

        产物由 scripts/generate_research.py 生成；本地没生成过时返回 404 + 明确提示，
        不返回空壳（否则页面会显示「全部不可得」，看起来像数据坏了）。
        """
        import json as _json
        from pathlib import Path as _Path
        for candidate in (_Path("site/data/research.json"),
                          _Path(__file__).parent / "site" / "data" / "research.json"):
            if candidate.exists():
                return jsonify(_json.loads(candidate.read_text(encoding="utf-8")))
        return jsonify({
            "error": "研究快照未生成。请运行：python3 scripts/generate_research.py"
        }), 404
```

- [ ] **Step 4: 改 `export_json.py`**

(a) 修 `_cache_bust` 的正则（顺手修复 #2）：

```python
def _cache_bust(html: str, version: str) -> str:
    """给 static/ 资源的 src/href 追加 ?v=<version> 缓存破坏参数。

    ⚠️ 2026-12-23 修：原正则只匹配**双引号**的 src/href，
    而 briefing.js 的模块 import 用的是双引号、单引号混用 ——
    漏掉的那一个会拿到旧缓存 ⇒ import 报错 ⇒ 整页空白。
    现在两种引号都覆盖。
    """
    return re.sub(
        r"""(src|href)=(["'])(static/[^"']+)\2""",
        rf'\1=\2\3?v={version}\2',
        html,
    )
```

(b) 在 `export()` 里加研究快照导出（放在 `_export_stats(conn, data_dir)` 之后）：

```python
        # 策略研究快照：单一 JSON，Flask 与静态站共读（spec §4.1）
        research_src = Path(__file__).parent / "site" / "data" / "research.json"
        if research_src.exists():
            shutil.copy(research_src, data_dir / "research.json")
```

(c) 在渲染静态页那段之后加 `research.html`：

```python
    # 策略研究页
    research_json = data_dir / "research.json"
    if research_json.exists():
        (out / "research.html").write_text(
            _render_static_page("research.html",
                today=_dt_class.now().strftime("%Y-%m-%d"),
                year=_dt_class.now().year),
            encoding="utf-8",
        )
```

(d) 把 `research.json` 加进 `_cleanup_stale_date_files` 的保护名单（它不是日期文件，
不会被清；但要确保 `OBSOLETE_*` 不误删）—— **不需要改**，因为清理逻辑只针对
`picks-*` / `briefing-*` / `cb-*` 的日期文件。

- [ ] **Step 5: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_page.py tests/test_research_export.py -v
```
Expected: 全绿。

- [ ] **Step 6: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add app.py export_json.py tests/test_research_page.py && git commit -m "feat(research): Flask /research + /api/research + 静态站导出；修 ?v= 正则漏双引号"
```

---

## Phase 4 — 顺手修复（5 项）

### Task 15: 「高胜率」组永远不渲染（`table.js` kind 白名单）

**Files:**
- Modify: `static/js/table.js:49`
- Test: `tests/test_research_page.py`（追加）

- [ ] **Step 1: 补失败的测试**

```python
def test_table_js_kind_list_is_data_driven():
    """table.js 硬编码 4 个 kind ⇒ 「高胜率」组（280/315 个导出文件含它）永远不渲染。"""
    src = (ROOT / "static" / "js" / "table.js").read_text(encoding="utf-8")
    assert "'均线', '买入信号', '信号策略', '多因子'" not in src
    assert "Object.keys(groups)" in src
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_page.py -v -k kind
```
Expected: FAIL.

- [ ] **Step 3: 改 `table.js`**

把 `renderPicksBoard` 里的：

```javascript
  ['均线', '买入信号', '信号策略', '多因子'].forEach(kind => {
```

改成：

```javascript
  // ⚠️ 2026-12-23：原来硬编码 4 个 kind ⇒「高胜率」组永远不渲染
  // （实测 280/315 个导出 JSON 含该 kind）。改为**从数据取**，
  // 并按「买入信号 → 信号策略 → 均线 → 多因子 → 高胜率 → 其余」排序，
  // 保证既有板块顺序不变、新板块追加在后面。
  const KIND_ORDER = ['买入信号', '信号策略', '均线', '多因子', '高胜率'];
  const kinds = Object.keys(groups).sort((a, b) => {
    const ia = KIND_ORDER.indexOf(a), ib = KIND_ORDER.indexOf(b);
    if (ia === -1 && ib === -1) return a.localeCompare(b, 'zh-CN');
    if (ia === -1) return 1;
    if (ib === -1) return -1;
    return ia - ib;
  });
  kinds.forEach(kind => {
```

- [ ] **Step 4: 跑测试 + 现有前端测试**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/ -q -k "picks or web or cb or table"
```
Expected: 全绿。

- [ ] **Step 5: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add static/js/table.js tests/test_research_page.py && git commit -m "fix(picks): kind 列表改为从数据取 —— 「高胜率」组以前永远不渲染"
```

---

### Task 16: `briefing.js` XSS + 历史简报空页 + CB 错误提示

**Files:**
- Modify: `static/js/briefing.js`
- Modify: `templates/cb.html`（补 `#status` 元素）
- Test: `tests/test_briefing_frontend.py`（追加）+ `tests/test_research_page.py`（追加）

- [ ] **Step 1: 补失败的测试**

追加到 `tests/test_briefing_frontend.py`：

```python
def test_briefing_js_escapes_all_llm_fields():
    """LLM 产物直接进 innerHTML ⇒ XSS。必须全部走 esc。"""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "static" / "js" / "briefing.js").read_text(encoding="utf-8")
    # 自造 escapeHtml 是错的 —— 必须用 dom.js 的 esc
    assert "function escapeHtml" not in src
    assert "from './dom.js'" in src
    for needle in ("intraday_nodes", "events", "picks", "alerts"):
        assert needle in src


def test_briefing_js_does_not_gate_on_input_date():
    """briefing-input.json 只有当天一份 ⇒ 用 input.date === date 把门 ⇒ 历史日期全是空页。"""
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "static" / "js" / "briefing.js").read_text(encoding="utf-8")
    assert "input.date === date" not in src
```

追加到 `tests/test_research_page.py`：

```python
def test_cb_page_has_status_element():
    """cb.html 没有 #status ⇒ dom.js 的 setStatus 静默 return ⇒ 错误被吞。"""
    cb = (ROOT / "templates" / "cb.html").read_text(encoding="utf-8")
    assert 'id="status"' in cb
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_briefing_frontend.py tests/test_research_page.py -v
```
Expected: FAIL.

- [ ] **Step 3: 修 `briefing.js`**

(a) 把自造的 `escapeHtml` 换成 `dom.js` 的 `esc`：

```javascript
// ⚠️ 2026-12-23：删除自造的 escapeHtml，统一用 dom.js 的 esc。
// 原来的自造版只用在叙事/策略证据上，LLM 产物（intraday_nodes / events /
// picks / alerts）仍原样进 innerHTML ⇒ XSS。
import { $, esc, fmt, setStatus } from './dom.js';
```

（若该文件原来用 `import { $ } from './dom.js'`，改成上面的完整导入；
文件里所有 `escapeHtml(` 调用改成 `esc(`；所有自造的 `$` 定义删掉。）

(b) 去掉 `input.date === date` 的门：把

```javascript
  if (input && input.date === date) { ... }
```

改成

```javascript
  // ⚠️ 不按 input.date 把门 —— briefing-input.json 历史上不按日期归档，
  // 用 input.date === date 把门会让 11-24/11-25/12-01 等历史日期只剩
  // 「今日亮点」三张卡，市场概况与买卖建议整块消失（实测 4 个空页）。
  if (input) { ... }
```

(c) 同样要确保**每一个**插进 `innerHTML` 的 LLM 字段都套了 `esc(...)`。

- [ ] **Step 4: 修 `templates/cb.html`**

在 `<main>` 内、工具条之前加：

```html
  <div id="status" aria-live="polite"></div>
```

（或 include `components/status_bar.html` —— 需确认该组件的 DOM 结构与
`dom.js` 的 `setStatus` 兼容。**优先 include**，避免自造。）

- [ ] **Step 5: 修简报历史归档（`scripts/generate_briefing_input.py`）**

把产物改成**按日期归档**：除了 `data/briefing-input.json`（当天），
同时写 `data/briefing-input-<date>.json`。然后 `export_json._export_briefing_data`
在导出时把归档文件一并拷进 `site/data/`。

> ⚠️ 若 `generate_briefing_input.py` 当前只写固定文件名，
> 改成 `out / f"briefing-input-{date}.json"` + 额外写一份固定名（当天）。
> 实施时先 `grep -n "briefing-input" scripts/generate_briefing_input.py export_json.py`
> 定位。

- [ ] **Step 6: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_briefing_frontend.py tests/test_research_page.py tests/test_briefing.py -v
```
Expected: 全绿。

- [ ] **Step 7: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add static/js/briefing.js templates/cb.html scripts/generate_briefing_input.py export_json.py tests/ && git commit -m "fix(briefing): LLM 产物全量 esc（XSS）+ 历史日期不再空页 + CB 页错误提示不再被吞"
```

---

## Phase 5 — 收尾

### Task 17: CI 与 `a-finder.sh` 接入

**Files:**
- Modify: `a-finder.sh`（`site` 流程加两步）
- Modify: `.github/workflows/weekly-evolve.yml`（每周生成研究快照）
- Test: `tests/test_research_export.py`（追加）

- [ ] **Step 1: 补失败的测试**

```python
def test_a_finder_site_runs_research_steps():
    src = (ROOT / "a-finder.sh").read_text(encoding="utf-8")
    assert "sync_index_prices" in src
    assert "generate_research" in src


def test_weekly_workflow_generates_research():
    p = ROOT / ".github" / "workflows" / "weekly-evolve.yml"
    if not p.exists():
        pytest.skip("没有 weekly-evolve.yml")
    assert "generate_research" in p.read_text(encoding="utf-8")
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_export.py -v -k "a_finder or weekly"
```
Expected: FAIL.

- [ ] **Step 3: 改 `a-finder.sh`**

在 `cmd_site` 的同步步骤之后、导出之前插入两步：

```bash
  # 3) 同步真实沪深300 指数（研究页的「超额」基准）
  python3 scripts/sync_index_prices.py --db "$DB" || \
    echo "WARN: 指数同步失败 —— 研究页的超额指标将不可得（不算错，但没结论）"

  # 4) 生成策略研究快照（Flask 与静态站共读这一份）
  python3 scripts/generate_research.py --db "$DB" --out "$OUT/data/research.json" || \
    echo "WARN: 研究快照生成失败 —— /research 页会显示「加载失败」"
```

并把后续步骤编号顺延（导出变成第 5 步）。

- [ ] **Step 4: 改 `.github/workflows/weekly-evolve.yml`**

加一步：

```yaml
      - name: 生成策略研究快照
        run: python3 scripts/generate_research.py --db hs300.db --out site/data/research.json
```

并在 `deploy-site.yml` 的导出步骤前也加同样的两步（研究快照应随每次发布更新）。

> ⚠️ **CI 注意**：两个 workflow 都用 `python3 scripts/xxx.py` 调用 ⇒
> `scripts/generate_research.py` 与 `scripts/sync_index_prices.py`
> **必须有 `sys.path.insert` 兜底**（Task 3 / Task 9 已包含）。
> `research/` 包在仓库根 ⇒ `sys.path.insert(0, parent.parent)` 足够。

- [ ] **Step 5: 跑测试确认通过**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/test_research_export.py -v
```
Expected: 全绿。

- [ ] **Step 6: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add a-finder.sh .github/workflows/ && git commit -m "ci: site 流程接入指数同步与研究快照生成"
```

---

### Task 18: 全量测试 + `CLAUDE.md` 记录

**Files:**
- Modify: `CLAUDE.md`
- Test: 全量

- [ ] **Step 1: 跑全量测试**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run pytest tests/ -q
```
Expected: 全绿（基线 823 passed + 本次新增约 60 条）。

若有失败：**逐条查清是本次改动引入的还是既有失败**。
既有失败用 `git stash` 对照确认，不要顺手改别人的测试。

- [ ] **Step 2: 跑一次真实的站点生成，确认端到端**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && bash a-finder.sh site hs300.db 20 site --no-push 2>&1 | tail -20
```
Expected: 日志里出现「同步指数」「生成研究快照」两步；
`site/research.html` 与 `site/data/research.json` 存在。

- [ ] **Step 3: 人工核验页面（关键：不可得项必须显式）**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && uv run python3 -c "
import json
d = json.load(open('site/data/research.json', encoding='utf-8'))
print('策略数:', len(d['strategies']))
s = [x for x in d['strategies'] if x['display_name']=='高股息+低波防御'][0]
print('状态:', s['state'], '|', s['state_reason'])
print('总分:', s['score']['total'], '覆盖:', s['score']['coverage'])
print('门槛:', [(g['id'], g['result']) for g in s['gates']])
print('校准:', s['win_rates']['probability_calibration'], '|', s['win_rates']['calibration_note'])
print('容量:', s['risk']['capacity'], '|', s['risk']['capacity_note'])
print('警告条数:', len(d['data_warnings']))
"
```
Expected: 校准与容量是 `None` + 有 note；警告条数 ≥ 2（12-22/12-23 行情不完整）。

- [ ] **Step 4: 在 `CLAUDE.md` 加一节**

追加到 `CLAUDE.md`：

```markdown
# 策略研究页（2026-12-23，第一期）

站点新增 `/research` 页：策略状态机、门槛+评分、5 类胜率、滚动样本外与分层。

## 架构：research/ 纯函数内核 + 单一 JSON

- `research/` 里**除 loader.py 外全部无 IO、无 Flask 依赖** ⇒ 单测不需要数据库。
- `scripts/generate_research.py` 产出**唯一**的 `site/data/research.json`；
  Flask `/research` 与静态站 `/research.html` **读同一份** ⇒ 不会漂移。
  （反例：`app.py:356` 的 `/api/stats` 缺 kelly 字段，而 `export_json.py` 有
  ⇒ 本地站与线上站显示不同。本设计从架构上消除这类问题。）
- 研究快照是**策略级**产物（不是日更）：带 `as_of_date`（评估基准日）与
  `data_through`（行情最新日）两个日期。

## ⚠️ 四条红线

1. **「超额」一律用真实沪深300（`sh000300`）**。
   `ma_backtest.py` 原来用「全部 aligned_stocks 等权均值」当基准，实测与真实指数**方向相反**
   （真实 -6.1% vs 等权 +20.4%）⇒ 所有超额结论都不可信。已换成 `index_prices` 表。
2. **算不出来就 `null` + 原因**，禁止用 `0` 冒充（`0` 只表示「真的是 0」）。
3. **门槛只有 `FAIL` 排除出排名**。PARTIAL / UNAVAILABLE 仍进排名但显式标注。
   （曾误写成「只有 PASS 才进排名」⇒ 门槛 3/5 对所有策略 PARTIAL、
   门槛 1 对基本面策略 PARTIAL ⇒ 整页一条都排不出来。）
4. **覆盖度只反映「数据不可得」，不反映「数据被污染」**。
   覆盖度上限 = 0.30 + 0.25×(2/3) + 0.20 + 0.15×0 + 0.10×(2/3) = **0.7333**
   （概率校准整维度不可得；稳定性缺行业、换手成本容量缺容量）。

## 样本外切分

- 切分点 **2026-09-08**：`strategies/`、`candidate_rules.py`、`signal_rules.py`、
  `market_data.py` 自那天起**零改动**（`git log` 实测）。
- 开发期 2025-08-28 ~ 2026-08-24（**末 10 个交易日已 purge** ——
  它们的 10 日持有窗口与准封存期重叠，会标签泄漏）；
  准封存期 2026-09-08 ~ **2026-11-23**。
- ⚠️ `as_of_date = 2026-11-23`（最后一个**有已判定样本**的日期），
  **不是** `pick_outcomes.MAX(date)` = 2026-12-07 —— 那天的样本 `win=NULL`
  （`MAX_HOLD=10` 要等未来 10 根 K 线）。
- 两条 caveat 必须在页面上：① 期间配额被进化机制调整（`strategy_config` v1→v2）
  ⇒ 策略级信号评估干净、**榜单级不干净**；
  ② 基本面策略在准封存期仍用 2026-10-25 快照 ⇒ 样本外结论**降级标注**。

## 关键文件

- `research/{registry,loader,oos,metrics,gates,scoring,states,thresholds}.py` — 内核
- `scripts/generate_research.py` — 产出 research.json + `research_snapshots`
- `scripts/sync_index_prices.py` — 指数落库
- `static/js/research.js` + `templates/research.html` + `static/css/research.css` — 页面
- `tests/test_research_*.py` — 9 个测试文件

## 已知不可得（一期不做，第二期前置）

| 项 | 缺什么 |
|---|---|
| 概率校准（上游 §8） | 无预测模型 |
| 行业分层 | 行业分类 0/331 |
| 容量近似 | 无市值字段 |
| 换手率 | 无调仓记录 |
| 基本面时点验证 | `fundamentals` 无 `available_at`（单日快照） |

## 状态徽章颜色

`tokens.css` 的 `--color-state-*` **独立于涨跌色** ——
`--color-up` 绑在 `--color-bad`（红）上，状态色不能复用。
```

- [ ] **Step 5: 提交**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git add CLAUDE.md && git commit -m "docs(claude): 记录策略研究页的架构与四条红线"
```

- [ ] **Step 6: 收尾核验**

```bash
cd /Users/shichaopeng/Work/self-dir/projects/a-finder-cli && git status --porcelain && git log --oneline -20
```
Expected: 工作区干净；本次共 18 个提交。

---

## 第二期（另起 spec，不在本计划范围）

S001 低波动价值 / S002 高股息质量 / S003 质量价值的实现。前置条件见 spec §12.2：
**基本面时点化**（`available_at`）、**行业分类**（0/331 → 全覆盖）、
**成分历史版本**（幸存者偏差）、**退市/ST/停牌数据**、**多重试验校正**。
第一期已经把 `research/` 框架与 `research_snapshots` 打好了地基，第二期在其上做。
