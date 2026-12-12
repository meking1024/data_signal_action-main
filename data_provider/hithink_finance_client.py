# -*- coding: utf-8 -*-
"""同花顺官方金融数据服务的轻量 HTTP 客户端。

与 `HithinkFinanceFetcher` 共用同一套鉴权与限流约定，但只暴露
「非日线」类接口（涨停池等），供热点/题材等上层业务使用。
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

import requests

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://fuyao.aicubes.cn"
_MIN_REQUEST_INTERVAL_SECONDS = 0.25
CST = timezone(timedelta(hours=8))

_request_lock = threading.Lock()
_last_request_at = 0.0


class HithinkClientError(RuntimeError):
    """同花顺接口调用失败（含限流、鉴权、上游不可用）。"""


def _throttle() -> None:
    global _last_request_at
    with _request_lock:
        now = time.monotonic()
        wait = _last_request_at + _MIN_REQUEST_INTERVAL_SECONDS - now
        if wait > 0:
            time.sleep(wait)
        _last_request_at = time.monotonic()


def date_to_ms(day: date) -> int:
    """Asia/Shanghai 零点毫秒时间戳（显式 UTC+8，避免依赖本机时区）。"""
    dt = datetime(day.year, day.month, day.day).replace(tzinfo=CST)
    return int(dt.timestamp() * 1000)


class HithinkFinanceClient:
    """最小化 HTTP 客户端，只实现热点题材需要的接口。"""

    def __init__(
        self,
        api_key: Optional[str],
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 10.0,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = max(1.0, float(timeout))

    @property
    def is_available(self) -> bool:
        return bool(self.api_key)

    def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        if not self.api_key:
            raise HithinkClientError("HITHINK_FINANCE_API_KEY 未配置")
        _throttle()
        try:
            response = requests.get(
                f"{self.base_url}{path}",
                params=params,
                headers={"X-api-key": self.api_key},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise HithinkClientError(f"请求失败: {exc}") from exc
        if response.status_code == 429:
            raise HithinkClientError("触发限流 (HTTP 429)")
        try:
            payload = response.json()
        except ValueError as exc:
            raise HithinkClientError(f"响应非 JSON (HTTP {response.status_code})") from exc
        code = payload.get("code")
        if code != 0:
            raise HithinkClientError(
                f"接口失败 (code={code}, HTTP {response.status_code}): {payload.get('message')}"
            )
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    def get_limit_up_pool(
        self,
        *,
        day: Optional[date] = None,
        page: int = 1,
        size: int = 200,
        sort_field: str = "seal_money",
        sort_dir: str = "desc",
    ) -> dict[str, Any]:
        """返回涨停股票池 `data`（含 pagination 与 item）。"""
        params: dict[str, Any] = {
            "page": max(1, int(page)),
            "size": max(1, min(int(size), 200)),
            "sort_field": sort_field,
            "sort_dir": sort_dir,
        }
        if day is not None:
            params["date_ms"] = date_to_ms(day)
        return self._get("/api/a-share/special-data/limit-up-pool", params)

    def fetch_limit_up_items(
        self,
        *,
        day: Optional[date] = None,
        size: int = 200,
        max_pages: int = 5,
    ) -> tuple[list[dict[str, Any]], Optional[date]]:
        """拉取某交易日全部涨停股；空/失败时向最近 7 个自然日回溯。

        Returns:
            (items, 实际数据日期)，失败时抛出 HithinkClientError。
        """
        target_day = day or date.today()
        last_error: Optional[HithinkClientError] = None
        for offset in range(0, 7):
            candidate = target_day - timedelta(days=offset)
            try:
                items = self._fetch_day(candidate, size=size, max_pages=max_pages)
            except HithinkClientError as exc:
                last_error = exc
                continue
            if items:
                return items, candidate
        if last_error is not None:
            raise last_error
        return [], None

    def _fetch_day(self, day: date, *, size: int, max_pages: int) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            data = self.get_limit_up_pool(day=day, page=page, size=size)
            page_items = data.get("item")
            if not isinstance(page_items, list):
                page_items = []
            items.extend(item for item in page_items if isinstance(item, dict))
            pagination = data.get("pagination")
            total_pages = 0
            if isinstance(pagination, dict):
                try:
                    total_pages = int(pagination.get("pages") or 0)
                except (TypeError, ValueError):
                    total_pages = 0
            if not page_items or page >= total_pages:
                break
        return items
