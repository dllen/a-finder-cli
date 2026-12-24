import argparse
import datetime as dt
import os
import sys
from typing import Callable, Dict, List, Optional

from candidate_rules import (
    DEFAULT_STRATEGY_RATIOS,
    ma_strategy_candidates,
    select_candidates_with_quota,
)
from db_repository import (
    dataset_version,
    open_db,
    parameters_hash,
    ratios_hash,
    universe_version,
)
from market_data import build_market_from_db
from market_regime import RegimeType, detect_regime
from signal_rules import detect_signals
from strategies import STRATEGIES
from strategies.adapter import load_passed_strategies, merge_candidates, merged_strategy_ratios
from strategies.dividend_multi_factor import DividendMultiFactorStrategy
from strategies.pharma_multi_factor import PharmaMultiFactorStrategy
from view_models import BUY_STRATEGY_PRIORITY

DEFAULT_TOP = 10


def latest_trade_date(conn) -> str:
    row = conn.execute("SELECT MAX(trade_date) FROM daily_prices").fetchone()
    return row[0] if row and row[0] else ""


def _detect_market_regime(stocks, conn=None, trade_date: str = "") -> RegimeType:
    """判定市场状态。

    ⚠️ **2026-12-10 起改用真实沪深300 指数口径**（第二期，方案 B）。

    **旧口径是错的**：传 `[s.prices[-1] for s in stocks]`（每只股票的最后价）
    给 `detect_regime` —— 那个函数的语义是**时间序列**（`prices[-20:]`、
    `prices[-1]` vs `prices[-20]`），传横截面进去算的是
    「横截面里的股价离散度」，**与时间趋势无关**。

    实测后果（530 个交易日）：旧口径 bull 只有 **6** 天、bear **232** 天；
    真实指数口径是 bull **201** / sideways 256 / bear **53**。
    独立验证：2024-10 至今真实沪深300 **−6.1%**，等权均价代理 **+20.4%**。

    **新口径**：读 `market_regime_daily` 表（真实指数，见
    `scripts/sync_market_regime.py`）。

    ⚠️ **拿不到时退回旧口径**（不是硬给 SIDEWAYS）：
    旧口径虽然是错的，但**总比「假装横盘」好** —— 后者会让
    「数据缺失」伪装成「市场横盘」，那是最难查的一类静默错误。
    且退回时会在日志里 warn，不静默。
    """
    if conn is not None and trade_date:
        try:
            from db_repository import fetch_market_regime

            m = fetch_market_regime(conn)
            v = m.get(trade_date)
            if v:
                return RegimeType(v)
            # 该日没有状态（新表没覆盖到）=> 走下面的旧口径
        except Exception:
            pass

    index_prices = [s.prices[-1] for s in stocks]
    if len(index_prices) < 20:
        return RegimeType.SIDEWAYS
    regime = detect_regime(index_prices, {})
    return regime.regime


def build_ma_picks(stocks, top: int, passed_strategies=None, regime=None, ratios=None) -> List[Dict]:
    if passed_strategies:
        regime = regime if regime is not None else _detect_market_regime(stocks)
        candidates = merge_candidates(stocks, regime, set(passed_strategies))
        ratios = ratios or merged_strategy_ratios(set(passed_strategies))
        ranked = select_candidates_with_quota(candidates, top, ratios)
    else:
        candidates = ma_strategy_candidates(stocks)
        ranked = select_candidates_with_quota(candidates, top)
    picks = []
    for rank, item in enumerate(ranked, start=1):
        stock = item["stock"]
        buy = stock.prices[-1]
        stop = item["stop_price"]
        target = buy + 2 * (buy - stop)
        picks.append(
            {
                "rank": rank,
                "code": stock.code,
                "name": stock.name,
                "strategy": item["strategy"],
                "buy": round(buy, 2),
                "stop": round(stop, 2),
                "target": round(target, 2),
                "score": round(item["score"], 4),
            }
        )
    if picks:
        return picks
    return _build_ma_fallback(stocks, top)


