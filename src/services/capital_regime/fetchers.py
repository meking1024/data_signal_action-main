# -*- coding: utf-8 -*-
"""Raw data fetchers for the capital regime module.

Each fetcher returns a pandas object or raises. Cache entries are keyed by
name and expire after ``ttl`` seconds; slow sources (HIBOR ~40s, full-market
snapshot ~10s) are cached for the rest of the day where practical.
"""

from __future__ import annotations

import logging
import re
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
HIBOR_EM_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
HIBOR_EM_REPORT = "RPT_IMP_INTRESTRATEN"


def _hibor_direct(limit: int = 30) -> pd.DataFrame:
    """One page of EastMoney's interbank-rate table, newest first (~4s).

    ``ak.rate_interbank`` walks the whole history page by page (113 pages for
    this series), which took 222s when the upstream was slow. E10 only needs
    the latest overnight fixing, so the same endpoint is queried with a small
    page size and a descending sort.
    """

    params = {
        "reportName": HIBOR_EM_REPORT,
        "columns": "REPORT_DATE,IR_RATE",
        "filter": '(MARKET_CODE="005")(CURRENCY_CODE="CNH")(INDICATOR_ID="001")',
        "pageNumber": "1",
        "pageSize": str(max(5, limit)),
        "sortTypes": "-1",
        "sortColumns": "REPORT_DATE",
        "source": "WEB",
        "client": "WEB",
    }
    resp = requests.get(
        HIBOR_EM_URL, params=params, timeout=15, headers={"User-Agent": _PBC_HEADERS["User-Agent"]}
    )
    resp.raise_for_status()
    rows = ((resp.json() or {}).get("result") or {}).get("data") or []
    if not rows:
        raise ValueError("empty HIBOR payload")
    frame = pd.DataFrame(rows)
    frame = frame[["REPORT_DATE", "IR_RATE"]].rename(columns={"REPORT_DATE": "date", "IR_RATE": "hibor_on"})
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame["hibor_on"] = pd.to_numeric(frame["hibor_on"], errors="coerce")
    return frame.dropna(subset=["date", "hibor_on"]).sort_values("date").reset_index(drop=True)


def fetch_hibor_overnight() -> pd.DataFrame:
    """Return DataFrame[date, hibor_on] for overnight CNH HIBOR.

    Reads the latest fixings straight from the EastMoney table (~4s) and only
    falls back to ``ak.rate_interbank`` when that fails; the result is cached
    for the rest of the day.
    """

    def _load() -> pd.DataFrame:
        try:
            direct = _hibor_direct()
            if not direct.empty:
                return direct
        except Exception as exc:  # noqa: BLE001 - akshare fallback below
            logger.warning("direct HIBOR fetch failed: %s", exc)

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
# ---------------------------------------------------------------- E7 NCD
NCD_SYMBOL = "同业存单(AAA)"


def fetch_ncd_1y_yield(lookback_days: int = 21) -> pd.DataFrame:
    """Return DataFrame[date, ncd_1y, term_years] for the AAA 1Y CD yield.

    The ChinaMoney closing-yield curve publishes a 1Y node most trading days
    but occasionally stops at 11M (0.917y). The longest node within 1Y is
    taken, and ``term_years`` records which one so the caller never has to
    guess.
    """

    def _load() -> pd.DataFrame:
        import akshare as ak

        end = date.today()
        # The upstream rejects windows wider than one month (and akshare then
        # trips over the error payload), so the window is clamped.
        span = min(int(lookback_days), 28)
        start = end - pd.Timedelta(days=span)
        raw = ak.bond_china_close_return(
            symbol=NCD_SYMBOL,
            period="1",
            start_date=start.strftime("%Y%m%d"),
            end_date=end.strftime("%Y%m%d"),
        )
        if raw is None or raw.empty:
            raise ValueError("empty negotiable-CD curve")
        df = raw.copy()
        df["期限"] = pd.to_numeric(df["期限"], errors="coerce")
        df["到期收益率"] = pd.to_numeric(df["到期收益率"], errors="coerce")
        df = df.dropna(subset=["期限", "到期收益率"])
        df = df[df["期限"] <= 1.0001]
        if df.empty:
            raise ValueError("no CD node within 1Y")
        df = df.sort_values(["日期", "期限"])
        picked = df.groupby("日期", as_index=False).tail(1)
        out = picked[["日期", "期限", "到期收益率"]].copy()
        out.columns = ["date", "term_years", "ncd_1y"]
        out["date"] = pd.to_datetime(out["date"])
        return out.sort_values("date").reset_index(drop=True)

    return _cached("ncd_1y", 6 * 3600, _load)


