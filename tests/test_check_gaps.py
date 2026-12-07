"""缺口扫描脚本（scripts/check_gaps.py）的测试。"""

import datetime as dt
import importlib.util
import sqlite3
from pathlib import Path

import pytest

from db_repository import open_db

_SPEC = importlib.util.spec_from_file_location(
    "check_gaps",
    Path(__file__).resolve().parent.parent / "scripts" / "check_gaps.py",
)
gaps_mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gaps_mod)


def _seed(conn, date, codes):
    for c in codes:
        conn.execute(
            "INSERT INTO daily_prices (code, trade_date, open, close, high, low,"
            " volume, amount) VALUES (?,?,1,1,1,1,1,1)",
            (c, date),
        )
    conn.commit()


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "m.db")
    conn = open_db(path)
    yield path, conn
    conn.close()


def test_no_gap_when_all_days_full(db):
    path, conn = db
    for d in ("2026-10-19", "2026-10-20", "2026-10-21", "2026-10-22", "2026-10-23"):
        _seed(conn, d, [f"6000{i:02d}" for i in range(300)])
    report = gaps_mod.find_gaps(path, days=5, min_codes=280,
                                today=gaps_mod.dt.date(2026, 10, 23))
    assert report["gaps"] == []
    assert report["checked"] == 5


def test_detects_day_missing_entirely(db):
    path, conn = db
    for d in ("2026-10-19", "2026-10-21"):
        _seed(conn, d, [f"6000{i:02d}" for i in range(300)])
    report = gaps_mod.find_gaps(path, days=3, min_codes=280,
                                today=gaps_mod.dt.date(2026, 10, 21))
    dates = [g["date"] for g in report["gaps"]]
    assert "2026-10-20" in dates
    assert all(g["codes"] < 280 for g in report["gaps"])


def test_detects_partial_day(db):
    path, conn = db
    _seed(conn, "2026-10-21", [f"6000{i:02d}" for i in range(50)])   # 只有 50 只
    report = gaps_mod.find_gaps(path, days=1, min_codes=280,
                                today=gaps_mod.dt.date(2026, 10, 21))
    assert report["gaps"] == [{"date": "2026-10-21", "codes": 50}]
    assert report["worst"] == 50


def test_weekends_not_counted(db):
    path, conn = db
    # 2026-10-24/25 是周末，不应出现在 checked 里
    report = gaps_mod.find_gaps(path, days=10, min_codes=1,
                                today=gaps_mod.dt.date(2026, 10, 26))
    checked_dates = [g["date"] for g in report["gaps"]]
    assert "2026-10-24" not in checked_dates
    assert "2026-10-25" not in checked_dates


def test_cli_exit_codes(db):
    path, conn = db
    _seed(conn, "2026-10-21", [f"6000{i:02d}" for i in range(300)])
    base = ["--db", path, "--today", "2026-10-21", "--min-codes", "280"]
    assert gaps_mod.main(base + ["--days", "1"]) == 0
    assert gaps_mod.main(base + ["--days", "5"]) == 1
    assert gaps_mod.main(["--db", path + ".nope"]) == 2


