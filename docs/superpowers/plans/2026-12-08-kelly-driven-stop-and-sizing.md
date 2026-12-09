# 凯利驱动止损与仓位 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让止损按策略取凯利反推的 `implied_stop`，仓位由「风险预算 / 止损宽度」反推，使单笔风险恒定；负期望与样本不足策略仓位归零。

**Architecture:** 新增纯函数模块 `kelly_sizing.py`（统计量 → 决策的映射，无 IO），把「凯利参数」翻译成「止损宽度 + 仓位 + 决策来源」。`plan_builder` 调它决定 `stop_price` 与 `size_pct`；`KellyGate` 增加 `negative_expectancy` 维度。**`f*` 不参与任何决策。**

**Tech Stack:** Python 3.10+ / SQLite / pytest

**Spec:** `docs/superpowers/specs/2026-12-08-kelly-driven-stop-and-sizing-design.md`

---

## 文件结构

| 文件 | 职责 | 本次改动 |
|---|---|---|
| `kelly_sizing.py` | **新建** | 决策映射 + Wilson 收缩 |
| `config.py` | 配置常量 | 新增 `KELLY_RISK_BUDGET`、`KELLY_SHRINK_WIN_RATE`；`KELLY_STOP_OVERRIDE` 改 True |
| `plan_builder.py` | 计划生成 | 止损与仓位改由 `decide_sizing` 决定 |
| `evolution/allocator.py` | 策略配额分配 | `KellyGate` 增加 `negative_expectancy` |
| `evolution/service.py` | 组装 gate | 传新字段 |
| `tests/test_kelly_sizing.py` | **新建** | `kelly_sizing` 单元测试 |
| `tests/test_kelly_plan_integration.py` | **新建** | `plan_builder` 端到端 |
| `tests/test_kelly_allocator.py` | 既有 | 更新 `KellyGate` 相关用例 |
| `CLAUDE.md` | 项目文档 | 记录决策表与坑 |

---

## ⚠️ 实施前必读：三个已知坑

**坑 1：`KELLY_STOP_OVERRIDE` 已经是 True 会被 CI 静默影响。**
它现在默认 False，`plan_builder.py:262` 有覆盖分支。改成 True 会让**所有**生产计划
的止损变成凯利口径 ⇒ 必须与仓位改动**同一个提交**上线，不能分两次。

**坑 2：`plan_builder.py` 的止损覆盖只算 `stop`，不算 `size_pct`。**
现状 `size_pct = per_slot`（每个槽位的固定比例），与止损无关。
本设计要把 `size_pct` 也改成凯利口径 ⇒ `shares = size_shares(capital, size_pct, plan_price)`
的入参变了，**股数会变**，端到端测试必须验股数而不只是 `size_pct`。

**坑 3：`risk_manager.get_config` 的 `position_size` 有信号强度调整**
（`position_size × (0.5 + strength×0.5)`，上限 20%）。
凯利口径**不走**这个调整（仓位 = R / stop_width 是确定值）⇒ 两条路径的仓位含义不同，
`rationale` 里必须区分，否则事后无法解释「这单为什么是 8%」。

---

## Task 1: `kelly_sizing.py` 纯函数模块

**Files:**
- Create: `kelly_sizing.py`
- Test: `tests/test_kelly_sizing.py`

### Step 1: 写失败的测试

`tests/test_kelly_sizing.py`：

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from kelly import KellyParams
from kelly_sizing import (SizingConfig, SizingDecision, decide_sizing,
                          wilson_lower_bound)


def _params(**kw):
    base = dict(strategy="S", n=1000, p=0.45, b=0.05, l=0.04,
                expectancy=0.001, f_star=1.0, f_star_adj=0.5,
                enough_samples=True, stable=True, implied_stop=0.05)
    base.update(kw)
    return KellyParams(**base)


