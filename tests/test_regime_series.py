import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from index_data_provider import (INDEX_CODE, IndexBar, bars_to_series,
                                 fetch_index_daily, series_map)
from market_regime import RegimeType
from regime_series import MIN_BARS, detect_regime_series, regime_by_date


class TestIndexBars:
    def test_series_map(self):
        bars = [IndexBar("2026-01-02", 10.0), IndexBar("2026-01-01", 9.0)]
        assert series_map(bars) == {"2026-01-01": 9.0, "2026-01-02": 10.0}

    def test_bars_to_series_sorted_by_input(self):
        bars = [IndexBar("2026-01-01", 9.0), IndexBar("2026-01-02", 10.0)]
        assert bars_to_series(bars) == [("2026-01-01", 9.0), ("2026-01-02", 10.0)]


class TestRegimeSeries:
    def test_too_short_series_gives_empty(self):
        """不足 20 根无法判定 -> 返回空，不硬给 SIDEWAYS。

        ⚠️ 硬给 SIDEWAYS 会让「数据不够」伪装成「横盘」，
        那是最难查的一类静默错误。
        """
        dates = ["2026-01-%02d" % (i + 1) for i in range(10)]
        closes = [100.0 + i for i in range(10)]
        assert detect_regime_series(dates, closes) == {}

    def test_uptrend_gives_bull(self):
        """明确上涨 -> bull（这是现行横截面口径给不出的）。"""
        dates = ["2026-%02d-%02d" % (i // 28 + 1, i % 28 + 1) for i in range(60)]
        closes = [100.0 * (1.004 ** i) for i in range(60)]
        res = detect_regime_series(dates, closes)
        assert res[dates[-1]].regime == RegimeType.BULL

    def test_downtrend_gives_bear(self):
        dates = ["2026-%02d-%02d" % (i // 28 + 1, i % 28 + 1) for i in range(60)]
        # 日跌 1%：detect_regime 的 bear 门槛是 weighted < -0.3，
        # 实测日跌 0.4% 只到 conf=0.245（判 sideways），1% 才到 0.470。
        closes = [100.0 * (0.99 ** i) for i in range(60)]
        res = detect_regime_series(dates, closes)
        assert res[dates[-1]].regime == RegimeType.BEAR

    def test_mild_decline_is_sideways_not_bear(self):
        """温和下跌判 sideways（不是 bear）—— 门槛不是 0。"""
        dates = ["2026-%02d-%02d" % (i // 28 + 1, i % 28 + 1) for i in range(60)]
        closes = [100.0 * (0.996 ** i) for i in range(60)]
        res = detect_regime_series(dates, closes)
        assert res[dates[-1]].regime == RegimeType.SIDEWAYS

    def test_first_days_missing_but_last_present(self):
        """前 MIN_BARS-1 天无法判定，但最后一天一定有。"""
        dates = ["2026-%02d-%02d" % (i // 28 + 1, i % 28 + 1) for i in range(60)]
        closes = [100.0 * (1.004 ** i) for i in range(60)]
        res = detect_regime_series(dates, closes)
        assert dates[0] not in res
        assert dates[MIN_BARS - 1] in res
        assert dates[-1] in res

    def test_length_mismatch_raises(self):
        with pytest.raises(ValueError):
            detect_regime_series(["2026-01-01", "2026-01-02"], [1.0])

    def test_regime_by_date_values(self):
        dates = ["2026-%02d-%02d" % (i // 28 + 1, i % 28 + 1) for i in range(60)]
        closes = [100.0 * (1.004 ** i) for i in range(60)]
        m = regime_by_date(dates, closes)
        assert m[dates[-1]] == "bull"


class TestNoFutureLeak:
    def test_regime_for_day_does_not_use_future(self):
        """第 i 天的判定只能用 <= i 的数据（无未来函数）。

        ⚠️ 分层统计会把历史样本归到「当天的状态」——
        若判定时用了未来的数据，历史层就是错的。
        """
        dates = ["2026-%02d-%02d" % (i // 28 + 1, i % 28 + 1) for i in range(80)]
        # 前 40 天横盘，之后暴涨
        closes = [100.0] * 40 + [100.0 * (1.02 ** i) for i in range(40)]
        res = detect_regime_series(dates, closes)
        assert res[dates[39]].regime == RegimeType.SIDEWAYS
        assert res[dates[-1]].regime == RegimeType.BULL


class TestSelectionPathIsolation:
    """⚠️ **选股路径不得读 market_regime_daily**（规格 §8.5 方案 A）。

    新表的口径（真实指数）与选股口径（横截面）完全不同。
    若选股开始读新表 ⇒ 4 个依赖 regime 的策略的选股结果会变，
    那超出了「统计层」的影响面，必须是独立决策。
    """

    def test_pick_history_does_not_reference_regime_daily(self):
        import pick_history
        src = Path(pick_history.__file__).read_text(encoding="utf-8")
        assert "market_regime_daily" not in src, (
            "选股路径不得引用 market_regime_daily"
            "（方案 A：新口径只给分层统计用）")

    def test_pick_history_does_not_import_regime_series(self):
        import pick_history
        src = Path(pick_history.__file__).read_text(encoding="utf-8")
        assert "regime_series" not in src, (
            "选股路径不得使用新的指数口径 regime")

    def test_pick_history_regime_detection_unchanged(self):
        """现行 regime 判定必须还是「横截面」口径（没被改掉）。"""
        import inspect
        import pick_history
        src = inspect.getsource(pick_history._detect_market_regime)
        assert "s.prices[-1]" in src, (
            "选股的 regime 口径被改了 —— 那是独立决策，不在本期范围")
