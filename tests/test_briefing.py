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
