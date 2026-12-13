# -*- coding: utf-8 -*-
"""Pure calculation helpers for the capital regime metrics.

Every function takes already-fetched frames and returns a ``Reading``. They do
no I/O, which keeps them easy to unit-test.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

import pandas as pd

from src.services.capital_regime.models import DataStatus

logger = logging.getLogger(__name__)


@dataclass
class Reading:
    value: float | None
    as_of: str | None
    status: DataStatus
    detail: dict[str, Any] = field(default_factory=dict)
    note: str | None = None


def _iso(ts: Any) -> str | None:
    if ts is None or pd.isna(ts):
        return None
    if isinstance(ts, (datetime, pd.Timestamp)):
        return ts.strftime("%Y-%m-%d")
    return str(ts)


def _as_ts(as_of: str | date | None) -> pd.Timestamp:
    if as_of is None:
        return pd.Timestamp(date.today())
    return pd.Timestamp(as_of)


def _last_on_or_before(df: pd.DataFrame, col: str, cutoff: pd.Timestamp) -> pd.Series | None:
    usable = df[df["date"] <= cutoff]
    usable = usable.dropna(subset=[col])
    if usable.empty:
        return None
    return usable.iloc[-1]


# ---------------------------------------------------------------- E1
def compute_e1_pe_percentile(df: pd.DataFrame, as_of: date | str | None) -> Reading:
    """Percentile rank of the latest CSI 300 trailing PE inside the window."""

    if df is None or df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "empty series"})

    cutoff = _as_ts(as_of)
    window = df[df["date"] <= cutoff].dropna(subset=["pe_ttm"])
    if len(window) < 60:
        return Reading(
            None, _iso(window["date"].iloc[-1]) if len(window) else None,
            DataStatus.STALE,
            {"window_days": int(len(window)), "reason": "window shorter than 60 observations"},
        )

    latest = window.iloc[-1]
    pe_t = float(latest["pe_ttm"])
    n = len(window)
    pct = float((window["pe_ttm"] < pe_t).sum()) / (n - 1) * 100.0

    detail = {
        "pe_ttm": round(pe_t, 2),
        "window_days": int(n),
        "window_target_days": 1250,
        "window_sufficient": bool(n >= 1250),
    }
    note = None
    if n < 1250:
        note = f"数据源仅 {n} 个交易日，5 年主窗口未满足；先看 window_days，分位仅供短期参考。"
    return Reading(round(pct, 2), _iso(latest["date"]), DataStatus.OK, detail, note)


# ---------------------------------------------------------------- E2 / E3
def compute_bond_yield(df: pd.DataFrame, col: str, as_of: date | str | None) -> Reading:
    if df is None or df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "empty series"})
    row = _last_on_or_before(df, col, _as_ts(as_of))
    if row is None:
        return Reading(None, None, DataStatus.MISSING, {"reason": f"no value for {col}"})
    return Reading(round(float(row[col]), 4), _iso(row["date"]), DataStatus.OK)


# ---------------------------------------------------------------- E4
def compute_e4_spread(
    df: pd.DataFrame,
    as_of: date | str | None,
    *,
    stale_days: int = 3,
) -> Reading:
    """CN 10Y minus US 10Y, anchored on the CN trading date.

    Both legs report their own date. A missing leg yields ``missing``; the two
    legs are never combined unilaterally.
    """

    if df is None or df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "empty series"})

    cutoff = _as_ts(as_of)
    cn_row = _last_on_or_before(df, "cn_10y", cutoff)
    if cn_row is None:
        return Reading(None, None, DataStatus.MISSING, {"reason": "cn leg unavailable"})

    us_row = _last_on_or_before(df, "us_10y", cn_row["date"])
    if us_row is None:
        return Reading(
            None, None, DataStatus.MISSING,
            {"cn_as_of": _iso(cn_row["date"]), "us_as_of": None,
             "reason": "us leg unavailable, not computed unilaterally"},
        )

    gap = (cn_row["date"] - us_row["date"]).days
    status = DataStatus.STALE if gap > stale_days else DataStatus.OK
    value = round((float(cn_row["cn_10y"]) - float(us_row["us_10y"])) * 100.0, 1)
    return Reading(
        value,
        _iso(cn_row["date"]),
        status,
        {
            "cn_as_of": _iso(cn_row["date"]),
            "us_as_of": _iso(us_row["date"]),
            "date_gap_days": int(gap),
            "cn_10y": float(cn_row["cn_10y"]),
            "us_10y": float(us_row["us_10y"]),
        },
    )


# ---------------------------------------------------------------- E5
def compute_dr007(df: pd.DataFrame, as_of: date | str | None) -> Reading:
    if df is None or df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "empty series"})
    row = _last_on_or_before(df, "dr007", _as_ts(as_of))
    if row is None:
        return Reading(None, None, DataStatus.MISSING, {"reason": "no dr007"})
    return Reading(round(float(row["dr007"]), 4), _iso(row["date"]), DataStatus.OK)


# ---------------------------------------------------------------- E6


def compute_e6_gap(dr007_reading: Reading, as_of: date | str | None) -> Reading:
    """DR007 minus the segmented policy rate.

    The anchor switched on 2026-11-02; the two segments are reported with
    distinct ``anchor_type`` values and must not be spliced.
    """

    from src.services.capital_regime.policy_rates import resolve_policy_rate

    if dr007_reading.value is None:
        return Reading(
            None, dr007_reading.as_of, DataStatus.MISSING,
            {"reason": "dr007 unavailable"},
        )

    anchor_date = pd.Timestamp(dr007_reading.as_of).date() if dr007_reading.as_of else date.today()
    segment = resolve_policy_rate(anchor_date)
    if segment is None:
        return Reading(
            None, dr007_reading.as_of, DataStatus.NOT_APPLICABLE,
            {"reason": f"no policy rate segment covers {anchor_date.isoformat()}"},
        )

    value = round((dr007_reading.value - segment.rate) * 100.0, 1)
    detail = {
        "anchor_type": segment.anchor_type,
        "anchor_instrument": segment.instrument,
        "anchor_rate_pct": segment.rate,
        "anchor_effective_from": segment.effective_from.isoformat(),
        "anchor_source": segment.source,
        "anchor_source_grade": segment.source_grade,
        "segments_not_spliced": True,
    }
    note = None
    if segment.anchor_type == "overnight":
        note = "2026-11-02 起锚为隔夜逆回购；断点两侧不可直接比较，也不可合并回测。"
    return Reading(value, dr007_reading.as_of, DataStatus.OK, detail, note)


# ---------------------------------------------------------------- E9
def compute_e9_cnh(quote: Any) -> Reading:
    if quote is None:
        return Reading(None, None, DataStatus.MISSING, {"reason": "no quote"})
    stamp = getattr(quote, "quote_time", None)
    as_of = str(stamp)[:10] if stamp else None
    return Reading(
        round(float(quote.value), 4),
        as_of,
        DataStatus.OK,
        {"quote_time": stamp, "raw": getattr(quote, "raw", None)},
    )


# ---------------------------------------------------------------- E10
def compute_e10_hibor(df: pd.DataFrame, as_of: date | str | None) -> Reading:
    if df is None or df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "empty series"})
    row = _last_on_or_before(df, "hibor_on", _as_ts(as_of))
    if row is None:
        return Reading(None, None, DataStatus.MISSING, {"reason": "no hibor value"})
    return Reading(round(float(row["hibor_on"]), 4), _iso(row["date"]), DataStatus.OK)


# ---------------------------------------------------------------- S1
_QUARTER_RE = re.compile(r"(\d{4})年第1-(\d)季度")


def rolling_four_quarter_gdp(df: pd.DataFrame) -> tuple[float | None, str | None]:
    """Rolling four-quarter GDP in 亿元 from cumulative quarterly rows."""

    if df is None or df.empty:
        return None, None

    parsed: list[tuple[int, int, float, str]] = []
    for _, row in df.iterrows():
        label = str(row["quarter"])
        m = _QUARTER_RE.search(label)
        if not m:
            continue
        year, upto = int(m.group(1)), int(m.group(2))
        parsed.append((year, upto, float(row["gdp_abs"]), label))
    if not parsed:
        return None, None

    parsed.sort(key=lambda item: (item[0], item[1]))
    year, upto, value, label = parsed[-1]

    if upto == 4:
        return value, label

    prev_full = next((p for p in parsed if p[0] == year - 1 and p[1] == 4), None)
    prev_same = next((p for p in parsed if p[0] == year - 1 and p[1] == upto), None)
    if prev_full is None or prev_same is None:
        return value, label
    return value + prev_full[2] - prev_same[2], label


def compute_s1_cap_gdp(snapshot: pd.DataFrame, gdp_df: pd.DataFrame) -> Reading:
    """Total A-share market cap divided by rolling four-quarter GDP."""

    if snapshot is None or snapshot.empty or "total_mv" not in snapshot.columns:
        return Reading(None, None, DataStatus.MISSING, {"reason": "snapshot unavailable"})

    total_mv_yuan = pd.to_numeric(snapshot["total_mv"], errors="coerce").sum()
    if not total_mv_yuan or pd.isna(total_mv_yuan):
        return Reading(None, None, DataStatus.MISSING, {"reason": "total_mv empty"})

    gdp_yi, label = rolling_four_quarter_gdp(gdp_df)
    if gdp_yi is None:
        return Reading(None, None, DataStatus.MISSING, {"reason": "gdp unavailable"})

    total_mv_yi = float(total_mv_yuan) / 1e8
    value = round(total_mv_yi / gdp_yi * 100.0, 2)
    return Reading(
        value,
        _iso(datetime.now()),
        DataStatus.OK,
        {
            "total_mv_yi": round(total_mv_yi, 1),
            "gdp_rolling_4q_yi": round(gdp_yi, 1),
            "gdp_quarter_label": label,
        },
        note="分子当日市值、分母最近四季 GDP，时点不同步；看长期位置，不作精确估值或短期择时。",
    )


# ---------------------------------------------------------------- S7
def compute_s7_hsi(df: pd.DataFrame, as_of: date | str | None) -> Reading:
    if df is None or df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "empty series"})

    window = df[df["date"] <= _as_ts(as_of)].dropna(subset=["close"])
    if len(window) < 60:
        return Reading(None, None, DataStatus.STALE, {"reason": "fewer than 60 bars"})

    close = float(window["close"].iloc[-1])
    ma20 = float(window["close"].tail(20).mean())
    ma60 = float(window["close"].tail(60).mean())
    last60 = window["close"].tail(60)
    lo, hi = float(last60.min()), float(last60.max())
    pos60 = (close - lo) / (hi - lo) * 100.0 if hi > lo else None

    detail = {
        "close": round(close, 2),
        "ma20": round(ma20, 2),
        "ma60": round(ma60, 2),
        "ma20_vs_ma60": "above" if ma20 > ma60 else ("below" if ma20 < ma60 else "equal"),
        "close_vs_ma60": "above" if close > ma60 else ("below" if close < ma60 else "equal"),
        "pos_in_60d_range": round(pos60, 1) if pos60 is not None else None,
        "range_60d": {"low": round(lo, 2), "high": round(hi, 2)},
    }
    return Reading(round(close, 2), _iso(window["date"].iloc[-1]), DataStatus.OK, detail)


# ---------------------------------------------------------------- V1 / V2 / V3


def _tradable(snapshot: pd.DataFrame) -> pd.DataFrame:
    """Drop suspended rows: no turnover or no price."""

    df = snapshot.copy()
    for col in ("change_pct", "amount", "price"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    mask = pd.Series(True, index=df.index)
    if "amount" in df.columns:
        mask &= df["amount"].fillna(0) > 0
    if "price" in df.columns:
        mask &= df["price"].fillna(0) > 0
    return df[mask]


def _market_date_and_phase() -> tuple[str | None, str | None, str]:
    """Resolve the effective CN trading date plus the phase label.

    Returns ``(as_of, phase, phase_status)``. The two lookups fail
    independently: a broken phase context must not cost us the data date,
    and a broken calendar must not be papered over with today's date.

    When ``phase_status`` is not ``"ok"`` the breadth readings degrade to
    descriptive only — they are still true readings of the snapshot, but they
    are no longer comparable across market phases, and the caller must say so
    in the note instead of leaving the phase field silently empty.
    """

    as_of: str | None = None
    phase: str | None = None
    phase_status = "ok"

    try:
        from src.core.trading_calendar import get_effective_trading_date

        as_of = get_effective_trading_date("cn").isoformat()
    except Exception as exc:  # noqa: BLE001 - date falls back to None
        logger.warning("capital-regime effective trading date unavailable: %s", exc)
        as_of = None

    try:
        from src.core.trading_calendar import build_market_phase_context

        context = build_market_phase_context(market="cn").to_dict()
        phase = context.get("phase")
        if not phase:
            phase_status = "unavailable"
    except Exception as exc:  # noqa: BLE001 - phase context is not fatal
        logger.warning("market phase context unavailable: %s", exc)
        phase_status = "unavailable"

    return as_of, phase, phase_status


def compute_breadth_block(snapshot: pd.DataFrame) -> dict[str, Reading]:
    """V1 breadth, V2 amount-price divergence, V3 TRIN."""

    out: dict[str, Reading] = {}
    if snapshot is None or snapshot.empty:
        for mid in ("V1", "V2", "V3"):
            out[mid] = Reading(None, None, DataStatus.MISSING, {"reason": "snapshot unavailable"})
        return out

    df = _tradable(snapshot)
    if df.empty:
        for mid in ("V1", "V2", "V3"):
            out[mid] = Reading(None, None, DataStatus.MISSING, {"reason": "no tradable rows"})
        return out

    up = df[df["change_pct"] > 0]
    down = df[df["change_pct"] < 0]
    total_count = len(df)
    total_amount = float(df["amount"].sum())
    up_count, down_count = len(up), len(down)
    up_amount = float(up["amount"].sum())
    down_amount = float(down["amount"].sum())

    as_of, phase, phase_status = _market_date_and_phase()

    # Missing phase context does not invalidate the reading, it downgrades what
    # the reading can be used for: description only, no cross-phase comparison.
    degraded_note = (
        "相位上下文不可用：读数为当日快照的描述性记录，不参与跨相位比较。"
        if phase_status != "ok"
        else None
    )

    base = {
        "tradable_count": int(total_count),
        "up_count": int(up_count),
        "down_count": int(down_count),
        "flat_count": int(total_count - up_count - down_count),
        "total_amount": round(total_amount, 0),
        "up_amount": round(up_amount, 0),
        "down_amount": round(down_amount, 0),
        "market_phase": phase,
        "phase_status": phase_status,
    }

    # V1 breadth
    v1 = round(up_count / total_count * 100.0, 2) if total_count else None
    out["V1"] = Reading(v1, as_of, DataStatus.OK, dict(base), note=degraded_note)

    # V2 amount-price divergence
    if total_count and total_amount > 0:
        v2 = round((up_amount / total_amount - up_count / total_count) * 100.0, 2)
        out["V2"] = Reading(v2, as_of, DataStatus.OK, dict(base), note=degraded_note)
    else:
        out["V2"] = Reading(
            None, as_of, DataStatus.NOT_APPLICABLE, dict(base), note=degraded_note
        )

    # V3 TRIN - three divide-by-zero cases become not_applicable
    if down_count == 0 or down_amount <= 0 or up_amount <= 0:
        reason = []
        if down_count == 0:
            reason.append("down_count=0")
        if down_amount <= 0:
            reason.append("down_amount=0")
        if up_amount <= 0:
            reason.append("up_amount=0")
        out["V3"] = Reading(
            None, as_of, DataStatus.NOT_APPLICABLE,
            {**base, "reason": ",".join(reason)}, note=degraded_note,
        )
    else:
        v3 = round((up_count / down_count) / (up_amount / down_amount), 4)
        out["V3"] = Reading(v3, as_of, DataStatus.OK, dict(base), note=degraded_note)

    return out
