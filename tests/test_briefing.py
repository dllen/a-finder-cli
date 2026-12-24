"""每日简报：数据提取、Flask 路由、静态导出、插件契约的回归测试。"""
from __future__ import annotations
import json
import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load_script():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import generate_briefing_input as mod
        return mod
    finally:
        sys.path.pop(0)


def conn_ro(db_path):
    """只读连接：测试里用，避免误建库/误写。"""
    import sqlite3
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)


class TestBriefingInputExtraction:
    def test_extracts_stock_advice_from_db(self, tmp_path):
        import sqlite3
        mod = _load_script()
        db = tmp_path / "test.db"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE daily_picks (date TEXT, rank INT, kind TEXT, code TEXT, name TEXT, strategy TEXT, buy REAL, stop REAL, target REAL, score REAL)")
        conn.execute("INSERT INTO daily_picks VALUES ('2026-11-24', 1, '买入信号', '002179', '中航光电', '均线突破', 20.0, 18.0, 24.0, 90.0)")
        conn.execute("INSERT INTO daily_picks VALUES ('2026-11-24', 2, '买入信号', '601689', '拓普集团', '量价齐升', 54.31, 51.59, 59.74, 66.7)")
        conn.execute("INSERT INTO daily_picks VALUES ('2026-11-24', 1, '均线', '600887', '伊利股份', '多均线回踩', 33.0, 28.69, 41.62, 71.6)")
        conn.commit()

        result = mod.extract_stock_advice(conn, "2026-11-24")
        assert len(result["buy"]) == 2
        assert result["buy"][0]["code"] == "002179"
        assert result["buy"][0]["buy"] == 20.0
        assert result["buy"][0]["stop"] == 18.0
        assert result["buy"][0]["target"] == 24.0
        assert result["buy"][0]["rr"] == 2.0  # (24-20)/(20-18)
        assert result["buy"][0]["upside_pct"] == 20.0
        assert result["buy"][0]["risk_pct"] == -10.0
        # 均线 kind 不在买入建议里
        assert result["count_by_group"]["买入信号"] == 2
        assert result["count_by_group"]["均线"] == 1
        conn.close()

    def test_missing_picks_returns_empty(self, tmp_path):
        import sqlite3
        mod = _load_script()
        db = tmp_path / "empty.db"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE daily_picks (date TEXT, rank INT, kind TEXT, code TEXT, name TEXT, strategy TEXT, buy REAL, stop REAL, target REAL, score REAL)")
        conn.commit()
        result = mod.extract_stock_advice(conn, "2026-11-24")
        assert result["buy"] == []
        assert result["count_by_group"] == {}
        conn.close()

    def test_extracts_cb_advice_from_db(self, tmp_path):
        import sqlite3
        mod = _load_script()
        db = tmp_path / "cb.db"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE cb_picks (trade_date TEXT, rank INT, code TEXT, name TEXT, price REAL, stop_price REAL, tp_price REAL, total_score REAL, reason TEXT, risk_note TEXT)")
        conn.execute("INSERT INTO cb_picks VALUES ('2026-11-24', 1, '111027', '百龙转债', 100.0, 92.0, 120.0, 83.7, '债底保护充分', '')")
        conn.commit()
        result = mod.extract_cb_advice(conn, "2026-11-24")
        assert len(result["buy"]) == 1
        assert result["buy"][0]["code"] == "111027"
        assert result["buy"][0]["price"] == 100.0
        assert result["buy"][0]["stop"] == 92.0
        assert result["buy"][0]["target"] == 120.0
        assert result["buy"][0]["reason"] == "债底保护充分"
        conn.close()

    def test_full_build_produces_valid_schema(self, tmp_path):
        """ETF 下线后：只靠 DB 就能产出 schema，三块 ETF 派生内容为空结构。"""
        mod = _load_script()
        site_data = tmp_path / "site" / "data"
        site_data.mkdir(parents=True)
        (site_data / "picks-2026-11-24.json").write_text(
            json.dumps({"date": "2026-11-24", "groups": {}}), encoding="utf-8")

        db = tmp_path / "b.db"
        import sqlite3
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE daily_prices (code TEXT, trade_date TEXT)")
        conn.execute("INSERT INTO daily_prices VALUES ('000001', '2026-11-24')")
        conn.execute("CREATE TABLE daily_picks (date TEXT, rank INT, kind TEXT, code TEXT, name TEXT, strategy TEXT, buy REAL, stop REAL, target REAL, score REAL)")
        conn.commit()
        conn.close()

        # 新签名：不再接收 etf_dir，也不再要求 islands.json 存在
        result = mod.build_briefing_input(site_data=site_data, db_path=str(db))
        assert result["date"] == "2026-11-24"
        assert result["is_trading_day"] is True
        assert result["intraday"] is None
        assert result["sectors"] == {"top_inflow": [], "top_outflow": []}
        assert result["recent_events"] == []
        assert "stock_advice" in result
        assert "cb_advice" in result

    def test_build_without_db_degrades_to_empty(self, tmp_path):
        """没有库也不抛异常（ETF 下线前的 FileNotFoundError 硬失败已移除）。"""
        mod = _load_script()
        result = mod.build_briefing_input(site_data=tmp_path, db_path=None)
        assert result["date"] == ""
        assert result["is_trading_day"] is False
        assert result["intraday"] is None

    def test_old_etf_extractors_are_gone(self):
        """三个 ETF 派生函数必须已删除 —— 别让它们悄悄回来。"""
        mod = _load_script()
        for name in ("extract_intraday", "extract_sectors", "extract_recent_events"):
            assert not hasattr(mod, name), f"{name} 应随 ETF 下线一并删除"


