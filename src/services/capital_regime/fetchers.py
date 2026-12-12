# -*- coding: utf-8 -*-
"""Raw data fetchers for the capital regime module.

Each fetcher returns a pandas object or raises. Cache entries are keyed by
name and expire after ``ttl`` seconds; slow sources (HIBOR ~40s, full-market
snapshot ~10s) are cached for the rest of the day where practical.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable

import pandas as pd
import requests

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_CACHE: dict[str, tuple[float, Any]] = {}

SINA_REFERER = "https://finance.sina.com.cn"
SINA_CNH_URL = "https://hq.sinajs.cn/list=fx_susdcnh"


@dataclass
class CacheEntry:
    value: Any
    expires_at: float


def _cache_get(key: str) -> Any | None:
    with _LOCK:
        entry = _CACHE.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at < time.time():
            _CACHE.pop(key, None)
            return None
        return value


def _cache_put(key: str, value: Any, ttl: float) -> None:
    with _LOCK:
        _CACHE[key] = (time.time() + ttl, value)


def clear_cache() -> None:
    """Drop every cached payload (used by tests)."""
    with _LOCK:
        _CACHE.clear()


def _cached(key: str, ttl: float, producer: Callable[[], Any]) -> Any:
    hit = _cache_get(key)
    if hit is not None:
        return hit
    value = producer()
    _cache_put(key, value, ttl)
    return value


# ---------------------------------------------------------------- index PE
def fetch_hs300_pe() -> pd.DataFrame:
    """Return DataFrame[date, pe_ttm] for CSI 300.

    The upstream only exposes roughly one year of daily history, so the
    available window is returned as-is and reported to callers.
    """

    def _load() -> pd.DataFrame:
        import akshare as ak

        raw = ak.stock_index_pe_lg(symbol="沪深300")
        col = "滚动市盈率"
        if col not in raw.columns:
            raise ValueError(f"unexpected columns from stock_index_pe_lg: {list(raw.columns)}")
        out = raw[["日期", col]].copy()
        out.columns = ["date", "pe_ttm"]
        out["date"] = pd.to_datetime(out["date"])
        out = out.dropna(subset=["pe_ttm"]).sort_values("date").reset_index(drop=True)
        return out

    return _cached("hs300_pe", 6 * 3600, _load)


# ---------------------------------------------------------------- bond rates
def fetch_bond_rates(lookback_days: int = 400) -> pd.DataFrame:
    """Return DataFrame[date, cn_10y, us_10y] from ak.bond_zh_us_rate."""

    def _load() -> pd.DataFrame:
        import akshare as ak

        start = (date.today() - pd.Timedelta(days=lookback_days)).strftime("%Y%m%d")
        raw = ak.bond_zh_us_rate(start_date=start)
        out = raw[["日期", "中国国债收益率10年", "美国国债收益率10年"]].copy()
        out.columns = ["date", "cn_10y", "us_10y"]
        out["date"] = pd.to_datetime(out["date"])
        out = out.sort_values("date").reset_index(drop=True)
        return out

    return _cached("bond_rates", 3 * 3600, _load)


# ---------------------------------------------------------------- DR007
def fetch_dr007(lookback_days: int = 30) -> pd.DataFrame:
    """Return DataFrame[date, dr007] using the FDR007 column.

    FDR007 is the depository-institution 7-day repo rate; FR007 is the general
    interbank fixing and must not be substituted.

    ``repo_rate_hist`` accepts at most a one-month window, so the request is
    always bounded by ``lookback_days`` (default 30).
    """

    def _load() -> pd.DataFrame:
        import akshare as ak

        end = date.today()
        start = end - pd.Timedelta(days=lookback_days)
        raw = ak.repo_rate_hist(
            start_date=start.strftime("%Y%m%d"),
            end_date=end.strftime("%Y%m%d"),
        )
        if "FDR007" not in raw.columns:
            raise ValueError(f"FDR007 missing from repo_rate_hist: {list(raw.columns)}")
        out = raw[["date", "FDR007"]].copy()
        out.columns = ["date", "dr007"]
        out["date"] = pd.to_datetime(out["date"])
        out = out.dropna(subset=["dr007"]).sort_values("date").reset_index(drop=True)
        return out

    return _cached("dr007", 3 * 3600, _load)


# ---------------------------------------------------------------- CNH spot
@dataclass
class SpotQuote:
    value: float
    quote_time: str | None
    raw: str


def parse_sina_quote(body: str) -> SpotQuote:
    """Parse the CSV body of a Sina `fx_susdcnh` quote.

    Field layout as observed in the live response (2026-12, 18 fields):
    ``0=time 1..3=bid/ask/mid 4=? 5..7=low/high/... 8=last 9=name
    10..12=change 13=? 14..15=range 16=? 17=date``. The date sits at the end,
    not next to the time, so both indices are pinned here and covered by a
    test with a captured sample.
    """

    parts = body.split(",")
    if len(parts) < 9:
        raise ValueError(f"sina cnh payload too short: {body[:80]}")
    value = float(parts[8])
    quote_time = parts[0].strip() or None
    quote_date = parts[17].strip() if len(parts) > 17 else None
    stamp = f"{quote_date} {quote_time}" if quote_date and quote_time else quote_time
    return SpotQuote(value=value, quote_time=stamp or None, raw=body)


def fetch_cnh_spot() -> SpotQuote:
    """Fetch USDCNH from Sina. Requires a Referer header and GBK decoding."""

    def _load() -> SpotQuote:
        resp = requests.get(
            SINA_CNH_URL,
            headers={"Referer": SINA_REFERER, "User-Agent": "Mozilla/5.0"},
            timeout=15,
        )
        resp.raise_for_status()
        text = resp.content.decode("gbk", errors="replace")
        if '="' not in text:
            raise ValueError(f"unexpected sina payload: {text[:80]}")
        body = text.split('="', 1)[1].rsplit('"', 1)[0]
        return parse_sina_quote(body)

    return _cached("cnh_spot", 300, _load)


# ---------------------------------------------------------------- HIBOR
def fetch_hibor_overnight() -> pd.DataFrame:
    """Return DataFrame[date, hibor_on] for overnight CNH HIBOR.

    The upstream call takes roughly 40 seconds, so the result is cached for
    the rest of the day.
    """

    def _load() -> pd.DataFrame:
        import akshare as ak

        last_exc: Exception | None = None
        raw = None
        for attempt in range(2):
            try:
                raw = ak.rate_interbank(
                    market="香港银行同业拆借市场",
                    symbol="Hibor人民币",
                    indicator="隔夜",
                )
                break
            except Exception as exc:  # noqa: BLE001 - retried below
                last_exc = exc
                logger.warning("hibor attempt %d failed: %s", attempt + 1, exc)
                time.sleep(2 * (attempt + 1))
        if raw is None:
            raise last_exc or RuntimeError("hibor fetch failed")
        cols = {c: c for c in raw.columns}
        date_col = next(
            (c for c in raw.columns if any(k in str(c) for k in ("日期", "报告", "date"))),
            None,
        )
        rate_col = next((c for c in raw.columns if "利率" in str(c) or "定价" in str(c)), None)
        if date_col is None or rate_col is None:
            raise ValueError(f"unexpected hibor columns: {list(cols)}")
        out = raw[[date_col, rate_col]].copy()
        out.columns = ["date", "hibor_on"]
        out["date"] = pd.to_datetime(out["date"])
        out["hibor_on"] = pd.to_numeric(out["hibor_on"], errors="coerce")
        out = out.dropna(subset=["hibor_on"]).sort_values("date").reset_index(drop=True)
        return out

    return _cached("hibor_on", 12 * 3600, _load)


# ---------------------------------------------------------------- snapshot
def fetch_market_snapshot() -> pd.DataFrame:
    """Full A-share snapshot via the screening module (sina source).

    Attempts sina first, then akshare_em. Raises if every source fails.
    """

    def _load() -> pd.DataFrame:
        from src.services.screening.snapshot import fetch_cn_snapshot

        errors: list[str] = []
        for source in ("sina", "akshare_em"):
            try:
                df = fetch_cn_snapshot(source=source)
                if df is not None and not df.empty:
                    df = df.copy()
                    df.attrs["snapshot_source"] = source
                    return df
                errors.append(f"{source}: empty")
            except Exception as exc:  # noqa: BLE001 - try the next source
                errors.append(f"{source}: {exc}")
        raise RuntimeError("all snapshot sources failed: " + "; ".join(errors))

    return _cached("cn_snapshot", 600, _load)


# ---------------------------------------------------------------- GDP
def fetch_gdp_quarterly() -> pd.DataFrame:
    """Return DataFrame[quarter, gdp_abs] ascending by quarter.

    ``macro_china_gdp`` returns newest-first cumulative quarters; we keep the
    raw rows and let the caller sum the latest four quarters.
    """

    def _load() -> pd.DataFrame:
        import akshare as ak

        raw = ak.macro_china_gdp()
        out = raw[["季度", "国内生产总值-绝对值"]].copy()
        out.columns = ["quarter", "gdp_abs"]
        out["gdp_abs"] = pd.to_numeric(out["gdp_abs"], errors="coerce")
        out = out.dropna(subset=["gdp_abs"]).reset_index(drop=True)
        return out

    return _cached("gdp_quarterly", 24 * 3600, _load)


# ---------------------------------------------------------------- HSI
def fetch_hsi_daily() -> pd.DataFrame:
    """Return DataFrame[date, close] for the Hang Seng Index."""

    def _load() -> pd.DataFrame:
        import akshare as ak

        raw = ak.stock_hk_index_daily_sina(symbol="HSI")
        out = raw[["date", "close"]].copy()
        out["date"] = pd.to_datetime(out["date"])
        out["close"] = pd.to_numeric(out["close"], errors="coerce")
        out = out.dropna(subset=["close"]).sort_values("date").reset_index(drop=True)
        return out

    return _cached("hsi_daily", 6 * 3600, _load)
