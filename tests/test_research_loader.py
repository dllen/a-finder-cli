# tests/test_research_loader.py
"""loader 把 SQLite 读成纯数据结构 —— research/ 其余模块靠它喂数据。"""
import datetime as dt
import sqlite3

from db_repository import get_index_series, get_judged_pick_samples, open_db
from research.loader import load_all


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
    CREATE TABLE daily_prices (
        code TEXT, trade_date TEXT, close REAL, adj_basis TEXT);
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
    conn.execute(
        "INSERT INTO daily_picks (date, rank, kind, code, name, strategy) VALUES "
        "('2026-01-02', 1, '买入信号', '000001', '平安银行', '回调买入（2次）')")
    conn.execute(
        "INSERT INTO daily_picks (date, rank, kind, code, name, strategy) VALUES "
        "('2026-01-02', 2, '买入信号', '000002', '万科A', '回调买入')")
    conn.execute(
        "INSERT INTO daily_picks (date, rank, kind, code, name, strategy) VALUES "
        "('2026-01-02', 3, '买入信号', '000003', '未知股', '不存在的策略')")
    conn.execute(
        "INSERT INTO daily_picks (date, rank, kind, code, name, strategy) VALUES "
        "('2026-01-03', 1, '买入信号', '000001', '平安银行', 'RSI超卖（3次）')")
    conn.execute(
        "INSERT INTO daily_prices (code, trade_date, close, adj_basis) "
        "VALUES ('000001', '2026-01-02', 10.0, 'none')")
    conn.execute(
        "INSERT INTO daily_prices (code, trade_date, close, adj_basis) "
        "VALUES ('000002', '2026-01-02', 20.0, '')")
    conn.execute(
        "INSERT INTO daily_prices (code, trade_date, close, adj_basis) "
        "VALUES ('000001', '2026-01-03', 11.0, 'none')")
    conn.execute(
        "INSERT INTO daily_prices (code, trade_date, close, adj_basis) "
        "VALUES ('000002', '2026-01-03', 21.0, 'qfq')")
    conn.commit()
    conn.close()
    return db


def test_loader_returns_benchmark_series(tmp_path):
    ctx = load_all(str(_seed(tmp_path)))
    assert ctx.benchmark == [("2026-01-02", 100.0), ("2026-01-03", 101.0)]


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
    conn.commit()
    conn.close()
    ctx = load_all(str(db))
    assert ctx.active_strategies == []


def test_loader_active_strategies_ignores_non_champion(tmp_path):
    db = _seed(tmp_path)
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT INTO strategy_config (created_at, active_json, ratios_json, status) "
        "VALUES ('2026-01-02T00:00:00', '[\"新高突破\"]', '{}', 'rejected')")
    conn.commit()
    conn.close()
    ctx = load_all(str(db))
    assert ctx.active_strategies == ["布林超卖反弹"]


def test_loader_returns_only_judged_samples(tmp_path):
    """样本必须是「已判定」的 —— win 与 exit_reason 都非空。"""
    ctx = load_all(str(_seed(tmp_path)))
    assert len(ctx.samples) == 3
    assert all(s.win is not None for s in ctx.samples)
    assert all(s.exit_reason for s in ctx.samples)


def test_loader_samples_carry_exit_date(tmp_path):
    """exit_date 要一路从 pick_outcomes → get_judged_pick_samples → Sample。"""
    ctx = load_all(str(_seed(tmp_path)))
    assert ctx.samples[0].exit_date == "2026-01-09"


def test_loader_excludes_unlabeled_rows(tmp_path):
    db = _seed(tmp_path)
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT INTO pick_outcomes VALUES ('2026-01-02','live','000004','回调买入','x',"
        "'买入信号',60.0,10.0,9.0,12.0,NULL,NULL,NULL,NULL,NULL,NULL)")
    # win 有值但 exit_reason 为空 —— 2026-12-08 事故那类脏行，必须排除。
    conn.execute(
        "INSERT INTO pick_outcomes VALUES ('2026-01-02','live','000005','回调买入','y',"
        "'买入信号',60.0,10.0,9.0,12.0,NULL,NULL,0.05,1,NULL,NULL)")
    conn.commit()
    conn.close()
    ctx = load_all(str(db))
    assert all(s.code not in ("000004", "000005") for s in ctx.samples)


