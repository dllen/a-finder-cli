"""策略 × 市场状态 的**分层**凯利统计（第二期）。

第一期（`kelly.py` + `kelly_sizing.py`）按**策略**分层。本模块再按**市场状态**分层。

## 为什么分层有价值（实测，真实沪深300 指数口径）

同一策略跨 regime 的期望差可达 2.7 个百分点且符号翻转：

| 策略 | regime | n | 胜率 | E |
|---|---|---|---|---|
| 动量突破 | bull | 884 | 47.7% | **+1.349%** |
| 动量突破 | bear | 104 | 43.3% | **−1.372%** |
| 回调买入 | bull | 1068 | 45.6% | **+1.061%** |
| 回调买入 | bear | 596 | 41.9% | **−0.326%** |

⇒ 分层后可以做到「熊市不给动量突破仓位」—— 这是策略层做不到的。

## ⚠️ 三条硬约束（改动前先读）

1. **分层样本不足必须降级到策略层**，不是拒绝给值。
   实测 51 层里只有 20 层达到 n>=150（KELLY_MIN_SAMPLES）。
2. **降级必须显式可见** —— 返回值里带 source 与 reason，
   否则事后无法解释「这单的止损为什么这么宽」。
3. **市场状态口径与选股口径不同**（见 market_regime_daily 迁移注释）。
   本模块**只**读 market_regime_daily 表，**不**自己算 regime。

本模块无 IO、无 DB 依赖（与 kelly.py 同构）。
"""

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from kelly import KellyConfig, KellyParams, kelly_params
from kelly_sizing import SizingConfig, SizingDecision, decide_sizing

# 层键分隔符：用不会出现在策略名里的字符，避免拼接歧义
# （策略名可能含各种括号/中文，不能用 | 或 /）。
SEP = chr(0)


def layer_key(strategy: str, regime: str) -> str:
    """层键 = strategy + SEP + regime。"""
    return strategy + SEP + regime


def split_layer_key(key: str) -> Tuple[str, str]:
    """层键 -> (strategy, regime)。"""
    strategy, _, regime = key.partition(SEP)
    return strategy, regime


@dataclass(frozen=True)
class StratifiedParams:
    """某个 (策略, 市场状态) 层的凯利参数。

    n 为该层的样本量；strategy_n 是策略的总样本量（用于判断降级）。
    """

    strategy: str
    regime: str
    n: int
    strategy_n: int
    p: float
    b: float
    l: float
    expectancy: float
    implied_stop: Optional[float]
    enough_samples: bool

    def to_kelly_params(self) -> KellyParams:
        """转成 KellyParams（供 decide_sizing 复用）。

        ⚠️ f_star 在这里**填 0.0** —— 它不参与任何决策路径
        （规格 §3），随手算一个反而会误导。
        """
        return KellyParams(
            strategy=self.strategy,
            n=self.n,
            p=self.p,
            b=self.b,
            l=self.l,
            expectancy=self.expectancy,
            f_star=0.0,
            f_star_adj=0.0,
            enough_samples=self.enough_samples,
            stable=True,          # 分层后不再做前后半段稳定性判定
            implied_stop=self.implied_stop,
        )


def _regime_of(row: Dict, regime_by_date: Dict[str, str]) -> Optional[str]:
    """取样本所属的市场状态。取不到（该日没落表）⇒ None。

    ⚠️ **不能猜** —— 猜错会让样本归到错误的层，
    那比分层不可用更糟（分层不可用会降级，猜错不会）。
    """
    return regime_by_date.get(str(row.get("date") or ""))


def stratified_params(rows: List[Dict],
                      regime_by_date: Dict[str, str],
                      cfg: KellyConfig,
                      min_samples: Optional[int] = None) -> Dict[str, StratifiedParams]:
    """按 (策略, 市场状态) 分层算 p/b/l/E/implied_stop。

    rows 用 kelly.kelly_params 同样的格式（需要 date/strategy/outcome_pct/win）。
    regime_by_date 是 {date: regime} —— 来自 market_regime_daily 表。

    返回 {layer_key: StratifiedParams}。
    **取不到 regime 的样本被丢弃**（不进任何层）。
    """
    if min_samples is None:
        min_samples = cfg.min_samples

    buckets: Dict[str, List[Dict]] = {}
    for r in rows:
        if r.get("win") is None or r.get("outcome_pct") is None:
            continue
        rg = _regime_of(r, regime_by_date)
        if rg is None:
            continue
        buckets.setdefault(layer_key(str(r.get("strategy") or ""), rg), []).append(r)

    out: Dict[str, StratifiedParams] = {}
    for key, samples in buckets.items():
        strategy, regime = split_layer_key(key)
        p = kelly_params(samples, cfg).get(strategy)
        if p is None:
            continue
        out[key] = StratifiedParams(
            strategy=strategy,
            regime=regime,
            n=p.n,
            strategy_n=0,          # 回填
            p=p.p,
            b=p.b,
            l=p.l,
            expectancy=p.expectancy,
            implied_stop=p.implied_stop,
            enough_samples=(p.n >= min_samples),
        )
    return out


