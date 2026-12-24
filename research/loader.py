# research/loader.py
"""把 SQLite 读成纯数据结构。

**这是 research/ 包里唯一有 IO 的模块。** 其余模块（metrics/gates/scoring/oos/
states/registry）全部是纯函数，输入输出都是普通 Python 对象 ⇒ 单测不需要数据库。

⚠️ 任何表缺失都必须**返回空结构而不是抛异常** —— 研究页要能显示
「不可得 + 原因」，不能白屏。本期缺表静默返回 []（`warnings` 留空，不区分
「没有数据」与「表缺失」）。
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from db_repository import (
    get_index_series,
    get_judged_pick_samples,
    load_champion_config,
)


@dataclass(frozen=True)
class Sample:
    """一个已判定的选股样本。"""
    date: str
    source: str          # 'live' | 'replay'
    code: str
    strategy: str        # 原始名（可能带「（N次）」）
    kind: str
    score: Optional[float]
    buy: Optional[float]
    stop: Optional[float]
    target: Optional[float]
    outcome_pct: Optional[float]
    win: Optional[bool]
    exit_reason: Optional[str]
    exit_date: Optional[str]


@dataclass
class ResearchContext:
    """喂给 research/ 其余模块的全部输入。"""
    samples: List[Sample] = field(default_factory=list)
    stocks: List = field(default_factory=list)          # 当前股票池（死因子检测用）
    portfolios: Dict[str, Dict[str, List[str]]] = field(default_factory=dict)
    # 策略 id → {日期 → 当日持仓 code 列表}（换手率计算用）
    benchmark: List[Tuple[str, float]] = field(default_factory=list)   # (date, close)
    regime_by_date: Dict[str, str] = field(default_factory=dict)
    active_strategies: List[str] = field(default_factory=list)
    backtested_strategies: List[str] = field(default_factory=list)
    pick_dates: List[str] = field(default_factory=list)
    daily_coverage: Dict[str, int] = field(default_factory=dict)      # date -> 当日票数
    adj_basis_mixed_dates: List[str] = field(default_factory=list)
    data_through: str = ""
    dataset_version: str = ""
    warnings: List[Dict] = field(default_factory=list)  # 预留：本期不填（缺表静默降级为 []）


def _safe(conn, sql, params=()):
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []


def load_all(db_path: str) -> ResearchContext:
    """装载研究上下文。**表缺失一律降级为空**，绝不抛异常。

    ⚠️ 空库会被顺带初始化：stocks 的 build_market_from_db → open_db 会建表并
    跑迁移（既有行为）；返回值仍是空结构，不是纯只读函数。
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return _load_context(conn, db_path)
    finally:
        conn.close()


def _load_context(conn: sqlite3.Connection, db_path: str) -> ResearchContext:
    ctx = ResearchContext()

    # 1) 基准指数 —— 复用 db_repository（缺表/空表都返回 []）
    ctx.benchmark = get_index_series(conn)

    # 2) 市场状态
    ctx.regime_by_date = {
        str(r["date"]): str(r["regime"])
        for r in _safe(conn, "SELECT date, regime FROM market_regime_daily")
    }

    # 3) 已判定样本 —— 「已判定」的唯一定义在 get_judged_pick_samples：
    #    win IS NOT NULL AND exit_reason IS NOT NULL。
    ctx.samples = [
        Sample(
            date=str(r["date"]), source=str(r["source"] or ""), code=str(r["code"]),
            strategy=str(r["strategy"] or ""), kind=str(r["kind"] or ""),
            score=r["score"], buy=r["buy"], stop=r["stop"], target=r["target"],
            outcome_pct=r["outcome_pct"],
            win=None if r["win"] is None else bool(r["win"]),
            exit_reason=r["exit_reason"],
            exit_date=r["exit_date"],
        )
        for r in get_judged_pick_samples(conn)
    ]

    # 4) 冠军配置（当前 ACTIVE 的策略）
    # 真实列名是 active_json（不是 active）。复用既有 load_champion_config，
    # 排序口径一致：ORDER BY version DESC（created_at 同秒会并列）。
    try:
        champion = load_champion_config(conn)
    except (sqlite3.OperationalError, ValueError, TypeError):
        champion = None
    if champion:
        active = champion.get("active") or []
        if isinstance(active, list):
            ctx.active_strategies = [str(a) for a in active]

    # 5) 行情覆盖与口径检查
    for r in _safe(conn, "SELECT trade_date, COUNT(*) c FROM daily_prices GROUP BY trade_date"):
        ctx.daily_coverage[str(r["trade_date"])] = int(r["c"])
    ctx.data_through = max(ctx.daily_coverage) if ctx.daily_coverage else ""

    # NULL / '' 都按 'none' 算（与 get_adj_basis_breakdown 同一口径）——
    # 只把 NULL 滤掉就会漏掉「NULL + qfq」这种真实混口径。
    for r in _safe(conn, """
        SELECT trade_date FROM daily_prices
        GROUP BY trade_date
        HAVING COUNT(DISTINCT COALESCE(NULLIF(adj_basis, ''), 'none')) > 1
    """):
        ctx.adj_basis_mixed_dates.append(str(r["trade_date"]))

    # 6) 榜单日期
    ctx.pick_dates = [str(r["date"]) for r in _safe(
        conn, "SELECT DISTINCT date FROM daily_picks ORDER BY date DESC")]

    # 7) 每日组合（按规范策略）—— 换手率要用「这次调仓换了多少」。
    # 连接在 load_all 的 finally 里关闭；这里必须在同一个连接上做完。
    from research.registry import resolve
    port: Dict[str, Dict[str, List[str]]] = {}
    for r in _safe(conn, "SELECT date, strategy, code FROM daily_picks"):
        d = resolve(str(r["strategy"] or ""))
        if d is None:
            continue
        port.setdefault(d.strategy_id, {}).setdefault(str(r["date"]), []).append(str(r["code"]))
    ctx.portfolios = port

    # 8) 当前股票池 —— 死因子（常量因子）检测要用真实横截面。
    #    失败/数据不足 ⇒ 空列表（页面显示「不可得」而不是报错）。
    try:
        from market_data import build_market_from_db
        ctx.stocks = build_market_from_db(db_path, min_days=221, max_days=520)
    except Exception:
        ctx.stocks = []

    return ctx