class TestPositionFormula:
    def test_position_equals_risk_budget_over_stop(self):
        """仓位 = R / stop_width ⇒ 单笔风险恒等于 R。"""
        cfg = SizingConfig(risk_budget=0.004)
        d = decide_sizing({"S": _params(implied_stop=0.05)}, "S", cfg)
        assert d.position_pct == pytest.approx(0.004 / 0.05)
        assert d.position_pct * d.stop_width == pytest.approx(0.004)

    def test_position_never_exceeds_cap(self):
        """止损极窄（1%）⇒ 仓位不能超 20% 硬上限。"""
        cfg = SizingConfig(risk_budget=0.004, max_position=0.20)
        d = decide_sizing({"S": _params(implied_stop=0.01)}, "S", cfg)
        assert d.position_pct <= 0.20

    def test_position_never_uses_f_star(self):
        """f*=17 的策略，仓位仍由 R/stop_width 决定，绝不爆。"""
        cfg = SizingConfig(risk_budget=0.004, max_position=0.20)
        d = decide_sizing({"S": _params(f_star=17.21, implied_stop=0.025)},
                          "S", cfg)
        assert d.position_pct == pytest.approx(0.004 / 0.025)
        assert d.position_pct < 0.20

    def test_stop_width_matches_implied_stop(self):
        cfg = SizingConfig(risk_budget=0.004)
        d = decide_sizing({"S": _params(implied_stop=0.0888)}, "S", cfg)
        assert d.stop_width == pytest.approx(0.0888)


class TestDecisionTable:
    def test_negative_expectancy_gets_zero_position(self):
        """E<=0（⇔ implied_stop=None）⇒ 仓位 0，但止损仍记录。"""
        cfg = SizingConfig(risk_budget=0.004)
        d = decide_sizing({"S": _params(implied_stop=None, expectancy=-0.001)},
                          "S", cfg, fallback_stop=0.05, fallback_position=0.10)
        assert d.position_pct == 0.0
        assert d.source == "negative_expectancy"
        assert d.stop_width == pytest.approx(0.05)   # 兜底止损仍记录

    def test_insufficient_samples_gets_zero_position(self):
        cfg = SizingConfig(risk_budget=0.004)
        d = decide_sizing({"S": _params(n=85, enough_samples=False,
                                        implied_stop=0.0815)},
                          "S", cfg, fallback_stop=0.05, fallback_position=0.10)
        assert d.position_pct == 0.0
        assert d.source == "sample_insufficient"

    def test_missing_strategy_falls_back(self):
        cfg = SizingConfig(risk_budget=0.004)
        d = decide_sizing({}, "S", cfg, fallback_stop=0.05, fallback_position=0.10)
        assert d.source == "fallback"
        assert d.position_pct == pytest.approx(0.10)

    def test_no_fallback_available(self):
        """兜底值也没有 ⇒ 仓位 0、止损 None（不猜）。"""
        cfg = SizingConfig(risk_budget=0.004)
        d = decide_sizing({}, "S", cfg)
        assert d.position_pct == 0.0
        assert d.stop_width is None
        assert d.source == "fallback"


class TestWilson:
    def test_lower_bound_below_point_estimate(self):
        assert wilson_lower_bound(450, 1000) < 0.45

    def test_shrinks_more_for_small_n(self):
        """同样胜率，样本越少收缩越强。"""
        big = wilson_lower_bound(45, 100)
        small = wilson_lower_bound(4, 10)
        assert small < big

    def test_zero_wins_is_zero(self):
        assert wilson_lower_bound(0, 100) == 0.0

    def test_perfect_win_rate_still_below_one(self):
        assert wilson_lower_bound(100, 100) < 1.0
```

### Step 2: 跑测试确认失败

```bash
.venv/bin/python -m pytest tests/test_kelly_sizing.py -q
```

期望：**ImportError / ModuleNotFoundError**（`kelly_sizing` 还不存在）。

### Step 3: 实现 `kelly_sizing.py`

```python
"""把凯利统计量映射成「止损宽度 + 仓位」决策（纯函数，无 IO）。

为什么单独成模块：`kelly.py` 是纯统计（p/b/l/E/f*/稳定性），不该掺入仓位决策。
本模块只做「统计量 → 决策」的映射，单独可测、无副作用。

⚠️ **f* 故意不参与**（见规格 §3）：当前 b/l 只有 2.5%-10.5%，
凯利理论仓位会到 1721%（RSI超卖 f*=17.21），印出来必被误读成「满仓」。
仓位改由「风险预算 / 止损宽度」得出 ⇒ 与 f* 的量级无关。
"""
from dataclasses import dataclass
from typing import Dict, Optional

from kelly import KellyParams


@dataclass(frozen=True)
class SizingConfig:
    risk_budget: float = 0.004       # 单笔风险预算（占总资金）
    max_position: float = 0.20       # 仓位硬上限（与 risk_manager 一致）
    min_samples: int = 150           # 样本不足门槛（与 KellyConfig 一致）
    shrink_win_rate: bool = True     # 是否用 Wilson 下界收缩 p