def fill_strategy_totals(strat: Dict[str, StratifiedParams],
                          strategy_level: Dict[str, KellyParams]) -> Dict[str, StratifiedParams]:
    """回填每层的 strategy_n（该策略的总样本量）。

    ⚠️ **必须回填** —— 否则无法判断「分层样本是否够」。
    """
    out: Dict[str, StratifiedParams] = {}
    for key, layer in strat.items():
        sp = strategy_level.get(layer.strategy)
        total = sp.n if sp is not None else 0
        out[key] = StratifiedParams(
            strategy=layer.strategy, regime=layer.regime, n=layer.n,
            strategy_n=total, p=layer.p, b=layer.b, l=layer.l,
            expectancy=layer.expectancy, implied_stop=layer.implied_stop,
            enough_samples=layer.enough_samples,
        )
    return out


def decide_stratified(strategy: str,
                      regime: str,
                      strat: Dict[str, StratifiedParams],
                      strategy_level: Dict[str, KellyParams],
                      cfg: SizingConfig,
                      fallback_stop: Optional[float] = None,
                      fallback_position: Optional[float] = None) -> SizingDecision:
    """分层的止损 + 仓位决策（带降级）。

    决策表（规格 §7）：

    | (strategy, regime) 情形 | 止损 | 仓位 |
    |---|---|---|
    | 分层样本足且 E>0 | 分层 implied_stop | R / 分层 implied_stop |
    | 分层样本足但 E<=0 | 兜底 | **0**（禁用） |
    | 分层样本不足 | **降级到策略层** | 同策略层 |
    | 策略层也不可用 | 兜底 | 兜底 |

    ⚠️ **降级时用策略层的结果**（第一期已上线的口径），
    不是「拒绝给值」—— 否则分层样本不足的策略就完全没法交易了。
    """
    key = layer_key(strategy, regime)
    layer = strat.get(key)

    if layer is not None and layer.enough_samples:
        # 分层样本足 —— 直接用分层结果
        decision = decide_sizing({strategy: layer.to_kelly_params()},
                                 strategy, cfg,
                                 fallback_stop=fallback_stop,
                                 fallback_position=fallback_position)
        if decision.source != "fallback":
            # kelly / negative_expectancy / sample_insufficient 都算分层生效
            return decision
        # fallback：分层数据异常，往下降级

    # 降级到策略层
    sp = strategy_level.get(strategy)
    if sp is None:
        return decide_sizing({}, strategy, cfg,
                             fallback_stop=fallback_stop,
                             fallback_position=fallback_position)

    decision = decide_sizing({strategy: sp}, strategy, cfg,
                             fallback_stop=fallback_stop,
                             fallback_position=fallback_position)
    if decision.source == "kelly":
        # 标注「已降级」—— 事后能解释「这单的止损是策略级而非分层」
        return SizingDecision(
            strategy=decision.strategy,
            stop_width=decision.stop_width,
            position_pct=decision.position_pct,
            risk_budget=decision.risk_budget,
            source="strategy_fallback",
            reason=("分层样本不足，降级到策略层（%s）" % decision.reason),
            kelly_stop=decision.kelly_stop,
        )
    return decision


def layer_summary(strat: Dict[str, StratifiedParams],
                  min_samples: int) -> Dict[str, int]:
    """分层覆盖度摘要：{source: 层数}。

    source 取值："usable"（n>=门槛）、"thin"（样本不足）、"total"。
    """
    usable = sum(1 for v in strat.values() if v.enough_samples)
    return {"total": len(strat), "usable": usable, "thin": len(strat) - usable}
