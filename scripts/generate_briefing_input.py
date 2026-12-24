#!/usr/bin/env python3
"""从 daily_picks / cb_picks 提取每日简报的结构化摘要。

产出 data/briefing-input.json，供 DSH 插件投递给 agent 生成 LLM 叙事，
也供前端在无 LLM 时渲染纯数据兜底版。

⚠️ 股票与可转债的**买卖建议**是确定性硬数据，直接从 SQLite 读
（daily_picks / cb_picks），带完整价位（买入/止损/目标），不是 LLM 生成。
LLM 只负责「解读」，买卖建议永远来自数据层。

⚠️ 2026-12-06：**ETF 资金看板已下线**，本脚本不再依赖 data/etf/islands.json。
原先由外部 ETF 看板快照派生的三块内容（盘中资金流 intraday / 板块净流入 sectors /
放量事件 recent_events）一并移除，只保留**空结构**以便前端与插件 schema 保持兼容：
  - intraday: None            （前端 briefing.js 会因此不渲染时间轴区块）
  - sectors: {top_inflow: [], top_outflow: []}
  - recent_events: []
别为了「填满这三块」再去接外部看板 —— 那等于把 ETF 模块悄悄装回来。

用法：
    python3 scripts/generate_briefing_input.py [--db hs300.db] [--out data]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
from datetime import date as _date
from pathlib import Path

# ⚠️ 脚本方式运行（python3 scripts/xxx.py）时 sys.path[0] 是 scripts/，
# 仓库根不在导入路径上 ⇒ 下面 import kelly 会 ModuleNotFoundError。
# CI 正是这么调用的（CLAUDE.md「坑 D」）。本机 .venv 是 uv 建的、会把项目根
# 塞进 sys.path，所以 pytest 全绿也测不出来 —— 必须显式兜底。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import kelly  # noqa: E402  （必须在 sys.path 兜底之后）
from db_repository import fetch_pick_outcomes  # noqa: E402

#: 股票建议取「买入信号」榜前 N 只；转债建议取前 N 只。
STOCK_TOP_N = 8
CB_TOP_N = 6


#: 买入信号榜的 kind（简报只看这一个分栏）。
PICK_KIND = "买入信号"

#: 策略历史胜率的最小样本数，不足则 hist_win_rate 置 None（**不是 0**）。
HIST_MIN_SAMPLES = 30

#: 历史跟踪的窗口（交易日）。
TRACK_WINDOW = 30

#: 涨跌分档的边界（百分比）。渲染层按这个顺序画分布条。
BUCKET_EDGES = (
    (">=+3%", 3.0, float("inf")),
    ("+1~+3%", 1.0, 3.0),
    ("0~+1%", 0.005, 1.0),
    ("-1~0%", -1.0, 0.005),
    ("-3~-1%", -3.0, -1.0),
    ("<=-3%", float("-inf"), -3.0),
)

#: 量能分位的回看窗口（交易日）。不含当日。
VOLUME_WINDOW = 20

#: |pct_change| 小于这个值算「平」。
FLAT_EPS = 0.005


def extract_market_overview(conn: sqlite3.Connection, date: str) -> dict:
    """市场宽度统计（§3.1 market_overview）。

    「平」的判定用 |pct_change| <= FLAT_EPS（0.005%），与分档边界一致 ——
    否则同一只票会既不进「涨」也不进「跌」档。
    """
    rows = []
    try:
        rows = [r[0] for r in conn.execute(
            "SELECT pct_change FROM daily_prices "
            "WHERE trade_date=? AND pct_change IS NOT NULL", (date,))]
    except sqlite3.Error:
        rows = []

    if not rows:
        return {}

    advancing = sum(1 for p in rows if p > FLAT_EPS)
    declining = sum(1 for p in rows if p < -FLAT_EPS)
    unchanged = len(rows) - advancing - declining

    distribution = []
    for label, lo, hi in BUCKET_EDGES:
        n = sum(1 for p in rows if lo <= p < hi)
        distribution.append({"label": label, "count": n})

    # 量能：当日总成交额 vs 前 VOLUME_WINDOW 个交易日均额（不含当日）
    turnover = None
    try:
        r = conn.execute(
            "SELECT SUM(amount) FROM daily_prices WHERE trade_date=?", (date,)).fetchone()
        turnover = r[0] if r and r[0] else None
    except sqlite3.Error:
        turnover = None

    ratio = None
    if turnover is not None:
        prev_dates = _recent_trade_dates(conn, date, VOLUME_WINDOW, exclude_current=True)
        if prev_dates:
            marks = ",".join("?" * len(prev_dates))
            try:
                r = conn.execute(
                    f"SELECT SUM(amount) FROM daily_prices WHERE trade_date IN ({marks})",
                    prev_dates).fetchone()
                total = r[0] if r and r[0] else 0.0
                if total > 0:
                    ratio = round(turnover / (total / len(prev_dates)), 4)
            except sqlite3.Error:
                ratio = None

    return {
        "trade_date": date,
        "advancing": advancing,
        "declining": declining,
        "unchanged": unchanged,
        "avg_pct": round(sum(rows) / len(rows), 4),
        "median_pct": round(statistics.median(rows), 4),
        "up_3pct": sum(1 for p in rows if p >= 3.0),
        "down_3pct": sum(1 for p in rows if p <= -3.0),
        "distribution": distribution,
        "volume_ratio_20d": ratio,
        "turnover_yi": round(turnover, 2) if turnover is not None else None,
    }


def extract_picks_insight(conn: sqlite3.Connection, date: str,
                        market_avg_pct: float | None = None) -> dict:
    """选股榜相对大盘的表现（§3.1 picks_insight）。

    ⚠️ **停牌股必须排除**（spec §3.2 ①）：停牌/退市的票没有当日涨跌，
    若把它们算进均值与比例，指标会虚高（12-04 有 3 只，其中 rank=1）。
    它们计入 total 与 unpriced，但不计入 priced / beat_market / 均值。
    """
    try:
        rows = conn.execute(
            "SELECT p.code, p.name, p.strategy, p.score, p.buy, d.pct_change "
            "FROM daily_picks p "
            "LEFT JOIN daily_prices d "
            "  ON d.code = p.code AND d.trade_date = p.date "
            "WHERE p.date = ? AND p.kind = ? ORDER BY p.rank",
            (date, PICK_KIND)).fetchall()
    except sqlite3.Error:
        return {}

    if not rows:
        return {}

    total = len(rows)
    priced_rows = [r for r in rows if r[5] is not None]
    unpriced = total - len(priced_rows)

    # 大盘均幅：没传就自己算（同一口径：全市场等权）
    if market_avg_pct is None:
        try:
            row = conn.execute(
                "SELECT AVG(pct_change) FROM daily_prices "
                "WHERE trade_date = ? AND pct_change IS NOT NULL",
                (date,)).fetchone()
            market_avg_pct = row[0] if row and row[0] is not None else None
        except sqlite3.Error:
            market_avg_pct = None

    pcts = [r[5] for r in priced_rows]
    beat = ([r for r in priced_rows if market_avg_pct is not None
             and r[5] > market_avg_pct]) if market_avg_pct is not None else []
    positive = [r for r in priced_rows if r[5] > 0]

    avg_day = round(sum(pcts) / len(pcts), 4) if pcts else None
    vs_market = (round(avg_day - market_avg_pct, 4)
                 if avg_day is not None and market_avg_pct is not None else None)

    # 亮点候选：按当日涨幅降序，最多 6 只
    ordered = sorted(priced_rows, key=lambda r: -r[5])
    top_picks = []
    for r in ordered[:6]:
        top_picks.append({
            "code": r[0], "name": r[1] or "", "strategy": r[2] or "",
            "score": round(r[3], 1) if r[3] is not None else None,
            "buy": r[4], "day_pct": round(r[5], 2),
            "beat_market": bool(market_avg_pct is not None and r[5] > market_avg_pct),
            "stale": False,
        })
    # 停牌票也放进 top_picks（标 stale），让 LLM 能说「它停牌了」而不是无视它
    stale_rows = [r for r in rows if r[5] is None]
    for r in stale_rows[:3]:
        top_picks.append({
            "code": r[0], "name": r[1] or "", "strategy": r[2] or "",
            "score": round(r[3], 1) if r[3] is not None else None,
            "buy": r[4], "day_pct": None,
            "beat_market": False, "stale": True,
        })

    return {
        "total": total,
        "priced": len(priced_rows),
        "unpriced": unpriced,
        "beat_market": len(beat),
        "beat_market_pct": round(100.0 * len(beat) / len(priced_rows), 1) if priced_rows else None,
        "positive_pct": round(100.0 * len(positive) / len(priced_rows), 1) if priced_rows else None,
        "avg_day_pct": avg_day,
        "avg_day_pct_vs_market": vs_market,
        "top_picks": top_picks,
        "strategy_mix": _strategy_mix(conn, rows, date),
    }


def _kelly_params_safe(conn: sqlite3.Connection, as_of: str | None = None) -> dict:
    """凯利参数（策略名 → KellyParams）；任何异常都降级为空 dict。

    简报是**降级型产物**：凯利算不出来时宁可少一块信息，也不能让整份简报生成失败。

    ⚠️ `as_of` 必须传请求日期 —— 只是「历史回填」时也不例外。
    不按日期截断的话，11-24 的页面会显示 12-24 才有的全量证据（实测 hist_n 相同）。
    """
    try:
        rows = fetch_pick_outcomes(conn, judged_only=True)
        if as_of:
            rows = [r for r in rows if str(r.get("date") or "") <= as_of]
        return kelly.kelly_params(rows, kelly.KellyConfig())
    except Exception:
        return {}


def _strategy_mix(conn: sqlite3.Connection, rows: list,
                  as_of: str | None = None) -> list:
    """今日各策略的入选只数 + 该策略的历史证据（凯利口径）。

    ⚠️ 历史统计**以 kelly.kelly_params() 为唯一来源** —— 不要在这里另写 SQL 算胜率。
    实测两者等价（hist_n == kelly.n 17/17 一致、hist_win_rate == round(p*100, 1)），
    重复实现只会让两处数字悄悄漂移。

    两个门槛**故意分开**，不能合并：
      - HIST_MIN_SAMPLES(30)   → hist_win_rate 是否为 None
      - KELLY_MIN_SAMPLES(150) → enough_samples
    「胜率能给但期望不可信」是常见状态（实测 RSI超卖 n=83 就是这样）。

    ⚠️ **不放 f_star / f_star_adj**：当前 b/l 只有 2.5%-10.5%，凯利给的理论仓位会到
    1756%（RSI超卖），放进 payload 一定会被 LLM 复述、被读者误读成「满仓」。
    见 docs/superpowers/specs/2026-12-07-briefing-kelly-evidence-design.md §4.1。
    """
    counts = {}
    for r in rows:
        st = r[2] or "未知"
        item = counts.setdefault(st, {"strategy": st, "count": 0,
                                      "score_sum": 0.0, "score_n": 0})
        item["count"] += 1
        if r[3] is not None:
            item["score_sum"] += r[3]
            item["score_n"] += 1

    kelly_by_strategy = _kelly_params_safe(conn, as_of)

    out = []
    for st, item in counts.items():
        kp = kelly_by_strategy.get(st)
        out.append({
            "strategy": st,
            "count": item["count"],
            "avg_score": (round(item["score_sum"] / item["score_n"], 1)
                          if item["score_n"] else None),
            "hist_n": kp.n if kp else 0,
            "hist_win_rate": (round(kp.p * 100, 1)
                              if kp and kp.n >= HIST_MIN_SAMPLES else None),
            "expectancy_pct": round(kp.expectancy * 100, 2) if kp else None,
            "stable": bool(kp.stable) if kp else False,
            "enough_samples": bool(kp.enough_samples) if kp else False,
            "implied_stop_pct": (round(kp.implied_stop * 100, 2)
                                 if kp and kp.implied_stop is not None else None),
        })
    out.sort(key=lambda x: -x["count"])
    return out

def extract_market_regime(conn: sqlite3.Connection, date: str) -> dict:
    """当前市场状态 + 各策略在不同状态下的表现（第二期分层统计）。

    数据源：`market_regime_daily` 表（真实沪深300 指数口径，
    见 scripts/sync_market_regime.py）。

    ⚠️ **与选股用的旧口径不同** —— 2026-12-10 起选股也改用这个口径了，
    所以两者现在一致。但历史样本是按旧口径标注的，
    分层统计里的「历史表现」反映的是**样本标注时**的市场状态。

    降级：表不可用 / 该日没有状态 ⇒ 返回空 dict，
    前端整块不渲染（沿用「不占版面」原则）。
    """
    try:
        row = conn.execute(
            "SELECT regime, confidence, source FROM market_regime_daily "
            "WHERE date = ?", (date,)).fetchone()
    except sqlite3.Error:
        return {}
    if not row:
        return {}

    regime, confidence, source = row[0], row[1], row[2]

    # 各策略在不同状态下的表现（用分层统计口径）
    layers = _stratified_layers_safe(conn, as_of=date)

    return {
        "date": date,
        "regime": regime,
        "confidence": round(float(confidence or 0.0), 3),
        "source": source,
        # 各状态下的策略表现：{regime: [strategy 层]}
        "layers": layers,
    }


def _stratified_layers_safe(conn: sqlite3.Connection,
                            as_of: str | None = None) -> dict:
    """策略 x 市场状态 的分层表现（按状态分组）。

    ⚠️ 任何异常都降级为空 dict —— 简报是降级型产物，
    不能因为分层统计失败而整块简报出不来。
    """
    try:
        from kelly import KellyConfig, kelly_params
        from stratified_kelly import (fill_strategy_totals, layer_summary,
                                      stratified_params)

        from db_repository import fetch_market_regime, fetch_pick_outcomes

        rows = fetch_pick_outcomes(conn, judged_only=True)
        if as_of:
            rows = [r for r in rows if str(r.get("date") or "") <= as_of]
            regime_by_date = fetch_market_regime(conn, end=as_of)
        else:
            regime_by_date = fetch_market_regime(conn)
        if not rows or not regime_by_date:
            return {}
        cfg = KellyConfig()
        strategy_level = kelly_params(rows, cfg)
        strat = fill_strategy_totals(
            stratified_params(rows, regime_by_date, cfg), strategy_level)
        if not strat:
            return {}

        by_regime = {}
        for layer in strat.values():
            by_regime.setdefault(layer.regime, []).append({
                "strategy": layer.strategy,
                "n": layer.n,
                "expectancy_pct": round(layer.expectancy * 100, 2),
                "implied_stop_pct": (round(layer.implied_stop * 100, 2)
                                     if layer.implied_stop is not None else None),
                "usable": bool(layer.enough_samples),
            })
        for items in by_regime.values():
            items.sort(key=lambda x: (-x["n"]))
        return by_regime
    except Exception:
        return {}


def extract_track_record(conn: sqlite3.Connection, current_date: str,
                        window_trades: int = TRACK_WINDOW) -> dict:
    """近 window_trades 个交易日的已判定样本表现（§3.1 track_record）。

    ⚠️ **命中率按 outcome_pct 符号算，不按 exit_reason 分类**（spec §3.2 ⑤）：
    time（10 日到期）出场占样本 62%，且是赢家的聚集地 —— 按 exit_reason 分类
    会得出完全不同的结论。

    窗口按**交易日**（用 daily_picks 的日期序列），避开节假日与长假。
    """
    try:
        dates = [r[0] for r in conn.execute(
            "SELECT DISTINCT date FROM daily_picks "
            "WHERE date <= ? ORDER BY date DESC LIMIT ?",
            (current_date, window_trades)).fetchall()]
    except sqlite3.Error:
        return {}

    if not dates:
        return {}

    marks = ",".join("?" * len(dates))
    try:
        rows = conn.execute(
            f"SELECT outcome_pct FROM pick_outcomes "
            f"WHERE outcome_pct IS NOT NULL AND date IN ({marks})",
            dates).fetchall()
    except sqlite3.Error:
        return {}

    pcts = [r[0] for r in rows]
    if not pcts:
        return {"window_trades": window_trades, "samples": 0,
                "hit_rate": None, "avg_pct": None,
                "best": None, "worst": None,
                "note": f"近 {window_trades} 个交易日已判定样本"}

    wins = [p for p in pcts if p > 0]
    best = max(pcts)
    worst = min(pcts)
    return {
        "window_trades": window_trades,
        "samples": len(pcts),
        "hit_rate": round(100.0 * len(wins) / len(pcts), 1),
        "avg_pct": round(sum(pcts) / len(pcts), 4),
        "best": round(best, 2),
        "worst": round(worst, 2),
        "note": f"近 {window_trades} 个交易日已判定样本",
    }

def _recent_trade_dates(conn: sqlite3.Connection, before_date: str,
                             limit: int, exclude_current: bool = False) -> list:
    """before_date 之前最近的 limit 个交易日（升序）。

    exclude_current=True 时不含 before_date 当天 —— 量能分位必须排除当日，
    否则「当日成交额 / 含当日的均额」恒小于 1，没有意义。
    """
    try:
        if exclude_current:
            rows = conn.execute(
                "SELECT DISTINCT trade_date FROM daily_prices "
                "WHERE trade_date < ? ORDER BY trade_date DESC LIMIT ?",
                (before_date, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT DISTINCT trade_date FROM daily_prices "
                "WHERE trade_date <= ? ORDER BY trade_date DESC LIMIT ?",
                (before_date, limit)).fetchall()
    except sqlite3.Error:
        return []
    return sorted(r[0] for r in rows)


def _rr(buy: float, stop: float, target: float) -> float:
    """盈亏比 = (目标 - 买入) / (买入 - 止损)。"""
    try:
        denom = buy - stop
        if abs(denom) < 1e-9:
            return 0.0
        return round((target - buy) / denom, 2)
    except (TypeError, ZeroDivisionError):
        return 0.0


def extract_stock_advice(conn: sqlite3.Connection, date: str) -> dict:
    """从 daily_picks 读「买入信号」榜，带完整买卖价位。

    返回 {buy: [...], count_by_group: {...}}。
    """
    try:
        rows = conn.execute(
            "SELECT code, name, kind, strategy, buy, stop, target, score "
            "FROM daily_picks WHERE date=? AND kind='买入信号' ORDER BY rank LIMIT ?",
            (date, STOCK_TOP_N),
        ).fetchall()
    except sqlite3.Error:
        rows = []

    buy = []
    for r in rows:
        code, name, kind, strategy, buy_px, stop_px, target_px, score = r
        try:
            buy_f, stop_f, target_f = float(buy_px), float(stop_px), float(target_px)
            upside = round((target_f / buy_f - 1) * 100, 1) if buy_f else 0.0
            risk = round((stop_f / buy_f - 1) * 100, 1) if buy_f else 0.0
        except (TypeError, ValueError):
            buy_f, stop_f, target_f, upside, risk = 0.0, 0.0, 0.0, 0.0, 0.0
        buy.append({
            "code": code,
            "name": name,
            "strategy": strategy,
            "buy": buy_px,
            "stop": stop_px,
            "target": target_px,
            "score": score,
            "rr": _rr(buy_f, stop_f, target_f),
            "upside_pct": upside,
            "risk_pct": risk,
        })

    counts = {}
    try:
        for r in conn.execute(
            "SELECT kind, COUNT(*) FROM daily_picks WHERE date=? GROUP BY kind", (date,)
        ):
            counts[r[0]] = r[1]
    except sqlite3.Error:
        pass

    return {"buy": buy, "count_by_group": counts}


def extract_cb_advice(conn: sqlite3.Connection, date: str) -> dict:
    """从 cb_picks 读可转债建议，带现价/止损/止盈/理由/风险提示。"""
    try:
        rows = conn.execute(
            "SELECT code, name, price, stop_price, tp_price, total_score, reason, risk_note "
            "FROM cb_picks WHERE trade_date=? ORDER BY rank LIMIT ?",
            (date, CB_TOP_N),
        ).fetchall()
    except sqlite3.Error:
        rows = []

    buy = []
    for r in rows:
        code, name, price, stop_px, tp_px, score, reason, risk_note = r
        buy.append({
            "code": code,
            "name": name,
            "price": price,
            "stop": stop_px,
            "target": tp_px,
            "score": score,
            "reason": reason or "",
            "risk_note": risk_note or "",
        })

    return {"buy": buy, "alerts": []}


def _read_cb_alerts(site_data: Path) -> list:
    """退出预警（卖出建议）来自 cb-pipeline 实时算的 cb-alerts.json，不是 DB 表。"""
    path = site_data / "cb-alerts.json"
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data.get("alerts") or []
    except (json.JSONDecodeError, OSError):
        return []


def build_briefing_input(site_data: Path | None = None,
                        db_path: str | None = None,
                        date: str | None = None) -> dict:
    """提取简报所需的结构化数据（**不依赖任何外部看板**）。

    日期以我们自己的 DB 为准（MAX(daily_prices.trade_date)）——
    ETF 下线前是「DB 日期优先、ETF 快照日期兜底」，现在只剩 DB 一个来源。
    """
    db_date = date or ""
    latest_date = ""
    if db_path:
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            row = conn.execute("SELECT MAX(trade_date) FROM daily_prices").fetchone()
            conn.close()
            if row and row[0]:
                latest_date = row[0]
        except Exception:
            pass
    if not db_date:
        db_date = latest_date

    date = db_date
    is_trading_day = bool(date)

    stock_advice = {"buy": [], "count_by_group": {}}
    cb_advice = {"buy": [], "alerts": []}
    # 新增三块（§3.1）：市场宽度 / 选股相对表现 / 历史跟踪。
    # 任一块取数失败都降级为空结构，**绝不抛异常** —— 简报是降级型产物。
    market_overview = {}
    picks_insight = {}
    track_record = {}
    market_regime = {}
    if db_path:
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            if date:
                has_row = conn.execute(
                    "SELECT 1 FROM daily_prices WHERE trade_date=? LIMIT 1",
                    (date,)).fetchone()
                is_trading_day = has_row is not None
            stock_advice = extract_stock_advice(conn, date)
            cb_advice = extract_cb_advice(conn, date)
            market_overview = extract_market_overview(conn, date)
            # picks_insight 需要大盘均幅做基准 —— 复用 market_overview 的同一口径，
            # 避免两处各算一遍导致「跑赢大盘」的分母不一致。
            picks_insight = extract_picks_insight(
                conn, date, market_avg_pct=market_overview.get("avg_pct"))
            track_record = extract_track_record(conn, date)
            market_regime = extract_market_regime(conn, date)
            conn.close()
        except Exception:
            pass
    # `cb-alerts.json` 是当前实时快照，不是历史表 ⇒ 回填历史日期时不能当成那天的预警
    is_historical = bool(date) and bool(latest_date) and date != latest_date
    if site_data is not None and not is_historical:
        cb_advice["alerts"] = _read_cb_alerts(site_data)

    return {
        "date": date,
        "is_trading_day": is_trading_day,
        # 以下三项是 ETF 看板下线后的**空结构**，仅用于保持
        # 前端/插件 schema 兼容（见模块 docstring）。
        "intraday_date": "",
        "intraday": None,
        "sectors": {"top_inflow": [], "top_outflow": []},
        "stock_advice": stock_advice,
        "cb_advice": cb_advice,
        "recent_events": [],
        # 新增：驱动简报叙事的三块（§3.1）
        "market_overview": market_overview,
        "picks_insight": picks_insight,
        "track_record": track_record,
        # 新增：当前市场状态 + 各策略在不同状态下的表现（第二期分层统计）
        "market_regime": market_regime,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="生成每日简报输入数据")
    ap.add_argument("--db", default="hs300.db")
    ap.add_argument("--out", default="data")
    ap.add_argument("--date", default="",
                    help="指定日期（回填历史归档用）；默认取库里最新交易日")
    args = ap.parse_args(argv)

    if args.date:
        try:
            _date.fromisoformat(args.date)
        except ValueError:
            print(f"[briefing] --date 必须是 YYYY-MM-DD：{args.date}", file=sys.stderr)
            return 2

    root = Path(__file__).resolve().parent.parent
    site_data = root / "site" / "data"
    out_dir = root / args.out

    result = build_briefing_input(site_data=site_data, db_path=str(root / args.db),
                                  date=args.date or None)

    if args.date and result.get("is_trading_day") is False:
        print(f"[briefing] {args.date} 无行情数据，不写归档", file=sys.stderr)
        return 2

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "briefing-input.json"
    payload = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    if args.date:
        # 回填只写归档 —— 绝不能覆盖「当天」的固定名 briefing-input.json
        archive_path = out_dir / f"briefing-input-{result['date']}.json"
        archive_path.write_text(payload, encoding="utf-8")
        print(f"[briefing] {archive_path} ({result['date']}, trading={result['is_trading_day']})")
        return 0
    out_path.write_text(payload, encoding="utf-8")
    # 按日期归档：历史日期的 LLM 叙事版只有解读，硬数据（建议/市场概况/策略证据）
    # 必须从这一天的 input 合并回来。固定名仍写一份给「当天」与旧调用方用。
    date = result.get("date") or ""
    if date:
        (out_dir / f"briefing-input-{date}.json").write_text(payload, encoding="utf-8")
    print(f"[briefing] {out_path} ({result['date']}, trading={result['is_trading_day']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
