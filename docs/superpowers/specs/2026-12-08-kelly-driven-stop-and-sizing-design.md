# 凯利驱动止损与仓位（设计）

日期：2026-12-08
状态：待实施
前置：`2026-12-06-generalized-kelly-formula-design.md`（广义凯利公式）
      `2026-12-07-briefing-kelly-evidence-design.md`（简报策略证据层）

---

## 1. 问题

当前止损与仓位**都不看策略的风险结构**：

- **止损**：`risk_manager.RiskManager.REGIME_CONFIGS` 按**市场状态**给三档固定值
  （BULL −8% / BEAR −5% / SIDEWAYS −5%），所有策略共用。
- **仓位**：同一张表给固定比例（BULL 15% / BEAR 8% / SIDEWAYS 10%），
  再按信号强度微调，与该策略的胜率/赔率**完全无关**。

而凯利口径测出的每个策略风险结构差异极大（实测 2026-12-08）：

| 策略 | n | p | b | l | implied_stop | 历史实际止损中位 | 差 |
|---|---|---|---|---|---|---|---|
| 高股息+低波防御 | 5807 | 46.53% | 3.89% | 3.15% | 3.38% | 5.00% | 1.6pp ✓ |
| 回调买入 | 3554 | 44.26% | 6.07% | 4.43% | 4.81% | 5.95% | 1.1pp ✓ |
| 震荡市精准回踩 | 1915 | 41.83% | 6.69% | 4.79% | 4.80% | 6.65% | 1.9pp ✓ |
| MACD金叉 | 168 | 50.00% | 5.16% | 4.27% | 5.15% | 4.44% | 0.7pp ✓ |
| **动量突破** | 1422 | 46.34% | 10.32% | 7.42% | **8.88%** | **17.89%** | **9.0pp ✗** |
| **RSI超卖** | 85 | 62.35% | 4.93% | 2.51% | **8.15%** | **3.00%** | **5.2pp ✗** |
| **多均线突破** | 30 | 43.33% | 3.67% | 2.68% | **2.80%** | **10.73%** | **7.9pp ✗** |

⇒ 4/7 策略的凯利止损与现状基本一致；**3 个策略差 5~9 个百分点**，
其中动量突破的止损（17.89%）**比凯利口径宽 9pp** —— 等于每笔白扛 9pp 回撤。

## 2. 目标与非目标

### 目标

1. **止损按策略**取凯利反推的 `implied_stop`，与策略真实风险结构对齐。
2. **仓位由止损反推**，使「单笔风险」恒等于设定预算 ⇒ 止损与仓位天然自洽。
3. **负期望策略**明确处置（不靠两个口径各说各话）。
4. **胜率做贝叶斯收缩**，避免用未收缩的点估计定仓位。

### 非目标

- **`f*` 永远不落地**（见 §3）。
- 不改 `risk_manager` 的市场状态参数（仍作为**兜底**）。
- 不做「策略 × 市场状态」的分层统计（独立第二份 spec）。
- 不承诺提高收益率（见 §6 验证结论）。

## 3. 为什么不用 f\*

当前 `b`/`l` 只有 2.5%-10.5%，凯利理论仓位会爆炸：
**RSI超卖 f\* = 17.21**（1721%），半凯利仍 860%。印在简报上必被误读成「满仓」。

本设计让 `f*` **完全不参与仓位计算** —— 仓位改由「风险预算 / 止损宽度」得出，
量级可控（实测 4.5%~13.1%，与系统现有 8%~15% 同量级）。

`f*` 仍保留在 `export_json` 的 `stats` 导出里（既有行为，不改），
但**不进入任何决策路径**。简报侧已断言 payload 不含 `f_star`（既有测试锁死）。

## 4. 核心公式

### 4.1 止损宽度

```
stop_width = implied_stop(strategy)      # 凯利反推，正期望策略才有值
```

`implied_stop is None` ⇔ 负期望（17/17 逐策略核对零例外）⇒ 该策略**不可用凯利止损**。

