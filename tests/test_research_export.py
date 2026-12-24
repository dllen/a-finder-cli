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
        cov = round(sum(d["weight"] * d["coverage"] for d in dims), 4)
        assert abs(cov - s["score"]["coverage"]) < 0.01, s["display_name"]
        if s["score"]["coverage"] == 0:
            # coverage==0 时所有维度都不可得；0.0 只是 Σ(w×0) 的假总分，
            # 必须输出 None（页面显示「不可得 + 原因」，不是「0 分」）。
            assert s["score"]["total"] is None, s["display_name"]
            continue
        total = round(sum(d["weight"] * (d["score"] or 0.0) for d in dims), 1)
        assert abs(total - s["score"]["total"]) < 0.15, s["display_name"]


def test_zero_coverage_has_no_numeric_total(tmp_path):
    """fixture 必须有 coverage==0 的策略，且其 total 是 None 而不是 0。"""
    import generate_research
    db = _seed(tmp_path)
    out = tmp_path / "research.json"
    generate_research.generate(str(db), str(out))
    data = json.loads(out.read_text(encoding="utf-8"))
    zero = [s for s in data["strategies"] if s["score"]["coverage"] == 0]
    assert zero, "fixture 应至少包含一个 coverage==0 的策略"
    assert all(s["score"]["total"] is None for s in zero)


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


# ---------- code-quality 审查修复的回归锁 ----------

def _mk_sample(date, outcome, exit_date=None):
    from research.loader import Sample
    return Sample(date=date, source="live", code="000001", strategy="回调买入",
                  kind="买入信号", score=1.0, buy=1.0, stop=1.0, target=1.0,
                  outcome_pct=outcome, win=outcome > 0, exit_reason="time",
                  exit_date=exit_date or date)


def _mk_ctx(samples, cal, portfolios=None):
    from research.loader import ResearchContext
    return ResearchContext(
        samples=samples,
        benchmark=[(d, 100.0) for d in cal],
        daily_coverage={d: 300 for d in cal},
        portfolios=portfolios or {},
    )


def _holdout_payload(tmp_path, monkeypatch, ctx):
    import generate_research
    db = _seed(tmp_path)
    monkeypatch.setattr(generate_research, "load_all", lambda db_path: ctx)
    return generate_research.build_payload(str(db))


def _by_name(payload, name):
    return [s for s in payload["strategies"] if s["display_name"] == name][0]


def _cal30():
    import datetime as dt
    return [(dt.date(2026, 9, 8) + dt.timedelta(days=i)).isoformat()
            for i in range(30)]


def test_empty_cohorts_are_flat_zero_and_count_as_periods(tmp_path, monkeypatch):
    """无样本的 cohort 按空仓 0 收益计入；年化用全部日历期数（不是非空期数）。"""
    import generate_research as gr
    import datetime as dt
    cal = _cal30()
    extra = [(dt.date(2026, 10, 8) + dt.timedelta(days=i)).isoformat()
             for i in range(10)]
    samples = [_mk_sample(cal[0], 0.01)]
    # close 用全量指数日期（可超出 holdout 日历）：末 cohort 也要满 10 日窗口
    periods = gr._periods(samples, {d: 100.0 for d in cal + extra}, cal)
    assert [p["n"] for p in periods] == [1, 0, 0]
    assert periods[1]["return"] == 0.0
    # 空 cohort 的基准 = 同一窗口（cohort 首日 → 之后第 HOLDING_DAYS 个指数交易日）
    assert periods[1]["benchmark_return"] == 0.0

    ctx = _mk_ctx(samples, cal)
    ctx.benchmark = [(d, 100.0) for d in cal + extra]
    payload = _holdout_payload(tmp_path, monkeypatch, ctx)
    s = _by_name(payload, "回调买入")
    assert s["win_rates"]["n_periods"] == 3
    # 3 期（含 2 期空仓 0 收益）→ 1.01 ** (25.2/3) - 1，而不是 1.01**25.2 - 1
    assert s["risk"]["annual_return"] == pytest.approx(1.01 ** (25.2 / 3) - 1)
    assert s["win_rates"]["portfolio_positive_period"] == pytest.approx(1 / 3, abs=1e-4)
    assert s["risk"]["annual_excess"] is not None      # 空仓期基准补齐 ⇒ 期数对齐
    assert s["win_rates"]["portfolio_excess"] == pytest.approx(1 / 3, abs=1e-4)
    assert any("空仓 0 收益" in c for c in s["caveats"])


