# -*- coding: utf-8 -*-
"""U4：efinance 日线成交量「手 → 股」换算的单元测试。"""

from __future__ import annotations

import pandas as pd

from data_provider.efinance_fetcher import EfinanceFetcher


def _fetcher() -> EfinanceFetcher:
    return EfinanceFetcher.__new__(EfinanceFetcher)


def test_chinese_volume_is_converted_from_hands_to_shares():
    raw = pd.DataFrame(
        [
            {
                "股票名称": "贵州茅台",
                "股票代码": "600519",
                "日期": "2026-09-18",
                "开盘": 1262.99,
                "收盘": 1257.12,
                "最高": 1265.88,
                "最低": 1256.1,
                "成交量": 24891,
                "成交额": 3135849108.0,
                "振幅": 0.77,
                "涨跌幅": -0.78,
                "涨跌额": -9.86,
                "换手率": 0.2,
            }
        ]
    )
    out = _fetcher()._normalize_data(raw, "600519")
    row = out.iloc[0]
    assert row["volume"] == 24891 * 100
    # 换算后 amount ≈ volume × close（均价与收盘的差会带来小幅偏离）
    ratio = row["amount"] / (row["volume"] * row["close"])
    assert 0.9 < ratio < 1.1


def test_english_columns_are_not_multiplied_again():
    """已经是标准列的数据不能重复乘 100（防止二次归一化）。"""
    raw = pd.DataFrame(
        [
            {
                "date": "2026-09-18",
                "open": 1262.99,
                "high": 1265.88,
                "low": 1256.1,
                "close": 1257.12,
                "volume": 2489100,
                "amount": 3135849108.0,
                "pct_chg": -0.78,
                "code": "600519",
            }
        ]
    )
    out = _fetcher()._normalize_data(raw, "600519")
    assert out.iloc[0]["volume"] == 2489100
