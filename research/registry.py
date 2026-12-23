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
from typing import Dict, List, Optional, Tuple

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
    """规范名 → 原始名列表（页面展示「这个规范名由哪些原始名聚合而来」）。"""
    out: Dict[str, List[str]] = {}
    for raw in raw_names:
        out.setdefault(normalize(raw), []).append(raw)
    return out


def factor_sets() -> Dict[str, list]:
    """多因子策略 id → 其 FactorConfig 列表。

    用于**常量（死）因子检测** —— 见 research/factors.py。
    ⚠️ 必须用策略自己的 FactorConfig（含真实的 weight 与 get_value），
    不能自己另列一份因子名单 —— 那会与代码漂移。

    ⚠️ 只覆盖 **2 个**多因子策略：「林园多因子」没有 FactorConfig ——
    `MULTI_FACTOR_STRATEGIES` 里的 `linyuan` 是 LinYuanRunner（规则选股器），
    不是因子列表，天然没有死因子可检。
    只捕 ImportError（模块不存在/未安装）；语法错误等其他异常直接抛出，
    不静默吞掉。
    """
    out: Dict[str, list] = {}
    try:
        from strategies.dividend_multi_factor import DIVIDEND_FACTORS
    except ImportError:
        pass
    else:
        out["dividend_lowvol_defensive"] = DIVIDEND_FACTORS
    try:
        from strategies.pharma_multi_factor import PHARMA_FACTORS
    except ImportError:
        pass
    else:
        out["pharma_quality_value"] = PHARMA_FACTORS
    return out
