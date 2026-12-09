-- db/migrations/2026_12_10_market_regime_daily.sql
-- 市场状态日表（第二期：策略 x 市场状态 分层统计专用）。
--
-- 为什么需要：分层统计要按「某条样本发生在哪个市场状态」分组，
-- 而 pick_outcomes **没有 regime 列**（实测 21 张表全部确认）。
-- 每次分层统计现算 regime 都要「530 天 x 300 只」地重扫行情，太慢；
-- 落成一张日表后，分层统计只要 JOIN 一下。
--
-- ⚠️ **这张表的口径与选股用的 regime 完全不同**，别混：
--   - 选股口径：pick_history._detect_market_regime(stocks)
--     传的是**某一天的横截面**（每只股票最后价）=> 算的是横截面离散度，
--     与时间趋势无关 => 实测 530 天里 bull 只有 6 天、bear 232 天。
--   - 本表口径：真实沪深300 **指数时间序列** => 实测 bull 201 / sideways 256 / bear 53。
-- 两者不能互相替代。**本表只允许被分层统计消费**
-- （规格 2026-12-09-strategy-regime-stratified-stats-design.md §8.5 方案 A）。
--
-- source 列记录数据来源（当前只有 'tencent_index'）。
-- 换源时能发现**历史层变了** —— 这是必要的：口径变了但静默沿用旧层，
-- 分层结论会悄悄漂移。
--
-- confidence 是 detect_regime 的 |加权得分|（0~1），
-- 用来在展示层说明「这个状态判断有多确信」。
--
-- 注：本表由迁移建立，不在 db_schema.py 里；迁移按文件名字典序执行，
-- 全新库同样正确。CREATE TABLE IF NOT EXISTS 本身幂等，可安全重跑。
CREATE TABLE IF NOT EXISTS market_regime_daily (
    date        TEXT PRIMARY KEY,
    regime      TEXT NOT NULL,
    confidence  REAL NOT NULL DEFAULT 0,
    source      TEXT NOT NULL DEFAULT 'tencent_index',
    updated_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_market_regime_daily_regime
    ON market_regime_daily(regime);