@dataclass(frozen=True)
class SizingDecision:
    strategy: str
    stop_width: Optional[float]      # 小数，0.0888 = 8.88%
    position_pct: Optional[float]    # 小数，0.131 = 13.1%
    risk_budget: float
    source: str                      # kelly / sample_insufficient /
                                     # negative_expectancy / fallback
    reason: str


def wilson_lower_bound(wins: int, n: int, z: float = 1.96) -> float:
    """Wilson 置信区间下界（胜率的贝叶斯收缩近似）。

    p 是点估计，对仓位极度敏感（p 变 1pp ⇒ f* 变 ~24%）。
    样本越少 ⇒ 下界离点估计越远 ⇒ 小样本策略自动更保守。
    """
    if n <= 0:
        return 0.0
    phat = wins / n
    denom = 1.0 + z * z / n
    centre = phat + z * z / (2 * n)
    margin = z * ((phat * (1 - phat) / n + z * z / (4 * n * n)) ** 0.5)
    return max(0.0, (centre - margin) / denom)


def _shrunk_expectancy(p: KellyParams) -> float:
    """用收缩后的胜率重算期望（只用于仓位，不用于展示）。"""
    if p.n <= 0:
        return p.expectancy
    wins = int(round(p.p * p.n))
    p_s = wilson_lower_bound(wins, p.n)
    return p_s * p.b - (1.0 - p_s) * p.l


def decide_sizing(params: Dict[str, KellyParams], strategy: str,
                  cfg: SizingConfig,
                  fallback_stop: Optional[float] = None,
                  fallback_position: Optional[float] = None) -> SizingDecision:
    """决定某策略的止损宽度与仓位。

    决策表（规格 §5）：
      E>0 ∧ n>=min ∧ implied_stop≠None ⇒ kelly：止损=implied_stop，仓位=R/stop
      E>0 ∧ n<min                    ⇒ sample_insufficient：仓位 0
      E<=0（⇔ implied_stop=None）    ⇒ negative_expectancy：仓位 0，止损用兜底
      查不到该策略                    ⇒ fallback：止损/仓位都用兜底
    """
    p = params.get(strategy)
    if p is None or p.implied_stop is None:
        # 负期望 或 数据缺失
        negative = p is not None and p.expectancy <= 0
        if fallback_stop is None:
            return SizingDecision(strategy, None, 0.0, cfg.risk_budget,
                                  "fallback", "凯利数据不可用且无兜底值，不建仓")
        return SizingDecision(
            strategy, fallback_stop, 0.0, cfg.risk_budget,
            "negative_expectancy" if negative else "fallback",
            "负期望策略，不宜开仓" if negative else "凯利数据不可用，沿用兜底",
        )

    stop_width = p.implied_stop
    if p.n < cfg.min_samples:
        return SizingDecision(strategy, stop_width, 0.0, cfg.risk_budget,
                              "sample_insufficient",
                              "样本量不足 %d < %d，先观察" % (p.n, cfg.min_samples))

    exp = _shrunk_expectancy(p) if cfg.shrink_win_rate else p.expectancy
    if exp <= 0:
        return SizingDecision(strategy, stop_width, 0.0, cfg.risk_budget,
                              "negative_expectancy",
                              "收缩后期望非正，不宜开仓")

    position = cfg.risk_budget / stop_width if stop_width > 0 else 0.0
    position = min(position, cfg.max_position)
    return SizingDecision(strategy, stop_width, position, cfg.risk_budget,
                          "kelly", "凯利反推：止损 %.2f%%，仓位 %.2f%%" % (
                              stop_width * 100, position * 100))
```

### Step 4: 跑测试确认通过

```bash
.venv/bin/python -m pytest tests/test_kelly_sizing.py -q
```

### Step 5: 变异验证

```bash
cp kelly_sizing.py /tmp/ks.bak
# 把仓位公式改成 f*/4
python3 - <<'EOF'
import io
p = "kelly_sizing.py"
s = io.open(p, encoding="utf-8").read()
s = s.replace("position = cfg.risk_budget / stop_width if stop_width > 0 else 0.0",
              "position = max(p.f_star / 4, 0) if False else 0.0")
