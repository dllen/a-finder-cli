# tests/test_research_metrics.py
"""5 类胜率 + 13 项风险指标。**超额一律以真实指数为基准。"""
import pytest

from research.metrics import (annualized_return, calmar, drawdown_recovery,
                              max_drawdown, portfolio_excess_rate,
                              portfolio_positive_rate, sharpe, sortino,
                              stock_excess_rate, stock_positive_rate)


def test_stock_positive_rate_basic():
    samples = [{"outcome_pct": 0.1}, {"outcome_pct": -0.1},
               {"outcome_pct": 0.2}, {"outcome_pct": 0.0}]
    assert stock_positive_rate(samples) == 0.5


def test_stock_positive_rate_empty_is_none():
    """算不出来就 None —— 禁止用 0 冒充。"""
    assert stock_positive_rate([]) is None


def test_stock_excess_rate_compares_to_benchmark():
    # 股票 +10%，基准 +5% ⇒ 跑赢
    bench = {"2026-01-02": 0.05, "2026-01-03": 0.02}
    dates = ["2026-01-02", "2026-01-03"]
    # 两只股票同一基准收益时：+10% 跑赢、+1% 没跑赢
    rate = stock_excess_rate(
        [{"date": d, "outcome_pct": o} for d, o in zip(dates, (0.10, 0.01))],
        bench,
    )
    assert rate == 0.5


def test_stock_excess_rate_without_benchmark_is_none():
    assert stock_excess_rate([{"date": "2026-01-02", "outcome_pct": 0.1}], {}) is None


def test_portfolio_positive_rate():
    periods = [{"return": 0.01}, {"return": -0.02}, {"return": 0.03}]
    # 指标保留 4 位小数（与 research/oos.py 的 win_rate 一致）
    assert portfolio_positive_rate(periods) == pytest.approx(2 / 3, abs=1e-4)


def test_portfolio_excess_rate():
    periods = [{"return": 0.03, "benchmark_return": 0.01},
               {"return": 0.00, "benchmark_return": 0.01}]
    assert portfolio_excess_rate(periods) == 0.5


def test_max_drawdown_and_recovery():
    series = [100.0, 90.0, 95.0, 110.0]
    dd = max_drawdown(series)
    assert dd["max_drawdown"] == pytest.approx(-0.10)
    assert dd["peak_index"] == 0
    assert dd["trough_index"] == 1


def test_max_drawdown_flat_series_is_zero():
    dd = max_drawdown([100.0, 100.0, 100.0])
    assert dd["max_drawdown"] == 0.0


def test_drawdown_recovery_none_when_not_recovered():
    assert drawdown_recovery([100.0, 90.0, 92.0]) is None


def test_drawdown_recovery_counts_bars():
    # 谷底 index=1，回到前高 index=3 ⇒ 从谷底起需要 2 根 K 线
    assert drawdown_recovery([100.0, 90.0, 95.0, 100.0]) == 2


def test_sharpe_and_sortino_zero_vol_is_none():
    assert sharpe([0.01, 0.01, 0.01]) is None
    assert sortino([0.01, 0.01, 0.01]) is None


def test_sharpe_positive_for_positive_returns():
    assert sharpe([0.01, 0.02, 0.015, 0.03]) > 0


def test_calmar_uses_max_drawdown():
    r = annualized_return([0.01] * 252)
    assert calmar(r, -0.20) == pytest.approx(r / 0.20)


def test_annualized_return_zero_is_zero_and_empty_is_none():
    # 真是 0 就是 0（不是 None）；算不出来（空序列）才是 None。
    assert annualized_return([0.0] * 252) == 0.0
    assert annualized_return([]) is None


def test_sharpe_and_sortino_long_constant_series_is_none():
    # 长常数序列的样本方差会带 ~1e-17 的浮点残差，不能被当成年化波动。
    assert sharpe([0.01] * 252) is None
    assert sharpe([0.01] * 10) is None
    assert sortino([-0.01] * 252) is None


def test_drawdown_recovery_none_when_no_drawdown():
    # 根本没有回撤（max_drawdown == 0）⇒ None，不能报一个「恢复用了 1 根」。
    assert drawdown_recovery([100.0, 100.0]) is None
    assert drawdown_recovery([100.0, 101.0, 102.0]) is None
