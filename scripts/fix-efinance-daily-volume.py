#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修复历史 EfinanceFetcher 日线 volume：手 → 股（U4）。

背景：`efinance` 的「成交量」单位是「手」，入库前未 ×100，导致 `stock_daily` 内
EfinanceFetcher 的 volume 比 Akshare / HithinkFinance 小 100 倍。
代码侧已在 `_normalize_data` 修正，本脚本只处理**存量行**。

用法：
    python scripts/fix-efinance-daily-volume.py            # 只看会改哪些（dry-run，默认）
    python scripts/fix-efinance-daily-volume.py --apply    # 实际写库（先备份）

安全条件（三条同时满足才改）：
    1. data_source = 'EfinanceFetcher'
    2. volume / amount / close 均 > 0
    3. amount / (volume × close) > 10 —— 明显是「手」的量级；已在股口径的行不会被二次放大
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = REPO_ROOT / "data" / "stock_analysis.db"
MIN_RATIO = 10.0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="修复 EfinanceFetcher 日线 volume 单位（手→股）")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--apply", action="store_true", help="实际写库（默认只预览）")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    if not db_path.exists():
        raise SystemExit(f"数据库不存在: {db_path}")

    where = (
        "data_source = 'EfinanceFetcher' AND volume > 0 AND amount > 0 AND close > 0 "
        f"AND (amount / (volume * close)) > {MIN_RATIO}"
    )

    conn = sqlite3.connect(str(db_path))
    try:
        total = conn.execute("SELECT COUNT(*) FROM stock_daily WHERE data_source = 'EfinanceFetcher'").fetchone()[0]
        target = conn.execute(f"SELECT COUNT(*) FROM stock_daily WHERE {where}").fetchone()[0]
        samples = conn.execute(
            f"SELECT code, date, close, volume, amount, amount / (volume * close) AS ratio "
            f"FROM stock_daily WHERE {where} ORDER BY date DESC LIMIT 5"
        ).fetchall()

        report = {
            "db": str(db_path),
            "efinance_rows": total,
            "rows_to_fix": target,
            "min_ratio": MIN_RATIO,
            "applied": False,
            "samples": [
                {
                    "code": row[0],
                    "date": str(row[1]),
                    "close": row[2],
                    "volume": row[3],
                    "amount": row[4],
                    "ratio": round(row[5], 4),
                }
                for row in samples
            ],
        }

        if args.apply and target:
            backup = db_path.with_name(
                f"{db_path.name}.bak.{datetime.now().strftime('%Y%m%d%H%M%S')}"
            )
            shutil.copy2(db_path, backup)
            conn.execute(f"UPDATE stock_daily SET volume = volume * 100 WHERE {where}")
            conn.commit()
            report["applied"] = True
            report["backup"] = str(backup)
            report["updated"] = target

        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(f"库: {report['db']}")
            print(f"EfinanceFetcher 行数: {report['efinance_rows']}")
            print(f"待修复行数（ratio > {MIN_RATIO}）: {report['rows_to_fix']}")
            for item in report["samples"]:
                print(
                    f"  {item['code']} {item['date']} close={item['close']} "
                    f"volume={item['volume']} amount={item['amount']} ratio={item['ratio']}"
                )
            if report["applied"]:
                print(f"已修复 {report['updated']} 行；备份: {report['backup']}")
            else:
                print("dry-run：未写库。确认后加 --apply 执行。")
    finally:
        conn.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
