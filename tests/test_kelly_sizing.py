import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from kelly import KellyParams
from kelly_sizing import (SizingConfig, SizingDecision, decide_sizing,
                          wilson_lower_bound)


def _params(**kw):
    base = dict(strategy="S", n=1000, p=0.45, b=0.05, l=0.04,
                expectancy=0.001, f_star=1.0, f_star_adj=0.5,
                enough_samples=True, stable=True, implied_stop=0.05)
    base.update(kw)
    return KellyParams(**base)


class TestPositionFormula:
    def test_position_equals_risk_budget_over_stop(self):
        """仓位 = R / stop_width => 单笔风险恒等于 R。"""
        cfg = SizingConfig(risk_budget=0.004)
        d = decide_sizing({"S": _params(implied_stop=0.05)}, "S", cfg)
        assert d.position_pct == pytest.approx(0.004 / 0.05)
        assert d.position_pct * d.stop_width == pytest.approx(0.004)

    def test_position_never_exceeds_cap(self):
        """止损极窄（1%）=> 仓位不能超 20% 硬上限。"""
        cfg = SizingConfig(risk_budget=0.004, max_position=0.20)
        d = decide_sizing({"S": _params(implied_stop=0.01)}, "S", cfg)
        assert d.position_pct <= 0.20

    def test_position_never_uses_f_star(self):
        """f*=17 的策略，仓位仍由 R/stop_width 决定，绝不爆。"""
        cfg = SizingConfig(risk_budget=0.004, max_position=0.20)
        d = decide_sizing({"S": _params(f_star=17.21, implied_stop=0.025)},
                          "S", cfg)
        assert d.position_pct == pytest.approx(0.004 / 0.025)
        assert d.position_pct < 0.20

    def test_stop_width_matches_implied_stop(self):
        cfg = SizingConfig(risk_budget=0.004)
        d = decide_sizing({"S": _params(implied_stop=0.0888)}, "S", cfg)
        assert d.stop_width == pytest.approx(0.0888)


class TestDecisionTable:
    def test_negative_expectancy_gets_zero_position(self):
        """E<=0（<=> implied_stop=None）=> 仓位 0，但止损仍记录。"""
        cfg = SizingConfig(risk_budget=0.004)
        d = decide_sizing({"S": _params(implied_stop=None, expectancy=-0.001)},
                          "S", cfg, fallback_stop=0.05, fallback_position=0.10)
        assert d.position_pct == 0.0
        assert d.source == "negative_expectancy"
        assert d.stop_width == pytest.approx(0.05)

    def test_insufficient_samples_gets_zero_position(self):
        cfg = SizingConfig(risk_budget=0.004)
        d = decide_sizing({"S": _params(n=85, enough_samples=False,
                                        implied_stop=0.0815)},
                          "S", cfg, fallback_stop=0.05, fallback_position=0.10)
        assert d.position_pct == 0.0
        assert d.source == "sample_insufficient"

    def test_missing_strategy_falls_back(self):
        cfg = SizingConfig(risk_budget=0.004)
        d = decide_sizing({}, "S", cfg, fallback_stop=0.05, fallback_position=0.10)
        assert d.source == "fallback"
        assert d.position_pct == pytest.approx(0.10)

    def test_no_fallback_available(self):
        """兜底值也没有 => 仓位 0、止损 None（不猜）。"""
        cfg = SizingConfig(risk_budget=0.004)
        d = decide_sizing({}, "S", cfg)
        assert d.position_pct == 0.0
        assert d.stop_width is None
        assert d.source == "fallback"


class TestStrategyNameVariants:
    """变体策略名（如「量价齐升（35次）」）必须命中同一个凯利统计。

    ⚠️ 不归一化的后果很隐蔽：变体名查不到 => 走 fallback =>
    **负期望策略的变体绕过了「仓位 0」的禁令**，仍按旧槽位比例建仓。
    实测（2026-12-09）今日榜上 3 个变体名全部走了 fallback。
    """

    def test_normalize_strips_trade_count_suffix(self):
        from kelly_sizing import normalize_strategy
        assert normalize_strategy("量价齐升（35次）") == "量价齐升"
        assert normalize_strategy("KDJ低位金叉（8次）") == "KDJ低位金叉"

    def test_normalize_keeps_plain_name(self):
        from kelly_sizing import normalize_strategy
        assert normalize_strategy("回调买入") == "回调买入"

    def test_variant_of_negative_strategy_is_banned(self):
        """负期望策略的变体名同样仓位 0（不能绕过禁令）。"""
        cfg = SizingConfig(risk_budget=0.004)
        params = {"量价齐升": _params(strategy="量价齐升", n=1000,
                                       implied_stop=None, expectancy=-0.0016)}
        d = decide_sizing(params, "量价齐升（35次）", cfg,
                          fallback_stop=0.05, fallback_position=0.10)
        assert d.position_pct == 0.0
        assert d.source == "negative_expectancy"

    def test_variant_of_kelly_strategy_uses_kelly_sizing(self):
        """正期望策略的变体名照样走凯利口径（不是 fallback）。"""
        cfg = SizingConfig(risk_budget=0.004)
        params = {"回调买入": _params(strategy="回调买入", n=1000,
                                       implied_stop=0.0481, expectancy=0.0022)}
        d = decide_sizing(params, "回调买入（12次）", cfg)
        assert d.source == "kelly"
        assert d.position_pct == pytest.approx(0.004 / 0.0481)

    def test_unknown_name_still_falls_back(self):
        """真正不存在的策略名仍走 fallback（不猜）。"""
        cfg = SizingConfig(risk_budget=0.004)
        d = decide_sizing({}, "完全不存在的策略", cfg,
                          fallback_stop=0.05, fallback_position=0.10)
        assert d.source == "fallback"


class TestWilson:
    def test_lower_bound_below_point_estimate(self):
        assert wilson_lower_bound(450, 1000) < 0.45

    def test_shrinks_more_for_small_n(self):
        """同样胜率，样本越少收缩越强。"""
        big = wilson_lower_bound(45, 100)
        small = wilson_lower_bound(4, 10)
        assert small < big

    def test_zero_wins_is_zero(self):
        assert wilson_lower_bound(0, 100) == 0.0

    def test_perfect_win_rate_still_below_one(self):
        assert wilson_lower_bound(100, 100) < 1.0
