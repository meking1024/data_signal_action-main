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


# ---------------------------------------------------------------- E7
def compute_e7_ncd(df: pd.DataFrame, as_of: date | str | None) -> Reading:
    """AAA 1Y negotiable-CD yield.

    The 1Y node is not published every day; when the source stops at 11M the
    latest shorter node is used and ``term_years`` says so, so the reading is
    never silently labelled 1Y.
    """

    if df is None or df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "empty ncd series"})
    row = _last_on_or_before(df, "ncd_1y", _as_ts(as_of))
    if row is None:
        return Reading(None, None, DataStatus.MISSING, {"reason": "no ncd value on or before as_of"})
    term = float(row.get("term_years")) if "term_years" in row else None
    return Reading(
        round(float(row["ncd_1y"]), 4),
        _iso(row["date"]),
        DataStatus.OK,
        {"term_years": term, "target_term_years": 1.0},
        note=None if term is None or abs(term - 1.0) < 1e-6 else "1Y 节点缺失，取 1 年内最长节点（见 term_years）",
    )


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


# ---------------------------------------------------------------- S2
def compute_s2_market_pe_percentile(df: pd.DataFrame, as_of: date | str | None) -> Reading:
    """全市场（中位数）PE 在近 5 年（60 个月）内的分位。

    口径（2026-12-13 决策）：中位数 PE，5 年滚动窗口，10 年作对照。
    源为月频，故窗口以"月"计，不按交易日。
    """

    if df is None or df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "empty series"})

    cutoff = _as_ts(as_of)
    window = df[df["date"] <= cutoff].dropna(subset=["middle_pe"]).tail(60)
    if len(window) < 24:
        return Reading(
            None,
            _iso(window["date"].iloc[-1]) if len(window) else None,
            DataStatus.STALE,
            {"window_months": int(len(window)), "reason": "window shorter than 24 months"},
        )

    latest = window.iloc[-1]
    pe = float(latest["middle_pe"])
    n = len(window)
    pct = float((window["middle_pe"] < pe).sum()) / (n - 1) * 100.0

    detail = {
        "middle_pe": round(pe, 2),
        "window_months": int(n),
        "window_target_months": 60,
        "window_sufficient": bool(n >= 60),
    }
    note = None
    if n < 60:
        note = f"源仅 {n} 个月可用，5 年窗口未满，分位仅供短期参考。"
    return Reading(round(pct, 2), _iso(latest["date"]), DataStatus.OK, detail, note)


# ---------------------------------------------------------------- S3
def compute_s3_erp(pe_df: pd.DataFrame, bond_df: pd.DataFrame, as_of: date | str | None) -> Reading:
    """股债利差 ERP = 100 / PE − 10Y 国债收益率（百分点）。

    PE 与 S2 同口径（全市场中位数，月频）；国债取最近一个可得交易日。
    两侧日期不同步时原样返回两个日期，不做插值。
    """

    if pe_df is None or pe_df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "market pe unavailable"})
    if bond_df is None or bond_df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "bond yields unavailable"})

    cutoff = _as_ts(as_of)
    pe_rows = pe_df[pe_df["date"] <= cutoff].dropna(subset=["middle_pe"])
    bond_rows = bond_df[bond_df["date"] <= cutoff].dropna(subset=["cn_10y"])
    if pe_rows.empty or bond_rows.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "no observation before as_of"})

    pe_row, bond_row = pe_rows.iloc[-1], bond_rows.iloc[-1]
    pe = float(pe_row["middle_pe"])
    if pe <= 0:
        return Reading(None, None, DataStatus.INVALID, {"reason": "non-positive pe", "pe": pe})

    yield_pct = float(bond_row["cn_10y"])
    erp = 100.0 / pe - yield_pct

    detail = {
        "pe_middle": round(pe, 2),
        "pe_date": _iso(pe_row["date"]),
        "cn_10y": round(yield_pct, 4),
        "cn_10y_date": _iso(bond_row["date"]),
    }
    gap_days = abs((pd.Timestamp(pe_row["date"]) - pd.Timestamp(bond_row["date"])).days)
    note = None
    if gap_days > 31:
        note = f"PE 与国债日期相差 {gap_days} 天（PE 为月频），利差仅供量级参考。"
    return Reading(round(erp, 2), _iso(pe_row["date"]), DataStatus.OK, detail, note)