class TestBriefingRoutes:
    @pytest.fixture()
    def client(self):
        from app import create_app
        app = create_app(str(ROOT / "hs300.db"), 10)
        app.config.update(TESTING=True)
        return app.test_client()

    def test_briefing_page_renders(self, client):
        r = client.get("/briefing")
        assert r.status_code == 200
        body = r.get_data(as_text=True)
        assert "每日简报" in body
        assert 'id="briefing-timeline"' in body

    def test_briefing_api_input(self, client):
        r = client.get("/api/briefing/input")
        assert r.status_code in (200, 404)

    def test_briefing_api_dates(self, client):
        r = client.get("/api/briefing/dates")
        assert r.status_code == 200
        assert "dates" in r.get_json()

    def test_nav_has_briefing_entry(self, client):
        body = client.get("/briefing").get_data(as_text=True)
        assert 'data-nav="briefing"' in body


class TestBriefingRoutesArchive:
    """按日期归档后的 Flask 路由（dated input / legacy 回退 / dates 列表）。"""

    @pytest.fixture()
    def env(self, tmp_path, monkeypatch):
        import app as app_module
        data = tmp_path / "data"
        site = tmp_path / "site"
        data.mkdir()
        site.mkdir()
        monkeypatch.setattr(app_module, "BRIEFING_DATA_DIR", data)
        monkeypatch.setattr(app_module, "BRIEFING_SITE_DIR", site)
        app = app_module.create_app(str(ROOT / "hs300.db"), 10)
        app.config.update(TESTING=True)
        return app.test_client(), data, site

    def test_input_reads_dated_archive(self, env):
        client, data, site = env
        (data / "briefing-input.json").write_text(
            '{"date":"2026-12-24","marker":"fixed"}', encoding="utf-8")
        (data / "briefing-input-2026-11-24.json").write_text(
            '{"date":"2026-11-24","marker":"dated"}', encoding="utf-8")
        r = client.get("/api/briefing/input?date=2026-11-24")
        assert r.status_code == 200
        assert r.get_json()["marker"] == "dated"

    def test_input_legacy_fixed_hit(self, env):
        """旧部署只有固定名 input：date 一致时仍可命中。"""
        client, data, site = env
        (data / "briefing-input.json").write_text(
            '{"date":"2026-11-24","marker":"legacy"}', encoding="utf-8")
        r = client.get("/api/briefing/input?date=2026-11-24")
        assert r.status_code == 200
        assert r.get_json()["marker"] == "legacy"

    def test_input_legacy_fixed_miss(self, env):
        client, data, site = env
        (data / "briefing-input.json").write_text(
            '{"date":"2026-12-24"}', encoding="utf-8")
        assert client.get("/api/briefing/input?date=2026-11-24").status_code == 404

    def test_briefing_for_date_falls_back_to_dated_input(self, env):
        client, data, site = env
        (data / "briefing-input-2026-11-24.json").write_text(
            '{"date":"2026-11-24"}', encoding="utf-8")
        r = client.get("/api/briefing/2026-11-24")
        assert r.status_code == 200
        assert r.get_json()["_fallback"] is True

    def test_for_date_legacy_fixed_miss(self, env):
        client, data, site = env
        (data / "briefing-input.json").write_text(
            '{"date":"2026-12-24"}', encoding="utf-8")
        assert client.get("/api/briefing/2026-11-24").status_code == 404

    def test_dates_dedupes_and_sorts_archive_dates(self, env):
        client, data, site = env
        (data / "briefing-input.json").write_text(
            '{"date":"2026-12-24"}', encoding="utf-8")
        for d in ("2026-11-24", "2026-12-01"):
            (data / f"briefing-input-{d}.json").write_text(
                json.dumps({"date": d}), encoding="utf-8")
        # LLM 叙事文件与归档日期重复；另有 10 字符但不是日期的文件名
        for d in ("2026-11-24", "2026-12-01", "2026-12-07"):
            (site / f"briefing-{d}.json").write_text(
                json.dumps({"date": d}), encoding="utf-8")
        (site / "briefing-aaaaaaaaaa.json").write_text("{}", encoding="utf-8")
        dates = client.get("/api/briefing/dates").get_json()["dates"]
        assert dates == ["2026-12-24", "2026-12-07", "2026-12-01", "2026-11-24"]


class TestBriefingExport:
    def test_export_copies_briefing_input(self, tmp_path, monkeypatch):
        import export_json as ex
        src = tmp_path / "src"
        src.mkdir()
        (src / "briefing-input.json").write_text('{"date":"2026-11-24"}', encoding="utf-8")
        monkeypatch.setattr(ex, "BRIEFING_SOURCE_DIR", src)
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        ok = ex._export_briefing_data(data_dir)
        assert ok is True
        assert (data_dir / "briefing-input.json").exists()

    def test_export_no_data_skips(self, tmp_path, monkeypatch):
        import export_json as ex
        monkeypatch.setattr(ex, "BRIEFING_SOURCE_DIR", tmp_path / "nonexistent")
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        assert ex._export_briefing_data(data_dir) is False

    def test_briefing_html_renderable(self):
        from export_json import _render_static_page
        html = _render_static_page("briefing.html", today="2026-11-24", year=2026)
        assert "每日简报" in html
        assert 'id="briefing-timeline"' in html