def test_unrecovered_drawdown_is_not_treated_as_unavailable(tmp_path, monkeypatch):
    """「未恢复」是结果型 None（≠ 数据不可得）：不能扣 coverage、不能换覆盖组。"""
    cal = _cal30()
    dates = [cal[0], cal[10], cal[20]]
    samples = [_mk_sample(d, o) for d, o in zip(dates, [0.10, -0.05, 0.01])]
    portfolios = {"pullback_buy": {cal[0]: ["000001", "000002"],
                                   cal[1]: ["000001"]}}
    ctx = _mk_ctx(samples, cal, portfolios)
    payload = _holdout_payload(tmp_path, monkeypatch, ctx)
    s = _by_name(payload, "回调买入")
    assert s["risk"]["drawdown_recovery_days"] is None      # 未恢复 → 如实记 null
    assert s["risk"]["recovery_status"] == "未恢复"
    assert s["score"]["coverage"] == pytest.approx(0.7333, abs=1e-4)
    assert s["score"]["coverage_group"] == "高覆盖"
    dim = next(d for d in s["score"]["dimensions"] if d["id"] == "drawdown")
    assert dim["sub_scores"].get("recovery_days") is not None


def test_gate3_helpers_compute_worst_year_and_drop_top1():
    import generate_research as gr
    close = {"2025-12-01": 100.0, "2025-12-02": 110.0,
             "2026-09-08": 100.0, "2026-09-09": 110.0}
    samples = [_mk_sample("2025-12-01", 0.10, exit_date="2025-12-02"),
               _mk_sample("2026-09-08", 0.05, exit_date="2026-09-09")]
    # 2025 超额 = .10 - .10 = 0；2026 超额 = .05 - .10 = -.05 ⇒ 取最小
    assert set(gr._excess_by_year(samples, close)) == {"2025", "2026"}
    assert gr._worst_year_excess(samples, close) == pytest.approx(-0.05)

    close2 = {"2026-09-08": 100.0, "2026-09-09": 100.0, "2026-09-10": 100.0}
    samples2 = [_mk_sample("2026-09-08", 0.10), _mk_sample("2026-09-09", 0.05),
                _mk_sample("2026-09-10", 0.0)]
    assert gr._excess_without_top1(samples2, close2) == pytest.approx(0.025)


def test_gate3_is_computed_not_unavailable(tmp_path, monkeypatch):
    """有 holdout 样本 ⇒ gate 3 有数：worst_year_excess / excess_without_top1."""
    cal = _cal30()
    samples = [_mk_sample(cal[i % 30], 0.01) for i in range(120)]   # ≥ MIN_GATE_SAMPLES
    ctx = _mk_ctx(samples, cal)
    payload = _holdout_payload(tmp_path, monkeypatch, ctx)
    s = _by_name(payload, "回调买入")
    g3 = next(g for g in s["gates"] if g["id"] == "no_single_dependency")
    assert g3["result"] == "PARTIAL"
    assert g3["evidence"]["worst_year_excess"] == pytest.approx(0.01, abs=1e-4)
    assert g3["evidence"]["excess_without_top1"] == pytest.approx(0.01, abs=1e-4)


