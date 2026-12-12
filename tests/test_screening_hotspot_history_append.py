# -*- coding: utf-8 -*-
"""Cross-day accumulation coverage for Screening hotspot history."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.services.screening.hotspot import _history_trend_fields, append_hotspot_history
from src.services.screening.industry import load_board_heat_trends


def _rows(topic: str, heat: float, rank: int = 5, change_pct: float = 1.0) -> list[dict]:
    return [
        {
            "topic": topic,
            "rank": rank,
            "change_pct": change_pct,
            "heat_score": heat,
            "sample_stock_count": 3,
            "leaders": ["龙头股"],
        }
    ]


class HotspotHistoryAppendTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "hotspot.history.jsonl"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _records(self) -> list[dict]:
        return [
            json.loads(line)
            for line in self.path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def test_multi_day_history_produces_cross_day_trend(self) -> None:
        """Five daily snapshots must yield real trend/persistence values."""
        for day, heat in enumerate((62, 70, 78, 85, 90), start=1):
            append_hotspot_history(
                self.path,
                _rows("院线", float(heat)),
                generated_at=f"2026-11-{day:02d}T10:00:00+08:00",
            )

        trends = load_board_heat_trends(self.path)["院线"]

        self.assertEqual(trends["board_heat_observations"], 5)
        self.assertAlmostEqual(trends["board_heat_trend_score"], 28.0, places=4)
        self.assertAlmostEqual(trends["board_heat_persistence_score"], 100.0, places=4)
        self.assertAlmostEqual(trends["board_heat_latest_score"], 90.0, places=4)

    def test_same_day_refresh_collapses_to_latest_snapshot(self) -> None:
        """Repeated intraday refreshes must not consume the five-record window."""
        append_hotspot_history(
            self.path,
            _rows("影视院线", 40.0),
            generated_at="2026-11-15T09:30:00+08:00",
        )
        append_hotspot_history(
            self.path,
            _rows("影视院线", 85.0),
            generated_at="2026-11-15T14:30:00+08:00",
        )

        records = self._records()

        self.assertEqual(len(records), 1)
        self.assertAlmostEqual(records[0]["heat_score"], 85.0, places=4)
        trends = load_board_heat_trends(self.path)["影视院线"]
        self.assertEqual(trends["board_heat_observations"], 1)
        self.assertAlmostEqual(trends["board_heat_latest_score"], 85.0, places=4)

    def test_retain_days_trims_stale_history(self) -> None:
        """Old snapshots are dropped so the history file stays bounded."""
        append_hotspot_history(
            self.path,
            _rows("生猪养殖", 30.0),
            generated_at="2026-01-01T10:00:00+08:00",
        )
        append_hotspot_history(
            self.path,
            _rows("生猪养殖", 66.0),
            generated_at="2026-02-01T10:00:00+08:00",
            retain_days=30,
        )

        records = self._records()

        self.assertEqual(len(records), 1)
        self.assertAlmostEqual(records[0]["heat_score"], 66.0, places=4)

    def test_single_observation_does_not_report_cross_day_metrics(self) -> None:
        """One snapshot must not surface trend=0 / persistence=100 as real values."""
        trend = {
            "board_heat_observations": 1,
            "board_heat_latest_score": 100.0,
            "board_heat_trend_score": 0.0,
            "board_heat_persistence_score": 100.0,
            "board_heat_cooling_score": None,
        }

        self.assertEqual(_history_trend_fields(trend, observations=1), (None, None, None))

        trend["board_heat_observations"] = 2
        self.assertEqual(_history_trend_fields(trend, observations=2)[0], 0.0)
        self.assertEqual(_history_trend_fields(trend, observations=2)[1], 100.0)

    def test_invalid_rows_are_skipped(self) -> None:
        """Rows without a topic or with out-of-range heat never reach history."""
        append_hotspot_history(
            self.path,
            [
                {"topic": "", "heat_score": 70.0},
                {"topic": "无热度", "heat_score": None},
                {"topic": "越界", "heat_score": 120.0},
                {"topic": "畜禽饲料", "heat_score": 66.0},
            ],
            generated_at="2026-11-15T10:00:00+08:00",
        )

        topics = [record["topic"] for record in self._records()]

        self.assertEqual(topics, ["畜禽饲料"])


if __name__ == "__main__":
    unittest.main()
