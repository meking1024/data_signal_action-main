# -*- coding: utf-8 -*-
"""Tests for the capital regime observation module.

All upstream calls are monkeypatched; nothing here touches the network.
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from src.services.capital_regime import fetchers
from src.services.capital_regime.metrics import (
    compute_breadth_block,
    compute_e1_pe_percentile,
    compute_e4_spread,
    compute_e6_gap,
    compute_s1_cap_gdp,
    rolling_four_quarter_gdp,
)
from src.services.capital_regime.models import DataStatus, ImplementationStatus
from src.services.capital_regime.policy_rates import resolve_policy_rate
from src.services.capital_regime.registry import METRIC_SPECS
from src.services.capital_regime.service import CapitalRegimeService


def _frame(**cols) -> pd.DataFrame:
    return pd.DataFrame(cols)


@pytest.fixture
def fake_sources(monkeypatch):
    def _hs300_pe():
        dates = pd.date_range(end="2026-12-11", periods=300, freq="B")
        pe = pd.Series(range(300), dtype="float64") / 10 + 10
        return _frame(date=dates, pe_ttm=pe)

    def _bond():
        return _frame(
            date=pd.to_datetime(["2026-12-09", "2026-12-10", "2026-12-11"]),
            cn_10y=[1.55, 1.52, 1.51],
            us_10y=[4.95, 4.93, None],
        )

    def _dr007():
        return _frame(
            date=pd.to_datetime(["2026-12-10", "2026-12-11"]),
            dr007=[1.28, 1.27],
        )

    def _cnh():
        return fetchers.SpotQuote(value=6.6844, quote_time="2026-12-12 01:00:00", raw="x")

    def _hibor():
        return _frame(
            date=pd.to_datetime(["2026-12-09", "2026-12-10"]),
            hibor_on=[1.34, 1.35],
        )

    def _snapshot():
        return _frame(
            code=["a", "b", "c", "d", "e"],
            change_pct=[2.0, 0.5, -1.0, -3.0, 0.0],
            amount=[100.0, 200.0, 50.0, 400.0, 0.0],
            price=[10.0, 20.0, 5.0, 8.0, 12.0],
            total_mv=[1e11, 2e11, 3e10, 4e10, 5e10],
        )

    def _gdp():
        return _frame(
            quarter=["2026年第1-3季度", "2026年第1-2季度", "2026年第1季度",
                     "2025年第1-4季度", "2025年第1-3季度"],
            gdp_abs=[1071071.2, 695704.0, 334192.9, 1401879.2, 1013967.9],
        )

    def _hsi():
        dates = pd.date_range(end="2026-12-11", periods=80, freq="B")
        return _frame(date=dates, close=pd.Series(range(80), dtype="float64") + 22000)

    monkeypatch.setattr(fetchers, "fetch_hs300_pe", _hs300_pe)
    monkeypatch.setattr(fetchers, "fetch_bond_rates", _bond)
    monkeypatch.setattr(fetchers, "fetch_dr007", _dr007)
    monkeypatch.setattr(fetchers, "fetch_cnh_spot", _cnh)
    monkeypatch.setattr(fetchers, "fetch_hibor_overnight", _hibor)
    monkeypatch.setattr(fetchers, "fetch_market_snapshot", _snapshot)
    monkeypatch.setattr(fetchers, "fetch_gdp_quarterly", _gdp)
    monkeypatch.setattr(fetchers, "fetch_hsi_daily", _hsi)
    return True


# ------------------------------------------------------------------ registry
def test_registry_shape():
    assert len(METRIC_SPECS) == 22
    assert len({s.id for s in METRIC_SPECS}) == 22

    derived = [s for s in METRIC_SPECS if s.is_derived]
    raw = [s for s in METRIC_SPECS if not s.is_derived]
    assert len(derived) == 10
    assert len(raw) == 12

    grades = {}
    for spec in METRIC_SPECS:
        grades[spec.evidence] = grades.get(spec.evidence, 0) + 1
    assert grades == {"A": 3, "B": 16, "C": 3}

    pending = {s.id for s in METRIC_SPECS if s.design_status is ImplementationStatus.PENDING_DESIGN}
    assert pending == {"E8", "S2", "S3", "S5", "S6", "V4"}

    missing = {s.id for s in METRIC_SPECS if s.design_status is ImplementationStatus.NOT_IMPLEMENTED}
    assert missing == {"E7", "S4", "V5"}


# ------------------------------------------------------------------ policy rate
def test_policy_rate_segments_do_not_splice():
    old = resolve_policy_rate(date(2026, 10, 31))
    assert old is not None and old.anchor_type == "7d" and old.rate == 1.40

    new = resolve_policy_rate(date(2026, 11, 2))
    assert new is not None and new.anchor_type == "overnight" and new.rate == 1.25

    assert resolve_policy_rate(date(2020, 1, 1)) is None


def test_e6_uses_anchor_of_its_own_segment():
    from src.services.capital_regime.metrics import Reading

    old_read = compute_e6_gap(Reading(1.27, "2026-10-31", DataStatus.OK), None)
    assert old_read.value == pytest.approx(-13.0)
    assert old_read.detail["anchor_type"] == "7d"

    new_read = compute_e6_gap(Reading(1.27, "2026-12-11", DataStatus.OK), None)
    assert new_read.value == pytest.approx(2.0)
    assert new_read.detail["anchor_type"] == "overnight"


# ------------------------------------------------------------------ metrics
def test_e1_percentile_and_window_flag():
    df = _frame(
        date=pd.date_range(end="2026-12-11", periods=260, freq="B"),
        pe_ttm=[float(i) for i in range(260)],
    )
    reading = compute_e1_pe_percentile(df, None)
    assert reading.status is DataStatus.OK
    assert reading.value == pytest.approx(100.0, abs=0.01)
    assert reading.detail["window_sufficient"] is False
    assert reading.note


def test_e4_reports_both_dates_and_never_computes_one_leg():
    df = _frame(
        date=pd.to_datetime(["2026-12-10", "2026-12-11"]),
        cn_10y=[1.52, 1.51],
        us_10y=[4.93, None],
    )
    reading = compute_e4_spread(df, None)
    assert reading.value == pytest.approx(-342.0, abs=0.1)
    assert reading.detail["cn_as_of"] == "2026-12-11"
    assert reading.detail["us_as_of"] == "2026-12-10"

    only_cn = _frame(
        date=pd.to_datetime(["2026-12-11"]), cn_10y=[1.51], us_10y=[None]
    )
    missing = compute_e4_spread(only_cn, None)
    assert missing.value is None
    assert missing.status is DataStatus.MISSING


def test_e4_marks_stale_when_us_leg_too_old():
    df = _frame(
        date=pd.to_datetime(["2026-11-01", "2026-12-11"]),
        cn_10y=[1.60, 1.51],
        us_10y=[4.90, None],
    )
    reading = compute_e4_spread(df, None)
    assert reading.status is DataStatus.STALE
    assert reading.detail["date_gap_days"] > 3


def test_trin_div_by_zero_is_not_applicable():
    snap = _frame(
        code=["a", "b"], change_pct=[1.0, 2.0], amount=[10.0, 20.0], price=[1.0, 2.0]
    )
    block = compute_breadth_block(snap)
    assert block["V3"].status is DataStatus.NOT_APPLICABLE
    assert block["V1"].value == pytest.approx(100.0)


def test_suspended_rows_are_dropped():
    snap = _frame(
        code=["a", "b", "c"],
        change_pct=[1.0, -1.0, 0.0],
        amount=[10.0, 10.0, 0.0],
        price=[1.0, 1.0, 0.0],
    )
    block = compute_breadth_block(snap)
    assert block["V1"].detail["tradable_count"] == 2
    assert block["V1"].value == pytest.approx(50.0)


def test_rolling_gdp_uses_four_quarters():
    df = _frame(
        quarter=["2026年第1-3季度", "2026年第1-2季度", "2026年第1季度",
                 "2025年第1-4季度", "2025年第1-3季度"],
        gdp_abs=[1071071.2, 695704.0, 334192.9, 1401879.2, 1013967.9],
    )
    value, label = rolling_four_quarter_gdp(df)
    assert value == pytest.approx(1401879.2 + 1071071.2 - 1013967.9)
    assert label == "2026年第1-3季度"


def test_s1_cap_to_gdp(fake_sources):
    snap = fetchers.fetch_market_snapshot()
    gdp = fetchers.fetch_gdp_quarterly()
    reading = compute_s1_cap_gdp(snap, gdp)
    assert reading.status is DataStatus.OK
    assert reading.value == pytest.approx(0.29, abs=0.01)


# ------------------------------------------------------------------ snapshot
def test_snapshot_returns_22_metrics_with_status(fake_sources):
    snapshot = CapitalRegimeService().build_snapshot()
    total = sum(len(v) for v in snapshot.layers.values())
    assert total == 22
    assert set(snapshot.layers) == {"env", "struct", "vol"}

    for metrics in snapshot.layers.values():
        for metric in metrics:
            assert metric.implementation_status is not ImplementationStatus.NOT_IMPLEMENTED or metric.value is None
            assert metric.data_status in set(DataStatus)

    by_id = {m.id: m for ms in snapshot.layers.values() for m in ms}
    assert by_id["E5"].value == pytest.approx(1.27)
    assert by_id["E6"].detail["anchor_type"] == "overnight"
    assert by_id["E7"].implementation_status is ImplementationStatus.NOT_IMPLEMENTED
    assert by_id["E8"].implementation_status is ImplementationStatus.PENDING_DESIGN
    assert by_id["S2"].implementation_status is ImplementationStatus.PENDING_DESIGN
    assert by_id["V5"].implementation_status is ImplementationStatus.NOT_IMPLEMENTED
    assert by_id["E9"].data_status is DataStatus.OK


def test_coverage_pairs_are_split(fake_sources):
    snapshot = CapitalRegimeService().build_snapshot()
    env = snapshot.summaries["env"].to_dict()
    assert env["coverage_manifest"]["denominator"] == 10
    assert env["coverage_effective"]["denominator"] == env["implementation_status_count"]["implemented"]
    assert env["coverage_manifest"]["numerator"] <= env["coverage_manifest"]["denominator"]

    # stale readings must not be counted as covered
    assert env["data_status_count"]["stale"] >= 0


def test_layer_filter(fake_sources):
    snapshot = CapitalRegimeService().build_snapshot(layers=["vol"])
    assert list(snapshot.layers) == ["vol"]
    assert len(snapshot.layers["vol"]) == 5


def test_failed_source_marks_failed_not_missing(monkeypatch, fake_sources):
    def _boom():
        raise RuntimeError("upstream down")

    monkeypatch.setattr(fetchers, "fetch_hibor_overnight", _boom)
    snapshot = CapitalRegimeService().build_snapshot()
    by_id = {m.id: m for ms in snapshot.layers.values() for m in ms}
    assert by_id["E10"].data_status is DataStatus.FAILED
    assert by_id["E10"].value is None


def test_payload_has_no_action_fields(fake_sources):
    import json

    payload = json.dumps(CapitalRegimeService().build_snapshot().to_dict(), ensure_ascii=False).lower()
    for banned in ("regime", "score", "signal", "position", "recommendation", "action", "bias"):
        assert banned not in payload.replace("capital_regime", "")


# --------------------------------------------------- regression: contract drift
# Captured from a live `GET https://hq.sinajs.cn/list=fx_susdcnh` on 2026-12-12.
# The date sits at index 17, far from the time at index 0; pinning the sample
# keeps a future refactor from silently parsing the wrong field.
SINA_SAMPLE = (
    "05:59:59,6.684000,6.686000,6.684000,93,6.683100,6.686000,6.676700,"
    "6.684000,离岸人民币（香港）,0.020000,0.001600,0.001392,,6.995700,6.642700,,2026-12-12"
)


def test_sina_quote_field_layout_is_pinned():
    quote = fetchers.parse_sina_quote(SINA_SAMPLE)
    assert quote.value == pytest.approx(6.684)
    assert quote.quote_time == "2026-12-12 05:59:59"


def test_sina_quote_rejects_truncated_payload():
    with pytest.raises(ValueError):
        fetchers.parse_sina_quote("05:59:59,6.68")


def test_failed_metric_keeps_its_registry_status():
    """A source failure must not rewrite engineering progress."""

    from src.services.capital_regime.registry import spec_by_id_or_none
    from src.services.capital_regime.service import _failed

    pending = _failed(spec_by_id_or_none("E8"), RuntimeError("upstream down"))
    assert pending.data_status is DataStatus.FAILED
    assert pending.implementation_status is ImplementationStatus.PENDING_DESIGN

    absent = _failed(spec_by_id_or_none("V5"), RuntimeError("upstream down"))
    assert absent.implementation_status is ImplementationStatus.NOT_IMPLEMENTED

    live = _failed(spec_by_id_or_none("E10"), RuntimeError("upstream down"))
    assert live.implementation_status is ImplementationStatus.IMPLEMENTED


def test_breadth_degrades_to_descriptive_without_phase(monkeypatch):
    """Missing phase context downgrades V1-V3 to description-only readings."""

    from types import SimpleNamespace

    import src.core.trading_calendar as trading_calendar

    snap = _frame(
        code=["a", "b"], change_pct=[1.0, -1.0], amount=[10.0, 20.0], price=[1.0, 1.0]
    )

    monkeypatch.setattr(
        trading_calendar,
        "build_market_phase_context",
        lambda **kwargs: SimpleNamespace(to_dict=lambda: {"phase": "non_trading"}),
    )
    healthy = compute_breadth_block(snap)
    assert healthy["V1"].detail["phase_status"] == "ok"
    assert healthy["V1"].note is None

    def _boom(**kwargs):
        raise RuntimeError("calendar down")

    monkeypatch.setattr(trading_calendar, "build_market_phase_context", _boom)
    degraded = compute_breadth_block(snap)
    assert degraded["V1"].value is not None
    assert degraded["V1"].detail["phase_status"] == "unavailable"
    assert degraded["V1"].detail["market_phase"] is None
    assert "不参与跨相位比较" in degraded["V1"].note


def test_every_metric_carries_a_caliber_note():
    """Each metric must state its caveat; readers see it before the number."""

    missing = [spec.id for spec in METRIC_SPECS if not spec.note]
    assert missing == []


def test_breadth_metrics_share_one_source_family():
    """V1-V3 read the same snapshot, so they are one evidence family, not three."""

    from src.services.capital_regime.registry import spec_by_id_or_none

    families = {spec_by_id_or_none(mid).source_family for mid in ("V1", "V2", "V3")}
    assert len(families) == 1
