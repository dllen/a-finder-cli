"""规范策略清单：62 原始名 → 21 规范策略，且清单不能与代码漂移。"""
import re
import sqlite3
from pathlib import Path

import pytest

from research.registry import STRATEGIES, normalize, resolve

ROOT = Path(__file__).resolve().parent.parent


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


def test_registry_covers_every_name_in_daily_picks():
    """清单必须覆盖 daily_picks 里出现的每个归一化名 —— 双向锁，防漂移。"""
    db = ROOT / "hs300.db"
    if not db.exists():
        pytest.skip("本地无 hs300.db")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        names = {r[0] for r in conn.execute("SELECT DISTINCT strategy FROM daily_picks")}
    finally:
        conn.close()
    missing = sorted({normalize(n) for n in names} - {s.display_name for s in STRATEGIES})
    assert not missing, f"daily_picks 里有清单未覆盖的策略：{missing}"


def test_registry_covers_every_strategy_name_literal_in_code():
    """清单必须覆盖策略模块里的每个策略名字面量。"""
    files = list((ROOT / "strategies").glob("*.py"))
    files += [ROOT / "candidate_rules.py", ROOT / "signal_rules.py", ROOT / "pick_history.py"]
    literals = set()
    for f in files:
        src = f.read_text(encoding="utf-8")
        literals |= set(re.findall(r'"strategy"\s*:\s*"([^"]+)"', src))
        literals |= set(re.findall(r'strategy\s*=\s*"([^"]+)"', src))
    known = {s.display_name for s in STRATEGIES}
    # 多因子策略的显示名来自 config.name，不是 "strategy": 字面量，单独排除
    known |= {"高股息+低波防御", "医药多因子价值+质量"}
    missing = sorted(literals - known)
    assert not missing, f"代码里有清单未覆盖的策略名：{missing}"


def test_zero_output_strategies_are_registered():
    """注册了但从未产出的策略也必须在清单里（否则它们会从页面上消失）。"""
    known = {s.display_name for s in STRATEGIES}
    for name in ["箱体突破", "新高突破", "熊市超跌反弹", "均线跌破",
                 "MACD死叉", "林园多因子"]:
        assert name in known, f"{name} 缺失"
