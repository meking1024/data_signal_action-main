# -*- coding: utf-8 -*-
"""同花顺财务 bundle 适配器单元测试。"""

from types import SimpleNamespace

import pytest

from data_provider.hithink_fundamental_adapter import HithinkFundamentalAdapter
from data_provider.hithink_finance_client import HithinkClientError

_INCOME = {
    "timestamp": 1790697600000,
    "item": [
        {
            "thscode": "600519.SH",
            "fiscal_year": 2026,
            "fiscal_period": "Q3",
            "period_end_ms": 1790697600000,
            "operating_income": 130970743649.04,
            "parent_holder_net_profit": 64467425981.95,
        },
        {
            "thscode": "600519.SH",
            "fiscal_year": 2026,
            "fiscal_period": "Q2",
            "period_end_ms": 1782748800000,
            "operating_income": 90703260964.48,
            "parent_holder_net_profit": 44200000000.0,
        },
    ],
}

_INDICATORS = {
    "thscode": "600519.SH",
    "report": "2026-3",
    "abilities": [
        {
            "ability": "growth",
            "indicators": [
                {"index_id": "calculate_operating_income_yoy_growth_ratio", "value": "1.95948900"},
                {"index_id": "calculate_parent_holder_net_profit_yoy_growth_ratio", "value": "-0.24652400"},
            ],
        },
        {
            "ability": "profitability",
            "indicators": [
                {"index_id": "index_weighted_avg_roe", "value": "24.4700"},
                {"index_id": "sale_gross_margin", "value": "89.5811"},
            ],
        },
    ],
}

_CASH_FLOW = {
    "item": [
        {
            "thscode": "600519.SH",
            "fiscal_year": 2026,
            "fiscal_period": "Q3",
            "act_cash_flow_net": 84058979832.29,
        }
    ]
}


class _FakeClient:
    def __init__(self, payloads=None, fail_paths=None):
        self.is_available = True
        self._payloads = payloads or {}
        self._fail_paths = set(fail_paths or [])

    def _get(self, path, params):
        if path in self._fail_paths:
            raise HithinkClientError("boom")
        return self._payloads.get(path, {})


def _adapter(payloads=None, fail_paths=None):
    return HithinkFundamentalAdapter(_FakeClient(payloads, fail_paths))


def test_bundle_maps_growth_earnings_and_cash_flow():
    adapter = _adapter(
        {
            "/api/a-share/financials/income-statements": _INCOME,
            "/api/a-share/financials/indicators": _INDICATORS,
            "/api/a-share/financials/cash-flow-statements": _CASH_FLOW,
        }
    )

    bundle = adapter.get_fundamental_bundle("600519")

    assert bundle["status"] == "partial"
    assert bundle["growth"]["revenue_yoy"] == pytest.approx(1.959489)
    assert bundle["growth"]["net_profit_yoy"] == pytest.approx(-0.246524)
    assert bundle["growth"]["roe"] == pytest.approx(24.47)
    assert bundle["growth"]["gross_margin"] == pytest.approx(89.5811)
    report = bundle["earnings"]["financial_report"]
    assert report["revenue"] == pytest.approx(130970743649.04)
    assert report["net_profit_parent"] == pytest.approx(64467425981.95)
    assert report["operating_cash_flow"] == pytest.approx(84058979832.29)
    assert report["report_date"] == "2026-09-30"
    assert {entry.split(":")[0] for entry in bundle["source_chain"]} == {"growth", "earnings"}


def test_bundle_returns_not_supported_without_key():
    client = SimpleNamespace(is_available=False)
    adapter = HithinkFundamentalAdapter(client)

    bundle = adapter.get_fundamental_bundle("600519")

    assert bundle["status"] == "not_supported"
    assert bundle["growth"] == {}
    assert bundle["earnings"] == {}


def test_indicator_failure_keeps_earnings_and_records_error():
    adapter = _adapter(
        {
            "/api/a-share/financials/income-statements": _INCOME,
            "/api/a-share/financials/cash-flow-statements": _CASH_FLOW,
        },
        fail_paths={"/api/a-share/financials/indicators"},
    )

    bundle = adapter.get_fundamental_bundle("600519")

    assert bundle["status"] == "partial"
    assert bundle["growth"] == {}
    assert "financial_report" in bundle["earnings"]
    assert any("indicators" in err for err in bundle["errors"])


def test_income_failure_returns_not_supported():
    adapter = _adapter({}, fail_paths={"/api/a-share/financials/income-statements"})

    bundle = adapter.get_fundamental_bundle("600519")

    assert bundle["status"] == "not_supported"
    assert bundle["growth"] == {}
    assert bundle["earnings"] == {}


def test_manager_prefers_hithink_bundle_and_skips_akshare(monkeypatch):
    from data_provider.base import DataFetcherManager

    class _FakeHithink:
        def get_fundamental_bundle(self, stock_code):
            return {
                "status": "partial",
                "growth": {"revenue_yoy": 5.0, "roe": 12.0},
                "earnings": {
                    "financial_report": {
                        "report_date": "2026-09-30",
                        "revenue": 1000.0,
                        "net_profit_parent": 100.0,
                    }
                },
                "institution": {},
                "source_chain": ["growth:hithink_indicators", "earnings:hithink_statements"],
                "errors": [],
            }

    manager = DataFetcherManager(fetchers=[_StubFetcher()])
    manager._fundamental_adapter = SimpleNamespace(
        get_fundamental_bundle=lambda code: (_ for _ in ()).throw(AssertionError("akshare should be skipped"))
    )
    manager._hithink_fundamental_adapter = _FakeHithink()
    manager._fundamental_cache.clear()

    def _empty_block(status="not_supported"):
        return {"status": status, "data": {}, "source_chain": [], "errors": [], "coverage": {"status": status}}

    monkeypatch.setattr(manager, "get_capital_flow_context", lambda *a, **k: _empty_block())
    monkeypatch.setattr(manager, "get_dragon_tiger_context", lambda *a, **k: _empty_block())
    monkeypatch.setattr(manager, "get_board_context", lambda *a, **k: _empty_block())

    ctx = manager.get_fundamental_context("600519", budget_seconds=5, realtime_quote=None)

    assert ctx["growth"]["status"] == "ok"
    assert ctx["earnings"]["status"] == "ok"
    assert ctx["institution"]["status"] == "not_supported"
    assert any(
        entry["provider"].startswith("growth:")
        for entry in ctx["source_chain"]
    )


class _StubFetcher:
    name = "StubFetcher"
    priority = 99

    def is_available(self):
        return False