class TestBriefingInputArchive:
    """简报输入的按日期归档（历史日期不再空页）。"""

    def test_main_writes_dated_archive(self, tmp_path, monkeypatch):
        mod = _load_script()
        monkeypatch.setattr(
            mod, "build_briefing_input",
            lambda **kw: {"date": "2026-11-24", "is_trading_day": True},
        )
        out = tmp_path / "out"
        assert mod.main(["--out", str(out)]) == 0
        assert json.loads((out / "briefing-input.json").read_text(encoding="utf-8"))["date"] == "2026-11-24"
        dated = out / "briefing-input-2026-11-24.json"
        assert dated.exists(), "必须按日期归档"
        assert json.loads(dated.read_text(encoding="utf-8"))["date"] == "2026-11-24"

    def test_main_date_flag_only_writes_archive(self, tmp_path, monkeypatch):
        """回填 --date 不能覆盖固定名（「当天」的 input 会被插件用到）。"""
        mod = _load_script()
        seen = {}

        def fake_build(**kw):
            seen.update(kw)
            return {"date": kw.get("date") or "2026-12-24", "is_trading_day": True}

        monkeypatch.setattr(mod, "build_briefing_input", fake_build)
        out = tmp_path / "out"
        out.mkdir()
        (out / "briefing-input.json").write_text('{"date":"2026-12-24"}', encoding="utf-8")
        assert mod.main(["--out", str(out), "--date", "2026-11-24"]) == 0
        assert seen["date"] == "2026-11-24", "必须把 --date 传给 builder"
        assert (out / "briefing-input-2026-11-24.json").exists()
        assert json.loads(
            (out / "briefing-input.json").read_text(encoding="utf-8"))["date"] == "2026-12-24"

    def test_main_date_flag_rejects_non_trading_day(self, tmp_path, monkeypatch):
        mod = _load_script()
        monkeypatch.setattr(
            mod, "build_briefing_input",
            lambda **kw: {"date": "2026-01-01", "is_trading_day": False},
        )
        out = tmp_path / "out"
        assert mod.main(["--out", str(out), "--date", "2026-01-01"]) == 2
        assert not (out / "briefing-input-2026-01-01.json").exists()

    def test_export_copies_dated_archives(self, tmp_path, monkeypatch):
        import export_json as ex
        src = tmp_path / "src"
        src.mkdir()
        (src / "briefing-input.json").write_text('{"date":"2026-11-25"}', encoding="utf-8")
        (src / "briefing-input-2026-11-24.json").write_text('{"date":"2026-11-24"}', encoding="utf-8")
        monkeypatch.setattr(ex, "BRIEFING_SOURCE_DIR", src)
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        assert ex._export_briefing_data(data_dir) is True
        assert (data_dir / "briefing-input.json").exists()
        assert (data_dir / "briefing-input-2026-11-24.json").exists()
        dates = json.loads((data_dir / "briefing-dates.json").read_text(encoding="utf-8"))["dates"]
        assert "2026-11-24" in dates, "归档日期要进日期筛选"

    def test_build_briefing_input_accepts_explicit_date(self, tmp_path):
        """--date 可以回填历史归档（默认仍是库里最新交易日）。"""
        import sqlite3
        mod = _load_script()
        db = tmp_path / "d.db"
        conn = sqlite3.connect(db)
        try:
            conn.execute(
                "CREATE TABLE daily_prices (code TEXT, trade_date TEXT, close REAL, "
                "volume REAL, amount REAL, pct_change REAL, adj_basis TEXT)")
            conn.execute(
                "INSERT INTO daily_prices VALUES ('A','2026-11-24',10,1,1,1.0,'none')")
            conn.execute(
                "INSERT INTO daily_prices VALUES ('A','2026-11-25',10,1,1,1.0,'none')")
            conn.commit()
        finally:
            conn.close()
        assert mod.build_briefing_input(db_path=str(db))["date"] == "2026-11-25"
        assert mod.build_briefing_input(
            db_path=str(db), date="2026-11-24")["date"] == "2026-11-24"

