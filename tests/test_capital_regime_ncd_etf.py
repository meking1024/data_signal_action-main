# -*- coding: utf-8 -*-
"""Tests for E7 (AAA 1Y negotiable CD) and S6 (broad ETF share change).

Both metrics take pre-fetched frames; nothing here touches the network.
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.services.capital_regime import fetchers, metrics
from src.services.capital_regime.metrics import (
    compute_e7_ncd,
    compute_e8_omo,
    compute_s6_etf_share_change,
    compute_v5_option_pcr,
)
from src.services.capital_regime.models import DataStatus


def _ncd_frame(dates, terms, yields) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": pd.to_datetime(dates),
            "term_years": terms,
            "ncd_1y": yields,
        }
    )


def _etf_frame(dates, codes, shares) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": pd.to_datetime(dates),
            "code": codes,
            "name": codes,
            "shares": shares,
        }
    )


# ------------------------------------------------------------------ E7
def test_e7_reads_the_1y_node():
    df = _ncd_frame(["2026-12-15", "2026-12-16"], [1.0, 1.0], [1.3925, 1.3888])

    reading = compute_e7_ncd(df, None)

    assert reading.status is DataStatus.OK
    assert reading.value == pytest.approx(1.3888)
    assert reading.as_of == "2026-12-16"
    assert reading.detail["term_years"] == pytest.approx(1.0)
    assert reading.note is None


def test_e7_flags_a_shorter_node_instead_of_calling_it_1y():
    df = _ncd_frame(["2026-12-14"], [0.917], [1.39])

    reading = compute_e7_ncd(df, None)

    assert reading.status is DataStatus.OK
    assert reading.detail["term_years"] == pytest.approx(0.917)
    assert reading.note and "1Y" in reading.note


def test_e7_respects_as_of_and_missing_input():
    df = _ncd_frame(["2026-12-10", "2026-12-11"], [1.0, 1.0], [1.71, 1.69])

    assert compute_e7_ncd(df, "2026-12-10").value == pytest.approx(1.71)
    assert compute_e7_ncd(pd.DataFrame(), None).status is DataStatus.MISSING
    assert compute_e7_ncd(df, "2026-12-01").status is DataStatus.MISSING


# ------------------------------------------------------------------ S6
def test_s6_aggregates_share_change_across_the_pool():
    df = _etf_frame(
        ["2026-12-15", "2026-12-15", "2026-12-16", "2026-12-16"],
        ["510300", "588000", "510300", "588000"],
        [100.0, 50.0, 102.0, 51.0],
    )

    reading = compute_s6_etf_share_change(df, None)

    assert reading.status is DataStatus.OK
    assert reading.value == pytest.approx(2.0)
    assert reading.as_of == "2026-12-16"
    assert reading.detail["prev_date"] == "2026-12-15"
    assert reading.detail["gap_days"] == 1
    assert reading.detail["change_by_code_pct"]["510300"] == pytest.approx(2.0)


def test_s6_needs_two_snapshots():
    df = _etf_frame(["2026-12-16", "2026-12-16"], ["510300", "588000"], [100.0, 50.0])

    reading = compute_s6_etf_share_change(df, None)

    assert reading.status is DataStatus.MISSING
    assert "two snapshots" in reading.detail["reason"]


def test_s6_marks_a_gapped_pair_as_stale():
    df = _etf_frame(
        ["2026-12-01", "2026-12-01", "2026-12-16", "2026-12-16"],
        ["510300", "588000", "510300", "588000"],
        [100.0, 50.0, 102.0, 51.0],
    )

    reading = compute_s6_etf_share_change(df, None)

    assert reading.status is DataStatus.STALE
    assert reading.detail["gap_days"] == 15
    assert "15" in (reading.note or "")


def test_s6_ignores_codes_missing_from_one_side():
    df = _etf_frame(
        ["2026-12-15", "2026-12-16", "2026-12-16"],
        ["510300", "510300", "588000"],
        [100.0, 103.0, 50.0],
    )

    reading = compute_s6_etf_share_change(df, None)

    assert reading.status is DataStatus.OK
    assert reading.value == pytest.approx(3.0)
    assert reading.detail["pool"] == ["510300"]

# ------------------------------------------------------------------ S6 baseline
def test_s6_falls_back_to_the_stored_baseline(monkeypatch, tmp_path):
    """只取到一份快照时，用库里更早的一份当基准，并注明来源。"""

    from contextlib import contextmanager

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from src.repositories.capital_regime_etf_repo import CapitalRegimeEtfShareRepository
    from src.services.capital_regime import service
    from src.storage import Base

    class _StubDB:
        def __init__(self, url: str):
            self.engine = create_engine(url)
            Base.metadata.create_all(self.engine)
            self._factory = sessionmaker(bind=self.engine)

        @contextmanager
        def get_session(self):
            session = self._factory()
            try:
                yield session
            finally:
                session.close()

    repo = CapitalRegimeEtfShareRepository(db_manager=_StubDB(f"sqlite:///{tmp_path/'etf.db'}"))
    repo.save("2026-12-15", {"510300": 100.0, "588000": 50.0})
    monkeypatch.setattr(service, "_etf_share_repo", lambda: repo)

    today = _etf_frame(["2026-12-16", "2026-12-16"], ["510300", "588000"], [102.0, 51.0])
    reading = service._s6_with_history(today, None)

    assert reading.status is DataStatus.OK
    assert reading.value == pytest.approx(2.0)
    assert reading.detail["prev_date"] == "2026-12-15"
    assert "本地库" in (reading.note or "")
    # 当天那份也已经落库，下一次刷新可直接当基准
    assert repo.load("2026-12-16") == {"510300": 102.0, "588000": 51.0}


# ------------------------------------------------------------------ S4
def _sov_frame(periods, codes, hj, zj) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "period": periods,
            "code": codes,
            "name": codes,
            "hj_shares": hj,
            "zj_shares": zj,
        }
    )


def test_s4_compares_the_last_two_report_periods():
    from src.services.capital_regime.metrics import compute_s4_sovereign_holdings

    df = _sov_frame(
        ["20260930", "20260930", "20260630", "20260630"],
        ["601398", "601988", "601398", "601988"],
        [100.0, 200.0, 98.0, 196.0],
        [10.0, 20.0, 10.0, 20.0],
    )

    reading = compute_s4_sovereign_holdings(df, None)

    assert reading.status is DataStatus.OK
    # 324 -> 330
    assert reading.value == pytest.approx(330 / 324 * 100 - 100, abs=1e-3)
    assert reading.as_of == "2026-09-30"
    assert reading.detail["prev_period"] == "20260630"
    assert "季频" in (reading.note or "")


def test_s4_needs_two_periods_and_respects_as_of():
    from src.services.capital_regime.metrics import compute_s4_sovereign_holdings

    one = _sov_frame(["20260930"], ["601398"], [100.0], [10.0])
    assert compute_s4_sovereign_holdings(one, None).status is DataStatus.MISSING

    df = _sov_frame(
        ["20260930", "20260630"], ["601398", "601398"], [100.0, 100.0], [10.0, 10.0]
    )
    # as_of 早于最新报告期时，只能用更早的两个期；这里只有一个期可用
    assert compute_s4_sovereign_holdings(df, "2026-08-01").status is DataStatus.MISSING
    assert compute_s4_sovereign_holdings(df, None).value == pytest.approx(0.0)


def test_quarter_ends_walk_back_from_today():
    from datetime import date

    from src.services.capital_regime.fetchers import _quarter_ends

    assert _quarter_ends(date(2026, 12, 16), 3) == ["20260930", "20260630", "20260331"]
    assert _quarter_ends(date(2027, 1, 5), 2) == ["20261231", "20260930"]


def test_s6_store_fallback_when_fetch_fails(monkeypatch, tmp_path):
    """取数失败时退回本地库最近两个快照，并注明来源。"""

    from contextlib import contextmanager

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from src.repositories.capital_regime_etf_repo import CapitalRegimeEtfShareRepository
    from src.services.capital_regime import service
    from src.storage import Base

    class _StubDB:
        def __init__(self, url: str):
            self.engine = create_engine(url)
            Base.metadata.create_all(self.engine)
            self._factory = sessionmaker(bind=self.engine)

        @contextmanager
        def get_session(self):
            session = self._factory()
            try:
                yield session
            finally:
                session.close()

    repo = CapitalRegimeEtfShareRepository(db_manager=_StubDB(f"sqlite:///{tmp_path/'fb.db'}"))
    repo.save("2026-12-15", {"510300": 100.0, "588000": 50.0})
    repo.save("2026-12-16", {"510300": 103.0, "588000": 50.0})
    monkeypatch.setattr(service, "_etf_share_repo", lambda: repo)

    reading = service._s6_from_store()

    assert reading is not None
    assert reading.status is DataStatus.OK
    assert reading.value == pytest.approx(2.0)
    assert "本地库" in (reading.note or "")


def test_s6_store_fallback_needs_two_days(monkeypatch, tmp_path):
    from contextlib import contextmanager

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from src.repositories.capital_regime_etf_repo import CapitalRegimeEtfShareRepository
    from src.services.capital_regime import service
    from src.storage import Base

    class _StubDB:
        def __init__(self, url: str):
            self.engine = create_engine(url)
            Base.metadata.create_all(self.engine)
            self._factory = sessionmaker(bind=self.engine)

        @contextmanager
        def get_session(self):
            session = self._factory()
            try:
                yield session
            finally:
                session.close()

    repo = CapitalRegimeEtfShareRepository(db_manager=_StubDB(f"sqlite:///{tmp_path/'fb2.db'}"))
    repo.save("2026-12-16", {"510300": 103.0})
    monkeypatch.setattr(service, "_etf_share_repo", lambda: repo)

    assert service._s6_from_store() is None


# ------------------------------------------------------------------ E8 OMO
def _omo_frame(rows):
    return pd.DataFrame(
        {"date": pd.to_datetime([r[0] for r in rows]),
         "tenor": [r[1] for r in rows],
         "amount": [float(r[2]) for r in rows]}
    )


def test_parse_omo_announcement_uses_awarded_amount():
    html = (
        '<meta name="ArticleTitle" content="公开市场业务交易公告 [2026]第244号">'
        '<meta name="PubDate" content="2026-12-16">'
        '<meta name="Description" content="2026年12月16日中国人民银行以固定利率、数量招标方式'
        '开展了535亿元隔夜逆回购操作。全额满足了一级交易商需求。隔夜逆回购操作情况期限'
        '操作利率投标量中标量隔夜1.25%600亿元535亿元">'
    )
    parsed = fetchers.parse_omo_announcement(html)

    assert parsed["date"] == "2026-12-16"
    assert parsed["operations"] == [{"tenor": "隔夜", "amount": 535.0}]


def test_parse_omo_announcement_multi_tenor_sentence():
    html = (
        '<meta name="PubDate" content="2026-12-16">'
        '<meta name="Description" content="开展了1200亿元7天逆回购操作，'
        '开展了300亿元14天逆回购操作。">'
    )
    parsed = fetchers.parse_omo_announcement(html)

    assert {op["tenor"] for op in parsed["operations"]} == {"7天", "14天"}
    assert sum(op["amount"] for op in parsed["operations"]) == 1500.0


def test_parse_omo_announcement_requires_date():
    with pytest.raises(ValueError):
        fetchers.parse_omo_announcement('<meta name="Description" content="x">')


def test_e8_overnight_matures_next_trading_day():
    """12-11 是周五，隔夜到期落在 12-14（周一）。"""

    df = _omo_frame([("2026-12-11", "隔夜", 2560), ("2026-12-14", "隔夜", 3190)])
    reading = metrics.compute_e8_omo(df, None)

    assert reading.as_of == "2026-12-14"
    assert reading.detail["injected"] == pytest.approx(3190.0)
    assert reading.detail["matured"] == pytest.approx(2560.0)
    assert reading.value == pytest.approx(630.0)
    assert reading.detail["matured_detail"][0]["issue_date"] == "2026-12-11"


def test_e8_seven_day_leg_matures_on_natural_day():
    """7 天腿按自然日：12-10 投放 1000 亿，12-17 到期。"""

    df = _omo_frame([("2026-12-10", "7天", 1000), ("2026-12-17", "隔夜", 400)])
    reading = metrics.compute_e8_omo(df, "2026-12-17")

    assert reading.detail["matured"] == pytest.approx(1000.0)
    assert reading.value == pytest.approx(400.0 - 1000.0)


def test_e8_maturity_rolls_forward_to_business_day():
    """自然日落点是周六 12-19，到期顺延到 12-21（周一）。"""

    df = _omo_frame([("2026-12-12", "7天", 800), ("2026-12-21", "隔夜", 500)])
    reading = metrics.compute_e8_omo(df, "2026-12-21")

    assert reading.as_of == "2026-12-21"
    assert reading.detail["matured"] == pytest.approx(800.0)


def test_e8_uses_median_amount_not_bid():
    df = _omo_frame([("2026-12-15", "隔夜", 1815), ("2026-12-16", "隔夜", 535)])
    reading = metrics.compute_e8_omo(df, None)

    assert reading.value == pytest.approx(-1280.0)
    assert reading.detail["injected_by_tenor"] == {"隔夜": 535.0}
    assert "逆回购" in (reading.note or "")


def test_e8_empty_series_is_missing():
    reading = metrics.compute_e8_omo(pd.DataFrame(), None)

    assert reading.status is DataStatus.MISSING


# ------------------------------------------------------------------ V5 PCR
def _option_frame(rows):
    return pd.DataFrame(
        {
            "date": pd.to_datetime([r[0] for r in rows]),
            "underlying": [r[1] for r in rows],
            "call_vol": [float(r[2]) for r in rows],
            "put_vol": [float(r[3]) for r in rows],
            "call_oi": [float(r[4]) for r in rows],
            "put_oi": [float(r[5]) for r in rows],
        }
    )


def test_v5_pcr_sums_the_three_etf_underlyings_only():
    df = _option_frame(
        [
            ("2026-12-16", "510050", 300, 200, 1000, 800),
            ("2026-12-16", "510300", 400, 300, 2000, 1500),
            ("2026-12-16", "510500", 300, 100, 1000, 400),
            ("2026-12-16", "588000", 9000, 9000, 9000, 9000),
        ]
    )
    reading = compute_v5_option_pcr(df, None)

    assert reading.as_of == "2026-12-16"
    assert reading.detail["call_vol"] == pytest.approx(1000.0)
    assert reading.detail["put_vol"] == pytest.approx(600.0)
    assert reading.value == pytest.approx(0.6)
    # 持仓 PCR 只作参考，不与成交口径混算
    assert reading.detail["pcr_open_interest"] == pytest.approx(2700 / 4000, abs=1e-3)


def test_v5_pcr_flags_missing_underlying():
    df = _option_frame([("2026-12-16", "510050", 100, 60, 500, 400)])
    reading = compute_v5_option_pcr(df, None)

    assert reading.detail["missing_pool"] == ["510300", "510500"]
    assert "今日缺标的" in (reading.note or "")


def test_v5_pcr_requires_positive_call_volume():
    df = _option_frame([("2026-12-16", "510050", 0, 60, 500, 400)])
    reading = compute_v5_option_pcr(df, None)

    assert reading.status is DataStatus.MISSING


def test_v5_pcr_empty_frame_is_missing():
    assert compute_v5_option_pcr(pd.DataFrame(), None).status is DataStatus.MISSING
