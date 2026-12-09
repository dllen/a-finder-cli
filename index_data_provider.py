"""沪深300 指数日 K 抓取（真实指数口径的市场状态计算专用）。

⚠️ **为什么单独一个模块**：市场状态（regime）判定必须用**指数时间序列**，
而 `market_regime.detect_regime()` 正是这么设计的（要 `prices[-20:]`、
`prices[-1]` vs `prices[-20]`）。

但现行调用方 `pick_history._detect_market_regime()` 传的是
**某一天的横截面**（每只股票的最后价）⇒ 算出来与时间趋势无关。

本模块提供**正确的**指数序列，让分层统计用上真实市场状态。
**不动** `market_regime.detect_regime` 与 `pick_history` 的现行调用
（选股口径不变，见规格 §8.5 方案 A）。

## 为什么不复用库里的成分股数据算指数

实测（2026-12-09）：**等权均价代理与真实指数方向相反** ——
同一起点（2024-10-08）归一后，真实沪深300 **−6.1%**，等权均价 **+20.4%**。
等权均价被小盘股与停牌扭曲，不是指数的合理代理。
且库里**没有市值字段**（`hs300_metadata` 只有 code/name/industry/region），
本地无法构造市值加权指数。

## 数据源

腾讯 `web.ifzq.gtimg.cn` 的 `fqkline` 接口（`sh000300`）。
实测可取 700 根日 K，与库里 530 个交易日完全重合。

⚠️ **外部依赖**：拿不到时必须**整层退回策略层**（规格 §8.4），
**不要**退回等权均价代理（方向都相反，用它比不用更糟）。
"""

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

INDEX_CODE = "sh000300"
INDEX_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"


@dataclass(frozen=True)
class IndexBar:
    """指数日 K 的一根。close 是**收盘价**（不是复权价，指数无复权问题）。"""

    date: str
    close: float


def fetch_index_daily(count: int = 700,
                     code: str = INDEX_CODE) -> Tuple[List[IndexBar], str]:
    """抓取指数日 K。返回 (bars, source)。

    ⚠️ 拿不到时抛异常（**不返回空 list**）—— 调用方必须能区分
    「没有数据」与「抓取失败」，前者会静默产出错的 regime。
    """
    import json
    import urllib.parse
    import urllib.request

    params = {"param": f"{code},day,,,{int(count)},qfq"}
    url = f"{INDEX_URL}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/120.0.0.0 Safari/537.36"),
            "Accept": "application/json, text/javascript, */*; q=0.01",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
    data = json.loads(raw.decode("utf-8", "ignore"))

    node = (data.get("data") or {}).get(code) or {}
    klines = node.get("qfqday") or node.get("day") or []
    bars: List[IndexBar] = []
    for row in klines:
        if len(row) < 3:
            continue
        try:
            bars.append(IndexBar(date=str(row[0]), close=float(row[2])))
        except (TypeError, ValueError):
            continue
    if not bars:
        raise RuntimeError("指数日 K 为空（腾讯接口返回结构异常）")
    bars.sort(key=lambda b: b.date)
    return bars, "tencent_index"


def bars_to_series(bars: List[IndexBar]) -> List[Tuple[str, float]]:
    """K 线 -> (date, close) 序列（升序）。"""
    return [(b.date, b.close) for b in bars]


def series_map(bars: List[IndexBar]) -> Dict[str, float]:
    """K 线 -> {date: close} 映射。"""
    return {b.date: b.close for b in bars}
