# tests/test_research_provenance.py
"""daily_picks 的溯源列：从今天起有值，历史行留 NULL。"""
import sqlite3

import pick_history as ph
from candidate_rules import DEFAULT_STRATEGY_RATIOS
from db_repository import (
    dataset_version,
    open_db,
    parameters_hash,
    ratios_hash,
    universe_version,
)
from pick_history import upsert_picks
from strategies.adapter import merged_strategy_ratios

PICK = {"rank": 1, "code": "000001", "name": "平安银行",
        "strategy": "回调买入", "buy": 10.0, "stop": 9.0,
        "target": 12.0, "score": 90.0}


def test_upsert_picks_writes_provenance(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    n = upsert_picks(conn, "2026-12-23", "买入信号",
                     [dict(PICK)],
                     provenance={"dataset_version": "v1", "strategy_version": "1.0.0",
                                 "parameters_hash": "sha256:abc",
                                 "universe_version": "sha256:def",
                                 "benchmark_id": "sh000300"})
    assert n == 1
    row = conn.execute(
        "SELECT dataset_version, strategy_version, parameters_hash, "
        "universe_version, benchmark_id FROM daily_picks").fetchone()
    assert row == ("v1", "1.0.0", "sha256:abc", "sha256:def", "sh000300")
    conn.close()


def test_provenance_is_optional_and_defaults_to_null(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    upsert_picks(conn, "2026-12-23", "买入信号",
                 [{"rank": 1, "code": "000001", "name": "x", "strategy": "s",
                   "buy": 1.0, "stop": 1.0, "target": 1.0, "score": 1.0}])
    row = conn.execute("SELECT dataset_version FROM daily_picks").fetchone()
    assert row[0] is None
    conn.close()


def test_universe_version_is_stable_and_sensitive(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    conn.execute("INSERT INTO hs300_constituents VALUES ('000001','平安','SZ','x')")
    v1 = universe_version(conn)
    conn.execute("INSERT INTO hs300_constituents VALUES ('600000','浦发','SH','x')")
    v2 = universe_version(conn)
    assert v1 and v2 and v1 != v2
    conn.close()


# ------------------------------------------------ 补：版本指纹的边界与敏感性


def test_version_functions_handle_missing_tables():
    conn = sqlite3.connect(":memory:")
    assert universe_version(conn) == ""
    assert dataset_version(conn) == ""
    assert parameters_hash(conn) == ""
    conn.close()


def test_universe_version_ignores_insert_order(tmp_path):
    a = open_db(str(tmp_path / "a.db"))
    b = open_db(str(tmp_path / "b.db"))
    a.execute("INSERT INTO hs300_constituents VALUES ('000001','平安','SZ','x')")
    a.execute("INSERT INTO hs300_constituents VALUES ('600000','浦发','SH','x')")
    b.execute("INSERT INTO hs300_constituents VALUES ('600000','浦发','SH','x')")
    b.execute("INSERT INTO hs300_constituents VALUES ('000001','平安','SZ','x')")
    assert universe_version(a) == universe_version(b)
    a.close()
    b.close()


def test_universe_version_is_empty_without_constituents(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    assert universe_version(conn) == ""
    conn.close()


def _insert_price(conn, code, date, basis):
    conn.execute(
        "INSERT INTO daily_prices (code, trade_date, close, adj_basis) "
        "VALUES (?, ?, ?, ?)",
        (code, date, 10.0, basis),
    )


def test_dataset_version_sees_latest_date_count_and_rows(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    _insert_price(conn, "000001", "2026-12-23", "none")
    v1 = dataset_version(conn)
    _insert_price(conn, "600000", "2026-12-23", "none")
    v2 = dataset_version(conn)
    assert v1.startswith("sha256:") and len(v1) == len("sha256:") + 16
    assert v1 != v2  # 覆盖只数 / 行数变了

    _insert_price(conn, "000001", "2026-12-24", "none")
    v3 = dataset_version(conn)
    assert v3 != v2  # 最新日变了
    conn.close()


def test_dataset_version_mixed_basis_treats_null_and_blank_as_none(tmp_path):
    """NULL / '' / 'none' 是同一口径（与 loader 一致），不能算「混口径」。"""
    conn = open_db(str(tmp_path / "t.db"))
    _insert_price(conn, "000001", "2026-12-23", None)
    _insert_price(conn, "600000", "2026-12-23", "")
    _insert_price(conn, "600519", "2026-12-23", "none")
    uniform = dataset_version(conn)

    conn.execute("UPDATE daily_prices SET adj_basis = 'qfq' WHERE code = '600519'")
    mixed = dataset_version(conn)

    assert uniform != mixed
    conn.close()


def test_parameters_hash_uses_canonical_json_and_latest_champion(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    assert parameters_hash(conn) == ""

    conn.execute(
        "INSERT INTO strategy_config (created_at, active_json, ratios_json, status) "
        "VALUES ('2026-12-01', '[]', '{\"a\": 1, \"b\": 2}', 'champion')"
    )
    h1 = parameters_hash(conn)
    assert h1.startswith("sha256:") and len(h1) == len("sha256:") + 16

    # 键顺序 / 空格不同 ⇒ 同一个指纹
    conn.execute(
        "INSERT INTO strategy_config (created_at, active_json, ratios_json, status) "
        "VALUES ('2026-12-02', '[]', '{\"b\":2,\"a\":1}', 'champion')"
    )
    assert parameters_hash(conn) == h1

    # 非 champion 的更新不改变当前生效参数指纹
    conn.execute(
        "INSERT INTO strategy_config (created_at, active_json, ratios_json, status) "
        "VALUES ('2026-12-03', '[]', '{\"a\":9}', 'rejected')"
    )
    assert parameters_hash(conn) == h1

    # 新的 champion 参数值变了 ⇒ 指纹变
    conn.execute(
        "INSERT INTO strategy_config (created_at, active_json, ratios_json, status) "
        "VALUES ('2026-12-04', '[]', '{\"a\":1,\"b\":3}', 'champion')"
    )
    assert parameters_hash(conn) != h1
    conn.close()


def test_parameters_hash_handles_missing_champion_or_bad_json(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    # 有配置但不是 champion
    conn.execute(
        "INSERT INTO strategy_config (created_at, active_json, ratios_json, status) "
        "VALUES ('2026-12-01', '[]', '{\"a\":1}', 'rejected')"
    )
    assert parameters_hash(conn) == ""
    # 坏 JSON 不能让整条选股链炸
    conn.execute(
        "INSERT INTO strategy_config (created_at, active_json, ratios_json, status) "
        "VALUES ('2026-12-02', '[]', 'not-json', 'champion')"
    )
    assert parameters_hash(conn) == ""
    conn.close()


def test_ratios_hash_matches_golden_value():
    """golden：固定 ratios 必须得出固定指纹（不能只让被测函数自己和自己比）。"""
    assert ratios_hash({"a": 1, "b": 0.5}) == "sha256:5e3fb6d0f85ec7cd"
    # 键顺序无关（json sort_keys）
    assert ratios_hash({"b": 0.5, "a": 1}) == "sha256:5e3fb6d0f85ec7cd"


def test_pick_provenance_unknown_values_become_null():
    """未知的版本值写 NULL，而不是空字符串。"""
    bare = sqlite3.connect(":memory:")
    prov = ph.pick_provenance(bare)
    assert prov == {
        "dataset_version": None,
        "strategy_version": "1.0.0",
        "parameters_hash": None,
        "universe_version": None,
        "benchmark_id": "sh000300",
    }
    bare.close()


def test_unknown_provenance_values_are_stored_as_null(tmp_path):
    """空库上 parameters_hash / universe_version 未知 ⇒ 列里真的是 NULL。"""
    conn = open_db(str(tmp_path / "t.db"))
    prov = ph.pick_provenance(conn)
    assert prov["parameters_hash"] is None
    assert prov["universe_version"] is None
    upsert_picks(conn, "2026-12-23", "买入信号", [dict(PICK)], provenance=prov)
    row = conn.execute(
        "SELECT parameters_hash, universe_version FROM daily_picks"
    ).fetchone()
    assert row == (None, None)
    conn.close()


def test_pick_provenance_prefers_explicit_ratios_over_champion(tmp_path):
    """给了实际生效的 ratios 就不能再记 champion 配置里的 ratios。"""
    conn = open_db(str(tmp_path / "t.db"))
    conn.execute(
        "INSERT INTO strategy_config (created_at, active_json, ratios_json, status) "
        "VALUES ('now', '[]', '{\"a\":1}', 'champion')"
    )
    prov = ph.pick_provenance(conn, ratios={"b": 2})
    assert prov["parameters_hash"] == ratios_hash({"b": 2})
    assert prov["parameters_hash"] != parameters_hash(conn)
    conn.close()


# ------------------------------------------------ 补：写入路径都要带 provenance


def _seed_pick_db(db):
    conn = open_db(db)
    conn.execute(
        "INSERT INTO strategy_config (created_at, active_json, ratios_json, status) "
        "VALUES ('now', '[\"布林超卖反弹\"]', '{\"a\":1}', 'champion')"
    )
    conn.execute(
        "INSERT INTO daily_prices (code, trade_date, close, adj_basis) "
        "VALUES ('600519', '2026-08-27', 1500.0, 'none')"
    )
    conn.execute("INSERT INTO hs300_constituents VALUES ('600519','茅台','SH','x')")
    conn.commit()
    conn.close()


def _patch_builders(monkeypatch):
    pick = [dict(PICK)]
    monkeypatch.setattr(ph, "build_market_from_db", lambda *a, **k: [object()])
    monkeypatch.setattr(ph, "build_ma_picks", lambda *a, **k: pick)
    monkeypatch.setattr(ph, "build_buy_picks", lambda *a, **k: pick)
    monkeypatch.setattr(ph, "_detect_market_regime", lambda *a, **k: ph.RegimeType.SIDEWAYS)
    monkeypatch.setattr(ph, "build_signal_strategy_picks", lambda *a, **k: pick)
    monkeypatch.setattr(ph, "build_multi_factor_picks", lambda *a, **k: pick)
    monkeypatch.setattr(ph, "build_top_winrate_picks", lambda *a, **k: pick)


def test_run_picks_writes_provenance_for_all_five_boards(tmp_path, monkeypatch):
    """5 个榜单的写入路径都必须带 provenance（不只买入信号板）。"""
    db = str(tmp_path / "t.db")
    _seed_pick_db(db)
    _patch_builders(monkeypatch)

    result = ph.run_picks(db, top=10, do_sync=False)
    assert result["winrate"] == result["ma"] == result["buy"] == 1
    assert result["signal"] == result["multi"] == 1

    conn = open_db(db)
    try:
        expected = (dataset_version(conn), "1.0.0", parameters_hash(conn),
                    universe_version(conn), "sh000300")
        assert all(v for v in expected)  # 这套 fixture 里 5 个值都非空
        rows = conn.execute(
            "SELECT DISTINCT kind, dataset_version, strategy_version, "
            "parameters_hash, universe_version, benchmark_id FROM daily_picks "
            "ORDER BY kind"
        ).fetchall()
        assert len(rows) == 5
        assert {r[0] for r in rows} == {"高胜率", "均线", "买入信号", "信号策略", "多因子"}
        for r in rows:
            assert r[1:] == expected
    finally:
        conn.close()


def test_batch_mode_writes_provenance_for_all_four_boards(tmp_path, monkeypatch):
    """`--batch` 走另一条写入路径：不能漏传 provenance。"""
    import datetime as dt
    import sys

    db = str(tmp_path / "t.db")
    _seed_pick_db(db)

    today = dt.date.today()
    trade_dates = []
    for i in range(1, 20):
        d = today - dt.timedelta(days=i)
        if d.weekday() < 5:
            trade_dates.append(d.isoformat())
        if len(trade_dates) >= 5:
            break

    conn = open_db(db)
    for td in trade_dates:
        conn.execute(
            "INSERT INTO daily_prices (code, trade_date, close, adj_basis) "
            "VALUES ('000001', ?, 10.0, 'none')", (td,)
        )
    conn.commit()
    conn.close()

    _patch_builders(monkeypatch)
    passed_strategies = {"布林超卖反弹"}
    monkeypatch.setattr(ph, "load_passed_strategies", lambda *a, **k: set(passed_strategies))
    captured = {}

    def fake_ma(stocks, top, passed=None, regime=None, ratios=None):
        captured["ratios"] = ratios
        return [dict(PICK)]

    monkeypatch.setattr(ph, "build_ma_picks", fake_ma)
    monkeypatch.setattr(sys, "argv",
                        ["pick_history.py", "--db", db, "--no-sync", "--batch"])
    ph.main()

    expected_ratios = merged_strategy_ratios(set(passed_strategies))
    assert captured["ratios"] == expected_ratios

    conn = open_db(db)
    try:
        expected = (dataset_version(conn), "1.0.0", ratios_hash(expected_ratios),
                    universe_version(conn), "sh000300")
        rows = conn.execute(
            "SELECT DISTINCT date, kind, dataset_version, strategy_version, "
            "parameters_hash, universe_version, benchmark_id FROM daily_picks "
            "WHERE date IN (%s)" % ",".join("?" * len(trade_dates)),
            tuple(trade_dates),
        ).fetchall()
        assert len(rows) == 5 * 4
        assert {r[1] for r in rows} == {"均线", "买入信号", "信号策略", "多因子"}
        for r in rows:
            assert r[2:] == expected, r
    finally:
        conn.close()


def test_run_picks_hashes_effective_default_ratios_when_champion_has_no_active(tmp_path, monkeypatch):
    """champion active=[] ⇒ build_ma_picks 不传 ratios ⇒ 实际生效的是 DEFAULT。"""
    db = str(tmp_path / "t.db")
    _seed_pick_db(db)
    conn = open_db(db)
    champion_ratios = {"多均线突破": 0.9, "多均线回踩": 0.1}
    conn.execute(
        "UPDATE strategy_config SET active_json='[]', ratios_json=? "
        "WHERE status='champion'",
        ('{"多均线突破": 0.9, "多均线回踩": 0.1}',),
    )
    conn.commit()
    conn.close()

    _patch_builders(monkeypatch)
    ph.run_picks(db, top=10, do_sync=False)

    conn = open_db(db)
    try:
        rows = conn.execute(
            "SELECT DISTINCT parameters_hash FROM daily_picks"
        ).fetchall()
        assert rows == [(ratios_hash(DEFAULT_STRATEGY_RATIOS),)]
        assert rows[0][0] != ratios_hash(champion_ratios)
        assert rows[0][0] != parameters_hash(conn)
    finally:
        conn.close()