# ---------------------------------------------------------------- S6 ETF
SSE_ETF_SCALE_URL = "https://query.sse.com.cn/commonQuery.do"
SSE_ETF_SCALE_SQL = "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L"

# Shanghai-listed broad-base pool. The SZSE endpoint only exposes the latest
# snapshot, so a day-over-day change cannot be built from it; the pool is
# therefore SSE-only and the registry note states that limitation.
BROAD_ETF_POOL: dict[str, str] = {
    "510050": "上证50ETF",
    "510300": "沪深300ETF",
    "510500": "中证500ETF",
    "588000": "科创50ETF",
}

# The SSE query hangs above ~300 rows per page, so the paging window stays small.
_SSE_PAGE_SIZE = 250


def _sse_etf_scale(stat_date: str) -> pd.DataFrame:
    """Return DataFrame[code, name, shares] for one SSE publishing date."""

    params = {
        "isPagination": "true",
        "pageHelp.pageSize": str(_SSE_PAGE_SIZE),
        "pageHelp.pageNo": "1",
        "pageHelp.beginPage": "1",
        "pageHelp.cacheSize": "1",
        "pageHelp.endPage": "1",
        "sqlId": SSE_ETF_SCALE_SQL,
        "STAT_DATE": stat_date,
    }
    headers = {
        "Referer": "https://www.sse.com.cn/",
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)",
    }
    rows: list[dict[str, Any]] = []
    for page in range(1, 9):
        if page > 1:
            time.sleep(0.4)  # the SSE query throttles bursts of page requests
        params.update(
            {
                "pageHelp.pageNo": str(page),
                "pageHelp.beginPage": str(page),
                "pageHelp.endPage": str(page),
            }
        )
        payload = None
        last_exc: Exception | None = None
        # The SSE query endpoint intermittently drops connections; a couple of
        # short retries turn those into a non-event.
        for attempt in range(3):
            try:
                resp = requests.get(SSE_ETF_SCALE_URL, params=params, headers=headers, timeout=10)
                resp.raise_for_status()
                payload = resp.json()
                break
            except Exception as exc:  # noqa: BLE001 - retried below
                last_exc = exc
                time.sleep(1.0 + attempt)
        if payload is None:
            raise last_exc or RuntimeError("sse etf scale request failed")
        data = (payload.get("pageHelp") or {}).get("data") or []
        if not data:
            break
        rows.extend(data)
        total = (payload.get("pageHelp") or {}).get("total")
        if total is not None and len(rows) >= int(total):
            break

    if not rows:
        return pd.DataFrame(columns=["date", "code", "name", "shares"])
    frame = pd.DataFrame(rows)
    frame = frame[frame["SEC_CODE"].astype(str).isin(BROAD_ETF_POOL)]
    if frame.empty:
        return pd.DataFrame(columns=["date", "code", "name", "shares"])
    out = pd.DataFrame(
        {
            "date": pd.to_datetime(frame["STAT_DATE"]),
            "code": frame["SEC_CODE"].astype(str),
            "name": frame["SEC_NAME"],
            # TOT_VOL is published in 10k shares; the ratio is unaffected.
            "shares": pd.to_numeric(frame["TOT_VOL"], errors="coerce"),
        }
    )
    return out.dropna(subset=["shares"]).reset_index(drop=True)


