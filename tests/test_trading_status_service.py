# -*- coding: utf-8 -*-
"""D10：停复牌显式状态的单元测试（只测清单判定，不打网络）。"""

import pytest

from src.services import trading_status_service as tss


ROWS = [
    # 当日一天停牌（2026-12-11 停，12-11 恢复）
    {"代码": "000972", "名称": "*ST中基", "停牌时间": "2026-12-11", "停牌截止时间": "2026-12-11",
     "停牌期限": "停牌一天", "停牌原因": "刊登重要公告", "预计复牌时间": "2026-12-14"},
    # 连续停牌跨多日（12-11 起，等复牌 12-25）
    {"代码": "301611", "名称": "珂玛科技", "停牌时间": "2026-12-11", "停牌截止时间": "2026-12-24",
     "停牌期限": "连续停牌", "停牌原因": "拟筹划重大资产重组", "预计复牌时间": "2026-12-25"},
    # 未来才停（12-15 起）——不能因为「在清单里」就判停牌
    {"代码": "603359", "名称": "*ST东珠", "停牌时间": "2026-12-15", "停牌截止时间": None,
     "停牌期限": "连续停牌", "停牌原因": "刊登重要公告", "预计复牌时间": None},
    # 已复牌（09-11 停到 12-10）
    {"代码": "688496", "名称": "*ST清越", "停牌时间": "2026-09-11", "停牌截止时间": "2026-12-10",
     "停牌期限": "连续停牌", "停牌原因": "刊登重要公告", "预计复牌时间": "2026-12-11"},
]


@pytest.fixture()
def fake_fetch(monkeypatch):
    calls = {"n": 0}

    def _fetch(date_str):
        calls["n"] += 1
        return ROWS

    return _fetch, calls


def _clear_memory_cache():
    tss._MEMORY_CACHE.clear()


def test_normalize_cn_code_variants():
    assert tss.normalize_cn_code("600519") == "600519"
    assert tss.normalize_cn_code("600519.SH") == "600519"
    assert tss.normalize_cn_code("sh600519") == "600519"
    assert tss.normalize_cn_code("sz300750") == "300750"
    # 非 A 股 / 非法输入 → 不适用
    assert tss.normalize_cn_code("00700") is None
    assert tss.normalize_cn_code("AAPL") is None
    assert tss.normalize_cn_code("") is None


def test_same_day_suspension_detected(tmp_path, fake_fetch):
    _clear_memory_cache()
    fetch, _ = fake_fetch
    status = tss.get_trading_status("000972", as_of="2026-12-11", fetch=fetch, cache_dir=tmp_path)
    assert status["status"] == tss.STATUS_SUSPENDED
    assert status["suspension"]["type"] == "停牌一天"
    assert status["suspension"]["reason"] == "刊登重要公告"


def test_continuous_suspension_covers_range(tmp_path, fake_fetch):
    _clear_memory_cache()
    fetch, _ = fake_fetch
    mid = tss.get_trading_status("301611.SZ", as_of="2026-12-18", fetch=fetch, cache_dir=tmp_path)
    assert mid["status"] == tss.STATUS_SUSPENDED
    assert mid["suspension"]["expected_resume"] == "2026-12-25"
    after = tss.get_trading_status("301611", as_of="2026-12-25", fetch=fetch, cache_dir=tmp_path)
    assert after["status"] == tss.STATUS_ACTIVE


def test_future_suspension_is_not_suspended_today(tmp_path, fake_fetch):
    """清单里出现不代表当日停牌——这是 stock_tfp_em 与「当日名单」的关键差异。"""
    _clear_memory_cache()
    fetch, _ = fake_fetch
    status = tss.get_trading_status("603359", as_of="2026-12-14", fetch=fetch, cache_dir=tmp_path)
    assert status["status"] == tss.STATUS_ACTIVE


def test_resumed_stock_is_active(tmp_path, fake_fetch):
    _clear_memory_cache()
    fetch, _ = fake_fetch
    status = tss.get_trading_status("688496", as_of="2026-12-11", fetch=fetch, cache_dir=tmp_path)
    assert status["status"] == tss.STATUS_ACTIVE


