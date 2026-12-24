"""指数落库 + 回测基准必须换成真实沪深300。"""
import sqlite3
from pathlib import Path

import pytest

from db_repository import get_index_series, open_db, upsert_index_prices
from domain_models import Stock
import ma_backtest

ROOT = Path(__file__).resolve().parent.parent


def test_upsert_and_read_series(tmp_path):
    db = tmp_path / "t.db"
    conn = open_db(str(db))
    n = upsert_index_prices(conn, [{"date": "2026-01-02", "close": 100.0},
                                    {"date": "2026-01-03", "close": 101.0}])
    assert n == 2
    series = get_index_series(conn)
    assert series == [("2026-01-02", 100.0), ("2026-01-03", 101.0)]
    conn.close()


def test_upsert_is_idempotent(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    rows = [{"date": "2026-01-02", "close": 100.0}]
    upsert_index_prices(conn, rows)
    upsert_index_prices(conn, rows)
    assert len(get_index_series(conn)) == 1
    conn.close()


def test_empty_rows_noop(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    assert upsert_index_prices(conn, []) == 0
    conn.close()


def test_ma_backtest_no_longer_uses_equal_weight_benchmark():
    """ma_backtest.py 不能再用「全部 aligned_stocks 等权均值」当基准 —— 它与真实指数方向相反。"""
    src = (ROOT / "ma_backtest.py").read_text(encoding="utf-8")
    assert "benchmark_daily_return" not in src, "仍在用等权均价基准"
    assert "get_index_series" in src or "index_prices" in src, "没有换成真实指数"


def test_sync_script_has_sys_path_fallback():
    """CI 用 `python3 scripts/xxx.py` 调用 ⇒ sys.path[0] 是 scripts/ ⇒ 必须兜底。"""
    src = (ROOT / "scripts" / "sync_index_prices.py").read_text(encoding="utf-8")
    assert "sys.path.insert" in src


# ---------- 新增：真实基准的读取/对齐行为 ----------


def _stock(code="000001", length=230, prices=None):
    if prices is None:
        prices = [10.0 + i * 0.01 for i in range(length)]
    return Stock(
        code=code, name="测试", pe=10, pb=1, peg=1,
        revenue_growth=0.1, profit_growth=0.1, roe=0.1, cashflow=0.1,
        prices=prices, volumes=[1000] * length,
    )


def test_run_backtest_fails_loudly_without_index_prices(monkeypatch):
    """没有指数数据时必须明确失败，不许静默回退到等权均价代理。"""
    ma_backtest.set_benchmark_closes(None)
    try:
        with pytest.raises(SystemExit) as exc:
            ma_backtest.run_backtest([_stock()], {}, top=1, backtest_days=5)
        assert "index_prices" in str(exc.value)
    finally:
        ma_backtest.set_benchmark_closes(None)


def test_run_backtest_benchmark_uses_last_aligned_len_closes(monkeypatch):
    """基准必须取 index 序列尾部 aligned_len 个收盘价，不做等权代理。"""
    stock = _stock(length=230)
    # 前 20 根故意是干扰值 —— 只能被截掉，不能参与对齐。
    closes = [1.0 + i for i in range(20)] + [100.0 + i for i in range(230)]
    ma_backtest.set_benchmark_closes(closes)
    try:
        result = ma_backtest.run_backtest([stock], {}, top=1, backtest_days=5)
    finally:
        ma_backtest.set_benchmark_closes(None)
    # 回测 5 天：end_idx 224..228 ⇒ 使用 closes 的末尾 229 / 224 两天
    assert result["backtest_days"] == 5
    assert result["benchmark_return"] == pytest.approx(closes[-1] / closes[-6] - 1)
    assert result["benchmark_missing_days"] == 0


def test_run_backtest_skips_and_counts_days_missing_benchmark():
    """基准缺一天 ⇒ 跳过该期并计数，不能当成 0 收益。"""
    stock = _stock(length=230)
    closes = [100.0 + i for i in range(230)]
    closes[225] = None  # 影响 (224→225) 与 (225→226) 两期
    ma_backtest.set_benchmark_closes(closes)
    try:
        result = ma_backtest.run_backtest([stock], {}, top=1, backtest_days=5)
    finally:
        ma_backtest.set_benchmark_closes(None)
    assert result["benchmark_missing_days"] == 2
    # 剩下 3 期：(226→227)、(227→228)、(228→229)
    expected = closes[227] / closes[226] * closes[228] / closes[227] * closes[229] / closes[228] - 1
    assert result["benchmark_return"] == pytest.approx(expected)


def test_run_backtest_too_short_index_does_not_hard_align():
    """index 根数不够 ⇒ 缺失的前缀不能拿别的值顶，也不能静默报 0 基准。"""
    stock = _stock(length=230)
    closes = [100.0]
    ma_backtest.set_benchmark_closes(closes)
    try:
        with pytest.raises(SystemExit) as exc:
            ma_backtest.run_backtest([stock], {}, top=1, backtest_days=5)
        assert "index_prices" in str(exc.value)
    finally:
        ma_backtest.set_benchmark_closes(None)


def test_load_benchmark_closes_aligns_by_trade_date(tmp_path):
    """按交易日对日期：index 缺了窗口第一天、多一天更早的，也不能错位硬套。"""
    db_path = str(tmp_path / "t.db")
    conn = open_db(db_path)
    dates = [f"2025-day-{i:03d}" for i in range(225)]
    for i, date in enumerate(dates):
        conn.execute(
            "INSERT INTO daily_prices (code, trade_date, close) VALUES (?, ?, ?)",
            ("000001", date, 10.0 + i),
        )
    rows = [{"date": "2024-12-31", "close": 99.0}] + [
        {"date": dates[i], "close": 1000.0 + i} for i in range(1, 225)
    ]
    upsert_index_prices(conn, rows)
    conn.commit()
    conn.close()

    out = ma_backtest.load_benchmark_closes(db_path, [_stock(length=225)])
    assert len(out) == 225
    assert out[0] is None  # 窗口第一天 index 没有
    assert out[1] == 1001.0
    assert out[-1] == 1224.0


def test_shortest_suspended_stock_is_not_used_as_benchmark_date_anchor(tmp_path):
    """最短股票停牌在更早日期时，基准必须用全体交易日网格的尾部窗口。"""
    db_path = str(tmp_path / "t.db")
    conn = open_db(db_path)
    dates = [f"2025-grid-{i:03d}" for i in range(230)]
    for i, date in enumerate(dates):
        conn.execute(
            "INSERT INTO daily_prices (code, trade_date, close) VALUES (?, ?, ?)",
            ("000001", date, 10.0 + i),  # 正常股票：230 根，走到最新
        )
    for i, date in enumerate(dates[:221]):
        conn.execute(
            "INSERT INTO daily_prices (code, trade_date, close) VALUES (?, ?, ?)",
            ("000002", date, 20.0 + i),  # 停牌股：221 根，停在更早日期
        )
    upsert_index_prices(conn, [
        {"date": dates[i], "close": 5000.0 + i} for i in range(9, 230)
    ])
    conn.commit()
    conn.close()

    normal = _stock(code="000001", length=230)
    suspended = _stock(code="000002", length=221)
    out = ma_backtest.load_benchmark_closes(db_path, [suspended, normal])

    assert len(out) == 221
    # 正确窗口 = 全体交易日网格最后 221 天 = dates[9:]，不是停牌股的 dates[:221]。
    assert out[0] == 5009.0
    assert out[-1] == 5229.0
    assert None not in out