# ---------------------------------------------------------------- S5
def _third_friday(year: int, month: int) -> pd.Timestamp:
    """当月第三个周五（股指期货交割日）。"""

    first = pd.Timestamp(year=year, month=month, day=1)
    offset = (4 - first.weekday()) % 7  # 周五 weekday == 4
    return first + pd.Timedelta(days=offset + 14)


def _next_expiry(ts: pd.Timestamp) -> pd.Timestamp:
    """给定日期之后（含当日）最近一个交割日。"""

    expiry = _third_friday(ts.year, ts.month)
    if expiry < ts.normalize():
        nxt = pd.Timestamp(year=ts.year, month=ts.month, day=1) + pd.offsets.MonthBegin(1)
        expiry = _third_friday(nxt.year, nxt.month)
    return expiry


# ---------------------------------------------------------------- S4
def compute_s4_sovereign_holdings(df: pd.DataFrame, as_of: date | str | None = None) -> Reading:
    """Sovereign-fund share count, latest report period vs the one before.

    Quarterly and published with about a one-quarter lag, so ``as_of`` means
    "the latest report period available", not the observation date. The basket
    is a fixed sample (the four big banks), not 汇金's whole book.
    """

    if df is None or df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "no sovereign holding rows"})

    usable = df.copy()
    usable["period"] = usable["period"].astype(str)
    cutoff = _as_ts(as_of).strftime("%Y%m%d")
    usable = usable[usable["period"] <= cutoff]
    periods = sorted(usable["period"].unique())
    if len(periods) < 2:
        return Reading(
            None, None, DataStatus.MISSING,
            {"reason": "need two report periods", "periods": periods},
        )
    cur_period, prev_period = periods[-1], periods[-2]
    cur = usable[usable["period"] == cur_period]
    prev = usable[usable["period"] == prev_period]
    cur_total = float((cur["hj_shares"].fillna(0) + cur["zj_shares"].fillna(0)).sum())
    prev_total = float((prev["hj_shares"].fillna(0) + prev["zj_shares"].fillna(0)).sum())
    if prev_total <= 0:
        return Reading(None, None, DataStatus.MISSING, {"reason": "previous period total is zero"})

    change_pct = (cur_total / prev_total - 1.0) * 100.0
    by_stock = {}
    for _, row in cur.iterrows():
        code = str(row["code"])
        prev_row = prev[prev["code"].astype(str) == code]
        prev_shares = 0.0
        if not prev_row.empty:
            prev_shares = float(prev_row.iloc[0]["hj_shares"] + prev_row.iloc[0]["zj_shares"])
        by_stock[code] = {
            "name": row["name"],
            "hj_shares": float(row["hj_shares"]),
            "zj_shares": float(row["zj_shares"]),
            "prev_total": prev_shares,
        }

    return Reading(
        round(change_pct, 3),
        cur_period[:4] + "-" + cur_period[4:6] + "-" + cur_period[6:],
        DataStatus.OK,
        {
            "period": cur_period,
            "prev_period": prev_period,
            "total_shares": round(cur_total, 0),
            "prev_total_shares": round(prev_total, 0),
            "basket": sorted(by_stock),
            "by_stock": by_stock,
        },
        note="季频、滞后约一季：取最近两个报告期的十大股东持股数量。样本仅四大行（工/建/农/中），不代表汇金全部持仓（ETF、券商等未覆盖）。",
    )


