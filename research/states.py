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
