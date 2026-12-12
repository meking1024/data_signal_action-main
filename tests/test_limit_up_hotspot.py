# -*- coding: utf-8 -*-
"""涨停题材聚合与合并的离线单元测试。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from src.services.screening import limit_up_hotspot as lu


def _item(**overrides):
    base = {
        "thscode": "600519.SH",
        "ticker": "600519",
        "name": "贵州茅台",
        "price_change_ratio_pct": 9.99,
        "limit_up_time": "09:35",
        "limit_up_reason": "白酒+消费复苏",
        "continue_day_text": "首板",
        "continue_day_cnt": 1,
        "seal_money": 1e8,
    }
    base.update(overrides)
    return base


class TestParseReason(unittest.TestCase):
    def test_split_and_dedupe(self):
        tags = lu.parse_limit_up_reason("存储芯片+拟收购嘉合劲威+智慧城市+存储芯片")
        self.assertEqual(tags, ["存储芯片", "拟收购嘉合劲威", "智慧城市"])

    def test_other_separators(self):
        tags = lu.parse_limit_up_reason("机器人、减速器/丝杠")
        self.assertEqual(tags, ["机器人", "减速器", "丝杠"])

    def test_generic_tags_dropped(self):
        self.assertEqual(lu.parse_limit_up_reason("公告+业绩"), [])

    def test_empty(self):
        self.assertEqual(lu.parse_limit_up_reason(None), [])
        self.assertEqual(lu.parse_limit_up_reason("  "), [])

    def test_normalize_topic_suffix(self):
        self.assertEqual(lu.normalize_topic("存储芯片概念"), "存储芯片")
        self.assertEqual(lu.normalize_topic(" 算力 板块 "), "算力")


class TestBuildTopics(unittest.TestCase):
    def setUp(self):
        self.rows = lu.build_limit_up_topics(
            [
                _item(ticker="603986", name="兆易创新", limit_up_reason="存储芯片",
                      continue_day_cnt=2, continue_day_text="2连板", seal_money=3e8),
                _item(ticker="600667", name="太极实业", limit_up_reason="存储芯片+封装",
                      continue_day_cnt=1, seal_money=2e8),
                _item(ticker="000001", name="平安银行", limit_up_reason="银行", seal_money=5e7),
            ],
            top=10,
        )

    def test_topic_counts_and_order(self):
        self.assertEqual(self.rows[0]["topic"], "存储芯片")
        self.assertEqual(self.rows[0]["limit_up_count"], 2)
        self.assertEqual(self.rows[0]["limit_up_max_continue"], 2)
        self.assertAlmostEqual(self.rows[0]["limit_up_seal_money"], 5e8)
        self.assertEqual(self.rows[0]["rank"], 1)

    def test_leaders_prefer_continue_then_seal(self):
        self.assertEqual(self.rows[0]["leaders"][:2], ["兆易创新", "太极实业"])
        self.assertEqual(self.rows[0]["leader_stocks"][0]["role"], "龙头")

    def test_heat_score_within_bounds(self):
        for row in self.rows:
            self.assertGreaterEqual(row["heat_score"], 20.0)
            self.assertLessEqual(row["heat_score"], 100.0)

    def test_stage_mapping(self):
        rows = lu.build_limit_up_topics([_item(continue_day_cnt=3, limit_up_reason="A题材")])
        self.assertEqual(rows[0]["stage"], "主升加速")

    def test_change_pct_is_average(self):
        rows = lu.build_limit_up_topics(
            [
                _item(limit_up_reason="同题材", price_change_ratio_pct=10.0),
                _item(limit_up_reason="同题材", price_change_ratio_pct=9.8),
            ]
        )
        self.assertAlmostEqual(rows[0]["change_pct"], 9.9)


class TestMerge(unittest.TestCase):
    def _board(self, count=8):
        return [
            {"topic": f"板块{i}", "name": f"板块{i}", "rank": i + 1, "heat_score": 80 - i}
            for i in range(count)
        ]

    def test_same_topic_enriched_without_duplication(self):
        board = [{"topic": "存储芯片", "name": "存储芯片", "rank": 1, "heat_score": 90, "leaders": []}]
        limit_rows = lu.build_limit_up_topics([_item(limit_up_reason="存储芯片")])
        merged, added = lu.merge_limit_up_rows(board, limit_rows, top=5, reserved=2)
        self.assertEqual(added, 0)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["limit_up_count"], 1)
        self.assertAlmostEqual(merged[0]["heat_score"], 90.0)  # 板块口径热度不被改写

    def test_new_topics_reserve_slots(self):
        board = self._board(8)
        limit_rows = lu.build_limit_up_topics(
            [
                _item(limit_up_reason="新题材A"),
                _item(limit_up_reason="新题材B"),
                _item(limit_up_reason="新题材C"),
            ]
        )
        merged, added = lu.merge_limit_up_rows(board, limit_rows, top=5, reserved=2)
        self.assertEqual(added, 2)
        self.assertEqual(len(merged), 5)
        self.assertEqual([row["topic"] for row in merged[3:]], ["新题材A", "新题材B"])

    def test_reserved_zero_keeps_board_only(self):
        board = self._board(4)
        limit_rows = lu.build_limit_up_topics([_item(limit_up_reason="新题材A")])
        merged, added = lu.merge_limit_up_rows(board, limit_rows, top=4, reserved=0)
        self.assertEqual(added, 0)
        self.assertEqual([r["topic"] for r in merged], [f"板块{i}" for i in range(4)])

    def test_detail_contains_limit_up_fields(self):
        items = [
            _item(ticker="603986", name="兆易创新", limit_up_reason="存储芯片", seal_money=3e8),
        ]
        detail = lu.build_limit_up_detail("存储芯片", items)
        self.assertIsNotNone(detail)
        self.assertEqual(detail["summary"]["limit_up_count"], 1)
        self.assertEqual(detail["stocks"][0]["code"], "603986")
        self.assertTrue(detail["stocks"][0]["is_limit_up"])

    def test_detail_unknown_topic(self):
        self.assertIsNone(lu.build_limit_up_detail("不存在的题材", [_item(limit_up_reason="存储芯片")]))


if __name__ == '__main__':
    unittest.main()