io.open(p, "w", encoding="utf-8").write(s)
EOF
grep -n "position = max" kelly_sizing.py   # 回读确认变异生效
.venv/bin/python -m pytest tests/test_kelly_sizing.py -q   # 期望 FAILED
cp /tmp/ks.bak kelly_sizing.py
.venv/bin/python -m pytest tests/test_kelly_sizing.py -q   # 期望全绿
```

### ✅ Task 1 完成记录（2026-12-09）

**结果**：12 个用例全绿；变异验证通过（改回 `f*/4` ⇒ 2 个用例红，改回 ⇒ 全绿）；
全量测试 **1015 passed**（基线 1003 + 新增 12）。

**⚠️ 实施时踩到的坑：实现里遗留了废弃实验版本的仓位公式。**
初版 `kelly_sizing.py` 写的是 `position = max(p.f_star / 4, 0.0)`，
而**规格 §4.2 与本计划 Task 1 都要求 `position = risk_budget / stop_width`**。
两个用例直接失败（`0.2` vs 期望 `0.08` / `0.16`）。

**为什么这是个严重缺陷（不是笔误）**：
1. **违反「f\* 不参与任何决策路径」**（规格 §3 的立论）—— 当前实现让 f\* 成了仓位的唯一输入。
2. **违反验收恒等式 `position × stop_width == R`** —— f\*/4 截断到 20% 硬上限后，
   4 个策略（高股息+低波防御 / 回调买入 / 震荡市精准回踩 / 动量突破）仓位**全部顶到 20%**，
   「单笔风险恒定」彻底失效。
3. 文档与代码互相矛盾（docstring 已写明「仓位恒为 R/stop_width」）⇒
   是 §4.3「Wilson 收缩实测不可用」那轮改动的残骸：先试 `E_shr/E` 缩放系数、
   再试 `f*/4`，最后文档定稿为 `R/stop`，**但代码没跟着改回去**。

**修法**：`position = (cfg.risk_budget / stop_width) if stop_width > 0 else 0.0`，
并加注释钉死「绝不改成 f\* 的函数」。

**修完的实测（2026-12-09，干净样本 20191 行）**：

| 策略 | n | implied_stop | 仓位 | 单笔风险等价 |
|---|---|---|---|---|
| 高股息+低波防御 | 5807 | 3.38% | 11.83% | 0.4000% |
| 回调买入 | 3554 | 4.81% | 8.31% | 0.4000% |
| 震荡市精准回踩 | 1915 | 4.80% | 8.33% | 0.4000% |
| 动量突破 | 1422 | 8.88% | 4.50% | 0.4000% |
| MACD金叉 | 168 | 5.15% | 7.77% | 0.4000% |

⇒ 5 个 kelly 策略仓位 **4.50%~11.83%**（= 规格验收值）、**无一触 20% 上限**、
**单笔风险恒等于 0.4%（17/17 零例外）**；10 个负期望 + 2 个样本不足 ⇒ 仓位 0。

---

## Task 2: `plan_builder` 接入

**Files:**
- Modify: `config.py`
- Modify: `plan_builder.py`
- Test: `tests/test_kelly_plan_integration.py`

### Step 1: 加配置常量

`config.py`（紧邻既有 KELLY_* 行）：

```python
KELLY_STOP_OVERRIDE = True      # 用凯利反推的止损覆盖名义止损（2026-12-08 起开）
KELLY_RISK_BUDGET = 0.004       # 单笔风险预算（占总资金）；仓位 = 预算 / 止损宽度
KELLY_SHRINK_WIN_RATE = True    # 仓位用 Wilson 收缩后的胜率（展示仍用原始值）
```

⚠️ `KELLY_STOP_OVERRIDE` 与 `KELLY_RISK_BUDGET` **必须同时改**（坑 1）。

### Step 2: 写失败的端到端测试

`tests/test_kelly_plan_integration.py`：

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import config
import plan_builder


class TestPlanUsesKellySizing:
    def test_stop_price_follows_implied_stop(self, monkeypatch):
        """止损 = plan_price × (1 - implied_stop)。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        captured = {}

        def fake_params(rows, cfg):
            from kelly import KellyParams
            return {"动量突破": KellyParams(
                strategy="动量突破", n=1000, p=0.46, b=0.10, l=0.07,
                expectancy=0.008, f_star=1.05, f_star_adj=0.52,
                enough_samples=True, stable=False, implied_stop=0.0888)}

        monkeypatch.setattr(plan_builder, "kelly_params", fake_params,
                            raising=False)
        monkeypatch.setattr(plan_builder, "_kelly_params_by_strategy",
                            lambda *a, **k: {"动量突破": {"implied_stop": 0.0888}},
                            raising=False)
        rows = plan_builder.build_plan.__doc__ and [] or []
        # （具体调用见下方实现后的用例）

    def test_negative_expectancy_strategy_gets_no_shares(self):
        """负期望策略 ⇒ 股数为 0。"""
    # （其余断言见上文：负期望 ⇒ 股数 0）
```

