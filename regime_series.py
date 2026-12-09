"""**指数时间序列口径**的市场状态判定（第二期分层统计专用）。

## 为什么需要新函数（不能直接用 `detect_regime`）

`detect_regime(prices, macro)` 的语义是**时间序列** —— 它取 `prices[-20:]`、
`prices[-1]` vs `prices[-20]`、`prices[-21:-1]`。

但现行调用方 `pick_history._detect_market_regime(stocks)` 传的是
`[s.prices[-1] for s in stocks]` —— 那是**某一天的横截面**（每只股票的最后价），
不是时间序列。

后果（实测 530 个交易日，2024-10-08 ~ 2026-12-09）：

| 口径 | bull | sideways | bear |
|---|---|---|---|
| 现行（横截面） | **6** | 292 | **232** |
| 真实指数时间序列 | **201** | 256 | **53** |

那 6 个「bull 日」是 2025-09-01~09-08 的同一窗口，分数完全相同 ——
是检测缺陷，不是市场事实。

## 本模块的边界

- ✅ **新增** `detect_regime_series()`：吃指数时间序列，返回逐日 regime。
- ❌ **不改** `market_regime.detect_regime` —— 现有调用方行为不变。
- ❌ **不改** `pick_history._detect_market_regime` —— 选股口径不变
  （规格 §8.5 方案 A：新口径只允许被分层统计消费）。

⚠️ **指数序列不足 20 根时无法判定** —— 返回 None 而不是硬给 SIDEWAYS，
否则「数据不够」会伪装成「横盘」，那是最难查的一类静默错误。
"""

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from market_regime import RegimeType, detect_regime

MIN_BARS = 20   # detect_regime 内部需要至少 20 根


@dataclass(frozen=True)
class RegimePoint:
    """某一天的 regime 判定。"""

    date: str
    regime: RegimeType
    confidence: float


def detect_regime_series(dates: Sequence[str],
                         closes: Sequence[float],
                         min_bars: int = MIN_BARS) -> Dict[str, RegimePoint]:
    """对指数时间序列逐日判定 regime。

    用法：把**截至当天**的历史切片喂给 `detect_regime`，
    得到当天的 regime —— 与「站在当天回看」一致（无未来函数）。

    返回 {date: RegimePoint}；前 min_bars-1 天无法判定，**不出现在结果里**。
    """
    if len(dates) != len(closes):
        raise ValueError("dates 与 closes 长度不一致：%d vs %d"
                         % (len(dates), len(closes)))
    out: Dict[str, RegimePoint] = {}
    for i in range(min_bars - 1, len(dates)):
        window = list(closes[:i + 1])
        res = detect_regime(window, {})
        out[dates[i]] = RegimePoint(date=dates[i], regime=res.regime,
                                    confidence=res.confidence)
    return out


def regime_by_date(dates: Sequence[str],
                   closes: Sequence[float],
                   min_bars: int = MIN_BARS) -> Dict[str, str]:
    """便捷包装：返回 {date: regime.value}。"""
    return {d: p.regime.value for d, p in
            detect_regime_series(dates, closes, min_bars).items()}
