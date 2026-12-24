# research/scoring.py
"""上游文档 §7.2 的五维评分 + 覆盖度 + 分组排名。

⚠️ **不重归一化**：
    total    = Σ(维度权重 × 维度得分)
    coverage = Σ(维度权重 × 维度覆盖率)
不可得维度贡献 0 分 —— 它只是让 coverage 下降。
**缺一个维度绝不能让总分变高**（有测试锁）。

⚠️ 维度得分 = 该维度**可得子项**百分位排名的均值，归一到 0–100。
子项按策略间百分位排名归一，**不设绝对阈值** —— 上游 §7.2 说这个分
「用于同类候选策略排序，不代表未来收益概率」。

⚠️ coverage 只反映「数据不可得」，**不反映「数据被污染」**。
基本面策略的样本外被 2026-10-25 快照污染 ⇒ 那是污染，由门槛 1 的 PARTIAL
与 caveat 标签表达，不折进 coverage。

⚠️ 三个**恒不可得**的子项（行业分层 / 容量 / 概率校准）由
_ALWAYS_UNAVAILABLE 声明，**无论 ranks 里有没有都置为不可得** ——
它们的缺失是数据源问题，不是本次计算的问题。

⚠️ 方向的符号约定（与 metrics.max_drawdown 的真实返回值对齐）：
`metrics.max_drawdown` 是**负数**（-0.05 优于 -0.40）⇒ 它按数值是「越大越好」，
方向必须是 **+1**（计划里写 -1 是符号错误：那会把 -0.40 排得比 -0.05 更高）。
`recovery_days` / `turnover` / `cost` / `brier` / `log_loss` 才是真正的
「越小越好」⇒ -1。ranks 里的百分位是**原始值**的百分位（越大 → 越高），
方向翻转在 `_subitem_values` 里做。
"""
from __future__ import annotations

from typing import Dict, List, Optional

from research import thresholds as T

DIMENSION_IDS = (
    "oos_risk_adjusted",
    "stability",
    "drawdown",
    "calibration",
    "turnover_cost_capacity",
)

# 每个维度的子项：key → (方向)。方向 1 = 越大越好，-1 = 越小越好。
# ⚠️ max_drawdown 是负数 ⇒ 越接近 0 越大（-0.05 > -0.40）⇒ 方向 +1。
_SUBITEMS = {
    "oos_risk_adjusted": [("oos_excess", 1), ("oos_sharpe", 1)],
    "stability": [("year_win_rate", 1), ("regime_win_rate", 1),
                  ("industry_win_rate", 1)],
    "drawdown": [("max_drawdown", 1), ("sortino", 1), ("recovery_days", -1)],
    "calibration": [("brier", -1), ("log_loss", -1)],
    "turnover_cost_capacity": [("turnover", -1), ("cost", -1), ("capacity", 1)],
}

# 子项中文标签（页面不能显示裸字段名）
SUBITEM_LABELS = {
    "oos_excess": "样本外超额收益",
    "oos_sharpe": "样本外 Sharpe",
    "year_win_rate": "分年份胜率",
    "regime_win_rate": "分市场状态胜率",
    "industry_win_rate": "行业分层",
    "max_drawdown": "最大回撤",
    "sortino": "Sortino",
    "recovery_days": "回撤恢复天数",
    "brier": "Brier Score",
    "log_loss": "Log Loss",
    "turnover": "换手率",
    "cost": "交易成本",
    "capacity": "容量",
}

# 恒不可得的子项 → 原因。**这些缺失是数据源问题**，与本次计算无关。
_ALWAYS_UNAVAILABLE = {
    "industry_win_rate": "行业分类 0/331",
    "capacity": "无市值字段",
    "brier": "无预测模型（上游文档 §8）",
    "log_loss": "无预测模型（上游文档 §8）",
}

# 整个维度不可得时的说明
_DIM_UNAVAILABLE = {
    "oos_risk_adjusted": ("无样本外结果", "补足已判定样本 + index_prices 基准"),
    "calibration": ("无预测模型（上游文档 §8，第二期）", "概率模型 + 独立校准集"),
}


def percentile_ranks(values: Dict[str, Optional[float]]) -> Dict[str, float]:
    """把一组数值转成 0–100 的百分位排名。**None 会被跳过**。只有一个值时给 50。

    百分位基于**原始值**（越大 → 越高）；「越小越好」的翻转由
    `_subitem_values` 按方向做。

    ⚠️ 并列的值必须拿**同一个**百分位（用平均名次）—— 否则两个指标完全相同的
    策略会因为 dict 顺序一个拿 0 一个拿 100，排名变成任意的。
    """
    usable = {k: v for k, v in (values or {}).items() if v is not None}
    if not usable:
        return {}
    if len(usable) == 1:
        return {k: 50.0 for k in usable}
    ordered = sorted(usable.items(), key=lambda kv: kv[1])
    n = len(ordered)
    out = {}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and ordered[j + 1][1] == ordered[i][1]:
            j += 1
        pct = round(((i + j) / 2.0) / (n - 1) * 100.0, 1)
        for k in range(i, j + 1):
            out[ordered[k][0]] = pct
        i = j + 1
    return out