def compute_s5_if_basis(if_df: pd.DataFrame, spot_df: pd.DataFrame, as_of: date | str | None) -> Reading:
    """IF 主力合约年化基差率 = (F − S) / S × 365 / 剩余天数 × 100。

    口径（2026-12-13 决策）：主力连续合约，现货用沪深 300 收盘，
    年化按 365 自然日，剩余天数算到当月第三个周五。
    """

    if if_df is None or if_df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "if futures unavailable"})
    if spot_df is None or spot_df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "hs300 spot unavailable"})

    cutoff = _as_ts(as_of)
    fut_rows = if_df[if_df["date"] <= cutoff].dropna(subset=["close"])
    if fut_rows.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "no futures bar before as_of"})

    fut_row = fut_rows.iloc[-1]
    fut_date = pd.Timestamp(fut_row["date"])
    fut_price = float(fut_row["close"])

    # 现货取同一交易日；若当日缺（停市/未更新），退回之前最近一个交易日
    spot_rows = spot_df[spot_df["date"] <= fut_date].dropna(subset=["close"])
    if spot_rows.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "no spot bar before futures date"})
    spot_row = spot_rows.iloc[-1]
    spot_price = float(spot_row["close"])
    if spot_price <= 0:
        return Reading(None, None, DataStatus.INVALID, {"reason": "non-positive spot", "spot": spot_price})

    # 合约身份由 fetcher 放在 attrs：能拿到具体合约（IF2612）就用它的真实
    # 到期日；只有连续序列（IF0）时，只能按行情月推算，必须标成近似——
    # 连续序列在交割日前就可能切月，用行情月推算在换月附近会把到期日算错。
    contract = None
    contract_expiry = None
    approx_expiry = True
    try:
        contract = if_df.attrs.get("contract")
        approx_expiry = bool(if_df.attrs.get("approx", True))
        raw_expiry = if_df.attrs.get("expiry")
        contract_expiry = pd.Timestamp(raw_expiry) if raw_expiry else None
    except Exception:  # noqa: BLE001 - attrs 缺失时按连续合约处理
        pass

    if contract_expiry is not None and not approx_expiry and fut_date.normalize() <= contract_expiry:
        expiry = contract_expiry
        approx_expiry = False
    else:
        expiry = _next_expiry(fut_date)
        approx_expiry = True

    days_left = max((expiry - fut_date.normalize()).days, 1)
    basis = (fut_price - spot_price) / spot_price * 100.0
    annualized = basis * 365.0 / days_left

    detail = {
        "futures_close": round(fut_price, 2),
        "futures_date": _iso(fut_date),
        "spot_close": round(spot_price, 2),
        "spot_date": _iso(spot_row["date"]),
        "expiry": _iso(expiry),
        "days_to_expiry": int(days_left),
        "basis_pct": round(basis, 4),
        "contract": contract or "IF0",
        "expiry_is_approx": approx_expiry,
    }
    notes = []
    if _iso(spot_row["date"]) != _iso(fut_date):
        notes.append("现货与期货不是同一交易日，基差含时间差；仅作方向参考。")
    if approx_expiry:
        notes.append("到期日按行情月第三个周五推算（未能映射到具体合约），换月附近年化值可能失真。")
    note = " ".join(notes) or None
    return Reading(round(annualized, 2), _iso(fut_date), DataStatus.OK, detail, note)


# ---------------------------------------------------------------- V4
# ---------------------------------------------------------------- S6
def compute_s6_etf_share_change(df: pd.DataFrame, as_of: date | str | None = None) -> Reading:
    """Day-over-day change of the aggregate broad-base ETF share count.

    Aggregate = sum of shares across the pool; the change is expressed in
    percent of the previous day's total, so a large fund carries more weight
    than a small one (that is the intended "money actually moved" reading).
    """

    if df is None or df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "empty etf share series"})
    cutoff = _as_ts(as_of)
    usable = df[df["date"] <= cutoff]
    dates = sorted(usable["date"].unique())
    if len(dates) < 2:
        return Reading(
            None, None, DataStatus.MISSING,
            {"reason": "need two snapshots to compute a change", "dates": [str(d)[:10] for d in dates]},
        )
    cur_date, prev_date = dates[-1], dates[-2]
    cur = usable[usable["date"] == cur_date].groupby("code")["shares"].sum()
    prev = usable[usable["date"] == prev_date].groupby("code")["shares"].sum()
    common = cur.index.intersection(prev.index)
    if len(common) == 0:
        return Reading(None, None, DataStatus.MISSING, {"reason": "no overlapping ETF codes"})
    total_cur = float(cur[common].sum())
    total_prev = float(prev[common].sum())
    if total_prev <= 0:
        return Reading(None, None, DataStatus.MISSING, {"reason": "previous total is zero"})
    change_pct = (total_cur / total_prev - 1.0) * 100.0
    per_code = {
        str(code): round((float(cur[code]) / float(prev[code]) - 1.0) * 100.0, 3)
        for code in common
        if float(prev[code]) > 0
    }
    gap_days = int((pd.Timestamp(cur_date) - pd.Timestamp(prev_date)).days)
    # A missing snapshot in between means this is a multi-day change, not a
    # daily one; flag it instead of quietly presenting it as day-over-day.
    stale = gap_days > 5
    note = "上交所宽基 ETF 池合计份额环比；交易所披露滞后一个交易日，深市未纳入。"
    if stale:
        note = f"上交所宽基 ETF 池合计份额变化，跨 {gap_days} 个自然日（中间交易日快照缺失）；深市未纳入。"
    return Reading(
        round(change_pct, 3),
        _iso(cur_date),
        DataStatus.STALE if stale else DataStatus.OK,
        {
            "gap_days": gap_days,
            "prev_date": _iso(prev_date),
            "pool": sorted(str(c) for c in common),
            "total_shares_10k": round(total_cur, 2),
            "prev_total_shares_10k": round(total_prev, 2),
            "change_by_code_pct": per_code,
        },
        note=note,
    )


