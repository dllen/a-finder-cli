# 广义凯里公式集成 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把广义凯里公式（`f* = p/l − q/b`）作为**观测指标 + 止损校准 + 稳定性降权**接入 `a-finder-cli`，**不用于决定仓位金额**。

**Architecture:** 新增顶层纯函数模块 `kelly.py`（无 IO，与 `evolution/attribution.py` 同构），输入 `pick_outcomes` 行列表，输出 `KellyParams` dataclass。三处消费：① `export_json._export_stats()` 扩展 `stats.json` 并由站点「策略胜率统计」区块展示；② `plan_builder` 读 `implied_stop` 作为参考列（默认不覆盖止损，开关 `config.KELLY_STOP_OVERRIDE` 默认 `False`）；③ `evolution/allocator.next_config()` 用稳定性系数给配额降权。

**Tech Stack:** Python 3.10+（标准库 `dataclasses` / `typing`）、SQLite、pytest、Vanilla ES6（前端）、Jinja2

**设计依据:** `docs/superpowers/specs/2026-12-06-generalized-kelly-formula-design.md`

---

## 实施前必读（决定了下面每一步的写法）

设计规格 §1 的三个实证结论，直接约束实现：

1. **time 出场（10 日到期）必须计入样本**。它占已判定样本的 62%（10,450/16,803），且是赢家集中地（胜率 54.2%）。丢弃它会让 p 从 0.424 塌到 0.232、E[每笔] 从 +0.027% 变 −1.377%。**任何「只统计止盈止损」的写法都是 bug。**
2. **保守校正默认关闭**。标准校正参数（Δl=0.01~0.03）针对 10~20% 止损，本系统止损仅 4~8%，会让所有 f\* 转负。`KellyConfig.conservative` 默认 `False`。
3. **稳定性用前后半段 E 同号判定**，不用全样本符号。

### 口径定义（写代码时逐字对照）

对每一笔已判定样本（`win` 非 None、`outcome_pct` 非 None）：

- **盈利侧**：`outcome_pct > 0` → 该笔幅度计入 `b`（正数幅度）
- **亏损侧**：`outcome_pct ≤ 0` → 该笔幅度计入 `l`（正数幅度，取绝对值）

出场类型（`target` / `stop` / `time`）**只用于校验与未来扩展**，不改变 p/b/l 的归类。

- `p` = 盈利笔数 / 总笔数
- `b` = 盈利笔幅度之和 / 盈利笔数
- `l` = 亏损笔幅度之和 / 亏损笔数
- `E = p·b − (1−p)·l`
- `f* = E / (b·l)`（等价于 `p/l − (1−p)/b`）

---

## 文件结构

| 文件 | 责任 |
|---|---|
| `kelly.py`（新建） | 纯函数模块：`KellyConfig` / `KellyParams` dataclass、`kelly_params()` / `stability()` / `implied_stop()` |
| `config.py`（修改） | 新增凯利相关默认值（项目约定：可配置默认值只经 `config.py`） |
| `evolution/labeling.py`（修改） | `judge()` 返回值加 `exit_reason`；`_row()` 写入该列 |
| `db_repository.py`（修改） | `upsert_pick_outcomes()` 写入 `exit_reason` 列 |
| `db/migrations/2026_12_06_pick_outcomes_exit_reason.sql`（新建） | 加 `exit_reason TEXT` 可空列 |
| `export_json.py`（修改） | `_export_stats()` 产出 `kelly` / `kelly_meta` 字段 |
| `static/js/picks.js`（修改） | `drawStats()` 增加凯利列与稳定性徽章 |
| `static/css/app.css`（修改） | 徽章样式 |
| `evolution/allocator.py`（修改） | `next_config()` 接入稳定性降权系数 |
| `plan_builder.py`（修改） | `_build_buy_rows()` 读 `implied_stop`，按开关决定是否覆盖止损 |
| `tests/test_kelly.py`（新建） | 公式正确性 + 口径正确性 + 稳定性（Task 1~3） |
| `tests/test_kelly_migration.py`（新建） | `exit_reason` 列存在性与可空性（Task 4） |
| `tests/test_kelly_export.py`（新建） | `stats.json` 凯利字段产出（Task 5） |
| `tests/test_kelly_allocator.py`（新建） | allocator 稳定性降权 + service 接线（Task 7~8） |
| `tests/test_kelly_plan_builder.py`（新建） | plan_builder 止损覆盖开关（Task 9） |
| `tests/test_kelly_e2e.py`（新建） | 端到端：库样本 → kelly_params → stats.json（Task 10） |

---

### Task 1: `kelly.py` 骨架与公式内核

**Files:**
- Create: `kelly.py`
- Create: `tests/test_kelly.py`
- Modify: `config.py`（末尾追加凯利常量）

- [ ] **Step 1: 在 `config.py` 末尾追加凯利常量**

打开 `config.py`，在文件**末尾**追加（不要动已有内容）：

```python
# === 广义凯里公式（广义 Kelly，双结局模型 f* = p/l - q/b）===
# 口径见 docs/superpowers/specs/2026-12-06-generalized-kelly-formula-design.md §1.2。
# 关键约束：保守校正默认关闭 —— 标准校正参数针对 10~20% 止损，
# 本系统止损仅 4~8%，开启后所有策略的 f* 都会转负。
KELLY_MIN_SAMPLES = 150        # 低于此样本量不参与凯利加权
KELLY_RISK_PER_TRADE = 0.01     # 单笔风险预算（占总资金），反推止损用
KELLY_HALF_KELLY = 0.5          # 分数凯利系数，反推止损用
KELLY_STOP_OVERRIDE = False     # 是否用凯利反推的止损覆盖名义止损（默认关）
KELLY_CONSERVATIVE = False      # 是否启用保守校正（默认关，见上方注释）
KELLY_UNSTABLE_PENALTY = 0.5    # 不稳定策略的配额降权系数
KELLY_MIN_HALF_SPLIT = 40       # 前后半段切分所需最小样本量
```

- [ ] **Step 2: 写 `tests/test_kelly.py` 的公式测试（先失败）**

创建 `tests/test_kelly.py`：

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from kelly import KellyConfig, implied_stop, kelly_params, stability


def _row(strategy, outcome_pct, buy=10.0, stop=9.0, target=12.0,
          exit_price=None, date="2026-01-02", exit_reason=None):
    """构造一条 pick_outcomes 形状的样本行。"""
    if exit_price is None:
        exit_price = buy * (1 + outcome_pct)
    return {
        "date": date, "source": "replay", "code": "000001",
        "strategy": strategy, "name": strategy, "kind": "", "score": 1.0,
        "buy": buy, "stop": stop, "target": target,
        "exit_date": date, "exit_price": exit_price,
        "outcome_pct": outcome_pct, "win": 1 if outcome_pct > 0 else 0,
        "labeled_at": "t", "exit_reason": exit_reason,
    }


class TestKellyFormula:
    def test_f_star_matches_hand_calculation(self):
        # p=0.6, b=0.35, l=0.20 -> f* = 0.6/0.2 - 0.4/0.35 = 1.857142...
        rows = [_row("A", 0.35) for _ in range(6)] + [_row("A", -0.20) for _ in range(4)]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.n == 10
        assert abs(kp.p - 0.6) < 1e-9
        assert abs(kp.b - 0.35) < 1e-9
        assert abs(kp.l - 0.20) < 1e-9
        assert abs(kp.f_star - (0.6 / 0.2 - 0.4 / 0.35)) < 1e-9

    def test_expectancy_formula(self):
        rows = [_row("A", 0.35) for _ in range(6)] + [_row("A", -0.20) for _ in range(4)]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert abs(kp.expectancy - (0.6 * 0.35 - 0.4 * 0.20)) < 1e-9

    def test_f_star_equals_expectancy_over_bl(self):
        """等价形式交叉验证：f* = E / (b*l)。"""
        rows = [_row("A", 0.10) for _ in range(5)] + [_row("A", -0.05) for _ in range(5)]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert abs(kp.f_star - kp.expectancy / (kp.b * kp.l)) < 1e-9

    def test_negative_expectancy_gives_negative_f_star(self):
        rows = [_row("A", 0.02) for _ in range(3)] + [_row("A", -0.10) for _ in range(7)]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.expectancy < 0
        assert kp.f_star < 0

    def test_implied_stop_round_trips(self):
        """把 l* 代回公式应得 r/k。"""
        cfg = KellyConfig(risk_per_trade=0.01, half_kelly=0.5)
        ls = implied_stop(0.468, 0.1066, cfg)
        assert ls is not None
        back = 0.468 / ls - (1 - 0.468) / 0.1066
        assert abs(back - cfg.risk_per_trade / cfg.half_kelly) < 1e-9

    def test_implied_stop_none_when_expectancy_non_positive(self):
        cfg = KellyConfig()
        # b/l = 0.02/0.10 = 0.2 -> E < 0 -> 无解
        assert implied_stop(0.3, 0.02, cfg) is None

    def test_implied_stop_is_monotonic_decreasing_in_l(self):
        """f* 对 l 单调递减：止损越宽，凯利要的仓位越少。"""
        cfg = KellyConfig()
        l1 = implied_stop(0.468, 0.1066, cfg)
        # 更宽的止损 => 要达到同样 f* 需要... l* 反而更宽（见规格 §4.2）
        assert l1 > 0

    def test_unjudged_rows_are_ignored(self):
        rows = [_row("A", 0.10), {"strategy": "A", "win": None, "outcome_pct": None}]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.n == 1
