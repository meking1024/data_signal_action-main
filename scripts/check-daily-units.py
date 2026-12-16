#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""U4/U8：日线成交量/金额单位量级审计（只读）。

用法：
    python scripts/check-daily-units.py                 # 全库审计
    python scripts/check-daily-units.py --code 600519   # 单标的
    python scripts/check-daily-units.py --json          # 机器可读

判定：amount / (volume × close) 应在 [--ratio-min, --ratio-max]（默认 0.01–100）内。
越界通常意味着某源 volume 是「手」而非「股」，或 amount 是「万元/亿元」而非「元」。
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = REPO_ROOT / "data" / "stock_analysis.db"


def _quantile(values: List[float], q: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(round(q * (len(ordered) - 1)))))
    return ordered[index]


def audit(db_path: Path, code: str | None, ratio_min: float, ratio_max: float, sample: int) -> Dict[str, Any]:
    if not db_path.exists():
        raise SystemExit(f"数据库不存在: {db_path}")

    where = ["volume IS NOT NULL", "volume > 0", "amount IS NOT NULL", "amount > 0", "close IS NOT NULL", "close > 0"]
    params: List[Any] = []
    if code:
        where.append("code = ?")
        params.append(code)
    sql = (
        "SELECT code, date, data_source, close, volume, amount FROM stock_daily WHERE "
        + " AND ".join(where)
    )

    ratios: List[float] = []
    suspects: List[Dict[str, Any]] = []
    by_source: Dict[str, Dict[str, int]] = {}
    total = 0

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        for row_code, row_date, source, close, volume, amount in conn.execute(sql, params):
            total += 1
            ratio = float(amount) / (float(volume) * float(close))
            source_key = source or "Unknown"
            bucket = by_source.setdefault(source_key, {"rows": 0, "suspects": 0})
            bucket["rows"] += 1
            ratios.append(ratio)
            if ratio < ratio_min or ratio > ratio_max or not math.isfinite(ratio):
                bucket["suspects"] += 1
                if len(suspects) < sample:
                    suspects.append(
                        {
                            "code": row_code,
                            "date": str(row_date),
                            "data_source": source_key,
                            "close": float(close),
                            "volume": float(volume),
                            "amount": float(amount),
                            "ratio": round(ratio, 6),
                        }
                    )
    finally:
        conn.close()

    return {
        "db": str(db_path),
        "code_filter": code,
        "ratio_range": [ratio_min, ratio_max],
        "rows_checked": total,
        "ratio_quantiles": {
            "p01": round(_quantile(ratios, 0.01), 6) if ratios else None,
            "p50": round(statistics.median(ratios), 6) if ratios else None,
            "p99": round(_quantile(ratios, 0.99), 6) if ratios else None,
        },
        "suspect_rows": sum(item["suspects"] for item in by_source.values()),
        "by_source": by_source,
        "samples": suspects,
    }


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="日线成交量/金额单位量级审计（只读）")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 库路径")
    parser.add_argument("--code", default=None, help="只查某个标的")
    parser.add_argument("--ratio-min", type=float, default=0.01)
    parser.add_argument("--ratio-max", type=float, default=100.0)
    parser.add_argument("--sample", type=int, default=10, help="输出样例条数")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    report = audit(Path(args.db), args.code, args.ratio_min, args.ratio_max, args.sample)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        q = report["ratio_quantiles"]
        print(f"库: {report['db']}")
        print(f"检查行数: {report['rows_checked']}")
        print(f"ratio 分位: p01={q['p01']} p50={q['p50']} p99={q['p99']}（正常应接近 1）")
        print(f"越界行数: {report['suspect_rows']}")
        for source, bucket in sorted(report["by_source"].items()):
            flag = "⚠️" if bucket["suspects"] else "  "
            print(f"  {flag} {source}: {bucket['suspects']}/{bucket['rows']}")
        if report["samples"]:
            print("样例:")
            for item in report["samples"]:
                print(
                    f"  {item['code']} {item['date']} {item['data_source']} "
                    f"close={item['close']} volume={item['volume']} amount={item['amount']} ratio={item['ratio']}"
                )
        print("结论: " + ("发现单位可疑，按样例核对源定义" if report["suspect_rows"] else "未发现量级异常"))

    return 1 if report["suspect_rows"] else 0


if __name__ == "__main__":
    sys.exit(main())
