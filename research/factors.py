# research/factors.py
"""常量（死）因子检测。

上游 spec §3.4：`indicators.z_score_normalize` 对常量输入返回 `[50.0]*n`
（`indicators.py:27`）⇒ 常量因子**不报错、零区分度**，但权重照算 ——
实测医药多因子 25% 的权重是常量、高股息 5%。
这类因子会**静默**吃掉权重，必须在研究页上标出来。

⚠️ **不硬编码因子名单，也不靠名字映射 Stock 字段** ——
直接用策略自己的 `FactorConfig.get_value` 在真实股票池上取值，
看横截面是否恒定。
（FactorConfig.name 与 Stock 字段名并不一致：
 'pe_rank'→pe、'revenue_cagr'→revenue_cagr_3y、'rd_expense'→rd_expense_ratio…）
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Sequence

EPS = 1e-12


@dataclass
class DeadFactor:
    factor: str
    weight: float
    value: float
    n: int


def dead_factors(factors: Sequence, stocks: Sequence) -> List[DeadFactor]:
    """检测这组因子里哪些在给定股票池上**恒定**（零离散度）。

    factors 是 strategies 里的 FactorConfig 列表（有 .name/.weight/.get_value）。
    """
    out: List[DeadFactor] = []
    if not stocks:
        return out
    for f in factors:
        try:
            values = [float(f.get_value(s)) for s in stocks]
        except Exception:
            continue
        if len(values) < 2:
            continue
        if max(values) - min(values) < EPS:
            out.append(DeadFactor(factor=f.name, weight=float(f.weight),
                                   value=values[0], n=len(values)))
    return out


def dead_weight_share(factors: Sequence, stocks: Sequence) -> Dict:
    """死因子的权重占比 —— 页面要显示的那句话。"""
    dead = dead_factors(factors, stocks)
    total = sum(float(f.weight) for f in factors) or 1.0
    share = sum(d.weight for d in dead) / total
    return {
        "dead": [d.factor for d in dead],
        "weight_share": round(share, 4),
        "note": ("%.0f%% 的权重落在恒定因子上（不报错、零区分度）"
                 % (share * 100)) if dead else None,
    }
