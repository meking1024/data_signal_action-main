#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一次性回填：stock_daily 的 adjust_mode 与 pct_chg。

背景（简报 2026-12-12 第 1 批 1-1 / 1-2）：
- ``adjust_mode`` 列本次新增，存量 4078 行全为 NULL，无法事后识别复权口径混用。
- ``pct_chg`` 历史值存在三类问题：首行被 fillna 成 0.0、跨源拼接后中间 bar 缺失
  导致与 close 序列不自洽、部分行为 NULL。

本脚本做两件事（幂等，可反复跑）：
1. 按 ``data_source`` → 复权模式的映射回填 ``adjust_mode``（未知来源保持 NULL）。
2. 按同一 ``close`` 序列的链式差分重算 ``pct_chg``；与库内值偏差超过容差才改写。
   序列首行无昨收、无法判定，保留原值不动（不做猜测）。

用法：
    python scripts/backfill-daily-adjust-mode-and-pct-chg.py --dry-run
    python scripts/backfill-daily-adjust-mode-and-pct-chg.py
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import select  # noqa: E402

from src.storage import (  # noqa: E402
    DatabaseManager,
    StockDaily,
    _PCT_CHG_TOLERANCE_PP,
    _STOCK_DAILY_ADJUST_MODE_BY_SOURCE,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只统计将要改动的行数，不写库",
    )
    parser.add_argument(
        "--code",
        default=None,
        help="只处理指定股票代码（默认全量）",
    )
    args = parser.parse_args()

    db = DatabaseManager()

    total_modes = 0
    total_pct = 0
    per_mode = defaultdict(int)

    with db.get_session() as session:
        code_rows = session.execute(
            select(StockDaily.code).distinct().order_by(StockDaily.code)
        ).scalars().all()
        if args.code:
            code_rows = [c for c in code_rows if c == args.code]

        print(f"待处理标的数：{len(code_rows)}")

        # --- 1) 回填 adjust_mode ---
        for source, mode in _STOCK_DAILY_ADJUST_MODE_BY_SOURCE.items():
            rows = session.execute(
                select(StockDaily).where(
                    StockDaily.data_source == source,
                    StockDaily.adjust_mode.is_(None),
                )
            ).scalars().all()
            if not rows:
                continue
            per_mode[source] = len(rows)
            total_modes += len(rows)
            if not args.dry_run:
                for row in rows:
                    row.adjust_mode = mode

        # --- 2) 重算 pct_chg ---
        for code in code_rows:
            rows = session.execute(
                select(StockDaily)
                .where(StockDaily.code == code)
                .order_by(StockDaily.date)
            ).scalars().all()

            prev_close = None
            changed = 0
            for row in rows:
                close = row.close
                ref = None
                if close is not None and prev_close is not None and prev_close > 0:
                    ref = (float(close) - float(prev_close)) / float(prev_close) * 100

                if ref is not None:
                    current = row.pct_chg
                    if current is None or abs(float(current) - ref) > _PCT_CHG_TOLERANCE_PP:
                        if not args.dry_run:
                            row.pct_chg = ref
                        changed += 1
                # 首行无昨收：保留原值，不做猜测

                if close is not None:
                    prev_close = float(close)

            if changed:
                total_pct += changed
                print(f"  {code}: pct_chg 待修正 {changed} 条")

        if args.dry_run:
            session.rollback()
        else:
            session.commit()

    print("\n=== 汇总 ===")
    print(f"adjust_mode 回填：{total_modes} 行 {dict(per_mode) if per_mode else ''}")
    print(f"pct_chg 修正：{total_pct} 行")
    print(f"容差：±{_PCT_CHG_TOLERANCE_PP}pp")
    if args.dry_run:
        print("（dry-run，未写库）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())