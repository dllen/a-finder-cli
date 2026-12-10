"""plan_builder — daily execution plan (paper trading).

Builds an immutable `trade_plan` row set from:
- `daily_picks` (today's strategy output)
- `open_positions` (carryover; classified as hold/exit by current price vs stop)

All sizing / stop / tp decisions come from `risk_manager.RiskManager` (the
single source of truth shared with `ma_backtest`). No strategy logic lives
in this module — only orchestration + sanity gate + paper fills.

Sanity gate rules (fixed-share lots):
  1. reference weight above `max_single` → warning only, reason='size_ref_warn';
     status stays 'ok' (200-share lots cannot be scaled down)
  2. stop at/above entry (`stop_price > plan_price`) → status=failed,
     reason='stop_above_entry' (the only hard failure)
  No portfolio scaling: `max_total` no longer shrinks buy rows.

Paper trader (Task 12):
- buy row, status=ok → fill at plan_price * (1 + slippage), insert into
  open_positions + trade_events('open')
- exit row, status=ok → close the matching open position, insert
  trade_events('close') with shares + pnl_amt
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from db_repository import (
    accumulate_open_position,
    close_open_position,
    get_open_positions,
    insert_trade_event,
    insert_trade_plan,
    open_db,
)
import config
from config import DEFAULT_CAPITAL, MAX_POSITIONS
from market_regime import RegimeType
from risk_manager import RiskManager
from shared_lib.strategy import (
    PlanRow,
    compute_plan_prices,
    params_hash,
    size_shares,
)


# Heuristic: map raw score (0..~3) to signal_strength (0..1) for RiskManager.
# 3.0 is a strong signal per the README's "key params" table.
_SCORE_MAX = 3.0


def _signal_strength(score: float) -> float:
    """Clamp score / SCORE_MAX into [0, 1]; feed RiskManager.get_config()."""
    if score is None:
        return 0.5
    return max(0.0, min(1.0, float(score) / _SCORE_MAX))


def _regime_from_str(regime: str) -> RegimeType:
    """Map user-facing regime string (params) to RegimeType enum."""
    try:
        return RegimeType(regime.lower())
    except (ValueError, AttributeError):
        return RegimeType.SIDEWAYS


@dataclass
class PlanResult:
    plan_date: str
    portfolio: str = "default"
    rows: List[PlanRow] = field(default_factory=list)
    num_picks: int = 0
    num_open_positions: int = 0
    sanity_passed: bool = True
    sanity_reasons: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _read_picks(
    conn,
    plan_date: str,
    strategy: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Read today's daily_picks rows. Real schema: (date, rank, kind, code,
    name, strategy, buy, stop, target, score).

    strategy: when provided, only return picks whose `strategy` matches.
    """
    if strategy:
        cur = conn.execute(
            """SELECT code, score, buy, stop, target, strategy
               FROM daily_picks WHERE date = ? AND strategy = ?
               ORDER BY rank, code""",
            (plan_date, strategy),
        )
    else:
        cur = conn.execute(
            """SELECT code, score, buy, stop, target, strategy
               FROM daily_picks WHERE date = ? ORDER BY rank, code""",
            (plan_date,),
        )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _row_from_db(r: Dict[str, Any]) -> PlanRow:
    """Reconstruct a PlanRow from a trade_plan DB dict (cache-hit reconstruction)."""
    import json
    try:
        rationale = json.loads(r.get("rationale_json") or "{}")
    except (TypeError, ValueError):
        rationale = {}
    return PlanRow(
        code=str(r["code"]),
        action=r["action"],
        plan_price=float(r["plan_price"]),
        size_pct=float(r["size_pct"]),
        stop_price=float(r["stop_price"]),
        tp_price=float(r["tp_price"]),
        rr_ratio=float(r["rr_ratio"]),
        rationale=rationale,
        status=r["status"],
        reason=r.get("reason", "") or "",
        shares=int(r.get("shares") or 0),
    )