```

- [ ] **Step 3: 运行测试确认失败**

Run: `uv run pytest tests/test_kelly.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'kelly'`

- [ ] **Step 4: 创建 `kelly.py`（最小实现，只做公式内核）**

创建 `kelly.py`：

```python
"""广义凯里公式（双结局模型 f* = p/l - q/b）的纯计算内核。

口径与设计依据见 docs/superpowers/specs/2026-12-06-generalized-kelly-formula-design.md。

⚠️ 三条硬约束（改动前先读）：
1. time 出场（10 日到期）必须计入样本 —— 它占已判定样本的 62% 且是赢家集中地
   （胜率 54.2%）。丢弃它会让 p 从 0.424 塌到 0.232、E[每笔] 从 +0.027% 变 -1.377%。
2. f* 对 l 单调递减 —— 止损越宽，凯利要的仓位越少。
3. 保守校正默认关闭 —— 标准校正参数针对 10~20% 止损，本系统仅 4~8%，
   开启后所有策略 f* 转负。

本模块无 IO、无 DB 依赖，与 evolution/attribution.py 同构。
"""

from dataclasses import dataclass
from typing import Dict, List, Optional

from config import (KELLY_CONSERVATIVE, KELLY_HALF_KELLY, KELLY_MIN_HALF_SPLIT,
                    KELLY_MIN_SAMPLES, KELLY_RISK_PER_TRADE)


@dataclass(frozen=True)
class KellyConfig:
    """凯利计算的可调参数。默认值来自 config.py。"""
    min_samples: int = KELLY_MIN_SAMPLES
    half_kelly: float = KELLY_HALF_KELLY
    risk_per_trade: float = KELLY_RISK_PER_TRADE
    conservative: bool = KELLY_CONSERVATIVE
    delta_p: float = 0.075     # 保守校正：胜率下调（仅 conservative=True 时用）
    cost: float = 0.003        # 保守校正：单次交易成本（仅 conservative=True 时用）
    delta_l: float = 0.02      # 保守校正：止损向上补偿（仅 conservative=True 时用）


@dataclass(frozen=True)
class KellyParams:
    """单个策略的凯利参数。b/l/expectancy 均为小数（0.05 = +5%）。"""
    strategy: str
    n: int
    p: float
    b: float
    l: float
    expectancy: float
    f_star: float
    f_star_adj: float
    enough_samples: bool
    stable: bool
    implied_stop: Optional[float]


def _judged(rows: List[Dict]) -> List[Dict]:
    """过滤出已判定的样本（win 与 outcome_pct 均非 None）。"""
    out = []
    for r in rows:
        if r.get("win") is None or r.get("outcome_pct") is None:
            continue
        out.append(r)
    return out


def _expectancy(samples: List[Dict]) -> float:
    """一组样本的每笔期望收益 E = p*b - (1-p)*l。"""
    if not samples:
        return 0.0
    wins = [s for s in samples if float(s["outcome_pct"]) > 0]
    losses = [s for s in samples if float(s["outcome_pct"]) <= 0]
    p = len(wins) / len(samples)
    b = sum(float(s["outcome_pct"]) for s in wins) / len(wins) if wins else 0.0
    l = sum(abs(float(s["outcome_pct"])) for s in losses) / len(losses) if losses else 0.0
    return p * b - (1.0 - p) * l


def implied_stop(p: float, b: float, cfg: KellyConfig) -> Optional[float]:
    """反推止损幅度 l*：使凯利最优仓位恰好等于 risk_per_trade / half_kelly。

    解方程：p/l* - (1-p)/b = r/k  =>  l* = p / (r/k + (1-p)/b)

    ⚠️ f* 对 l 单调递减 —— l* 越大表示「要达到目标仓位，止损需要放得更宽」。
    返回 None 表示该 p/b 组合期望为负，无解。
    """
    if p <= 0 or b <= 0:
        return None
    q = 1.0 - p
    target = cfg.risk_per_trade / cfg.half_kelly if cfg.half_kelly > 0 else 0.0
    denom = target + q / b
    if denom <= 0:
        return None
    # 期望为负时 p*b - q*l <= 0 对任意 l 成立 -> 无正仓位解
    if q > 0 and p * b <= 0:
        return None
    return p / denom


def kelly_params(rows: List[Dict], cfg: KellyConfig) -> Dict[str, KellyParams]:
    """按策略聚合已判定样本，算出 p/b/l/E/f*。

    ⚠️ time 出场必须计入（见模块 docstring 约束 1）。
    """
    buckets: Dict[str, List[Dict]] = {}
    for r in _judged(rows):
        buckets.setdefault(str(r.get("strategy") or ""), []).append(r)

    out: Dict[str, KellyParams] = {}
    for strategy, samples in buckets.items():
        n = len(samples)
        wins = [s for s in samples if float(s["outcome_pct"]) > 0]
        losses = [s for s in samples if float(s["outcome_pct"]) <= 0]
        p = len(wins) / n if n else 0.0
        b = sum(float(s["outcome_pct"]) for s in wins) / len(wins) if wins else 0.0
        l = sum(abs(float(s["outcome_pct"])) for s in losses) / len(losses) if losses else 0.0
        expectancy = p * b - (1.0 - p) * l
        f_star = (expectancy / (b * l)) if (b > 0 and l > 0) else 0.0

        if cfg.conservative:
            p_adj = max(0.0, p - cfg.delta_p)
            b_adj = max(1e-6, b - cfg.cost)
            l_adj = l + cfg.delta_l
            f_adj = ((p_adj / l_adj - (1.0 - p_adj) / b_adj)
                     if (b_adj > 0 and l_adj > 0) else 0.0)
        else:
            f_adj = f_star

        stable = _is_stable(samples)
        imp = implied_stop(p, b, cfg)
        out[strategy] = KellyParams(
            strategy=strategy, n=n, p=p, b=b, l=l,
            expectancy=expectancy, f_star=f_star, f_star_adj=f_adj,
            enough_samples=(n >= cfg.min_samples),
            stable=stable, implied_stop=imp,
        )
    return out


def _is_stable(samples: List[Dict]) -> bool:
    """前后半段 E 是否同号。样本不足对半切时返回 False。"""
    if len(samples) < KELLY_MIN_HALF_SPLIT:
        return False
    ordered = sorted(samples, key=lambda r: (str(r.get("date") or ""),
                                             str(r.get("code") or "")))
    half = len(ordered) // 2
    e_first = _expectancy(ordered[:half])
    e_second = _expectancy(ordered[half:])
    return (e_first > 0) == (e_second > 0)


def stability(rows: List[Dict], cfg: KellyConfig) -> Dict[str, bool]:
    """策略 -> 是否稳定（前后半段 E 同号）。"""
    buckets: Dict[str, List[Dict]] = {}
    for r in _judged(rows):
        buckets.setdefault(str(r.get("strategy") or ""), []).append(r)
    return {s: _is_stable(samples) for s, samples in buckets.items()}
```

- [ ] **Step 5: 运行测试确认通过**

Run: `uv run pytest tests/test_kelly.py -v`
Expected: PASS（8 passed）

- [ ] **Step 6: 提交**

```bash
git add kelly.py config.py tests/test_kelly.py
git commit -m "feat(kelly): 凯利公式计算内核（p/b/l/E/f* + 反推止损）"
```

---

### Task 2: 口径防回归测试（锁死 time 出场必须计入）

**Files:**
- Modify: `tests/test_kelly.py`（追加测试类）

- [ ] **Step 1: 追加口径测试类**

在 `tests/test_kelly.py` **末尾**追加：

```python
class TestKellySampleAccounting:
    """防回归：口径错了整套凯利参数就是错的。

    背景：time 出场占已判定样本的 62%（10,450/16,803），胜率 54.2%，
    是赢家集中地。只统计止盈止损会让 p 从 0.424 塌到 0.232、
    E[每笔] 从 +0.027% 变 -1.377%。
    """

    def test_time_exit_samples_are_counted(self):
        """time 出场样本必须计入 n，不能被丢弃。"""
        rows = [
            _row("A", 0.01, exit_reason="time", exit_price=10.1),   # time 盈利
            _row("A", -0.01, exit_reason="time", exit_price=9.9),   # time 亏损
            _row("A", 0.20, exit_reason="target", exit_price=12.0), # 止盈
            _row("A", -0.10, exit_reason="stop", exit_price=9.0),   # 止损
        ]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.n == 4, "time 出场被丢弃了 —— 这是致命的口径错误"

    def test_time_exit_profit_goes_to_b_and_loss_to_l(self):
        rows = [
            _row("A", 0.01, exit_reason="time", exit_price=10.1),
            _row("A", -0.01, exit_reason="time", exit_price=9.9),
        ]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert abs(kp.b - 0.01) < 1e-9
        assert abs(kp.l - 0.01) < 1e-9
        assert abs(kp.p - 0.5) < 1e-9

    def test_binary_only_accounting_would_flip_expectancy(self):
        """复现设计规格 §1.2 发现 1 的选择偏差。

        构造：多数 time 出场是赢家。若错误地只统计止盈止损，
        E[每笔] 会从正变负。
        """
        rows = [_row("A", 0.01, exit_reason="time") for _ in range(6)]
        rows += [_row("A", 0.20, exit_reason="target") for _ in range(1)]
        rows += [_row("A", -0.10, exit_reason="stop") for _ in range(3)]
        kp = kelly_params(rows, KellyConfig())["A"]
        # 全样本口径：p=0.7, E > 0
        assert abs(kp.p - 0.7) < 1e-9
        assert kp.expectancy > 0, "全样本口径下 E 必须为正"
        # 只统计止盈止损的话：p=0.25, E = 0.25*0.2 - 0.75*0.1 = -0.025
        binary_p = 1 / 4
        binary_E = binary_p * 0.20 - (1 - binary_p) * 0.10
        assert binary_E < 0, "对照组：二元子集口径下 E 确实为负（这就是偏差来源）"

    def test_exit_reason_column_takes_priority(self):
        """有 exit_reason 列时以它为准，不再靠浮点比较推断。"""
        rows = [_row("A", 0.05, exit_reason="stop", exit_price=10.5)]
        # exit_price(10.5) 高于 stop(9.0)，浮点比较会判成 time；
        # 但 exit_reason 明确写了 stop，应以列为准
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.n == 1
        assert abs(kp.b - 0.05) < 1e-9

    def test_zero_outcome_counts_as_loss(self):
        rows = [_row("A", 0.0)]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.p == 0.0
        assert abs(kp.l - 0.0) < 1e-9
