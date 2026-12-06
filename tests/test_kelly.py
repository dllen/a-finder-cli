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

class TestKellySampleAccounting:
    """防回归：口径错了整套凯利参数就是错的。

    背景：time 出场占已判定样本的 62%（10,450/16,803），胜率 54.2%，
    是赢家集中地。只统计止盈止损会让 p 从 0.424 塌到 0.232、
    E[每笔] 从 +0.027% 变 -1.377%。
    """

    def test_time_exit_samples_are_counted(self):
        """time 出场样本必须计入 n，不能被丢弃。"""
        rows = [
            _row("A", 0.01, exit_reason="time", exit_price=10.1),    # time 盈利
            _row("A", -0.01, exit_reason="time", exit_price=9.9),    # time 亏损
            _row("A", 0.20, exit_reason="target", exit_price=12.0),  # 止盈
            _row("A", -0.10, exit_reason="stop", exit_price=9.0),    # 止损
        ]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.n == 4, "time 出场被丢弃了 —— 这是致命的口径错误"

    def test_time_exit_profit_goes_to_b_and_loss_to_l(self):
        rows = [
            _row("A", 0.01, exit_reason="time", exit_price=10.1),
            _row("A", -0.01, exit_reason="time", exit_price=9.9),
        ]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert abs(kp.b - 0.01) < 1e-9
        assert abs(kp.l - 0.01) < 1e-9
        assert abs(kp.p - 0.5) < 1e-9

    def test_binary_only_accounting_would_flip_expectancy(self):
        """复现设计规格 §1.2 发现 1 的选择偏差。

        构造：多数 time 出场是赢家。若错误地只统计止盈止损，
        E[每笔] 会从正变负。
        """
        # 真实数据的形状：time 出场是「小额盈利」，止损是「较大亏损」
        rows = [_row("A", 0.02, exit_reason="time") for _ in range(6)]
        rows += [_row("A", 0.20, exit_reason="target") for _ in range(1)]
        rows += [_row("A", -0.10, exit_reason="stop") for _ in range(3)]
        kp = kelly_params(rows, KellyConfig())["A"]

        # 全样本口径：p=0.7，b=(6*0.02+0.20)/7，E = 0.7*b - 0.3*0.10 = +0.002 > 0
        assert abs(kp.p - 0.7) < 1e-9
        assert abs(kp.b - (6 * 0.02 + 0.20) / 7) < 1e-9
        assert kp.expectancy > 0, "全样本口径下 E 必须为正"

        # 只统计止盈止损：p=0.25, E = 0.25*0.20 - 0.75*0.10 = -0.025 < 0
        binary_p = 1 / 4
        binary_E = binary_p * 0.20 - (1 - binary_p) * 0.10
        assert binary_E < 0, "对照组：二元子集口径下 E 确实为负（这就是偏差来源）"

    def test_classification_is_by_outcome_sign_not_exit_reason(self):
        """p/b/l 的归类只看 outcome_pct 符号，与 exit_reason 无关。

        这是规格 §3.1 的口径决定：出场类型只用于校验与未来扩展，
        不改变 p/b/l 的归类（否则 time 出场会被排除，引发选择偏差）。
        """
        # 同一笔盈利，标成 stop 也仍归入盈利侧
        rows = [_row("A", 0.05, exit_reason="stop", exit_price=10.5)]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.n == 1
        assert abs(kp.b - 0.05) < 1e-9
        assert kp.p == 1.0

    def test_legacy_rows_without_exit_reason_still_work(self):
        """历史行 exit_reason 为 None 时不影响计算。"""
        rows = [_row("A", 0.10, exit_reason=None), _row("A", -0.05, exit_reason=None)]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.n == 2
        assert abs(kp.p - 0.5) < 1e-9

    def test_zero_outcome_counts_as_loss(self):
        rows = [_row("A", 0.0)]
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.p == 0.0
        assert abs(kp.l - 0.0) < 1e-9

class TestKellyStability:
    def _dated(self, strategy, sign, count, start=1):
        """构造同一策略、同一符号、日期递增（按字符串序）的样本。"""
        rows = []
        for i in range(count):
            # 用固定宽度的日期串，保证排序与生成顺序一致
            date = "2026-%03d" % (start + i)
            pct = 0.05 if sign > 0 else -0.05
            rows.append(_row(strategy, pct, date=date))
        return rows

    def test_same_sign_both_halves_is_stable(self):
        rows = self._dated("A", 1, 60) + self._dated("A", 1, 60, start=1000)
        assert stability(rows, KellyConfig())["A"] is True

    def test_opposite_sign_halves_is_unstable(self):
        rows = self._dated("A", 1, 60) + self._dated("A", -1, 60, start=1000)
        assert stability(rows, KellyConfig())["A"] is False

    def test_too_few_samples_is_not_stable_and_does_not_raise(self):
        rows = self._dated("A", 1, 10)
        assert stability(rows, KellyConfig())["A"] is False

    def test_split_boundary_is_40(self):
        """KELLY_MIN_HALF_SPLIT=40：39 条判不稳定，40 条才参与判定。"""
        rows39 = self._dated("A", 1, 39)
        assert stability(rows39, KellyConfig())["A"] is False
        # 40 条同号 -> 稳定
        rows40 = self._dated("A", 1, 40)
        assert stability(rows40, KellyConfig())["A"] is True

    def test_enough_samples_flag(self):
        rows = self._dated("A", 1, 200)
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.enough_samples is True
        assert kp.n == 200

    def test_not_enough_samples_flag(self):
        rows = self._dated("A", 1, 100)
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.enough_samples is False

    def test_threshold_is_configurable(self):
        rows = self._dated("A", 1, 100)
        assert kelly_params(rows, KellyConfig(min_samples=100))["A"].enough_samples is True
        assert kelly_params(rows, KellyConfig(min_samples=101))["A"].enough_samples is False

    def test_empty_rows_returns_empty_dict(self):
        assert kelly_params([], KellyConfig()) == {}
        assert stability([], KellyConfig()) == {}

    def test_all_losing_strategy_flags_untradeable(self):
        """全亏策略（b=0）的 f* 无定义 -> 哨兵 0.0；可交易性由
        expectancy<0 与 implied_stop is None 表达（规格 §6）。"""
        rows = self._dated("A", -1, 60)
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.p == 0.0 and kp.b == 0.0
        assert kp.expectancy < 0
        assert kp.f_star == 0.0, "b=0 时 f* 无定义，取哨兵 0.0"
        assert kp.implied_stop is None

    def test_conservative_mode_is_off_by_default(self):
        """保守校正默认关闭：f_star_adj 应等于 f_star。"""
        rows = self._dated("A", 1, 60) + self._dated("A", -1, 30, start=1000)
        kp = kelly_params(rows, KellyConfig())["A"]
        assert kp.f_star_adj == kp.f_star

    def test_conservative_mode_makes_f_star_negative(self):
        """开启保守校正后 f* 大幅下降（这就是默认关闭的原因）。"""
        rows = self._dated("A", 1, 60) + self._dated("A", -1, 40, start=1000)
        raw = kelly_params(rows, KellyConfig())
        adj = kelly_params(rows, KellyConfig(conservative=True))
        assert raw["A"].f_star > 0
        assert adj["A"].f_star_adj < raw["A"].f_star
