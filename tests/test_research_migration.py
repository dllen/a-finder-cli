# tests/test_research_migration.py
"""迁移文件必须建出研究页要用的全部表与列。"""
import sqlite3
from pathlib import Path

import pytest

from db_repository import open_db

ROOT = Path(__file__).resolve().parent.parent
MIGRATION = ROOT / "db" / "migrations" / "2026_12_23_research_page.sql"


def _fresh_db(tmp_path):
    db = tmp_path / "t.db"
    conn = open_db(str(db))
    conn.close()
    return db


def test_migration_file_exists():
    assert MIGRATION.exists(), "缺 2026_12_23_research_page.sql"


def test_index_prices_table_created(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    cols = {r[1] for r in conn.execute("PRAGMA table_info(index_prices)")}
    assert {"code", "date", "close", "source"} <= cols
    conn.close()


def test_strategy_registry_tables_created(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    names = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"strategy_registry", "strategy_state_transitions",
            "research_snapshots"} <= names
    conn.close()


def test_daily_picks_has_provenance_columns(tmp_path):
    conn = open_db(str(tmp_path / "t.db"))
    cols = {r[1] for r in conn.execute("PRAGMA table_info(daily_picks)")}
    assert {"dataset_version", "strategy_version", "parameters_hash",
            "universe_version", "benchmark_id"} <= cols
    conn.close()


def test_migration_is_rerunnable(tmp_path):
    """迁移必须可重跑（ADD COLUMN 的 duplicate column 已被 db_repository 兜住）。"""
    db = tmp_path / "t.db"
    open_db(str(db)).close()
    conn = open_db(str(db))          # 第二次 open：迁移不该炸
    cols = {r[1] for r in conn.execute("PRAGMA table_info(daily_picks)")}
    assert "dataset_version" in cols
    conn.close()


def test_migration_avoids_new_sqlite_syntax():
    """SQLite >= 3.53 才有的语法会让 CI 冷启动崩 —— 必须挡住。"""
    sql = MIGRATION.read_text(encoding="utf-8").upper()
    for banned in ("ALTER COLUMN", "DROP COLUMN", "RENAME COLUMN"):
        assert banned not in sql, f"迁移用了 {banned}，旧 SQLite 会崩"