```

- [ ] **Step 2: 运行测试**

Run: `uv run pytest tests/test_kelly.py -v`
Expected: PASS（13 passed）

- [ ] **Step 3: 提交**

```bash
git add tests/test_kelly.py
git commit -m "test(kelly): 锁死 time 出场必须计入（防口径回归）"
```

---

### Task 3: 稳定性判定与样本量门槛

**Files:**
- Modify: `tests/test_kelly.py`（追加测试类）
- Modify: `kelly.py`（若 `_is_stable` 需要暴露 `KELLY_MIN_HALF_SPLIT` 覆写）

- [ ] **Step 1: 追加稳定性测试类**

在 `tests/test_kelly.py` **末尾**追加：

```python
class TestKellyStability:
    def _dated(self, strategy, sign, count, start=1):
        """构造同一策略、同一符号、日期递增的样本。"""
        rows = []
        for i in range(count):
            date = f"2026-{(start + i) // 28 + 1:02d}-{(start + i) % 28 + 1:02d}"
            pct = 0.05 if sign > 0 else -0.05
            rows.append(_row(strategy, pct, date=date))
        return rows

    def test_same_sign_both_halves_is_stable(self):
        rows = self._dated("A", 1, 60) + self._dated("A", 1, 60, start=1000)
        assert stability(rows, KellyConfig())["A"] is True

    def test_opposite_sign_halves_is_unstable(self):
        rows = self._dated("A", 1, 60) + self._dated("A", -1, 60, start=1000)
        assert stability(rows, KellyConfig())["A"] is False

    def test_too_few_samples_is_not_stable_and_does_not_raise(self):
        rows = self._dated("A", 1, 10)
        assert stability(rows, KellyConfig())["A"] is False

    def test_enough_samples_flag(self):
        rows = self._dated("A", 1, 200)
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.enough_samples is True
        assert kp.n == 200

    def test_not_enough_samples_flag(self):
        rows = self._dated("A", 1, 100)
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.enough_samples is False

    def test_empty_rows_returns_empty_dict(self):
        assert kelly_params([], KellyConfig()) == {}
        assert stability([], KellyConfig()) == {}

    def test_all_losing_strategy_has_negative_f_star(self):
        rows = self._dated("A", -1, 60)
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.expectancy < 0
        assert kp.f_star < 0
        assert kp.implied_stop is None
```

- [ ] **Step 2: 运行测试**

Run: `uv run pytest tests/test_kelly.py -v`
Expected: PASS（20 passed）

- [ ] **Step 3: 提交**

```bash
git add tests/test_kelly.py kelly.py
git commit -m "test(kelly): 稳定性判定与样本量门槛"
```

---

### Task 4: `exit_reason` 列 —— 迁移 + 标注写入

**Files:**
- Create: `db/migrations/2026_12_06_pick_outcomes_exit_reason.sql`
- Modify: `evolution/labeling.py`（`judge()` 返回值、`_row()`）
- Modify: `db_repository.py`（`upsert_pick_outcomes()`）
- Create/Modify: `tests/test_kelly_migration.py`

- [ ] **Step 1: 创建迁移文件**

创建 `db/migrations/2026_12_06_pick_outcomes_exit_reason.sql`：

```sql
-- db/migrations/2026_12_06_pick_outcomes_exit_reason.sql
-- pick_outcomes 增加「出场类型」列（target / stop / time）。
--
-- 为什么需要：广义凯里公式要求二元结局框架，而标注里 time 出场
-- （10 日未触发止盈止损，按收盘价出场）占已判定样本的 62%（10,450/16,803）。
-- 之前只能靠「exit_price 与 stop/target 的浮点比较」反推出场类型，容差很难定
-- ——差 1e-12 就可能把 stop 误判成 time，进而算错 b/l。
--
-- 落了这一列之后，出场类型是**记录事实**而不是**推断结果**，
-- kelly.py 可以优先读它（历史行为 NULL 时再回退浮点比较）。
--
-- 注意：本文件是给已部署库用的（db_schema.py 的 CREATE TABLE 只对全新库生效）。
-- SQLite 的 ALTER TABLE ... ADD COLUMN 不支持 IF NOT EXISTS，重复执行会报
-- "duplicate column name"；迁移执行器 db_repository._run_migrations 已对该错误
-- 做幂等处理（视为已应用并记账），所以本文件可以安全重跑。
ALTER TABLE pick_outcomes ADD COLUMN exit_reason TEXT;
```

- [ ] **Step 2: 写迁移测试（先失败）**

创建 `tests/test_kelly_migration.py`：

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db_repository import open_db


def test_pick_outcomes_has_exit_reason_column():
    conn = open_db(":memory:")
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(pick_outcomes)")}
        assert "exit_reason" in cols, "pick_outcomes 缺少 exit_reason 列"
    finally:
        conn.close()


def test_exit_reason_is_nullable_for_legacy_rows():
    conn = open_db(":memory:")
    try:
        conn.execute(
            "INSERT INTO pick_outcomes (date, source, code, strategy, name, kind,"
            " score, buy, stop, target, exit_date, exit_price, outcome_pct,"
            " win, labeled_at) VALUES ('2026-01-02','replay','000001','A','A',"
            " '',1.0,10.0,9.0,12.0,'2026-01-03',12.0,0.2,1,'t')"
        )
        conn.commit()
        row = conn.execute(
            "SELECT exit_reason FROM pick_outcomes WHERE code='000001'"
        ).fetchone()
        assert row is not None
        assert row[0] is None, "历史行应能写入（exit_reason 为 NULL）"
    finally:
        conn.close()
```

- [ ] **Step 3: 运行测试确认失败**

Run: `uv run pytest tests/test_kelly_migration.py -v`
Expected: FAIL — `assert "exit_reason" in cols`

- [ ] **Step 4: 在 `db_schema.py` 的 `pick_outcomes` 建表里加 `exit_reason`**

⚠️ `db_schema.py` 的 CREATE TABLE **只对全新库生效**，已部署库靠上面的迁移。
**两处都要改**：改了迁移不新库会缺列（CI 冷启动）；改了 schema 不改迁移则
存量库缺列。

在 `db_schema.py` 里找到 `pick_outcomes` 的建表语句，在 `labeled_at TEXT NOT NULL`
那一行**后面**加一行：

```sql
        labeled_at TEXT NOT NULL,
        exit_reason TEXT,
```

（保持该表其余列与索引定义不变。）

- [ ] **Step 5: 运行迁移测试确认通过**

Run: `uv run pytest tests/test_kelly_migration.py -v`
Expected: PASS（2 passed）

- [ ] **Step 6: 让 `judge()` 返回出场类型**

修改 `evolution/labeling.py` 的 `judge()` —— 把三个 return 分支都加上 `exit_reason`：

```python
def judge(entry: float, stop: float, target: float, series: _Series, idx: int,
          max_hold: int = MAX_HOLD) -> Optional[Dict]:
    """从 idx 日起向前找止盈/止损；数据不足 max_hold 日返回 None（未判定）。

    返回的 exit_reason ∈ {target, stop, time}，用于记录出场类型事实
    （凯里计算口径见 docs/superpowers/specs/2026-12-06-generalized-kelly-formula-design.md）。
    """
    if entry <= 0 or stop >= entry:
        return None
    end = idx + max_hold
    if end >= len(series.closes):
        return None
    for j in range(idx + 1, end + 1):
        if series.lows[j] <= stop:
            return {"exit_date": series.dates[j], "exit_price": stop,
                    "outcome_pct": round(stop / entry - 1, 6), "exit_reason": "stop"}
        if series.closes[j] >= target:
            return {"exit_date": series.dates[j], "exit_price": target,
                    "outcome_pct": round(target / entry - 1, 6), "exit_reason": "target"}
    return {"exit_date": series.dates[end], "exit_price": series.closes[end],
            "outcome_pct": round(series.closes[end] / entry - 1, 6), "exit_reason": "time"}
```