class TestMarketOverview:
    """市场宽度统计（§3.1 market_overview）。"""

    def _make_db(self, tmp_path, rows):
        """rows: [(code, trade_date, pct_change, amount)] -> db 路径"""
        import sqlite3
        mod = _load_script()
        db = tmp_path / "m.db"
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE daily_prices (code TEXT, trade_date TEXT, close REAL, "
            "volume REAL, amount REAL, pct_change REAL, adj_basis TEXT)"
        )
        for code, d, pct, amt in rows:
            conn.execute(
                "INSERT INTO daily_prices VALUES (?,?,?,?,?,?,?)",
                (code, d, 10.0, 100.0, amt, pct, "none"),
            )
        conn.commit()
        conn.close()
        return mod, str(db)

    def test_counts_advancing_declining_unchanged(self, tmp_path):
        """涨跌家数按 pct_change 的符号分档，|pct| <= 0.005 算平。"""
        mod, db = self._make_db(tmp_path, [
            ("A", "2026-12-04", 3.0, 100.0),
            ("B", "2026-12-04", -2.0, 100.0),
            ("C", "2026-12-04", 0.001, 100.0),   # 平
            ("D", "2026-12-04", -0.001, 100.0),  # 平
        ])
        ov = mod.extract_market_overview(conn_ro(db), "2026-12-04")
        assert ov["advancing"] == 1
        assert ov["declining"] == 1
        assert ov["unchanged"] == 2

    def test_avg_and_median_pct(self, tmp_path):
        """均幅是等权平均；中位数用 statistics.median。"""
        mod, db = self._make_db(tmp_path, [
            ("A", "2026-12-04", 2.0, 100.0),
            ("B", "2026-12-04", -1.0, 100.0),
            ("C", "2026-12-04", 4.0, 100.0),
        ])
        ov = mod.extract_market_overview(conn_ro(db), "2026-12-04")
        # 实现对所有百分比保留 4 位小数（JSON 可读性），故用 approx
        assert ov["avg_pct"] == pytest.approx(5 / 3, abs=1e-4)
        assert ov["median_pct"] == pytest.approx(2.0, abs=1e-4)

    def test_distribution_buckets(self, tmp_path):
        """分布分档固定 6 档，顺序固定（渲染层依赖）。"""
        mod, db = self._make_db(tmp_path, [
            ("A", "2026-12-04", 3.5, 100.0),
            ("B", "2026-12-04", 2.0, 100.0),
            ("C", "2026-12-04", 0.5, 100.0),
            ("D", "2026-12-04", -0.5, 100.0),
            ("E", "2026-12-04", -2.0, 100.0),
            ("F", "2026-12-04", -3.5, 100.0),
        ])
        ov = mod.extract_market_overview(conn_ro(db), "2026-12-04")
        assert [d["label"] for d in ov["distribution"]] == [
            ">=+3%", "+1~+3%", "0~+1%", "-1~0%", "-3~-1%", "<=-3%",
        ]
        assert [d["count"] for d in ov["distribution"]] == [1, 1, 1, 1, 1, 1]
        assert ov["up_3pct"] == 1
        assert ov["down_3pct"] == 1

    def test_volume_ratio_uses_previous_20_trading_days(self, tmp_path):
        """量能分位 = 当日成交额 / 前 20 个交易日均额；不含当日。"""
        mod, db = self._make_db(tmp_path, [
            ("A", "2026-12-04", 1.0, 200.0),   # 当日
            ("A", "2026-12-03", 1.0, 100.0),   # 前一日
            ("A", "2026-12-02", 1.0, 100.0),
        ])
        ov = mod.extract_market_overview(conn_ro(db), "2026-12-04")
        # 前 2 个交易日均额 = 100，当日 200 => 2.0
        assert ov["volume_ratio_20d"] == 2.0

    def test_volume_ratio_zero_denominator(self, tmp_path):
        """历史无成交额时不得除零 —— 返回 None。"""
        mod, db = self._make_db(tmp_path, [
            ("A", "2026-12-04", 1.0, 200.0),
        ])
        ov = mod.extract_market_overview(conn_ro(db), "2026-12-04")
        assert ov["volume_ratio_20d"] is None
        assert ov["turnover_yi"] == 200.0

