"""规范策略清单：62 原始名 → 21 规范策略，且清单不能与代码漂移。"""
import ast
import re
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from research.registry import STRATEGIES, normalize, resolve

ROOT = Path(__file__).resolve().parent.parent

# 「林园多因子」在代码里没有字符串字面量：MULTI_FACTOR_STRATEGIES 的 key 是
# 'linyuan'、LinYuanRunner 也没有 FactorConfig.name ⇒ 这个显示名是清单定义的。
# 这是 registry - code 差集里**唯一**被允许的例外。
CODE_UNDOCUMENTED = {"林园多因子"}


def _code_strategy_names() -> set:
    """从权威结构 + AST 收集代码里出现的全部策略名。

    来源（覆盖全部 4 个 family）：
    - strategies.STRATEGIES 的 key（信号策略 detect 函数注册表）
    - StrategySignal(code, "<名>", ...) 调用的第二位置参数（AST，位置字面量）
    - candidate_rules.DEFAULT_STRATEGY_RATIOS 的 key（均线配额表）
    - signal_rules.HISTORICAL_WINRATES 的 key（买入信号历史胜率表）
    - DividendMultiFactorConfig / PharmaMultiFactorConfig 的 name 默认值（多因子）
    - candidate_rules.py / signal_rules.py / pick_history.py 里的
      "strategy": "<名>" 与 strategy = "<名>" 字面量（均线观察、熊市超跌反弹等）
    """
    import candidate_rules
    import signal_rules
    import strategies
    from strategies.dividend_multi_factor import DividendMultiFactorConfig
    from strategies.pharma_multi_factor import PharmaMultiFactorConfig

    names = set()
    names |= set(strategies.STRATEGIES.keys())
    names |= set(candidate_rules.DEFAULT_STRATEGY_RATIOS.keys())
    names |= set(signal_rules.HISTORICAL_WINRATES.keys())
    names.add(DividendMultiFactorConfig.name)
    names.add(PharmaMultiFactorConfig.name)

    files = list((ROOT / "strategies").glob("*.py"))
    files += [ROOT / "candidate_rules.py", ROOT / "signal_rules.py", ROOT / "pick_history.py"]
    for f in files:
        src = f.read_text(encoding="utf-8")
        names |= set(re.findall(r'"strategy"\s*:\s*"([^"]+)"', src))
        names |= set(re.findall(r'strategy\s*=\s*"([^"]+)"', src))
        for node in ast.walk(ast.parse(src)):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            fname = (
                fn.id
                if isinstance(fn, ast.Name)
                else (fn.attr if isinstance(fn, ast.Attribute) else None)
            )
            if (
                fname == "StrategySignal"
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)
            ):
                names.add(node.args[1].value)
    return names


def test_normalize_strips_variant_suffix():
    assert normalize("KDJ低位金叉（8次）") == "KDJ低位金叉"
    assert normalize("量价齐升（45次）") == "量价齐升"
    assert normalize("高股息+低波防御") == "高股息+低波防御"


def test_registry_has_21_strategies():
    assert len(STRATEGIES) == 21
    ids = [s.strategy_id for s in STRATEGIES]
    assert len(set(ids)) == 21, "strategy_id 必须唯一"


def test_registry_families_cover_four_families():
    assert {s.family for s in STRATEGIES} == {"信号策略", "均线", "买入信号", "多因子"}


def test_every_registry_entry_is_resolvable():
    for s in STRATEGIES:
        assert resolve(s.display_name) is not None
        assert resolve(s.display_name).strategy_id == s.strategy_id


def test_fixture_raw_names_normalize_to_canonical_set():
    """离线双向锁：fixture 冻结了 daily_picks 实测的 62 个原始名，
    没有 hs300.db 的干净 checkout（CI / 新 clone）上这条也必须能跑。"""
    fixture = ROOT / "tests" / "fixtures" / "raw_strategy_names.txt"
    raw = [n for n in fixture.read_text(encoding="utf-8").splitlines() if n.strip()]
    assert len(raw) >= 30, "fixture 应包含足量原始名（实测 62 个）"
    normalized = {normalize(n) for n in raw}
    registry_names = {s.display_name for s in STRATEGIES}
    assert normalized <= registry_names, (
        f"fixture 里有清单未覆盖的归一化名：{sorted(normalized - registry_names)}"
    )
    # 15 个有历史产出的规范名，fixture 必须全部覆盖（锁 normalize 的归并语义）
    assert normalized == {
        "KDJ低位金叉", "MACD金叉", "RSI超卖", "动量突破", "回调买入",
        "均线突破", "均线观察", "多均线回踩", "多均线突破", "多均线趋势",
        "布林超卖反弹", "量价齐升", "震荡市精准回踩",
        "高股息+低波防御", "医药多因子价值+质量",
    }


