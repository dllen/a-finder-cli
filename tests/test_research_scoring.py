"""评分与覆盖度。**不重归一化** —— 缺维度不会让总分变高。"""
import pytest

from research import thresholds as T
from research.scoring import (DIMENSION_IDS, SUBITEM_LABELS, _SUBITEMS,
                              coverage_group, percentile_ranks, score_all,
                              score_one)

# 可得子项 → 该策略的百分位排名。恒不可得的子项（行业分层 / 容量 /
# 概率校准）**不出现在 ranks 里**，实现必须自己把它们置为不可得。
AVAILABLE = ("oos_excess", "oos_sharpe", "year_win_rate", "regime_win_rate",
             "max_drawdown", "sortino", "recovery_days", "turnover", "cost")


def _metrics(**kw):
    base = {
        "oos_excess": 0.02,
        "oos_sharpe": 0.5,
        "year_win_rate": 0.5,
        "regime_win_rate": 0.5,
        "max_drawdown": -0.12,
        "sortino": 0.6,
        "recovery_days": 20,
        "turnover": 0.2,
        "cost": 0.003,
        "capacity": None,
    }
    base.update(kw)
    return base


def _ranks(sid, value=50.0):
    """构造 ranks：子项名 → {策略id: 百分位}。"""
    return {name: {sid: value} for name in AVAILABLE}


def test_dimension_ids_are_five():
    assert len(DIMENSION_IDS) == 5
    assert set(DIMENSION_IDS) == set(T.SCORE_WEIGHTS)


def test_every_subitem_has_a_label():
    """每个子项都要有中文标签 —— 页面不能显示裸字段名。"""
    assert "industry_win_rate" in SUBITEM_LABELS
    assert SUBITEM_LABELS["industry_win_rate"] == "行业分层"
    # 全部子项都必须有标签（不只是被抓到的那一个）
    for items in _SUBITEMS.values():
        for name, _direction in items:
            assert name in SUBITEM_LABELS


def test_percentile_ranks_are_0_to_100():
    ranks = percentile_ranks({"a": 1.0, "b": 2.0, "c": 3.0})
    assert ranks["a"] < ranks["b"] < ranks["c"]
    assert ranks["b"] == 50.0


def test_percentile_ranks_single_value_is_50():
    assert percentile_ranks({"a": 1.0})["a"] == 50.0


def test_percentile_ranks_ties_share_the_same_rank():
    """并列值必须同分 —— 不能因为 dict 顺序让一个 0 分一个 100 分。"""
    ranks = percentile_ranks({"a": 5.0, "b": 5.0, "c": 9.0})
    assert ranks["a"] == ranks["b"] == 25.0
    assert ranks["c"] == 100.0
    assert percentile_ranks({"a": 5.0, "b": 5.0}) == {"a": 50.0, "b": 50.0}


def test_percentile_ranks_skips_none():
    """不可得的子项是 None —— 不能让排序崩掉。"""
    ranks = percentile_ranks({"a": 1.0, "b": None, "c": 3.0})
    assert set(ranks) == {"a", "c"}
    assert ranks["a"] < ranks["c"]


def test_score_one_weights_sum_to_one():
    res = score_one(_metrics(), _ranks("s1"), "s1")
    assert sum(d["weight"] for d in res["dimensions"]) == pytest.approx(1.0)


def test_no_ranks_at_all_yields_zero_total():
    res = score_one(_metrics(), {}, "s1")
    assert res["total"] == 0.0
    assert res["coverage"] == 0.0
    assert all(d["score"] is None for d in res["dimensions"])


def test_unavailable_dimension_contributes_zero_not_renormalized():
    """反重归一化锁：缺一个整维度 ⇒ 总分必须严格 **<** 完整的（不能摊权重）。"""
    full = score_one(_metrics(), _ranks("s1", 80.0), "s1")
    sparse_ranks = {k: v for k, v in _ranks("s1", 80.0).items()
                    if k not in ("oos_excess", "oos_sharpe")}
    missing = score_one(_metrics(), sparse_ranks, "s1")
    assert missing["total"] < full["total"]
    assert missing["coverage"] < full["coverage"]
    # 缺维度只是拿 0 分，权重表本身不变
    assert sum(d["weight"] for d in missing["dimensions"]) == pytest.approx(1.0)


def test_always_unavailable_subitems_ignored_even_if_ranked():
    """恒不可得子项：就算 ranks 里有值，也必须置 None。"""
    base = score_one(_metrics(), _ranks("s1", 80.0), "s1")
    polluted = _ranks("s1", 80.0)
    for name in ("industry_win_rate", "capacity", "brier", "log_loss"):
        polluted[name] = {"s1": 100.0}
    out = score_one(_metrics(), polluted, "s1")
    assert out["total"] == pytest.approx(base["total"])
    assert out["coverage"] == pytest.approx(base["coverage"])


def test_calibration_dimension_is_unavailable_with_reason():
    res = score_one(_metrics(), _ranks("s1"), "s1")
    cal = [d for d in res["dimensions"] if d["id"] == "calibration"][0]
    assert cal["score"] is None
    assert cal["coverage"] == 0.0
    assert cal["reason"] and cal["needs"]


def test_stability_covers_two_of_three_subitems():
    """稳定性有 3 个子项：年份 / 行业分层 / 市场状态。行业不可得 ⇒ 2/3。"""
    res = score_one(_metrics(), _ranks("s1"), "s1")
    stab = [d for d in res["dimensions"] if d["id"] == "stability"][0]
    assert stab["coverage"] == pytest.approx(2 / 3, abs=1e-3)
    assert "行业分层" in stab["unavailable_sub"]
    # 页面用 unavailable_sub[0] 去查 unavailable_reason ⇒ 两边必须同一套 label
    assert stab["unavailable_reason"]["行业分层"] == "行业分类 0/331"


