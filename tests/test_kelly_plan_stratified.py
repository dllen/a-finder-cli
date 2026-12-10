import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import config
import plan_builder
from kelly import KellyParams
from market_regime import RegimeType
from risk_manager import RiskManager
from stratified_kelly import StratifiedParams, layer_key


def _params(**kw):
    base = dict(strategy="动量突破", n=1000, p=0.46, b=0.10, l=0.07,
                expectancy=0.008, f_star=0.0, f_star_adj=0.0,
                enough_samples=True, stable=True, implied_stop=0.0888)
    base.update(kw)
    return KellyParams(**base)


def _pick(code="600000", strategy="动量突破", score=80.0, buy=100.0):
    return {"code": code, "strategy": strategy, "score": score,
            "buy": buy, "target": buy * 1.1}


def _rows(picks, kelly_by_strategy=None, strat_context=None, plan_date=None):
    rm = RiskManager()
    return plan_builder._build_buy_rows(
        picks, RegimeType.SIDEWAYS, rm, capital=1_000_000.0,
        kelly_params_by_strategy=kelly_by_strategy,
        strat_context=strat_context, plan_date=plan_date)


def _strat_ctx(regime, layer_kw):
    strat = {layer_key("动量突破", regime): StratifiedParams(**layer_kw)}
    sl = {"动量突破": _params()}
    return strat, sl, {"2026-12-09": regime}


class TestStratifiedPlan:
    def test_usable_layer_changes_stop_and_position(self, monkeypatch):
        """分层生效时，止损与仓位都来自分层（不是策略层）。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        ctx = _strat_ctx("bull", dict(
            strategy="动量突破", regime="bull", n=500, strategy_n=1000,
            p=0.46, b=0.10, l=0.07, expectancy=0.013,
            implied_stop=0.1047, enough_samples=True))
        rows = _rows([_pick()], {"动量突破": _params()}, ctx, "2026-12-09")
        r = rows[0]
        assert r.stop_price == pytest.approx(100.0 * (1 - 0.1047), abs=1e-4)
        assert r.size_pct == pytest.approx(config.KELLY_RISK_BUDGET / 0.1047)
        assert r.rationale["kelly_sizing_source"] == "kelly"

    def test_negative_expectancy_layer_blocks_position(self, monkeypatch):
        """分层负期望 => 该票不进计划。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        ctx = _strat_ctx("bear", dict(
            strategy="动量突破", regime="bear", n=500, strategy_n=1000,
            p=0.46, b=0.10, l=0.07, expectancy=-0.013,
            implied_stop=None, enough_samples=True))
        rows = _rows([_pick()], {"动量突破": _params()}, ctx, "2026-12-09")
        assert rows == []

    def test_thin_layer_falls_back_to_strategy_level(self, monkeypatch):
        """分层样本不足 => 降级到策略层，source 显式标注。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        ctx = _strat_ctx("bull", dict(
            strategy="动量突破", regime="bull", n=100, strategy_n=1000,
            p=0.46, b=0.10, l=0.07, expectancy=0.013,
            implied_stop=0.1047, enough_samples=False))
        rows = _rows([_pick()], {"动量突破": _params()}, ctx, "2026-12-09")
        r = rows[0]
        assert r.rationale["kelly_sizing_source"] == "strategy_fallback"
        assert r.stop_price == pytest.approx(100.0 * (1 - 0.0888), abs=1e-4)

    def test_unknown_plan_date_falls_back_to_strategy_level(self, monkeypatch):
        """当天没有市场状态 => 退回策略层（不猜）。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        ctx = _strat_ctx("bull", dict(
            strategy="动量突破", regime="bull", n=500, strategy_n=1000,
            p=0.46, b=0.10, l=0.07, expectancy=0.013,
            implied_stop=0.1047, enough_samples=True))
        rows = _rows([_pick()], {"动量突破": _params()}, ctx, "2020-01-01")
        r = rows[0]
        assert r.rationale["kelly_sizing_source"] == "strategy_fallback"

    def test_no_strat_context_uses_strategy_level(self, monkeypatch):
        """没有分层上下文 => 纯策略层（第一期行为）。"""
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        rows = _rows([_pick()], {"动量突破": _params()}, None, "2026-12-09")
        r = rows[0]
        assert r.rationale["kelly_sizing_source"] == "kelly"
        assert r.size_pct == pytest.approx(config.KELLY_RISK_BUDGET / 0.0888)


