"""凯利功能的端到端验收：库样本 -> kelly_params -> stats.json。"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db_repository import open_db, upsert_pick_outcomes
from export_json import _export_stats
from kelly import KellyConfig, kelly_params


def _row(strategy, outcome_pct, date="2026-01-02", code="000001"):
    return dict(date=date, source="replay", code=code, strategy=strategy,
                name=strategy, kind="", score=1.0, buy=10.0, stop=9.0, target=12.0,
                exit_date=date, exit_price=10.0 * (1 + outcome_pct),
                outcome_pct=outcome_pct, win=1 if outcome_pct > 0 else 0,
                exit_reason="target" if outcome_pct > 0 else "stop", labeled_at="t")


def test_end_to_end_pbl_matches_hand_calculation(tmp_path):
    """库里样本 -> kelly_params -> stats.json，p/b/l 与手算一致。"""
    conn = open_db(":memory:")
    try:
        rows = [_row("A", 0.20, code="c%d" % i) for i in range(6)]
        rows += [_row("A", -0.10, code="d%d" % i) for i in range(4)]
        upsert_pick_outcomes(conn, rows)
        conn.commit()

        kp = kelly_params(rows, KellyConfig())
        assert abs(kp["A"].p - 0.6) < 1e-9
        assert abs(kp["A"].b - 0.20) < 1e-9
        assert abs(kp["A"].l - 0.10) < 1e-9

        data_dir = tmp_path / "data"
        data_dir.mkdir()
        _export_stats(conn, data_dir)
        payload = json.loads((data_dir / "stats.json").read_text(encoding="utf-8"))
    finally:
        conn.close()

    strat = next(s for s in payload["strategies"] if s["strategy"] == "A")
    assert abs(strat["kelly"]["p"] - 0.6) < 1e-6
    assert abs(strat["kelly"]["b"] - 20.0) < 1e-6
    assert abs(strat["kelly"]["l"] - 10.0) < 1e-6
    assert payload["kelly_meta"]["sample_total"] == 10


def test_kelly_features_degrade_gracefully_on_empty_db(tmp_path):
    """空库 / 无样本时不能崩，产出可用的空结构。"""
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
    assert kelly_params([], KellyConfig()) == {}


def test_time_exits_are_included_in_real_pipeline(tmp_path):
    """端到端确认：time 出场计入统计（这是全套设计的口径基石）。"""
    conn = open_db(":memory:")
    try:
        rows = [dict(date="2026-01-%02d" % (i + 1), source="replay", code="t%d" % i,
                     strategy="T", name="T", kind="", score=1.0, buy=10.0,
                     stop=9.0, target=12.0, exit_date="2026-02-01",
                     exit_price=10.1, outcome_pct=0.01, win=1,
                     exit_reason="time", labeled_at="t")
                for i in range(5)]
        upsert_pick_outcomes(conn, rows)
        conn.commit()
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        _export_stats(conn, data_dir)
        payload = json.loads((data_dir / "stats.json").read_text(encoding="utf-8"))
    finally:
        conn.close()

    strat = next(s for s in payload["strategies"] if s["strategy"] == "T")
    assert strat["n"] == 5, "time 出场被丢弃了（口径回归）"
    assert payload["kelly_meta"]["sample_total"] == 5