def test_small_holdout_sample_cannot_pass_gate2_or_be_rejected(tmp_path, monkeypatch):
    """len(holdout) < MIN_GATE_SAMPLES ⇒ gate 2 UNAVAILABLE（不能算通过，也不能算失败）。"""
    cal = _cal30()
    samples = [_mk_sample(d, -0.01) for d in cal]      # 30 个样本 < 100
    ctx = _mk_ctx(samples, cal)
    payload = _holdout_payload(tmp_path, monkeypatch, ctx)
    s = _by_name(payload, "回调买入")
    g2 = next(g for g in s["gates"] if g["id"] == "oos_economic")
    assert g2["result"] == "UNAVAILABLE"
    g3 = next(g for g in s["gates"] if g["id"] == "no_single_dependency")
    assert g3["result"] == "UNAVAILABLE"
    assert s["state"] != "REJECTED"


def test_snapshot_id_excludes_generated_at():
    import generate_research
    base = {"generated_at": "2026-01-01T00:00:00", "as_of_date": "2026-11-23"}
    other = {**base, "generated_at": "2030-01-01T00:00:00"}
    assert generate_research._snapshot_id(base) == generate_research._snapshot_id(other)


def test_data_quality_gate_is_derived_from_holdout_window(tmp_path, monkeypatch):
    """data_quality_ok 由 holdout 窗口内的数据推导；窗口外的问题不影响 gate 1。"""
    import generate_research
    cal = _cal30()
    samples = [_mk_sample(d, 0.01) for d in cal]
    ctx = _mk_ctx(samples, cal)
    ctx.daily_coverage["2026-12-24"] = 123       # 窗口外 ⇒ 不影响
    ctx.adj_basis_mixed_dates = ["2026-12-08"]    # 窗口外 ⇒ 不影响
    db = _seed(tmp_path)
    monkeypatch.setattr(generate_research, "load_all", lambda db_path: ctx)
    s = _by_name(generate_research.build_payload(str(db)), "回调买入")
    g1 = next(g for g in s["gates"] if g["id"] == "data_quality")
    assert g1["result"] == "PASS"

    ctx.daily_coverage[cal[0]] = 100               # 窗口内不完整 ⇒ FAIL
    s = _by_name(generate_research.build_payload(str(db)), "回调买入")
    g1 = next(g for g in s["gates"] if g["id"] == "data_quality")
    assert g1["result"] == "FAIL"
    assert s["gate_summary"]["eligible"] is False

    ctx.daily_coverage[cal[0]] = 300
    ctx.adj_basis_mixed_dates = [cal[5]]           # 窗口内混口径 ⇒ FAIL
    s = _by_name(generate_research.build_payload(str(db)), "回调买入")
    g1 = next(g for g in s["gates"] if g["id"] == "data_quality")
    assert g1["result"] == "FAIL"


def test_enough_holdout_samples_can_pass_gate2(tmp_path, monkeypatch):
    """≥ MIN_GATE_SAMPLES 且超额 > 阈值 ⇒ gate 2 PASS（阈值没被写死成不可达）。"""
    cal = _cal30()
    samples = [_mk_sample(cal[i % len(cal)], 0.01) for i in range(120)]
    ctx = _mk_ctx(samples, cal)
    payload = _holdout_payload(tmp_path, monkeypatch, ctx)
    s = _by_name(payload, "回调买入")
    g2 = next(g for g in s["gates"] if g["id"] == "oos_economic")
    assert g2["result"] == "PASS"


def test_empty_cohort_benchmark_uses_same_holding_window():
    """空 cohort 的 benchmark_return = cohort 首日 → 之后第 HOLDING_DAYS 个**指数交易日**。

    ⚠️ 不能用 holdout 日历末尾截断：49 天日历的最后一段只有 9 天 ⇒ 基准少算一天。
    close_by_date 来自全量 index_prices，可超出 HOLDOUT_TO。
    """
    import generate_research as gr
    import datetime as dt
    cal = _cal30()
    extra = [(dt.date(2026, 10, 8) + dt.timedelta(days=i)).isoformat()
             for i in range(10)]
    close = {d: 100.0 for d in cal + extra}
    close[cal[10]] = 110.0
    close[extra[0]] = 120.0          # = cal[20] 之后的第 10 个指数交易日
    samples = [_mk_sample(cal[10], 0.01)]      # 只有第 2 个 cohort 有样本
    periods = gr._periods(samples, close, cal)
    assert periods[0]["n"] == 0
    assert periods[0]["benchmark_return"] == pytest.approx(0.10)   # cal[0] → cal[10]
    assert periods[2]["n"] == 0
    assert periods[2]["benchmark_return"] == pytest.approx(0.20)   # cal[20] → extra[0]
    assert periods[2]["benchmark_return"] is not None