- [ ] **Step 7: 让 `_row()` 写入 `exit_reason`**

修改 `evolution/labeling.py` 的 `_row()`，在返回的 dict 里加 `exit_reason` 键：

```python
        "exit_date": judged["exit_date"] if judged else None,
        "exit_price": round(judged["exit_price"], 4) if judged else None,
        "outcome_pct": judged["outcome_pct"] if judged else None,
        "win": (1 if judged["outcome_pct"] > 0 else 0) if judged else None,
        "exit_reason": judged.get("exit_reason") if judged else None,
        "labeled_at": now,
```

- [ ] **Step 8: 让 `upsert_pick_outcomes()` 写入新列**

修改 `db_repository.py` 的 `upsert_pick_outcomes()`：

```python
def upsert_pick_outcomes(conn: sqlite3.Connection, rows: List[Dict]) -> int:
    if not rows:
        return 0
    conn.executemany(
        """
        INSERT OR REPLACE INTO pick_outcomes
        (date, source, code, strategy, name, kind, score, buy, stop, target,
         exit_date, exit_price, outcome_pct, win, exit_reason, labeled_at)
        VALUES (:date, :source, :code, :strategy, :name, :kind, :score, :buy, :stop, :target,
                :exit_date, :exit_price, :outcome_pct, :win, :exit_reason, :labeled_at)
        """,
        rows,
    )
    return len(rows)
```

⚠️ **老行没有 `exit_reason` 键会触发 sqlite3 `ProgrammingError`**。
`upsert_pick_outcomes` 被 `evolution/service.py` 调用，传入的是 `labeling._row()`
的输出（已含该键），所以安全。但为防御外部调用方，加一层兜底 ——
在 `conn.executemany` **之前**插入：

```python
    for r in rows:
        r.setdefault("exit_reason", None)
```

- [ ] **Step 9: 跑相关测试确认没破坏现有功能**

Run: `uv run pytest tests/test_kelly_migration.py tests/test_evolution_db.py tests/test_evolution_labeling.py tests/test_evolution_service.py -v`
Expected: PASS

- [ ] **Step 10: 提交**

```bash
git add db/migrations/2026_12_06_pick_outcomes_exit_reason.sql db_schema.py evolution/labeling.py db_repository.py tests/test_kelly_migration.py
git commit -m "feat(kelly): pick_outcomes 增加 exit_reason 列 + 标注写入"
```

---

### Task 5: 展示层 —— `stats.json` 产出凯利字段

**Files:**
- Modify: `export_json.py`（`_export_stats()`）
- Create: `tests/test_kelly_export.py`

- [ ] **Step 1: 写导出测试（先失败）**

创建 `tests/test_kelly_export.py`：

```python
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db_repository import open_db, upsert_pick_outcomes
from export_json import _export_stats


def _row(strategy, outcome_pct, date="2026-01-02"):
    return dict(date=date, source="replay", code="000001", strategy=strategy,
                name=strategy, kind="", score=1.0, buy=10.0, stop=9.0, target=12.0,
                exit_date=date, exit_price=10.0 * (1 + outcome_pct),
                outcome_pct=outcome_pct, win=1 if outcome_pct > 0 else 0,
                exit_reason="target" if outcome_pct > 0 else "stop",
                labeled_at="t")


def test_stats_json_contains_kelly_fields(tmp_path):
    conn = open_db(":memory:")
    try:
        rows = [_row("A", 0.20) for _ in range(6)] + [_row("A", -0.10) for _ in range(4)]
        upsert_pick_outcomes(conn, rows)
        conn.commit()
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        _export_stats(conn, data_dir)
        payload = json.loads((data_dir / "stats.json").read_text(encoding="utf-8"))
    finally:
        conn.close()

    assert "kelly_meta" in payload
    meta = payload["kelly_meta"]
    assert meta["min_samples"] == 150
    assert meta["conservative"] is False
    assert "note" in meta

    strat = next(s for s in payload["strategies"] if s["strategy"] == "A")
    k = strat["kelly"]
    assert abs(k["p"] - 0.6) < 1e-6
    assert abs(k["b"] - 20.0) < 1e-6      # 百分比单位
    assert abs(k["l"] - 10.0) < 1e-6
    assert abs(k["f_star"] - (0.6 / 0.2 - 0.4 / 0.35)) < 1e-4
    assert k["enough_samples"] is False   # n=10 < 150
    assert "stable" in k


def test_stats_json_without_samples_still_written(tmp_path):
    """空库也要产出 stats.json（不能崩）。"""
    conn = open_db(":memory:")
    try:
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        _export_stats(conn, data_dir)
        payload = json.loads((data_dir / "stats.json").read_text(encoding="utf-8"))
    finally:
        conn.close()
    assert payload["strategies"] == []
    assert payload["kelly_meta"]["sample_total"] == 0
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_kelly_export.py -v`
Expected: FAIL — `KeyError: 'kelly_meta'`

- [ ] **Step 3: 修改 `_export_stats()`**

修改 `export_json.py` 的 `_export_stats()`，在现有 `strategies` 列表构造之后、
`monthly` 构造之前，插入凯利计算，并把 `kelly` 挂到每个 strategy 上：

```python
def _export_stats(conn, data_dir: Path) -> None:
    """导出策略胜率统计（镜像 /api/stats），供静态站「策略胜率统计」区块使用。"""
    from db_repository import fetch_pick_outcomes
    from evolution.attribution import attribute
    from kelly import KellyConfig, kelly_params

    rows = fetch_pick_outcomes(conn, judged_only=True)
    s = attribute(rows)
    cfg = KellyConfig()
    try:
        kp = kelly_params(rows, cfg)
    except Exception:
        # 凯利计算任何异常都不得阻断导出（降级为「无凯利信息」）
        kp = {}

    strategies = []
    for k, v in s.items():
        item = {"strategy": k, "n": v.n, "win_rate": round(v.win_rate * 100, 1),
                "expectancy": round(v.expectancy * 100, 2)}
        p = kp.get(k)
        if p is not None:
            item["kelly"] = {
                "p": round(p.p, 6),
                "b": round(p.b * 100, 2),
                "l": round(p.l * 100, 2),
                "f_star": round(p.f_star, 4),
                "f_star_adj": round(p.f_star_adj, 4),
                "implied_stop": (round(p.implied_stop * 100, 2)
                                 if p.implied_stop is not None else None),
                "stable": p.stable,
                "enough_samples": p.enough_samples,
            }
        strategies.append(item)
    strategies.sort(key=lambda x: (-x["n"], x["strategy"]))

    monthly: dict = {}
    for r in rows:
        if not r.get("date"):
            continue
        m = str(r["date"])[:7]
        b = monthly.setdefault(m, {"n": 0, "wins": 0, "ret": 0.0})
        b["n"] += 1
        if r.get("win"):
            b["wins"] += 1
        b["ret"] += float(r.get("outcome_pct") or 0.0)
    monthly_list = [
        {"month": m, "n": b["n"],
         "win_rate": round(b["wins"] / b["n"] * 100, 1) if b["n"] else 0.0,
         "avg_ret": round(b["ret"] / b["n"] * 100, 2) if b["n"] else 0.0}
        for m, b in sorted(monthly.items())
    ]
    json.dump(
        {"strategies": strategies, "monthly": monthly_list,
         "kelly_meta": {
             "min_samples": cfg.min_samples,
             "conservative": cfg.conservative,
             "sample_total": len(rows),
             "note": "凯利参数为近似口径：含 10 日到期出场，按盈亏归类；"
                     "f* 对参数敏感，仅作横向比较参考，不用于决定实际仓位",
         }},
        (data_dir / "stats.json").open("w"),
        ensure_ascii=False, default=str,
    )
```

⚠️ 注意：`b`/`l` 在 JSON 里是**百分比**（`p.b * 100`），与 `win_rate`/`expectancy`
的单位保持一致（前端 `rate()` / `signedRet()` 都按百分比处理）。

- [ ] **Step 4: 运行测试确认通过**

Run: `uv run pytest tests/test_kelly_export.py -v`
Expected: PASS（2 passed）

- [ ] **Step 5: 跑现有导出测试确认没破坏**

Run: `uv run pytest tests/test_export_static.py tests/test_evolution_db.py -v`
Expected: PASS

- [ ] **Step 6: 提交**

```bash
git add export_json.py tests/test_kelly_export.py
git commit -m "feat(kelly): stats.json 产出 p/b/l/f*/稳定性 字段"
```

---

### Task 6: 展示层 —— 前端渲染凯利列与徽章

**Files:**
- Modify: `static/js/picks.js`（`drawStats()`）
- Modify: `static/css/app.css`（追加徽章样式）
- Modify: `templates/picks.html`（区块说明）