class TestPicksInsight:
    """选股相对表现（§3.1 picks_insight）与历史跟踪（§3.1 track_record）。"""

    def _make_db(self, tmp_path, picks, prices, outcomes=()):
        """picks: [(code,name,strategy,score,buy,kind)]
        prices: [(code,trade_date,pct_change)]
        outcomes: [(date,code,outcome_pct,win,exit_reason)]"""
        import sqlite3
        mod = _load_script()
        db = tmp_path / "p.db"
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE daily_picks (date TEXT, rank INT, kind TEXT, code TEXT, "
            "name TEXT, strategy TEXT, buy REAL, stop REAL, target REAL, score REAL)"
        )
        conn.execute(
            "CREATE TABLE daily_prices (code TEXT, trade_date TEXT, close REAL, "
            "volume REAL, amount REAL, pct_change REAL, adj_basis TEXT)"
        )
        conn.execute(
            "CREATE TABLE pick_outcomes (date TEXT, source TEXT, code TEXT, "
            "strategy TEXT, name TEXT, kind TEXT, score REAL, buy REAL, stop REAL, "
            "target REAL, exit_date TEXT, exit_price REAL, outcome_pct REAL, "
            "win INT, labeled_at TEXT, exit_reason TEXT)"
        )
        for code, name, st, score, buy, kind in picks:
            conn.execute(
                "INSERT INTO daily_picks VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("2026-12-04", 1, kind, code, name, st, buy, 9.0, 11.0, score))
        for code, d, pct in prices:
            conn.execute(
                "INSERT INTO daily_prices VALUES (?,?,?,?,?,?,?)",
                (code, d, 10.0, 100.0, 100.0, pct, "none"))
        # outcome 的 strategy 用该 code 对应的 pick 策略（否则匹配不到历史样本）
        strat_by_code = {p[0]: p[2] for p in picks}
        for row in outcomes:
            conn.execute(
                "INSERT INTO pick_outcomes (date,source,code,strategy,name,kind,"
                "score,buy,stop,target,exit_date,exit_price,outcome_pct,win,"
                "labeled_at,exit_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (row[0], "live", row[1], strat_by_code.get(row[1], "回调买入"), "X",
                 "买入信号", 50.0, 10.0, 9.0, 12.0, row[0], 10.5, row[2], row[3],
                 row[0], row[4]))
        conn.commit()
        conn.close()
        return mod, str(db)

    def test_excludes_stale_picks_from_stats(self, tmp_path):
        """停牌票（无当日行情）不计入 priced/beat_market/avg_day_pct。"""
        mod, db = self._make_db(
            tmp_path,
            picks=[
                ("A", "甲", "回调买入", 80.0, 10.0, "买入信号"),
                ("B", "乙", "回调买入", 70.0, 10.0, "买入信号"),
                ("C", "丙", "回调买入", 60.0, 10.0, "买入信号"),  # 停牌
            ],
            prices=[
                ("A", "2026-12-04", 2.0),
                ("B", "2026-12-04", -1.0),
                # C 没有当日行情 ⇒ 停牌
            ],
        )
        pi = mod.extract_picks_insight(conn_ro(db), "2026-12-04", market_avg_pct=0.0)
        assert pi["total"] == 3
        assert pi["priced"] == 2
        assert pi["unpriced"] == 1
        # A(+2) 跑赢 0，B(-1) 没跑赢 ⇒ 1 只
        assert pi["beat_market"] == 1
        assert pi["avg_day_pct"] == pytest.approx(0.5, abs=1e-4)
        # 停牌票不能进 top_picks 的非 stale 部分
        stale_flags = [p["stale"] for p in pi["top_picks"]]
        assert True in stale_flags, "停牌票应被标 stale 后放进 top_picks"

    def test_beat_market_pct_uses_priced_denominator(self, tmp_path):
        """beat_market_pct 的分母是 priced，不是 total。"""
        mod, db = self._make_db(
            tmp_path,
            picks=[
                ("A", "甲", "回调买入", 80.0, 10.0, "买入信号"),
                ("B", "乙", "回调买入", 70.0, 10.0, "买入信号"),
                ("C", "丙", "回调买入", 60.0, 10.0, "买入信号"),  # 停牌
                ("D", "丁", "回调买入", 50.0, 10.0, "买入信号"),  # 停牌
            ],
            prices=[("A", "2026-12-04", 2.0), ("B", "2026-12-04", 1.0)],
        )
        pi = mod.extract_picks_insight(conn_ro(db), "2026-12-04", market_avg_pct=0.0)
        assert pi["priced"] == 2
        assert pi["beat_market"] == 2
        assert pi["beat_market_pct"] == 100.0   # 2/2，不是 2/4
        assert pi["positive_pct"] == 100.0

    def test_strategy_mix_min_sample_gives_none(self, tmp_path):
        """样本不足 HIST_MIN_SAMPLES 时 hist_win_rate 是 None，不是 0。"""
        mod, db = self._make_db(
            tmp_path,
            picks=[("A", "甲", "冷门策略", 80.0, 10.0, "买入信号")],
            prices=[("A", "2026-12-04", 1.0)],
            outcomes=[("2026-12-04", "A", 0.05, 1, "target")],
        )
        mix = mod.extract_picks_insight(conn_ro(db), "2026-12-04")["strategy_mix"]
        assert len(mix) == 1
        assert mix[0]["hist_n"] == 1
        assert mix[0]["hist_win_rate"] is None, "样本不足应为 None，不能是 0"

    def test_strategy_mix_with_enough_samples(self, tmp_path):
        """样本足够时给出历史胜率。"""
        mod, db = self._make_db(
            tmp_path,
            picks=[("A", "甲", "回调买入", 80.0, 10.0, "买入信号")],
            prices=[("A", "2026-12-04", 1.0)],
            outcomes=[("2026-12-03", "A", 0.05, 1, "target")] * 30,
        )
        mix = mod.extract_picks_insight(conn_ro(db), "2026-12-04")["strategy_mix"]
        assert mix[0]["hist_n"] == 30
        assert mix[0]["hist_win_rate"] == 100.0

    def test_track_record_uses_outcome_sign_not_exit_reason(self, tmp_path):
        """命中率按 outcome_pct 符号算 —— time 出场也是赢，不能按 exit_reason 分类。"""
        mod, db = self._make_db(
            tmp_path,
            picks=[("A", "甲", "回调买入", 80.0, 10.0, "买入信号")],
            prices=[("A", "2026-12-04", 1.0)],
            outcomes=[
                ("2026-12-04", "A", 0.02, 1, "time"),    # time 出场但赚了
                ("2026-12-04", "A", 0.03, 1, "time"),    # time 出场但赚了
                ("2026-12-04", "A", -0.05, 0, "stop"),   # stop 出场亏了
            ],
        )
        tr = mod.extract_track_record(conn_ro(db), "2026-12-04")
        assert tr["samples"] == 3
        # 按符号：2 胜 1 负 = 66.7%；按 exit_reason 会算成 0%（全是 time）
        assert tr["hit_rate"] == pytest.approx(66.7, abs=0.1)

    def test_track_record_empty_when_no_outcomes(self, tmp_path):
        """没有已判定样本时返回空结构，不抛异常。"""
        mod, db = self._make_db(
            tmp_path,
            picks=[("A", "甲", "回调买入", 80.0, 10.0, "买入信号")],
            prices=[("A", "2026-12-04", 1.0)],
        )
        tr = mod.extract_track_record(conn_ro(db), "2026-12-04")
        assert tr["samples"] == 0
        assert tr["hit_rate"] is None
        assert tr["avg_pct"] is None

    def test_degrades_without_data(self, tmp_path):
        """没有任何数据时返回空 dict，不抛异常。"""
        mod, db = self._make_db(tmp_path, picks=[], prices=[])
        assert mod.extract_picks_insight(conn_ro(db), "2026-12-04") == {}
        assert mod.extract_track_record(conn_ro(db), "2026-12-04") == {}


