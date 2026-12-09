"""allocator 的凯利稳定性降权（Task 7）与 service 接线（Task 8）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from candidate_rules import DEFAULT_STRATEGY_RATIOS
from db_repository import open_db, upsert_pick_outcomes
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


class TestNegativeExpectancyGate:
    """负期望策略不进分配池（12-08 设计，spec §5 / §5.1）。

    当前 10 个负期望策略占凯利样本的 39% —— 不禁掉它们仍会被选股选中
    并按系统默认仓位买入。这是「凯利驱动」最实质的行为改变。
    """

    def test_gate_flag_set_for_negative_expectancy(self):
        rows = _rows("NEG", -1, 200)
        kp = kelly_params(rows, KellyConfig())
        assert kp["NEG"].expectancy <= 0
        gate = {"NEG": KellyGate(stable=kp["NEG"].stable,
                                 enough_samples=kp["NEG"].enough_samples,
                                 negative_expectancy=True)}
        assert gate["NEG"].negative_expectancy is True

    def test_negative_expectancy_gets_zero_quota(self):
        """负期望策略配额归零。"""
        gate = {"NEG": KellyGate(stable=True, enough_samples=True,
                                 negative_expectancy=True)}
        stats = {"NEG": _s(600, 0.60, 0.05),
                 "STABLE": _s(600, 0.60, 0.05)}
        res = next_config(stats,
                          {**DEFAULT_STRATEGY_RATIOS, "NEG": 0.10, "STABLE": 0.10},
                          ["NEG", "STABLE"], ["NEG", "STABLE"],
                          kelly_gate=gate)
        assert isinstance(res, Challenger)
        assert res.ratios["NEG"] == 0.0

    def test_negative_expectancy_stays_active(self):
        """负期望策略**不从 active 移除**（与样本不足同处理，可翻身复活）。"""
        gate = {"NEG": KellyGate(stable=True, enough_samples=True,
                                 negative_expectancy=True)}
        stats = {"NEG": _s(600, 0.60, 0.05),
                 "STABLE": _s(600, 0.60, 0.05)}
        res = next_config(stats,
                          {**DEFAULT_STRATEGY_RATIOS, "NEG": 0.10, "STABLE": 0.10},
                          ["NEG", "STABLE"], ["NEG", "STABLE"],
                          kelly_gate=gate)
        assert isinstance(res, Challenger)
        assert "NEG" in res.active, "负期望不应从 active 移除（保持可观测性）"

    def test_default_flag_is_false(self):
        """默认 False —— 不传新字段的老调用方行为不变。"""
        g = KellyGate(stable=True, enough_samples=True)
        assert g.negative_expectancy is False

    def test_service_builds_flag_from_kelly_params(self):
        """service._build_kelly_gate 必须真的填上这个字段。"""
        from evolution.service import _build_kelly_gate
        rows = _rows("NEG", -1, 200) + _rows("POS", 1, 200)
        gate = _build_kelly_gate(rows)
        assert gate["NEG"].negative_expectancy is True
        assert gate["POS"].negative_expectancy is False

class TestRunEvolveWiresKellyGate:
    def test_run_evolve_passes_kelly_gate(self, monkeypatch, tmp_path):
        """run_evolve 必须把凯利门禁传给 next_config。"""
        from evolution import service

        captured = {}
        real_next = service.next_config

        def spy(stats, ratios, active, universe, **kw):
            captured.update(kw)
            return real_next(stats, ratios, active, universe, **kw)

        monkeypatch.setattr(service, "next_config", spy)
        monkeypatch.setattr(service.labeling, "replay_rows", lambda *a, **k: [])
        monkeypatch.setattr(service.labeling, "live_rows", lambda *a, **k: [])

        db = str(tmp_path / "evo.db")
        conn = open_db(db)
        try:
            rows = (_rows("STABLE", 1, 200) + _rows("STABLE", 1, 200, start_day=1000)
                    + _rows("UNSTABLE", 1, 200)
                    + _rows("UNSTABLE", -1, 200, start_day=1000))
            upsert_pick_outcomes(conn, rows)
            conn.commit()
        finally:
            conn.close()

        monkeypatch.setattr(
            service.champion, "ensure_champion",
            lambda *a, **k: {"version": 1, "active": ["STABLE", "UNSTABLE"],
                             "ratios": {"STABLE": 0.1, "UNSTABLE": 0.1},
                             "created_at": "2026-01-01", "metrics": {}},
        )
        monkeypatch.setattr(service.champion, "should_rollback", lambda *a, **k: False)
        monkeypatch.setattr(service, "STRATEGIES",
                            {"STABLE": None, "UNSTABLE": None})

        service.run_evolve(db, dry_run=True)
        assert "kelly_gate" in captured, "run_evolve 没有把 kelly_gate 传给 next_config"
        gate = captured["kelly_gate"]
        assert gate["STABLE"].stable is True
        assert gate["UNSTABLE"].stable is False

    def test_run_evolve_survives_kelly_failure(self, monkeypatch, tmp_path):
        """凯利计算抛异常时 evolve 必须照常跑完（降级为空门禁）。"""
        from evolution import service

        captured = {}

        def spy(stats, ratios, active, universe, **kw):
            captured.update(kw)
            return service.NoChange("stub")

        monkeypatch.setattr(service, "next_config", spy)
        monkeypatch.setattr(service.labeling, "replay_rows", lambda *a, **k: [])
        monkeypatch.setattr(service.labeling, "live_rows", lambda *a, **k: [])

        db = str(tmp_path / "evo.db")
        conn = open_db(db)
        try:
            upsert_pick_outcomes(conn, _rows("A", 1, 60))
            conn.commit()
        finally:
            conn.close()

        monkeypatch.setattr(
            service.champion, "ensure_champion",
            lambda *a, **k: {"version": 1, "active": ["A"], "ratios": {"A": 0.1},
                             "created_at": "2026-01-01", "metrics": {}},
        )
        monkeypatch.setattr(service.champion, "should_rollback", lambda *a, **k: False)
        monkeypatch.setattr(service, "STRATEGIES", {"A": None})

        import kelly
        monkeypatch.setattr(kelly, "kelly_params",
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))

        report = service.run_evolve(db, dry_run=True)   # 不得抛异常
        assert report is not None
        assert captured.get("kelly_gate") == {}
