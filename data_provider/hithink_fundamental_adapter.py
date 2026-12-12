# -*- coding: utf-8 -*-
"""同花顺官方财务数据适配器（A 股）。

把同花顺 REST 的季度利润表 / 财务指标 / 现金流量表，归一成
``AkshareFundamentalAdapter.get_fundamental_bundle`` 相同的 bundle 结构，
供 ``DataFetcherManager.get_fundamental_context`` 作为优先来源使用。

特点：
- 单只股票通常 3 次请求、总耗时 < 2 秒，远快于 AkShare 财务包（本机实测约 74 秒）。
- 任一子调用失败只影响对应字段，不阻断整体 bundle。
- 未配置 ``HITHINK_FINANCE_API_KEY`` 时不启用，零副作用。
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from .hithink_finance_client import HithinkFinanceClient, HithinkClientError

logger = logging.getLogger(__name__)

CST = timezone(timedelta(hours=8))

# 指标 index_id -> bundle 字段
_GROWTH_KEYS = {
    "calculate_operating_income_yoy_growth_ratio": "revenue_yoy",
    "calculate_parent_holder_net_profit_yoy_growth_ratio": "net_profit_yoy",
    "index_weighted_avg_roe": "roe",
    "sale_gross_margin": "gross_margin",
}


def _safe_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _ms_to_date(value: Any) -> Optional[str]:
    ms = _safe_float(value)
    if ms is None:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000.0, tz=CST).date().isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _latest_quarter(item: list[Dict[str, Any]]) -> Optional[tuple[int, int]]:
    """从利润表条目中取最新报告期 (fiscal_year, quarter)。"""
    best: Optional[tuple[int, int, int]] = None
    for row in item:
        year = _safe_float(row.get("fiscal_year"))
        period = str(row.get("fiscal_period") or "").upper()
        if year is None or not period.startswith("Q"):
            continue
        try:
            quarter = int(period[1:])
        except ValueError:
            continue
        end_ms = _safe_float(row.get("period_end_ms")) or 0.0
        candidate = (int(year), quarter, int(end_ms))
        if best is None or candidate[2] > best[2]:
            best = candidate
    if best is None:
        return None
    return best[0], best[1]


class HithinkFundamentalAdapter:
    """同花顺财务 bundle 适配器。"""

    def __init__(self, client: HithinkFinanceClient) -> None:
        self._client = client

    @property
    def is_available(self) -> bool:
        return bool(self._client and self._client.is_available)

    def get_fundamental_bundle(self, stock_code: str) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "status": "not_supported",
            "growth": {},
            "earnings": {},
            "institution": {},
            "source_chain": [],
            "errors": [],
        }
        if not self.is_available:
            return result

        from .hithink_finance_fetcher import to_thscode

        try:
            thscode = to_thscode(stock_code)
        except Exception as exc:  # noqa: BLE001 - 非法代码直接返回空 bundle
            result["errors"].append(f"unsupported_code:{exc}")
            return result

        income_rows = self._fetch_items(
            "/api/a-share/financials/income-statements",
            {"thscode": thscode, "period": "quarterly", "limit": 2},
            result,
        )
        latest_period = _latest_quarter(income_rows)
        latest_row = self._latest_income_row(income_rows)

        indicators: Dict[str, float] = {}
        if latest_period is not None:
            indicators = self._fetch_indicators(thscode, latest_period[0], latest_period[1], result)

        growth_payload: Dict[str, Optional[float]] = {}
        for index_id, field in _GROWTH_KEYS.items():
            if index_id in indicators:
                growth_payload[field] = indicators[index_id]
        if any(v is not None for v in growth_payload.values()):
            result["growth"] = growth_payload
            result["source_chain"].append("growth:hithink_indicators")

        cash_flow_rows = self._fetch_items(
            "/api/a-share/financials/cash-flow-statements",
            {"thscode": thscode, "period": "quarterly", "limit": 1},
            result,
        )
        operating_cash_flow = None
        if cash_flow_rows:
            operating_cash_flow = _safe_float(cash_flow_rows[0].get("act_cash_flow_net"))

        financial_report: Dict[str, Any] = {}
        if latest_row:
            financial_report = {
                "report_date": _ms_to_date(latest_row.get("period_end_ms")),
                "revenue": _safe_float(latest_row.get("operating_income")),
                "net_profit_parent": _safe_float(latest_row.get("parent_holder_net_profit")),
                "operating_cash_flow": operating_cash_flow,
                "roe": growth_payload.get("roe"),
            }
            financial_report = {k: v for k, v in financial_report.items() if v is not None}
        elif operating_cash_flow is not None:
            financial_report = {"operating_cash_flow": operating_cash_flow}

        if any(k != "report_date" for k in financial_report):
            result["earnings"]["financial_report"] = financial_report
            result["source_chain"].append("earnings:hithink_statements")

        has_content = bool(result["growth"] or result["earnings"])
        result["status"] = "partial" if has_content else "not_supported"
        return result

    def _fetch_items(self, path: str, params: Dict[str, Any], result: Dict[str, Any]) -> list[Dict[str, Any]]:
        try:
            payload = self._client._get(path, params)
        except HithinkClientError as exc:
            result["errors"].append(f"{path.rsplit('/', 1)[-1]}:{str(exc)[:80]}")
            return []
        data = payload if isinstance(payload, dict) else None
        items = data.get("item") if isinstance(data, dict) else None
        return [row for row in (items or []) if isinstance(row, dict)]

    def _latest_income_row(self, rows: list[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not rows:
            return None
        return max(rows, key=lambda row: _safe_float(row.get("period_end_ms")) or 0.0)

    def _fetch_indicators(
        self,
        thscode: str,
        fiscal_year: int,
        quarter: int,
        result: Dict[str, Any],
    ) -> Dict[str, float]:
        try:
            payload = self._client._get(
                "/api/a-share/financials/indicators",
                {"thscode": thscode, "report": f"{fiscal_year}-{quarter}"},
            )
        except HithinkClientError as exc:
            result["errors"].append(f"indicators:{str(exc)[:80]}")
            return {}
        data = payload if isinstance(payload, dict) else None
        abilities = data.get("abilities") if isinstance(data, dict) else None
        values: Dict[str, float] = {}
        for ability in abilities or []:
            for indicator in ability.get("indicators") or []:
                index_id = str(indicator.get("index_id") or "")
                parsed = _safe_float(indicator.get("value"))
                if index_id and parsed is not None:
                    values[index_id] = parsed
        return values
