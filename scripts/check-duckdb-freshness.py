#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地同花顺 DuckDB 日线新鲜度检查（D1 健康检查）。

背景：`HithinkDuckDbFetcher` 在库内最新日期落后请求日 3 个自然日以上时抛
`DataFetchError` 并回退网络源，这个回退是静默的——只有翻日志才知道主源长期
没参与服务。本脚本把「库内最新交易日」与「最近已收盘交易日」的差距算出来，
落后超过阈值就以非零退出码告警，便于挂到 cron / 定时任务 / 监控里。

用法：
    python scripts/check-duckdb-freshness.py                # 人类可读
    python scripts/check-duckdb-freshness.py --json          # 机器可读
    python scripts/check-duckdb-freshness.py --tolerance 5   # 自定义阈值（交易日）
    python scripts/check-duckdb-freshness.py --db /path/to/market.duckdb

退出码：0 = 正常；1 = 落后超阈值（或库不可读）；2 = 参数/依赖错误。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# A 股收盘 + 结算缓冲；早于该时刻不要求当天 bar 已入库
_CN_CLOSE_BUFFER_MINUTES = 15 * 60 + 30


def _default_db_path() -> str:
    from data_provider.hithink_duckdb_fetcher import default_db_path

    return default_db_path() or ""


def _latest_bar_date(db_path: str) -> Optional[date]:
    import duckdb

    con = duckdb.connect(os.path.abspath(os.path.expanduser(db_path)), read_only=True)
    try:
        row = con.execute("SELECT max(date) FROM v_daily_qfq").fetchone()
    finally:
        con.close()
    if not row or row[0] is None:
        return None
    return row[0]


def _last_closed_session(as_of: date, now: datetime) -> date:
    """当天未收盘时，不要求当天 bar；否则以当天为界。"""
    today = now.date()
    minutes = now.hour * 60 + now.minute
    if as_of <= today and minutes < _CN_CLOSE_BUFFER_MINUTES:
        return as_of - timedelta(days=1)
    return as_of


def _staleness(latest: date, upto: date) -> tuple[int, bool, Optional[date]]:
    """返回 (落后交易日数, 是否用到真实日历, 这段时间内最后一个交易日)。"""
    if upto <= latest:
        return 0, True, latest
    try:
        from src.core.trading_calendar import get_trading_dates

        sessions = get_trading_dates("cn", latest + timedelta(days=1), upto)
        if sessions is not None:
            last = sessions[-1].date() if len(sessions) else latest
            return len(sessions), True, last
    except Exception:  # noqa: BLE001 - 日历缺失时降级，不阻断检查
        pass
    # 降级：工作日近似。会高估（不含法定节假日），仅用于给出量级。
    days = 0
    last = latest
    cursor = latest + timedelta(days=1)
    while cursor <= upto:
        if cursor.weekday() < 5:
            days += 1
            last = cursor
        cursor += timedelta(days=1)
    return days, False, last


def main() -> int:
    parser = argparse.ArgumentParser(description="检查本地 DuckDB 日线是否陈旧")
    parser.add_argument("--db", default=None, help="DuckDB 路径，默认取 fetcher 约定位置")
    parser.add_argument("--tolerance", type=int, default=3, help="允许落后的交易日数，默认 3")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--as-of", default=None, help="以指定日期为今天（YYYY-MM-DD），用于回放测试")
    args = parser.parse_args()

    db_path = args.db or _default_db_path()
    if not db_path or not os.path.isfile(db_path):
        payload = {"status": "error", "reason": "db_missing", "db": db_path}
        print(json.dumps(payload, ensure_ascii=False) if args.json else f"[ERROR] 库不存在: {db_path}")
        return 2

    try:
        from zoneinfo import ZoneInfo

        now = datetime.now(ZoneInfo("Asia/Shanghai"))
    except Exception:  # noqa: BLE001
        now = datetime.now()

    as_of = date.fromisoformat(args.as_of) if args.as_of else now.date()

    try:
        latest = _latest_bar_date(db_path)
    except ImportError:
        print("[ERROR] 未安装 duckdb，无法检查", file=sys.stderr)
        return 2
    if latest is None:
        payload = {"status": "error", "reason": "empty_table", "db": db_path}
        print(json.dumps(payload, ensure_ascii=False) if args.json else f"[ERROR] v_daily_qfq 无数据: {db_path}")
        return 1

    upto = _last_closed_session(as_of, now)
    lag, calendar_ok, last_session = _staleness(latest, upto)
    stale = lag > args.tolerance

    payload = {
        "status": "stale" if stale else "ok",
        "db": db_path,
        "db_mtime": datetime.fromtimestamp(os.path.getmtime(db_path)).isoformat(timespec="seconds"),
        "latest_bar_date": latest.isoformat(),
        "expected_through": (last_session or upto).isoformat(),
        "lag_sessions": lag,
        "lag_unit": "trading_sessions" if calendar_ok else "business_days_approx",
        "tolerance_sessions": args.tolerance,
        "hint": (
            "执行 `hithink-finance data sync` 补增量；当前 fetcher 会在陈旧时回退网络源"
            if stale
            else "新鲜度正常"
        ),
    }

    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        prefix = "[WARN]" if stale else "[OK]"
        print(f"{prefix} 本地 DuckDB 日线最新 {payload['latest_bar_date']}，"
              f"应到 {payload['expected_through']}，落后 {lag} {'交易日' if calendar_ok else '工作日(近似)'}"
              f"（阈值 {args.tolerance}）")
        if not calendar_ok:
            print("       注：交易日历不可用，已降级为工作日近似，实际落后不会更多")
        print(f"       {payload['hint']}")
    return 1 if stale else 0


if __name__ == "__main__":
    raise SystemExit(main())