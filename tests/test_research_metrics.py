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
    assert portfolio_positive_rate(periods) == 0.6667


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


def test_annualized_return_compounds_geometrically():
    # 252 期、每期 1% ⇒ 1.01**252 - 1（不是 0、不是单利）。
    assert annualized_return([0.01] * 252) == pytest.approx(
        1.01 ** 252 - 1, abs=1e-12)
    # 单值序列也会年化：1 期 1% ⇒ 1.01**252 - 1。
    assert annualized_return([0.01]) == pytest.approx(
        1.01 ** 252 - 1, abs=1e-12)


def test_annualized_return_total_loss_is_none():
    assert annualized_return([-1.0, 0.05]) is None


def test_annualized_return_accepts_periods_per_year():
    """一期是一个 10 日 cohort ⇒ 一年 25.2 期，不是 252 期。"""
    assert annualized_return([0.01] * 25, periods_per_year=25.2) == pytest.approx(
        1.01 ** 25.2 - 1)
    # 默认参数不能变：仍是「一期 = 一个交易日」。
    assert annualized_return([0.01] * 25) == pytest.approx(1.01 ** 252 - 1)


def test_sharpe_and_sortino_accept_periods_per_year():
    import math

    r = [0.01, 0.02, 0.015, 0.03]
    mean = sum(r) / len(r)
    sd = math.sqrt(sum((x - mean) ** 2 for x in r) / (len(r) - 1))
    assert sharpe(r, periods_per_year=25.2) == pytest.approx(
        round(mean / sd * math.sqrt(25.2), 4))
    s = [-0.02, 0.01, 0.03, -0.01]
    smean = sum(s) / len(s)
    downside = [min(0.0, x) for x in s]
    dmean = sum(downside) / len(downside)
    dsd = math.sqrt(sum((x - dmean) ** 2 for x in downside) / (len(downside) - 1))
    assert sortino(s, periods_per_year=25.2) == pytest.approx(
        round(smean / dsd * math.sqrt(25.2), 4))
    # rf 也按 annual / periods_per_year 折算。
    assert sharpe(r, rf=0.0252, periods_per_year=25.2) == pytest.approx(
        round((mean - 0.0252 / 25.2) / sd * math.sqrt(25.2), 4))


def test_sharpe_numeric_annualized_and_rf():
    r = [0.01, 0.02, 0.015, 0.03]
    # 手算：mean=0.01875, 样本 std=0.008539...，×√252 = 34.8569
    assert sharpe(r) == pytest.approx(34.8569, abs=1e-4)
    # rf 是年化利率 ⇒ 每期扣 rf/252
    assert sharpe(r, rf=0.0252) == pytest.approx(34.6709, abs=1e-4)


def test_sortino_numeric_downside_only():
    # 只惩罚下行；与同输入的 sharpe（1.7898）必须不同。
    assert sortino([-0.02, 0.01, 0.03, -0.01]) == pytest.approx(4.1451, abs=1e-4)


def test_sharpe_and_sortino_require_two_observations():
    assert sharpe([0.01]) is None
    assert sortino([0.01]) is None


def test_excess_rates_tie_is_not_a_win():
    # 恰等于基准不算赢（严格 >），股票与组合两条口径都要锁。
    assert stock_excess_rate([{"date": "2026-01-02", "outcome_pct": 0.05}],
                             {"2026-01-02": 0.05}) == 0.0
    assert portfolio_excess_rate(
        [{"return": 0.01, "benchmark_return": 0.01}]) == 0.0


def test_stock_excess_rate_skips_missing_benchmark_from_denominator():
    samples = [
        {"date": "2026-01-02", "outcome_pct": 0.10},  # 0.10 > 0.05 ⇒ 赢
        {"date": "2026-01-03", "outcome_pct": 0.01},  # 0.01 < 0.02 ⇒ 输
        {"date": "2026-01-04", "outcome_pct": 0.50},  # 无基准 ⇒ 跳过
    ]
    bench = {"2026-01-02": 0.05, "2026-01-03": 0.02}
    # 分母是 2（不是 3）⇒ 0.5；若把缺基准算输则 1/3。
    assert stock_excess_rate(samples, bench) == 0.5


def test_portfolio_excess_rate_skips_missing_benchmark_from_denominator():
    periods = [
        {"return": 0.03, "benchmark_return": 0.01},  # 赢
        {"return": 0.20},                            # 无 benchmark_return ⇒ 跳过
        {"return": -0.01, "benchmark_return": 0.0},  # 输
    ]
    assert portfolio_excess_rate(periods) == 0.5


def test_max_drawdown_empty_and_single_value():
    assert max_drawdown([]) == {"max_drawdown": None,
                                "peak_index": None,
                                "trough_index": None}
    assert max_drawdown([100.0]) == {"max_drawdown": 0.0,
                                      "peak_index": 0,
                                      "trough_index": 0}


def test_calmar_zero_drawdown_is_none():
    assert calmar(0.10, 0.0) is None
    assert calmar(None, -0.20) is None