class TestBriefingInputWiring:
    """新三块必须真的出现在 build_briefing_input() 的输出里。

    ⚠️ 2026-12-06 实测漏过：extract_market_overview 等三个函数写好了，
    但 build_briefing_input() 的 return dict 没加这三个键 ⇒
    briefng-input.json 里没有它们，prompt 拿不到数据，
    而所有单测都绿（因为它们直接调 extractor，没测整条链）。
    这个 class 锁死「整条链通」。
    """

    def _make_db(self, tmp_path):
        import sqlite3
        db = tmp_path / "w.db"
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE daily_prices (code TEXT, trade_date TEXT, close REAL, "
            "volume REAL, amount REAL, pct_change REAL, adj_basis TEXT)"
        )
        conn.execute(
            "CREATE TABLE daily_picks (date TEXT, rank INT, kind TEXT, code TEXT, "
            "name TEXT, strategy TEXT, buy REAL, stop REAL, target REAL, score REAL)"
        )
        conn.execute(
            "CREATE TABLE pick_outcomes (date TEXT, source TEXT, code TEXT, "
            "strategy TEXT, name TEXT, kind TEXT, score REAL, buy REAL, stop REAL, "
            "target REAL, exit_date TEXT, exit_price REAL, outcome_pct REAL, "
            "win INT, labeled_at TEXT, exit_reason TEXT)"
        )
        conn.execute(
            "INSERT INTO daily_prices VALUES ('A','2026-12-04',10.0,100.0,100.0,2.0,'none')"
        )
        conn.execute(
            "INSERT INTO daily_prices VALUES ('B','2026-12-04',10.0,100.0,100.0,-1.0,'none')"
        )
        conn.execute(
            "INSERT INTO daily_picks VALUES "
            "('2026-12-04',1,'买入信号','A','甲','回调买入',10.0,9.0,12.0,80.0)"
        )
        conn.execute(
            "INSERT INTO pick_outcomes (date,source,code,strategy,name,kind,score,buy,"
            "stop,target,exit_date,exit_price,outcome_pct,win,labeled_at,exit_reason) "
            "VALUES ('2026-12-04','live','A','回调买入','甲','买入信号',80.0,10.0,9.0,12.0,"
            "'2026-12-04',10.5,0.05,1,'2026-12-04','target')"
        )
        conn.commit()
        conn.close()
        return str(db)

    def test_new_blocks_present_in_output(self, tmp_path):
        """整条链：build_briefing_input() 的输出必须含三个新键。"""
        mod = _load_script()
        db = self._make_db(tmp_path)
        result = mod.build_briefing_input(site_data=None, db_path=db)
        for key in ("market_overview", "picks_insight", "track_record"):
            assert key in result, f"briefing-input.json 缺 {key}（函数写了但没接进 return dict）"
            assert isinstance(result[key], dict), f"{key} 应该是 dict"

    def test_blocks_have_real_values_not_empty(self, tmp_path):
        """三个块不是空结构 —— 有真实数据时必须算出值。"""
        mod = _load_script()
        db = self._make_db(tmp_path)
        result = mod.build_briefing_input(site_data=None, db_path=db)
        assert result["market_overview"].get("advancing") == 1
        assert result["market_overview"].get("declining") == 1
        assert result["picks_insight"].get("total") == 1
        assert result["picks_insight"].get("priced") == 1
        assert result["track_record"].get("samples") == 1

    def test_degrades_when_db_missing(self, tmp_path):
        """库里没有数据时降级为空结构，不抛异常。"""
        mod = _load_script()
        result = mod.build_briefing_input(site_data=None, db_path=None)
        assert result["market_overview"] == {}
        assert result["picks_insight"] == {}
        assert result["track_record"] == {}