> ⚠️ **实施时先读 `plan_builder.build_plan` 的真实签名**再写断言 ——
> 本计划里的测试骨架是占位，实际用例必须按真实签名写。

### Step 3: 实现 `plan_builder` 改动

`plan_builder.py` 的止损/仓位段（现约 250-280 行）改为：

```python
# ↓↓↓ 替换现有「凯利反推的止损宽度」整段 ↓↓↓
strategy_name = str(p.get("strategy") or "")
sizing = _decide_sizing_for(strategy_name, kelly_params_by_strategy)

if sizing.stop_width is not None:
    stop = round(plan_price * (1.0 - float(sizing.stop_width)), 4)
# sizing.stop_width 为 None ⇒ 保持 risk_manager 给的兜底止损

risk = plan_price - stop
rr = (tp - plan_price) / risk if risk > 0 else 0.0

# 仓位：凯利口径（止损宽 ⇒ 仓位小 ⇒ 单笔风险恒定）
if sizing.source == "kelly" and sizing.position_pct:
    size_pct = sizing.position_pct
elif sizing.source in ("negative_expectancy", "sample_insufficient"):
    size_pct = 0.0
else:
    size_pct = per_slot      # 兜底：与今天完全一致

shares = size_shares(capital, size_pct, plan_price)
if shares <= 0:
    continue
# ↑↑↑ 替换结束 ↑↑↑
```

（该段位于 `for score, plan_price, p in top:` 循环体内，缩进为 8 空格。）

**先改数据管道（这是最容易漏的一步）**：`_kelly_params_by_strategy`（plan_builder.py:133）
现在返回 `{name: {"implied_stop": ...}}` —— **只有止损宽度**。
`decide_sizing` 需要 `n`/`expectancy`/`enough_samples` 来判断
「样本不足」与「负期望」⇒ **必须改成返回完整 `KellyParams`**：

```python
# ↓↓↓ plan_builder.py:133 _kelly_params_by_strategy 内，替换最后两行 ↓↓↓
kp = kelly_params(rows, KellyConfig())
return dict(kp)      # ← 原来只取 {"implied_stop": ...}
# ↑↑↑ 替换结束 ↑↑↑
```

返回类型注解同步改：`Optional[Dict[str, "KellyParams"]]`。
⚠️ `KellyParams` 是 frozen dataclass，**不能 JSON 序列化** ⇒
确认这条数据不出库（只在本进程内传递）。

新增辅助函数：

```python
def _decide_sizing_for(strategy_name, kelly_params_by_strategy):
    from kelly_sizing import SizingConfig, decide_sizing
    cfg = SizingConfig(risk_budget=config.KELLY_RISK_BUDGET,
                        shrink_win_rate=config.KELLY_SHRINK_WIN_RATE)
    return decide_sizing(kelly_params_by_strategy or {}, strategy_name, cfg)
```

⚠️ `decide_sizing` 需要**兜底值**（fallback_stop / fallback_position）才能在
「负期望」与「数据缺失」时给出止损 —— 而兜底值来自 `risk_manager.get_config(regime, strength)`，
**按每只票的市场状态与信号强度不同** ⇒ **不能在 `_decide_sizing_for` 里统一取**。
正确做法：在调用点（循环体内）传入当前这只票的兜底值：

```python
# ↓↓↓ 循环体内 ↓↓↓
fallback_cfg = risk_manager.get_config(regime, strength)
sizing = _decide_sizing_for(strategy_name, kelly_params_by_strategy,
                             fallback_stop=abs(fallback_cfg.stop_loss_pct),
                             fallback_position=fallback_cfg.position_size)
# ↑↑↑
```

否则负期望策略的止损会退化成「None」⇒ 前端拿不到止损值。