def _kelly_params_by_strategy(db_path: str) -> Optional[Dict[str, Any]]:
    """按策略算凯利参数，供 _build_buy_rows 决定止损与仓位。

    只在 config.KELLY_STOP_OVERRIDE=True 时才真去查库与计算 ——
    默认（False）返回 None，保证计划生成路径**零额外开销、零行为变化**。
    任何异常都降级为 None（凯利不得阻断计划生成）。

    ⚠️ 返回**完整的 KellyParams**（不是只有 implied_stop）——
    kelly_sizing.decide_sizing 需要 n / expectancy / implied_stop 才能区分
    「负期望」与「样本不足」两种仓位归零情形。
    KellyParams 是 frozen dataclass，**不能 JSON 序列化** ⇒
    只在本进程内传递，绝不出库。
    """
    if not config.KELLY_STOP_OVERRIDE:
        return None
    try:
        from db_repository import fetch_pick_outcomes
        from kelly import KellyConfig, kelly_params

        conn = open_db(db_path)
        try:
            rows = fetch_pick_outcomes(conn, judged_only=True)
        finally:
            conn.close()
        kp = kelly_params(rows, KellyConfig())
        return dict(kp)
    except Exception:
        return None


def _decide_sizing_for(strategy_name: str,
                         kelly_params_by_strategy: Optional[Dict[str, Any]],
                         fallback_stop: Optional[float] = None,
                         fallback_position: Optional[float] = None,
                         strat_context: Optional[Tuple[Any, Any, Dict[str, str]]] = None,
                         plan_date: Optional[str] = None):
    """凯利口径的止损宽度 + 仓位决策（委托 kelly_sizing.decide_sizing）。

    凯利不可用时（KELLY_STOP_OVERRIDE=False 或查库失败）返回 source="fallback"，
    止损与仓位都用 risk_manager 的兜底值 ⇒ 行为与凯利上线前完全一致。

    ⚠️ 任何异常都降级为 fallback —— 凯利不得阻断计划生成。
    """
    # ⚠️ KELLY_STOP_OVERRIDE=False 时**仓位不走凯利口径** ——
    # 否则「凯利数据已传入但开关关着」会让仓位口径与开关语义打架。
    # 但**凯利反推的止损宽度仍然计算并记录**（观察字段，与开关无关）——
    # 旧行为就是这样（implied_stop_pct 一直记参考值），别改掉。
    if not config.KELLY_STOP_OVERRIDE:
        from kelly_sizing import SizingDecision

        kelly_stop = None
        if kelly_params_by_strategy:
            # ⚠️ 用 kelly_sizing._lookup（带变体名归一化）——
            # 「量价齐升（35次）」这类变体名在凯利统计里查不到，
            # 直接 .get() 会静默返回 None（变体因此绕过凯利口径）。
            from kelly_sizing import _lookup

            entry = _lookup(kelly_params_by_strategy, strategy_name)
            if entry is not None:
                kelly_stop = getattr(entry, "implied_stop", None)
        return SizingDecision(strategy_name, fallback_stop,
                               fallback_position or 0.0,
                               config.KELLY_RISK_BUDGET,
                               "fallback", "凯利开关关闭，沿用兜底",
                               kelly_stop=kelly_stop)

    try:
        from kelly_sizing import SizingConfig, decide_sizing

        cfg = SizingConfig(risk_budget=config.KELLY_RISK_BUDGET,
                            shrink_win_rate=config.KELLY_SHRINK_WIN_RATE)

        # 分层（第二期）：若市场状态可用，用 (策略, 状态) 层的参数。
        # ⚠️ 分层样本不足时由 decide_stratified **自动降级到策略层**
        # （source 变成 strategy_fallback，事后可解释）。
        if strat_context is not None and plan_date:
            strat, strategy_level, regime_by_date = strat_context
            regime = regime_by_date.get(plan_date)
            if regime:
                from stratified_kelly import decide_stratified

                return decide_stratified(strategy_name, regime, strat,
                                         strategy_level, cfg,
                                         fallback_stop=fallback_stop,
                                         fallback_position=fallback_position)
            # ⚠️ 当天没有市场状态 => 退回策略层，但**必须显式标注降级**
            # （否则 source 会是 'kelly'，看起来像走了分层，实际没有）。
            decision = decide_sizing(kelly_params_by_strategy or {}, strategy_name, cfg,
                                     fallback_stop=fallback_stop,
                                     fallback_position=fallback_position)
            if decision.source == "kelly":
                from kelly_sizing import SizingDecision

                return SizingDecision(
                    strategy=decision.strategy,
                    stop_width=decision.stop_width,
                    position_pct=decision.position_pct,
                    risk_budget=decision.risk_budget,
                    source="strategy_fallback",
                    reason="当天无市场状态，降级到策略层（%s）" % decision.reason,
                    kelly_stop=decision.kelly_stop,
                )
            return decision

        return decide_sizing(kelly_params_by_strategy or {}, strategy_name, cfg,
                             fallback_stop=fallback_stop,
                             fallback_position=fallback_position)
    except Exception:
        from kelly_sizing import SizingDecision

        return SizingDecision(strategy_name, fallback_stop,
                               fallback_position or 0.0,
                               config.KELLY_RISK_BUDGET,
                               "fallback", "凯利决策不可用，沿用兜底")


