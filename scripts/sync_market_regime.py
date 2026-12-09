#!/usr/bin/env python3
"""同步市场状态日表（真实沪深300 指数口径）。

用法：
    python3 scripts/sync_market_regime.py --db hs300.db

⚠️ **这个表与选股用的 regime 口径完全不同** ——
选股口径是横截面（见 CLAUDE.md 与规格 §2），本表是真实指数时间序列。
两者不要混用。

⚠️ **本表只允许被分层统计消费**（规格 §8.5 方案 A）——
选股路径（pick_history）**不得**读它。
"""

import argparse
import sys
from pathlib import Path

# ⚠️ 必须有 sys.path 兜底：以脚本方式运行时 sys.path[0] 是 scripts/，
# 仓库根不在导入路径上 => ModuleNotFoundError。
# CI 就是这么调的（见 CLAUDE.md「坑 D」）。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db_repository import open_db, upsert_market_regime  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="同步市场状态日表")
    ap.add_argument("--db", default="hs300.db")
    ap.add_argument("--count", type=int, default=700,
                    help="抓取的指数日 K 根数（需覆盖库里的交易日）")
    ap.add_argument("--dry-run", action="store_true", help="只看，不写库")
    args = ap.parse_args()

    from index_data_provider import fetch_index_daily
    from regime_series import detect_regime_series

    print("抓取沪深300 指数日 K...", flush=True)
    try:
        bars, source = fetch_index_daily(count=args.count)
    except Exception as exc:
        # ⚠️ 拿不到就**明确失败**，不静默写空表 ——
        # 空表会让分层统计以为「这层不可用」而整层退回策略层，
        # 那是对的；但静默失败会让人以为「同步过了」。
        print("ERROR: 指数日 K 抓取失败：%s" % exc, file=sys.stderr)
        print("       分层统计会整层退回策略层（不会出错，但也没有分层数据）",
              file=sys.stderr)
        return 1

    print("  %s：%d 根（%s ~ %s）" % (source, len(bars), bars[0].date, bars[-1].date))

    dates = [b.date for b in bars]
    closes = [b.close for b in bars]
    points = detect_regime_series(dates, closes)
    if not points:
        print("ERROR: 指数序列不足 20 根，无法判定 regime", file=sys.stderr)
        return 1

    rows = [
        {"date": d, "regime": p.regime.value, "confidence": p.confidence,
         "source": source}
        for d, p in sorted(points.items())
    ]

    from collections import Counter
    counts = Counter(r["regime"] for r in rows)
    print("  判定 %d 天：%s" % (len(rows), dict(counts)))

    if args.dry_run:
        print("dry-run：不写库")
        return 0

    conn = open_db(args.db)
    try:
        n = upsert_market_regime(conn, rows)
        conn.commit()
    finally:
        conn.close()
    print("已写入 %s：%d 行" % (args.db, n))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
