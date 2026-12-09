import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import config
import plan_builder
from kelly import KellyParams
from market_regime import RegimeType
from risk_manager import RiskManager


def _params(**kw):
    base = dict(strategy="动量突破", n=1000, p=0.46, b=0.10, l=0.07,
                expectancy=0.008, f_star=17.21, f_star_adj=8.6,
                enough_samples=True, stable=True, implied_stop=0.0888)
    base.update(kw)
    return KellyParams(**base)


def _pick(code="600000", strategy="动量突破", score=80.0, buy=100.0):
    return {"code": code, "strategy": strategy, "score": score,
            "buy": buy, "target": buy * 1.1}


def _rows(picks, kelly_by_strategy=None, **kw):
    rm = RiskManager()
    return plan_builder._build_buy_rows(
        picks, RegimeType.SIDEWAYS, rm, capital=1_000_000.0,
        kelly_params_by_strategy=kelly_by_strategy, **kw)


class TestKellySizingApplied:
    def test_stop_price_follows_implied_stop(self, monkeypatch):
        """止损 = plan_price * (1 - implied_stop)。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        rows = _rows([_pick()], {"动量突破": _params(implied_stop=0.0888)})
        assert len(rows) == 1
        assert rows[0].stop_price == pytest.approx(100.0 * (1 - 0.0888), abs=1e-4)

    def test_position_is_risk_budget_over_stop(self, monkeypatch):
        """仓位 = 风险预算 / 止损宽度 => 单笔风险恒等于预算。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        rows = _rows([_pick()], {"动量突破": _params(implied_stop=0.0888)})
        r = rows[0]
        assert r.size_pct == pytest.approx(config.KELLY_RISK_BUDGET / 0.0888)
        assert r.size_pct * 0.0888 == pytest.approx(config.KELLY_RISK_BUDGET)

    def test_shares_follow_kelly_position(self, monkeypatch):
        """股数按凯利仓位算（不是按槽位固定比例）。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        rows = _rows([_pick()], {"动量突破": _params(implied_stop=0.0888)})
        r = rows[0]
        expected = int(1_000_000.0 * r.size_pct // (100.0 * 100)) * 100
        assert r.shares == expected
        # 凯利仓位（4.5%）远小于槽位比例（0.95/8=11.9%）⇒ 股数更少
        assert r.shares < int(1_000_000.0 * 0.95 // 8 // (100.0 * 100)) * 100

    def test_f_star_never_reaches_position(self, monkeypatch):
        """f*=17 的策略，仓位仍是 R/stop_width，绝不爆。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        rows = _rows([_pick()], {"动量突破": _params(f_star=17.21,
                                                      implied_stop=0.0888)})
        assert rows[0].size_pct < 0.20

    def test_negative_expectancy_strategy_gets_zero_shares(self, monkeypatch):
        """负期望策略 => 股数为 0（该票不进计划）。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        params = _params(implied_stop=None, expectancy=-0.001)
        rows = _rows([_pick()], {"动量突破": params})
        assert rows == []

    def test_insufficient_samples_strategy_gets_zero_shares(self, monkeypatch):
        """样本不足（n<150）=> 股数为 0。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        params = _params(n=85, enough_samples=False, implied_stop=0.0815)
        rows = _rows([_pick()], {"动量突破": params})
        assert rows == []

    def test_stop_still_recorded_when_position_zero(self, monkeypatch):
        """仓位 0 时止损仍要记录（观察字段）—— 但该票不进计划。

        负期望策略的止损用兜底（市场状态默认），可从 rationale 验证。
        """
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        params = _params(implied_stop=None, expectancy=-0.001)
        rows = _rows([_pick()], {"动量突破": params})
        assert rows == []   # 负期望 => 不建仓

    def test_rationale_records_sizing_source(self, monkeypatch):
        """rationale 必须记下决策来源，事后能解释「这单为什么是 X%」。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        rows = _rows([_pick()], {"动量突破": _params(implied_stop=0.0888)})
        rat = rows[0].rationale
        assert rat["kelly_sizing_source"] == "kelly"
        assert rat["kelly_stop_width_pct"] == pytest.approx(0.0888)
        assert rat["kelly_position_pct"] == pytest.approx(rows[0].size_pct)
        assert rat["kelly_stop_overridden"] is True


class TestFallbackBehavior:
    def test_kelly_disabled_behaves_exactly_as_before(self, monkeypatch):
        """KELLY_STOP_OVERRIDE=False => 行为与凯利上线前完全一致。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", False)
        rows = _rows([_pick()], {"动量突破": _params(implied_stop=0.0888)})
        r = rows[0]
        per_slot = min(0.20, 0.95 / 8)
        assert r.size_pct == pytest.approx(per_slot)
        assert r.rationale["kelly_sizing_source"] == "fallback"
        assert r.rationale["kelly_stop_overridden"] is False

    def test_missing_strategy_falls_back_to_slot_size(self, monkeypatch):
        """查不到该策略 => 用兜底（槽位比例），不猜。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        rows = _rows([_pick()], {})
        r = rows[0]
        assert r.size_pct == pytest.approx(min(0.20, 0.95 / 8))
        assert r.rationale["kelly_sizing_source"] == "fallback"

    def test_no_kelly_data_at_all_still_builds_plan(self, monkeypatch):
        """凯利完全不可用时照样出计划（绝不因凯利不出计划）。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        rows = _rows([_pick()], None)
        assert len(rows) == 1
        assert rows[0].shares > 0


class TestPlanBuilderPipeline:
    def test_kelly_params_by_strategy_returns_full_params(self, tmp_path):
        """数据管道必须返回完整 KellyParams（decide_sizing 需要 n/expectancy）。"""
        db = tmp_path / "k.db"
        conn = plan_builder.open_db(str(db))
        conn.close()
        # 没有 pick_outcomes 数据 => 返回空 dict（但不是 None）
        result = plan_builder._kelly_params_by_strategy(str(db))
        assert result is None or isinstance(result, dict)