def fetch_broad_etf_shares(lookback_days: int = 10) -> pd.DataFrame:
    """Return DataFrame[date, code, name, shares] for the last two SSE dates.

    SSE publishes ETF shares with a one-day lag, so "latest" means the most
    recent date that actually has data, and the runner walks back over
    weekends/holidays to find a second date for the comparison.
    """

    def _load() -> pd.DataFrame:
        frames: list[pd.DataFrame] = []
        day = date.today()
        deadline = time.time() + 40.0  # stays inside the per-source budget
        for _ in range(lookback_days):
            if time.time() > deadline:
                logger.warning("etf share walk-back hit its time budget")
                break
            if day.weekday() >= 5:  # exchange publishes weekdays only
                day -= pd.Timedelta(days=1)
                continue
            try:
                frame = _sse_etf_scale(day.strftime("%Y-%m-%d"))
            except Exception as exc:  # noqa: BLE001 - a gap day is not fatal
                logger.warning("sse etf scale %s failed: %s", day, exc)
                frame = None
            if frame is not None and not frame.empty:
                frames.append(frame)
            if len(frames) >= 2:
                break
            day -= pd.Timedelta(days=1)
        if not frames:
            raise ValueError("no SSE ETF share snapshot available")
        out = pd.concat(frames, ignore_index=True)
        return out.drop_duplicates(subset=["date", "code"]).reset_index(drop=True)

    return _cached("broad_etf_shares", 6 * 3600, _load)


# ---------------------------------------------------------------- S4 SIF
# 汇金/证金的季度持仓：没有全市场批量接口（东财「股东持股分析」按报告期分页，
# 135 页、每页 20 秒且经常断流），所以只对固定样本篮子取个股十大股东。
SOVEREIGN_BASKET: dict[str, str] = {
    "sh601398": "工商银行",
    "sh601939": "建设银行",
    "sh601288": "农业银行",
    "sh601988": "中国银行",
}
SOVEREIGN_HOLDERS = ("汇金", "证券金融")


def _quarter_ends(today: date, count: int = 4) -> list[str]:
    """Return the most recent quarter-end report periods as YYYYMMDD."""

    ends: list[str] = []
    year, quarter = today.year, (today.month - 1) // 3 + 1
    while len(ends) < count:
        month = quarter * 3
        day = 31 if month in (3, 12) else 30
        end = date(year, month, day)
        if end < today:
            ends.append(end.strftime("%Y%m%d"))
        quarter -= 1
        if quarter == 0:
            quarter, year = 4, year - 1
    return ends


def fetch_sovereign_fund_holdings(periods: int = 2) -> pd.DataFrame:
    """Return DataFrame[period, code, name, hj_shares, zj_shares] for the basket.

    ``hj_shares`` is 中央汇金投资 + 中央汇金资管, ``zj_shares`` is 中国证券金融.
    Data is quarterly and published with roughly a one-quarter lag, so the
    loader walks back from today until it finds two periods with data.
    """

    def _load() -> pd.DataFrame:
        import akshare as ak

        rows: list[dict[str, Any]] = []
        filled: list[str] = []
        for period in _quarter_ends(date.today(), count=4):
            period_rows: list[dict[str, Any]] = []
            for symbol, name in SOVEREIGN_BASKET.items():
                try:
                    raw = ak.stock_gdfx_top_10_em(symbol=symbol, date=period)
                except Exception as exc:  # noqa: BLE001 - a period gap is expected
                    logger.warning("top10 %s %s failed: %s", symbol, period, exc)
                    continue
                if raw is None or raw.empty:
                    continue
                holders = raw[raw["股东名称"].astype(str).str.contains("|".join(SOVEREIGN_HOLDERS), na=False)]
                hj = holders[holders["股东名称"].astype(str).str.contains("汇金", na=False)]
                zj = holders[holders["股东名称"].astype(str).str.contains("证券金融", na=False)]
                period_rows.append(
                    {
                        "period": period,
                        "code": symbol[2:],
                        "name": name,
                        "hj_shares": float(pd.to_numeric(hj["持股数"], errors="coerce").fillna(0).sum()),
                        "zj_shares": float(pd.to_numeric(zj["持股数"], errors="coerce").fillna(0).sum()),
                    }
                )
            if len(period_rows) == len(SOVEREIGN_BASKET):
                rows.extend(period_rows)
                filled.append(period)
            if len(filled) >= periods:
                break
        if not rows:
            raise ValueError("no sovereign-fund holding period available")
        return pd.DataFrame(rows)

    return _cached("sovereign_holdings", 12 * 3600, _load)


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