def test_drawdown_recovery_days_are_trading_days(tmp_path, monkeypatch):
    """cohort 步数 × HOLDING_DAYS —— 1 步（10 个交易日）要显示成 10 天。"""
    cal = _cal30()
    dates = [cal[0], cal[10], cal[20]]
    samples = [_mk_sample(d, o) for d, o in zip(dates, [0.10, -0.05, 0.10])]
    ctx = _mk_ctx(samples, cal)
    payload = _holdout_payload(tmp_path, monkeypatch, ctx)
    s = _by_name(payload, "回调买入")
    assert s["risk"]["recovery_status"] == "已恢复"
    assert s["risk"]["drawdown_recovery_days"] == 10   # 1 个 cohort × HOLDING_DAYS
    assert "交易日" in s["risk"]["drawdown_recovery_days_note"]


def test_worst_year_excess_uses_all_judged_samples_not_only_holdout(tmp_path, monkeypatch):
    """gate3 的「年份依赖」要跨 dev+holdout 全样本 —— 只算 holdout 只有 2026 一年。"""
    import generate_research as gr
    cal = _cal30()
    holdout_samples = [_mk_sample(cal[i % 30], 0.01) for i in range(120)]
    dev_dates = ["2025-09-01", "2025-09-02"]     # 2025 年、DEV 期
    dev_samples = [_mk_sample(d, -0.05) for d in dev_dates]
    samples = dev_samples + holdout_samples
    ctx = _mk_ctx(samples, cal)
    ctx.benchmark = [(d, 100.0) for d in cal] + [(d, 100.0) for d in dev_dates]
    payload = _holdout_payload(tmp_path, monkeypatch, ctx)
    s = _by_name(payload, "回调买入")
    g3 = next(g for g in s["gates"] if g["id"] == "no_single_dependency")
    assert g3["evidence"]["worst_year_excess"] == pytest.approx(-0.05)   # 2025 dev 年最差
    assert g3["result"] == "FAIL"
    assert set(gr._excess_by_year(
        samples, {d: 100.0 for d in [*cal, *dev_dates]})) == {"2025", "2026"}


def test_no_holdout_samples_means_zero_periods_not_five_zeros(tmp_path, monkeypatch):
    cal = _cal30()
    samples = [_mk_sample("2026-01-05", 0.01)]      # 只有 dev 样本，没有 holdout
    ctx = _mk_ctx(samples, cal)
    ctx.benchmark = [(d, 100.0) for d in cal] + [("2026-01-05", 100.0)]
    payload = _holdout_payload(tmp_path, monkeypatch, ctx)
    s = _by_name(payload, "回调买入")
    assert s["win_rates"]["n_periods"] == 0
    assert s["risk"]["annual_return"] is None
    assert s["risk"]["annual_vol"] is None
    assert s["win_rates"]["portfolio_positive_period"] is None
    assert not any("空仓 0 收益" in c for c in s["caveats"])


def test_data_quality_gate_fails_on_empty_holdout_window(tmp_path, monkeypatch):
    """空窗口的 all([])==True 会让 gate1 假 PASS ⇒ 必须 False。"""
    import generate_research
    from research.loader import ResearchContext
    db = _seed(tmp_path)
    monkeypatch.setattr(generate_research, "load_all",
                        lambda db_path: ResearchContext())
    payload = generate_research.build_payload(str(db))
    s = payload["strategies"][0]
    g1 = next(g for g in s["gates"] if g["id"] == "data_quality")
    assert g1["result"] == "FAIL"