def _subitem_values(dim: str, ranks: Dict[str, Dict[str, float]],
                    sid: str) -> Dict[str, Optional[float]]:
    """取某策略在某维度下的各子项排名分（None = 不可得）。"""
    out: Dict[str, Optional[float]] = {}
    for name, direction in _SUBITEMS[dim]:
        if name in _ALWAYS_UNAVAILABLE:
            out[name] = None          # 恒不可得，与 ranks 无关
            continue
        r = (ranks.get(name) or {}).get(sid)
        if r is None:
            out[name] = None
        else:
            out[name] = r if direction == 1 else round(100.0 - r, 1)
    return out


def score_one(metrics: Dict, ranks: Dict[str, Dict[str, float]], sid: str) -> Dict:
    """给单个策略打分。

    metrics 是该策略的原始指标字典（保留为契约参数 —— 分值只吃 ranks，
    原始值经 `percentile_ranks` 归一后才进入评分）；ranks 是
    「子项名 → {策略id: 百分位}」；sid 是该策略的 id。
    """
    dimensions: List[Dict] = []
    total = 0.0
    coverage = 0.0
    for dim in DIMENSION_IDS:
        weight = T.SCORE_WEIGHTS[dim]
        subs = _subitem_values(dim, ranks, sid)
        avail = {k: v for k, v in subs.items() if v is not None}
        missing = [k for k, _ in _SUBITEMS[dim] if k not in avail]
        # 页面（Task 10 的 JS）用 unavailable_sub[0] 去查 unavailable_reason
        # ⇒ 两者必须同一套 label（与 gates.py 的 unavailable_sub 约定一致）。
        missing_labels = [SUBITEM_LABELS[k] for k in missing]
        sub_total = len(_SUBITEMS[dim])
        sub_cov = len(avail) / sub_total if sub_total else 0.0
        unavailable_reason = {
            SUBITEM_LABELS[k]: _ALWAYS_UNAVAILABLE[k]
            for k in missing if k in _ALWAYS_UNAVAILABLE
        }
        if not avail:
            reason, needs = _DIM_UNAVAILABLE.get(
                dim, ("该维度全部子项不可得", "补齐数据后重算"))
            dimensions.append({
                "id": dim, "weight": weight, "score": None, "coverage": 0.0,
                "reason": reason, "needs": needs,
                "unavailable_sub": missing_labels,
                "unavailable_reason": unavailable_reason,
            })
            continue
        dim_score = round(sum(avail.values()) / len(avail), 1)
        total += weight * dim_score
        coverage += weight * sub_cov
        dimensions.append({
            "id": dim, "weight": weight, "score": dim_score,
            "coverage": round(sub_cov, 4),
            "reason": None, "needs": None,
            "unavailable_sub": missing_labels,
            "unavailable_reason": unavailable_reason,
            "sub_scores": avail,
        })
    return {
        "total": round(total, 1),
        "coverage": round(coverage, 4),
        "dimensions": dimensions,
    }


def score_all(metrics_by_sid: Dict[str, Dict],
               raw_by_subitem: Dict[str, Dict[str, Optional[float]]],
               eligible: Optional[Dict[str, bool]] = None,
               sample_counts: Optional[Dict[str, int]] = None) -> Dict[str, Dict]:
    """给所有策略打分并排名。

    raw_by_subitem: {"oos_excess": {"s1": 0.02, "s2": None}, ...}
    —— None 表示该策略该子项不可得，会被 percentile_ranks 跳过。

    sample_counts: 可选的 {sid: 已判定样本数} —— 同分时的第二排序键（spec §8.3 第 4 条）。

    eligible: 可选的 {sid: bool} 门槛资格（spec §8.3 **第 1 条：先按门槛**）。
    只有 eligible=true 的策略才进排名；False 的 rank 恒为 None，且**不占名额**
    （同组其余策略的名次顺延，不会留下空号）。缺省 None ⇒ 全部视为有资格，
    只做纯评分层的调用方（测试/工具）不受影响。
    """
    ranks = {name: percentile_ranks(vals) for name, vals in raw_by_subitem.items()}
    out = {}
    for sid, metrics in metrics_by_sid.items():
        res = score_one(metrics, ranks, sid)
        res["coverage_group"] = coverage_group(res["coverage"])
        out[sid] = res
    # 分组内排名：不同覆盖度的总分不可直接比；coverage==0 没有有效总分
    # ⇒ 不参与排名，rank 明确为 None（评分层契约，输出层不再补救）。
    for sid in out:
        out[sid]["rank"] = None
    for group in {v["coverage_group"] for v in out.values()}:
        members = [s for s, v in out.items()
                   if v["coverage_group"] == group and v["coverage"] > 0
                   and (eligible is None or eligible.get(s, False))]
        # 同分时按「已判定样本数」多者更可信（spec §8.3 第 4 条）；再按 id 兜底
        members.sort(key=lambda s: (-out[s]["total"],
                                    -(sample_counts or {}).get(s, 0), s))
        for i, sid in enumerate(members, 1):
            out[sid]["rank"] = i
    return out


def coverage_group(coverage: float) -> str:
    """按覆盖度分组（边界按 MAX_POSSIBLE_COVERAGE 校准）。"""
    return T.coverage_group(coverage)
