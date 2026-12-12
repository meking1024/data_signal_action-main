# -*- coding: utf-8 -*-
"""热点题材合并（涨停原因口径）的服务层离线测试。"""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.services import screening_service


class _FakeClient:
    def __init__(self, items):
        self._items = items

    def fetch_limit_up_items(self, **_kwargs):
        from datetime import date

        return self._items, date(2026, 11, 19)


def _config(**overrides):
    base = {
        "hithink_finance_api_key": "test-key",
        "hithink_finance_timeout": 10.0,
        "screening_hotspot_limit_up_enabled": True,
        "screening_hotspot_limit_up_reserved": 2,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _limit_item(reason, **overrides):
    item = {
        "ticker": "603986",
        "name": "兆易创新",
        "price_change_ratio_pct": 9.99,
        "limit_up_reason": reason,
        "continue_day_cnt": 1,
        "seal_money": 1e8,
        "limit_up_time": "09:35",
    }
    item.update(overrides)
    return item


class TestMergeHotspotRows(unittest.TestCase):
    def test_merges_new_topics_with_slots(self):
        rows = [
            {"topic": "板块A", "source": "concept", "rank": 1},
            {"topic": "板块B", "source": "concept", "rank": 2},
            {"topic": "板块C", "source": "concept", "rank": 3},
        ]
        items = [_limit_item("新题材A"), _limit_item("新题材B")]
        errors = []
        with patch(
            "data_provider.hithink_finance_client.HithinkFinanceClient",
            side_effect=lambda *a, **k: _FakeClient(items),
        ):
            merged = screening_service._merge_limit_up_hotspot_rows(
                rows, top=5, config=_config(), source_errors=errors
            )
        topics = [row["topic"] for row in merged]
        self.assertEqual(topics[:3], ["板块A", "板块B", "板块C"])
        self.assertEqual(topics[3:], ["新题材A", "新题材B"])
        self.assertEqual(errors, [])

    def test_same_topic_enriches_existing_row(self):
        rows = [{"topic": "存储芯片", "source": "concept", "rank": 1, "leaders": []}]
        items = [_limit_item("存储芯片", ticker="600667", name="太极实业")]
        with patch(
            "data_provider.hithink_finance_client.HithinkFinanceClient",
            side_effect=lambda *a, **k: _FakeClient(items),
        ):
            merged = screening_service._merge_limit_up_hotspot_rows(
                rows, top=5, config=_config(), source_errors=[]
            )
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["limit_up_count"], 1)
        self.assertEqual(merged[0]["rank"], 1)

    def test_soft_fail_keeps_board_rows(self):
        rows = [{"topic": "板块A", "source": "concept"}]
        errors = []
        with patch(
            "data_provider.hithink_finance_client.HithinkFinanceClient",
            side_effect=RuntimeError("boom"),
        ):
            merged = screening_service._merge_limit_up_hotspot_rows(
                rows, top=5, config=_config(), source_errors=errors
            )
        self.assertEqual(merged, rows)
        self.assertEqual(len(errors), 1)
        self.assertIn("limit_up_topics_unavailable", errors[0])

    def test_disabled_or_missing_key_does_not_call_api(self):
        with patch(
            "data_provider.hithink_finance_client.HithinkFinanceClient",
            side_effect=AssertionError("should not be called"),
        ):
            rows = [{"topic": "板块A"}]
            self.assertEqual(
                screening_service._merge_limit_up_hotspot_rows(
                    rows, top=5, config=_config(screening_hotspot_limit_up_enabled=False), source_errors=[]
                ),
                rows,
            )
            self.assertEqual(
                screening_service._merge_limit_up_hotspot_rows(
                    rows, top=5, config=_config(hithink_finance_api_key=""), source_errors=[]
                ),
                rows,
            )


class TestLimitUpDetailFallback(unittest.TestCase):
    def test_detail_built_from_pool(self):
        items = [_limit_item("存储芯片", ticker="603986", name="兆易创新")]
        with patch(
            "data_provider.hithink_finance_client.HithinkFinanceClient",
            side_effect=lambda *a, **k: _FakeClient(items),
        ):
            detail = screening_service._limit_up_hotspot_detail(
                "存储芯片", config=_config(), source_errors=[]
            )
        self.assertIsNotNone(detail)
        self.assertEqual(detail["summary"]["limit_up_count"], 1)
        self.assertEqual(detail["stocks"][0]["code"], "603986")

    def test_detail_unknown_topic_returns_none(self):
        items = [_limit_item("存储芯片")]
        with patch(
            "data_provider.hithink_finance_client.HithinkFinanceClient",
            side_effect=lambda *a, **k: _FakeClient(items),
        ):
            detail = screening_service._limit_up_hotspot_detail(
                "无关题材", config=_config(), source_errors=[]
            )
        self.assertIsNone(detail)


if __name__ == '__main__':
    unittest.main()