def compute_v4_turnover_ratio(df: pd.DataFrame, as_of: date | str | None) -> Reading:
    """量比 = 当日成交额 / 前 5 个交易日均额（不含当日）。

    口径（2026-12-13 决策）：5 日窗口，与个股 ``volume_ratio`` 一致。
    """

    if df is None or df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "empty series"})

    cutoff = _as_ts(as_of)
    window = df[df["date"] <= cutoff].dropna(subset=["amount"])
    if len(window) < 6:
        return Reading(
            None,
            _iso(window["date"].iloc[-1]) if len(window) else None,
            DataStatus.STALE,
            {"observations": int(len(window)), "reason": "need at least 6 bars"},
        )

    today = window.iloc[-1]
    prior = window.iloc[-6:-1]
    avg = float(prior["amount"].mean())
    if avg <= 0:
        return Reading(None, None, DataStatus.INVALID, {"reason": "non-positive average amount"})

    ratio = float(today["amount"]) / avg
    detail = {
        "amount_today": float(today["amount"]),
        "avg_amount_5d": round(avg, 2),
        "window_days": 5,
    }
    return Reading(round(ratio, 3), _iso(today["date"]), DataStatus.OK, detail)


def _next_business_day(day: pd.Timestamp) -> pd.Timestamp:
    """Next A-share trading day; falls back to weekday logic if calendar fails."""

    try:
        from src.core.trading_calendar import get_next_trading_date

        nxt = get_next_trading_date("cn", day.date())
        if nxt is not None:
            return pd.Timestamp(nxt)
    except Exception:  # noqa: BLE001 - calendar is optional at runtime
        pass
    nxt = day + pd.Timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += pd.Timedelta(days=1)
    return nxt


def _is_business_day(day: pd.Timestamp) -> bool:
    try:
        from src.core.trading_calendar import is_market_open

        return bool(is_market_open("cn", day.date()))
    except Exception:  # noqa: BLE001
        return day.weekday() < 5


def omo_maturity_date(issue: pd.Timestamp, tenor_days: int) -> pd.Timestamp:
    """Maturity of one reverse-repo leg.

    隔夜 matures on the next trading day; a term leg matures after ``tenor_days``
    **natural** days (so a Friday 7-day leg matures the next Friday, and the
    weekend is simply carried), rolled forward to the next trading day when the
    landing date is a holiday.
    """

    issue = pd.Timestamp(issue).normalize()
    if tenor_days <= 1:
        return _next_business_day(issue)
    target = issue + pd.Timedelta(days=int(tenor_days))
    while not _is_business_day(target):
        target += pd.Timedelta(days=1)
    return target