# ---------------------------------------------------------------- S2 / S3
def fetch_market_pe_monthly() -> pd.DataFrame:
    """Return DataFrame[date, middle_pe] for the whole A-share market.

    ``ak.stock_a_ttm_lyr`` is a monthly series (from 2005) of the A-share
    trailing PE, exposing both median and equal-weight average. Per the
    2026-12-13 decision we use the **median** PE.
    """

    def _load() -> pd.DataFrame:
        import akshare as ak

        raw = ak.stock_a_ttm_lyr()
        out = raw[["date", "middlePETTM"]].copy()
        out.columns = ["date", "middle_pe"]
        out["date"] = pd.to_datetime(out["date"])
        out["middle_pe"] = pd.to_numeric(out["middle_pe"], errors="coerce")
        out = out.dropna(subset=["middle_pe"]).sort_values("date").reset_index(drop=True)
        return out

    return _cached("market_pe_monthly", 12 * 3600, _load)


# ---------------------------------------------------------------- S5
def _parse_if_contract(contract: str) -> tuple[int, int] | None:
    """``IF2612`` → ``(2026, 12)``；无法解析返回 None。"""

    text = (contract or "").strip().upper()
    if not text.startswith("IF"):
        return None
    digits = text[2:]
    if len(digits) != 4 or not digits.isdigit():
        return None
    year = 2000 + int(digits[:2])
    month = int(digits[2:])
    if not 1 <= month <= 12:
        return None
    return year, month


def fetch_if_main_daily() -> pd.DataFrame:
    """Return DataFrame[date, close] for the IF main contract.

    ``df.attrs`` 携带合约身份，供指标层算真实到期日：
    - ``contract``：具体主力合约（如 ``IF2612``）或回退时的 ``IF0``
    - ``expiry``：该合约到期日（第三个周五）；回退连续合约时为空
    - ``approx``：是否只能拿连续序列（True 表示到期日为按行情月推算的近似）

    首选 ``match_main_contract`` 得到具体合约（连续序列可能在交割日前就切月，
    用行情月推算到期日会在换月附近算错），取不到才退回 ``IF0`` 连续。
    """

    def _to_frame(raw: pd.DataFrame, date_col: str, close_col: str) -> pd.DataFrame:
        out = raw[[date_col, close_col]].copy()
        out.columns = ["date", "close"]
        out["date"] = pd.to_datetime(out["date"])
        out["close"] = pd.to_numeric(out["close"], errors="coerce")
        return out.dropna(subset=["close"]).sort_values("date").reset_index(drop=True)

    def _load() -> pd.DataFrame:
        import akshare as ak

        contract = None
        try:
            listing = str(ak.match_main_contract(symbol="cffex") or "")
            for item in listing.split(","):
                candidate = item.strip().upper()
                if _parse_if_contract(candidate):
                    contract = candidate
                    break
        except Exception as exc:  # noqa: BLE001 - 拿不到就走连续兜底
            logger.warning("match_main_contract failed: %s", exc)

        if contract:
            try:
                out = _to_frame(ak.futures_zh_daily_sina(symbol=contract), "date", "close")
                ym = _parse_if_contract(contract)
                out.attrs["contract"] = contract
                out.attrs["approx"] = False
                out.attrs["expiry"] = (
                    _contract_expiry(ym[0], ym[1]).strftime("%Y-%m-%d") if ym else None
                )
                return out
            except Exception as exc:  # noqa: BLE001 - 具体合约失败退回连续
                logger.warning("futures_zh_daily_sina(%s) failed: %s", contract, exc)

        out = _to_frame(ak.futures_main_sina(symbol="IF0"), "日期", "收盘价")
        out.attrs["contract"] = "IF0"
        out.attrs["approx"] = True
        out.attrs["expiry"] = None
        return out

    return _cached("if_main_daily", 3600, _load)


def _contract_expiry(year: int, month: int) -> pd.Timestamp:
    """中金所股指期货交割日：合约月第三个周五。"""

    first = pd.Timestamp(year=year, month=month, day=1)
    offset = (4 - first.weekday()) % 7  # 周五 weekday == 4
    return first + pd.Timedelta(days=offset + 14)