class TestTodayIsTimeAware:
    """**当天**要不要算期望，取决于「行情出了没有」（2026-11-05 修）。

    两次踩坑，方向相反 —— 所以规则必须按**时间**判断：

    - 收盘**前**跑：当天必然 0 只 ⇒ 假缺口 ⇒ 「补抓后仍有缺口则失败」永远红、
      `clean` 恒 false ⇒ 谱系永远存不进去；
    - 收盘**后**跑（实测 20:34 北京）：当天数据**已经有了**，却仍被「整天排除」
      ⇒ **当天的数据永远补不进谱系**（谱系卡在 2026-11-04 就是这么来的）。

    ⇒ 北京时间 **15:30** 之后，当天算期望。这里用 monkeypatch 控制 `_beijing_now`，
    不依赖跑测试的真实时间（否则白天/晚上跑结果不同，测试会飘）。
    """

    def _patch_now(self, monkeypatch, hour, minute, day=None):
        day = day or dt.date.today()
        fixed = dt.datetime(day.year, day.month, day.day, hour, minute,
                            tzinfo=dt.timezone(dt.timedelta(hours=8)))
        monkeypatch.setattr(gaps_mod, "_beijing_now", lambda: fixed)
        return day

    #: 固定的「今天」。用固定日期而不是真实今天，本 class 才是确定的 ——
    #: `_patch_now` 已经把 `_beijing_now()` 整体替换掉，`today` 没有理由
    #: 跟着真实日历走。
    #:
    #: ⚠️ 2026-12-07 修：这里原先用 `_weekday_day()`（跟着真实今天走）+
    #: `day - timedelta(days=1)` 当「上一个交易日」。**周一跑测试时
    #: `day - 1` 是周日**（不是交易日）⇒ seed 进去的数据不被认作前一日
    #: ⇒ 真正的上一交易日（周五）被判成缺口 ⇒ 「收盘前不该报缺口」用例假红。
    #: 这类 bug 只在**周一和长假之后**复现，极难联想 —— 所以现在两个都改掉：
    #: 日期固定，且「上一交易日」用真日历算。
    _TRADING_DAY = dt.date(2026, 10, 22)   # 周四，与同文件其他用例同一周

    @staticmethod
    def _prev_trading_day(day):
        """真正的上一个**交易日**（不是简单的 `day - 1`）。

        周一的前一交易日是上周五；长假后可能更远。
        """
        from market_calendar import trading_days
        # 回看 15 个自然日，足够覆盖周末 + 一般长假
        days = trading_days(day - dt.timedelta(days=15),
                            day - dt.timedelta(days=1))
        if days:
            return dt.date.fromisoformat(days[-1])
        # chinese_calendar 不可用时的兜底：只跳周末
        d = day - dt.timedelta(days=1)
        while d.weekday() >= 5:
            d -= dt.timedelta(days=1)
        return d

    def test_prev_trading_day_skips_weekend(self):
        """回归锁：`_prev_trading_day` 必须跨过周末。

        ⚠️ 2026-12-07：这个 class 原先直接写 `day - timedelta(days=1)` 当
        「上一交易日」。**周一跑测试时那是周日** ⇒ seed 的 300 只数据落在
        非交易日上 ⇒ 真正的上一交易日（周五）被判成缺口 ⇒
        `test_before_close_today_not_expected` 与 `test_boundary_1530` 假红。
        而且只在**周一 / 长假后**复现，平时跑永远绿。

        这条用例把「周一 → 前一交易日是周五」钉死；一旦有人把 helper 改回
        `day - 1`，这里立刻红。
        """
        monday = dt.date(2026, 12, 7)          # 2026-12-07 是周一
        prev = self._prev_trading_day(monday)
        assert prev == dt.date(2026, 12, 4), (
            f"周一的前一交易日应是周五 2026-12-04，实际 {prev}"
        )
        assert prev.weekday() == 4, "前一交易日不能落在周末"

    def test_prev_trading_day_is_a_real_trading_day(self):
        """前一日必须是真交易日（非补班周末、非节假日）。"""
        from market_calendar import trading_days
        for day in (dt.date(2026, 10, 22),   # 周四
                    dt.date(2026, 12, 7)):   # 周一
            prev = self._prev_trading_day(day)
            assert prev.isoformat() in trading_days(prev, prev), (
                f"{day} 的前一交易日 {prev} 不是真交易日"
            )

    def test_before_close_today_not_expected(self, db, monkeypatch):
        """收盘前（09:00）→ 当天不算期望 ⇒ 不报假缺口。"""
        path, conn = db
        day = self._patch_now(monkeypatch, 9, 0, self._TRADING_DAY)
        _seed(conn, self._prev_trading_day(day).isoformat(),
              ["60%04d" % i for i in range(300)])
        report = gaps_mod.find_gaps(path, 1, 280, today=day)
        assert report["gaps"] == [], "收盘前不该把当天算成缺口"

    def test_after_close_today_is_expected(self, db, monkeypatch):
        """收盘后（16:00）→ 当天**算**期望 ⇒ 缺了就要报（这是之前漏掉的那半天）。"""
        path, conn = db
        day = self._patch_now(monkeypatch, 16, 0, self._TRADING_DAY)
        _seed(conn, self._prev_trading_day(day).isoformat(),
              ["60%04d" % i for i in range(300)])
        report = gaps_mod.find_gaps(path, 1, 280, today=day)
        assert [g["date"] for g in report["gaps"]] == [day.isoformat()], (
            "收盘后当天数据已出，缺了必须报 —— 否则当天永远补不进谱系"
        )

    def test_after_close_today_present_is_clean(self, db, monkeypatch):
        """收盘后当天数据齐全 ⇒ 无缺口。"""
        path, conn = db
        day = self._patch_now(monkeypatch, 16, 0, self._TRADING_DAY)
        _seed(conn, day.isoformat(), ["60%04d" % i for i in range(300)])
        _seed(conn, self._prev_trading_day(day).isoformat(),
              ["60%04d" % i for i in range(300)])
        report = gaps_mod.find_gaps(path, 1, 280, today=day)
        assert report["gaps"] == []

    def test_boundary_1530(self, db, monkeypatch):
        """15:30 是分界线：15:29 不算、15:30 算。"""
        path, conn = db
        day = self._TRADING_DAY
        _seed(conn, self._prev_trading_day(day).isoformat(),
              ["60%04d" % i for i in range(300)])

        self._patch_now(monkeypatch, 15, 29, day)
        assert gaps_mod.find_gaps(path, 1, 280, today=day)["gaps"] == []

        self._patch_now(monkeypatch, 15, 30, day)
        assert [g["date"] for g in
                gaps_mod.find_gaps(path, 1, 280, today=day)["gaps"]] == [day.isoformat()]

    def test_include_today_forces_expected(self, db, monkeypatch):
        """`--include-today` 无视时间，强制把当天算进去。"""
        path, conn = db
        day = self._patch_now(monkeypatch, 9, 0, self._TRADING_DAY)
        _seed(conn, self._prev_trading_day(day).isoformat(),
              ["60%04d" % i for i in range(300)])
        report = gaps_mod.find_gaps(path, 1, 280, today=day, include_today=True)
        assert [g["date"] for g in report["gaps"]] == [day.isoformat()]

    def test_historical_today_param_still_expected(self, db, monkeypatch):
        """`--today` 传历史日期时照常算进去（那种日期的数据本来就该在）。"""
        path, conn = db
        self._patch_now(monkeypatch, 9, 0)
        past = dt.date.today() - dt.timedelta(days=14)
        while past.weekday() >= 5:
            past -= dt.timedelta(days=1)
        report = gaps_mod.find_gaps(path, 1, 280, today=past)
        assert [g["date"] for g in report["gaps"]] == [past.isoformat()]