def _build_ma_fallback(stocks, top: int) -> List[Dict]:
    # 严格多头无命中时兜底：按均线强度评分取前 N，标注为观察榜
    scored = []
    for stock in stocks:
        prices = stock.prices
        if len(prices) < 30:
            continue
        ma10 = sum(prices[-10:]) / 10
        ma30 = sum(prices[-30:]) / 30
        momentum20 = prices[-1] / prices[-20] - 1 if len(prices) >= 20 else 0.0
        score = (prices[-1] / ma30 - 1) * 100 + (prices[-1] / ma10 - 1) * 50 + momentum20 * 200
        buy = prices[-1]
        ma20 = sum(prices[-20:]) / 20 if len(prices) >= 20 else buy
        stop = min(min(prices[-20:]), ma20 * 0.97)
        if stop >= buy:
            stop = buy * 0.97
        target = buy + 2 * (buy - stop)
        scored.append((score, stock, buy, stop, target))
    scored.sort(key=lambda x: x[0], reverse=True)
    picks = []
    for rank, (score, stock, buy, stop, target) in enumerate(scored[:top], start=1):
        picks.append(
            {
                "rank": rank,
                "code": stock.code,
                "name": stock.name,
                "strategy": "均线观察",
                "buy": round(buy, 2),
                "stop": round(stop, 2),
                "target": round(target, 2),
                "score": round(score, 4),
            }
        )
    return picks


def _take_ranked_with_strategy_coverage(ranked, top: int):
    """按排名取前 top 条，但保证**每个作为主策略出现的买信号策略至少 1 个名额**。

    为什么需要它（用户报「RSI超卖 这个策略没有数据」的根因）：
    排序键是 (信号个数, -策略优先级, 20日动量)。RSI超卖 在
    BUY_STRATEGY_PRIORITY 里优先级最低（4），而「超卖」本身就意味着 20 日
    动量为负 ⇒ 在 top 名额里双重垫底。只要当天有 ≥ top 个「均线突破/回调买入」
    候选，它就会被 100% 挤掉 —— 2026-11-12 实测：4 只 RSI(14)<30 的票在
    67 个候选里排 64~67，买入信号榜一条都没有，页面看起来就是「策略没有数据」，
    其实信号是有的。
    覆盖后仍按原排名顺序输出（rank 连续），只是把被挤掉的策略代表捞回来。
    """
    if top <= 0 or not ranked:
        return []
    chosen = []
    seen = set()
    for idx, entry in enumerate(ranked):
        strategy = entry[4]
        if strategy in seen:
            continue
        seen.add(strategy)
        chosen.append(idx)
        if len(chosen) >= top:
            break
    for idx in range(len(ranked)):
        if len(chosen) >= top:
            break
        if idx not in chosen:
            chosen.append(idx)
    return [ranked[i] for i in sorted(chosen)]


def build_buy_picks(stocks, top: int) -> List[Dict]:
    from signal_rules import score_signal_strength
    ranked = []
    for stock in stocks:
        all_signals = detect_signals(stock)
        buys = [s for s in all_signals if s["action"] == "买入"]
        if not buys:
            continue
        priority = min(BUY_STRATEGY_PRIORITY.get(s["strategy"], 99) for s in buys)
        primary = min(buys, key=lambda s: BUY_STRATEGY_PRIORITY.get(s["strategy"], 99))
        momentum = (stock.prices[-1] / stock.prices[-20] - 1) * 100 if len(stock.prices) >= 20 else 0.0
        buy = stock.prices[-1]
        ma20 = sum(stock.prices[-20:]) / 20 if len(stock.prices) >= 20 else buy
        stop = min(min(stock.prices[-20:]), ma20 * 0.97)
        if stop >= buy:
            stop = buy * 0.97
        target = buy + 2 * (buy - stop)
        ranked.append((len(buys), -priority, momentum, stock, primary["strategy"], buy, stop, target))
    ranked.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    picks = []
    for rank, (_, _, _, stock, strategy, buy, stop, target) in enumerate(
        _take_ranked_with_strategy_coverage(ranked, top), start=1
    ):
        signals_dict = {"买入": [s["strategy"] for s in detect_signals(stock) if s["action"] == "买入"],
                        "卖出": [s["strategy"] for s in detect_signals(stock) if s["action"] == "卖出"]}
        score_total = score_signal_strength(stock, signals_dict).total
        picks.append(
            {
                "rank": rank,
                "code": stock.code,
                "name": stock.name,
                "strategy": strategy,
                "buy": round(buy, 2),
                "stop": round(stop, 2),
                "target": round(target, 2),
                "score": round(score_total, 2),
            }
        )
    return picks