def _stratified_context(db_path: str):
    """取分层统计所需的上下文（市场状态 + 分层参数）。

    返回 (strat, strategy_level, regime_by_date)；任一环节失败返回 None
    ⇒ 调用方据此整层退回策略层（规格 §8.4）。

    ⚠️ **拿不到指数时不要退回等权均价代理** —— 实测它与真实指数方向相反
    （+20.4% vs −6.1%），用它比不用更糟。
    """
    if not (config.KELLY_STOP_OVERRIDE and config.KELLY_STRATIFIED):
        return None
    try:
        from db_repository import fetch_market_regime, fetch_pick_outcomes
        from kelly import KellyConfig, kelly_params
        from stratified_kelly import fill_strategy_totals, stratified_params

        conn = open_db(db_path)
        try:
            rows = fetch_pick_outcomes(conn, judged_only=True)
            regime_by_date = fetch_market_regime(conn)
        finally:
            conn.close()
        if not regime_by_date:
            return None      # 市场状态表不可用 => 整层退回策略层
        cfg = KellyConfig()
        strategy_level = kelly_params(rows, cfg)
        strat = stratified_params(rows, regime_by_date, cfg)
        strat = fill_strategy_totals(strat, strategy_level)
        if not strat:
            return None
        return strat, strategy_level, regime_by_date
    except Exception:
        return None