class TestBasisMixed:
    """口径混用判据（2026-12-07 事故的回归锁）。

    事故形态：一天 300 行，其中 182 行来自腾讯 qfq（amount/pct_change 全 0），
    118 行来自东财 none。旧的 L1 判据只看行数，于是判定无缺口，
    数据一路发布到线上，市场宽度被算成「185 家平盘、均幅 -0.23%」
    （真实：13 家平盘、均幅 -0.30%）。
    """

    def _seed_basis(self, conn, date, basis, codes):
        for c in codes:
            conn.execute(
                "INSERT INTO daily_prices (code, trade_date, open, close, high, low,"
                " volume, amount, pct_change, adj_basis) VALUES (?,?,1,1,1,1,1,1,0,?)",
                (c, date, basis))
        conn.commit()

    def test_flags_the_2026_12_07_shape(self, db):
        """300 行全在，但 182 行 qfq、118 行 none ⇒ 必须报混口径。"""
        path, conn = db
        self._seed_basis(conn, "2026-12-07", "qfq", ["60%04d" % i for i in range(182)])
        self._seed_basis(conn, "2026-12-07", "none", ["00%04d" % i for i in range(118)])
        report = gaps_mod.find_gaps(path, days=1, min_codes=280,
                                    today=gaps_mod.dt.date(2026, 12, 7),
                                    include_today=True)
        assert report["gaps"] == [], "300 行都在，不是行数缺口"
        assert [b["date"] for b in report["basis_mixed"]] == ["2026-12-07"]
        assert sorted(report["basis_mixed"][0]["bases"]) == ["none", "qfq"]

    def test_uniform_basis_not_flagged(self, db):
        """单一口径不报 —— 历史数据长期缺 amount，不能据此误报。"""
        path, conn = db
        self._seed_basis(conn, "2026-12-03", "none", ["60%04d" % i for i in range(300)])
        report = gaps_mod.find_gaps(path, days=1, min_codes=280,
                                    today=gaps_mod.dt.date(2026, 12, 3),
                                    include_today=True)
        assert report["basis_mixed"] == []

    def test_basis_mixed_is_warning_not_failure_by_default(self, db):
        """默认不影响退出码 —— 既有策略是「混口径不自动修、只报警」。"""
        path, conn = db
        self._seed_basis(conn, "2026-12-07", "qfq", ["60%04d" % i for i in range(200)])
        self._seed_basis(conn, "2026-12-07", "none", ["00%04d" % i for i in range(100)])
        rc = gaps_mod.main(["--db", path, "--days", "1",
                            "--today", "2026-12-07", "--include-today"])
        assert rc == 0, "混口径默认只告警，不该判红"

    def test_fail_on_basis_mixed_flag(self, db):
        """显式加 --fail-on-basis-mixed 才判红。"""
        path, conn = db
        self._seed_basis(conn, "2026-12-07", "qfq", ["60%04d" % i for i in range(200)])
        self._seed_basis(conn, "2026-12-07", "none", ["00%04d" % i for i in range(100)])
        rc = gaps_mod.main(["--db", path, "--days", "1",
                            "--today", "2026-12-07", "--include-today",
                            "--fail-on-basis-mixed"])
        assert rc == 1
