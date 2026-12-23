# research/oos.py
"""时间序切分、purge、分层。

上游文档 §5.1：
- 禁止随机打散股票日期样本后随机切分
- 开发集 → 验证集 → 封存测试集 → 前瞻观察集
- 实施滚动起点验证；对 60/120/250 日标签要清除标签窗口重叠造成的信息泄漏；
  必要时加 purge/embargo

本系统的标签窗口是 10 个交易日（evolution/labeling.MAX_HOLD），
⇒ embargo = 10 个交易日，落在开发期末尾。
"""
from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

from research import thresholds as T


def purge_tail(dates: Sequence[str], embargo_days: int) -> List[str]:
    """丢掉末 embargo_days 个日期。"""
    if embargo_days <= 0:
        return list(dates)
    return list(dates)[:max(0, len(dates) - embargo_days)]


def assign_period(date: str) -> str:
    """给单个日期打上 dev / holdout / out 标签。"""
    if T.DEV_FROM <= date <= T.DEV_TO:
        return "dev"
    if T.HOLDOUT_FROM <= date <= T.HOLDOUT_TO:
        return "holdout"
    return "out"


def split_dates(dates: Sequence[str]) -> Tuple[List[str], List[str]]:
    """按配置里的边界切分开发期 / 准封存期。边界外的日期两边都不进。"""
    dev: List[str] = []
    holdout: List[str] = []
    for d in dates:
        period = assign_period(d)
        if period == "dev":
            dev.append(d)
        elif period == "holdout":
            holdout.append(d)
    return dev, holdout


def _win_stats(group: Sequence[Dict]) -> Dict:
    """统计一组样本的样本数、已判定数与胜率。

    n 是组内全部行数；judged 是 win 不为 None 的行数；win_rate 只按 judged
    计算（win is True 记胜），judged == 0 时为 None。win 为 None 或缺 win
    的行不进分母 —— 未判定不能当输。
    """
    judged = sum(1 for g in group if g.get("win") is not None)
    wins = sum(1 for g in group if g.get("win") is True)
    return {
        "n": len(group),
        "judged": judged,
        "win_rate": round(wins / judged, 4) if judged else None,
    }


def by_year(rows: Sequence[Dict]) -> List[Dict]:
    """按年份分组，统计样本数、已判定数与胜率（口径见 _win_stats）。"""
    buckets: Dict[int, List[Dict]] = {}
    for r in rows:
        try:
            y = int(str(r.get("date", ""))[:4])
        except (TypeError, ValueError):
            continue
        if not y:
            continue
        buckets.setdefault(y, []).append(r)
    out = []
    for y in sorted(buckets):
        out.append({"year": y, **_win_stats(buckets[y])})
    return out


def by_regime(rows: Sequence[Dict], regime_by_date: Dict[str, str]) -> List[Dict]:
    """按市场状态分层。日期没有 regime 标签 ⇒ 归 'unknown'，不丢弃。

    统计口径同 by_year。
    """
    buckets: Dict[str, List[Dict]] = {}
    for r in rows:
        reg = regime_by_date.get(str(r.get("date", ""))) or "unknown"
        buckets.setdefault(reg, []).append(r)
    out = []
    for reg in sorted(buckets):
        out.append({"regime": reg, **_win_stats(buckets[reg])})
    return out