class TestStrategyEvidence:
    """策略证据层：strategy_mix 接凯利（spec §5 数据契约）。"""

    def _make_conn(self, tmp_path, outcomes):
        """只建 pick_outcomes（_strategy_mix 不需要 prices）。

        outcomes: [(code, strategy, outcome_pct, win)]
        """
        import sqlite3
        conn = sqlite3.connect(tmp_path / "e.db")
        conn.execute(
            "CREATE TABLE pick_outcomes (date TEXT, source TEXT, code TEXT, "
            "strategy TEXT, name TEXT, kind TEXT, score REAL, buy REAL, stop REAL, "
            "target REAL, exit_date TEXT, exit_price REAL, outcome_pct REAL, "
            "win INT, labeled_at TEXT, exit_reason TEXT)")
        for code, st, pct, win in outcomes:
            conn.execute(
                "INSERT INTO pick_outcomes (date,source,code,strategy,name,kind,"
                "score,buy,stop,target,exit_date,exit_price,outcome_pct,win,"
                "labeled_at,exit_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("2026-12-04", "live", code, st, "X", "买入信号", 50.0, 10.0, 9.0,
                 12.0, "2026-12-04", 10.5, pct, win, "2026-12-04", "time"))
        conn.commit()
        return conn

    @staticmethod
    def _rows(*items):
        """与 extract_picks_insight 传给 _strategy_mix 的形状一致：
        (code, name, strategy, score)。"""
        return [(c, "名", st, 80.0) for c, st in items]

    def test_fields_complete_and_no_f_star(self, tmp_path):
        """9 个字段齐全；**f_star 绝不能出现**（spec §4.1）。"""
        import json
        mod = _load_script()
        conn = self._make_conn(
            tmp_path,
            [("A", "回调买入", 0.05, 1)] * 60 + [("A", "回调买入", -0.03, 0)] * 40)
        out = mod._strategy_mix(conn, self._rows(("A", "回调买入")))
        assert len(out) == 1
        item = out[0]
        for key in ("strategy", "count", "avg_score", "hist_n", "hist_win_rate",
                    "expectancy_pct", "stable", "enough_samples", "implied_stop_pct"):
            assert key in item, "缺字段 " + key
        blob = json.dumps(item, ensure_ascii=False)
        assert "f_star" not in blob, "f* 不许进 payload（会被 LLM 复述 / 被误读成满仓）"

    def test_implied_stop_none_means_negative_expectancy(self, tmp_path):
        """负期望 ⇒ implied_stop_pct 为 None，即使样本充足。"""
        mod = _load_script()
        # 200 条：60 赢 +3%，140 输 -5% ⇒ E = -2.60%
        conn = self._make_conn(
            tmp_path,
            [("A", "回调买入", 0.03, 1)] * 60 + [("A", "回调买入", -0.05, 0)] * 140)
        item = mod._strategy_mix(conn, self._rows(("A", "回调买入")))[0]
        assert item["hist_n"] == 200
        assert item["enough_samples"] is True
        assert item["expectancy_pct"] < 0
        assert item["implied_stop_pct"] is None

    def test_two_gates_are_independent(self, tmp_path):
        """n=35：胜率能给（>=30），但期望不可信（<150）。两门槛不能合并。"""
        mod = _load_script()
        # 35 条：20 赢 +5%，15 输 -3% ⇒ E = +1.57%
        conn = self._make_conn(
            tmp_path,
            [("B", "动量突破", 0.05, 1)] * 20 + [("B", "动量突破", -0.03, 0)] * 15)
        item = mod._strategy_mix(conn, self._rows(("B", "动量突破")))[0]
        assert item["hist_n"] == 35
        assert item["hist_win_rate"] == 57.1, "n>=30 时胜率必须给"
        assert item["enough_samples"] is False, "n<150 时 enough_samples 必须 False"
        assert item["expectancy_pct"] > 0
        assert item["implied_stop_pct"] is not None, "正期望必须给建议止损"

    def test_degrades_when_kelly_raises(self, tmp_path, monkeypatch):
        """凯利炸了不许带崩简报 —— 仍返回旧字段。"""
        mod = _load_script()
        conn = self._make_conn(tmp_path, [("A", "回调买入", 0.05, 1)] * 40)

        def boom(*a, **k):
            raise RuntimeError("kelly exploded")

        monkeypatch.setattr(mod.kelly, "kelly_params", boom)
        item = mod._strategy_mix(conn, self._rows(("A", "回调买入")))[0]
        assert item["strategy"] == "回调买入"
        assert item["count"] == 1
        assert item["hist_n"] == 0
        assert item["hist_win_rate"] is None
        assert item["expectancy_pct"] is None
        assert item["stable"] is False
        assert item["enough_samples"] is False
        assert item["implied_stop_pct"] is None

    def test_no_nan_in_json(self, tmp_path):
        """所有数值必须是有限值（spec §5.4）。

        json.dumps(allow_nan=False) 遇到 NaN/Infinity 会抛 ValueError，
        所以这条同时锁住了「payload 能安全序列化」。
        """
        import json
        mod = _load_script()
        # 全是赢家（l=0）这种退化形态最容易出 NaN
        conn = self._make_conn(tmp_path, [("A", "回调买入", 0.05, 1)] * 40)
        item = mod._strategy_mix(conn, self._rows(("A", "回调买入")))[0]
        # ⚠️ 先断言字段存在：否则「旧实现没有这些字段」会让 json.dumps 空跑一遍，
        # 测试在实现前也是绿的（假红失效）。
        assert "expectancy_pct" in item, "字段都没有，谈不上有限值"
        json.dumps(item, allow_nan=False)  # 不抛异常即通过

    def test_strategy_mix_as_of_excludes_future_outcomes(self, tmp_path):
        """回填历史日期时，历史证据必须截断到该日 —— 不能把 12-24 的证据显示成 11-24。"""
        import sqlite3
        mod = _load_script()
        conn = sqlite3.connect(tmp_path / "as_of.db")
        conn.execute(
            "CREATE TABLE pick_outcomes (date TEXT, source TEXT, code TEXT, "
            "strategy TEXT, name TEXT, kind TEXT, score REAL, buy REAL, stop REAL, "
            "target REAL, exit_date TEXT, exit_price REAL, outcome_pct REAL, "
            "win INT, labeled_at TEXT, exit_reason TEXT)")

        def add(day, n, pct, win):
            for _ in range(n):
                conn.execute(
                    "INSERT INTO pick_outcomes (date,source,code,strategy,name,kind,"
                    "score,buy,stop,target,exit_date,exit_price,outcome_pct,win,"
                    "labeled_at,exit_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (day, "live", "A", "回调买入", "X", "买入信号", 50.0, 10.0, 9.0,
                     12.0, day, 10.5, pct, win, day, "time"))

        add("2026-11-20", 30, 0.05, 1)
        add("2026-12-20", 50, -0.03, 0)
        conn.commit()
        rows = self._rows(("A", "回调买入"))
        before = mod._strategy_mix(conn, rows, as_of="2026-11-24")[0]
        after = mod._strategy_mix(conn, rows, as_of="2026-12-24")[0]
        assert before["hist_n"] == 30
        assert after["hist_n"] == 80
        conn.close()


