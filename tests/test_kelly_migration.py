import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db_repository import fetch_pick_outcomes, open_db, upsert_pick_outcomes


def test_pick_outcomes_has_exit_reason_column():
    conn = open_db(":memory:")
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(pick_outcomes)")}
        assert "exit_reason" in cols, "pick_outcomes 缺少 exit_reason 列"
    finally:
        conn.close()


def test_exit_reason_is_nullable_for_legacy_rows():
    """不给 exit_reason 的历史行仍可写入（列可空）。"""
    conn = open_db(":memory:")
    try:
        conn.execute(
            "INSERT INTO pick_outcomes (date, source, code, strategy, name, kind,"
            " score, buy, stop, target, exit_date, exit_price, outcome_pct,"
            " win, labeled_at) VALUES ('2026-01-02','replay','000001','A','A',"
            " '',1.0,10.0,9.0,12.0,'2026-01-03',12.0,0.2,1,'t')"
        )
        conn.commit()
        row = conn.execute(
            "SELECT exit_reason FROM pick_outcomes WHERE code='000001'"
        ).fetchone()
        assert row is not None
        assert row[0] is None, "历史行应能写入（exit_reason 为 NULL）"
    finally:
        conn.close()


def test_upsert_roundtrips_exit_reason():
    conn = open_db(":memory:")
    try:
        base = dict(date="2026-01-02", source="replay", code="000001", strategy="A",
                    name="A", kind="", score=1.0, buy=10.0, stop=9.0, target=12.0,
                    exit_date="2026-01-03", exit_price=9.0, outcome_pct=-0.1,
                    win=0, labeled_at="t")
        upsert_pick_outcomes(conn, [{**base, "exit_reason": "stop"}])
        conn.commit()
        rows = fetch_pick_outcomes(conn, judged_only=True)
        assert len(rows) == 1
        assert rows[0]["exit_reason"] == "stop"
    finally:
        conn.close()


def test_upsert_tolerates_rows_without_exit_reason_key():
    """调用方漏传 exit_reason 时不应抛 ProgrammingError。"""
    conn = open_db(":memory:")
    try:
        base = dict(date="2026-01-02", source="replay", code="000002", strategy="A",
                    name="A", kind="", score=1.0, buy=10.0, stop=9.0, target=12.0,
                    exit_date="2026-01-03", exit_price=12.0, outcome_pct=0.2,
                    win=1, labeled_at="t")
        upsert_pick_outcomes(conn, [base])  # 无 exit_reason 键
        conn.commit()
        rows = fetch_pick_outcomes(conn, judged_only=True)
        assert rows[0]["exit_reason"] is None
    finally:
        conn.close()
