# -*- coding: utf-8 -*-
"""同花顺本地 DuckDB 日线源离线单元测试。"""

import os
import sys
import tempfile
import unittest
from datetime import date, timedelta

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import duckdb

from data_provider.base import DataFetchError
from data_provider.hithink_duckdb_fetcher import HithinkDuckDbFetcher


def _make_db(path: str, rows: list[tuple]) -> None:
    con = duckdb.connect(path)
    con.execute(
        "CREATE TABLE v_daily_qfq(thscode VARCHAR, date DATE, open DOUBLE, high DOUBLE, "
        "low DOUBLE, close DOUBLE, volume DOUBLE, amount DOUBLE)"
    )
    for row in rows:
        con.execute(
            "INSERT INTO v_daily_qfq VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            list(row),
        )
    con.close()


def _rows(thscode: str, days: list[date], base: float = 10.0) -> list[tuple]:
    output = []
    for index, day in enumerate(days):
        price = base + index
        output.append((thscode, day, price, price + 0.5, price - 0.5, price, 1000.0, price * 1000))
    return output


class TestHithinkDuckDbFetcher(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "market.duckdb")
        self.end = date(2026, 11, 20)
        self.days = [self.end - timedelta(days=offset) for offset in (2, 1, 0)]
        _make_db(self.db_path, _rows("600519.SH", self.days))
        self.fetcher = HithinkDuckDbFetcher(self.db_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_available_and_standard_columns(self):
        self.assertTrue(self.fetcher.is_available)
        raw = self.fetcher._fetch_raw_data("600519", "2026-11-08", "2026-11-20")
        self.assertFalse(raw.empty)
        normalized = self.fetcher._normalize_data(raw, "600519")
        self.assertEqual(
            list(normalized.columns),
            ["date", "open", "high", "low", "close", "volume", "amount", "pct_chg"],
        )
        self.assertEqual(normalized.iloc[0]["date"], self.days[0].strftime("%Y-%m-%d"))
        self.assertAlmostEqual(float(normalized.iloc[-1]["pct_chg"]), 100.0 * 1 / 11, places=4)

    def test_missing_code_raises(self):
        with self.assertRaises(DataFetchError):
            self.fetcher._fetch_raw_data("000001", "2026-11-08", "2026-11-20")

    def test_stale_data_raises(self):
        with self.assertRaises(DataFetchError) as ctx:
            self.fetcher._fetch_raw_data("600519", "2026-11-08", "2026-12-20")
        self.assertIn("本地库数据陈旧", str(ctx.exception))

    def test_unavailable_db_raises(self):
        fetcher = HithinkDuckDbFetcher(os.path.join(self.tmp.name, "missing.duckdb"))
        self.assertFalse(fetcher.is_available)
        with self.assertRaises(DataFetchError):
            fetcher._fetch_raw_data("600519", "2026-11-08", "2026-11-20")

    def test_unsupported_market_code_raises(self):
        with self.assertRaises(DataFetchError):
            self.fetcher._fetch_raw_data("AAPL", "2026-11-08", "2026-11-20")


if __name__ == '__main__':
    unittest.main()
