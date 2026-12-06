import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kelly import KellyConfig, implied_stop, kelly_params, stability


def _row(strategy, outcome_pct, buy=10.0, stop=9.0, target=12.0,
         exit_price=None, date="2026-01-02", exit_reason=None):
    """构造一条 pick_outcomes 形状的样本行。"""
    if exit_price is None:
        exit_price = buy * (1 + outcome_pct)
    return {
        "date": date, "source": "replay", "code": "000001",
        "strategy": strategy, "name": strategy, "kind": "", "score": 1.0,
        "buy": buy, "stop": stop, "target": target,
        "exit_date": date, "exit_price": exit_price,
        "outcome_pct": outcome_pct, "win": 1 if outcome_pct > 0 else 0,
        "labeled_at": "t", "exit_reason": exit_reason,
    }


class TestKellyFormula:
    def test_f_star_matches_hand_calculation(self):
        # p=0.6, b=0.35, l=0.20 -> f* = 0.6/0.2 - 0.4/0.35 = 1.857142...
        rows = [_row("A", 0.35) for _ in range(6)] + [_row("A", -0.20) for _ in range(4)]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.n == 10
        assert abs(kp.p - 0.6) < 1e-9
        assert abs(kp.b - 0.35) < 1e-9
        assert abs(kp.l - 0.20) < 1e-9
        assert abs(kp.f_star - (0.6 / 0.2 - 0.4 / 0.35)) < 1e-9

    def test_expectancy_formula(self):
        rows = [_row("A", 0.35) for _ in range(6)] + [_row("A", -0.20) for _ in range(4)]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert abs(kp.expectancy - (0.6 * 0.35 - 0.4 * 0.20)) < 1e-9

    def test_f_star_equals_expectancy_over_bl(self):
        """等价形式交叉验证：f* = E / (b*l)。"""
        rows = [_row("A", 0.10) for _ in range(5)] + [_row("A", -0.05) for _ in range(5)]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert abs(kp.f_star - kp.expectancy / (kp.b * kp.l)) < 1e-9

    def test_negative_expectancy_gives_negative_f_star(self):
        rows = [_row("A", 0.02) for _ in range(3)] + [_row("A", -0.10) for _ in range(7)]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.expectancy < 0
        assert kp.f_star < 0

    def test_implied_stop_round_trips(self):
        """把 l* 代回公式应得 r/k。"""
        cfg = KellyConfig(risk_per_trade=0.01, half_kelly=0.5)
        ls = implied_stop(0.468, 0.1066, cfg)
        assert ls is not None
        back = 0.468 / ls - (1 - 0.468) / 0.1066
        assert abs(back - cfg.risk_per_trade / cfg.half_kelly) < 1e-9

    def test_implied_stop_none_for_degenerate_input(self):
        """p<=0 或 b<=0 时公式无定义。"""
        cfg = KellyConfig()
        assert implied_stop(0.0, 0.10, cfg) is None
        assert implied_stop(0.5, 0.0, cfg) is None

    def test_implied_stop_none_when_expectancy_non_positive(self):
        """负期望策略：无论止损多宽都不该开仓 -> None（规格 §4.2 / §6）。"""
        cfg = KellyConfig()
        # p=0.3, b=0.02, l=0.10 -> E = 0.3*0.02 - 0.7*0.10 = -0.064 < 0
        assert implied_stop(0.3, 0.02, cfg, l=0.10) is None

    def test_implied_stop_positive_expectancy_returns_value(self):
        """正期望策略返回正的 l*。"""
        cfg = KellyConfig()
        # p=0.6, b=0.10, l=0.05 -> E = 0.06 - 0.02 = +0.04 > 0
        ls = implied_stop(0.6, 0.10, cfg, l=0.05)
        assert ls is not None and ls > 0

    def test_implied_stop_grows_with_win_rate(self):
        """胜率更高 -> 允许更宽的止损（l* 更大）。"""
        cfg = KellyConfig()
        l1 = implied_stop(0.468, 0.1066, cfg)
        l2 = implied_stop(0.60, 0.1066, cfg)
        assert l1 is not None and l2 is not None
        assert l2 > l1

    def test_unjudged_rows_are_ignored(self):
        rows = [_row("A", 0.10), {"strategy": "A", "win": None, "outcome_pct": None}]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.n == 1
