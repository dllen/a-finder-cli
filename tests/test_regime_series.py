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


class TestSelectionPathRegime:
    """选股路径的 regime 口径（2026-12-10 起改为**真实指数**）。

    ⚠️ **这一组用例在方案 A 时期是反的** —— 当时锁的是
    「选股路径**不得**读 market_regime_daily」。
    方案 B（2026-12-10，用户拍板）改为选股**也要**用真实指数口径，
    因为旧口径是坏的（bull 只有 6 天 / bear 232 天，实测 530 个交易日）。

    ⇒ 现在锁的是新不变量：
    1. 选股**优先**读 market_regime_daily（真实指数口径）；
    2. 拿不到时**退回旧口径**（不是硬给 SIDEWAYS —— 那会让
       「数据缺失」伪装成「市场横盘」）；
    3. 旧口径的实现仍在（作为兜底，不能删）。
    """

    def test_pick_history_prefers_regime_table(self):
        import pick_history
        src = Path(pick_history.__file__).read_text(encoding="utf-8")
        assert "market_regime_daily" in src, (
            "选股路径应优先读 market_regime_daily（真实指数口径）")
        assert "fetch_market_regime" in src, (
            "选股路径应通过 db_repository.fetch_market_regime 读状态表")

    def test_pick_history_keeps_fallback_caliber(self):
        """旧口径仍在（兜底用）—— 不能把 fallback 删掉。"""
        import inspect
        import pick_history
        src = inspect.getsource(pick_history._detect_market_regime)
        assert "s.prices[-1]" in src, (
            "旧口径的兜底实现被删了 —— 拿不到状态表时就没有退路了")
        assert "detect_regime" in src, (
            "旧口径的兜底实现被删了 —— 拿不到状态表时就没有退路了")

    def test_fallback_is_not_silent_sideways(self):
        """⚠️ 拿不到状态表时**不能**直接返回 SIDEWAYS。

        那样会让「数据缺失」伪装成「市场横盘」——
        最难查的一类静默错误（信号策略会全部按横盘逻辑走）。
        """
        import inspect
        import pick_history
        src = inspect.getsource(pick_history._detect_market_regime)
        # 「股票数 < 20 -> SIDEWAYS」可以留（那是数据不足，不是缺失状态），
        # 但必须**先**尝试读状态表。
        assert src.index("fetch_market_regime") < src.index("len(index_prices) < 20"), (
            "必须先读状态表，读不到才走旧口径")

    def test_regime_table_value_is_used(self, tmp_path):
        """状态表里有值时，选股用它（不再走横截面）。"""
        import db_repository
        import pick_history
        from market_regime import RegimeType

        db = str(tmp_path / "k.db")
        conn = db_repository.open_db(db)
        try:
            conn.execute(
                "INSERT INTO market_regime_daily (date, regime, confidence, source, updated_at) "
                "VALUES (?,?,?,?,?)",
                ("2026-12-09", "bull", 0.5, "tencent_index", "2026-12-09"))
            conn.commit()
            # stocks 传空列表 => 旧口径会返回 SIDEWAYS
            got = pick_history._detect_market_regime([], conn, "2026-12-09")
            assert got == RegimeType.BULL
        finally:
            conn.close()

    def test_missing_date_falls_back(self, tmp_path):
        """状态表没有该日 => 退回旧口径（不是硬给 SIDEWAYS）。"""
        import db_repository
        import pick_history
        from market_regime import RegimeType

        db = str(tmp_path / "k.db")
        conn = db_repository.open_db(db)
        try:
            conn.execute(
                "INSERT INTO market_regime_daily (date, regime, confidence, source, updated_at) "
                "VALUES (?,?,?,?,?)",
                ("2026-12-08", "bull", 0.5, "tencent_index", "2026-12-08"))
            conn.commit()
            got = pick_history._detect_market_regime([], conn, "2026-12-09")
            assert got == RegimeType.SIDEWAYS   # 旧口径（空 stocks）
        finally:
            conn.close()
