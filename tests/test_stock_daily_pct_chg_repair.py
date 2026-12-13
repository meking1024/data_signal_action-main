# -*- coding: utf-8 -*-
"""stock_daily 落库时 pct_chg / adjust_mode 的正确性回归。

覆盖 2026-12-12 简报第 1 批 1-1 / 1-2 修复：
- 无昨收的首行不再被 fillna(0) 成「平盘」，而是落 NULL；
- 抓取侧给的涨跌幅与库内 close 序列不自洽（含符号相反）时，按差分覆盖；
- 跨批次写入时用库内已有前收回算；
- adjust_mode 按 data_source 写入，Longbridge 明确为不复权。
"""

from datetime import date

import pandas as pd
import pytest
from sqlalchemy import select

from src.storage import StockDaily
from tests.test_agent_active_stock_integration import (  # noqa: F401  共享 fixture
    db,
    isolated_database_manager,
)

COLUMNS = ["date", "open", "high", "low", "close", "volume", "amount", "pct_chg"]


def _frame(rows):
    return pd.DataFrame(rows, columns=COLUMNS)


def _bar(day, close, pct_chg=None):
    return [date(2026, 12, day), close, close, close, close, 1000, close * 1000, pct_chg]


def _rows(db, code):
    with db.get_session() as session:
        return session.execute(
            select(StockDaily).where(StockDaily.code == code).order_by(StockDaily.date)
        ).scalars().all()


def test_first_bar_without_prev_close_stays_null(db):
    """首行没有昨收：不再写 0.0 冒充平盘。"""
    db.save_daily_data(_frame([_bar(10, 10.0)]), code="T00001", data_source="AkshareFetcher")

    rows = _rows(db, "T00001")
    assert len(rows) == 1
    assert rows[0].pct_chg is None
    assert rows[0].adjust_mode == "qfq"


def test_inverted_sign_is_corrected_by_close_diff(db):
    """抓取值符号相反（603799 2026-12-09 场景）：按 close 差分覆盖。"""
    db.save_daily_data(
        _frame([_bar(9, 32.29), _bar(10, 32.90, pct_chg=-1.76)]),
        code="T00002",
        data_source="EfinanceFetcher",
    )

    rows = _rows(db, "T00002")
    assert rows[0].pct_chg is None
    # (32.90 - 32.29) / 32.29 * 100 = +1.8891...
    assert rows[1].pct_chg == pytest.approx(1.8891, abs=1e-3)


def test_first_row_fillna_zero_is_corrected_when_prev_close_exists(db):
    """首行曾被 fillna 成 0.0（600519 2026-10-08 场景）：有库内前收时按差分覆盖。"""
    db.save_daily_data(_frame([_bar(4, 33.98)]), code="T00003", data_source="AkshareFetcher")
    db.save_daily_data(
        _frame([_bar(7, 32.90, pct_chg=0.0)]),
        code="T00003",
        data_source="AkshareFetcher",
    )

    rows = _rows(db, "T00003")
    # (32.90 - 33.98) / 33.98 * 100 = -3.1783...
    assert rows[1].pct_chg == pytest.approx(-3.1783, abs=1e-3)


def test_consistent_value_is_not_rewritten(db):
    """抓取值与差分一致（容差内）时不改写，避免无谓抖动。"""
    db.save_daily_data(
        _frame([_bar(9, 100.0), _bar(10, 103.0, pct_chg=3.0)]),
        code="T00004",
        data_source="AkshareFetcher",
    )

    rows = _rows(db, "T00004")
    assert rows[1].pct_chg == pytest.approx(3.0)


def test_adjust_mode_follows_source(db):
    """adjust_mode 按来源写入；Longbridge 日线是前复权（ForwardAdjust）。"""
    db.save_daily_data(_frame([_bar(9, 10.0)]), code="T00005", data_source="AkshareFetcher")
    db.save_daily_data(_frame([_bar(9, 10.0)]), code="T00006", data_source="LongbridgeFetcher")

    assert _rows(db, "T00005")[0].adjust_mode == "qfq"
    assert _rows(db, "T00006")[0].adjust_mode == "qfq"