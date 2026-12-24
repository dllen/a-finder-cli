# research/metrics.py
"""5 类胜率 + 13 项风险指标（上游文档 §4）。

⚠️ **「超额」一律以真实沪深300 为基准。**
`ma_backtest.py` 用「全部 aligned_stocks 等权均值」当基准，实测与真实指数**方向相反**
（真实 -6.1% vs 等权 +20.4%）⇒ 那个基准不能用于任何超额结论。

⚠️ **算不出来就返回 None**，禁止用 0 冒充（0 只表示「真的是 0」）。

单位契约（全模块统一）：
- 收益一律是**小数**：0.05 = +5%（`outcome_pct` 虽带 `_pct` 也是小数，不是 5.0）。
- `bench_by_date` 是「日期 → **同持有期**基准收益」的小数，不是日收益、不是收盘价。
- `annualized_return` / `sharpe` / `sortino` 默认假设「一期 = 一个交易日」(252)，
  但都接受 `periods_per_year` —— 评估期是 10 日 cohort 时一年只有 25.2 期。
"""
from __future__ import annotations

import math
from typing import Dict, Optional, Sequence

TRADING_DAYS = 252
# 常数序列的样本方差因浮点误差可留下 ~1e-17 的残差；年化后会把
# 「波动为 0」变成天文数字 ⇒ 判零要留容差。
_VOL_EPS = 1e-15


# ---------- 胜率 ----------

def stock_positive_rate(samples: Sequence[Dict]) -> Optional[float]:
    """股票正收益率：被选股票在持有期内收益率 > 0 的比例。

    `outcome_pct` 是小数收益（0.05 = +5%）。
    """
    vals = [s.get("outcome_pct") for s in samples if s.get("outcome_pct") is not None]
    if not vals:
        return None
    return round(sum(1 for v in vals if v > 0) / len(vals), 4)


def stock_excess_rate(samples: Sequence[Dict],
                      bench_by_date: Dict[str, float]) -> Optional[float]:
    """股票超额胜率：同期收益高于基准的比例。

    `outcome_pct` 与 `bench_by_date` 的值都必须是**同持有期**的小数收益
    （0.05 = +5%）；`bench_by_date` 是「日期 → 基准该期收益」，不是日收益、
    也不是收盘价。缺基准的日期直接跳过；一条都缺 ⇒ None。
    """
    wins = total = 0
    for s in samples:
        ret = s.get("outcome_pct")
        bench = bench_by_date.get(str(s.get("date", "")))
        if ret is None or bench is None:
            continue
        total += 1
        if ret > bench:
            wins += 1
    if not total:
        return None
    return round(wins / total, 4)


def portfolio_positive_rate(periods: Sequence[Dict]) -> Optional[float]:
    """组合正收益期比例：非重叠评估期间组合收益 > 0 的比例。

    `return` 是小数收益（0.05 = +5%）。
    """
    vals = [p.get("return") for p in periods if p.get("return") is not None]
    if not vals:
        return None
    return round(sum(1 for v in vals if v > 0) / len(vals), 4)


def portfolio_excess_rate(periods: Sequence[Dict]) -> Optional[float]:
    """组合超额胜率：非重叠期间组合收益超过基准的比例。

    `return` / `benchmark_return` 是同一期间的小数收益（0.05 = +5%）。
    """
    wins = total = 0
    for p in periods:
        r, b = p.get("return"), p.get("benchmark_return")
        if r is None or b is None:
            continue
        total += 1
        if r > b:
            wins += 1
    if not total:
        return None
    return round(wins / total, 4)


# ---------- 风险 ----------

def max_drawdown(series: Sequence[float]) -> Dict:
    """最大回撤（负数表示回撤幅度），附峰/谷位置。"""
    if not series:
        return {"max_drawdown": None, "peak_index": None, "trough_index": None}
    peak = series[0]
    peak_i = 0
    best = 0.0
    best_peak = best_trough = 0
    for i, v in enumerate(series):
        if v > peak:
            peak, peak_i = v, i
        dd = (v / peak - 1.0) if peak else 0.0
        if dd < best:
            best, best_peak, best_trough = dd, peak_i, i
    return {"max_drawdown": round(best, 6),
            "peak_index": best_peak, "trough_index": best_trough}


def drawdown_recovery(series: Sequence[float]) -> Optional[int]:
    """从最深回撤谷底回到前高所需的 K 线数（`j - trough`，不含谷底那根）。

    无回撤（max_drawdown == 0）或空序列 ⇒ None；未恢复 ⇒ None。
    """
    dd = max_drawdown(series)
    if dd["max_drawdown"] is None or dd["max_drawdown"] == 0:
        return None
    trough = dd["trough_index"]
    peak = series[dd["peak_index"]]
    for j in range(trough + 1, len(series)):
        if series[j] >= peak:
            return j - trough
    return None


def annualized_return(returns: Sequence[float],
                      periods_per_year: float = TRADING_DAYS) -> Optional[float]:
    """年化收益（几何）。空序列 / 累计亏损到 0 以下 ⇒ None。

    默认假设「一期 = 一个交易日」（252 期/年）；一期是 10 日 cohort 时
    传 `periods_per_year=25.2`。全零收益是 **0.0**
    （真的没涨没跌），不是 None。不四舍五入（保持与手算公式一致）。
    """
    if not returns:
        return None
    growth = 1.0
    for r in returns:
        growth *= (1.0 + r)
    if growth <= 0:
        return None
    return growth ** (periods_per_year / len(returns)) - 1.0


def _std(xs: Sequence[float]) -> Optional[float]:
    if len(xs) < 2:
        return None
    mean = sum(xs) / len(xs)
    var = sum((x - mean) ** 2 for x in xs) / (len(xs) - 1)
    return math.sqrt(var)


def sharpe(returns: Sequence[float], rf: float = 0.0,
           periods_per_year: float = TRADING_DAYS) -> Optional[float]:
    """年化 Sharpe。波动为 0 ⇒ None。默认假设「一期 = 一个交易日」（252）。

    `returns` 是小数收益；`rf` 是年化无风险利率，每期扣
    `rf / periods_per_year`。
    """
    if len(returns) < 2:
        return None
    sd = _std(returns)
    if not sd or sd <= _VOL_EPS:
        return None
    mean = sum(returns) / len(returns)
    return round((mean - rf / periods_per_year) / sd
                 * math.sqrt(periods_per_year), 4)


def sortino(returns: Sequence[float], rf: float = 0.0,
            periods_per_year: float = TRADING_DAYS) -> Optional[float]:
    """年化 Sortino（只惩罚下行波动）。下行波动为 0 ⇒ None。

    口径：先取 `min(0, r - rf/periods_per_year)` 得到含 0 的下行序列，再取它的**样本 std**
    （n-1），不是教科书的目标半方差 RMS。默认假设「一期 = 一个交易日」（252）；
    `returns` 是小数收益。
    """
    if len(returns) < 2:
        return None
    downside = [min(0.0, r - rf / periods_per_year) for r in returns]
    dd = _std(downside)
    if not dd or dd <= _VOL_EPS:
        return None
    mean = sum(returns) / len(returns)
    return round((mean - rf / periods_per_year) / dd
                 * math.sqrt(periods_per_year), 4)


def calmar(annual_ret: Optional[float], max_dd: Optional[float]) -> Optional[float]:
    """Calmar = 年化收益 / |最大回撤|。回撤为 0 ⇒ None。

    两个入参都是小数（如 0.10 与 -0.20）。
    """
    if annual_ret is None or not max_dd:
        return None
    return round(annual_ret / abs(max_dd), 4)
