"""版本化阈值常量。

上游文档 §7.1：「具体数值门槛应在第一轮回测后依据基准分布制定并版本化，
不在没有数据的情况下虚构一个『胜率必须达到 70%』之类的标准。」

⇒ 这里是 v1 发布时的**冻结快照**：门禁/晋升常量抄自 evolution/champion.py
（不自动跟随 —— champion 调参不应悄悄改变研究口径），日期/权重/覆盖度上限
是本轮新定的初值。调整时改本文件并同步递增 CONFIG_VERSION。
"""
from __future__ import annotations

CONFIG_VERSION = "research-v1"

# ---- 样本外切分（上游文档 §5.1）----
# HOLDOUT_FROM = 策略代码最后一次改动的日子（git log 实测：
#   strategies/ + candidate_rules.py + signal_rules.py + market_data.py
#   2026-09-08 之后零改动）。
# DEV_TO 已剔除末 10 个交易日（purge）—— 它们的 10 日持有窗口与准封存期重叠。
# ⚠️ 边界必须是 2026-08-24（不是 08-25）：labeling 的持有窗口是 idx+1..idx+10，
# 08-25 的样本第 10 天正好落在 2026-09-08 = HOLDOUT_FROM ⇒ 会泄漏 1 天。
# 断言：idx(DEV_TO) + EMBARGO_DAYS < idx(HOLDOUT_FROM)（交易日索引）。
DEV_FROM = "2025-08-28"
DEV_TO = "2026-08-24"
HOLDOUT_FROM = "2026-09-08"
HOLDOUT_TO = "2026-11-23"      # 最后一个有已判定样本的交易日
EMBARGO_DAYS = 10              # = evolution/labeling.MAX_HOLD

# ---- 门禁/晋升（沿用 evolution/champion.py 的既有常量）----
MIN_GATE_SAMPLES = 100
WINRATE_MARGIN = 0.01
TIE_BAND = 0.005
ROLLBACK_MIN_LIVE = 20
ROLLBACK_DROP = 0.05

# ---- 门禁传参（一期冻结）----
OOS_THRESHOLD = 0.0             # gate 2: 样本外超额收益阈值
TURNOVER_LIMIT = 0.5            # gate 5: 换手率上限（按调仓日平均）

# ---- 数据质量 ----
MIN_UNIVERSE_COVERAGE = 280    # 低于此只数视为行情不完整
MIN_SAMPLE_FOR_SCORE = 30       # 少于这么多已判定样本 ⇒ 该维度不可得

# ---- 评分权重（上游文档 §7.2）----
SCORE_WEIGHTS = {
    "oos_risk_adjusted": 0.30,
    "stability": 0.25,
    "drawdown": 0.20,
    "calibration": 0.15,
    "turnover_cost_capacity": 0.10,
}

# 每个维度的可得子项比例：概率校准整维度不可得（无预测模型），
# 稳定性与换手成本容量各缺 1/3 子项（行业分类 0/331、无市值字段）。
DIMENSION_AVAILABILITY = {
    "oos_risk_adjusted": 1.0,
    "stability": 2 / 3,
    "drawdown": 1.0,
    "calibration": 0.0,
    "turnover_cost_capacity": 2 / 3,
}

# 覆盖度上限 = Σ 权重 × 可得比例
#   0.30×1 + 0.25×(2/3) + 0.20×1 + 0.15×0 + 0.10×(2/3) = 0.7333
assert sum(SCORE_WEIGHTS.values()) == 1.0
assert set(DIMENSION_AVAILABILITY) == set(SCORE_WEIGHTS)
MAX_POSSIBLE_COVERAGE = round(
    sum(SCORE_WEIGHTS[d] * DIMENSION_AVAILABILITY[d] for d in SCORE_WEIGHTS), 4
)

# 覆盖度分组（不同覆盖度的总分不可直接比 ⇒ 组内排名）
COVERAGE_GROUPS = (("高覆盖", 0.70), ("中覆盖", 0.50), ("低覆盖", 0.0))


def coverage_group(coverage: float) -> str:
    """按覆盖度分组。边界按 MAX_POSSIBLE_COVERAGE 校准，不是随手取的整数。"""
    for name, floor in COVERAGE_GROUPS:
        if coverage >= floor:
            return name
    return "低覆盖"
