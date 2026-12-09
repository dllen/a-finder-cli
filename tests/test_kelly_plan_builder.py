"""plan_builder 接入凯利反推止损（Task 9）。

关键约束：KELLY_STOP_OVERRIDE 默认 False ⇒ 默认行为**逐字节不变**。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config
from kelly import KellyParams
from market_regime import RegimeType
from plan_builder import _build_buy_rows
from risk_manager import RiskManager

# BULL 档位名义止损是 -8%（risk_manager.REGIME_CONFIGS），10 元 -> 9.2 元
NOMINAL_STOP = 10.0 * 0.92


def _kelly_params(**kw):
    """构造 KellyParams（12-08 起数据管道返回完整对象，不是只有 implied_stop）。

    kelly_sizing.decide_sizing 需要 n / expectancy / implied_stop 才能区分
    「负期望」与「样本不足」两种仓位归零情形 ⇒ 只给 implied_stop 不够。
    """
    base = dict(strategy="A", n=1000, p=0.45, b=0.05, l=0.04,
                expectancy=0.001, f_star=1.0, f_star_adj=0.5,
                enough_samples=True, stable=True, implied_stop=0.0934)
    base.update(kw)
    return KellyParams(**base)


def _pick(code="000001", score=90.0, strategy="A", price=10.0):
    return {"code": code, "buy": price, "target": 0.0, "score": score,
            "strategy": strategy, "name": code}


def _build(monkeypatch, override, kelly=None, strategy="A"):
    monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", override)
    return _build_buy_rows(
        [_pick(strategy=strategy)], RegimeType.BULL, RiskManager(), 100000.0,
        kelly_params_by_strategy=kelly,
    )


def test_default_stop_unchanged_when_override_off(monkeypatch):
    """KELLY_STOP_OVERRIDE=False（默认）时行为必须与原来完全一致。"""
    rows = _build(monkeypatch, False, {"A": _kelly_params(implied_stop=0.0934)})
    assert abs(rows[0].stop_price - NOMINAL_STOP) < 1e-6, "默认止损被凯利覆盖了"


def test_no_kelly_data_keeps_nominal_stop(monkeypatch):
    """完全不给凯利数据时止损是名义值。"""
    rows = _build(monkeypatch, False)
    assert abs(rows[0].stop_price - NOMINAL_STOP) < 1e-6


def test_rationale_records_implied_stop(monkeypatch):
    """凯利反推值要记进 rationale，便于事后查看依据。"""
    rows = _build(monkeypatch, False, {"A": _kelly_params(implied_stop=0.0934)})
    assert rows[0].rationale["implied_stop_pct"] == 0.0934
    assert rows[0].rationale["kelly_stop_overridden"] is False


def test_override_replaces_stop_when_enabled(monkeypatch):
    rows = _build(monkeypatch, True, {"A": _kelly_params(implied_stop=0.0934)})
    assert abs(rows[0].stop_price - 10.0 * (1 - 0.0934)) < 1e-4
    assert rows[0].rationale["kelly_stop_overridden"] is True


def test_override_skipped_when_kelly_missing(monkeypatch):
    """开关打开但没有凯利数据时不能崩，止损保持名义值。"""
    rows = _build(monkeypatch, True)
    assert abs(rows[0].stop_price - NOMINAL_STOP) < 1e-6
    assert rows[0].rationale["implied_stop_pct"] is None


def test_negative_expectancy_strategy_is_dropped(monkeypatch):
    """implied_stop=None（负期望策略）⇒ 仓位 0 ⇒ 该票不进计划。

    ⚠️ 这是 12-08 设计（spec §5）引入的**行为变更**：
    负期望策略不再按默认仓位建仓。凯利不可用时该票仍照常出计划
    （见 test_no_kelly_data_keeps_nominal_stop）。
    """
    rows = _build(monkeypatch, True, {"A": _kelly_params(implied_stop=None,
                                                          expectancy=-0.001)})
    assert rows == []


def test_unknown_strategy_is_ignored(monkeypatch):
    """策略名对不上时不覆盖。"""
    rows = _build(monkeypatch, True, {"OTHER": _kelly_params(implied_stop=0.5)},
                    strategy="A")
    assert abs(rows[0].stop_price - NOMINAL_STOP) < 1e-6


def test_stop_remains_below_entry_after_override(monkeypatch):
    """覆盖后止损必须仍低于入场价（否则止损失去意义）。"""
    rows = _build(monkeypatch, True, {"A": _kelly_params(implied_stop=0.0934)})
    assert rows[0].stop_price < rows[0].plan_price

class TestKellyStopCacheSafety:
    """默认关闭时，计划缓存键与行数必须与改动前完全一致。

    背景：trade_plan 的缓存键是 params_hash(hash_params)。如果无条件把
    KELLY_STOP_OVERRIDE 并进去，整库缓存会失效、重算时长出第二套行
    （CLAUDE.md「trade_plan 会被回补撑大」）。所以只在**开启**时才换键。
    """

    def test_helper_returns_none_when_override_off(self, monkeypatch):
        """默认关闭时零开销：不发查询，直接 None。"""
        import config
        from plan_builder import _kelly_params_by_strategy
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", False)
        # 故意给一个不存在的库路径：若真去查库会抛异常被吞成 None，
        # 但我们断言的是「压根不查」——用不存在的路径也能安全返回 None。
        assert _kelly_params_by_strategy("/nonexistent/none.db") is None

    def test_helper_returns_mapping_when_override_on(self, monkeypatch, tmp_path):
        import config
        from db_repository import open_db, upsert_pick_outcomes
        from plan_builder import _kelly_params_by_strategy

        db = str(tmp_path / "kb.db")
        conn = open_db(db)
        try:
            rows = []
            for i in range(6):
                rows.append(dict(date="2026-01-%02d" % (i + 1), source="replay",
                                 code="c%d" % i, strategy="A", name="A", kind="",
                                 score=1.0, buy=10.0, stop=9.0, target=12.0,
                                 exit_date="2026-02-01", exit_price=12.0,
                                 outcome_pct=0.20, win=1, exit_reason="target",
                                 labeled_at="t"))
            for i in range(4):
                rows.append(dict(date="2026-01-%02d" % (i + 11), source="replay",
                                 code="d%d" % i, strategy="A", name="A", kind="",
                                 score=1.0, buy=10.0, stop=9.0, target=12.0,
                                 exit_date="2026-02-01", exit_price=9.0,
                                 outcome_pct=-0.10, win=0, exit_reason="stop",
                                 labeled_at="t"))
            upsert_pick_outcomes(conn, rows)
            conn.commit()
        finally:
            conn.close()

        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)
        out = _kelly_params_by_strategy(db)
        assert isinstance(out, dict)
        assert "A" in out
        assert out["A"].implied_stop is not None
        assert out["A"].n == 10   # 完整 KellyParams，不只是 implied_stop

    def test_params_hash_unchanged_when_override_off(self, monkeypatch, tmp_path):
        """默认关闭时 params_hash 必须与「无关卡」的基线完全一致。"""
        import config
        from plan_builder import build_plan

        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", False)
        params = {"regime": "BULL", "capital": 100000, "max_positions": 8,
                  "max_total": 0.95, "max_single": 0.15}

        captured = {}
        import db_repository

        real = db_repository.get_trade_plan_by_date_and_portfolio

        def spy(conn, plan_date, portfolio, phash):
            captured["phash"] = phash
            return real(conn, plan_date, portfolio, phash)

        monkeypatch.setattr(db_repository, "get_trade_plan_by_date_and_portfolio", spy)

        from shared_lib.strategy import params_hash
        baseline = params_hash(params)

        # ⚠️ 注意参数顺序：build_plan(plan_date, db_path)，别写反
        # （写反会在 cwd 里建一个名为日期的 SQLite 文件）。
        db = str(tmp_path / "k.db")
        build_plan("2026-01-02", db, params=params, ignore_capacity=True,
                   paper_trade=False)
        assert captured.get("phash") == baseline, "默认关闭时缓存键不应改变"

    def test_params_hash_changes_when_override_on(self, monkeypatch, tmp_path):
        """开启覆盖后必须换键，否则会命中旧语义的缓存。"""
        import config
        from plan_builder import build_plan
        import db_repository
        from shared_lib.strategy import params_hash

        params = {"regime": "BULL", "capital": 100000, "max_positions": 8,
                  "max_total": 0.95, "max_single": 0.15}
        baseline = params_hash(params)

        captured = {}
        real = db_repository.get_trade_plan_by_date_and_portfolio

        def spy(conn, plan_date, portfolio, phash):
            captured["phash"] = phash
            return real(conn, plan_date, portfolio, phash)

        monkeypatch.setattr(db_repository, "get_trade_plan_by_date_and_portfolio", spy)
        monkeypatch.setattr(config, "KELLY_STOP_OVERRIDE", True)

        db = str(tmp_path / "k2.db")
        build_plan("2026-01-02", db, params=params, ignore_capacity=True,
                   paper_trade=False)
        assert captured.get("phash") != baseline, "开启覆盖后缓存键必须变"
