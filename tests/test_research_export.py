# tests/test_research_export.py
"""research.json 的契约。"""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))   # 计划里的 `import generate_research`


def _seed(tmp_path):
    db = tmp_path / "t.db"
    conn = sqlite3.connect(str(db))
    conn.executescript("""
    CREATE TABLE daily_picks (date TEXT, rank INTEGER, kind TEXT, code TEXT,
        name TEXT, strategy TEXT, buy REAL, stop REAL, target REAL, score REAL);
    CREATE TABLE pick_outcomes (date TEXT, source TEXT, code TEXT, strategy TEXT,
        name TEXT, kind TEXT, score REAL, buy REAL, stop REAL, target REAL,
        exit_date TEXT, exit_price REAL, outcome_pct REAL, win INTEGER,
        labeled_at TEXT, exit_reason TEXT);
    CREATE TABLE index_prices (code TEXT, date TEXT, close REAL, source TEXT);
    CREATE TABLE market_regime_daily (date TEXT, regime TEXT, confidence REAL, source TEXT);
    CREATE TABLE strategy_config (
        version INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL, active_json TEXT NOT NULL,
        ratios_json TEXT NOT NULL, metrics_json TEXT,
        status TEXT NOT NULL, reason TEXT DEFAULT '');
    CREATE TABLE hs300_constituents (code TEXT, name TEXT, exchange TEXT, updated_at TEXT);
    CREATE TABLE daily_prices (code TEXT, trade_date TEXT, close REAL,
        open REAL, high REAL, low REAL, volume REAL, amount REAL, adj_basis TEXT);
    """)
    conn.execute("INSERT INTO index_prices VALUES ('sh000300','2026-01-02',100.0,'t')")
    conn.execute("INSERT INTO index_prices VALUES ('sh000300','2026-01-03',101.0,'t')")
    conn.execute("INSERT INTO index_prices VALUES ('sh000300','2026-01-09',105.0,'t')")
    conn.execute("INSERT INTO market_regime_daily VALUES ('2026-01-02','bull',0.8,'t')")
    conn.execute("INSERT INTO strategy_config (created_at, active_json, ratios_json, "
                 "status) VALUES ('2026-01-01T00:00:00', '[\"回调买入\"]', '{}', 'champion')")
    for d, o in (("2026-01-02", 0.10), ("2026-01-03", -0.05)):
        conn.execute(
            "INSERT INTO pick_outcomes VALUES (?, 'live', '000001', '回调买入', 'x', "
            "'买入信号', 90.0, 10.0, 9.0, 12.0, '2026-01-09', 10.0, ?, 1, 'x', 'target')",
            (d, o))
        conn.execute(
            "INSERT INTO daily_picks VALUES (?, 1, '买入信号', '000001', 'x', "
            "'回调买入', 10.0, 9.0, 12.0, 90.0)", (d,))
    conn.execute("INSERT INTO daily_prices VALUES ('000001','2026-01-02',100.0,"
                 "100.0,100.0,100.0,1.0,1.0,'none')")
    conn.execute("INSERT INTO daily_prices VALUES ('000001','2026-01-03',101.0,"
                 "101.0,101.0,101.0,1.0,1.0,'none')")
    conn.commit(); conn.close()
    return db


def test_generate_writes_json(tmp_path):
    import generate_research
    db = _seed(tmp_path)
    out = tmp_path / "research.json"
    rc = generate_research.generate(str(db), str(out))
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["schema_version"] == "1.0"
    assert data["strategies"]
    assert "max_possible_coverage" in data


def test_json_contract_fields_present(tmp_path):
    import generate_research
    db = _seed(tmp_path)
    out = tmp_path / "research.json"
    generate_research.generate(str(db), str(out))
    data = json.loads(out.read_text(encoding="utf-8"))
    for key in ("generated_at", "as_of_date", "data_through", "dataset_version",
                "code_version", "config_version", "benchmark", "oos_split",
                "max_possible_coverage", "strategies", "data_warnings"):
        assert key in data, f"缺字段 {key}"
    assert data["dataset_version"].startswith("sha256:")
    s = data["strategies"][0]
    for key in ("strategy_id", "display_name", "family", "state", "state_reason",
                "state_evidence", "gates", "gate_summary", "score",
                "win_rates", "risk", "oos"):
        assert key in s, f"策略缺字段 {key}"
    assert len(s["gates"]) == 6
    assert len(s["score"]["dimensions"]) == 5


def test_total_recomputable_from_dimensions(tmp_path):
    import generate_research
    db = _seed(tmp_path)
    out = tmp_path / "research.json"
    generate_research.generate(str(db), str(out))
    data = json.loads(out.read_text(encoding="utf-8"))
    for s in data["strategies"]:
        dims = s["score"]["dimensions"]
        total = round(sum(d["weight"] * (d["score"] or 0.0) for d in dims), 1)
        assert abs(total - s["score"]["total"]) < 0.15, s["display_name"]
        cov = round(sum(d["weight"] * d["coverage"] for d in dims), 4)
        assert abs(cov - s["score"]["coverage"]) < 0.01, s["display_name"]


def test_bench_return_uses_same_holding_window():
    """超额基准必须是**同持有期**（entry → exit）的指数收益，不是当日指数收益。"""
    import generate_research as gr
    close = {"2026-01-02": 100.0, "2026-01-05": 105.0, "2026-01-09": 110.0}
    assert gr._bench_return(close, "2026-01-02", "2026-01-09") == pytest.approx(0.10)
    assert gr._bench_return(close, "2026-01-02", "2026-01-02") == 0.0
    assert gr._bench_return(close, "2026-01-02", "2099-01-01") is None   # 缺日期 ⇒ None
    assert gr._bench_return(close, "", "2026-01-09") is None


