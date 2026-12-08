import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db_repository import (fetch_pick_outcomes, open_db, outcomes_watermark,
                            upsert_pick_outcomes)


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
    """调用方漏传 exit_reason 时不应抛 ProgrammingError。

    ⚠️ 落库后该行的 `exit_reason` 为 None ⇒ **不算判定完** ⇒
    既不推进水位线，也不进 `judged_only`（2026-12-08 修正）。
    漏传 exit_reason 的调用方必须自己负责补上，否则样本会被静默丢掉。
    """
    conn = open_db(":memory:")
    try:
        base = dict(date="2026-01-02", source="replay", code="000002", strategy="A",
                    name="A", kind="", score=1.0, buy=10.0, stop=9.0, target=12.0,
                    exit_date="2026-01-03", exit_price=12.0, outcome_pct=0.2,
                    win=1, labeled_at="t")
        upsert_pick_outcomes(conn, [base])  # 无 exit_reason 键
        conn.commit()
        # 行确实落库了（不抛错）
        all_rows = fetch_pick_outcomes(conn, judged_only=False)
        assert len(all_rows) == 1
        assert all_rows[0]["exit_reason"] is None
        # 但不算判定完
        assert fetch_pick_outcomes(conn, judged_only=True) == []
        assert outcomes_watermark(conn, "replay") == ""
    finally:
        conn.close()


class TestUnjudgedRowsNeverReachKelly:
    """锁死 2026-12-08 发现的污染：win 有值但 exit_reason 为空的行
    曾经占了凯利样本的 70%（13,977 / 19,947）。

    事故链：
      1. 旧版标注代码写入的行没有 exit_reason 键（upsert 兜底补 None）；
      2. outcomes_watermark 只看 win IS NOT NULL ⇒ 这批行被当成「水位线」；
      3. 此后 evolve 的 INSERT OR REPLACE 只覆盖 date > 水位线
         ⇒ 这批脏行**永远不会被重跑**，永久留在库里；
      4. fetch_pick_outcomes(judged_only=True) 同样只看 win IS NOT NULL
         ⇒ 脏行全部进入凯利统计。

    ⇒ 修法：watermark 与 judged_only 都要求 exit_reason IS NOT NULL。
    """

    def _seed(self, conn, date, *, win, reason):
        row = dict(date=date, source="live", code="000001", strategy="A", name="A",
                   kind="", score=1.0, buy=10.0, stop=9.0, target=12.0,
                   exit_date=date, exit_price=12.0, outcome_pct=0.2,
                   win=win, labeled_at="t")
        if reason is not None:
            row["exit_reason"] = reason
        upsert_pick_outcomes(conn, [row])
        conn.commit()

    def test_partial_row_excluded_from_judged_only(self):
        conn = open_db(":memory:")
        try:
            self._seed(conn, "2026-03-02", win=1, reason=None)
            assert fetch_pick_outcomes(conn, judged_only=True) == []
            assert len(fetch_pick_outcomes(conn, judged_only=False)) == 1
        finally:
            conn.close()

    def test_partial_row_does_not_advance_watermark(self):
        """水位线必须让「未判定完」的行被重跑，否则脏数据永不自愈。"""
        conn = open_db(":memory:")
        try:
            self._seed(conn, "2026-03-03", win=1, reason=None)
            assert outcomes_watermark(conn, "live") == ""
            self._seed(conn, "2026-03-02", win=1, reason="target")
            assert outcomes_watermark(conn, "live") == "2026-03-02"
        finally:
            conn.close()

    def test_watermark_skips_later_partial_row(self):
        """即使日期更晚，缺 exit_reason 的行也不该把水位线推后。"""
        conn = open_db(":memory:")
        try:
            self._seed(conn, "2026-03-02", win=1, reason="target")
            self._seed(conn, "2026-03-05", win=1, reason=None)
            assert outcomes_watermark(conn, "live") == "2026-03-02"
        finally:
            conn.close()

    def test_kelly_sees_only_fully_judged_rows(self):
        """凯利统计的样本数必须等于「有出场依据」的行数。"""
        conn = open_db(":memory:")
        try:
            self._seed(conn, "2026-03-02", win=1, reason="target")
            self._seed(conn, "2026-03-03", win=0, reason=None)
            rows = fetch_pick_outcomes(conn, judged_only=True)
            assert len(rows) == 1
            assert rows[0]["date"] == "2026-03-02"
        finally:
            conn.close()
