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
from pathlib import Path

#: 股票建议取「买入信号」榜前 N 只；转债建议取前 N 只。
STOCK_TOP_N = 8
CB_TOP_N = 6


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
                        db_path: str | None = None) -> dict:
    """提取简报所需的结构化数据（**不依赖任何外部看板**）。

    日期以我们自己的 DB 为准（MAX(daily_prices.trade_date)）——
    ETF 下线前是「DB 日期优先、ETF 快照日期兜底」，现在只剩 DB 一个来源。
    """
    db_date = ""
    if db_path:
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            row = conn.execute("SELECT MAX(trade_date) FROM daily_prices").fetchone()
            conn.close()
            if row and row[0]:
                db_date = row[0]
        except Exception:
            pass

    date = db_date
    is_trading_day = bool(date)

    stock_advice = {"buy": [], "count_by_group": {}}
    cb_advice = {"buy": [], "alerts": []}
    if db_path:
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            stock_advice = extract_stock_advice(conn, date)
            cb_advice = extract_cb_advice(conn, date)
            conn.close()
        except Exception:
            pass
    if site_data is not None:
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
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="生成每日简报输入数据")
    ap.add_argument("--db", default="hs300.db")
    ap.add_argument("--out", default="data")
    args = ap.parse_args()

    root = Path(__file__).resolve().parent.parent
    site_data = root / "site" / "data"
    out_dir = root / args.out

    result = build_briefing_input(site_data=site_data, db_path=str(root / args.db))

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "briefing-input.json"
    out_path.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"[briefing] {out_path} ({result['date']}, trading={result['is_trading_day']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