def test_turnover_cost_capacity_covers_two_of_three():
    """换手 / 成本 / 容量 —— 容量不可得（无市值）⇒ 2/3。"""
    res = score_one(_metrics(), _ranks("s1"), "s1")
    dim = [d for d in res["dimensions"] if d["id"] == "turnover_cost_capacity"][0]
    assert dim["coverage"] == pytest.approx(2 / 3, abs=1e-3)
    assert "容量" in dim["unavailable_sub"]


def test_coverage_max_is_0_7333():
    """概率校准整维度不可得 + 稳定性缺行业 + 换手成本容量缺容量。"""
    res = score_one(_metrics(), _ranks("s1"), "s1")
    assert res["coverage"] == pytest.approx(T.MAX_POSSIBLE_COVERAGE, abs=1e-3)


def test_drawdown_closer_to_zero_scores_higher():
    """metrics.max_drawdown 是负数：-0.05 优于 -0.40 ⇒ 方向按数值是 +1。

    ⚠️ 计划里这条测试原本只换 metrics、ranks 完全相同（都是 50）——
    评分只吃 ranks，两次 total 必然相等，``>`` 永远失败。改成经 score_all
    走「原始值 → 百分位 → 方向」的完整链路来验证。
    """
    m1 = _metrics(max_drawdown=-0.05)
    m2 = _metrics(max_drawdown=-0.40)
    raw = {name: {"s1": m1[name], "s2": m2[name]} for name in AVAILABLE}
    out = score_all({"s1": m1, "s2": m2}, raw)
    assert out["s1"]["total"] > out["s2"]["total"]


def test_negative_direction_subitems_lower_is_better():
    """recovery_days / turnover / cost 是越小越好（方向 -1）。"""
    m1 = _metrics(recovery_days=10, turnover=0.1, cost=0.001)
    m2 = _metrics(recovery_days=30, turnover=0.3, cost=0.004)
    raw = {name: {"s1": m1[name], "s2": m2[name]} for name in AVAILABLE}
    out = score_all({"s1": m1, "s2": m2}, raw)
    assert out["s1"]["total"] > out["s2"]["total"]


def test_score_all_groups_by_coverage():
    out = score_all(
        {"s1": _metrics(), "s2": _metrics()},
        {name: {"s1": 10.0, "s2": 20.0} for name in AVAILABLE},
    )
    assert out["s2"]["rank"] < out["s1"]["rank"]
    assert out["s1"]["coverage_group"]


def test_score_all_ranks_within_coverage_groups_only():
    """不同覆盖度的策略各自从 1 开始排名 —— 总分不可直接比。"""
    m1 = _metrics()
    m2 = _metrics()
    raw = {name: {"s1": m1[name], "s2": m2[name]} for name in AVAILABLE}
    raw["oos_excess"]["s2"] = None
    raw["oos_sharpe"]["s2"] = None
    out = score_all({"s1": m1, "s2": m2}, raw)
    assert out["s1"]["coverage_group"] != out["s2"]["coverage_group"]
    assert out["s1"]["rank"] == 1
    assert out["s2"]["rank"] == 1


def test_score_all_zero_coverage_has_no_rank():
    """coverage==0 的策略在评分层就没有排名，不是只在输出层抹掉。"""
    m = _metrics()
    raw = {name: {"s1": m[name], "s2": None} for name in AVAILABLE}
    out = score_all({"s1": m, "s2": m}, raw)
    assert out["s2"]["coverage"] == 0
    assert out["s2"]["rank"] is None
    assert out["s1"]["rank"] == 1


def test_score_all_ineligible_strategy_has_no_rank():
    """spec §8.3 第 1 条：先按门槛 —— eligible=false 不排名，也不占名额。"""
    m = _metrics()
    raw = {name: {"s1": 20.0, "s2": 10.0, "s3": 5.0} for name in AVAILABLE}
    out = score_all({"s1": m, "s2": m, "s3": m}, raw,
                    eligible={"s1": False, "s2": True, "s3": True})
    # s1 的总分最高，但门槛没过 ⇒ 不进排名；其余策略名次顺延（不留空号）
    assert out["s1"]["total"] > out["s2"]["total"]
    assert out["s1"]["rank"] is None
    assert out["s2"]["rank"] == 1
    assert out["s3"]["rank"] == 2


def test_score_all_eligible_not_given_keeps_old_behavior():
    """不传 eligible（纯评分层调用）⇒ 与旧语义一致：按覆盖度分组全排名。"""
    m = _metrics()
    raw = {name: {"s1": 20.0, "s2": 10.0} for name in AVAILABLE}
    out = score_all({"s1": m, "s2": m}, raw)
    assert out["s1"]["rank"] == 1
    assert out["s2"]["rank"] == 2


def test_coverage_group_boundaries():
    assert coverage_group(0.75) == "高覆盖"
    assert coverage_group(0.60) == "中覆盖"
    assert coverage_group(0.20) == "低覆盖"


def test_score_all_tie_breaks_by_judged_sample_count():
    """同分时按已判定样本数多者更可信（spec §8.3 第 4 条）。"""
    m = _metrics()
    raw = {name: {"s1": m[name], "s2": m[name]} for name in AVAILABLE}
    out = score_all({"s1": m, "s2": m}, raw,
                    sample_counts={"s1": 10, "s2": 500})
    assert out["s1"]["total"] == out["s2"]["total"]
    assert out["s2"]["rank"] == 1
    assert out["s1"]["rank"] == 2
