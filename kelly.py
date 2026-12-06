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
    """单个策略的凯利参数。b/l/expectancy 均为小数（0.05 = +5%）。

    ⚠️ f_star / f_star_adj 的哨兵约定：当 b == 0（一次没赢）或 l == 0（一次没输）
    时 f* 无定义，取 0.0。此时可交易性由 expectancy 的符号与
    implied_stop is None 表达，**不要**用 f_star 的正负判断该不该交易。
    """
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


def _split(samples: List[Dict]):
    """把样本切成（盈利侧, 亏损侧）。outcome_pct > 0 为盈利，<= 0 为亏损。"""
    wins = [s for s in samples if float(s["outcome_pct"]) > 0]
    losses = [s for s in samples if float(s["outcome_pct"]) <= 0]
    return wins, losses


def _pbl(samples: List[Dict]):
    """返回 (p, b, l)。b/l 为正数幅度；某侧为空时对应值为 0.0。"""
    n = len(samples)
    if not n:
        return 0.0, 0.0, 0.0
    wins, losses = _split(samples)
    p = len(wins) / n
    b = sum(float(s["outcome_pct"]) for s in wins) / len(wins) if wins else 0.0
    l = (sum(abs(float(s["outcome_pct"])) for s in losses) / len(losses)
         if losses else 0.0)
    return p, b, l


def _expectancy(samples: List[Dict]) -> float:
    """一组样本的每笔期望收益 E = p*b - (1-p)*l。"""
    if not samples:
        return 0.0
    p, b, l = _pbl(samples)
    return p * b - (1.0 - p) * l


def implied_stop(p: float, b: float, cfg: KellyConfig,
                 l: Optional[float] = None) -> Optional[float]:
    """反推止损幅度 l*：使凯利最优仓位恰好等于 risk_per_trade / half_kelly。

    解方程：p/l* - (1-p)/b = r/k  =>  l* = p / (r/k + (1-p)/b)

    ⚠️ f* 对 l 单调递减 —— l* 越大表示「要达到目标仓位，止损需要放得更宽」。

    返回 None 的两种情况：
      1. 输入退化（p <= 0 或 b <= 0）—— 公式无定义；
      2. 传入 l 且该策略期望非正（p*b - (1-p)*l <= 0）—— 负期望策略
         无论止损设多宽都不该开仓（规格 §4.2 / §6「UI 标无正期望」）。

    注意：只传 (p, b) 时公式恒有正解，返回的 l* 仅代表「数学上的止损宽度」，
    不含「该不该交易」的判断 —— 后者由调用方结合 expectancy 决定。
    """
    if p <= 0 or b <= 0:
        return None
    if l is not None and p * b - (1.0 - p) * l <= 0:
        return None
    q = 1.0 - p
    target = (cfg.risk_per_trade / cfg.half_kelly) if cfg.half_kelly > 0 else 0.0
    denom = target + q / b
    if denom <= 0:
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
        p, b, l = _pbl(samples)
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

        out[strategy] = KellyParams(
            strategy=strategy, n=n, p=p, b=b, l=l,
            expectancy=expectancy, f_star=f_star, f_star_adj=f_adj,
            enough_samples=(n >= cfg.min_samples),
            stable=_is_stable(samples),
            implied_stop=implied_stop(p, b, cfg, l),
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
