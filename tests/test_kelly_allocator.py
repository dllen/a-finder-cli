"""allocator 的凯利稳定性降权（Task 7）与 service 接线（Task 8）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from candidate_rules import DEFAULT_STRATEGY_RATIOS
from evolution.allocator import Challenger, KellyGate, next_config
from evolution.attribution import StrategyStats
from kelly import KellyConfig, kelly_params


def _s(n, wr, exp):
    return StrategyStats("x", n, wr, exp)


def _row(strategy, outcome_pct, date, code="000001"):
    return dict(date=date, source="replay", code=code, strategy=strategy,
                name=strategy, kind="", score=1.0, buy=10.0, stop=9.0, target=12.0,
                exit_date=date, exit_price=10.0 * (1 + outcome_pct),
                outcome_pct=outcome_pct, win=1 if outcome_pct > 0 else 0,
                exit_reason="target" if outcome_pct > 0 else "stop", labeled_at="t")


def _rows(strategy, sign, count, start_day=1):
    out = []
    for i in range(count):
        out.append(_row(strategy, 0.05 * sign, "2026-%04d" % (start_day + i),
                        code="c%04d" % (start_day + i)))
    return out


def _gate(kp):
    """kelly_params 输出 -> KellyGate 映射。"""
    return {name: KellyGate(stable=p.stable, enough_samples=p.enough_samples)
            for name, p in kp.items()}


def _base_stats():
    return {
        "STABLE": _s(600, 0.60, 0.05),
        "UNSTABLE": _s(600, 0.55, 0.04),
        "THIN": _s(100, 0.60, 0.05),
    }


def _ratios():
    return {**DEFAULT_STRATEGY_RATIOS, "STABLE": 0.10, "UNSTABLE": 0.10, "THIN": 0.10}


def _active():
    return ["STABLE", "UNSTABLE", "THIN"]


def _universe():
    return ["STABLE", "UNSTABLE", "THIN"]


class TestKellyGate:
    def test_stable_and_unstable_detected(self):
        rows = (_rows("STABLE", 1, 200) + _rows("STABLE", 1, 200, start_day=1000)
                + _rows("UNSTABLE", 1, 200) + _rows("UNSTABLE", -1, 200, start_day=1000))
        kp = kelly_params(rows, KellyConfig())
        assert kp["STABLE"].stable is True
        assert kp["UNSTABLE"].stable is False

    def test_unstable_strategy_gets_lower_quota(self):
        """不稳定策略配额应低于同样条件下的稳定策略。"""
        rows = (_rows("STABLE", 1, 200) + _rows("STABLE", 1, 200, start_day=1000)
                + _rows("UNSTABLE", 1, 200) + _rows("UNSTABLE", -1, 200, start_day=1000))
        kp = kelly_params(rows, KellyConfig())
        # 给两者相同 expectancy，隔离出「只由稳定性造成的差异」
        stats = {
            "STABLE": _s(600, 0.60, 0.05),
            "UNSTABLE": _s(600, 0.60, 0.05),
            "THIN": _s(600, 0.60, 0.05),
        }
        res = next_config(stats, _ratios(), _active(), _universe(),
                          kelly_gate=_gate(kp))
        assert isinstance(res, Challenger)
        assert res.ratios["STABLE"] > res.ratios["UNSTABLE"], \
            "不稳定策略配额应被降权"

    def test_thin_samples_get_zero_quota_but_stay_active(self):
        """样本不足（n < 150）的在册策略配额归零，但仍留在 active 里。"""
        rows = _rows("THIN", 1, 100)
        kp = kelly_params(rows, KellyConfig())
        assert kp["THIN"].enough_samples is False

        stats = {"THIN": _s(600, 0.60, 0.05),
                 "STABLE": _s(600, 0.60, 0.05)}
        res = next_config(stats, {**DEFAULT_STRATEGY_RATIOS, "THIN": 0.10, "STABLE": 0.10},
                          ["THIN", "STABLE"], ["THIN", "STABLE"],
                          kelly_gate=_gate(kp))
        assert isinstance(res, Challenger)
        assert res.ratios["THIN"] == 0.0
        assert "THIN" in res.active, "样本不足不应从 active 移除（保持可观测性）"

    def test_no_gate_arg_keeps_old_behavior(self):
        """不传 kelly_gate 与显式传 None 完全等价（向后兼容）。"""
        stats = _base_stats()
        without = next_config(stats, _ratios(), _active(), _universe())
        with_none = next_config(stats, _ratios(), _active(), _universe(),
                                kelly_gate=None)
        assert type(without) is type(with_none)
        if isinstance(without, Challenger):
            assert without.active == with_none.active
            assert without.ratios == with_none.ratios
        else:
            assert without.reason == with_none.reason

    def test_empty_gate_is_treated_as_absent(self):
        """空 dict（凯利计算降级时）不得改变行为。"""
        stats = _base_stats()
        a = next_config(stats, _ratios(), _active(), _universe())
        b = next_config(stats, _ratios(), _active(), _universe(), kelly_gate={})
        assert type(a) is type(b)

    def test_penalty_constant_is_half(self):
        """降权系数来自 config.KELLY_UNSTABLE_PENALTY（默认 0.5）。"""
        import config
        assert config.KELLY_UNSTABLE_PENALTY == 0.5