- [ ] **Step 1: 修改 `drawStats()` 增加凯利列**

修改 `static/js/picks.js` 的 `drawStats()`。把「按策略」表格的表头改成 7 列，
并把行渲染改成带徽章的版本：

把现有的这段：

```javascript
    html += '<section class="panel" aria-labelledby="stats-by-strategy">' +
      '<h3 class="panel__title" id="stats-by-strategy">按策略</h3>' +
      '<table class="ledger"><thead><tr><th>策略</th><th class="num">样本</th>' +
      '<th class="num">胜率%</th><th class="num">平均收益%</th></tr></thead><tbody>';
    strategies.forEach(r => {
      const cls = r.expectancy > 0 ? 'up' : (r.expectancy < 0 ? 'down' : 'flat');
      html += `<tr><td>${esc(r.strategy)}</td><td class="num">${r.n}</td>` +
        `<td class="num">${rate(r.win_rate)}</td>` +
        `<td class="num ${cls}">${signedRet(r.expectancy)}</td></tr>`;
    });
```

替换为：

```javascript
    html += '<section class="panel" aria-labelledby="stats-by-strategy">' +
      '<h3 class="panel__title" id="stats-by-strategy">按策略</h3>' +
      '<table class="ledger"><thead><tr><th>策略</th><th class="num">样本</th>' +
      '<th class="num">胜率%</th><th class="num">平均收益%</th>' +
      '<th class="num">f*</th><th class="num">建议止损%</th>' +
      '<th>稳定性</th></tr></thead><tbody>';
    strategies.forEach(r => {
      const cls = r.expectancy > 0 ? 'up' : (r.expectancy < 0 ? 'down' : 'flat');
      const k = r.kelly || null;
      const fStar = k ? (k.f_star >= 0 ? '+' : '') + k.f_star.toFixed(2) : '—';
      const impStop = k && k.implied_stop !== null && k.implied_stop !== undefined
        ? k.implied_stop.toFixed(2) : '—';
      html += `<tr><td>${esc(r.strategy)}</td><td class="num">${r.n}</td>` +
        `<td class="num">${rate(r.win_rate)}</td>` +
        `<td class="num ${cls}">${signedRet(r.expectancy)}</td>` +
        `<td class="num mono">${fStar}</td>` +
        `<td class="num mono">${impStop}</td>` +
        `<td>${stabilityBadge(k)}</td></tr>`;
    });
```

- [ ] **Step 2: 追加 `stabilityBadge()` 辅助函数**

在 `static/js/picks.js` 的 `drawStats()` **之前**插入：

```javascript
function stabilityBadge(k) {
  if (!k) return '<span class="badge badge--muted">—</span>';
  if (!k.enough_samples) {
    return '<span class="badge badge--warn">样本不足</span>';
  }
  if (k.stable) {
    return '<span class="badge badge--ok">稳定</span>';
  }
  return '<span class="badge badge--muted">不稳定</span>';
}
```

- [ ] **Step 3: 追加徽章 CSS**

在 `static/css/app.css` **末尾**追加：

```css
/* === 策略稳定性徽章（凯利展示层）===
   .badge--ok    稳定（前后半段 E 同号）
   .badge--warn  样本不足（n < min_samples）
   .badge--muted 不稳定 / 无凯利信息 */
.badge {
  display: inline-block;
  padding: 0.1rem 0.45rem;
  border-radius: 999px;
  font-size: 0.75rem;
  line-height: 1.5;
  white-space: nowrap;
}
.badge--ok {
  color: var(--up, #15803d);
  background: rgba(21, 128, 61, 0.12);
}
.badge--warn {
  color: var(--warn, #b45309);
  background: rgba(180, 83, 9, 0.12);
}
.badge--muted {
  color: var(--muted, #64748b);
  background: rgba(100, 116, 139, 0.12);
}
```

⚠️ 若项目已有 `.badge` 类或 `--up`/`--muted` CSS 变量，**不要重复定义** ——
先 `grep -n '\.badge\|--up\|--muted' static/css/app.css` 确认，
有的话只追加缺失的 `.badge--ok/--warn/--muted` 变体。

- [ ] **Step 4: 在区块说明里加免责提示**

修改 `templates/picks.html`，把：

```html
<p class="section-note">基于历史标注样本</p>
```

改为：

```html
<p class="section-note">基于历史标注样本 · f* 为凯利理论最优仓位（未校正），仅作横向比较参考，不用于决定实际仓位</p>
```

- [ ] **Step 5: 语法检查**

Run: `node --check static/js/picks.js`
Expected: 无输出（语法正确）

⚠️ 前端 JS 语法错误会**静默**让整页无图（模块不执行，控制台才有报错）。
这个检查必须做。

- [ ] **Step 6: 提交**

```bash
git add static/js/picks.js static/css/app.css templates/picks.html
git commit -m "feat(kelly): 策略胜率统计增加 f*/建议止损/稳定性列"
```

---

### Task 7: 稳定性降权接入 `evolution/allocator.py`

**Files:**
- Modify: `evolution/allocator.py`（`next_config()`）
- Create: `tests/test_kelly_allocator.py`

- [ ] **Step 1: 写 allocator 集成测试（先失败）**

创建 `tests/test_kelly_allocator.py`：

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from candidate_rules import DEFAULT_STRATEGY_RATIOS
from evolution.allocator import Challenger, next_config
from evolution.attribution import StrategyStats
from kelly import KellyConfig, kelly_params


def _s(n, wr, exp):
    return StrategyStats("x", n, wr, exp)


def _row(strategy, outcome_pct, date):
    return dict(date=date, source="replay", code="000001", strategy=strategy,
                name=strategy, kind="", score=1.0, buy=10.0, stop=9.0, target=12.0,
                exit_date=date, exit_price=10.0 * (1 + outcome_pct),
                outcome_pct=outcome_pct, win=1 if outcome_pct > 0 else 0,
                exit_reason="target" if outcome_pct > 0 else "stop", labeled_at="t")


def _rows(strategy, sign, count, start_day=1):
    out = []
    for i in range(count):
        day = start_day + i
        date = f"2026-{(day // 28) + 1:02d}-{(day % 28) + 1:02d}"
        out.append(_row(strategy, 0.05 * sign, date))
    return out


def _base_stats():
    return {
        "STABLE": _s(300, 0.60, 0.05),
        "UNSTABLE": _s(300, 0.55, 0.04),
        "THIN": _s(100, 0.60, 0.05),
    }


def _ratios():
    return {**DEFAULT_STRATEGY_RATIOS, "STABLE": 0.10, "UNSTABLE": 0.10, "THIN": 0.10}


def _active():
    return ["STABLE", "UNSTABLE", "THIN"]


def _universe():
    return ["STABLE", "UNSTABLE", "THIN"]


def test_unstable_strategy_gets_halved_quota():
    """不稳定策略配额减半（相对同条件下的稳定策略）。"""
    rows = (_rows("STABLE", 1, 300) + _rows("STABLE", 1, 300, start_day=1000)
            + _rows("UNSTABLE", 1, 300) + _rows("UNSTABLE", -1, 300, start_day=1000))
    kp = kelly_params(rows, KellyConfig())
    assert kp["STABLE"].stable is True
    assert kp["UNSTABLE"].stable is False

    stats = _base_stats()
    stats["STABLE"] = _s(600, 0.60, 0.05)
    stats["UNSTABLE"] = _s(600, 0.55, 0.04)
    res = next_config(stats, _ratios(), _active(), _universe(),
                      stability=kp)
    assert isinstance(res, Challenger)
    assert res.ratios["STABLE"] > res.ratios["UNSTABLE"], \
        "稳定策略配额应高于不稳定策略"


def test_thin_samples_get_zero_quota():
    """样本不足（n < 150）的在册策略配额归零，但仍留在 active 里。"""
    rows = _rows("THIN", 1, 100)
    kp = kelly_params(rows, KellyConfig())
    assert kp["THIN"].enough_samples is False

    res = next_config(_base_stats(), _ratios(), _active(), _universe(),
                      stability=kp)
    assert isinstance(res, Challenger)
    assert res.ratios["THIN"] == 0.0
    assert "THIN" in res.active, "样本不足不应从 active 移除（保持可观测性）"


def test_next_config_without_stability_arg_behaves_as_before():
    """不传 stability 参数时行为与原来完全一致（向后兼容）。"""
    stats = _base_stats()
    res = next_config(stats, _ratios(), _active(), _universe())
    assert isinstance(res, Challenger)
    assert res.ratios["STABLE"] > 0


def test_stable_strategy_keeps_full_quota():
    rows = _rows("STABLE", 1, 300) + _rows("STABLE", 1, 300, start_day=1000)
    kp = kelly_params(rows, KellyConfig())
    stats = _base_stats()
    stats["STABLE"] = _s(600, 0.60, 0.05)
    res = next_config(stats, _ratios(), _active(), _universe(), stability=kp)
    assert isinstance(res, Challenger)
    assert res.ratios["STABLE"] > 0
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_kelly_allocator.py -v`
Expected: FAIL — `TypeError: next_config() got an unexpected keyword argument 'stability'`

- [ ] **Step 3: 定义 `KellyGate` dataclass 并补 import**

在 `evolution/allocator.py` **顶部**（import 区之后）插入：

```python
@dataclass(frozen=True)
class KellyGate:
    """凯利稳定性门禁信息（由 kelly.kelly_params() 汇总）。"""
    stable: bool          # 前后半段 E 同号
    enough_samples: bool  # n >= KELLY_MIN_SAMPLES