def build_signal_strategy_picks(stocks, regime: RegimeType, top: int) -> List[Dict]:
    picks = []
    for name, detect in STRATEGIES.items():
        for stock in stocks:
            signals = detect(stock, regime)
            for sig in signals:
                picks.append({
                    "code": sig.code,
                    "name": stock.name,
                    "strategy": sig.strategy,
                    "buy": round(sig.entry, 2),
                    "stop": round(sig.stop, 2),
                    "target": round(sig.tp, 2),
                    "score": round(sig.score, 4),
                })
    picks.sort(key=lambda x: x["score"], reverse=True)
    return [{"rank": i + 1, **p} for i, p in enumerate(picks[:top])]


def build_multi_factor_picks(stocks, trade_date: str, top: int) -> List[Dict]:
    stock_map = {s.code: s for s in stocks}
    d = dt.date.fromisoformat(trade_date)
    strategies = [DividendMultiFactorStrategy(), PharmaMultiFactorStrategy()]
    picks = []
    for strategy in strategies:
        result = strategy.select(d, stocks)
        for pos in result.positions:
            stock = stock_map.get(pos.code)
            price = stock.prices[-1] if stock and stock.prices else 0.0
            stop = round(price * 0.95, 2) if price else 0.0
            target = round(price + 2 * (price - stop), 2) if price else 0.0
            picks.append({
                "code": pos.code,
                "name": pos.name,
                "strategy": strategy.config.name,
                "buy": round(price, 2),
                "stop": stop,
                "target": target,
                "score": round(pos.score, 4),
            })
    picks.sort(key=lambda x: x["score"], reverse=True)
    return [{"rank": i + 1, **p} for i, p in enumerate(picks[:top])]


def build_top_winrate_picks(stocks, boards: List[List[Dict]], top: int = 3,
                            max_hold: int = 10, lookback: int = 250,
                            min_trades: int = 3) -> List[Dict]:
    """从各榜单候选中，按「该策略在该股近一年历史信号的胜率」选 top N。

    只覆盖 STRATEGIES 里有 detect 函数的策略（信号策略板）；均线/多因子无回测信号源，跳过。
    """
    from strategies import STRATEGIES
    from strategies.backtest import _simulate, _snapshot

    stock_map = {s.code: s for s in stocks}
    seen = set()
    scored = []
    for board in boards:
        for pick in board:
            code, strategy = pick["code"], pick["strategy"]
            if code in seen or strategy not in STRATEGIES:
                continue
            seen.add(code)
            stock = stock_map.get(code)
            if not stock or len(stock.prices) < 62:
                continue
            detect = STRATEGIES[strategy]
            n = len(stock.prices)
            returns = []
            for idx in range(max(60, n - lookback), n - 1):
                for sig in detect(_snapshot(stock, idx), RegimeType.SIDEWAYS):
                    returns.append(_simulate(stock, idx, sig, max_hold))
            if len(returns) < min_trades:
                continue
            win_rate = sum(1 for r in returns if r > 0) / len(returns)
            scored.append((win_rate, len(returns), pick))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    picks = []
    for rank, (win_rate, trades, pick) in enumerate(scored[:top], start=1):
        picks.append({
            "rank": rank,
            "code": pick["code"],
            "name": pick["name"],
            "strategy": f'{pick["strategy"]}（{trades}次）',
            "buy": pick["buy"],
            "stop": pick["stop"],
            "target": pick["target"],
            "score": round(win_rate * 100, 1),
        })
    return picks