class TestBuildPlanWiring:
    """⚠️ `build_plan` 必须真的把分层上下文传下去。

    之前只测了 `_build_buy_rows` 直接调用 —— **变异验证漏掉了**：
    把 `strat_context=_stratified_context(db_path)` 改成 `strat_context=None`，
    那 5 个用例**全绿**（它们不经过 build_plan）。
    ⇒ 必须有一条测试真正走 build_plan。
    """

    def test_build_plan_passes_strat_context(self, tmp_path, monkeypatch):
        import db_repository

        db = str(tmp_path / "k.db")
        conn = db_repository.open_db(db)
        try:
            conn.execute(
                "INSERT INTO daily_picks (date, rank, kind, code, name, strategy, "
                "score, buy, stop, target) VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("2026-12-09", 1, "买入信号", "600000", "测试", "动量突破",
                 80.0, 100.0, 95.0, 110.0))
            # ⚠️ 必须同时有**市场状态**与**已判定样本**，
            # 否则 _stratified_context 会正确地返回 None（层不可用）
            # —— 那测的就不是「传没传下去」了。
            conn.execute(
                "INSERT INTO market_regime_daily (date, regime, confidence, source, updated_at) "
                "VALUES (?,?,?,?,?)",
                ("2026-12-09", "bull", 0.5, "tencent_index", "2026-12-09"))
            for i in range(200):
                conn.execute(
                    "INSERT INTO pick_outcomes (date, source, code, strategy, name, kind, "
                    "score, buy, stop, target, exit_date, exit_price, outcome_pct, win, "
                    "labeled_at, exit_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("2026-12-09", "replay", "c%03d" % i, "动量突破", "x", "买入信号",
                     1.0, 10.0, 9.0, 12.0, "2026-12-10", 10.5, 0.05, 1,
                     "2026-12-10", "target"))
            conn.commit()
        finally:
            conn.close()

        captured = {}
        real = plan_builder._build_buy_rows

        def spy(*a, **kw):
            captured["strat_context"] = kw.get("strat_context")
            captured["plan_date"] = kw.get("plan_date")
            return real(*a, **kw)

        monkeypatch.setattr(plan_builder, "_build_buy_rows", spy)
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        monkeypatch.setattr(config, "KELLY_STRATIFIED", True)

        plan_builder.build_plan(
            "2026-12-09", db,
            params={"regime": "SIDEWAYS", "capital": 100000,
                    "max_positions": 8, "max_total": 0.95, "max_single": 0.20},
            ignore_capacity=True, paper_trade=False)

        assert captured.get("plan_date") == "2026-12-09"
        # ⚠️ 必须断言 strat_context **真的传下去了** ——
        # 只断言 plan_date 的话，把 strat_context 改成 None 照样全绿。
        ctx = captured.get("strat_context")
        assert ctx is not None, "build_plan 没把分层上下文传下去"
        strat, strategy_level, regime_by_date = ctx
        assert isinstance(strat, dict) and isinstance(strategy_level, dict)
        assert isinstance(regime_by_date, dict)

    def test_stratified_flag_changes_cache_key(self, tmp_path, monkeypatch):
        """⚠️ 分层开关必须并入 params_hash。

        不换键的后果：用户打开/关闭分层后，
        build_plan 会命中旧语义算出的缓存 —— **改了没反应，且不报错**。

        ⚠️ 必须**真跑 build_plan** 去抓 params_hash ——
        自己重算一遍 hash 是测不到实现有没有把开关并进去的。
        """
        import db_repository
        from shared_lib.strategy import params_hash

        params = {"regime": "BULL", "capital": 100000, "max_positions": 8,
                  "max_total": 0.95, "max_single": 0.15}

        captured = {}

        def spy(conn, plan_date, portfolio, phash):
            captured["phash"] = phash
            return []

        monkeypatch.setattr(db_repository, "get_trade_plan_by_date_and_portfolio", spy)
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)

        db = str(tmp_path / "k.db")

        monkeypatch.setattr(config, "KELLY_STRATIFIED", False)
        plan_builder.build_plan("2026-12-09", db, params=params,
                               ignore_capacity=True, paper_trade=False)
        without = captured.get("phash")

        monkeypatch.setattr(config, "KELLY_STRATIFIED", True)
        plan_builder.build_plan("2026-12-09", db, params=params,
                               ignore_capacity=True, paper_trade=False)
        with_strat = captured.get("phash")

        assert without and with_strat, "没抓到 params_hash"
        assert without != with_strat, "分层开关没进缓存键（会命中旧语义的缓存）"
