import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db_repository import open_db, upsert_pick_outcomes
from export_json import _export_stats


def _row(strategy, outcome_pct, date="2026-01-02", code="000001"):
    return dict(date=date, source="replay", code=code, strategy=strategy,
                name=strategy, kind="", score=1.0, buy=10.0, stop=9.0, target=12.0,
                exit_date=date, exit_price=10.0 * (1 + outcome_pct),
                outcome_pct=outcome_pct, win=1 if outcome_pct > 0 else 0,
                exit_reason="target" if outcome_pct > 0 else "stop",
                labeled_at="t")


def test_stats_json_contains_kelly_fields(tmp_path):
    conn = open_db(":memory:")
    try:
        rows = [_row("A", 0.20, code="c%d" % i) for i in range(6)]
        rows += [_row("A", -0.10, code="d%d" % i) for i in range(4)]
        upsert_pick_outcomes(conn, rows)
        conn.commit()
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        _export_stats(conn, data_dir)
        payload = json.loads((data_dir / "stats.json").read_text(encoding="utf-8"))
    finally:
        conn.close()

    assert "kelly_meta" in payload
    meta = payload["kelly_meta"]
    assert meta["min_samples"] == 150
    assert meta["conservative"] is False
    assert meta["sample_total"] == 10
    assert "note" in meta

    strat = next(s for s in payload["strategies"] if s["strategy"] == "A")
    k = strat["kelly"]
    assert abs(k["p"] - 0.6) < 1e-6
    assert abs(k["b"] - 20.0) < 1e-6      # 百分比单位，与 expectancy 一致
    assert abs(k["l"] - 10.0) < 1e-6
    # E = 0.6*0.20 - 0.4*0.10 = 0.08 -> f* = 0.08/(0.20*0.10) = 4.0
    assert abs(k["f_star"] - 4.0) < 1e-4
    assert k["enough_samples"] is False   # n=10 < 150
    assert "stable" in k
    assert "implied_stop" in k


def test_implied_stop_is_none_for_negative_expectancy(tmp_path):
    """负期望策略的 implied_stop 必须是 None（规格 §4.2 / §6）。"""
    conn = open_db(":memory:")
    try:
        rows = [_row("NEG", 0.02, code="n%d" % i) for i in range(3)]
        rows += [_row("NEG", -0.10, code="m%d" % i) for i in range(7)]
        upsert_pick_outcomes(conn, rows)
        conn.commit()
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        _export_stats(conn, data_dir)
        payload = json.loads((data_dir / "stats.json").read_text(encoding="utf-8"))
    finally:
        conn.close()
    strat = next(s for s in payload["strategies"] if s["strategy"] == "NEG")
    assert strat["kelly"]["implied_stop"] is None


def test_stats_json_without_samples_still_written(tmp_path):
    """空库也要产出 stats.json（不能崩）。"""
    conn = open_db(":memory:")
    try:
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        _export_stats(conn, data_dir)
        payload = json.loads((data_dir / "stats.json").read_text(encoding="utf-8"))
    finally:
        conn.close()
    assert payload["strategies"] == []
    assert payload["kelly_meta"]["sample_total"] == 0


def test_monthly_stats_unchanged(tmp_path):
    """凯利改动不得影响已有 monthly 结构。"""
    conn = open_db(":memory:")
    try:
        rows = [_row("A", 0.10, date="2026-01-05", code="a"),
                _row("A", -0.05, date="2026-02-05", code="b")]
        upsert_pick_outcomes(conn, rows)
        conn.commit()
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        _export_stats(conn, data_dir)
        payload = json.loads((data_dir / "stats.json").read_text(encoding="utf-8"))
    finally:
        conn.close()
    months = [m["month"] for m in payload["monthly"]]
    assert months == ["2026-01", "2026-02"]
    assert payload["monthly"][0]["n"] == 1
