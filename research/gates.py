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
from typing import Dict, Iterator, List, Optional

GATE_IDS = (
    "data_quality",
    "oos_economic",
    "no_single_dependency",
    "param_robustness",
    "capacity_turnover",
    "no_unexplained_anomaly",
)

VALID_RESULTS = ("PASS", "FAIL", "PARTIAL", "UNAVAILABLE")


@dataclass
class GateResult:
    id: str
    result: str                      # PASS | FAIL | PARTIAL | UNAVAILABLE
    reason: Optional[str] = None
    needs: Optional[str] = None
    unavailable_sub: List[str] = field(default_factory=list)
    evidence: Dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.result not in VALID_RESULTS:
            raise ValueError(f"未知的门槛结果: {self.result!r}")


@dataclass
class GateReport:
    gates: List[GateResult] = field(default_factory=list)

    def __iter__(self) -> Iterator[GateResult]:
        """测试与调用方按 ``for g in report`` 遍历六项门槛。"""
        return iter(self.gates)

    def by_id(self, gid: str) -> GateResult:
        for g in self.gates:
            if g.id == gid:
                return g
        raise KeyError(gid)

    @property
    def eligible(self) -> bool:
        """**只有 FAIL 排除**；不是完整六项的报告不可排名。"""
        if len(self.gates) != len(GATE_IDS):
            return False
        if {g.id for g in self.gates} != set(GATE_IDS):
            return False
        return not any(g.result == "FAIL" for g in self.gates)

    def summary(self) -> Dict:
        c = {"pass": 0, "fail": 0, "partial": 0, "unavailable": 0}
        for g in self.gates:
            key = g.result.lower()
            c[key] = c.get(key, 0) + 1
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
    data_quality_ok = ctx.get("data_quality_ok")
    fundamental = ctx.get("fundamental_strategy")
    if data_quality_ok is None:
        g.append(GateResult("data_quality", "UNAVAILABLE",
                            reason="数据质量检查未执行",
                            needs="补足数据质量与时点检查结果（data_quality_ok）"))
    elif not data_quality_ok:
        g.append(GateResult("data_quality", "FAIL",
                            reason="行情数据质量或时点检查未通过",
                            needs="修复行情缺口与复权口径混用"))
    elif fundamental is None:
        g.append(GateResult("data_quality", "UNAVAILABLE",
                            reason="未说明策略是否依赖基本面因子",
                            needs="声明策略类型（fundamental_strategy）"))
    elif fundamental:
        g.append(GateResult(
            "data_quality", "PARTIAL",
            reason="基本面因子无 available_at/公告日，时点不可验证",
            needs="财务公告日时点化（fundamentals 带 available_at）",
            unavailable_sub=["基本面时点"]))
    else:
        g.append(GateResult("data_quality", "PASS",
                            evidence={"kind": "纯行情因子"}))

    # 2) 扣成本后封存样本外有经济意义
    excess, thr = ctx.get("oos_excess"), ctx.get("oos_threshold")
    if excess is None:
        g.append(GateResult("oos_economic", "UNAVAILABLE",
                            reason="无样本外结果（样本不足或基准缺失）",
                            needs="补足已判定样本 + index_prices 基准"))
    elif thr is None:
        g.append(GateResult("oos_economic", "UNAVAILABLE",
                            reason="样本外超额收益阈值不可得",
                            needs="设定 oos_threshold（超额收益阈值）"))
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
                            evidence={"param_robust": True}))
    else:
        g.append(GateResult("param_robustness", "FAIL",
                            reason="参数扰动后结论翻转（调用方判定）"))

    # 5) 组合容量与换手可行
    turn, limit = ctx.get("turnover"), ctx.get("turnover_limit")
    cap = ctx.get("capacity")
    if turn is None:
        g.append(GateResult("capacity_turnover", "UNAVAILABLE",
                            reason="换手率不可得", needs="补足调仓记录"))
    elif limit is None:
        g.append(GateResult("capacity_turnover", "UNAVAILABLE",
                            reason="换手率上限不可得",
                            needs="目标资金规模的换手上限",
                            evidence={"turnover": turn}))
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
    anomaly = ctx.get("anomaly")
    if anomaly is None:
        g.append(GateResult("no_unexplained_anomaly", "UNAVAILABLE",
                            reason="未提供回测异常检查结果",
                            needs="人工复核并标记是否存在未解释异常（anomaly）"))
    elif anomaly:
        g.append(GateResult("no_unexplained_anomaly", "FAIL",
                            reason="存在未解释的重大回测异常"))
    else:
        g.append(GateResult("no_unexplained_anomaly", "PASS"))

    return GateReport(gates=g)