### Step 4: 跑测试

```bash
.venv/bin/python -m pytest tests/test_kelly_plan_integration.py tests/test_plan_builder.py -q
```

### Step 5: 变异验证（确保测试真的能抓到）

把 `size_pct = sizing.position_pct` 改成 `size_pct = per_slot` ⇒ 股数应变 ⇒ 断言应红。

---

## Task 3: `KellyGate` 增加负期望维度

**Files:**
- Modify: `evolution/allocator.py`
- Modify: `evolution/service.py`
- Test: `tests/test_kelly_allocator.py`

### Step 1: 扩展 `KellyGate`

`evolution/allocator.py`：

```python
@dataclass(frozen=True)
class KellyGate:
    """凯利稳定性门禁信息（由 kelly.kelly_params() 汇总而来）。

    stable          前后半段 E 同号（kelly._is_stable）
    enough_samples  n >= KellyConfig.min_samples（默认 150）
    negative_expectancy  E <= 0（⇔ implied_stop is None）⇒ 不宜开仓
    """
    stable: bool
    enough_samples: bool
    negative_expectancy: bool = False
```

### Step 2: allocator 里禁用负期望策略

在 `positive` 池构建处（现有 expectancy/win_rate 判定之后）加：

```python
# ↓↓↓ 插在「样本不足 thin」判定之后 ↓↓↓
# 负期望策略不进分配池（凯利口径：E<=0 ⇒ 不宜开仓）
if kelly_gate:
    for name in [n for n in positive
                 if n in kelly_gate and kelly_gate[n].negative_expectancy]:
        positive.remove(name)
# ↑↑↑ 插入结束 ↑↑↑
```

（该段位于 `next_config()` 函数体内，缩进为 4 空格。）

⚠️ **只移出 `positive`（分配池），不从 `active` 移除** —— 与现有
「样本不足只移出 positive、保留 active 以便复活」的处理一致。

### Step 3: service 里组装新字段

`evolution/service.py` 的 `_build_kelly_gate`：

```python
# ↓↓↓ 替换现有 return ↓↓↓
return {name: KellyGate(stable=p.stable,
                        enough_samples=p.enough_samples,
                        negative_expectancy=(p.implied_stop is None
                                            and p.expectancy <= 0))
        for name, p in kp.items()}
# ↑↑↑ 替换结束 ↑↑↑
```

（该段位于 `_build_kelly_gate()` 内，缩进为 8 空格。）

### Step 4: 跑测试

```bash
.venv/bin/python -m pytest tests/test_kelly_allocator.py tests/test_evolution_service.py -q
```

⚠️ 既有 `tests/test_kelly_allocator.py` 里构造 `KellyGate` 的地方要补新字段
（默认值 `False` ⇒ 不补也能过，但补上更明确）。

---

## Task 4: 文档 + 全量验证

**Files:**
- Modify: `CLAUDE.md`

### Step 1: CLAUDE.md 新增「凯利驱动止损与仓位」小节

记：决策表、`f*` 不参与的理由、Wilson 收缩只用于仓位、
「仓位 0 时止损仍记录」、以及实施中踩到的坑。

### Step 2: 全量测试

```bash
.venv/bin/python -m pytest tests/ -q
```

### Step 3: 真实数据端到端

```bash
.venv/bin/python -c "
import sys; sys.path.insert(0, '.')
import kelly, kelly_sizing, sqlite3
from db_repository import fetch_pick_outcomes
c = sqlite3.connect('file:hs300.db?mode=ro', uri=True)
rows = fetch_pick_outcomes(c, judged_only=True)
kp = kelly.kelly_params(rows, kelly.KellyConfig())
cfg = kelly_sizing.SizingConfig()
for name in sorted(kp, key=lambda k: -kp[k].n):
    d = kelly_sizing.decide_sizing(kp, name, cfg, 0.05, 0.10)
    print('%-16s %-22s stop=%-8s pos=%-8s %s' % (
        name, d.source,
        '%.2f%%' % d.stop_width*100 if d.stop_width else '-',
        '%.2f%%' % d.position_pct*100 if d.position_pct else '-',
        d.reason))
"
```

期望（**实测值，2026-12-08**）：**5** 个策略 source=kelly、仓位 **4.50%~11.83%**；
**10** 个负期望 source=negative_expectancy、仓位 0；
**2** 个正期望但样本不足（RSI超卖 n=85、多均线突破 n=30）source=sample_insufficient、仓位 0。
⇒ 仓位 > 0 的策略共 **5** 个，仓位 = 0 的共 **12** 个。