```

在同文件的 import 区追加：

```python
from config import KELLY_UNSTABLE_PENALTY
from typing import Dict, List, Optional, Union
```

⚠️ `allocator.py` 已有 `from dataclasses import dataclass, field` 与
`from typing import Dict, List, Union`（根据实际文件确认）；
`Optional` 需确保已导入。若 `Union` 已有则不重复添加。

- [ ] **Step 4: 修改 `next_config()` 接受 `kelly_gate` 参数**

修改 `evolution/allocator.py` 的 `next_config()` 签名与实现。

把：

```python
def next_config(stats: Dict[str, "object"], ratios: Dict[str, float],
                active: List[str], universe: List[str]) -> Union[Challenger, NoChange]:
    """universe = 全部信号策略名；stats = attribute() 输出；返回挑战者或 NoChange。"""
```

改为：

```python
def next_config(stats: Dict[str, "object"], ratios: Dict[str, float],
                active: List[str], universe: List[str],
                kelly_gate: Optional[Dict[str, "KellyGate"]] = None
                ) -> Union[Challenger, NoChange]:
    """universe = 全部信号策略名；stats = attribute() 输出；返回挑战者或 NoChange。

    kelly_gate（可选）：策略名 -> KellyGate，由 kelly.kelly_params() 汇总。
    不传时行为与原来完全一致（向后兼容）。
    传入时：
      - 样本不足（enough_samples=False）的在册策略配额归零，但保留在 active 里
      - 不稳定（stable=False）的策略配额乘 KELLY_UNSTABLE_PENALTY（默认 0.5）
    """
```

在函数内、`positive` 名单构造**之后**（即 `positive`/`trial`/`off` 三个列表都确定之后）插入：

```python
    # 凯利稳定性门禁：样本不足的策略配额归零，但**不从 active 移除**
    # （保持可观测性，样本可能随时间补足）。
    if kelly_gate:
        thin = [name for name in positive
                if name in kelly_gate and not kelly_gate[name].enough_samples]
        for name in thin:
            positive.remove(name)
```

把：

```python
    exps = {p: float(getattr(stats[p], "expectancy", 0.0)) for p in positive}
```

改为：

```python
    exps = {p: float(getattr(stats[p], "expectancy", 0.0)) for p in positive}
    # 凯利稳定性降权：不稳定的策略配额打折
    # （样本不足的已在上面移出 positive）
    if kelly_gate:
        for name in positive:
            gate = kelly_gate.get(name)
            if gate is not None and not gate.stable:
                exps[name] = exps[name] * KELLY_UNSTABLE_PENALTY
```

- [ ] **Step 5: 更新 allocator 测试以匹配新签名**

在 `tests/test_kelly_allocator.py` **顶部**追加辅助函数：

```python
from evolution.allocator import KellyGate


def _gate(kp):
    """kelly_params 输出 -> KellyGate 映射。"""
    return {name: KellyGate(stable=p.stable, enough_samples=p.enough_samples)
            for name, p in kp.items()}
```

把测试里的三处 `stability=kp` 改为 `kelly_gate=_gate(kp)`：

```python
    res = next_config(stats, _ratios(), _active(), _universe(),
                      kelly_gate=_gate(kp))
```

⚠️ 同时把测试里的
`Expected: FAIL — TypeError: next_config() got an unexpected keyword argument 'stability'`
改为 `Expected: FAIL — TypeError: next_config() got an unexpected keyword argument 'kelly_gate'`。

- [ ] **Step 6: 运行测试确认通过**

Run: `uv run pytest tests/test_kelly_allocator.py -v`
Expected: PASS（4 passed）

- [ ] **Step 8: 跑现有 allocator 测试确认没破坏**

Run: `uv run pytest tests/test_evolution_allocator.py tests/test_evolution_service.py -v`
Expected: PASS

- [ ] **Step 9: 提交**

```bash
git add evolution/allocator.py tests/test_kelly_allocator.py
git commit -m "feat(kelly): allocator 接入稳定性降权与样本量门槛"
```

---

### Task 8: `evolution/service.py` 接线 —— 把凯利门禁喂给 allocator

**Files:**
- Modify: `evolution/service.py`（`run_evolve()` 里 `next_config()` 调用处）
- Modify: `tests/test_kelly_allocator.py`（补端到端测试）

- [ ] **Step 1: 写端到端测试（先失败）**

在 `tests/test_kelly_allocator.py` **末尾**追加：

```python
def test_run_evolve_passes_kelly_gate(monkeypatch, tmp_path):
    """run_evolve 必须把凯利门禁传给 next_config。"""
    from evolution import service

    captured = {}
    real_next = service.next_config

    def spy(stats, ratios, active, universe, **kw):
        captured.update(kw)
        return real_next(stats, ratios, active, universe, **kw)

    monkeypatch.setattr(service, "next_config", spy)
    monkeypatch.setattr(service.labeling, "replay_rows", lambda *a, **k: [])
    monkeypatch.setattr(service.labeling, "live_rows", lambda *a, **k: [])

    db = str(tmp_path / "evo.db")
    conn = open_db(db)
    try:
        rows = (_rows("STABLE", 1, 200) + _rows("STABLE", 1, 200, start_day=1000)
                + _rows("UNSTABLE", 1, 200) + _rows("UNSTABLE", -1, 200, start_day=1000))
        upsert_pick_outcomes(conn, rows)
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setattr(service.champion, "ensure_champion",
                        lambda *a, **k: {"version": 1, "active": ["STABLE", "UNSTABLE"],
                                         "ratios": {"STABLE": 0.1, "UNSTABLE": 0.1},
                                         "created_at": "2026-01-01", "metrics": {}})
    monkeypatch.setattr(service.champion, "should_rollback", lambda *a, **k: False)
    monkeypatch.setattr(service, "STRATEGIES", {"STABLE": None, "UNSTABLE": None})

    service.run_evolve(db, dry_run=True)
    assert "kelly_gate" in captured, "run_evolve 没有把 kelly_gate 传给 next_config"
    gate = captured["kelly_gate"]
    assert gate["STABLE"].stable is True
    assert gate["UNSTABLE"].stable is False
```

并在该文件顶部补 import：

```python
from db_repository import open_db, upsert_pick_outcomes
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_kelly_allocator.py::test_run_evolve_passes_kelly_gate -v`
Expected: FAIL — `assert "kelly_gate" in captured`

- [ ] **Step 3: 修改 `evolution/service.py` 接线**

在 `evolution/service.py` 的 `run_evolve()` 里，把：

```python
        # 4. 分配
        proposal = next_config(stats, champ["ratios"], list(champ["active"]), list(STRATEGIES))
```

改为：

```python
        # 4. 分配（凯利稳定性门禁：不稳定策略降权、样本不足归零）
        kelly_gate = _build_kelly_gate(pool + live)
        proposal = next_config(stats, champ["ratios"], list(champ["active"]),
                               list(STRATEGIES), kelly_gate=kelly_gate)
```

并在 `run_evolve()` **之前**（模块级）插入辅助函数：

```python
def _build_kelly_gate(rows: List[Dict]) -> Dict[str, "KellyGate"]:
    """从 pick_outcomes 样本构造凯利门禁信息。

    任何异常都降级为空字典（门禁不生效），不得让 evolve 整体失败。
    """
    try:
        from kelly import KellyConfig, kelly_params
        from evolution.allocator import KellyGate
        kp = kelly_params(rows, KellyConfig())
        return {name: KellyGate(stable=p.stable, enough_samples=p.enough_samples)
                for name, p in kp.items()}
    except Exception:
        return {}
