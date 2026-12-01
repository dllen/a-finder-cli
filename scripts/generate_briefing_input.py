#!/usr/bin/env python3
"""从 ETF islands / daily_picks / cb_picks 提取每日简报的结构化摘要。

产出 data/briefing-input.json，供 DSH 插件投递给 agent 生成 LLM 叙事，
也供前端在无 LLM 时渲染纯数据兜底版。

⚠️ 股票与可转债的**买卖建议**是确定性硬数据，直接从 SQLite 读
（daily_picks / cb_picks），带完整价位（买入/止损/目标），不是 LLM 生成。
LLM 只负责「解读」，买卖建议永远来自数据层。

用法：
    python3 scripts/generate_briefing_input.py [--db hs300.db] [--out data]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

#: 股票建议取「买入信号」榜前 N 只；转债建议取前 N 只。
STOCK_TOP_N = 8
CB_TOP_N = 6


def extract_intraday(islands: dict) -> dict:
    init = islands.get("initData") or {}
    times = init.get("times") or []
    bars = init.get("bars") or []
    cmp_latest = (islands.get("cmpData") or {}).get("latest") or {}

    peak_time, peak_val = "", 0.0
    for t, b in zip(times, bars):
        if b > peak_val:
            peak_val = b
            peak_time = t

    hourly: dict[str, float] = {}
    for t, b in zip(times, bars):
        hh = int(t[:2])
        hour_key = f"{hh:02d}:00-{hh+1:02d}:00"
        hourly[hour_key] = hourly.get(hour_key, 0.0) + b
    hourly_flow = [{"hour": k, "amount_yi": round(v, 2)} for k, v in sorted(hourly.items())]

    return {
        "peak_minute": {"time": peak_time, "amount_yi": round(peak_val, 2)},
        "hourly_flow": hourly_flow,
        "total_amount_yi": cmp_latest.get("amount", 0),
        "total_netflow_yi": cmp_latest.get("netflow", 0),
    }


def extract_sectors(islands: dict) -> dict:
    bd = islands.get("broadData") or {}
    dates = bd.get("dates") or []
    if not dates:
        return {"top_inflow": [], "top_outflow": []}
    last = len(dates) - 1
    cats = bd.get("cats") or []
    series = bd.get("series") or {}
    items = []
    for c in cats:
        vals = series.get(c) or []
        v = vals[last] if last < len(vals) else 0
        items.append({"name": c, "netflow_yi": round(v, 2)})
    inflow = sorted([x for x in items if x["netflow_yi"] > 0], key=lambda x: -x["netflow_yi"])[:3]
    outflow = sorted([x for x in items if x["netflow_yi"] < 0], key=lambda x: x["netflow_yi"])[:3]
    return {"top_inflow": inflow, "top_outflow": outflow}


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


def extract_recent_events(islands: dict, n: int = 5) -> list:
    dd = islands.get("dailyData") or {}
    dates = dd.get("dates") or []
    netflows = dd.get("netflow") or []
    support_dates = {s["date"] for s in (islands.get("cmpData") or {}).get("support") or []}
    events = []
    for i in range(max(0, len(dates) - n), len(dates)):
        d = dates[i]
        nf = netflows[i] if i < len(netflows) else 0
        if d in support_dates:
            events.append({"date": d, "type": "放量日", "detail": f"净流入 {nf:.1f} 亿"})
        elif nf < -100:
            events.append({"date": d, "type": "大幅净赎回", "detail": f"净流出 {abs(nf):.1f} 亿"})
        elif nf > 100:
            events.append({"date": d, "type": "大幅净申购", "detail": f"净流入 {nf:.1f} 亿"})
    return events[-4:]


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


def build_briefing_input(etf_dir: Path, site_data: Path | None = None, db_path: str | None = None) -> dict:
    islands_path = etf_dir / "islands.json"
    if not islands_path.exists():
        raise FileNotFoundError(f"{islands_path} not found")
    islands = json.loads(islands_path.read_text(encoding="utf-8"))

    # Prefer DB date (our own sync is authoritative); fall back to ETF snapshot date.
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

    cmp_latest = (islands.get("cmpData") or {}).get("latest") or {}
    etf_date = cmp_latest.get("date") or ""
    if not etf_date:
        dd = islands.get("dailyData") or {}
        dates = dd.get("dates") or []
        etf_date = dates[-1] if dates else ""

    date = db_date or etf_date
    is_trading_day = bool(date)

    # Read stock + cb advice from DB (full trading levels)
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

    # 盘中资金流来自外部看板，可能落后 DB 一天；记录实际日期避免误导
    intraday_date = cmp_latest.get("date") or etf_date

    return {
        "date": date,
        "is_trading_day": is_trading_day,
        "intraday_date": intraday_date,
        "intraday": extract_intraday(islands),
        "sectors": extract_sectors(islands),
        "stock_advice": stock_advice,
        "cb_advice": cb_advice,
        "recent_events": extract_recent_events(islands),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="生成每日简报输入数据")
    ap.add_argument("--db", default="hs300.db")
    ap.add_argument("--out", default="data")
    args = ap.parse_args()

    root = Path(__file__).resolve().parent.parent
    etf_dir = root / "data" / "etf"
    site_data = root / "site" / "data"
    out_dir = root / args.out

    try:
        result = build_briefing_input(etf_dir, site_data=site_data, db_path=str(root / args.db))
    except FileNotFoundError as e:
        print(f"[briefing] 跳过：{e}")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "briefing-input.json"
    out_path.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"[briefing] {out_path} ({result['date']}, trading={result['is_trading_day']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
