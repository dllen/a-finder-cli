# tests/test_research_loader.py
"""loader 把 SQLite 读成纯数据结构 —— research/ 其余模块靠它喂数据。"""
import sqlite3
from pathlib import Path

import pytest

from research.loader import load_all

ROOT = Path(__file__).resolve().parent.parent


def _seed(tmp_path):
    db = tmp_path / "t.db"
    conn = sqlite3.connect(str(db))
    conn.executescript("""
    CREATE TABLE daily_picks (
        date TEXT, rank INTEGER, kind TEXT, code TEXT, name TEXT, strategy TEXT,
        buy REAL, stop REAL, target REAL, score REAL);
    CREATE TABLE pick_outcomes (
        date TEXT, source TEXT, code TEXT, strategy TEXT, name TEXT, kind TEXT,
        score REAL, buy REAL, stop REAL, target REAL, exit_date TEXT,
        exit_price REAL, outcome_pct REAL, win INTEGER, labeled_at TEXT,
        exit_reason TEXT);
    CREATE TABLE index_prices (code TEXT, date TEXT, close REAL, source TEXT);
    CREATE TABLE market_regime_daily (date TEXT, regime TEXT, confidence REAL, source TEXT);
    CREATE TABLE strategy_config (
        version INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        active_json TEXT NOT NULL,
        ratios_json TEXT NOT NULL,
        metrics_json TEXT,
        status TEXT NOT NULL CHECK(status IN ('champion','rejected','rolled_back')),
        reason TEXT DEFAULT '');
    """)
    conn.execute("INSERT INTO index_prices VALUES ('sh000300','2026-01-02',100.0,'tencent_index')")
    conn.execute("INSERT INTO index_prices VALUES ('sh000300','2026-01-03',101.0,'tencent_index')")
    conn.execute("INSERT INTO market_regime_daily VALUES ('2026-01-02','bull',0.8,'tencent_index')")
    conn.execute("INSERT INTO market_regime_daily VALUES ('2026-01-03','bear',0.6,'tencent_index')")
    conn.execute(
        "INSERT INTO pick_outcomes VALUES ('2026-01-02','live','000001','回调买入','平安银行',"
        "'买入信号',90.0,10.0,9.0,12.0,'2026-01-09',11.0,0.10,1,'2026-01-09','target')")
    conn.execute(
        "INSERT INTO pick_outcomes VALUES ('2026-01-02','live','000002','回调买入','万科A',"
        "'买入信号',80.0,10.0,9.0,12.0,'2026-01-09',9.0,-0.10,0,'2026-01-09','stop')")
    conn.execute(
        "INSERT INTO pick_outcomes VALUES ('2026-01-02','live','000003','回调买入','保利',"
        "'买入信号',70.0,10.0,9.0,12.0,'2026-01-09',10.0,0.02,1,'2026-01-09','time')")
    conn.execute(
        "INSERT INTO strategy_config (created_at, active_json, ratios_json, status) "
        "VALUES ('2026-01-01T00:00:00', '[\"布林超卖反弹\"]', '{}', 'champion')")
    conn.commit()
    conn.close()
    return db


def test_loader_returns_benchmark_series(tmp_path):
    ctx = load_all(str(_seed(tmp_path)))
    assert len(ctx.benchmark) == 2
    assert ctx.benchmark[0] == ("2026-01-02", 100.0)


def test_loader_returns_regime_map(tmp_path):
    ctx = load_all(str(_seed(tmp_path)))
    assert ctx.regime_by_date["2026-01-02"] == "bull"


def test_loader_returns_active_strategies(tmp_path):
    """champion 的 active_json 才是当前 ACTIVE 策略（列名不是 active）。"""
    ctx = load_all(str(_seed(tmp_path)))
    assert ctx.active_strategies == ["布林超卖反弹"]


def test_loader_active_strategies_empty_when_active_json_is_empty(tmp_path):
    db = _seed(tmp_path)
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT INTO strategy_config (created_at, active_json, ratios_json, status) "
        "VALUES ('2026-01-02T00:00:00', '[]', '{}', 'champion')")
    conn.commit(); conn.close()
    ctx = load_all(str(db))
    assert ctx.active_strategies == []


def test_loader_active_strategies_ignores_non_champion(tmp_path):
    db = _seed(tmp_path)
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT INTO strategy_config (created_at, active_json, ratios_json, status) "
        "VALUES ('2026-01-02T00:00:00', '[\"新高突破\"]', '{}', 'rejected')")
    conn.commit(); conn.close()
    ctx = load_all(str(db))
    assert ctx.active_strategies == ["布林超卖反弹"]


def test_loader_returns_only_judged_samples(tmp_path):
    """样本必须是「已判定」的 —— win 与 exit_reason 都非空。"""
    ctx = load_all(str(_seed(tmp_path)))
    assert len(ctx.samples) == 3
    assert all(s.win is not None for s in ctx.samples)
    assert all(s.exit_reason for s in ctx.samples)


def test_loader_excludes_unlabeled_rows(tmp_path):
    db = _seed(tmp_path)
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT INTO pick_outcomes VALUES ('2026-01-02','live','000004','回调买入','x',"
        "'买入信号',60.0,10.0,9.0,12.0,NULL,NULL,NULL,NULL,NULL,NULL)")
    conn.commit(); conn.close()
    ctx = load_all(str(db))
    assert all(s.code != "000004" for s in ctx.samples)


def test_loader_survives_missing_tables(tmp_path):
    """空库不能崩 —— research 页要能显示「不可得」而不是白屏。"""
    db = tmp_path / "empty.db"
    sqlite3.connect(str(db)).close()
    ctx = load_all(str(db))
    assert ctx.samples == []
    assert ctx.benchmark == []