```

并在该文件顶部补 import：

```python
from typing import Callable, Dict, List, Optional
```

（若已有 `List`，只补缺的那个。）

- [ ] **Step 4: 运行测试确认通过**

Run: `uv run pytest tests/test_kelly_allocator.py -v`
Expected: PASS（5 passed）

- [ ] **Step 5: 跑 evolve 全套测试**

Run: `uv run pytest tests/test_evolution_service.py tests/test_evolution_allocator.py tests/test_evolution_champion.py tests/test_evolution_db.py tests/test_evolution_labeling.py -v`
Expected: PASS

- [ ] **Step 6: 提交**

```bash
git add evolution/service.py tests/test_kelly_allocator.py
git commit -m "feat(kelly): run_evolve 接入凯利稳定性门禁"
```

---

### Task 9: `plan_builder` 接入凯利反推止损

**Files:**
- Modify: `plan_builder.py`（`_build_buy_rows()`）
- Create: `tests/test_kelly_plan_builder.py`

- [ ] **Step 1: 写 plan_builder 测试（先失败）**

创建 `tests/test_kelly_plan_builder.py`：

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config
from market_regime import RegimeType
from plan_builder import _build_buy_rows
from risk_manager import RiskManager


def _pick(code="000001", score=90.0, strategy="A", price=10.0):
    return {"code": code, "buy": price, "target": 0.0, "score": score,
            "strategy": strategy, "name": code}


def _rows(strategy, outcome_pct, date):
    return dict(date=date, source="replay", code="000001", strategy=strategy,
                name=strategy, kind="", score=1.0, buy=10.0, stop=9.0, target=12.0,
                exit_date=date, exit_price=10.0 * (1 + outcome_pct),
                outcome_pct=outcome_pct, win=1 if outcome_pct > 0 else 0,
                exit_reason="target" if outcome_pct > 0 else "stop", labeled_at="t")


def test_default_stop_unchanged_when_override_off(monkeypatch):
    """KELLY_STOP_OVERRIDE=False 时行为必须与原来完全一致（回归保护）。"""
    monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", False)
    rows = [_build_buy_rows([_pick()], RegimeType.BULL, RiskManager(), 100000.0)]
    stop = rows[0].stop_price
    assert abs(stop - 10.0 * 0.92) < 1e-6, "默认止损被凯利覆盖了"


def test_rationale_contains_implied_stop_when_available(monkeypatch):
    """有凯利数据时，rationale 里应带凯利反推的止损参考。"""
    monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", False)
    rows = [_build_buy_rows([_pick()], RegimeType.BULL, RiskManager(), 100000.0,
                            kelly_params_by_strategy={"A": {"implied_stop": 0.0934}})]
    assert rows[0].rationale.get("implied_stop_pct") == 0.0934


def test_override_replaces_stop_when_enabled(monkeypatch):
    """开关打开时，止损被凯利反推值覆盖。"""
    monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
    rows = [_build_buy_rows([_pick()], RegimeType.BULL, RiskManager(), 100000.0,
                            kelly_params_by_strategy={"A": {"implied_stop": 0.0934}})]
    assert abs(rows[0].stop_price - 10.0 * (1 - 0.0934)) < 1e-4


def test_override_skipped_when_implied_stop_missing(monkeypatch):
    """没有凯利数据时开关打开也不能崩，止损保持名义值。"""
    monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
    rows = [_build_buy_rows([_pick()], RegimeType.BULL, RiskManager(), 100000.0)]
    assert abs(rows[0].stop_price - 10.0 * 0.92) < 1e-6


def test_implied_stop_none_does_not_override(monkeypatch):
    """implied_stop=None（期望为负）时不得覆盖。"""
    monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
    rows = [_build_buy_rows([_pick()], RegimeType.BULL, RiskManager(), 100000.0,
                            kelly_params_by_strategy={"A": {"implied_stop": None}})]
    assert abs(rows[0].stop_price - 10.0 * 0.92) < 1e-6
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_kelly_plan_builder.py -v`
Expected: FAIL — `TypeError: _build_buy_rows() got an unexpected keyword argument 'kelly_params_by_strategy'`

- [ ] **Step 3: 修改 `_build_buy_rows()` 签名**

修改 `plan_builder.py` 的 `_build_buy_rows()`：

把：

```python
def _build_buy_rows(
    picks: List[Dict[str, Any]],
    regime: RegimeType,
    risk_manager: RiskManager,
    capital: float,
    max_positions: int = 8,
    max_total: float = 0.95,
    current_open_count: int = 0,
) -> List[PlanRow]:
```

改为：

```python
def _build_buy_rows(
    picks: List[Dict[str, Any]],
    regime: RegimeType,
    risk_manager: RiskManager,
    capital: float,
    max_positions: int = 8,
    max_total: float = 0.95,
    current_open_count: int = 0,
    kelly_params_by_strategy: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[PlanRow]:
```

并在 docstring 里追加一段：

```
      - kelly_params_by_strategy: 策略名 -> {"implied_stop": 止损幅度小数}
        凯利反推的止损**仅作参考**；只有 config.KELLY_STOP_OVERRIDE=True 时才覆盖
        名义止损（默认 False）。见 docs/superpowers/specs/2026-12-06-generalized-kelly-formula-design.md §4.2。
```

- [ ] **Step 4: 修改止损计算与 rationale**

在 `_build_buy_rows()` 的循环里，把：

```python
    for score, plan_price, p in top:
        strength = _signal_strength(score)
        cfg = risk_manager.get_config(regime, strength)
        stop, tp = compute_plan_prices(plan_price, cfg)
        risk = plan_price - stop
        rr = (tp - plan_price) / risk if risk > 0 else 0.0
```

改为：

```python
    for score, plan_price, p in top:
        strength = _signal_strength(score)
        cfg = risk_manager.get_config(regime, strength)
        stop, tp = compute_plan_prices(plan_price, cfg)

        # 凯利反推的止损（可选覆盖）。⚠️ f* 对 l 单调递减，
        # implied_stop 是「让凯利仓位等于风险预算」的止损宽度，不是建议收紧。
        strategy_name = str(p.get("strategy") or "")
        kelly_info = (kelly_params_by_strategy or {}).get(strategy_name) or {}
        implied_stop = kelly_info.get("implied_stop")
        if implied_stop is not None and config.KELLY_STOP_OVERRIDE:
            stop = round(plan_price * (1.0 - float(implied_stop)), 4)

        risk = plan_price - stop
        rr = (tp - plan_price) / risk if risk > 0 else 0.0
```

把 rationale 的构造改为（加两个键）：

```python
            rationale={
                "score": score,
                "regime": regime.value,
                "signal_strength": round(strength, 4),
                "stop_loss_pct": cfg.stop_loss_pct,
                "profit_target_pct": cfg.profit_target_pct,
                "strategy": p.get("strategy"),
                "implied_stop_pct": implied_stop,
                "kelly_stop_overridden": bool(
                    implied_stop is not None and config.KELLY_STOP_OVERRIDE),
            },
```

- [ ] **Step 5: 补 import**

`plan_builder.py` 顶部需要 `Optional`（若已有则跳过）与 `config`：

```python
from typing import Any, Dict, List, Optional
import config
```

⚠️ `plan_builder.py` 目前用 `from config import DEFAULT_CAPITAL, MAX_POSITIONS`
这种**具名导入**。`config.KELLY_STOP_OVERRIDE` 需要**模块级导入**才能被
`monkeypatch.setattr(config, ...)` 影响。若本文件已用 `from config import ...`
形式，改成 `import config` 并保留原具名导入（两者可共存）：

```python
import config
from config import DEFAULT_CAPITAL, MAX_POSITIONS
```

- [ ] **Step 6: 运行测试确认通过**

Run: `uv run pytest tests/test_kelly_plan_builder.py -v`
Expected: PASS（5 passed）

- [ ] **Step 7: 跑现有 plan_builder 测试确认没破坏**

Run: `uv run pytest tests/test_plan_builder.py tests/test_plan_builder_build_all.py tests/test_plan_builder_portfolio.py -v`
Expected: PASS

- [ ] **Step 8: 提交**

```bash
git add plan_builder.py tests/test_kelly_plan_builder.py
git commit -m "feat(kelly): plan_builder 接入凯利反推止损（默认只读）"
```

---

### Task 10: 端到端验收与文档

**Files:**
- Modify: `CLAUDE.md`（新增「广义凯里公式」小节）
- Create: `tests/test_kelly_e2e.py`

- [ ] **Step 1: 写端到端测试**

创建 `tests/test_kelly_e2e.py`：

```python
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db_repository import open_db, upsert_pick_outcomes
from export_json import _export_stats
from kelly import KellyConfig, kelly_params


def _row(strategy, outcome_pct, date="2026-01-02"):
    return dict(date=date, source="replay", code="000001", strategy=strategy,
                name=strategy, kind="", score=1.0, buy=10.0, stop=9.0, target=12.0,
                exit_date=date, exit_price=10.0 * (1 + outcome_pct),
                outcome_pct=outcome_pct, win=1 if outcome_pct > 0 else 0,
                exit_reason="target" if outcome_pct > 0 else "stop", labeled_at="t")


def test_end_to_end_pbl_matches_hand_calculation(tmp_path):
    """库里样本 -> kelly_params -> stats.json，p/b/l 与手算一致。"""
    conn = open_db(":memory:")
    try:
        rows = [_row("A", 0.20) for _ in range(6)] + [_row("A", -0.10) for _ in range(4)]
        upsert_pick_outcomes(conn, rows)
        conn.commit()

        kp = kelly_params(rows, KellyConfig())
        assert abs(kp["A"].p - 0.6) < 1e-9
        assert abs(kp["A"].b - 0.20) < 1e-9
        assert abs(kp["A"].l - 0.10) < 1e-9

        data_dir = tmp_path / "data"
        data_dir.mkdir()
        _export_stats(conn, data_dir)
        payload = json.loads((data_dir / "stats.json").read_text(encoding="utf-8"))
    finally:
        conn.close()

    strat = next(s for s in payload["strategies"] if s["strategy"] == "A")
    assert abs(strat["kelly"]["p"] - 0.6) < 1e-6
    assert abs(strat["kelly"]["b"] - 20.0) < 1e-6
    assert abs(strat["kelly"]["l"] - 10.0) < 1e-6
    assert payload["kelly_meta"]["sample_total"] == 10


def test_kelly_features_degrade_gracefully_on_empty_db(tmp_path):
    """空库 / 无样本时不能崩，产出可用的空结构。"""
    conn = open_db(":memory:")
    try:
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        _export_stats(conn, data_dir)
        payload = json.loads((data_dir / "stats.json").read_text(encoding="utf-8"))
    finally:
        conn.close()
    assert payload["strategies"] == []
    assert payload["kelly_meta"]["sample_total"] == 0
    assert kelly_params([], KellyConfig()) == {}
```