def test_fetch_failure_degrades_to_unknown(tmp_path):
    _clear_memory_cache()

    def boom(date_str):
        raise RuntimeError("RemoteDisconnected")

    status = tss.get_trading_status("600519", as_of="2026-12-11", fetch=boom, cache_dir=tmp_path)
    assert status["status"] == tss.STATUS_UNKNOWN
    assert "RemoteDisconnected" not in status["note"]  # 只暴露异常类型，不泄漏细节
    assert "RuntimeError" in status["note"]


def test_non_a_share_is_not_applicable(tmp_path):
    _clear_memory_cache()
    status = tss.get_trading_status("00700", as_of="2026-12-11", cache_dir=tmp_path)
    assert status["status"] == tss.STATUS_NOT_APPLICABLE


def test_cache_prevents_second_fetch(tmp_path, fake_fetch):
    _clear_memory_cache()
    fetch, calls = fake_fetch
    tss.get_trading_status("000972", as_of="2026-12-11", fetch=fetch, cache_dir=tmp_path)
    tss.get_trading_status("301611", as_of="2026-12-11", fetch=fetch, cache_dir=tmp_path)
    assert calls["n"] == 1

    # 清内存缓存后仍命中文档缓存，不再打接口
    _clear_memory_cache()
    tss.get_trading_status("000972", as_of="2026-12-11", fetch=fetch, cache_dir=tmp_path)
    assert calls["n"] == 1


def test_cache_not_written_on_failure(tmp_path):
    _clear_memory_cache()

    def boom(date_str):
        raise RuntimeError("boom")

    tss.get_trading_status("600519", as_of="2026-12-12", fetch=boom, cache_dir=tmp_path)
    assert not (tmp_path / "2026-12-12.json").exists()


def test_pandas_nat_deadline_is_treated_as_open_ended(tmp_path):
    """接口真实返回里「停牌截止时间」常是 NaT；必须当「截止日未定」，不能抛错。"""
    import pandas as pd

    _clear_memory_cache()
    rows = [
        {"代码": "603213", "名称": "镇洋发展", "停牌时间": "2026-12-04",
         "停牌截止时间": pd.NaT, "停牌期限": "连续停牌",
         "停牌原因": "刊登重要公告", "预计复牌时间": pd.NaT},
    ]

    status = tss.get_trading_status(
        "603213", as_of="2026-12-11", fetch=lambda _d: rows, cache_dir=tmp_path
    )
    assert status["status"] == tss.STATUS_SUSPENDED
    assert status["suspension"]["end"] is None
    assert status["suspension"]["expected_resume"] is None


def test_analysis_response_meta_carries_trading_status(monkeypatch):
    """接入点断言：meta.trading_status 存在，且开关关闭时降级 unknown 不影响出报告。"""
    from types import SimpleNamespace

    from src.services.analysis_service import AnalysisService

    monkeypatch.setenv("TRADING_STATUS_LOOKUP", "0")
    result = SimpleNamespace(
        code="600519",
        name="贵州茅台",
        current_price=1500.0,
        change_pct=1.0,
        sentiment_score=60,
        operation_advice="持有",
        action="hold",
        trend_prediction="震荡",
        analysis_summary="摘要",
        news_summary=None,
        news_result_count=None,
        news_context=None,
        news_evidence_present=False,
        technical_analysis="技术",
        fundamental_analysis="基本面",
        risk_warning="风险",
        guardrail_reason=None,
        model_used="m",
        report_language="zh",
        diagnostic_context_snapshot=None,
        get_sniper_points=lambda: {},
    )
    service = AnalysisService.__new__(AnalysisService)
    response = service._build_analysis_response(result, "qid-test")
    status = response["report"]["meta"]["trading_status"]
    assert status["status"] == tss.STATUS_UNKNOWN
    assert "TRADING_STATUS_LOOKUP" in status["note"]