### 4.2 仓位

```
position = RISK_BUDGET / stop_width        # RISK_BUDGET 默认 0.4%
```

**关键性质**：仓位只由止损宽度决定，**与 f\* 的量级无关** ⇒ 没有两极分化，
也不会出现 1786%。单笔风险恒等于 `RISK_BUDGET`：

```
position × stop_width = RISK_BUDGET       # 恒等（实测 0 例外）
```

实测 `RISK_BUDGET=0.4%` 时仓位 **4.50%~11.83%**（5 个 kelly 策略），
无一超过现有 20% 硬上限。

### 4.3 胜率收缩（⚠️ 实施后改为**不参与仓位**）

`p` 是点估计，对仓位极度敏感（p 变 1pp ⇒ f\* 变 ~24%）。
原本设计用 **Wilson 下界** 收缩：

```
p_shrunk = wilson_lower_bound(wins, n, z=1.96)
```

**实测证明两种用法都不可用（2026-12-08，干净样本 20191 行）**：

1. **当「否决门」太激进** —— 收缩把 **7 个正期望策略里的 3 个**翻成负期望：
   震荡市精准回踩（E=+0.015%，本就贴着 0）、MACD金叉（n=168）、多均线突破（n=30）。
2. **当「仓位缩放因子」不稳定** —— `E_shr/E` 的**分母趋零**（E 本身贴近 0）
   ⇒ 比值剧烈跳变。实测缩放系数只有 0.22~0.43，仓位被压到 1.8%~8.3%，
   与验收值 4.5%~13.1% 差很远，且**不可复现**（E 的微小噪声就翻转系数）。

⇒ **仓位恒为 `R / stop_width`**（恒等式成立、验收值成立）。
收缩本想解决的「小样本过度自信」，改由**样本量门槛**（n<150 ⇒ 仓位 0）承担 ——
那条判据更稳健且已在用。

`wilson_lower_bound()` 仍保留在 `kelly_sizing.py` 里（`shrink_gate` 开关，
默认 **False**），供将来有更稳的用法时启用。**`expectancy` 展示始终用原始点估计。**

## 5. 决策表

| 情形 | 判据 | 止损 | 仓位 |
|---|---|---|---|
| 正期望 + 样本足 + implied_stop 有值 | `E>0 ∧ n>=150 ∧ implied_stop≠None` | `implied_stop` | `R / implied_stop` |
| 正期望 + **样本不足** | `E>0 ∧ n<150` | `implied_stop`（有值时） | **0**（不投，仅观测） |
| **负期望** | `E<=0`（⇔ implied_stop=None） | 兜底：市场状态默认 | **0** |
| 凯利数据缺失 | 查库失败 | 兜底：市场状态默认 | 兜底：市场状态默认 |

**兜底值来源（`risk_manager.RiskManager.REGIME_CONFIGS`，实测）**：

| 市场状态 | 兜底止损 | 兜底仓位（强度 1.0 / 0.5） |
|---|---|---|
| BULL | −8% | 15.0% / 11.25% |
| SIDEWAYS | −5% | 10.0% / 7.5% |
| BEAR | −5% | 8.0% / 6.0% |

兜底时**沿用现有信号强度调整**（`position_size × (0.5 + strength×0.5)`，上限 20%），
即**凯利不可用 ⇒ 行为与今天完全一致**。

**「样本不足 ⇒ 仓位 0」** 沿用既有 `KellyGate` 语义（`evolution/allocator.py`
已实现「样本不足配额归零但保留在 active 里以便复活」）。

**仓位为 0 时止损仍照常计算并记录**（不省略）—— 理由：`stop_price` 是**观察字段**，
用户与 LLM 叙事都要看到「这个策略如果要做，止损该放哪」；
且未来样本补足后仓位会恢复，止损值应当连续可比。
「仓位 0」只影响 `size_pct` / `shares`。