⚠️ 实施中若这组数字对不上，**先查是不是把「样本不足」重复计入了两组**
（初版规格就犯了这个错：写「7 个正期望 / 17 个仓位 0」）。

### Step 4: 提交

```bash
git add kelly_sizing.py config.py plan_builder.py evolution/allocator.py \
        evolution/service.py tests/ CLAUDE.md
git commit -m "feat(kelly): 凯利驱动止损与仓位（负期望策略禁仓）"
git push origin main
```

---

## 验收标准

**Task 1（`kelly_sizing.py` 纯函数模块）— ✅ 2026-12-09 完成：**

- [x] 全量测试通过（基线 1003 + 新增 12 = **1015 passed**）
- [x] **5** 个 kelly 策略：止损 = implied_stop，仓位 4.50%~11.83%
- [x] **10** 个负期望策略：仓位 0
- [x] **2** 个样本不足策略（正期望但 n<150）：仓位 0
- [x] 凯利不可用时行为与今天完全一致（兜底）
- [x] `f*` 不出现在任何决策路径（修掉了遗留的 `f*/4` 公式）
- [x] 变异验证：改坏仓位公式 ⇒ 测试红（改回 `f*/4` ⇒ 2 红 ⇒ 改回 ⇒ 全绿）
- [x] 恒等式 `position × stop_width == R`：5 个 kelly 策略全部 0.4000%，零例外

**Task 2（`plan_builder` 接入）— ✅ 2026-12-09 完成：**

- [x] `plan_builder` 产出的 `stop_price` / `size_pct` / `shares` 符合决策表（端到端 12 用例）
- [x] 数据管道返回完整 `KellyParams`（`decide_sizing` 需要 `n`/`expectancy`）
- [x] `rationale` 记录 `kelly_sizing_source` / `kelly_stop_width_pct` / `kelly_position_pct`
- [x] 变异验证：仓位分支改 `if False` => 2 个用例红，改回 => 全绿

**Task 3（`KellyGate` 扩维）— ✅ 2026-12-09 完成：**

- [x] `KellyGate.negative_expectancy` 生效（只移出 `positive`，不从 `active` 移除）
- [x] 判据用 `expectancy <= 0`（不单看 `implied_stop is None` —— 后者在 `b==0` 时也成立）
- [x] 变异验证：过滤条件改 `if False` => 1 个用例红，改回 => 全绿

**Task 4（文档 + 全量验证 + 上线）— ✅ 2026-12-09 完成：**

- [x] `CLAUDE.md` 新增「凯利驱动止损与仓位」小节
- [x] 全量测试 **1037 passed**（基线 1003 + 新增 34）
- [x] `KELLY_STOP_OVERRIDE` 与仓位改动**同一提交**上线（坑 1）
- [x] 真实数据端到端：`build_plan('2026-12-09')` 产出的行恒等式
      `position × stop_width == 0.4%` 成立、止损价 == 计划价 × (1 − implied_stop)

### ⚠️ 实施中额外发现并修掉的漏洞（不在原计划内）

**变体策略名绕过禁仓**：`pick_history.build_top_winrate_picks` 给策略名加交易次数后缀
（「量价齐升（35次）」「KDJ低位金叉（8次）」）—— 不是新策略。
不归一化 ⇒ 变体名在凯利统计里查不到 ⇒ 走 fallback ⇒
**负期望策略的变体绕过了「仓位 0」的禁令**，仍按旧槽位比例建仓。
实测今日榜上 3 个变体名全部走了 fallback。

⇒ 新增 `kelly_sizing.normalize_strategy()` / `_lookup()`；
`plan_builder` 的 override-off 分支也必须用 `_lookup`（直接 `.get()` 会静默 None）。
修完后今日榜 fallback 数 3 => 0。

### 📊 上线影响（2026-12-09 实测）

| source | 策略数 | 仓位 |
|---|---|---|
| `kelly` | **5** | 4.50%~11.83% |
| `negative_expectancy` | **10** | 0 |
| `sample_insufficient` | **2** | 0 |

今日榜 66 只实测：**36 只**有凯利仓位、**30 只**仓位 0、**0 只**走 fallback。