def test_registry_covers_every_name_in_daily_picks():
    """清单必须覆盖 daily_picks 里出现的每个归一化名 —— 双向锁，防漂移。"""
    db = ROOT / "hs300.db"
    if not db.exists():
        pytest.skip("本地无 hs300.db（离线覆盖由 fixture 测试保证）")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        names = {r[0] for r in conn.execute("SELECT DISTINCT strategy FROM daily_picks")}
    finally:
        conn.close()
    missing = sorted({normalize(n) for n in names} - {s.display_name for s in STRATEGIES})
    assert not missing, f"daily_picks 里有清单未覆盖的策略：{missing}"


def test_registry_covers_every_strategy_name_in_code():
    """清单必须覆盖代码里出现的每个策略名，且只多出 documented 例外。

    名字取自权威结构（注册表 key / 配置 name / AST 位置字面量），
    不是只靠正则猜字符串 —— 正则退化到空集时本测试会红（非空断言）。
    """
    code_names = _code_strategy_names()
    registry_names = {s.display_name for s in STRATEGIES}
    assert len(code_names) >= 15, (
        f"只抽到 {len(code_names)} 个名字 —— 抽取逻辑退化了（正则/AST 失效）"
    )
    assert code_names - registry_names == set(), (
        f"代码里有清单未覆盖的策略名：{sorted(code_names - registry_names)}"
    )
    assert registry_names - code_names == CODE_UNDOCUMENTED, (
        f"清单里不在代码中的名字应只有 {CODE_UNDOCUMENTED}，"
        f"实际多出：{sorted(registry_names - code_names)}"
    )


def test_zero_output_strategies_are_registered():
    """注册了但从未产出的策略也必须在清单里（否则它们会从页面上消失）。"""
    known = {s.display_name for s in STRATEGIES}
    for name in ["箱体突破", "新高突破", "熊市超跌反弹", "均线跌破",
                 "MACD死叉", "林园多因子"]:
        assert name in known, f"{name} 缺失"


def test_factor_sets_cover_configured_multi_factors():
    """factor_sets 只覆盖有 FactorConfig 的多因子策略（林园是 Runner，无 FactorConfig）。

    2026-12-24：factor_sets 已从 research/ 内核挪到 scripts/generate_research.py
    （kernel 不反向 import strategies.*）。
    """
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import generate_research
    fs = generate_research.factor_sets()
    assert "dividend_lowvol_defensive" in fs and fs["dividend_lowvol_defensive"]
    assert "pharma_quality_value" in fs and fs["pharma_quality_value"]


def test_embargo_boundary_is_at_least_embargo_days_apart():
    """DEV_TO 的 +EMBARGO_DAYS 持有窗口不能碰到 HOLDOUT_FROM（标签泄漏）。

    evolution/labeling 的持有窗口是 idx+1..idx+10 ⇒ 需要
    idx(HOLDOUT_FROM) - idx(DEV_TO) > EMBARGO_DAYS（严格大于，按交易日索引）。
    """
    from market_calendar import trading_days

    from research import thresholds as T

    days = trading_days(date.fromisoformat(T.DEV_FROM), date.fromisoformat(T.HOLDOUT_FROM))
    if not days:
        pytest.skip("交易日历不可用（chinese_calendar 缺失）")
    i = days.index(T.DEV_TO)
    j = days.index(T.HOLDOUT_FROM)
    assert j - i > T.EMBARGO_DAYS


def test_score_weights_sum_to_one():
    from research import thresholds as T

    assert sum(T.SCORE_WEIGHTS.values()) == 1.0
    # MAX_POSSIBLE_COVERAGE 必须由权重推导，不允许硬编码漂移
    expect = round(
        sum(T.SCORE_WEIGHTS[d] * a for d, a in T.DIMENSION_AVAILABILITY.items()), 4
    )
    assert T.MAX_POSSIBLE_COVERAGE == expect
