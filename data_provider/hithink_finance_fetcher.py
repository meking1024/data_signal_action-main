# -*- coding: utf-8 -*-
"""
===================================
HithinkFinanceFetcher - 同花顺金融数据服务
===================================

数据来源：同花顺官方 A 股金融数据服务（https://fuyao.aicubes.cn）
特点：官方数据源、无需爬虫、前/后复权可切换、单次 10 年窗口

接入方式：REST `GET /api/a-share/prices/historical`，通过 `X-api-key` 鉴权。
仅在配置 `HITHINK_FINANCE_API_KEY` 时实例化，未配置则跳过，不影响既有数据源链。

限流：服务端按实例限制约 5 QPS（超限返回 code=4001 / HTTP 429），
因此本模块内置最小请求间隔，超限时抛 RateLimitError 交由上层熔断/降级。
"""

import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import pandas as pd
import requests

from .base import BaseFetcher, DataFetchError, RateLimitError

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://fuyao.aicubes.cn"
CST = timezone(timedelta(hours=8))
_MIN_REQUEST_INTERVAL_SECONDS = 0.25  # ≈4 QPS，留余量给服务端 5 QPS 限制

_request_lock = threading.Lock()
_last_request_at = 0.0


def to_thscode(stock_code: str) -> str:
    """把裸代码归一为同花顺完整代码（600519 -> 600519.SH）。

    已带 .SH/.SZ/.BJ 后缀的输入原样保留。
    """
    code = (stock_code or "").strip().upper()
    if not code:
        raise DataFetchError("[HithinkFinanceFetcher] empty stock code")
    if "." in code:
        return code

    digits = code
    if digits.startswith(("SH", "SZ", "BJ")) and digits[2:].isdigit():
        return f"{digits[2:]}.{digits[:2]}"
    if not digits.isdigit() or len(digits) != 6:
        raise DataFetchError(f"[HithinkFinanceFetcher] unsupported code: {stock_code}")

    if digits.startswith(("60", "68", "90", "11", "50", "51", "56", "58")):
        return f"{digits}.SH"
    if digits.startswith(("00", "30", "12", "15", "16", "18", "20")):
        return f"{digits}.SZ"
    if digits.startswith(("4", "8", "92")):
        return f"{digits}.BJ"
    raise DataFetchError(f"[HithinkFinanceFetcher] unsupported code: {stock_code}")


class HithinkFinanceFetcher(BaseFetcher):
    """同花顺官方 A 股日线数据源。"""

    name = "HithinkFinanceFetcher"
    priority = 0

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        timeout: float = 10.0,
        base_url: Optional[str] = None,
        adjust: str = "forward",
        priority: Optional[int] = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.timeout = max(1.0, float(timeout))
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.adjust = adjust if adjust in {"none", "forward", "backward"} else "forward"
        if priority is not None:
            self.priority = int(priority)

    @property
    def is_available(self) -> bool:
        return bool(self.api_key)

    def _throttle(self) -> None:
        global _last_request_at
        with _request_lock:
            now = time.monotonic()
            wait = _last_request_at + _MIN_REQUEST_INTERVAL_SECONDS - now
            if wait > 0:
                time.sleep(wait)
            _last_request_at = time.monotonic()

    @staticmethod
    def _to_ms(date_text: str) -> int:
        dt = datetime.strptime(date_text, "%Y-%m-%d")
        # 同花顺时间戳以 Asia/Shanghai 零点对齐（UTC+8）；显式 UTC+8 避免依赖本机时区
        return int(dt.replace(tzinfo=CST).timestamp() * 1000)

    def _fetch_raw_data(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        if not self.api_key:
            raise DataFetchError("[HithinkFinanceFetcher] HITHINK_FINANCE_API_KEY 未配置")

        thscode = to_thscode(stock_code)
        params = {
            "thscode": thscode,
            "interval": "1d",
            "start": self._to_ms(start_date),
            "end": self._to_ms(end_date),
            "adjust": self.adjust,
        }

        self._throttle()
        try:
            response = requests.get(
                f"{self.base_url}/api/a-share/prices/historical",
                params=params,
                headers={"X-api-key": self.api_key},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise DataFetchError(f"[HithinkFinanceFetcher] {thscode} 请求失败: {exc}") from exc

        if response.status_code == 429:
            raise RateLimitError(f"[HithinkFinanceFetcher] {thscode} 触发限流 (HTTP 429)")

        try:
            payload = response.json()
        except ValueError as exc:
            raise DataFetchError(
                f"[HithinkFinanceFetcher] {thscode} 响应非 JSON (HTTP {response.status_code})"
            ) from exc

        code = payload.get("code")
        if code == 4001:
            raise RateLimitError(f"[HithinkFinanceFetcher] {thscode} 频率超限 (code=4001)")
        if code in (2001, 2003):
            raise DataFetchError(
                f"[HithinkFinanceFetcher] API Key 失效或无权限 (code={code}): {payload.get('message')}"
            )
        if code != 0 or response.status_code != 200:
            raise DataFetchError(
                f"[HithinkFinanceFetcher] {thscode} 接口失败 (HTTP {response.status_code}, code={code}): "
                f"{payload.get('message')}"
            )

        items = ((payload.get("data") or {}).get("item")) or []
        if not items:
            return pd.DataFrame(columns=["date", "open", "high", "low", "close", "volume", "amount"])

        frame = pd.DataFrame(items)
        frame["date"] = (
            pd.to_datetime(frame["date_ms"], unit="ms", utc=True)
            .dt.tz_convert("Asia/Shanghai")
            .dt.strftime("%Y-%m-%d")
        )
        return frame[
            ["date", "open_price", "high_price", "low_price", "close_price", "volume", "turnover"]
        ].rename(
            columns={
                "open_price": "open",
                "high_price": "high",
                "low_price": "low",
                "close_price": "close",
                "turnover": "amount",
            }
        )

    def _normalize_data(self, df: pd.DataFrame, stock_code: str) -> pd.DataFrame:
        df = df.copy()
        if df.empty:
            return df

        for column in ("open", "high", "low", "close", "volume", "amount"):
            if column in df.columns:
                df[column] = pd.to_numeric(df[column], errors="coerce")

        df = df.dropna(subset=["close"])
        # 接口返回顺序不保证升序；不先排序，pct_change 会整列错位到
        # “下一行”的昨收（603799 2026-12-09 符号错误证据）。
        df = df.sort_values("date", kind="stable").reset_index(drop=True)
        pct = df["close"].pct_change() * 100
        pct = pct.fillna(0).replace([float('inf'), float('-inf')], 0.0)
        df["pct_chg"] = pct
        return df[["date", "open", "high", "low", "close", "volume", "amount", "pct_chg"]]
