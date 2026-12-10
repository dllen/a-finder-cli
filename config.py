from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class SyncConfig:
    mode: str
    limit: Optional[int]
    sleep_seconds: float = 0.05


# Daily execution plan defaults (used by plan_builder sanity gate).
RR_TARGET = 2.0        # take-profit / stop-loss ratio
MAX_SINGLE = 0.15      # max single-position weight (reference only; fixed-share lots)
MAX_TOTAL = 0.95       # max total portfolio weight
MAX_POSITIONS = 8      # max positions per tier (diversification: pick top-N by score, equal-weight)
SLIPPAGE = 0.001       # paper-trade fill slippage (0.1%)
STOP_ATR_MULT = 2.0    # ATR multiple for stop

# Initial-capital tiers for the daily plan (元). Default active capital = 10W.
# 5W → 50W every 5W（10 档），CLI/页面/plan_builder 共用同一份。
CAPITAL_TIERS = [50000, 100000, 150000, 200000, 250000, 300000, 350000, 400000, 450000, 500000]
DEFAULT_CAPITAL = 100000


# === 可转债策略（独立于股票体系）===
CB_SCORING_WEIGHTS = {"a": 0.40, "b": 0.30, "c": 0.30}   # 三组权重

CB_FILTERS = {
    "premium_min": -5.0,        # 转股溢价率下限 (%)
    "premium_max": 40.0,        # 转股溢价率上限 (%)
    "price_min": 80.0,          # 债现价下限
    "price_max": 200.0,         # 债现价上限
    "min_issue_size": 0.5,      # 发行规模下限（亿元）
    "min_convert_value": 60.0,  # 转股价值下限
    "redeem_dist_min": 3.0,     # 强赎触发距离下限 (%)
    "exclude_ratings": ("B", "CC", "C"),  # 评级含这些子串即剔除
    "min_factors": 2,           # 最少可用因子数，低于则不进入榜单
}

CB_RISK = {
    "max_single": 0.15,       # 单只上限 15%
    "max_positions": 10,      # 最多 10 只
    "stop_loss_pct": 0.08,    # 止损 -8%
    "take_profit_pct": 0.20,  # 止盈 +20%
    "lot_size": 10,           # 整手：10 张 = 面值 1000 元
    # 价格区间与 CB_FILTERS 同源，避免两处漂移
    "min_price": CB_FILTERS["price_min"],
    "max_price": CB_FILTERS["price_max"],
}

# ---------------------------------------------------------------------------
# 10w 决策台：专属配置（报告 docs/reports/10w-decision-system.md 第 4/5 章）
# 与全局 MAX_SINGLE / MAX_POSITIONS 等区分——这是 10w 本金场景的独立参数，
# 不影响其他资金档位的 plan 生成。
# ---------------------------------------------------------------------------
PORTFOLIO_10W = {
    "total_capital": 100000.0,
    "stock_ratio": 0.8,
    "cb_ratio": 0.2,
    "max_positions": 8,
    "max_single_weight": 0.10,
    "max_stock_exposure": 0.75,
    "cb_capital": 20000.0,
    "max_cb_positions": 3,
}


# === 广义凯里公式（广义 Kelly，双结局模型 f* = p/l - q/b）===
# 口径见 docs/superpowers/specs/2026-12-06-generalized-kelly-formula-design.md §1.2。
# 关键约束：保守校正默认关闭 —— 标准校正参数针对 10~20% 止损，
# 本系统止损仅 4~8%，开启后所有策略的 f* 都会转负。
KELLY_MIN_SAMPLES = 150         # 低于此样本量不参与凯利加权
KELLY_RISK_PER_TRADE = 0.01     # 单笔风险预算（占总资金），反推止损用
KELLY_HALF_KELLY = 0.5          # 分数凯利系数，反推止损用
KELLY_STOP_OVERRIDE = True      # 是否用凯利反推的止损覆盖名义止损（2026-12-09 起开）
KELLY_CONSERVATIVE = False      # 是否启用保守校正（默认关，见上方注释）
KELLY_UNSTABLE_PENALTY = 0.5    # 不稳定策略的配额降权系数
KELLY_MIN_HALF_SPLIT = 40       # 前后半段切分所需最小样本量

# === 凯利驱动止损与仓位（2026-12-08 设计，12-09 实施）===
# 口径见 docs/superpowers/specs/2026-12-08-kelly-driven-stop-and-sizing-design.md。
# ⚠️ KELLY_STOP_OVERRIDE 与 KELLY_RISK_BUDGET **必须同时改** ——
#    单独打开会让所有生产计划的止损变成凯利口径，而仓位仍是旧的槽位比例
#    ⇒ 止损变窄而仓位不变 ⇒ 单笔风险反而放大。
KELLY_RISK_BUDGET = 0.004       # 单笔风险预算（占总资金）；仓位 = 预算 / 止损宽度
# ⚠️ Wilson 收缩默认**不参与仓位**（shrink_gate=False）。实测两种用法都不可用：
#    当否决门太激进（把 7 个正期望策略里的 3 个翻成负期望）；
#    当仓位缩放因子时 E_shr/E 分母趋零 ⇒ 系数剧烈跳变、不可复现。
#    小样本过度自信改由「样本量门槛 n<150 ⇒ 仓位 0」承担。
KELLY_SHRINK_WIN_RATE = False   # 保留开关（供将来更稳的用法），当前关闭

# === 第二期：策略 x 市场状态 分层统计（2026-12-09 实施）===
# 口径见 docs/superpowers/specs/2026-12-09-strategy-regime-stratified-stats-design.md。
# ⚠️ 分层用**真实沪深300 指数**口径的市场状态（market_regime_daily 表），
#    与选股用的横截面口径**完全不同** —— 别混。
# ⚠️ 分层样本不足时**整层退回策略层**（第一期口径），不是拒绝给值。
KELLY_STRATIFIED = True          # 是否启用策略 x 市场状态 的分层止损/仓位
