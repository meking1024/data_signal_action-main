# -*- coding: utf-8 -*-
"""
HithinkFinanceFetcher 离线单元测试。
"""

import os
import sys
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import pandas as pd

from data_provider.base import DataFetchError, RateLimitError
from data_provider.hithink_finance_fetcher import HithinkFinanceFetcher, to_thscode


def _mock_response(json_data, status_code=200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data
    return resp


class TestThscodeConversion(unittest.TestCase):
    def test_main_board_sh(self):
        self.assertEqual(to_thscode('600519'), '600519.SH')

    def test_sz_codes(self):
        self.assertEqual(to_thscode('000001'), '000001.SZ')
        self.assertEqual(to_thscode('300750'), '300750.SZ')

    def test_bj_code(self):
        self.assertEqual(to_thscode('830799'), '830799.BJ')

    def test_prefixed_input(self):
        self.assertEqual(to_thscode('sh600519'), '600519.SH')
        self.assertEqual(to_thscode('600519.SH'), '600519.SH')

    def test_unsupported(self):
        with self.assertRaises(DataFetchError):
            to_thscode('AAPL')


class TestFetchRawData(unittest.TestCase):
    def setUp(self):
        self.fetcher = HithinkFinanceFetcher(api_key='test-key', timeout=5)

    def test_parses_items_into_standard_columns(self):
        payload = {
            'code': 0,
            'data': {
                'item': [
                    {
                        'date_ms': 1794672000000,  # 2026-11-15 00:00 CST
                        'open_price': 1450.0,
                        'high_price': 1460.0,
                        'low_price': 1445.0,
                        'close_price': 1453.9,
                        'volume': 100000,
                        'turnover': 145390000.0,
                    }
                ]
            },
        }
        with patch('data_provider.hithink_finance_fetcher.requests.get', return_value=_mock_response(payload)) as get:
            df = self.fetcher._fetch_raw_data('600519', '2026-11-01', '2026-11-19')

        self.assertEqual(list(df.columns), ['date', 'open', 'high', 'low', 'close', 'volume', 'amount'])
        self.assertEqual(str(df.iloc[0]['date']), '2026-11-15')
        self.assertAlmostEqual(float(df.iloc[0]['close']), 1453.9)

        call = get.call_args
        self.assertEqual(call.kwargs['params']['thscode'], '600519.SH')
        self.assertEqual(call.kwargs['params']['adjust'], 'forward')
        self.assertEqual(call.kwargs['headers']['X-api-key'], 'test-key')
        # 北京时间零点刻度：2026-11-01 00:00 CST == UTC 2026-10-31 16:00
        self.assertEqual(call.kwargs['params']['start'], 1793462400000)

    def test_empty_item_returns_empty_frame(self):
        with patch(
            'data_provider.hithink_finance_fetcher.requests.get',
            return_value=_mock_response({'code': 0, 'data': {'item': []}}),
        ):
            df = self.fetcher._fetch_raw_data('600519', '2026-11-01', '2026-11-19')
        self.assertTrue(df.empty)
        self.assertIn('close', df.columns)

    def test_rate_limit_maps_to_rate_limit_error(self):
        with patch(
            'data_provider.hithink_finance_fetcher.requests.get',
            return_value=_mock_response({'code': 4001, 'message': 'too many requests'}),
        ):
            with self.assertRaises(RateLimitError):
                self.fetcher._fetch_raw_data('600519', '2026-11-01', '2026-11-19')

    def test_auth_failure_maps_to_data_fetch_error(self):
        with patch(
            'data_provider.hithink_finance_fetcher.requests.get',
            return_value=_mock_response({'code': 2003, 'message': 'invalid key'}),
        ):
            with self.assertRaises(DataFetchError):
                self.fetcher._fetch_raw_data('600519', '2026-11-01', '2026-11-19')


class TestNormalizeData(unittest.TestCase):
    def test_computes_pct_chg(self):
        fetcher = HithinkFinanceFetcher(api_key='test-key')
        raw = pd.DataFrame(
            {
                'date': ['2026-11-14', '2026-11-15'],
                'open': [1440.0, 1450.0],
                'high': [1460.0, 1465.0],
                'low': [1435.0, 1445.0],
                'close': [1450.0, 1453.9],
                'volume': [100.0, 120.0],
                'amount': [145000.0, 174468.0],
            }
        )
        result = fetcher._normalize_data(raw, '600519')
        self.assertEqual(list(result.columns), ['date', 'open', 'high', 'low', 'close', 'volume', 'amount', 'pct_chg'])
        self.assertAlmostEqual(float(result.iloc[1]['pct_chg']), 0.2689, places=3)

    def test_normalize_sorts_newest_first_payload(self):
        """API 若按“最新在前”返回，必须先按日期升序再算 pct_chg，否则逐行错位（603799 符号错误证据）。"""
        fetcher = HithinkFinanceFetcher(api_key='test-key')
        raw = pd.DataFrame(
            {
                'date': ['2026-11-15', '2026-11-14'],  # 最新在前
                'open': [1460.0, 1440.0],
                'high': [1510.0, 1460.0],
                'low': [1455.0, 1435.0],
                'close': [1500.0, 1453.9],
                'volume': [130.0, 100.0],
                'amount': [195000.0, 145000.0],
            }
        )
        result = fetcher._normalize_data(raw, '600519')
        self.assertEqual(str(result.iloc[0]['date']), '2026-11-14')
        self.assertEqual(str(result.iloc[1]['date']), '2026-11-15')
        self.assertAlmostEqual(float(result.iloc[0]['pct_chg']), 0.0, places=6)
        self.assertAlmostEqual(float(result.iloc[1]['pct_chg']), 3.1708, places=3)
        self.assertFalse(result['pct_chg'].isna().any())


class TestFetcherRegistration(unittest.TestCase):
    def _manager_fetchers(self):
        from data_provider.base import DataFetcherManager

        return DataFetcherManager()._get_fetchers_snapshot()

    def test_not_registered_without_api_key(self):
        with patch('src.config.get_config') as get_config:
            cfg = MagicMock()
            cfg.hithink_finance_api_key = None
            cfg.tickplus_api_key = None
            cfg.tushare_token = None
            cfg.tickflow_api_key = None
            cfg.mx_apikey = None
            cfg.finnhub_api_key = None
            cfg.alphavantage_api_key = None
            get_config.return_value = cfg
            names = [f.name for f in self._manager_fetchers()]
        self.assertNotIn('HithinkFinanceFetcher', names)

    def test_registered_first_when_api_key_configured(self):
        with patch('src.config.get_config') as get_config:
            cfg = MagicMock()
            cfg.hithink_finance_api_key = 'test-key'
            cfg.hithink_finance_priority = 0
            cfg.hithink_finance_timeout = 10.0
            cfg.tickplus_api_key = None
            cfg.tushare_token = None
            cfg.tickflow_api_key = None
            cfg.mx_apikey = None
            cfg.finnhub_api_key = None
            cfg.alphavantage_api_key = None
            get_config.return_value = cfg
            names = [f.name for f in self._manager_fetchers()]
        self.assertEqual(names[0], 'HithinkFinanceFetcher')


if __name__ == '__main__':
    unittest.main()