def test_loader_returns_portfolios_by_canonical_strategy(tmp_path):
    """daily_picks 的原始策略名要先归并（「（N次）」后缀 / 未知名剔除）。"""
    ctx = load_all(str(_seed(tmp_path)))
    normalized = {
        sid: {date: sorted(codes) for date, codes in days.items()}
        for sid, days in ctx.portfolios.items()
    }
    assert normalized == {
        "pullback_buy": {"2026-01-02": ["000001", "000002"]},
        "rsi_oversold": {"2026-01-03": ["000001"]},
    }


def test_loader_returns_pick_dates_desc(tmp_path):
    ctx = load_all(str(_seed(tmp_path)))
    assert ctx.pick_dates == ["2026-01-03", "2026-01-02"]


def test_loader_returns_coverage_and_data_through(tmp_path):
    ctx = load_all(str(_seed(tmp_path)))
    assert ctx.daily_coverage == {"2026-01-02": 2, "2026-01-03": 2}
    assert ctx.data_through == "2026-01-03"


def test_loader_detects_mixed_adj_basis(tmp_path):
    ctx = load_all(str(_seed(tmp_path)))
    # 01-02 的 'none' 与 '' 是同一口径（都算 none）⇒ 不算混用。
    assert ctx.adj_basis_mixed_dates == ["2026-01-03"]


def test_loader_mixed_basis_treats_null_as_none(tmp_path):
    """NULL + qfq 也是混口径 —— 原查询的 IS NOT NULL 会漏掉它。"""
    db = _seed(tmp_path)
    conn = sqlite3.connect(str(db))
    conn.execute(
        "UPDATE daily_prices SET adj_basis=NULL "
        "WHERE trade_date='2026-01-03' AND adj_basis='none'")
    conn.commit()
    conn.close()
    ctx = load_all(str(db))
    assert ctx.adj_basis_mixed_dates == ["2026-01-03"]


def test_loader_loads_stock_universe(tmp_path):
    """stocks 走真实 build_market_from_db：221 根 K 线才进股票池。"""
    db = tmp_path / "market.db"
    conn = open_db(str(db))
    conn.execute("INSERT INTO hs300_metadata (code, name) VALUES ('000001', '平安银行')")
    start = dt.date(2025, 1, 1)
    conn.executemany(
        "INSERT INTO daily_prices (code, trade_date, close, volume, turnover, amount, pct_change) "
        "VALUES ('000001', ?, ?, ?, ?, ?, ?)",
        [((start + dt.timedelta(days=i)).isoformat(), 10.0 + i * 0.01,
          1000.0 + i, 1.0, 10000.0 + i, 0.01) for i in range(221)],
    )
    conn.commit()
    conn.close()
    ctx = load_all(str(db))
    assert len(ctx.stocks) == 1
    assert ctx.stocks[0].code == "000001"


def test_loader_survives_missing_tables(tmp_path):
    """空库不能崩 —— research 页要能显示「不可得」而不是白屏。"""
    db = tmp_path / "empty.db"
    sqlite3.connect(str(db)).close()
    ctx = load_all(str(db))
    assert ctx.samples == []
    assert ctx.benchmark == []
    assert ctx.portfolios == {}
    assert ctx.stocks == []


def test_get_judged_pick_samples_requires_win_and_exit_reason(tmp_path):
    """直接锁住 repository helper 的「已判定」判据 —— 两个条件缺一不可。"""
    db = _seed(tmp_path)
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT INTO pick_outcomes VALUES ('2026-01-02','live','000004','回调买入','x',"
        "'买入信号',60.0,10.0,9.0,12.0,NULL,NULL,0.05,1,NULL,NULL)")
    conn.execute(
        "INSERT INTO pick_outcomes VALUES ('2026-01-02','live','000005','回调买入','y',"
        "'买入信号',60.0,10.0,9.0,12.0,NULL,NULL,NULL,NULL,NULL,'time')")
    conn.commit()
    rows = get_judged_pick_samples(conn)
    conn.close()
    assert {r["code"] for r in rows} == {"000001", "000002", "000003"}
    assert all(r["win"] is not None and r["exit_reason"] for r in rows)


def test_get_judged_pick_samples_missing_table_returns_empty():
    conn = sqlite3.connect(":memory:")
    assert get_judged_pick_samples(conn) == []
    conn.close()


def test_get_index_series_returns_sorted_series(tmp_path):
    conn = sqlite3.connect(str(_seed(tmp_path)))
    assert get_index_series(conn) == [("2026-01-02", 100.0), ("2026-01-03", 101.0)]
    conn.close()


def test_get_index_series_missing_table_returns_empty():
    conn = sqlite3.connect(":memory:")
    assert get_index_series(conn) == []
    conn.close()
