"""把凯利统计量映射成「止损宽度 + 仓位」决策（纯函数，无 IO）。

为什么单独成模块：`kelly.py` 是纯统计（p/b/l/E/f*/稳定性），不该掺入仓位决策。
本模块只做「统计量 -> 决策」的映射，单独可测、无副作用。

⚠️ **f* 故意不参与**（见规格 §3）：当前 b/l 只有 2.5%-10.5%，
凯利理论仓位会到 1721%（RSI超卖 f*=17.21），印出来必被误读成「满仓」。
仓位改由「风险预算 / 止损宽度」得出 => 与 f* 的量级无关。
"""
import re
from dataclasses import dataclass
from typing import Dict, Optional

from kelly import KellyParams


@dataclass(frozen=True)
class SizingConfig:
    risk_budget: float = 0.004       # 单笔风险预算（占总资金）
    max_position: float = 0.20       # 仓位硬上限（与 risk_manager 一致）
    min_samples: int = 150           # 样本不足门槛（与 KellyConfig 一致）
    shrink_win_rate: bool = True     # 是否启用 Wilson 收缩（当前仅 shrink_gate 用它）
    shrink_gate: bool = False        # 收缩后的期望是否也用来**否决开仓**


@dataclass(frozen=True)
class SizingDecision:
    strategy: str
    stop_width: Optional[float]      # 小数，0.0888 = 8.88%（**实际用于止损**的宽度）
    position_pct: Optional[float]    # 小数，0.131 = 13.1%
    risk_budget: float
    source: str                      # kelly / sample_insufficient /
                                     # negative_expectancy / fallback
    reason: str
    kelly_stop: Optional[float] = None   # 凯利反推的止损宽度；凯利不可用时 None

    # ⚠️ stop_width 与 kelly_stop 的区别（别混）：
    #   kelly_stop  = 凯利口径算出来的止损宽度（负期望策略为 None）
    #   stop_width  = **实际用于止损价**的宽度 —— 凯利不可用时是市场状态兜底值
    # 「凯利不可用」时 stop_width 有值但 kelly_stop 是 None；
    # 把兜底值当凯利值记录会让「凯利没数据」看起来像「凯利给了个 8%」。


def wilson_lower_bound(wins: int, n: int, z: float = 1.96) -> float:
    """Wilson 置信区间下界（胜率的贝叶斯收缩近似）。

    p 是点估计，对仓位极度敏感（p 变 1pp => f* 变 ~24%）。
    样本越少 => 下界离点估计越远 => 小样本策略自动更保守。
    """
    if n <= 0:
        return 0.0
    phat = wins / n
    denom = 1.0 + z * z / n
    centre = phat + z * z / (2 * n)
    margin = z * ((phat * (1 - phat) / n + z * z / (4 * n * n)) ** 0.5)
    return max(0.0, (centre - margin) / denom)


def shrunk_win_rate(p: KellyParams, z: float = 1.96) -> float:
    """收缩后的胜率（只用于仓位缩放，不用于展示）。"""
    if p.n <= 0:
        return p.p
    wins = int(round(p.p * p.n))
    return wilson_lower_bound(wins, p.n, z)


def shrunk_expectancy(p: KellyParams, z: float = 1.96) -> float:
    """用收缩后的胜率重算期望。"""
    ps = shrunk_win_rate(p, z)
    return ps * p.b - (1.0 - ps) * p.l


def normalize_strategy(name: Optional[str]) -> Optional[str]:
    """把策略名的**变体标记**去掉，还原成凯利统计里的基础策略名。

    ⚠️ 为什么需要这个（2026-12-09 实测发现）：
    pick_history.build_top_winrate_picks 会给策略名加交易次数后缀 ——
    「量价齐升（35次）」、「KDJ低位金叉（8次）」。
    这些**不是新策略**，只是同一个策略的另一种榜单位置。

    不做归一化的后果很隐蔽：变体名在凯利统计里查不到 ⇒ 走 fallback ⇒
    **负期望策略的变体绕过了「仓位 0」的禁令**，仍按旧槽位比例建仓。
    实测今日榜上 3 个变体名全部走了 fallback，其中 2 个是负期望策略。

    只剥离末尾的「（...次）」，不动其它内容（策略名本身可能含括号）。
    """
    if not name:
        return None
    s = str(name).strip()
    m = re.match(r"^(.*)（[^（）]*次）$", s)
    return m.group(1).strip() if m else s


