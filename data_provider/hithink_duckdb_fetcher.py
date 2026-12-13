# -*- coding: utf-8 -*-
"""
===================================
HithinkDuckDbFetcher - 同花顺本地 DuckDB 日线源
===================================

数据来源：`hithink-finance data sync` 落地的本地库（默认
`~/Library/Application Support/hithink-finance/data/market.duckdb`，视图 `v_daily_qfq`）。

特点：
1. 完全离线，回测批量补数不再受网络与 5 QPS 限流影响
2. 前复权口径与同花顺 REST 一致（同一份上游数据）
3. 数据新鲜度不足（本地库最大日期明显落后于请求窗口）时主动抛错，
   交由上层回退到 REST / akshare，避免用陈旧数据算回测

仅在本地库文件存在且 `duckdb` 可导入时实例化，否则跳过。
"""

import logging
import os
import sys
import threading
from datetime import date, datetime, timedelta
from typing import Any, Optional

import pandas as pd

from .base import BaseFetcher, DataFetchError
from .hithink_finance_fetcher import to_thscode

logger = logging.getLogger(__name__)

DEFAULT_DB_RELATIVE_PATH = "Library/Application Support/hithink-finance/data/market.duckdb"
_STALENESS_TOLERANCE_DAYS = 3

_connection_lock = threading.Lock()
_query_lock = threading.Lock()
_connections: dict[str, Any] = {}


def default_db_path() -> Optional[str]:
    """按 CLI 约定推断本地库位置（仅 macOS）。"""
    if sys.platform == "darwin":
        return os.path.expanduser(f"~/{DEFAULT_DB_RELATIVE_PATH}")
    return None


def _connect(db_path: str) -> Any:
    import duckdb  # 延迟导入：未安装 duckdb 时不影响其他数据源

    resolved = os.path.abspath(os.path.expanduser(db_path))
    with _connection_lock:
        con = _connections.get(resolved)
        if con is None:
            con = duckdb.connect(resolved, read_only=True)
            _connections[resolved] = con
        return con


class HithinkDuckDbFetcher(BaseFetcher):
    """读取同花顺本地 DuckDB 的 A 股前复权日线。"""

    name = "HithinkDuckDbFetcher"
    priority = 1

    def __init__(self, db_path: Optional[str] = None, *, priority: Optional[int] = None) -> None:
        self.db_path = (db_path or default_db_path() or "").strip()
        if priority is not None:
            self.priority = int(priority)

    @property
    def is_available(self) -> bool:
        return bool(self.db_path) and os.path.isfile(self.db_path)

    def _fetch_raw_data(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        if not self.is_available:
            raise DataFetchError(f"[{self.name}] 本地 DuckDB 不存在: {self.db_path}")

        thscode = to_thscode(stock_code)
        query_start = _parse_date(start_date)
        query_end = _parse_date(end_date)
        # 多取 30 个自然日，供上层计算均线等指标时有前置数据
        fetch_start = query_start - timedelta(days=30)
        sql = (
            "SELECT date, open, high, low, close, volume, amount "
            "FROM v_daily_qfq "
            "WHERE thscode = ? AND date BETWEEN ? AND ? "
            "ORDER BY date"
        )
        try:
            con = _connect(self.db_path)
            # DuckDB Python 连接不保证多线程并发安全，统一串行化查询
            with _query_lock:
                rows = con.execute(sql, [thscode, fetch_start, query_end]).fetchdf()
        except Exception as exc:  # noqa: BLE001 - 任何本地库异常都回退远端源
            raise DataFetchError(f"[{self.name}] {thscode} 本地库查询失败: {exc}") from exc

        if rows is None or rows.empty:
            raise DataFetchError(f"[{self.name}] {thscode} 本地库无 {start_date}~{end_date} 数据")

        latest = pd.to_datetime(rows["date"]).max().date()
        if latest < query_end - timedelta(days=_STALENESS_TOLERANCE_DAYS):
            raise DataFetchError(
                f"[{self.name}] 本地库数据陈旧: 最新 {latest} < 请求 {query_end}，"
                "请执行 hithink-finance data sync"
            )
        return rows

    def _normalize_data(self, df: pd.DataFrame, stock_code: str) -> pd.DataFrame:
        df = df.copy()
        if df.empty:
            return df
        df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
        for column in ("open", "high", "low", "close", "volume", "amount"):
            if column in df.columns:
                df[column] = pd.to_numeric(df[column], errors="coerce")
        df = df.dropna(subset=["close"])
        pct = df["close"].pct_change() * 100
        # 保留首行 NaN（无昨收），交由落库层按库内昨收重算，不用 0.0 冒充平盘。
        pct = pct.replace([float("inf"), float("-inf")], float("nan"))
        df["pct_chg"] = pct
        return df[["date", "open", "high", "low", "close", "volume", "amount", "pct_chg"]]


def _parse_date(value: str) -> date:
    return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