def _read_open_positions(conn, *, portfolio: str = "default") -> List[Dict[str, Any]]:
    """Read open positions (carryover), filtered by portfolio."""
    cur = conn.execute(
        "SELECT * FROM open_positions WHERE status='open' AND portfolio=? "
        "ORDER BY entry_date, code",
        (portfolio,),
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _lookup_current_prices(conn, codes: List[str], as_of: Optional[str] = None) -> Dict[str, float]:
    """Last close from daily_prices for each code. ponytail: hand-rolled since
    schema is small; switch to dedicated helper if used outside plan_builder.

    as_of: 回补历史日期时，只取 <= as_of 的收盘价（避免用未来价格判定平仓）。
    """
    if not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    # SQLite supports window functions in 3.25+; DBs created by this project
    # always are. Latest close per code.
    if as_of:
        cur = conn.execute(
            f"""SELECT code, close FROM (
                SELECT code, close, ROW_NUMBER() OVER (
                    PARTITION BY code ORDER BY trade_date DESC
                ) AS rn FROM daily_prices
                WHERE code IN ({placeholders}) AND trade_date <= ?
            ) WHERE rn = 1""",
            tuple(codes) + (as_of,),
        )
    else:
        cur = conn.execute(
            f"""SELECT code, close FROM (
                SELECT code, close, ROW_NUMBER() OVER (
                    PARTITION BY code ORDER BY trade_date DESC
                ) AS rn FROM daily_prices WHERE code IN ({placeholders})
            ) WHERE rn = 1""",
            codes,
        )
    return {r[0]: r[1] for r in cur.fetchall()}


# ---------------------------------------------------------------------------
# Row builders
# ---------------------------------------------------------------------------

def _build_buy_rows(
    picks: List[Dict[str, Any]],
    regime: RegimeType,
    risk_manager: RiskManager,
    capital: float,
    max_positions: int = 8,
    max_total: float = 0.95,
    current_open_count: int = 0,
    kelly_params_by_strategy: Optional[Dict[str, Any]] = None,
    strat_context: Optional[Tuple[Any, Any, Dict[str, str]]] = None,
    plan_date: Optional[str] = None,
) -> List[PlanRow]:
    """Convert top-scored daily_picks into PlanRow(action='buy').

    kelly_params_by_strategy: 策略名 -> KellyParams（完整对象）。
    凯利反推的止损**仅作参考**，记在 rationale.implied_stop_pct；
    只有 config.KELLY_STOP_OVERRIDE=True 时才真正覆盖名义止损（默认 False，
    因为本系统单笔边缘很小，p/b 的估计不足以为改动止损背书）。
    见 docs/superpowers/specs/2026-12-06-generalized-kelly-formula-design.md §4.2。

    ⚠️ 仓位口径（2026-12-08 设计，spec §5）：
    凯利不可用时 size_pct = per_slot（与凯利上线前**完全一致**）；
    凯利可用时 size_pct = 风险预算 / 止损宽度（单笔风险恒定）；
    负期望或样本不足的策略 size_pct = 0（不建仓，但止损仍记录为观察字段）。

    Diversification:
      - sort picks by score desc, keep top `max_positions`
      - per-position weight = max_total / max_positions (capped at 0.20)
      - shares = size_shares(capital, weight, plan_price)
      - skip new buys once `current_open_count + len(top)` exceeds `max_positions`
        (preserves a 5-10 position cap across multiple days)
    Picks whose price × 100 (1 lot) exceeds the per-position budget are dropped
    (too expensive to enter even one lot). Picks with insufficient score (no
    usable score) sort to the end.
    """
    rows: List[PlanRow] = []
    if max_positions <= 0 or max_total <= 0:
        return rows
    per_slot = min(0.20, max_total / max_positions)
    capacity = max(0, max_positions - current_open_count)
    if capacity <= 0:
        return rows

    # Sort picks by score desc, drop unusable prices, keep top N (within capacity)
    sortable = []
    for p in picks:
        plan_price = float(p.get("buy") or p.get("target") or 0.0)
        if plan_price <= 0:
            continue
        sortable.append((float(p.get("score") or 0.0), plan_price, p))
    sortable.sort(key=lambda t: t[0], reverse=True)
    top = sortable[:capacity]

    for score, plan_price, p in top:
        strength = _signal_strength(score)
        cfg = risk_manager.get_config(regime, strength)
        stop, tp = compute_plan_prices(plan_price, cfg)

        # 凯利反推的止损宽度（参考值）。⚠️ f* 对 l 单调递减：
        # implied_stop 越大表示「要让凯利仓位等于风险预算，止损该设得更宽」，
        # 不是「建议收紧」。负期望策略的 implied_stop 为 None（不覆盖）。
        strategy_name = str(p.get("strategy") or "")

        # 凯利口径的止损 + 仓位（2026-12-08 设计）。
        # 兜底值必须在**循环体内**取 —— risk_manager.get_config 按每只票的
        # 市场状态与信号强度给不同的兜底，不能在 helper 里统一取。
        sizing = _decide_sizing_for(
            strategy_name,
            kelly_params_by_strategy,
            fallback_stop=abs(cfg.stop_loss_pct),
            fallback_position=cfg.position_size,
            strat_context=strat_context,
            plan_date=plan_date,
        )
        # implied_stop_pct 记**凯利口径的**止损宽度（可能为 None）；
        # kelly_stop_width_pct 记**实际用于止损的**宽度（凯利不可用时是兜底值）。
        # ⚠️ 两者不能混：旧字段语义是「凯利反推值」，兜底值塞进去会让
        # 「凯利不可用」看起来像「凯利给了个 8%」。
        implied_stop = sizing.kelly_stop
        overridden = bool(implied_stop is not None and config.KELLY_STOP_OVERRIDE)
        if overridden:
            stop = round(plan_price * (1.0 - float(implied_stop)), 4)

        risk = plan_price - stop
        rr = (tp - plan_price) / risk if risk > 0 else 0.0

        # 仓位：凯利口径（止损宽 => 仓位小 => 单笔风险恒等于风险预算）。
        # 凯利口径**不走** risk_manager 的信号强度调整
        # （position_size * (0.5 + strength*0.5)）—— 仓位 = 预算/止损宽度是确定值。
        if sizing.source == "kelly" and sizing.position_pct:
            size_pct = sizing.position_pct
        elif sizing.source in ("negative_expectancy", "sample_insufficient"):
            size_pct = 0.0
        else:
            size_pct = per_slot      # 兜底：与凯利上线前完全一致
        shares = size_shares(capital, size_pct, plan_price)
        if shares <= 0:
            continue  # price too high for 1 lot at this slot budget
        rows.append(PlanRow(
            code=str(p["code"]),
            action="buy",
            plan_price=plan_price,
            size_pct=size_pct,
            stop_price=stop,
            tp_price=tp,
            rr_ratio=round(rr, 4),
            shares=shares,
            rationale={
                "score": score,
                "regime": regime.value,
                "signal_strength": round(strength, 4),
                "stop_loss_pct": cfg.stop_loss_pct,
                "profit_target_pct": cfg.profit_target_pct,
                "strategy": p.get("strategy"),
                "implied_stop_pct": implied_stop,
                "kelly_stop_overridden": overridden,
                "kelly_sizing_source": sizing.source,
                "kelly_stop_width_pct": sizing.stop_width,
                "kelly_position_pct": size_pct,
                "kelly_reason": sizing.reason,
            },
            status="ok",
            reason="",
        ))
    return rows


def _build_carryover_rows(
    opens: List[Dict[str, Any]],
    current_prices: Dict[str, float],
) -> List[PlanRow]:
    """Classify each open position as hold or exit.

    Exit trigger order (C3):
      1. cur_px >= tp_price  → exit, trigger='tp_hit'
      2. cur_px <= stop_price → exit, trigger='stop_hit'
      3. otherwise → hold
    """
    rows: List[PlanRow] = []
    for o in opens:
        cur_px = current_prices.get(o["code"], o["entry_price"])
        if cur_px >= o["tp_price"]:
            trigger = "tp_hit"
        elif cur_px <= o["stop_price"]:
            trigger = "stop_hit"
        else:
            trigger = "hold"

        if trigger == "hold":
            rows.append(PlanRow(
                code=o["code"], action="hold",
                plan_price=cur_px, size_pct=o["size_pct"],
                stop_price=o["stop_price"], tp_price=o["tp_price"],
                rr_ratio=0.0,
                shares=int(o.get("shares") or 0),
                rationale={"trigger": "hold", "current_price": cur_px},
                status="ok", reason="",
            ))
        else:
            rows.append(PlanRow(
                code=o["code"], action="exit",
                plan_price=cur_px, size_pct=0.0,
                stop_price=o["stop_price"], tp_price=o["tp_price"],
                rr_ratio=0.0,
                shares=int(o.get("shares") or 0),
                rationale={"trigger": trigger, "current_price": cur_px},
                status="ok", reason="",
            ))
    return rows


# ---------------------------------------------------------------------------
# Sanity gate
# ---------------------------------------------------------------------------

def _apply_sanity_gate(
    rows: List[PlanRow],
    max_single: float,
    max_total: float,
) -> List[str]:
    """Fixed-share sanity gate.

    Fixed 200-share lots disable portfolio-weight scaling (you cannot scale
    200 shares down to 190). `max_single` becomes a reference warning only;
    the only hard failure left is a stop placed at/above entry.
    """
    reasons: List[str] = []
    buy_rows = [r for r in rows if r.action == "buy"]

    # Rule 1 (downgraded): reference weight above max_single → warning only.
    for r in buy_rows:
        if r.size_pct > max_single:
            reasons.append(f"{r.code}:size_ref_warn")

    # Rule 2 (hard): stop must be below entry.
    for r in buy_rows:
        if r.plan_price > 0 and r.stop_price > r.plan_price:
            r.status = "failed"
            r.reason = "stop_above_entry"
            reasons.append(f"{r.code}:stop_above_entry")

    return reasons


# ---------------------------------------------------------------------------
# Paper trader
# ---------------------------------------------------------------------------

def _paper_trade(
    rows: List[PlanRow],
    plan_date: str,
    db_path: str,
    slippage: float,
    *,
    portfolio: str = "default",
) -> None:
    """Persist paper fills: open for buy rows, close for exit rows.

    Rerun-idempotent (C1): a buy-row fill is gated on an existing trade_events
    row for (code, plan_date, 'open'); same-code re-buys on different days
    ACCUMULATE (weighted-average entry) instead of being deduped. Exit rows
    are re-driven by current price vs stop/tp; a single close per code is
    enforced by filtering on status='open' in the lookup.
    """
    conn = open_db(db_path)
    try:
        for r in rows:
            if r.action == "buy" and r.status == "ok":
                if r.shares <= 0:
                    continue  # 资金不足一手，不建仓
                # C1 幂等（改）：以 trade_events 的 (code, plan_date, 'open') 为准，
                # 允许同 code 跨日累积。
                existing = conn.execute(
                    "SELECT 1 FROM trade_events "
                    "WHERE code=? AND plan_date=? AND event_type='open' "
                    "AND portfolio=? LIMIT 1",
                    (r.code, plan_date, portfolio),
                ).fetchone()
                if existing:
                    continue
                fill_price = round(r.plan_price * (1 + slippage), 4)
                accumulate_open_position(
                    conn, r.code, fill_price, r.size_pct,
                    r.stop_price, r.tp_price, r.shares,
                    entry_date=plan_date, portfolio=portfolio,
                )
                insert_trade_event(
                    conn, plan_date, r.code, "open",
                    fill_price, r.size_pct, shares=r.shares, note="paper_fill",
                    portfolio=portfolio,
                )
            elif r.action == "exit" and r.status == "ok":
                cur = conn.execute(
                    "SELECT pos_id, entry_price, shares FROM open_positions "
                    "WHERE code=? AND status='open' AND portfolio=? "
                    "ORDER BY entry_date LIMIT 1",
                    (r.code, portfolio),
                )
                row = cur.fetchone()
                if row:
                    pos_id, entry_price, shares = row
                    close_reason = (r.rationale or {}).get("trigger", "manual")
                    close_open_position(conn, pos_id, plan_date,
                                        r.plan_price, close_reason)
                    pnl_amt = round((r.plan_price - entry_price) * (shares or 0), 2)
                    insert_trade_event(
                        conn, plan_date, r.code, "close",
                        r.plan_price, None, shares=shares, pnl_amt=pnl_amt,
                        note="paper_close", portfolio=portfolio,
                    )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Main entry
# ---------------------------------------------------------------------------

def build_plan(
    plan_date: str,
    db_path: str,
    params: Optional[Dict[str, Any]] = None,
    slippage: float = 0.001,
    paper_trade: bool = True,
    include_carryover: bool = True,
    *,
    portfolio: str = "default",
    strategy: Optional[str] = None,
    _picks: Optional[List[Dict[str, Any]]] = None,
    ignore_capacity: bool = False,
) -> PlanResult:
    """Compose a daily plan from picks + carryover.

    params (optional):
      regime: str          — 'BULL' | 'BEAR' | 'SIDEWAYS' (default: SIDEWAYS)
      max_single: float    — single-position cap (default 0.15)
      max_total: float     — portfolio cap (default 0.95)
      min_score: float     — filter (currently unused; picks already filtered)

    paper_trade=False 时只落 trade_plan，不写 open_positions / trade_events
    （历史补齐数据用）。include_carryover=False 时跳过 hold/exit 行（历史补齐
    只出买入行，避免把当前持仓错误挂到过去日期）。
    """
    params = params or {}
    max_single = float(params.get("max_single", 0.15))
    max_total = float(params.get("max_total", 0.95))
    max_positions = int(params.get("max_positions", MAX_POSITIONS))
    regime = _regime_from_str(params.get("regime", "SIDEWAYS"))
    capital = float(params.get("capital") or DEFAULT_CAPITAL)
    risk_manager = RiskManager()
    # params_hash is the per-(date, portfolio, capital, strategy) cache key.
    # Threading strategy here makes each strategy × tier run cache distinctly,
    # so the same code picked by two strategies writes two rows (one per
    # strategy), distinguishable by JSON_EXTRACT(rationale_json, '$.strategy').
    hash_params = dict(params)
    if strategy is not None:
        hash_params["__strategy"] = strategy
    # 只在**开启**凯利止损覆盖时才把标记并入缓存键。
    # 默认 False 时不并入 ⇒ params_hash 与改动前完全相同 ⇒
    # 不会让整库缓存失效、也不会因重算而长出第二套 trade_plan 行
    # （见 CLAUDE.md「trade_plan 会被回补撑大」）。开关打开后语义确实变了，
    # 必须换键，否则会命中用旧语义算出的缓存。
    if config.KELLY_STOP_OVERRIDE:
        hash_params["__kelly_stop_override"] = True
    # ⚠️ 分层开关**必须**并入缓存键 ——
    # 分层与不分层的止损/仓位**不同**，不换键就会命中旧语义算出的计划
    # （用户改了开关却看不到任何变化，且没有任何报错）。
    if config.KELLY_STOP_OVERRIDE and config.KELLY_STRATIFIED:
        hash_params["__kelly_stratified"] = True
    phash = params_hash(hash_params)

    # Cache hit: same (plan_date, portfolio, params_hash) already persisted → skip rebuild.
    from db_repository import get_trade_plan_by_date_and_portfolio
    cache_conn = open_db(db_path)
    try:
        cached_rows = get_trade_plan_by_date_and_portfolio(
            cache_conn, plan_date, portfolio, phash,
        )
    finally:
        cache_conn.close()
    if cached_rows:
        return PlanResult(
            plan_date=plan_date,
            portfolio=portfolio,
            rows=[_row_from_db(r) for r in cached_rows],
            num_picks=0,
            num_open_positions=0,
            sanity_passed=all(r["status"] == "ok" for r in cached_rows),
            sanity_reasons=[],
        )

    conn = open_db(db_path)
    try:
        if _picks is not None:
            picks = _picks
        else:
            picks = _read_picks(conn, plan_date, strategy=strategy)
        # Always read opens for capacity / carryover, even when picks are
        # pre-supplied by build_all_portfolios — without this, the cross-day
        # current_open_count cap (5-10 positions per tier) silently degrades
        # to 0 in build-all mode.
        opens = _read_open_positions(conn, portfolio=portfolio)
        codes = list({o["code"] for o in opens})
        current_prices = _lookup_current_prices(conn, codes, as_of=plan_date)
    finally:
        conn.close()

    rows: List[PlanRow] = []
    open_count = len({o["code"] for o in opens})
    rows.extend(_build_buy_rows(
        picks, regime, risk_manager, capital,
        max_positions, max_total,
        current_open_count=(0 if ignore_capacity else open_count),
        kelly_params_by_strategy=_kelly_params_by_strategy(db_path),
        strat_context=_stratified_context(db_path),
        plan_date=plan_date,
    ))
    if include_carryover:
        rows.extend(_build_carryover_rows(opens, current_prices))

    reasons = _apply_sanity_gate(rows, max_single, max_total)

    # Persist the plan (phash already computed above)
    # Persist ALL plan rows (buy + hold + exit) before any paper fill so
    # that the trade_plan row acts as the gate for the fill (C1).
    write_conn = open_db(db_path)
    try:
        for r in rows:
            insert_trade_plan(write_conn, r, plan_date, phash, portfolio=portfolio)
    finally:
        write_conn.close()

    # Paper trade: insert_trade_plan inside _paper_trade returns 0 on dup,
    # which gates the corresponding fill (C1). Exit rows always re-run.
    if paper_trade:
        _paper_trade(rows, plan_date, db_path, slippage, portfolio=portfolio)

    return PlanResult(
        plan_date=plan_date,
        portfolio=portfolio,
        rows=rows,
        num_picks=len(picks),
        num_open_positions=len(opens),
        sanity_passed=(not reasons),
        sanity_reasons=reasons,
    )


# ---------------------------------------------------------------------------
# Multi-tier orchestrator
# ---------------------------------------------------------------------------

def build_all_portfolios(
    db_path: str,
    plan_date: str,
    params: Optional[Dict[str, Any]] = None,
    *,
    tiers: Optional[Sequence[int]] = None,
    portfolio_label_fn: Optional[Callable[[int], str]] = None,
    progress: Optional[Callable[[int, str], None]] = None,
    strategy: Optional[str] = None,
    ignore_capacity: bool = False,
    paper_trade: bool = True,
) -> List[Optional["PlanResult"]]:
    """Run build_plan for every capital tier, sharing one picks read.

    Args:
        tiers: defaults to config.CAPITAL_TIERS.
        portfolio_label_fn: defaults to lambda c: f"{c//10000}W".
        progress(pct, msg): 0-100 progress callback.
        strategy: when provided, filter daily_picks by this strategy.

    Returns:
        List of PlanResult or None (failed tier). Aligned 1:1 with tiers.
    """
    from config import CAPITAL_TIERS

    tiers = list(tiers) if tiers else CAPITAL_TIERS
    label_fn = portfolio_label_fn or (lambda c: f"{c // 10000}W")

    def _emit(pct: int, msg: str) -> None:
        if progress:
            progress(pct, msg)

    _emit(0, f"plan build-all starting: tiers={len(tiers)} strategy={strategy or '*'}")

    # Shared picks read — one open/close cycle
    conn = open_db(db_path)
    try:
        shared_picks = _read_picks(conn, plan_date, strategy=strategy)
    finally:
        conn.close()

    results: List[Optional["PlanResult"]] = []
    n = len(tiers)
    for i, capital in enumerate(tiers):
        label = label_fn(capital)
        tier_params = dict(params or {})
        tier_params["capital"] = capital
        try:
            res = build_plan(
                plan_date=plan_date,
                db_path=db_path,
                params=tier_params,
                portfolio=label,
                strategy=strategy,
                _picks=shared_picks,
                ignore_capacity=ignore_capacity,
                paper_trade=paper_trade,
            )
            results.append(res)
            _emit(int((i + 1) / n * 100), f"{label} done picks={res.num_picks}")
        except Exception as e:
            results.append(None)
            _emit(int((i + 1) / n * 100), f"{label} FAILED: {e}")

    return results