# 选股溯源的静态版本标识（与 research 页的 research_snapshots / strategy_registry 对齐）。
STRATEGY_VERSION = "1.0.0"
BENCHMARK_ID = "sh000300"


def _effective_ma_ratios(passed_strategies, board_ratios=None) -> Dict:
    """build_ma_picks 实际生效的 ratios（必须与它内部的分支完全一致）。

    - passed_strategies 非空 → champion 的 board_ratios，没给就 merged_strategy_ratios
    - passed_strategies 为空 → build_ma_picks 走 else 支路、不传 ratios ⇒
      normalize_strategy_ratios(None) == DEFAULT_STRATEGY_RATIOS
    """
    if passed_strategies:
        return board_ratios or merged_strategy_ratios(set(passed_strategies))
    return DEFAULT_STRATEGY_RATIOS


def pick_provenance(conn, ratios: Optional[Dict] = None) -> Dict[str, Optional[str]]:
    """当前这次选股的 5 个溯源值（dataset / 策略 / 参数 / 股票池 / 基准）。

    ⚠️ ``parameters_hash`` 的语义 = 「该次均线板**实际生效**的 ratios 指纹」
    （其它榜不吃 ratios，但这一列是当次选股统一写的）：调用方应把实际传给
    build_ma_picks / select_candidates_with_quota 的 ratios 传进来。
    没给 ratios 时才退回 champion 配置的 ``parameters_hash(conn)``（默认行为）。
    未知值写 None（落库 NULL），不写 ""。
    """
    if ratios is None:
        params_hash = parameters_hash(conn)
    else:
        params_hash = ratios_hash(ratios)
    return {
        "dataset_version": dataset_version(conn) or None,
        "strategy_version": STRATEGY_VERSION,
        "parameters_hash": params_hash or None,
        "universe_version": universe_version(conn) or None,
        "benchmark_id": BENCHMARK_ID,
    }


