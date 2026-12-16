# -*- coding: utf-8 -*-
"""复权口径登记测试：运行时可配的源必须按真实口径落库。

背景（简报 U1 / 复核意见）：`_STOCK_DAILY_ADJUST_MODE_BY_SOURCE` 是按来源名
推断口径；TickFlow / TickPlus 的复权模式可由配置或构造参数改写，一旦改成
`none`，按来源名会登记成 `qfq`。现在 fetcher 通过 `resolved_daily_adjust_mode()`
把运行时口径写进 `df.attrs["adjust_mode"]`，存储层优先采用它。
"""

import os
import tempfile
import unittest
from datetime import date

import pandas as pd
from sqlalchemy import and_, select

from data_provider.tickflow_fetcher import TickFlowFetcher
from data_provider.tickplus_fetcher import TickPlusFetcher
from src.storage import DatabaseManager, StockDaily


class RuntimeAdjustModeTestCase(unittest.TestCase):
    def test_tickflow_reports_runtime_mode(self) -> None:
        cases = {"forward": "qfq", "none": "none", "backward": "hfq"}
        for configured, expected in cases.items():
            fetcher = TickFlowFetcher(api_key="test-key", kline_adjust=configured)
            self.assertEqual(fetcher.resolved_daily_adjust_mode(), expected, configured)

    def test_tickflow_defaults_to_qfq(self) -> None:
        os.environ.pop("TICKFLOW_KLINE_ADJUST", None)
        self.assertEqual(TickFlowFetcher(api_key="test-key").resolved_daily_adjust_mode(), "qfq")

    def test_tickplus_reports_runtime_mode(self) -> None:
        cases = {"forward": "qfq", "none": "none", "backward": "hfq"}
        for configured, expected in cases.items():
            fetcher = TickPlusFetcher("test-key", kline_adjust=configured)
            self.assertEqual(fetcher.resolved_daily_adjust_mode(), expected, configured)

    def test_base_fetcher_defaults_to_none_marker(self) -> None:
        """未覆盖的源返回 None，表示"按来源映射登记"，不影响既有行为。"""
        from data_provider.akshare_fetcher import AkshareFetcher

        self.assertIsNone(AkshareFetcher().resolved_daily_adjust_mode())


class SaveDailyAdjustModeTestCase(unittest.TestCase):
    def setUp(self) -> None:
        DatabaseManager.reset_instance()
        self._temp_dir = tempfile.TemporaryDirectory()
        self._db_path = os.path.join(self._temp_dir.name, "adjust_mode.db")
        self.db = DatabaseManager(db_url=f"sqlite:///{self._db_path}")

    def tearDown(self) -> None:
        DatabaseManager.reset_instance()
        self._temp_dir.cleanup()

    def _frame(self) -> pd.DataFrame:
        return pd.DataFrame(
            [
                {
                    "date": date(2026, 12, 11),
                    "open": 10.0,
                    "high": 10.5,
                    "low": 9.8,
                    "close": 10.2,
                    "volume": 1000,
                    "amount": 10200.0,
                    "pct_chg": 1.0,
                }
            ]
        )

    def test_declared_mode_overrides_source_mapping(self) -> None:
        df = self._frame()
        df.attrs["adjust_mode"] = "none"
        self.db.save_daily_data(df, code="600519", data_source="TickFlowFetcher")

        with self.db.get_session() as session:
            row = session.execute(
                select(StockDaily).where(
                    and_(StockDaily.code == "600519", StockDaily.date == date(2026, 12, 11))
                )
            ).scalar_one()
        # 来源映射是 qfq，但数据声明不复权 → 必须按 none 登记
        self.assertEqual(row.adjust_mode, "none")

    def test_falls_back_to_source_mapping_without_declaration(self) -> None:
        df = self._frame()
        self.db.save_daily_data(df, code="000001", data_source="AkshareFetcher")

        with self.db.get_session() as session:
            row = session.execute(
                select(StockDaily).where(
                    and_(StockDaily.code == "000001", StockDaily.date == date(2026, 12, 11))
                )
            ).scalar_one()
        self.assertEqual(row.adjust_mode, "qfq")


if __name__ == "__main__":
    unittest.main()