def test_zero_coverage_has_no_rank(tmp_path):
    """coverage==0 的策略总分为 None，也不该显示一个按 0 分算出来的排名。"""
    import generate_research

    db = _seed(tmp_path)
    out = tmp_path / "research.json"
    generate_research.generate(str(db), str(out))
    data = json.loads(out.read_text(encoding="utf-8"))
    zero = [s for s in data["strategies"] if s["score"]["coverage"] == 0]
    assert zero
    assert all(s["score"]["rank"] is None for s in zero)
    # 该 fixture 的 holdout 窗口没有已判定样本 ⇒ 门槛 1 FAIL ⇒ 全部 ineligible。
    # 「有覆盖度」不再是「有排名」的充分条件（spec §8.3 第 1 条：先按门槛）。
    assert any(s["score"]["coverage"] > 0 for s in data["strategies"])
    assert all(s["score"]["rank"] is None for s in data["strategies"])


def _sample_named(date, outcome, strategy):
    from research.loader import Sample
    return Sample(date=date, source="live", code="000001", strategy=strategy,
                  kind="买入信号", score=1.0, buy=1.0, stop=1.0, target=1.0,
                  outcome_pct=outcome, win=outcome > 0, exit_reason="time",
                  exit_date=date)


def _eligibility_ctx():
    """回调买入 eligible（正超额）；RSI超卖 ineligible（负超额）。两者都有覆盖度。"""
    cal = _cal30()
    samples = (
        [_sample_named(cal[i % 30], 0.01, "回调买入") for i in range(120)]
        + [_sample_named(cal[i % 30], -0.02, "RSI超卖") for i in range(120)]
    )
    return _mk_ctx(samples, cal)


def test_ineligible_strategy_has_no_numeric_rank(tmp_path, monkeypatch):
    """P0：eligible=false 的策略不得有数字 rank（即使它有总分 / 覆盖度）。"""
    payload = _holdout_payload(tmp_path, monkeypatch, _eligibility_ctx())
    ok = _by_name(payload, "回调买入")
    bad = _by_name(payload, "RSI超卖")
    assert ok["gate_summary"]["eligible"] is True
    assert bad["gate_summary"]["eligible"] is False
    # 关键：bad 不是 coverage==0 才没有 rank —— 它照样有总分与覆盖度
    assert bad["score"]["coverage"] > 0
    assert bad["score"]["total"] is not None
    assert bad["score"]["rank"] is None
    # 同组 eligible 的策略仍然有排名（且从 1 开始，没有因为被筛掉的占位而留空号）
    assert ok["score"]["rank"] == 1


def test_every_numeric_rank_requires_eligible(tmp_path, monkeypatch):
    """导出层的总不变量：带数字 rank ⇒ gate_summary.eligible is True。"""
    payload = _holdout_payload(tmp_path, monkeypatch, _eligibility_ctx())
    ranked = [s for s in payload["strategies"] if s["score"]["rank"] is not None]
    assert ranked, "fixture 必须至少有一个 eligible 的策略拿到 rank"
    assert all(s["gate_summary"]["eligible"] is True for s in ranked)
    # 有 eligible、有覆盖度的策略拿到了数字 rank
    assert any(s["score"]["coverage"] > 0 and s["gate_summary"]["eligible"]
               for s in ranked)


def test_fundamental_strategy_carries_snapshot_caveat(tmp_path):
    """spec §13.4：基本面策略的样本外结论必须带 caveat 标签。"""
    import generate_research
    db = _seed(tmp_path)
    payload = generate_research.build_payload(str(db))
    s = _by_name(payload, "医药多因子价值+质量")
    assert any("基本面" in c and "2026-10-25" in c for c in s["caveats"])


def _make_export_db(tmp_path):
    from db_repository import open_db

    db = tmp_path / "export.db"
    open_db(str(db)).close()
    return db