def fetch_hs300_daily() -> pd.DataFrame:
    """Return DataFrame[date, close] for the CSI 300 index (spot)."""

    def _load() -> pd.DataFrame:
        import akshare as ak

        raw = ak.stock_zh_index_daily(symbol="sh000300")
        out = raw[["date", "close"]].copy()
        out["date"] = pd.to_datetime(out["date"])
        out["close"] = pd.to_numeric(out["close"], errors="coerce")
        out = out.dropna(subset=["close"]).sort_values("date").reset_index(drop=True)
        return out

    return _cached("hs300_daily", 3600, _load)


# ---------------------------------------------------------------- V4
def fetch_cn_index_amount_daily() -> pd.DataFrame:
    """Return DataFrame[date, amount] for the Shanghai Composite.

    Tencent's daily endpoint is the only free source that still returns a
    turnover amount column (Eastmoney's delayed endpoint answers 502 as of
    2026-12-13). Unit is left as returned by the source; only ratios are used.
    """

    def _load() -> pd.DataFrame:
        import akshare as ak

        raw = ak.stock_zh_index_daily_tx(symbol="sh000001")
        out = raw[["date", "amount"]].copy()
        out["date"] = pd.to_datetime(out["date"])
        out["amount"] = pd.to_numeric(out["amount"], errors="coerce")
        out = out.dropna(subset=["amount"]).sort_values("date").reset_index(drop=True)
        return out

    return _cached("cn_index_amount_daily", 3600, _load)


# ---------------------------------------------------------------- E8 OMO
PBC_OMO_LIST_URL = (
    "http://www.pbc.gov.cn/zhengcehuobisi/125207/125213/125431/125475/index.html"
)
PBC_BASE = "http://www.pbc.gov.cn"
_PBC_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    )
}
# 公告里出现的期限写法：隔夜 / 7天 / 14天 / 28天 ...
_OMO_TENOR_RE = r"(隔夜|\d+天)"
_OMO_TABLE_RE = re.compile(
    _OMO_TENOR_RE + r"([\d.]+)%([\d.]+)亿元([\d.]+)亿元"
)
_OMO_SENTENCE_RE = re.compile(r"开展了([\d.]+)亿元" + _OMO_TENOR_RE + r"逆回购操作")


def _pbc_get(url: str, timeout: float = 10.0) -> str:
    """Follow the PBC 302 and decode as UTF-8 with a GB18030 fallback."""

    last: Exception | None = None
    for attempt in range(3):
        try:
            resp = requests.get(url, headers=_PBC_HEADERS, timeout=timeout, allow_redirects=True)
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding or "utf-8"
            return resp.text
        except Exception as exc:  # noqa: BLE001 - retried below
            last = exc
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"PBC request failed: {url}: {last}")


def parse_omo_announcement(html: str) -> dict[str, Any]:
    """Parse one 公开市场业务交易公告 into {date, operations:[{tenor, amount}]}.

    Only 逆回购 legs are returned (MLF / 买断式 / 国库现金定存 live in other
    columns and never appear on this announcement), and 中标量 is used rather
    than 投标量 because only the awarded amount actually enters the banking
    system.
    """

    meta = re.search(r'name="Description" content="([^"]*)"', html)
    body = meta.group(1) if meta else html
    pub = re.search(r'name="PubDate" content="(\d{4}-\d{2}-\d{2})"', html)
    if not pub:
        raise ValueError("announcement date missing")
    title = re.search(r'name="ArticleTitle" content="([^"]*)"', html)

    operations: list[dict[str, Any]] = []
    for tenor, _rate, _bid, awarded in _OMO_TABLE_RE.findall(body):
        operations.append({"tenor": tenor, "amount": float(awarded)})
    if not operations:  # fall back to the sentence when the table is absent
        for amount, tenor in _OMO_SENTENCE_RE.findall(body):
            operations.append({"tenor": tenor, "amount": float(amount)})
    return {
        "date": pub.group(1),
        "title": (title.group(1) if title else "").strip(),
        "operations": operations,
    }


