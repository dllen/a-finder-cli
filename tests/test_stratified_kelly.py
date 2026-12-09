import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from kelly import KellyConfig, KellyParams
from kelly_sizing import SizingConfig
from stratified_kelly import (StratifiedParams, decide_stratified,
                              fill_strategy_totals, layer_key,
                              layer_summary, split_layer_key,
                              stratified_params)


def _row(strategy, outcome_pct, date, code="000001"):
    return dict(date=date, strategy=strategy, outcome_pct=outcome_pct,
                win=1 if outcome_pct > 0 else 0)


def _regimes(n_bull=200, n_side=200, n_bear=200):
    m = {}
    d = 1
    for regime, n in (("bull", n_bull), ("sideways", n_side), ("bear", n_bear)):
        for _ in range(n):
            m["2026-%02d-%02d" % ((d // 28) % 12 + 1, d % 28 + 1)] = regime
            d += 1
    return m


class TestLayerKey:
    def test_roundtrip(self):
        assert split_layer_key(layer_key("回调买入", "bull")) == ("回调买入", "bull")

    def test_strategy_with_separator_safe(self):
        # 策略名可能含各种符号，层键不能歧义
        s = "含|斜杠/与括号（）的策略"
        assert split_layer_key(layer_key(s, "bear")) == (s, "bear")


class TestStratifiedParams:
    def test_groups_by_strategy_and_regime(self):
        rows = ([_row("S", 0.05, "2026-01-01")] * 200
                + [_row("S", -0.05, "2026-01-02")] * 200
                + [_row("T", 0.05, "2026-01-01")] * 200)
        reg = {"2026-01-01": "bull", "2026-01-02": "bear"}
        strat = stratified_params(rows, reg, KellyConfig())
        assert len(strat) == 3
        bull = strat[layer_key("S", "bull")]
        assert bull.n == 200
        assert bull.expectancy > 0

    def test_samples_without_regime_are_dropped(self):
        rows = [_row("S", 0.05, "2026-01-01")] * 200
        strat = stratified_params(rows, {}, KellyConfig())
        assert strat == {}

    def test_undecided_rows_excluded(self):
        rows = [dict(date="2026-01-01", strategy="S", outcome_pct=None, win=None)] * 200
        strat = stratified_params(rows, {"2026-01-01": "bull"}, KellyConfig())
        assert strat == {}

    def test_to_kelly_params_has_zero_f_star(self):
        """f* 不参与决策路径 -> 转出来的必须是 0.0，不能随手算。"""
        rows = [_row("S", 0.05, "2026-01-01")] * 200
        strat = stratified_params(rows, {"2026-01-01": "bull"}, KellyConfig())
        kp = strat[layer_key("S", "bull")].to_kelly_params()
        assert kp.f_star == 0.0
        assert kp.f_star_adj == 0.0


class TestDecisionTable:
    def _layer(self, n, expectancy, implied_stop):
        return StratifiedParams(
            strategy="S", regime="bull", n=n, strategy_n=1000,
            p=0.45, b=0.05, l=0.04, expectancy=expectancy,
            implied_stop=implied_stop, enough_samples=(n >= 150))

    def test_usable_layer_uses_layer_stop_and_position(self):
        cfg = SizingConfig(risk_budget=0.004)
        strat = {layer_key("S", "bull"): self._layer(500, 0.002, 0.08)}
        d = decide_stratified("S", "bull", strat, {}, cfg)
        assert d.source == "kelly"
        assert d.stop_width == pytest.approx(0.08)
        assert d.position_pct == pytest.approx(0.004 / 0.08)

    def test_negative_expectancy_layer_gets_zero_position(self):
        """分层 E<=0 => 仓位 0（即使策略层是正期望）。"""
        cfg = SizingConfig(risk_budget=0.004)
        strat = {layer_key("S", "bull"): self._layer(500, -0.002, None)}
        sl = {"S": KellyParams(strategy="S", n=1000, p=0.45, b=0.05, l=0.04,
                                 expectancy=0.003, f_star=0.0, f_star_adj=0.0,
                                 enough_samples=True, stable=True,
                                 implied_stop=0.05)}
        d = decide_stratified("S", "bull", strat, sl, cfg,
                              fallback_stop=0.05, fallback_position=0.10)
        assert d.source == "negative_expectancy"
        assert d.position_pct == 0.0

    def test_thin_layer_falls_back_to_strategy_level(self):
        """分层样本不足 => 降级到策略层，source 显式标注。"""
        cfg = SizingConfig(risk_budget=0.004)
        strat = {layer_key("S", "bull"): self._layer(100, 0.002, 0.08)}
        sl = {"S": KellyParams(strategy="S", n=1000, p=0.45, b=0.05, l=0.04,
                                 expectancy=0.003, f_star=0.0, f_star_adj=0.0,
                                 enough_samples=True, stable=True,
                                 implied_stop=0.05)}
        d = decide_stratified("S", "bull", strat, sl, cfg)
        assert d.source == "strategy_fallback"
        assert d.stop_width == pytest.approx(0.05)   # 策略层的止损
        assert "降级" in d.reason

    def test_missing_layer_falls_back_to_strategy_level(self):
        cfg = SizingConfig(risk_budget=0.004)
        sl = {"S": KellyParams(strategy="S", n=1000, p=0.45, b=0.05, l=0.04,
                                 expectancy=0.003, f_star=0.0, f_star_adj=0.0,
                                 enough_samples=True, stable=True,
                                 implied_stop=0.05)}
        d = decide_stratified("S", "bull", {}, sl, cfg)
        assert d.source == "strategy_fallback"
        assert d.stop_width == pytest.approx(0.05)

    def test_nothing_available_uses_fallback(self):
        """分层与策略层都不可用 => 用兜底，不崩。"""
        cfg = SizingConfig(risk_budget=0.004)
        d = decide_stratified("S", "bull", {}, {}, cfg,
                              fallback_stop=0.05, fallback_position=0.10)
        assert d.source == "fallback"
        assert d.stop_width == pytest.approx(0.05)

    def test_no_fallback_available_gives_zero(self):
        cfg = SizingConfig(risk_budget=0.004)
        d = decide_stratified("S", "bull", {}, {}, cfg)
        assert d.position_pct == 0.0
        assert d.stop_width is None


class TestLayerSummary:
    def test_counts_usable_and_thin(self):
        strat = {
            layer_key("A", "bull"): StratifiedParams("A", "bull", 500, 1000, 0.45, 0.05, 0.04, 0.002, 0.08, True),
            layer_key("B", "bear"): StratifiedParams("B", "bear", 10, 100, 0.45, 0.05, 0.04, 0.002, 0.08, False),
        }
        s = layer_summary(strat, 150)
        assert s["total"] == 2
        assert s["usable"] == 1
        assert s["thin"] == 1


class TestFillStrategyTotals:
    def test_fills_strategy_n(self):
        strat = {layer_key("S", "bull"): StratifiedParams("S", "bull", 200, 0, 0.45, 0.05, 0.04, 0.002, 0.08, True)}
        sl = {"S": KellyParams(strategy="S", n=1234, p=0.45, b=0.05, l=0.04,
                                 expectancy=0.003, f_star=0.0, f_star_adj=0.0,
                                 enough_samples=True, stable=True, implied_stop=0.05)}
        out = fill_strategy_totals(strat, sl)
        assert out[layer_key("S", "bull")].strategy_n == 1234