class TestMarketRegimeBlock:
    """市场状态块（第二期：策略 x 市场状态分层统计）。"""

    def test_extracts_regime_from_table(self, tmp_path):
        import sqlite3
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        from generate_briefing_input import extract_market_regime

        db = str(tmp_path / "r.db")
        conn = sqlite3.connect(db)
        try:
            conn.execute(
                "CREATE TABLE market_regime_daily (date TEXT PRIMARY KEY, "
                "regime TEXT NOT NULL, confidence REAL NOT NULL DEFAULT 0, "
                "source TEXT NOT NULL DEFAULT 'tencent_index', updated_at TEXT)")
            conn.execute(
                "INSERT INTO market_regime_daily VALUES (?,?,?,?,?)",
                ("2026-12-09", "bear", 0.42, "tencent_index", "2026-12-09"))
            conn.commit()
            out = extract_market_regime(conn, "2026-12-09")
            assert out["regime"] == "bear"
            assert out["confidence"] == pytest.approx(0.42, abs=1e-6)
            assert out["source"] == "tencent_index"
        finally:
            conn.close()

    def test_missing_date_returns_empty(self, tmp_path):
        import sqlite3
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        from generate_briefing_input import extract_market_regime

        db = str(tmp_path / "r.db")
        conn = sqlite3.connect(db)
        try:
            conn.execute(
                "CREATE TABLE market_regime_daily (date TEXT PRIMARY KEY, "
                "regime TEXT NOT NULL, confidence REAL NOT NULL DEFAULT 0, "
                "source TEXT NOT NULL DEFAULT 'tencent_index', updated_at TEXT)")
            conn.commit()
            assert extract_market_regime(conn, "2026-12-09") == {}
        finally:
            conn.close()

    def test_missing_table_returns_empty(self, tmp_path):
        """表不存在 => 空 dict（降级），不抛异常。"""
        import sqlite3
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        from generate_briefing_input import extract_market_regime

        db = str(tmp_path / "r.db")
        conn = sqlite3.connect(db)
        try:
            assert extract_market_regime(conn, "2026-12-09") == {}
        finally:
            conn.close()

    def test_build_includes_market_regime_key(self, tmp_path):
        """build_briefing_input 必须带 market_regime 键（前端依赖它）。"""
        import sys
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        from generate_briefing_input import build_briefing_input

        out = build_briefing_input(db_path=str(tmp_path / "none.db"))
        assert "market_regime" in out
        assert out["market_regime"] == {}

    def test_layers_as_of_excludes_future_regimes_and_outcomes(self, tmp_path):
        """分层证据也要按请求日截断（历史日期不能出现未来的 regime 层）。"""
        import sqlite3
        mod = _load_script()
        conn = sqlite3.connect(tmp_path / "layers.db")
        conn.execute(
            "CREATE TABLE market_regime_daily (date TEXT PRIMARY KEY, "
            "regime TEXT NOT NULL, confidence REAL NOT NULL DEFAULT 0, "
            "source TEXT NOT NULL DEFAULT 'tencent_index', updated_at TEXT)")
        conn.execute(
            "CREATE TABLE pick_outcomes (date TEXT, source TEXT, code TEXT, "
            "strategy TEXT, name TEXT, kind TEXT, score REAL, buy REAL, stop REAL, "
            "target REAL, exit_date TEXT, exit_price REAL, outcome_pct REAL, "
            "win INT, labeled_at TEXT, exit_reason TEXT)")
        for day, regime in (("2026-11-20", "bull"), ("2026-12-20", "bear")):
            conn.execute(
                "INSERT INTO market_regime_daily VALUES (?,?,?,?,?)",
                (day, regime, 0.5, "tencent_index", day))
            for _ in range(30):
                conn.execute(
                    "INSERT INTO pick_outcomes (date,source,code,strategy,name,kind,"
                    "score,buy,stop,target,exit_date,exit_price,outcome_pct,win,"
                    "labeled_at,exit_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (day, "live", "A", "回调买入", "X", "买入信号", 50.0, 10.0,
                     9.0, 12.0, day, 10.5, 0.05, 1, day, "time"))
        conn.commit()
        layers = mod._stratified_layers_safe(conn, as_of="2026-11-24")
        assert set(layers) == {"bull"}, "未来（12-20 bear）的层不能出现在 11-24"
        all_layers = mod._stratified_layers_safe(conn)
        assert {"bull", "bear"} <= set(all_layers)
        conn.close()

    def test_historical_cb_alerts_are_skipped(self, tmp_path):
        """cb-alerts.json 是实时快照 —— 回填历史日期不能把它当那天预警。"""
        import sqlite3
        mod = _load_script()
        site = tmp_path / "site"
        site.mkdir()
        (site / "cb-alerts.json").write_text(
            '{"alerts":[{"code":"113059"}]}', encoding="utf-8")
        db = tmp_path / "a.db"
        conn = sqlite3.connect(db)
        try:
            conn.execute("CREATE TABLE daily_prices (trade_date TEXT)")
            conn.execute("INSERT INTO daily_prices VALUES ('2026-11-24')")
            conn.execute("INSERT INTO daily_prices VALUES ('2026-12-24')")
            conn.commit()
        finally:
            conn.close()
        cur = mod.build_briefing_input(site_data=site, db_path=str(db))
        old = mod.build_briefing_input(site_data=site, db_path=str(db), date="2026-11-24")
        assert cur["date"] == "2026-12-24"
        assert cur["cb_advice"]["alerts"] == [{"code": "113059"}]
        assert old["cb_advice"]["alerts"] == [], "历史日期不能带当前实时 alerts"


class TestBriefingDateValidation:
    @pytest.fixture()
    def client(self):
        from app import create_app
        app = create_app(str(ROOT / "hs300.db"), 10)
        app.config.update(TESTING=True)
        return app.test_client()

    def test_bad_date_is_rejected(self, client):
        assert client.get("/api/briefing/input?date=../../etc/passwd").status_code == 400
        assert client.get("/api/briefing/input?date=not-a-date").status_code == 400
        assert client.get("/api/briefing/not-a-date").status_code == 400