def fetch_omo_operations(pages: int = 1) -> pd.DataFrame:
    """Return DataFrame[date, tenor, amount] parsed from recent PBC announcements.

    One list page holds 20 announcements (~4 weeks), which is enough to know
    what matures in the coming days even around holidays.
    """

    def _load() -> pd.DataFrame:
        rows: list[dict[str, Any]] = []
        listing = _pbc_get(PBC_OMO_LIST_URL)
        links = re.findall(
            r'<a href="(/zhengcehuobisi/125207/125213/125431/125475/\d+/index\.html)"[^>]*'
            r'title="公开市场业务交易公告[^"]*"[^>]*>',
            listing,
        )
        if not links:
            raise ValueError("no OMO announcement links on the list page")
        for href in links[: max(1, pages) * 20]:
            try:
                parsed = parse_omo_announcement(_pbc_get(PBC_BASE + href))
            except Exception as exc:  # noqa: BLE001 - one bad page must not kill the series
                logger.warning("skip OMO announcement %s: %s", href, exc)
                continue
            for op in parsed["operations"]:
                rows.append({"date": parsed["date"], **op})
        if not rows:
            raise ValueError("no OMO operation rows parsed")
        df = pd.DataFrame(rows)
        df["date"] = pd.to_datetime(df["date"])
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce")
        return df.dropna(subset=["amount"]).sort_values("date").reset_index(drop=True)

    return _cached("pbc_omo", 3600, _load)


def omo_tenor_days(tenor: str) -> int:
    """Natural-day tenor: 隔夜 counts as 1 day, 7天 as 7."""

    if tenor.startswith("隔夜"):
        return 1
    digits = re.sub(r"[^\d]", "", tenor)
    if not digits:
        raise ValueError(f"unknown OMO tenor: {tenor}")
    return int(digits)


# ---------------------------------------------------------------- V5 PCR
# 上交所期权每日统计（每只标的当日的认购/认沽成交量与未平仓合约数），
# 一次请求约 0.5 秒，覆盖 510050 / 510300 / 510500 / 588xxx 全部沪市期权标的。
SSE_OPTION_PCR_POOL = ("510050", "510300", "510500")


def fetch_option_daily_stats(days_back: int = 5) -> pd.DataFrame:
    """Return DataFrame[date, underlying, call_vol, put_vol, call_oi, put_oi].

    上交所按交易日发布，当天盘后才更新。取不到当日就连续回退到前几个交易日
    （``days_back`` 上限 5），保证非交易日或早间刷新时也能给出最近一份读数。
    """

    def _load() -> pd.DataFrame:
        import akshare as ak

        from src.core.trading_calendar import get_effective_trading_date

        frames: list[pd.DataFrame] = []
        cursor = date.today()
        tried = 0
        while tried < max(1, days_back):
            tried += 1
            stamp = cursor.strftime("%Y%m%d")
            try:
                raw = ak.option_daily_stats_sse(date=stamp)
            except Exception as exc:  # noqa: BLE001 - try the previous session
                logger.warning("option daily stats %s failed: %s", stamp, exc)
                raw = None
            if raw is not None and not raw.empty:
                frames.append(raw)
                break
            try:
                prev = get_effective_trading_date("cn", cursor)
            except Exception:  # noqa: BLE001
                prev = None
            cursor = (prev or (cursor - pd.Timedelta(days=1)))
            if isinstance(cursor, date) and not isinstance(cursor, pd.Timestamp):
                cursor = pd.Timestamp(cursor).date()
        if not frames:
            raise ValueError("no SSE option daily stats available")

        raw = frames[0]
        need = {"合约标的代码", "认购成交量", "认沽成交量", "未平仓认购合约数", "未平仓认沽合约数", "交易日"}
        missing = need - set(raw.columns)
        if missing:
            raise ValueError(f"unexpected option stats columns, missing: {sorted(missing)}")
        out = raw.copy()
        out = out.rename(
            columns={
                "合约标的代码": "underlying",
                "认购成交量": "call_vol",
                "认沽成交量": "put_vol",
                "未平仓认购合约数": "call_oi",
                "未平仓认沽合约数": "put_oi",
                "交易日": "date",
            }
        )
        out = out[["date", "underlying", "call_vol", "put_vol", "call_oi", "put_oi"]]
        out["underlying"] = out["underlying"].astype(str).str.strip()
        out["date"] = pd.to_datetime(out["date"]).dt.normalize()
        for col in ("call_vol", "put_vol", "call_oi", "put_oi"):
            out[col] = pd.to_numeric(out[col], errors="coerce")
        return out.dropna(subset=["call_vol", "put_vol"]).reset_index(drop=True)

    return _cached("option_daily_stats", 3600, _load)
