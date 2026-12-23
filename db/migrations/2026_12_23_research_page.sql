-- db/migrations/2026_12_23_research_page.sql
-- 策略研究页（第一期）所需的数据层。
--
-- ⚠️ 只用 ADD COLUMN / CREATE TABLE —— 不得用「修改列 / 删列 / 改列名」
-- 这类新语法（需 SQLite >= 3.53，CI runner 的老 SQLite 会崩，
-- 见 CLAUDE.md「坑：迁移用了新 SQLite 语法 ⇒ CI 冷启动直接崩」）。

-- 真实沪深300 指数收盘价。
-- 为什么必须有：ma_backtest.py 用「全部 aligned_stocks 等权均值」当基准，
-- 实测与真实指数**方向相反**（真实 -6.1% vs 等权 +20.4%）⇒
-- 所有「超额收益」结论都不可信。
CREATE TABLE IF NOT EXISTS index_prices (
    code       TEXT NOT NULL,      -- 'sh000300'
    date       TEXT NOT NULL,
    close      REAL NOT NULL,
    source     TEXT NOT NULL DEFAULT 'tencent_index',
    updated_at TEXT,
    PRIMARY KEY (code, date)
);

-- 规范策略主数据：状态 + 状态理由 + 可复核证据。
CREATE TABLE IF NOT EXISTS strategy_registry (
    strategy_id      TEXT PRIMARY KEY,
    display_name     TEXT NOT NULL,
    family           TEXT NOT NULL,
    version          TEXT NOT NULL DEFAULT '1.0.0',
    params_hash      TEXT,
    state            TEXT NOT NULL,
    state_reason     TEXT,
    state_evidence   TEXT,          -- JSON：必须含数字，禁止描述性字符串
    state_changed_at TEXT,
    first_seen       TEXT,
    last_seen        TEXT,
    updated_at       TEXT
);

-- 状态变更轨迹（上游文档 §9.3 衰减监控需要历史）。
CREATE TABLE IF NOT EXISTS strategy_state_transitions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id  TEXT NOT NULL,
    from_state   TEXT,
    to_state     TEXT NOT NULL,
    reason       TEXT,
    evidence     TEXT,              -- JSON
    evaluated_at TEXT NOT NULL,
    data_version TEXT
);

-- 每次评估事件的完整快照（上游文档 §12「相同版本 ⇒ 相同结果」的审计轨迹）。
CREATE TABLE IF NOT EXISTS research_snapshots (
    snapshot_id     TEXT PRIMARY KEY,   -- sha256(payload)[:16]
    as_of_date      TEXT NOT NULL,
    data_through    TEXT,
    dataset_version TEXT,
    code_version    TEXT,
    config_version  TEXT,
    benchmark_id    TEXT,
    payload         TEXT NOT NULL,      -- 完整 research.json
    created_at      TEXT NOT NULL
);

-- daily_picks 溯源列：从今天起有值，历史行留 NULL（不伪造）。
ALTER TABLE daily_picks ADD COLUMN dataset_version   TEXT;
ALTER TABLE daily_picks ADD COLUMN strategy_version  TEXT;
ALTER TABLE daily_picks ADD COLUMN parameters_hash   TEXT;
ALTER TABLE daily_picks ADD COLUMN universe_version  TEXT;
ALTER TABLE daily_picks ADD COLUMN benchmark_id      TEXT;