def test_export_copies_research_json_and_renders_html(tmp_path, monkeypatch):
    import export_json

    db = _make_export_db(tmp_path)
    snapshot = tmp_path / "source_research.json"
    body = json.dumps({"schema_version": "1.0", "probe": "唯一一份"},
                      ensure_ascii=False)
    snapshot.write_text(body, encoding="utf-8")
    monkeypatch.setattr(export_json, "RESEARCH_SOURCE", snapshot)
    out = tmp_path / "site"

    assert export_json.export(str(db), str(out)) == 0
    assert (out / "data" / "research.json").read_text(encoding="utf-8") == body
    html = (out / "research.html").read_text(encoding="utf-8")
    assert "策略研究" in html
    assert "static/js/research.js?v=" in html


def test_export_keeps_existing_research_snapshot_in_custom_out(tmp_path, monkeypatch):
    """非默认 --out：out/data 里刚生成的快照优先，不能被仓库旧快照覆盖。"""
    import export_json

    db = _make_export_db(tmp_path)
    old_source = tmp_path / "old_source.json"
    old_source.write_text(json.dumps({"schema_version": "1.0", "probe": "OLD"}),
                          encoding="utf-8")
    monkeypatch.setattr(export_json, "RESEARCH_SOURCE", old_source)
    out = tmp_path / "dist"
    snapshot = out / "data" / "research.json"
    snapshot.parent.mkdir(parents=True)
    new_body = json.dumps({"schema_version": "1.0", "probe": "NEW"})
    snapshot.write_text(new_body, encoding="utf-8")

    assert export_json.export(str(db), str(out)) == 0
    assert snapshot.read_text(encoding="utf-8") == new_body
    assert (out / "research.html").exists()


def test_export_handles_research_source_inside_output(tmp_path, monkeypatch):
    """`--out site` 时源与目标是同一个文件 —— shutil.copy 必须不炸。"""
    import export_json

    db = _make_export_db(tmp_path)
    out = tmp_path / "site"
    data_dir = out / "data"
    data_dir.mkdir(parents=True)
    snapshot = data_dir / "research.json"
    snapshot.write_text(json.dumps({"schema_version": "1.0"}), encoding="utf-8")
    monkeypatch.setattr(export_json, "RESEARCH_SOURCE", snapshot)

    assert export_json.export(str(db), str(out)) == 0
    assert snapshot.exists()
    assert (out / "research.html").exists()


def test_export_cache_busts_double_quoted_js_import(tmp_path, monkeypatch):
    """briefing.js 的 `from "./api.js"` 双引号 import 也要拿到 ?v=。"""
    import export_json

    db = _make_export_db(tmp_path)
    monkeypatch.setattr(export_json, "RESEARCH_SOURCE", tmp_path / "missing.json")
    out = tmp_path / "site"
    assert export_json.export(str(db), str(out)) == 0
    src = (out / "static" / "js" / "briefing.js").read_text(encoding="utf-8")
    assert 'from "./api.js?v=' in src


# ------------------------------------------------------------------ Task 17
# CI / a-finder.sh 接入：指数同步 + 研究快照必须在 export 之前