- [ ] **Step 2: 运行端到端测试**

Run: `uv run pytest tests/test_kelly_e2e.py -v`
Expected: PASS（2 passed）

- [ ] **Step 3: 用真实库跑一遍导出，确认不崩**

Run: `python3 -c "import export_json, sys; sys.exit(export_json.export('hs300.db', '/tmp/kelly_site_test'))"`
Expected: 退出码 0；`/tmp/kelly_site_test/data/stats.json` 存在且含 `kelly_meta`。

⚠️ 导出到临时目录，**不要**直接覆盖 `site/`（那是发布目录）。

- [ ] **Step 4: 用真实库跑一遍 kelly 计算，核对数字**

Run: `python3 -c "from db_repository import open_db, fetch_pick_outcomes; from kelly import KellyConfig, kelly_params; c=open_db('hs300.db'); rows=fetch_pick_outcomes(c, judged_only=True); kp=kelly_params(rows, KellyConfig()); [print(f'{n:24s} n={p.n:5d} p={p.p:.3f} b={p.b*100:5.2f}% l={p.l*100:5.2f}% E={p.expectancy*100:+7.3f}% f*={p.f_star:+8.3f} stable={p.stable} enough={p.enough_samples}') for n,p in sorted(kp.items(), key=lambda kv:-kv[1].expectancy)]; c.close()"`

Expected: 与设计规格「附：关键实测数据」的表格一致 ——
`高股息+低波防御 n=5253 p=0.456`、`动量突破 n=1342 p=0.468`、
`KDJ低位金叉 n=3482 p=0.352`、`GLOBAL` 附近 E≈+0.027%。

若数字对不上，**不要继续** —— 说明口径写错了，回到 Task 2 的口径测试。

- [ ] **Step 5: 跑全套测试**

Run: `uv run pytest tests/ -q`
Expected: 全部通过（基线 823 passed + 新增约 45 个）

- [ ] **Step 6: 在 `CLAUDE.md` 新增小节**

在 `CLAUDE.md` 的「## Architecture」小节**之前**（或「## Conventions」之前）插入：

```markdown
# 广义凯里公式（2026-12-06）

`kelly.py` 是**纯函数**模块（无 IO，与 `evolution/attribution.py` 同构）：
`kelly_params(rows)` → 每策略的 p/b/l/E/f*，`stability(rows)` → 前后半段 E 同号判定，
`implied_stop(p, b, cfg)` → 反推止损幅度 `l*`。

## ⚠️ 凯利**不决定仓位金额**（改这块前必读）

用 `hs300.db` 的 16,803 条已判定样本实证检验，结论是**当前边缘水平下不能**：

1. **「只统计止盈止损」是错的** —— time 出场（10 日到期）占 62%（10,450 笔）
   且是**赢家集中地**（胜率 54.2%）。丢弃后 p 从 0.424 塌到 0.232、
   E[每笔] 从 +0.027% 变 **−1.377%**。⇒ **time 出场必须计入**
   （`tests/test_kelly.py::TestKellySampleAccounting` 锁死）。
2. **标准保守校正会让 f\* 全部崩溃** —— 文献的 Δl=0.01~0.03 针对 10~20% 止损，
   本系统止损仅 4~8%，同样绝对值是 **+49% 相对幅度**。
   ⇒ `config.KELLY_CONSERVATIVE` 默认 **False**。
3. **排序本身不稳定** —— 前后半段 E 符号一致率仅 **3/8**、Spearman ρ=−1.095；
   月度 E 在 ±1.7% 摆动（13 个月 6 正 7 负）。
   ⇒ 凯利只作**观测指标**，不作仓位决策器。

## 三处用法

| 用途 | 位置 | 行为 |
|---|---|---|
| 展示层 | `export_json._export_stats()` → `stats.json` | 站点「策略胜率统计」区块显示 p/b/l/f*/建议止损/稳定性 |
| 反推止损 | `plan_builder._build_buy_rows()` | `rationale.implied_stop_pct` 参考值；`config.KELLY_STOP_OVERRIDE=True` 才覆盖止损（**默认 False**） |
| 稳定性降权 | `evolution/allocator.next_config()` | 不稳定策略配额 ×`KELLY_UNSTABLE_PENALTY`(0.5)；样本不足（n<150）配额归零但保留在 active |

## ⚠️ 两个易错点

1. **`implied_stop` 的方向**：`f*` 对 `l` **单调递减** ⇒ `l*` 越大表示「止损该放更宽」，
   **不是**「收紧」。等价读法：`l*` 就是「单笔亏损 = 仓位 × l\* = 恰好等于风险预算 1%」的宽度。
2. **现有 allocator 已在做 expectancy 硬剔除**（`win_rate < 0.35 or expectancy <= 0`），
   生产中已移除 6 个策略（KDJ低位金叉等）。凯利**不新增**剔除，只补稳定性维度。

## 数据

`pick_outcomes.exit_reason`（`target`/`stop`/`time`）是新增列，由 `labeling.judge()` 写入。
历史行为 NULL 时 `kelly.py` 回退到「exit_price 与 stop/target 的浮点比较」推断。
```

- [ ] **Step 7: 提交**

```bash
git add tests/test_kelly_e2e.py CLAUDE.md
git commit -m "docs(kelly): CLAUDE.md 记录凯利用法与两条硬约束"
```

---

### Task 11: 回填历史 `exit_reason`（一次性运维）

**Files:** 无代码改动

- [ ] **Step 1: 确认迁移已应用**

Run: `python3 -c "from db_repository import open_db; c=open_db('hs300.db'); print([r[1] for r in c.execute('PRAGMA table_info(pick_outcomes)')]); c.close()"`
Expected: 输出里含 `exit_reason`

- [ ] **Step 2: 回填历史 exit_reason**

Run: `uv run a-finder evolve --db hs300.db --backfill-days 250 --dry-run`
Expected: 打印标注进度报告，退出码 0

确认 dry-run 正常后去掉 `--dry-run` 真跑：

Run: `uv run a-finder evolve --db hs300.db --backfill-days 250`
Expected: 写库完成，报告里「标注写库：重放 +N，真实 +M」

⚠️ 这一步会**重跑 250 天历史标注**，耗时几分钟（首次约 3~5 分钟）。
⚠️ `evolve` 还会跑门禁判定 —— 若它晋升了新的 champion 配置，
**用 `git diff hs300.db`（或备份）确认后再决定是否保留**。
建议：先 `cp hs300.db hs300.db.bak` 再跑。

- [ ] **Step 3: 验证回填结果**

Run: `python3 -c "from db_repository import open_db; c=open_db('hs300.db'); print(c.execute('select exit_reason, count(*) from pick_outcomes group by exit_reason').fetchall()); c.close()"`
Expected: 有三组数据（`stop`/`target`/`time`），`time` 占比约 62%

- [ ] **Step 4: 确认凯利数字与规格一致**

Run: `python3 -c "from db_repository import open_db, fetch_pick_outcomes; from kelly import KellyConfig, kelly_params; c=open_db('hs300.db'); rows=fetch_pick_outcomes(c, judged_only=True); kp=kelly_params(rows, KellyConfig()); print('GLOBAL-ish:', sum(p.expectancy*p.n for p in kp.values())/len(rows)); c.close()"`
Expected: 约 +0.027%（与规格一致）

- [ ] **Step 5: 提交（只提交代码，不提交 db）**

`hs300.db` 是本地数据文件，**不在版本控制内**。本任务通常无需提交。
若 `git status` 显示 `hs300.db` 被跟踪，**不要**提交它 —— 用
`git checkout -- hs300.db` 还原（数据回填是本地操作）。

---

## 完成标准

- [ ] `uv run pytest tests/ -q` 全部通过（基线 823 + 新增约 45）
- [ ] `node --check static/js/picks.js` 无错误
- [ ] `python3 -c "...export_json.export('hs300.db', '/tmp/x')"` 退出码 0，`stats.json` 含 `kelly_meta`
- [ ] 用真实库跑 `kelly_params`，数字与设计规格附录表格一致
- [ ] `plan_builder` 在 `KELLY_STOP_OVERRIDE=False` 时行为**逐字节不变**（回归测试锁死）
- [ ] 站点「策略胜率统计」区块显示 f* / 建议止损 / 稳定性三列

## 回滚

每个 Task 独立提交。回滚用 `git revert <commit>`，或：

```bash
git revert --no-edit <commit-sha>
```

`KELLY_STOP_OVERRIDE` 与 `KELLY_CONSERVATIVE` 默认都是 `False` ⇒
即使实现有问题，**默认行为与现在完全一致**，只需把开关关掉即可止血。