def test_periods_are_non_overlapping_cohorts():
    """评估期是互不重叠的 10 日 cohort —— 不是「每天一期」的重复计数。"""
    import generate_research as gr
    from research.loader import Sample

    dates = [f"2026-01-{i:02d}" for i in range(1, 13)]       # 12 个交易日
    samples = [
        Sample(date=d, source="live", code="000001", strategy="回调买入",
               kind="买入信号", score=1.0, buy=1.0, stop=1.0, target=1.0,
               outcome_pct=0.01, win=True, exit_reason="target", exit_date=d)
        for d in dates
    ]
    close = {d: 100.0 for d in dates}
    periods = gr._periods(samples, close, dates)
    assert [p["n"] for p in periods] == [10, 2]             # 10 日一段，不重叠
    assert periods[1]["from"] > periods[0]["to"]


def test_unavailable_values_are_null_not_zero(tmp_path):
    import generate_research
    db = _seed(tmp_path)
    out = tmp_path / "research.json"
    generate_research.generate(str(db), str(out))
    data = json.loads(out.read_text(encoding="utf-8"))
    for s in data["strategies"]:
        assert s["win_rates"]["probability_calibration"] is None
        assert s["win_rates"]["calibration_note"]
        assert s["risk"]["capacity"] is None
        assert s["risk"]["capacity_note"]


def test_turnover_and_cost_computed_from_consecutive_pick_dates(tmp_path):
    """换手率与成本从 daily_picks 的调仓日算出（不硬编码为 None）。"""
    import generate_research
    db = _seed(tmp_path)
    conn = sqlite3.connect(str(db))
    conn.execute("INSERT INTO daily_picks VALUES ('2026-01-03', 2, '买入信号', "
                 "'000002', 'y', '回调买入', 10.0, 9.0, 12.0, 80.0)")
    conn.commit(); conn.close()
    out = tmp_path / "research.json"
    generate_research.generate(str(db), str(out))
    data = json.loads(out.read_text(encoding="utf-8"))
    s = [x for x in data["strategies"] if x["display_name"] == "回调买入"][0]
    assert s["risk"]["turnover"] is not None
    assert s["risk"]["turnover"] > 0
    assert s["risk"]["cost"] is not None
    assert s["risk"]["cost_note"], "成本必须标注「当前费率回填历史」这个近似"


def test_snapshot_row_written(tmp_path):
    import generate_research
    db = _seed(tmp_path)
    out = tmp_path / "research.json"
    generate_research.generate(str(db), str(out))
    conn = sqlite3.connect(str(db))
    n = conn.execute("SELECT COUNT(*) FROM research_snapshots").fetchone()[0]
    conn.close()
    assert n == 1


def test_dead_factor_caveat_is_per_strategy(tmp_path, monkeypatch):
    """死因子的 caveat 必须是**每个策略自己的**，不是循环最后那个策略的。"""
    import generate_research
    db = _seed(tmp_path)
    out = tmp_path / "research.json"
    fake = {"dividend_lowvol_defensive": ["A"], "pharma_quality_value": ["B"]}
    monkeypatch.setattr(generate_research, "factor_sets", lambda: fake)
    monkeypatch.setattr(
        generate_research, "dead_weight_share",
        lambda fs, stocks: {"dead": [fs[0]], "weight_share": 0.1,
                            "note": f"{fs[0]} 是常量因子"})
    generate_research.generate(str(db), str(out))
    data = json.loads(out.read_text(encoding="utf-8"))
    by_name = {s["display_name"]: s for s in data["strategies"]}
    assert "A 是常量因子" in by_name["高股息+低波防御"]["caveats"]
    assert "B 是常量因子" in by_name["医药多因子价值+质量"]["caveats"]
    assert not any("是常量因子" in c for c in by_name["回调买入"]["caveats"])


def test_cohorts_slice_the_holdout_trading_calendar_not_sample_dates(tmp_path, monkeypatch):
    """cohort 边界来自准封存期的**交易日历**（所有策略共享），不是该策略的样本日。"""
    import datetime as dt
    import generate_research
    from research.loader import ResearchContext, Sample

    db = _seed(tmp_path)
    cal = [(dt.date(2026, 9, 8) + dt.timedelta(days=i)).isoformat()
           for i in range(30)]                      # 30 个交易日 → 3 个 cohort
    sample_dates = [cal[0], cal[10], cal[20]]       # 策略只在每个 cohort 的一天有样本
    samples = [
        Sample(date=d, source="live", code="000001", strategy="回调买入",
               kind="买入信号", score=1.0, buy=1.0, stop=1.0, target=1.0,
               outcome_pct=0.01, win=True, exit_reason="time", exit_date=d)
        for d in sample_dates
    ]
    ctx = ResearchContext(
        samples=samples,
        benchmark=[(d, 100.0) for d in cal],
        daily_coverage={d: 300 for d in cal},
    )
    monkeypatch.setattr(generate_research, "load_all", lambda db_path: ctx)
    payload = generate_research.build_payload(str(db))
    s = [x for x in payload["strategies"] if x["display_name"] == "回调买入"][0]
    # 旧口径（按「有样本的日期」切）：3 个样本日挤在同一个 cohort ⇒ 1 期。
    assert s["win_rates"]["n_periods"] == 3