def _lookup(params: Dict[str, KellyParams], strategy: str) -> Optional[KellyParams]:
    """按策略名取凯利参数；先精确匹配，再试归一化后的基础名。"""
    if not params:
        return None
    hit = params.get(strategy)
    if hit is not None:
        return hit
    base = normalize_strategy(strategy)
    if base and base != strategy:
        return params.get(base)
    return None


def decide_sizing(params: Dict[str, KellyParams], strategy: str,
                  cfg: SizingConfig,
                  fallback_stop: Optional[float] = None,
                  fallback_position: Optional[float] = None) -> SizingDecision:
    """决定某策略的止损宽度与仓位。

    决策表（规格 §5）：
      E>0 & n>=min & implied_stop != None => kelly：止损=implied_stop，仓位=R/stop
      E>0 & n<min                         => sample_insufficient：仓位 0
      E<=0（<=> implied_stop=None）       => negative_expectancy：仓位 0，止损用兜底
      查不到该策略                         => fallback：止损/仓位都用兜底

    ⚠️ 「仓位 0 时止损仍照常记录」—— stop_width 是**观察字段**，
    用户与 LLM 叙事都要看到「这个策略如果要做，止损该放哪」。

    ⚠️ **Wilson 收缩默认不参与仓位**，只作为可选的「否决门」（`shrink_gate=False`）。
    实测（2026-12-08，干净样本 20191 行）两条用法都不可用：

    1. **当否决门太激进**：收缩把 **7 个正期望策略里的 3 个**翻成负期望 ——
       震荡市精准回踩（E=+0.015%，本就贴着 0）、MACD金叉（n=168）、多均线突破（n=30）。
    2. **当仓位缩放因子太不稳定**：`E_shr/E` 的**分母趋零**（E 本身贴近 0）⇒
       比值剧烈跳变。实测缩放系数只有 0.22~0.43，仓位被压到 1.8%~8.3%，
       与规格验收的 4.5%~13.1% 差很远，且不可复现（E 的微小噪声就翻转系数）。

    ⇒ **仓位恒为 R/stop_width**（恒等式成立、规格验收值成立）；
    收缩本想解决的「小样本过度自信」改由**样本量门槛**（n<150 ⇒ 仓位 0）承担，
    那条判据更稳健且已在用。
    """
    p = _lookup(params, strategy)
    if p is None or p.implied_stop is None:
        negative = p is not None and p.expectancy <= 0
        if fallback_stop is None:
            return SizingDecision(strategy, None, 0.0, cfg.risk_budget,
                                  "fallback", "凯利数据不可用且无兜底值，不建仓",
                                  kelly_stop=None)
        if negative:
            # 负期望 => 仓位 0（规格 §5）。兜底**只用来填止损**（观察字段），
            # 不用来定仓位 —— 否则「负期望却照买」就失去了禁用意义。
            return SizingDecision(strategy, fallback_stop, 0.0, cfg.risk_budget,
                                  "negative_expectancy", "负期望策略，不宜开仓",
                                  kelly_stop=None)
        return SizingDecision(
            strategy, fallback_stop,
            fallback_position if fallback_position is not None else 0.0,
            cfg.risk_budget, "fallback", "凯利数据不可用，沿用兜底",
            kelly_stop=None,
        )

    stop_width = p.implied_stop
    if p.n < cfg.min_samples:
        return SizingDecision(strategy, stop_width, 0.0, cfg.risk_budget,
                              "sample_insufficient",
                              "样本量不足 %d < %d，先观察" % (p.n, cfg.min_samples),
                              kelly_stop=stop_width)

    if cfg.shrink_gate and shrunk_expectancy(p) <= 0:
        return SizingDecision(strategy, stop_width, 0.0, cfg.risk_budget,
                              "negative_expectancy",
                              "收缩后期望非正，不宜开仓",
                              kelly_stop=stop_width)
    if p.expectancy <= 0:
        return SizingDecision(strategy, stop_width, 0.0, cfg.risk_budget,
                              "negative_expectancy",
                              "期望非正，不宜开仓",
                              kelly_stop=stop_width)

    # 仓位 = 风险预算 / 止损宽度（规格 §4.2）
    # ⚠️ 绝不改成 f* 的函数：f* 在本系统量级失真（实测 RSI超卖 f*=17.2），
    #    且会让「单笔风险恒等于 R」这条恒等式失效。
    position = (cfg.risk_budget / stop_width) if stop_width > 0 else 0.0
    position = min(position, cfg.max_position)
    return SizingDecision(strategy, stop_width, position, cfg.risk_budget,
                          "kelly", "凯利反推：止损 %.2f%%，仓位 %.2f%%" % (
                              stop_width * 100, position * 100),
                          kelly_stop=stop_width)
