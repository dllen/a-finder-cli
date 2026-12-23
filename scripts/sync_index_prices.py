#!/usr/bin/env python3
"""同步真实沪深300 指数收盘价到 index_prices 表。

用法：
    python3 scripts/sync_index_prices.py --db hs300.db [--count 700] [--dry-run]

⚠️ **为什么必须有这张表**：ma_backtest.py 之前用「全部 aligned_stocks 等权均值」当基准，
实测该代理与真实沪深300 **方向相反**（真实 -6.1% vs 等权 +20.4%）
⇒ 任何「超额收益」结论都不可信。详见 spec §3.1。

⚠️ 拿不到指数就**明确失败**，不静默写空表（与 index_data_provider 的约定一致）。
"""
import argparse
import sys
from pathlib import Path

# ⚠️ 必须有 sys.path 兜底：以脚本方式运行时 sys.path[0] 是 scripts/，
# 仓库根不在导入路径上 => ModuleNotFoundError。CI 就是这么调的。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db_repository import open_db, upsert_index_prices  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="同步沪深300 指数收盘价")
    ap.add_argument("--db", default="hs300.db")
    ap.add_argument("--count", type=int, default=700,
                    help="抓取的指数日 K 根数（需覆盖库里的交易日）")
    ap.add_argument("--dry-run", action="store_true", help="只看，不写库")
    args = ap.parse_args()

    from index_data_provider import fetch_index_daily

    print("抓取沪深300 指数日 K...", flush=True)
    try:
        bars, source = fetch_index_daily(count=args.count)
    except Exception as exc:
        print("ERROR: 指数日 K 抓取失败：%s" % exc, file=sys.stderr)
        print("       研究页的「超额」指标将不可得（不会算错，但也没有超额结论）",
              file=sys.stderr)
        return 1

    if not bars:
        print("ERROR: 指数日 K 返回空列表", file=sys.stderr)
        return 1

    print("  %s：%d 根（%s ~ %s）" % (source, len(bars), bars[0].date, bars[-1].date))

    rows = [{"date": b.date, "close": b.close, "source": source} for b in bars]
    if args.dry_run:
        print("dry-run：不写库")
        return 0

    conn = open_db(args.db)
    try:
        n = upsert_index_prices(conn, rows)
    finally:
        conn.close()
    print("写入 %d 条" % n)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
