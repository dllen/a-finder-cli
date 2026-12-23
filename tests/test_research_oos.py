"""样本外切分与分层。"""
from datetime import date, timedelta

import pytest

from research import thresholds as T
from research.oos import (assign_period, by_regime, by_year, purge_tail,
                          split_dates)


def _shift(iso: str, days: int) -> str:
    return (date.fromisoformat(iso) + timedelta(days=days)).isoformat()


def test_split_dates_uses_configured_boundaries():
    # 早于 DEV_FROM / 晚于 HOLDOUT_TO 的日期都不在两个区间里
    dev, holdout = split_dates([_shift(T.DEV_FROM, -1), _shift(T.HOLDOUT_TO, 1)])
    assert dev == []
    assert holdout == []


def test_split_dates_partitions_matching_dates():
    dates = [T.DEV_FROM, T.DEV_TO, T.HOLDOUT_FROM, T.HOLDOUT_TO,
             _shift(T.DEV_FROM, -1), _shift(T.DEV_TO, 1),
             _shift(T.HOLDOUT_TO, 1)]
    dev, holdout = split_dates(dates)
    assert dev == [T.DEV_FROM, T.DEV_TO]
    assert holdout == [T.HOLDOUT_FROM, T.HOLDOUT_TO]
    # 中间空隙（DEV_TO < d < HOLDOUT_FROM）既不在 dev 也不在 holdout
    mid = split_dates([_shift(T.DEV_TO, 1)])
    assert mid == ([], [])


@pytest.mark.parametrize(
    "period,day",
    [
        ("out", _shift(T.DEV_FROM, -1)),
        ("dev", T.DEV_FROM),
        ("dev", T.DEV_TO),
        ("out", _shift(T.DEV_TO, 1)),
        ("out", _shift(T.HOLDOUT_FROM, -1)),
        ("holdout", T.HOLDOUT_FROM),
        ("holdout", T.HOLDOUT_TO),
        ("out", _shift(T.HOLDOUT_TO, 1)),
    ],
)
def test_period_at_configured_boundaries(period, day):
    assert assign_period(day) == period
    dev, holdout = split_dates([day])
    assert dev == ([day] if period == "dev" else [])
    assert holdout == ([day] if period == "holdout" else [])


def test_purge_tail_drops_last_n():
    assert purge_tail(["a", "b", "c", "d"], 2) == ["a", "b"]


def test_purge_tail_zero_keeps_all():
    assert purge_tail(["a", "b"], 0) == ["a", "b"]


def test_by_year_groups_counts_and_win_rate():
    y1 = int(T.DEV_FROM[:4])
    y2 = y1 + 1
    y3 = y1 + 2
    rows = by_year([
        {"date": f"{y1}-01-02", "win": True},
        {"date": f"{y1}-01-03", "win": False},
        {"date": f"{y1}-01-04", "win": None},
        {"date": f"{y1}-01-05"},
        {"date": f"{y2}-01-02", "win": True},
        {"date": f"{y2}-01-03", "win": False},
        {"date": f"{y2}-01-04", "win": True},
        {"date": f"{y3}-01-02", "win": None},
        {"date": f"{y3}-01-03"},
    ])
    assert rows == [
        {"year": y1, "n": 4, "judged": 2, "win_rate": 0.5},
        {"year": y2, "n": 3, "judged": 3, "win_rate": 0.6667},
        {"year": y3, "n": 2, "judged": 0, "win_rate": None},
    ]


def test_by_year_skips_malformed_dates():
    y = int(T.DEV_FROM[:4])
    rows = by_year([
        {"date": "not-a-date", "win": True},
        {"date": "", "win": True},
        {"date": f"{y}-01-02", "win": True},
    ])
    assert rows == [{"year": y, "n": 1, "judged": 1, "win_rate": 1.0}]


def test_by_regime_uses_supplied_map():
    dates = [_shift(T.DEV_FROM, i) for i in range(5)]
    regime_by_date = {
        dates[0]: "bull",
        dates[1]: "bear",
        dates[2]: "bull",
        dates[3]: "bear",
        dates[4]: "bull",
    }
    rows = by_regime([
        {"date": dates[0], "win": True},
        {"date": dates[1], "win": False},
        {"date": dates[2], "win": False},
        {"date": dates[3], "win": None},
        {"date": dates[4], "win": True},
    ], regime_by_date)
    assert rows == [
        {"regime": "bear", "n": 2, "judged": 1, "win_rate": 0.0},
        {"regime": "bull", "n": 3, "judged": 3, "win_rate": 0.6667},
    ]


def test_by_regime_marks_unknown_regime():
    rows = by_regime([{"date": T.DEV_FROM, "win": False}], {})
    assert rows == [
        {"regime": "unknown", "n": 1, "judged": 1, "win_rate": 0.0},
    ]