def _workflow_text(name):
    return (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")


def _cmd_site_body():
    import re
    src = (ROOT / "a-finder.sh").read_text(encoding="utf-8")
    m = re.search(r"^cmd_site\(\) \{(.*?)^\}", src, re.S | re.M)
    assert m, "cmd_site 函数体找不到"
    return m.group(1)


def test_a_finder_site_runs_research_steps():
    src = (ROOT / "a-finder.sh").read_text(encoding="utf-8")
    assert "sync_index_prices" in src
    assert "generate_research" in src


def _research_helper_body():
    import re
    src = (ROOT / "a-finder.sh").read_text(encoding="utf-8")
    m = re.search(r"^ensure_research_snapshot\(\) \{(.*?)^\}", src, re.S | re.M)
    assert m, "ensure_research_snapshot 函数体找不到"
    return m.group(1)


def test_a_finder_site_orders_index_research_before_export():
    """顺序：指数同步 → 研究快照 → export。

    export_json.py 在 out/data/research.json 已存在时保留它（缺失时才从
    仓库默认快照兜底），所以先在同一个 $out 里生成新快照再导出是安全的。
    两步 2026-12-24 起抽到 ensure_research_snapshot（cmd_site / cmd_refresh 共用）。
    """
    body = _cmd_site_body()
    helper = _research_helper_body()
    index_at = helper.index('run_py "$ROOT_DIR/scripts/sync_index_prices.py"')
    research_at = helper.index('run_py "$ROOT_DIR/scripts/generate_research.py"')
    assert index_at < research_at
    call = 'ensure_research_snapshot "$db" "$out"'
    assert call in body
    assert body.index(call) < body.index('run_py "$ROOT_DIR/export_json.py"')

    idx_seg = helper[index_at:research_at]
    res_seg = helper[research_at:]
    assert '--db "$db"' in idx_seg
    assert '--db "$db"' in res_seg
    assert '--out "$out/data/research.json"' in res_seg
    # 指数同步是 best-effort；研究快照 fail-closed —— 失败必须中止导出
    assert "||" in idx_seg and "WARN" in idx_seg
    assert "return 1" in res_seg
    assert "ERROR" in res_seg
    assert "WARN" not in res_seg, "generate_research 失败不许再降级成 WARN 继续导出"


def test_a_finder_refresh_also_runs_research_steps():
    """cmd_refresh 是另一条可 --push 的入口：不能绕过指数基准 + 研究快照。"""
    import re
    src = (ROOT / "a-finder.sh").read_text(encoding="utf-8")
    m = re.search(r"^cmd_refresh\(\) \{(.*?)^\}", src, re.S | re.M)
    assert m, "cmd_refresh 函数体找不到"
    body = m.group(1)
    call = 'ensure_research_snapshot "$db" "$out"'
    assert call in body
    assert body.index(call) < body.index('run_py "$ROOT_DIR/export_json.py"')
    assert "|| return 1" in body[body.index(call):body.index(call) + 80]


def test_weekly_workflow_generates_research():
    p = ROOT / ".github" / "workflows" / "weekly-evolve.yml"
    if not p.exists():
        pytest.skip("没有 weekly-evolve.yml")
    text = p.read_text(encoding="utf-8")
    assert "generate_research" in text
    # 周更也要同步指数（超额基准），且必须在生成快照之前
    assert text.index("sync_index_prices.py") < text.index("generate_research")
    # 快照会写入 research_snapshots 表 ⇒ 必须在保存谱系之前
    assert text.index("generate_research") < text.index("保存谱系到 release")
    # 研究快照生成失败必须让 step 失败（不再 || warning 吞掉）
    research_at = text.index("generate_research.py")
    research_step_at = text.rindex("- name: 生成策略研究快照", 0, research_at)
    research_step = text[research_step_at:text.index("瘦身库（trade_plan 是派生表", research_at)]
    assert "set -euo pipefail" in research_step
    assert "::warning::" not in research_step


def test_deploy_site_workflow_syncs_index_and_research_before_export():
    text = _workflow_text("deploy-site.yml")
    export_at = text.index("python3 export_json.py")
    index_at = text.index("sync_index_prices.py")
    research_at = text.index("generate_research.py")
    assert index_at < research_at < export_at
    index_step_at = text.rindex("- name: 同步沪深300 指数", 0, index_at)
    research_step_at = text.rindex("- name: 生成策略研究快照", 0, research_at)
    export_step_at = text.index("- name: 导出静态站 + 校验产物")
    # 指数同步容错
    assert "::warning::" in text[index_step_at:research_step_at]
    # 研究快照 fail-closed：step 不能吞异常，export 的 if 也要看它的 outcome
    assert "id: research" in text[research_step_at:export_step_at]
    assert "set -euo pipefail" in text[research_step_at:export_step_at]
    assert "::warning::" not in text[research_step_at:export_step_at]
    assert "steps.research.outcome == 'success'" in text[export_step_at:export_at]


def test_daily_audit_workflow_syncs_index_and_research_before_export():
    """daily-audit 也会 force-orphan 发布 ./site —— 不生成会删掉线上 /research。"""
    text = _workflow_text("daily-audit.yml")
    export_at = text.index("python3 export_json.py")
    index_at = text.index("sync_index_prices.py")
    research_at = text.index("generate_research.py")
    assert index_at < research_at < export_at
    # 两步的 if 必须与 export step 的门完全一致（recheck 干净才导出/发布）
    gate = "if: steps.recheck.outputs.recheck_rc == '0'"
    index_step_at = text.rindex("- name: 同步沪深300 指数", 0, index_at)
    research_step_at = text.rindex("- name: 生成策略研究快照", 0, research_at)
    export_step_at = text.index("- name: 导出修复后的数据")
    assert text[index_step_at:export_step_at].count(gate) == 2, (
        "daily-audit 的指数/研究两步必须和 export 用同一个 recheck_rc 条件"
    )
    assert gate in text[export_step_at:export_at]
    # 指数同步容错
    assert "::warning::" in text[index_step_at:research_step_at]
    # 研究快照 fail-closed：失败要让 export 被跳过（不能还是 always 绿着发布）
    assert "id: research" in text[research_step_at:export_step_at]
    assert "set -euo pipefail" in text[research_step_at:export_step_at]
    assert "::warning::" not in text[research_step_at:export_step_at]
    assert "steps.research.outcome == 'success'" in text[export_step_at:export_at]
    # 发布 step 也要显式依赖研究步骤成功
    deploy_step_at = text.index("- name: 部署 gh-pages")
    assert "steps.research.outcome == 'success'" in text[deploy_step_at:deploy_step_at + 400]


# ---------- 2026-12-24 五轴 code review 的 Required 回归锁 ----------


def test_missing_whole_day_of_holdout_fails_data_quality_and_warns(tmp_path, monkeypatch):
    """整天缺失的行情（日期不在 ctx.daily_coverage 字典里）也必须让 gate1 FAIL + warning。

    ⚠️ 旧实现只遍历 ctx.daily_coverage 的 key ⇒ 缺的那天不在字典里 ⇒ 看不见缺口。
    """
    import generate_research as gr
    days = gr._expected_holdout_days()
    assert len(days) >= 20, "需要真实交易日历（chinese_calendar）"
    missing = days[len(days) // 2]
    ctx = _mk_ctx([_mk_sample(days[0], 0.01)], days)
    ctx.daily_coverage = {d: 300 for d in days if d != missing}
    payload = _holdout_payload(tmp_path, monkeypatch, ctx)
    s = payload["strategies"][0]
    g1 = next(g for g in s["gates"] if g["id"] == "data_quality")
    assert g1["result"] == "FAIL"
    assert any(w["date"] == missing and "缺失" in w["issue"]
               for w in payload["data_warnings"])


def test_stock_excess_uses_same_holding_window():
    """_stock_excess 必须比「同持有期」指数收益 —— 用当日指数收益是原坑。"""
    import generate_research as gr
    s = _mk_sample("2026-09-08", 0.05, exit_date="2026-09-18")
    close = {"2026-09-08": 100.0, "2026-09-18": 110.0}   # 同持有期基准 = +10%
    # 5% < 10% ⇒ 不算赢。若错用当日指数（0%）会算成 1.0。
    assert gr._stock_excess([s], close) == 0.0


def test_generate_refuses_missing_db(tmp_path):
    """不存在的 --db 不能建空库后 rc=0（那样 a-finder.sh 的 fail-closed 被绕过）。"""
    import generate_research as gr
    missing = tmp_path / "nope.db"
    out = tmp_path / "research.json"
    rc = gr.generate(str(missing), str(out))
    assert rc != 0
    assert not missing.exists(), "不得凭空建一个空库"
    assert not out.exists()


def test_as_of_is_none_when_no_judged_holdout_samples(tmp_path, monkeypatch):
    """无已判定样本时 as_of 不能谎报 HOLDOUT_TO（旧 default 会写 2026-11-23）。"""
    cal = _cal30()
    ctx = _mk_ctx([_mk_sample("2025-12-01", 0.01)], cal)   # 只有 dev 期样本
    payload = _holdout_payload(tmp_path, monkeypatch, ctx)
    assert payload["as_of_date"] is None
