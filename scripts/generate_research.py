#!/usr/bin/env python3
"""生成策略研究快照 site/data/research.json。

用法：
    python3 scripts/generate_research.py --db hs300.db --out site/data/research.json

产物是**策略级评估快照**（不是日更）：研究指标是慢变量。
Flask 的 /research 与静态站的 /research.html 读**同一份**文件 ⇒ 不会漂移。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import sqlite3
import sys
from pathlib import Path

# ⚠️ 必须有 sys.path 兜底（CI 用 `python3 scripts/xxx.py` 调用）
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from research import thresholds as T          # noqa: E402
from research.gates import evaluate_gates      # noqa: E402
from research.loader import load_all          # noqa: E402
from research.metrics import (annualized_return, calmar, max_drawdown,  # noqa: E402
                              drawdown_recovery, portfolio_excess_rate,
                              portfolio_positive_rate, sharpe, sortino,
                              stock_excess_rate, stock_positive_rate)
from research.oos import assign_period, by_regime, by_year  # noqa: E402
from research.factors import dead_weight_share       # noqa: E402
from research.registry import STRATEGIES, resolve  # noqa: E402
from research.scoring import score_all        # noqa: E402
from research.states import derive_state      # noqa: E402

SCHEMA_VERSION = "1.0"
BENCHMARK_ID = "sh000300"


def factor_sets() -> Dict[str, list]:
    """多因子策略 id → 其 FactorConfig 列表。

    用于**常量（死）因子检测** —— 见 research/factors.py。
    ⚠️ 必须用策略自己的 FactorConfig（含真实的 weight 与 get_value），
    不能自己另列一份因子名单 —— 那会与代码漂移。

    ⚠️ 只覆盖 **2 个**多因子策略：「林园多因子」没有 FactorConfig ——
    `MULTI_FACTOR_STRATEGIES` 里的 `linyuan` 是 LinYuanRunner（规则选股器），
    不是因子列表，天然没有死因子可检。
    只捕 ImportError（模块不存在/未安装）；语法错误等其他异常直接抛出，
    不静默吞掉。
    """
    out: Dict[str, list] = {}
    try:
        from strategies.dividend_multi_factor import DIVIDEND_FACTORS
    except ImportError:
        pass
    else:
        out["dividend_lowvol_defensive"] = DIVIDEND_FACTORS
    try:
        from strategies.pharma_multi_factor import PHARMA_FACTORS
    except ImportError:
        pass
    else:
        out["pharma_quality_value"] = PHARMA_FACTORS
    return out


HOLDING_DAYS = 10                       # = T.EMBARGO_DAYS = evolution/labeling.MAX_HOLD
PERIODS_PER_YEAR = 252 / HOLDING_DAYS   # 25.2：一个「期」= 一个 10 日 cohort


def _index_close(benchmark):
    """[(date, close)] → {date: close}。"""
    return {d: c for d, c in benchmark}


def _bench_return(close_by_date, start, end):
    """同持有期的基准收益 = 指数在 [start, end] 的涨跌。

    ⚠️ 必须用**同一个持有窗口**：outcome_pct 是 10 日持有期收益，
    拿它与「当天指数日收益」比会把超额胜率抬到接近 100%。
    exit_date 缺失或指数缺该日 ⇒ None（跳过，不当 0）。
    """
    if not start or not end:
        return None
    a = close_by_date.get(start)
    b = close_by_date.get(end)
    if a is None or b is None or not a:
        return None
    return b / a - 1.0


def _cohort_exit_date(close_by_date, start):
    """cohort 首日之后第 HOLDING_DAYS 个**指数交易日**（空 cohort 的基准终点）。

    指数数据来自全量 index_prices（可取到 HOLDOUT_TO 之后），所以末 cohort
    也能拿到完整的 10 日窗口。找不到（数据不够）→ None。
    """
    dates = sorted(close_by_date)
    try:
        p = dates.index(start)
    except ValueError:
        return None
    j = p + HOLDING_DAYS
    return dates[j] if j < len(dates) else None


def _expected_holdout_days():
    """准封存期**应有**的交易日（独立交易日历，不是「库里有的日期」）。

    ⚠️ 只遍历 ctx.daily_coverage（= 库里有的日期）会把**整天漏抓**的那天
    当成不存在 ⇒ data_quality 仍 PASS、也无 warning。必须拿真实交易日历做基准。
    日历不可用 → []（调用方退回「库里有的日期」旧口径）。
    """
    try:
        from market_calendar import trading_days
        return trading_days(dt.date.fromisoformat(T.HOLDOUT_FROM),
                            dt.date.fromisoformat(T.HOLDOUT_TO))
    except Exception:
        return []


def _periods(samples, close_by_date, holdout_calendar):
    """非重叠评估期（cohort）：每 HOLDING_DAYS 个交易日一段。

    每期：from / to / return / benchmark_return / n
      return           = 该 cohort 内所有已判定样本 outcome_pct 的均值
      benchmark_return = 该 cohort 内样本「同持有期指数收益」的均值

    ⚠️ `holdout_calendar` 必须是**准封存期的交易日历**（`daily_coverage` 的 key，
    所有策略共享），不是「该策略有 holdout 样本的日期」—— 后者会让 cohort
    横跨 > HOLDING_DAYS 个交易日，年化/Sharpe/Sortino 的 25.2 期/年就失真了。

    ⚠️ **没有样本的 cohort 也要产出**（`return=0.0, n=0` = 空仓 0 收益），
    不能跳过 —— 跳过等于把它从时间里删掉，2 个非空期会被
    当成「半年」再按 25.2 期/年放大。年化/Sharpe/Sortino 的期数 = 全部
    日历 cohort 数（而不是非空期数）。

    空 cohort 的 `benchmark_return` 取**同一持有窗口**的指数涨跌：
    cohort 首日 → 该日之后第 HOLDING_DAYS 个**指数交易日**（用 close_by_date 的
    全量指数日期，可超出 HOLDOUT_TO）。不能用 holdout 日历的末尾截断 ——
    49 天 / 10 的最后一段只有 9 天，基准会少算一天。
    这样 h_bret 与 h_ret 期数对齐 ⇒ annual_excess / portfolio_excess_rate
    的分母 = 全部日历 cohort 数。
    """
    by_date = {}
    for s in samples:
        by_date.setdefault(s.date, []).append(s)
    dates = sorted(holdout_calendar)
    periods = []
    for i in range(0, len(dates), HOLDING_DAYS):
        cohort = dates[i:i + HOLDING_DAYS]
        rows = [s for d in cohort for s in by_date.get(d, [])
                if s.outcome_pct is not None]
        if not rows:
            exit_date = _cohort_exit_date(close_by_date, cohort[0])
            bench = _bench_return(close_by_date, cohort[0], exit_date)
            periods.append({"from": cohort[0], "to": cohort[-1],
                            "return": 0.0, "benchmark_return": bench, "n": 0})
            continue
        brets = [_bench_return(close_by_date, s.date, s.exit_date) for s in rows]
        brets = [b for b in brets if b is not None]
        periods.append({
            "from": cohort[0], "to": cohort[-1],
            "return": sum(s.outcome_pct for s in rows) / len(rows),
            "benchmark_return": (sum(brets) / len(brets)) if brets else None,
            "n": len(rows),
        })
    return periods


def _stock_excess(samples, close_by_date):
    """股票超额胜率：outcome_pct > 同持有期指数收益 的比例（复用 metrics 实现）。

    同一天的不同样本可能有不同的 exit_date（基准窗口不同）⇒ 用样本序号做 key，
    不能按日期直接映射。
    """
    rows, bench = [], {}
    for i, s in enumerate(samples):
        if s.outcome_pct is None:
            continue
        b = _bench_return(close_by_date, s.date, s.exit_date)
        if b is None:
            continue
        key = str(i)
        rows.append({"date": key, "outcome_pct": s.outcome_pct})
        bench[key] = b
    return stock_excess_rate(rows, bench)


def _mean_excess(samples, close_by_date):
    """平均超额收益 = mean(outcome_pct) − mean(同持有期基准收益)。"""
    rets, brets = [], []
    for s in samples:
        if s.outcome_pct is None:
            continue
        b = _bench_return(close_by_date, s.date, s.exit_date)
        if b is None:
            continue
        rets.append(s.outcome_pct)
        brets.append(b)
    if not rets:
        return None
    return round(sum(rets) / len(rets) - sum(brets) / len(brets), 6)


def _excess_by_year(samples, close_by_date):
    """按年（**全部已判定样本**，含 embargo 带里 assign_period→out 的）分组 →
    {year: mean(outcome) − mean(同持有期基准)}。"""
    groups = {}
    for s in samples:
        groups.setdefault(s.date[:4], []).append(s)
    out = {}
    for year, group in sorted(groups.items()):
        v = _mean_excess(group, close_by_date)
        if v is not None:
            out[year] = v
    return out


def _worst_year_excess(samples, close_by_date):
    """gate 3 子项：全部已判定样本（dev+holdout，及 embargo 带 out 段）按年分组，取最差年份的超额。

    ⚠️ 不能只看 holdout —— 准封存期只有 2026 一年（2026-09-08~11-23），
    只看 holdout 的话 worst_year_excess 恒等于 holdout.excess，gate 3 的
    FAIL 就只是 gate 2 的影子，根本没测「跨年份」。
    """
    vals = _excess_by_year(samples, close_by_date)
    return min(vals.values()) if vals else None


def _excess_without_top1(samples, close_by_date):
    """gate 3 子项：去掉 outcome_pct 最大的那 1 个样本后，重算 mean excess。"""
    with_outcome = [s for s in samples if s.outcome_pct is not None]
    if not with_outcome:
        return None
    top_i = max(range(len(with_outcome)),
                key=lambda i: with_outcome[i].outcome_pct)
    rest = with_outcome[:top_i] + with_outcome[top_i + 1:]
    return _mean_excess(rest, close_by_date) if rest else None


def _turnover_cost(portfolio_by_date, commission=0.00025, stamp=0.001, slippage=0.001):
    """单边换手率与交易成本（按调仓日平均）。

    ⚠️ **已知近似**：成本用的是**当前**费率回填全部历史 ——
    上游文档 §5.4 明确说「使用按交易日期生效的佣金、印花税、过户费等参数，
    不将当前费率回填全部历史年份」。⇒ 必须在页面上标注这个口径。
    """
    dates = sorted(portfolio_by_date or {})
    turns, costs = [], []
    for prev, cur in zip(dates, dates[1:]):
        held_prev = set(portfolio_by_date[prev])
        held_now = set(portfolio_by_date[cur])
        if not held_prev or not held_now:
            continue
        sold = held_prev - held_now
        bought = held_now - held_prev
        turn = (len(sold) + len(bought)) / 2.0 / len(held_prev)
        sold_ratio = len(sold) / len(held_prev)
        turns.append(turn)
        costs.append(turn * (commission + slippage) + sold_ratio * stamp)
    if not turns:
        return None, None
    return round(sum(turns) / len(turns), 4), round(sum(costs) / len(costs), 6)


def _code_version() -> str:
    import subprocess
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(Path(__file__).resolve().parent.parent),
            stderr=subprocess.DEVNULL).decode().strip()
    except Exception:
        return "unknown"


def _dataset_version(conn) -> str:
    from db_repository import dataset_version
    return dataset_version(conn)


def _data_quality(ctx, holdout_calendar):
    """准封存期数据质量（gate 1）⇒ (ok, missing_holdout_days)。

    只看**准封存期窗口内** 的日期：窗口内出现 < MIN_UNIVERSE_COVERAGE 只的日期、
    或复权口径混用日期、或应有交易日整天缺失 ⇒ data_quality_ok=False ⇒ gate 1
    FAIL ⇒ 所有策略排除出排名。窗口外的数据问题不影响本期的样本外结论
    （只进 data_warnings）。
    """
    # ⚠️ 只遍历 ctx.daily_coverage（= 库里有的日期）会把**整天漏抓**的那天
    # 当成不存在 ⇒ data_quality 仍 PASS、也无 warning。必须拿**独立交易日历**
    # 做基准找缺失日（限制在已有日期的跨度内 —— 合成 fixture 的日历不是真实
    # 交易日历时，跨度外的日期不参与比较）。
    expected_holdout_days = _expected_holdout_days()
    missing_holdout_days = []
    if expected_holdout_days and holdout_calendar:
        lo, hi = holdout_calendar[0], holdout_calendar[-1]
        missing_holdout_days = [d for d in expected_holdout_days
                                if lo <= d <= hi and d not in ctx.daily_coverage]

    holdout_coverage = [cnt for d, cnt in ctx.daily_coverage.items()
                        if T.HOLDOUT_FROM <= d <= T.HOLDOUT_TO]
    ok = (
        bool(holdout_coverage)     # 空窗口 ≠ 质量好
        and all(cnt >= T.MIN_UNIVERSE_COVERAGE for cnt in holdout_coverage)
        and not missing_holdout_days   # 整天缺失 ≠ 没有缺口
        and not any(T.HOLDOUT_FROM <= d <= T.HOLDOUT_TO
                    for d in ctx.adj_basis_mixed_dates))
    return ok, missing_holdout_days


def _strategy_facts(d, samples, ctx, close_by_date, holdout_calendar,
                    data_quality_ok, fsets):
    """一个策略的全部中间结果 —— 一次算完；`_strategy_payload` 只做格式化。

    （2026-12-24 重构：以前 build_payload 一个 358 行的函数里把 dev/holdout、
    by_year/by_regime、dead_weight_share 各算两遍。）
    """
    dev = [s for s in samples if assign_period(s.date) == "dev"]
    holdout = [s for s in samples if assign_period(s.date) == "holdout"]

    holdout_excess = _mean_excess(holdout, close_by_date)
    # gate 2：样本太少 = 还不能判。oos_validated / oos_failed 都不能成立。
    enough_samples = len(holdout) >= T.MIN_GATE_SAMPLES
    gate_excess = holdout_excess if enough_samples else None

    # 只有「有 holdout 样本」的策略才谈得上评估期；一行样本都没有 ⇒
    # 仍是 None（不可得），不能拿 5 个空仓 0 收益期假装「年化 0%」。
    if holdout:
        periods = _periods(holdout, close_by_date, holdout_calendar)
        period_rets = [p["return"] for p in periods]
    else:
        periods, period_rets = [], []
    if period_rets:
        series = [1.0]
        for r in period_rets:
            series.append(series[-1] * (1.0 + r))
        dd = max_drawdown(series)
    else:
        series = []
        dd = {"max_drawdown": None, "peak_index": None, "trough_index": None}
    holdout_sharpe = sharpe(period_rets, periods_per_year=PERIODS_PER_YEAR)
    annual_vol = None
    if len(period_rets) >= 2:
        mean_ret = sum(period_rets) / len(period_rets)
        var = sum((x - mean_ret) ** 2 for x in period_rets) / (len(period_rets) - 1)
        annual_vol = round(math.sqrt(var) * math.sqrt(PERIODS_PER_YEAR), 4)

    # 回撤恢复天数：区分「结果型 None」与「数据不可得」——
    # spec §7.3 说未恢复记 null 并标「未恢复」，但 scoring 把 None 当不可得
    # （会扣 coverage、把人踢出覆盖组）。⇒ 未恢复给一个可排序哨兵
    # （观察到的期数 = 至今未恢复，越大越差），输出仍是 null + recovery_status。
    # ⚠️ 单位：drawdown_recovery 返回的是 **cohort 步数**（每步 = 10 个交易日），
    # spec §7.3 要「交易日数」⇒ 这里 × HOLDING_DAYS（末段可能不足 10 日，约数）。
    rec = drawdown_recovery(series)
    if rec is not None:
        recovery_status, recovery_days = "已恢复", rec * HOLDING_DAYS
    elif dd["max_drawdown"] is not None and dd["max_drawdown"] < 0:
        recovery_status, recovery_days = "未恢复", (len(series) - 1) * HOLDING_DAYS
    elif dd["max_drawdown"] == 0:
        recovery_status, recovery_days = "无回撤", 0
    else:
        recovery_status, recovery_days = "不可得", None

    turn, cost = _turnover_cost(ctx.portfolios.get(d.strategy_id, {}))

    year_rows = by_year([{"date": s.date, "win": s.win} for s in holdout])
    regime_rows = by_regime([{"date": s.date, "win": s.win} for s in holdout],
                             ctx.regime_by_date)

    # gate 3: 分年份的最差超额（**全样本 dev+holdout**）+ 剔除 top1 样本后的
    # holdout 超额。样本不足（< MIN_GATE_SAMPLES）⇒ 两项都给 None（UNAVAILABLE）——
    # 「样本不足 ≠ 不过」要一条规则贯穿 gate2 / gate3 / state。
    if enough_samples:
        worst_year_excess = _worst_year_excess(samples, close_by_date)
        excess_without_top1 = _excess_without_top1(holdout, close_by_date)
    else:
        worst_year_excess = excess_without_top1 = None

    m = {
        "oos_excess": holdout_excess,
        "oos_sharpe": holdout_sharpe,
        "year_win_rate": (sum(r["win_rate"] for r in year_rows) / len(year_rows))
                         if year_rows and all(r["win_rate"] is not None for r in year_rows) else None,
        "regime_win_rate": (sum(r["win_rate"] for r in regime_rows) / len(regime_rows))
                           if regime_rows and all(r["win_rate"] is not None for r in regime_rows) else None,
        "max_drawdown": dd["max_drawdown"],
        "sortino": sortino(period_rets, periods_per_year=PERIODS_PER_YEAR),
        "annual_vol": annual_vol,
        "recovery_days": recovery_days,
        "recovery_status": recovery_status,
        "turnover": turn,
        "cost": cost,
        "capacity": None,
    }

    # ---- 常量（死）因子检测 ----
    dead_factors = {}
    fs = fsets.get(d.strategy_id)
    if fs:
        dead_factors = dead_weight_share(fs, ctx.stocks)

    # ---- 状态 ----
    live = [s for s in samples if s.source == "live"]
    live_judged = [s for s in live if s.win is not None]
    wins = sum(1 for s in live_judged if s.win)
    win_rate = round(wins / len(live_judged), 4) if live_judged else None
    # 晋升基线 = 开发期胜率（有 dev 样本时）。没有 ⇒ None ⇒ 不做基线衰减判断。
    dev_judged = [s for s in dev if s.win is not None]
    dev_win_rate = (round(sum(1 for s in dev_judged if s.win) / len(dev_judged), 4)
                    if dev_judged else None)
    st = derive_state({
        "registered": True,
        "backtested": bool(samples),
        "oos_validated": (enough_samples and bool(holdout)
                          and holdout_excess is not None and holdout_excess > 0),
        "oos_failed": (enough_samples and holdout_excess is not None
                       and holdout_excess <= 0),
        "live_samples": len(live),
        "live_judged": len(live_judged),
        "live_win_rate": win_rate,
        "active": d.display_name in ctx.active_strategies,
        "degraded": False,
        "data_anomaly": False,
        "min_live": T.ROLLBACK_MIN_LIVE,
        "rollback_drop": T.ROLLBACK_DROP,
        "promotion_win_rate": dev_win_rate,
        "oos_excess": holdout_excess,
        "oos_threshold": T.OOS_THRESHOLD,
    })

    # ---- 门槛 ----
    # data_quality_ok 由数据推导（只看准封存期窗口内，见 _data_quality）。
    # anomaly 一期仍写死 False：没有可自动判定的「未解释重大异常」，
    # 人工复核后标 False（若将来加异常检测，在这里接）。
    gr = evaluate_gates({
        "fundamental_strategy": d.source == "multi_factor",
        "data_quality_ok": data_quality_ok,
        "oos_excess": gate_excess,
        "oos_threshold": T.OOS_THRESHOLD,
        "worst_year_excess": worst_year_excess,
        "excess_without_top1": excess_without_top1,
        "param_robust": None,
        "turnover": turn,
        "turnover_limit": T.TURNOVER_LIMIT,
        "capacity": None,
        "anomaly": False,
    })

    return {
        "samples": samples, "dev": dev, "holdout": holdout,
        "periods": periods, "period_rets": period_rets,
        "year_rows": year_rows, "regime_rows": regime_rows,
        "metrics": m, "dead_factors": dead_factors, "state": st, "gates": gr,
    }


def _strategy_payload(d, facts, sc, close_by_date):
    """组装单个策略的输出 dict（只格式化；指标已在 _strategy_facts 算过）。"""
    sid = d.strategy_id
    samples = facts["samples"]
    dev_samples = facts["dev"]
    holdout_samples = facts["holdout"]
    m = facts["metrics"]
    st = facts["state"]
    gr = facts["gates"]
    dead_factors = facts["dead_factors"]
    h_periods, h_rets = facts["periods"], facts["period_rets"]
    h_brets = [p["benchmark_return"] for p in h_periods
               if p.get("benchmark_return") is not None]
    h_ann = annualized_return(h_rets, PERIODS_PER_YEAR)
    h_bann = annualized_return(h_brets, PERIODS_PER_YEAR)
    # h_brets 已跳过 benchmark_return=None 的空仓期 ⇒ 期数可能与 h_rets 不同；
    # 两个年化基于不同的期数不能相减 ⇒ 期数对不上时 annual_excess 给 None。
    annual_excess = (None if h_ann is None or h_bann is None
                     or len(h_brets) != len(h_rets)
                     else round(h_ann - h_bann, 4))
    empty_periods = sum(1 for p in h_periods if p["n"] == 0)

    return {
        "strategy_id": sid,
        "display_name": d.display_name,
        "family": d.family,
        "raw_name_variants": sorted({s.strategy for s in samples}),
        "state": st.state,
        "state_reason": st.reason,
        "state_evidence": st.evidence,
        "sample": {
            "live": sum(1 for s in samples if s.source == "live"),
            "replay": sum(1 for s in samples if s.source == "replay"),
            "judged": len(samples),
            "since": min((s.date for s in samples), default=None),
            "until": max((s.date for s in samples), default=None),
        },
        "gates": [{"id": g.id, "result": g.result, "reason": g.reason,
                   "needs": g.needs, "unavailable_sub": g.unavailable_sub,
                   "evidence": g.evidence} for g in gr.gates],
        "gate_summary": gr.summary(),
        "score": {
            # coverage==0 ⇒ 所有维度都没有可用子项，total 只是 W×0 的假 0。
            # 输出 None（页面渲染为「不可得 + 原因」），不能用 0 分冒充。
            "total": None if sc["coverage"] == 0 else sc["total"],
            "coverage": sc["coverage"],
            "coverage_group": sc["coverage_group"],
            # coverage==0 的策略没有有效总分；按 0 分算出的组内排名同样
            # 是伪排名（页面会显示「不可得」却还挂着「排名 1」）⇒ None。
            # 门槛不通过（eligible=false）同理：**不进排名**（spec §8.3 第 1 条）。
            # score_all 已按 eligible 过滤，这里再兜一层，保证产物里线上
            # 永远不可能出现「ineligible 却带数字 rank」。
            "rank": (None if sc["coverage"] == 0 or not gr.eligible
                     else sc.get("rank")),
            "dimensions": sc["dimensions"],
        },
        "win_rates": {
            "stock_positive": stock_positive_rate(
                [{"outcome_pct": s.outcome_pct} for s in holdout_samples]),
            "stock_excess": _stock_excess(holdout_samples, close_by_date),
            "portfolio_positive_period": portfolio_positive_rate(h_periods),
            "portfolio_excess": portfolio_excess_rate(h_periods),
            "probability_calibration": None,
            "calibration_note": "不可得：无预测模型（上游文档 §8，第二期）",
            "n_periods": len(h_periods),
        },
        "risk": {
            "annual_return": h_ann,
            "annual_excess": annual_excess,
            "max_drawdown": m["max_drawdown"],
            "annual_vol": m["annual_vol"],
            "sharpe": m["oos_sharpe"],
            "sortino": m["sortino"],
            "calmar": calmar(h_ann, m["max_drawdown"]),
            "turnover": m["turnover"],
            "cost": m["cost"],
            "cost_note": ("按**当前**费率回填历史（已知近似，上游 §5.4 要求按日期生效费率）"
                          if m["cost"] is not None else None),
            "capacity": None,
            "capacity_note": "不可得：无市值字段",
            "worst_year": None,
            # spec §7.3：未恢复记 null 并标状态；评分用的哨兵不外露。
            "drawdown_recovery_days": (
                m["recovery_days"] if m["recovery_status"] in ("已恢复", "无回撤")
                else None),
            "recovery_status": m["recovery_status"],
            "drawdown_recovery_days_note": (
                "约：cohort 期数 × %d 个交易日（末段 cohort 可能不足 %d 日）"
                % (HOLDING_DAYS, HOLDING_DAYS)),
        },
        "oos": {
            "dev": {"n": len(dev_samples)},
            "holdout": {"n": len(holdout_samples),
                        "excess": m["oos_excess"],
                        "sharpe": m["oos_sharpe"]},
            "by_year": facts["year_rows"],
            "by_regime": facts["regime_rows"],
            "by_industry": None,
            "by_industry_note": "不可得：行业分类 0/331",
        },
        "dead_factors": dead_factors,
        "caveats": ([
            "基本面因子为 2026-10-25 单日快照，准封存区间内未更新 ⇒ 样本外结论降级"
        ] if d.source == "multi_factor" else []) + ([
            "评估期按准封存期交易日历每 %d 个交易日切段（共 %d 期）；"
            "无样本的 %d 期按空仓 0 收益计入，空仓期不算正收益期"
            % (HOLDING_DAYS, len(h_periods), empty_periods)
        ] if h_periods else []) + (
            ["%s" % dead_factors["note"]] if dead_factors.get("note") else []),
    }


def build_payload(db_path: str) -> dict:
    """组装 research.json 的内容。**纯计算，不写文件。**"""
    ctx = load_all(db_path)
    close_by_date = _index_close(ctx.benchmark)

    # 准封存期的**统一交易日历**：所有策略共享同一套 cohort 边界。
    # ⚠️ 不能用「该策略有 holdout 样本的日期」—— 某策略只在日历的部分日期有样本时，
    # cohort 会横跨 > HOLDING_DAYS 个交易日（真实库实测最长 36 天），
    # 年化/Sortino/组合胜率按 25.2 期/年就失真了。
    # ctx.daily_coverage 的 key 就是 daily_prices.trade_date。
    holdout_calendar = sorted(
        d for d in ctx.daily_coverage if T.HOLDOUT_FROM <= d <= T.HOLDOUT_TO)
    data_quality_ok, missing_holdout_days = _data_quality(ctx, holdout_calendar)

    # ---- 按规范策略聚合样本 ----
    by_sid = {}
    for s in ctx.samples:
        d = resolve(s.strategy)
        if d is None:
            continue
        by_sid.setdefault(d.strategy_id, []).append(s)

    # ---- 逐策略算指标（一次算完；组装循环只做格式化） ----
    fsets = factor_sets()
    facts_by_sid = {
        d.strategy_id: _strategy_facts(
            d, by_sid.get(d.strategy_id, []), ctx, close_by_date,
            holdout_calendar, data_quality_ok, fsets)
        for d in STRATEGIES
    }
    metrics_by_sid = {sid: f["metrics"] for sid, f in facts_by_sid.items()}
    raw_by_subitem = {
        k: {sid: f["metrics"].get(k) for sid, f in facts_by_sid.items()}
        for k in ("oos_excess", "oos_sharpe", "year_win_rate", "regime_win_rate",
                  "max_drawdown", "sortino", "recovery_days", "turnover", "cost",
                  "capacity")
    }

    # ---- 打分 ----
    # spec §8.3 第 1 条：**先按门槛** —— 只有 eligible=true 的策略才进排名。
    # 门槛不通过的策略仍保留总分/覆盖度（失败策略保留记录，§13.8），但不占名次。
    eligible_by_sid = {sid: f["gates"].eligible for sid, f in facts_by_sid.items()}
    sample_counts = {sid: len(f["samples"]) for sid, f in facts_by_sid.items()}
    scores = score_all(metrics_by_sid, raw_by_subitem, eligible=eligible_by_sid,
                       sample_counts=sample_counts)

    # ---- 组装 ----
    strategies = [_strategy_payload(d, facts_by_sid[d.strategy_id],
                                    scores[d.strategy_id], close_by_date)
                  for d in STRATEGIES]

    warnings = []
    for date, cnt in sorted(ctx.daily_coverage.items()):
        if cnt < T.MIN_UNIVERSE_COVERAGE:
            warnings.append({"date": date, "issue": "行情不完整：%d/%d 只"
                             % (cnt, T.MIN_UNIVERSE_COVERAGE)})
    for date in missing_holdout_days:
        warnings.append({"date": date,
                         "issue": "行情缺失：准封存期应有交易日但整天无数据"})
    for date in ctx.adj_basis_mixed_dates:
        warnings.append({"date": date, "issue": "复权口径混用（none + qfq）"})
    for w in getattr(ctx, "warnings", []) or []:
        warnings.append({"date": w.get("date") or ctx.data_through,
                         "issue": w.get("issue", "")})
    # 常量（死）因子：全局警告（逐策略 caveat 已在 _strategy_payload）
    for d in STRATEGIES:
        dd = facts_by_sid[d.strategy_id]["dead_factors"]
        if dd.get("dead"):
            warnings.append({
                "date": ctx.data_through,
                "issue": "%s：%s" % (d.display_name, dd["note"]),
            })

    judged_dates_all = sorted({s.date for s in ctx.samples if s.win is not None})
    # 没有已判定样本时不能谎报一个日期（旧 default=HOLDOUT_TO ⇒ 空库/只有
    # dev 样本的快照也报 2026-11-23）⇒ None（页面渲染 —）。
    as_of = max((d for d in judged_dates_all if T.HOLDOUT_FROM <= d <= T.HOLDOUT_TO),
                default=None)

    # 计划骨架里这里是 ""，但 `_dataset_version()` 已经写好且快照的
    # dataset_version 列 / 页面「数据版本」都要它 ⇒ 接上（不再留空）。
    _conn = sqlite3.connect(db_path)
    try:
        dataset_version = _dataset_version(_conn)
    finally:
        _conn.close()

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "as_of_date": as_of,
        "data_through": ctx.data_through,
        "dataset_version": dataset_version,
        "code_version": _code_version(),
        "config_version": T.CONFIG_VERSION,
        "benchmark": {"id": BENCHMARK_ID, "name": "沪深300", "source": "tencent_index"},
        "oos_split": {
            "dev": {"from": T.DEV_FROM, "to": T.DEV_TO},
            "holdout": {"from": T.HOLDOUT_FROM, "to": T.HOLDOUT_TO},
            "embargo_days": T.EMBARGO_DAYS,
            "caveat": "策略代码自 2026-09-08 起未改动；期间配额被进化机制调整"
                      "（strategy_config v1→v2）",
        },
        "max_possible_coverage": T.MAX_POSSIBLE_COVERAGE,
        "data_warnings": warnings,
        "strategies": strategies,
    }


def _snapshot_id(payload: dict) -> str:
    """快照内容指纹 = sha256(payload)[:16]，但**排除 generated_at**（墙钟）。

    ⚠️ 不排除的话：同一份数据 + 同一份代码，每跑一次 generated_at 都不同
    ⇒ 每次都是新 snapshot_id ⇒ 审计表被「同结果」的重复行灌满。
    """
    body = {k: v for k, v in payload.items() if k != "generated_at"}
    blob = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]


def generate(db_path: str, out_path: str) -> int:
    # ⚠️ fail-closed：--db 不存在时 open_db 会**建一个空库**并成功写出
    # 「21 个策略全不可得」的快照（rc=0）⇒ a-finder.sh 的 `if ! run_py`
    # 永远不触发。库缺失 / 库里没有行情 ⇒ 直接非 0。
    if not Path(db_path).is_file():
        print("ERROR: 数据库不存在：%s" % db_path, file=sys.stderr)
        return 2
    payload = build_payload(db_path)
    if not payload.get("data_through"):
        print("ERROR: 库里没有行情数据（daily_prices 为空）—— 拒绝写研究快照",
              file=sys.stderr)
        return 2
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    out.write_text(text, encoding="utf-8")

    snapshot_id = _snapshot_id(payload)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT OR REPLACE INTO research_snapshots "
            "(snapshot_id, as_of_date, data_through, dataset_version, code_version,"
            " config_version, benchmark_id, payload, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            # as_of_date 列是 NOT NULL；无已判定样本时 payload 里是 None ⇒ 落库用 ""
            (snapshot_id, payload["as_of_date"] or "", payload["data_through"],
             payload["dataset_version"], payload["code_version"],
             payload["config_version"], BENCHMARK_ID, text,
             dt.datetime.now().isoformat(timespec="seconds")))
        conn.commit()
    finally:
        conn.close()
    print("写出 %s（%d 个策略，as_of=%s）" % (out, len(payload["strategies"]),
                                             payload["as_of_date"]))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="生成策略研究快照")
    ap.add_argument("--db", default="hs300.db")
    ap.add_argument("--out", default="site/data/research.json")
    args = ap.parse_args()
    return generate(args.db, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
