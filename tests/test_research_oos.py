# tests/test_research_oos.py
"""样本外切分与分层。"""
from research import thresholds as T
from research.oos import (assign_period, by_regime, by_year, purge_tail,
                           split_dates)


def test_split_dates_uses_configured_boundaries():
    # 2024-01-01 早于 DEV_FROM；2026-12-01 晚于 HOLDOUT_TO —— 都不在两个区间里
    dev, holdout = split_dates(["2024-01-01", "2026-12-01"])
    assert dev == []
    assert holdout == []


def test_split_dates_partitions_matching_dates():
    # ⚠️ "2026-09-01" 不在 dev 区间（DEV_TO=2026-08-24）—— 要用区间内的日期
    dates = [T.DEV_FROM, "2026-01-15", T.HOLDOUT_FROM, T.HOLDOUT_TO, "2026-12-01"]
    dev, holdout = split_dates(dates)
    assert dev == [T.DEV_FROM, "2026-01-15"]
    assert holdout == [T.HOLDOUT_FROM, T.HOLDOUT_TO]
    assert "2026-12-01" not in dev and "2026-12-01" not in holdout
    # 中间空隙（DEV_TO < d < HOLDOUT_FROM）既不在 dev 也不在 holdout
    mid = split_dates(["2026-09-01"])
    assert mid == ([], [])


def test_purge_tail_drops_last_n():
    assert purge_tail(["a", "b", "c", "d"], 2) == ["a", "b"]


def test_purge_tail_zero_keeps_all():
    assert purge_tail(["a", "b"], 0) == ["a", "b"]


def test_dev_range_is_already_purged():
    """DEV_TO 必须已经比 HOLDOUT_FROM 早 EMBARGO_DAYS 个交易日（按真实交易日数）。"""
    from datetime import date
    from market_calendar import trading_days
    days = trading_days(date.fromisoformat(T.DEV_FROM), date.fromisoformat(T.HOLDOUT_FROM))
    if not days:
        import pytest
        pytest.skip("交易日历不可用")
    i = days.index(T.DEV_TO); j = days.index(T.HOLDOUT_FROM)
    assert j - i > T.EMBARGO_DAYS   # DEV_TO 的 +10 日标签窗口不能碰到 HOLDOUT_FROM


def test_assign_period_labels_holdout():
    assert assign_period(T.HOLDOUT_FROM) == "holdout"
    assert assign_period(T.DEV_FROM) == "dev"
    assert assign_period("2020-01-01") == "out"


def test_by_year_groups_and_counts():
    rows = by_year([{"date": "2025-01-02", "x": 1}, {"date": "2026-01-02", "x": 2},
                     {"date": "2026-01-03", "x": 3}])
    assert {r["year"]: r["n"] for r in rows} == {2025: 1, 2026: 2}


def test_by_regime_uses_supplied_map():
    rows = by_regime([{"date": "2026-01-02"}, {"date": "2026-01-03"}],
                     {"2026-01-02": "bull", "2026-01-03": "bear"})
    assert {r["regime"]: r["n"] for r in rows} == {"bull": 1, "bear": 1}


def test_by_regime_marks_unknown_regime():
    rows = by_regime([{"date": "2026-01-02"}], {})
    assert rows[0]["regime"] == "unknown"