def compute_e8_omo(df: pd.DataFrame, as_of: date | str | None = None) -> Reading:
    """OMO net injection = 投放_t − 到期_t, reverse repo only.

    口径（2026-12-16 用户确认）：按**操作日**归属；只计公开市场逆回购
    （隔夜 + 7 天等期限，不含 MLF、买断式逆回购、国库现金定存、央票互换）；
    到期按自然日累加——一笔操作在其期限落到的那一天计入到期，跨周末不外推。

    ``df`` is DataFrame[date, tenor, amount] with 亿元 as the unit.
    """

    if df is None or df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "empty OMO series"})
    frame = df.copy()
    frame["date"] = pd.to_datetime(frame["date"]).dt.normalize()
    frame["amount"] = pd.to_numeric(frame["amount"], errors="coerce")
    frame = frame.dropna(subset=["amount", "tenor"])
    cutoff = _as_ts(as_of)
    frame = frame[frame["date"] <= cutoff]
    if frame.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "no OMO rows before as_of"})

    from src.services.capital_regime.fetchers import omo_tenor_days

    target = pd.Timestamp(frame["date"].max()).normalize()
    today = frame[frame["date"] == target]

    injected = float(today["amount"].sum())
    injected_by_tenor = (
        today.groupby("tenor")["amount"].sum().round(2).to_dict() if not today.empty else {}
    )

    matured = 0.0
    matured_detail: list[dict[str, Any]] = []
    for row in frame.itertuples(index=False):
        try:
            tenor_days = omo_tenor_days(str(row.tenor))
            if omo_maturity_date(row.date, tenor_days) == target:
                matured += float(row.amount)
                matured_detail.append(
                    {"issue_date": _iso(row.date), "tenor": str(row.tenor), "amount": round(float(row.amount), 2)}
                )
        except Exception:  # noqa: BLE001 - unknown tenor is skipped, not fatal
            continue

    net = injected - matured
    note = (
        "口径：按操作日归属，只计公开市场逆回购（隔夜与 7 天等期限，不含 MLF、"
        "买断式逆回购、国库现金定存、央票互换）；到期按期限自然日累加，隔夜计到期日为"
        "下一个交易日，期限腿落在非交易日顺延。来源为央行公开市场业务交易公告的"
        "中标量。"
    )
    if today.empty:
        note += "当日尚无逆回购公告，投放记为 0。"
    return Reading(
        round(net, 2),
        _iso(target),
        DataStatus.OK,
        {
            "injected": round(injected, 2),
            "matured": round(matured, 2),
            "injected_by_tenor": {str(k): float(v) for k, v in injected_by_tenor.items()},
            "matured_detail": matured_detail,
            "maturity_rule": "overnight=next trading day; term=natural days with business-day roll",
        },
        note=note,
    )


def compute_v5_option_pcr(
    df: pd.DataFrame,
    as_of: date | str | None = None,
    pool: tuple[str, ...] = ("510050", "510300", "510500"),
) -> Reading:
    """期权 PCR = 认沽成交量 / 认购成交量（成交口径，单一口径）。

    口径（2026-12-16）：只取沪市 50ETF / 300ETF / 500ETF 三只标的的期权，
    合计认沽成交量 ÷ 合计认购成交量，成交口径而非持仓口径——波动层描述的是
    当日交易结构，成交比持仓更贴近"今天谁在买"。持仓 PCR 只作为 detail 参考，
    不参与主读数，避免同一指标混两个口径。
    """

    if df is None or df.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "empty option stats"})
    frame = df.copy()
    frame["date"] = pd.to_datetime(frame["date"]).dt.normalize()
    frame["underlying"] = frame["underlying"].astype(str)
    cutoff = _as_ts(as_of)
    frame = frame[(frame["date"] <= cutoff) & (frame["underlying"].isin(pool))]
    if frame.empty:
        return Reading(None, None, DataStatus.MISSING, {"reason": "no pooled option rows"})
    target = frame["date"].max()
    today = frame[frame["date"] == target]
    call_vol = float(today["call_vol"].sum())
    put_vol = float(today["put_vol"].sum())
    if call_vol <= 0:
        return Reading(None, None, DataStatus.MISSING, {"reason": "call volume is zero"})

    call_oi = float(today["call_oi"].sum()) if "call_oi" in today else 0.0
    put_oi = float(today["put_oi"].sum()) if "put_oi" in today else 0.0
    pcr_vol = put_vol / call_vol
    pcr_oi = (put_oi / call_oi) if call_oi > 0 else None
    per_underlying = {
        str(row.underlying): round(float(row.put_vol) / float(row.call_vol), 3)
        for row in today.itertuples(index=False)
        if float(row.call_vol) > 0
    }
    missing_pool = [code for code in pool if code not in set(today["underlying"])]
    note = "口径：沪市 50/300/500ETF 期权合计认沽成交量 ÷ 认购成交量（成交口径）；>1 表示认沽成交多于认购。深市合约与科创 50 期权未纳入。"
    if missing_pool:
        note += f" 今日缺标的：{', '.join(missing_pool)}。"
    return Reading(
        round(pcr_vol, 3),
        _iso(target),
        DataStatus.OK,
        {
            "call_vol": round(call_vol, 0),
            "put_vol": round(put_vol, 0),
            "pcr_volume": round(pcr_vol, 3),
            "pcr_open_interest": (round(pcr_oi, 3) if pcr_oi is not None else None),
            "pcr_by_underlying": per_underlying,
            "pool": list(pool),
            "missing_pool": missing_pool,
        },
        note=note,
    )