**「负期望 ⇒ 仓位 0」** 是新规则：当前 10 个负期望策略（KDJ低位金叉 3908、
量价齐升 1397、均线突破 689、均线观察 688…）占凯利样本的 39%，若不禁用，
它们仍会被选股选中并按系统默认仓位买入。**这是「凯利驱动」最实质的行为改变。**

### 5.1 决策分布（实测，2026-12-08 干净样本 20191 行）

| source | 策略数 | 说明 |
|---|---|---|
| `kelly` | **5** | 高股息+低波防御、回调买入、震荡市精准回踩、动量突破、MACD金叉 |
| `negative_expectancy` | **10** | E<=0（⇔ implied_stop=None） |
| `sample_insufficient` | **2** | RSI超卖(n=85)、多均线突破(n=30) —— 正期望但 n<150 |

⇒ **仓位 > 0 的策略共 5 个**（不是「7 个正期望策略」—— 其中 2 个正期望策略
样本不足，被门槛挡住）；**仓位 = 0 的策略共 12 个**（10 负期望 + 2 样本不足）。

⚠️ 本节数字与初版规格有出入（初版写「7 个正期望 / 17 个仓位 0」）：
初版把「样本不足的策略」重复计入了两组，且没扣除它们同时是正期望的情况。
**决策表本身没变，是验收标准算错了。**

## 6. 验证结论（决定价值主张）

**重模拟（2026-12-08，干净样本 20191 行）**：把每条样本按「若当初按 implied_stop
设止损」重算收益：

| 策略 | 原均收益% | 新均收益% | 变化 |
|---|---|---|---|
| 高股息+低波防御 | +0.125 | +0.125 | −0.000 |
| 回调买入 | +0.219 | +0.219 | −0.000 |
| 震荡市精准回踩 | +0.015 | +0.015 | −0.000 |
| 动量突破 | +0.804 | +0.804 | −0.000 |
| MACD金叉 | +0.443 | +0.443 | +0.000 |
| RSI超卖 | +2.130 | +2.130 | −0.000 |
| 多均线突破 | +0.073 | +0.073 | −0.000 |

⇒ **implied_stop ≈ 历史实际止损 ⇒ 收益不变。**

⚠️ **所以本设计的价值主张不是「提高收益率」，而是「让止损/仓位反映每个策略的
真实风险结构」。** 动量突破从 17.89% 收窄到 8.88%（少扛 9pp 回撤）、
RSI超卖从 3.00% 放宽到 8.15%（少被早出局）—— 收益中性，风险结构调整。

⚠️ **重模拟方法的两处坑（实施时别踩）**：
1. 截断必须只作用于「实际出场价已在止损外」的样本（即中途真触发了止损）；
   无条件 `min(exit_price, buy*(1-stop))` 会给 target 出场样本凭空造亏损。
2. **`implied_stop is None` 的策略不参与**（负期望，止损回退）。

## 7. 架构

### 7.1 新模块 `kelly_sizing.py`（纯函数，无 IO）

```python
@dataclass(frozen=True)
class SizingDecision:
    strategy: str
    stop_width: Optional[float]     # 小数，0.0888 = 8.88%
    position_pct: Optional[float]   # 小数，0.131 = 13.1%
    risk_budget: float              # 实际用的风险预算
    source: str                     # "kelly" | "sample_insufficient" |
                                    # "negative_expectancy" | "fallback"
    reason: str                     # 给人看的一句话

def decide_sizing(params: Dict[str, KellyParams], strategy: str,
                  cfg: SizingConfig, fallback_stop: Optional[float] = None,
                  fallback_position: Optional[float] = None) -> SizingDecision
def wilson_lower_bound(wins: int, n: int, z: float = 1.96) -> float
```

**为什么独立模块**：`kelly.py` 是纯统计（p/b/l/E/f\*/稳定性），不应掺入仓位决策；
本模块只做「统计量 → 决策」的映射，单独可测。

### 7.2 接入点