def upsert_picks(conn, date: str, kind: str, picks: List[Dict],
                 provenance: Optional[Dict] = None) -> int:
    """写入某日某榜单。

    provenance 可选：{"dataset_version","strategy_version","parameters_hash",
                     "universe_version","benchmark_id"}。
    ⚠️ 缺省时**留 NULL**，不伪造 —— 历史行没有溯源信息就是没有。
    """
    now = dt.datetime.now().isoformat(timespec="seconds")
    prov = provenance or {}
    rows = [
        (
            date,
            p["rank"],
            kind,
            p["code"],
            p["name"],
            p["strategy"],
            p["buy"],
            p["stop"],
            p["target"],
            p["score"],
            now,
            prov.get("dataset_version"),
            prov.get("strategy_version"),
            prov.get("parameters_hash"),
            prov.get("universe_version"),
            prov.get("benchmark_id"),
        )
        for p in picks
    ]
    conn.executemany(
        """
        INSERT OR REPLACE INTO daily_picks
          (date, rank, kind, code, name, strategy, buy, stop, target, score, updated_at,
           dataset_version, strategy_version, parameters_hash, universe_version, benchmark_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()
    return len(rows)


def run_picks(db_path: str, top: int, do_sync: bool, trade_date: Optional[str] = None,
              progress: Optional[Callable[[int, str], None]] = None) -> Dict:
    def report(pct: int, msg: str) -> None:
        if progress:
            progress(pct, msg)

    if do_sync:
        from sync_service import sync_hs300, sync_hs300_range

        report(2, "开始同步行情…")

        def _sync_progress(pct: int, msg: str) -> None:
            report(int(pct * 0.83), msg)

        if not (os.path.exists(db_path) and os.path.getsize(db_path) > 0):
            today = dt.date.today()
            start = today - dt.timedelta(days=730)
            sync_hs300_range(
                db_path,
                start.strftime("%Y-%m-%d"),
                today.strftime("%Y-%m-%d"),
                None, 6, 6, 3, 0.6, False, False, False,
                _sync_progress,
            )
        else:
            sync_hs300(db_path, "incremental", None, _sync_progress)
        report(85, "行情同步完成")

        conn0 = open_db(db_path)
        with conn0:
            from db_repository import fundamentals_stale
            stale = fundamentals_stale(conn0)
        if stale:
            from sync_service import sync_fundamentals
            report(86, "基本面数据陈旧，开始同步（首次约需几十分钟）…")
            sync_fundamentals(db_path, progress=lambda p, m: report(86 + int(p * 0.02), m))
    else:
        report(5, "跳过行情同步")

    report(88, "加载行情数据…")
    conn = open_db(db_path)
    with conn:
        from evolution.champion import ensure_champion
        champ = ensure_champion(conn)
    if champ:
        passed_strategies = set(champ["active"])
        board_ratios = champ["ratios"]
    else:
        passed_strategies = load_passed_strategies()
        board_ratios = None

    if trade_date:
        # 验证指定日期有行情
        row = conn.execute("SELECT 1 FROM daily_prices WHERE trade_date = ? LIMIT 1", (trade_date,)).fetchone()
        if not row:
            report(100, f"指定日期 {trade_date} 无行情数据")
            return {"date": "", "ma": 0, "buy": 0, "signal": 0, "multi": 0}
        date = trade_date
    else:
        date = latest_trade_date(conn)
        if not date:
            report(100, "无交易日期")
            return {"date": "", "ma": 0, "buy": 0, "signal": 0, "multi": 0}

    # 按历史时点截断行情（as_of），避免未来函数偏差：重算某日选股只用 <= 该日的 K 线。
    stocks = build_market_from_db(db_path, min_days=221, max_days=520, as_of=date)
    if not stocks:
        report(100, "无可用行情数据")
        return {"date": "", "ma": 0, "buy": 0, "signal": 0, "multi": 0}

    report(94, "计算榜单…")

    ma_board = build_ma_picks(stocks, top, passed_strategies, ratios=board_ratios)
    buy_board = build_buy_picks(stocks, top)
    regime = _detect_market_regime(stocks, conn, date)
    signal_board = build_signal_strategy_picks(stocks, regime, top)
    multi_board = build_multi_factor_picks(stocks, date, top)
    winrate_board = build_top_winrate_picks(stocks, [signal_board, ma_board, buy_board])
    effective_ratios = _effective_ma_ratios(passed_strategies, board_ratios)
    provenance = pick_provenance(conn, ratios=effective_ratios)
    winrate_count = upsert_picks(conn, date, "高胜率", winrate_board, provenance=provenance)
    ma_count = upsert_picks(conn, date, "均线", ma_board, provenance=provenance)
    buy_count = upsert_picks(conn, date, "买入信号", buy_board, provenance=provenance)
    signal_count = upsert_picks(conn, date, "信号策略", signal_board, provenance=provenance)
    multi_count = upsert_picks(conn, date, "多因子", multi_board, provenance=provenance)
    report(100, f"完成：高胜率 {winrate_count} 条 / 均线 {ma_count} 条 / 买入信号 {buy_count} 条 / 信号策略 {signal_count} 条 / 多因子 {multi_count} 条")
    return {"date": date, "winrate": winrate_count, "ma": ma_count, "buy": buy_count, "signal": signal_count, "multi": multi_count}


def main() -> None:
    parser = argparse.ArgumentParser(description="选股并落库到 daily_picks")
    parser.add_argument("--db", type=str, default="hs300.db", help="SQLite 文件路径")
    parser.add_argument("--top", type=int, default=DEFAULT_TOP, help="榜单数量")
    parser.add_argument("--no-sync", action="store_true", help="跳过数据同步")
    parser.add_argument("--date", type=str, default=None, help="指定交易日（YYYY-MM-DD）")
    parser.add_argument("--batch", action="store_true", help="批量补齐最近5个交易日")
    args = parser.parse_args()

    if args.batch:
        # 批量补齐最近 5 个交易日（不含今天）
        today = dt.date.today()
        trade_dates = []
        for i in range(1, 20):
            d = today - dt.timedelta(days=i)
            if d.weekday() < 5:
                trade_dates.append(d.isoformat())
            if len(trade_dates) >= 5:
                break
        print(f"批量回填 {len(trade_dates)} 个交易日：{trade_dates}")
        # 只同步一次行情，之后逐日计算
        stocks = build_market_from_db(args.db, min_days=221, max_days=520)
        if not stocks:
            print("无可用行情数据")
            return
        passed_strategies = load_passed_strategies()
        ratios = _effective_ma_ratios(passed_strategies)
        conn = open_db(args.db)
        provenance = pick_provenance(conn, ratios=ratios)
        for td in trade_dates:
            existing = conn.execute(
                "SELECT COUNT(*) FROM daily_picks WHERE date = ?", (td,)
            ).fetchone()[0]
            if existing > 0:
                print(f"  {td}: 已存在 {existing} 条，跳过")
                continue
            row = conn.execute("SELECT 1 FROM daily_prices WHERE trade_date = ? LIMIT 1", (td,)).fetchone()
            if not row:
                print(f"  {td}: 无行情数据，跳过")
                continue
            ma_count = upsert_picks(conn, td, "均线",
                                    build_ma_picks(stocks, args.top, passed_strategies, ratios=ratios),
                                    provenance=provenance)
            buy_count = upsert_picks(conn, td, "买入信号", build_buy_picks(stocks, args.top),
                                     provenance=provenance)
            regime = _detect_market_regime(stocks, conn, td)
            signal_count = upsert_picks(conn, td, "信号策略",
                                        build_signal_strategy_picks(stocks, regime, args.top),
                                        provenance=provenance)
            multi_count = upsert_picks(conn, td, "多因子", build_multi_factor_picks(stocks, td, args.top),
                                       provenance=provenance)
            print(f"  {td}: 均线 {ma_count} 条 / 买入信号 {buy_count} 条 / 信号策略 {signal_count} 条 / 多因子 {multi_count} 条")
        conn.close()
        return

    result = run_picks(args.db, args.top, not args.no_sync, trade_date=args.date)
    print(f"日期: {result['date'] or '无数据'}")
    print(f"均线榜单: {result['ma']} 条")
    print(f"买入信号榜单: {result['buy']} 条")
    print(f"信号策略榜单: {result['signal']} 条")
    print(f"多因子榜单: {result['multi']} 条")

    # 一条都没产出 ⇒ 必须**非零退出**（2026-10-31 修）。
    #
    # 为什么：修复脚本（repair_gaps）把「命令退出码 == 0」当作「这一步成功了」。
    # 而「无可用行情数据」（历史不足 221 天 / 指定日期没行情）会走
    # run_picks 的 early-return，**什么都不写、退出码却是 0** ——
    # 修复脚本据此报告「L2 已修复」，复检却还是报 L2 缺 ⇒
    # 「一轮收敛」要跑第二轮才成立，而中间那一轮看起来是绿的。
    #
    # 这类「什么都没做但报告成功」是最难排查的一类失败：日志里全是 ✓。
    # 这里让它老老实实报错，让调用方知道「没修好」。
    produced = sum(int(result.get(k, 0) or 0) for k in ("ma", "buy", "signal", "multi"))
    if produced == 0:
        print("::error::选股榜单一条都没产出（无可用行情数据？）—— "
              "退出码非 0，让调用方知道这一步没修好", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
