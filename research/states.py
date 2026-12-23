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
from typing import Dict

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

    ctx 需要的键：
      registered / has_picks / backtested / oos_validated / oos_failed: bool
      live_samples / live_judged: int
      live_win_rate: Optional[float]
      active / degraded / data_anomaly: bool
      min_live / rollback_drop / promotion_win_rate: float
    """
    if not ctx.get("registered"):
        return StateResult("REJECTED", "策略不在注册表中", {"registered": 0})

    if ctx.get("data_anomaly"):
        return StateResult(
            "SUSPENDED", "数据质量异常，策略暂停",
            {"data_anomaly": 1, "live_samples": int(ctx.get("live_samples") or 0)})

    live = int(ctx.get("live_samples") or 0)
    judged = int(ctx.get("live_judged") or 0)
    win_rate = ctx.get("live_win_rate")
    min_live = ctx.get("min_live", 20)

    if ctx.get("degraded"):
        return StateResult(
            "DEGRADED", "前向表现跌破衰减阈值",
            {"live_win_rate": win_rate if win_rate is not None else 0.0,
             "rollback_drop": float(ctx.get("rollback_drop", 0.05))})

    if ctx.get("active"):
        return StateResult(
            "ACTIVE", "在冠军配置的激活名单中",
            {"live_samples": live, "live_win_rate":
                win_rate if win_rate is not None else 0.0})

    if judged >= min_live and win_rate is not None:
        return StateResult(
            "PAPER_TRADING", f"前向 {judged} 个已判定样本，胜率 {win_rate:.1%}",
            {"live_samples": live, "live_judged": judged, "live_win_rate": win_rate,
             "min_live": min_live})

    if ctx.get("oos_validated"):
        return StateResult("OOS_VALIDATED", "滚动样本外验证通过",
                           {"oos_validated": 1})

    # ⚠️ 「还没做 OOS」≠「OOS 做了没过」—— 必须有显式的 oos_failed。
    # 原稿把「backtested 且 oos_validated=False」直接判 REJECTED，
    # 与 test_backtested_state 冲突（同一个 ctx 要求两个状态）。
    if ctx.get("oos_failed"):
        return StateResult("REJECTED", "样本外验证未通过", {"oos_failed": 1})

    if ctx.get("backtested"):
        return StateResult("BACKTESTED", "有回测结果，尚未做样本外验证",
                           {"backtested": 1, "live_judged": judged})

    if ctx.get("has_picks"):
        return StateResult("BACKTESTED", "有选股记录但无回测结果",
                           {"has_picks": 1})

    return StateResult("DISCOVERED", "已注册，尚未产出选股", {"registered": 1})