| 位置 | 改动 |
|---|---|
| `config.py` | 新增 `KELLY_STOP_OVERRIDE`（已有，默认 False → **改 True**）、`KELLY_RISK_BUDGET=0.004`、`KELLY_SHRINK_WIN_RATE=True` |
| `plan_builder.py:262` | 现有覆盖逻辑改为调 `decide_sizing`；负期望/样本不足 ⇒ 仓位 0 |
| `plan_builder.py` 止损计算 | `stop = plan_price * (1 - stop_width)` |
| `evolution/allocator.py` | `KellyGate` 扩展：加 `negative_expectancy` 维度 |
| `export_json.py` | `stats` 里可加 `sizing` 块（可选，非必须） |

### 7.3 数据流

```
pick_outcomes (judged_only)
  → kelly.kelly_params()          # p/b/l/E/f*/stable/enough_samples/implied_stop
  → kelly_sizing.decide_sizing()   # stop_width + position_pct + source + reason
  → plan_builder                   # 写 stop_price / size_pct
```

## 8. 错误处理

- 查库失败 ⇒ `decide_sizing` 返回 `source="fallback"`，用市场状态默认。**不抛异常。**
- `implied_stop` 为 None ⇒ `source="negative_expectancy"`，仓位 0。
- `n < 150` ⇒ `source="sample_insufficient"`，仓位 0。
- 任一环节异常 ⇒ 兜底到现状（止损 + 仓位都按市场状态），
  **绝不因为凯利不可用而不出计划**（沿用规格 §6 降级原则）。

## 9. 测试

| 用例 | 断言 |
|---|---|
| `test_position_equals_risk_budget_over_stop` | 恒等式 `position × stop_width == R` |
| `test_position_never_uses_f_star` | 故意构造 f\*=17 的策略，仓位仍 < 20% |
| `test_negative_expectancy_gets_zero_position` | E<=0 ⇒ position_pct == 0 |
| `test_insufficient_samples_gets_zero_position` | n<150 ⇒ position_pct == 0 |
| `test_stop_width_matches_implied_stop` | stop_width == implied_stop |
| `test_fallback_when_kelly_unavailable` | 查库抛异常 ⇒ 走 fallback |
| `test_wilson_lower_bound_shrinks_more_for_small_n` | n 越小收缩越强 |
| `test_position_under_hard_cap` | 全部策略仓位 <= 20% |
| 端到端 | `plan_builder` 产出的 `stop_price` 与 `size_pct` 符合决策表 |

## 10. 与既有代码的关系

- `KELLY_STOP_OVERRIDE` **已存在**（`config.py:76`，默认 False），
  `plan_builder.py:262` 已有覆盖分支。本设计**启用它并扩展语义**。
- `KellyGate`（`evolution/allocator.py:22`）已有 `stable`/`enough_samples`，
  本设计**增加** `negative_expectancy`（= `implied_stop is None`）。
- `kelly.py` **不改**（纯统计模块保持纯粹）。
- 简报的 9 字段 payload **不改**（`f_star` 仍不进 payload）。

## 11. 风险

| 风险 | 缓解 |
|---|---|
| 负期望策略仓位归零 ⇒ 选股结果大幅变化 | 这是**有意的**；需在简报/日志里显式说明「负期望策略已禁用」 |
| 止损收窄（动量突破 17.89%→8.88%）⇒ 可能更早出局 | 重模拟显示收益中性（§6），但真实滑点/跳空未覆盖 ⇒ 先小范围验证 |
| 仓位由止损反推 ⇒ 止损变化会放大仓位变化 | 20% 硬上限保留；`R=0.4%` 下实测无一触顶 |
| Wilson 收缩改变 `p` ⇒ 与展示的胜率不一致 | 展示用原始点估计，内部用收缩值；文档写明 |

## 12. 分期

**第一期（本 spec）**：止损按策略 + 仓位由止损反推 + 负期望禁用 + 收缩。
**第二期（独立 spec）**：策略 × 市场状态分层统计。
