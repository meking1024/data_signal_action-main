# -*- coding: utf-8 -*-
"""Orchestration for the capital regime observation snapshot.

The service fetches each upstream source at most once per request, computes
whatever metrics have a handler, and returns a full 22-metric payload with
gaps kept visible.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from typing import Any, Callable

import pandas as pd

from src.services.capital_regime import fetchers
from src.services.capital_regime.metrics import (
    Reading,
    compute_bond_yield,
    compute_breadth_block,
    compute_dr007,
    compute_e10_hibor,
    compute_e1_pe_percentile,
    compute_e4_spread,
    compute_e6_gap,
    compute_e7_ncd,
    compute_e8_omo,
    compute_v5_option_pcr,
    compute_e9_cnh,
    compute_s1_cap_gdp,
    compute_s2_market_pe_percentile,
    compute_s3_erp,
    compute_s4_sovereign_holdings,
    compute_s5_if_basis,
    compute_s6_etf_share_change,
    compute_s7_hsi,
    compute_v4_turnover_ratio,
)
from src.services.capital_regime.models import (
    DataStatus,
    ImplementationStatus,
    Layer,
    LayerSummary,
    MetricResult,
    RegimeSnapshot,
)
from src.services.capital_regime.registry import (
    LAYER_ORDER,
    METRIC_SPECS,
    MetricSpec,
    spec_by_id_or_none,
)

logger = logging.getLogger(__name__)

DISCLAIMER = (
    "本接口仅记录宏观资金环境读数，不输出评分、档位或配置动作，"
    "不构成任何投资建议。"
)


def _mk(
    spec: MetricSpec,
    reading: Reading,
    *,
    implementation: ImplementationStatus | None = None,
) -> MetricResult:
    impl = implementation or spec.design_status
    return MetricResult(
        id=spec.id,
        name=spec.name,
        layer=spec.layer,
        value=reading.value,
        unit=spec.unit,
        data_status=reading.status,
        implementation_status=impl,
        as_of=reading.as_of,
        source=spec.source,
        evidence=spec.evidence,
        is_derived=spec.is_derived,
        source_family=spec.source_family,
        formula=spec.formula,
        detail=reading.detail,
        note=reading.note if reading.note is not None else spec.note,
    )


def _gap(spec: MetricSpec, reason: str) -> MetricResult:
    """Metric without a working path: keep it visible, never hide it."""

    return MetricResult(
        id=spec.id,
        name=spec.name,
        layer=spec.layer,
        value=None,
        unit=spec.unit,
        data_status=DataStatus.MISSING,
        implementation_status=spec.design_status,
        as_of=None,
        source=spec.source,
        evidence=spec.evidence,
        is_derived=spec.is_derived,
        source_family=spec.source_family,
        formula=spec.formula,
        detail={"reason": reason},
        note=spec.note,
    )


def _failed(spec: MetricSpec, exc: Exception) -> MetricResult:
    """Upstream failure: keep the metric's registered engineering status.

    A source blowing up says nothing about whether the metric was ever
    implemented, so `implementation_status` must come from the registry
    instead of being forced to `implemented`. Otherwise a pending/absent
    metric that shares a failed source would pollute the status counts and
    the `coverage_effective` denominator.
    """

    return MetricResult(
        id=spec.id,
        name=spec.name,
        layer=spec.layer,
        value=None,
        unit=spec.unit,
        data_status=DataStatus.FAILED,
        implementation_status=spec.design_status,
        as_of=None,
        source=spec.source,
        evidence=spec.evidence,
        is_derived=spec.is_derived,
        source_family=spec.source_family,
        formula=spec.formula,
        detail={"error": f"{type(exc).__name__}: {exc}"},
        note=spec.note,
    )


def load_persisted_snapshot(*, as_of: str | None = None) -> dict[str, Any] | None:
    """读取本地库里的快照。

    页面默认走这条路：打开页面只读缓存，不碰上游。库为空时返回 None，
    由端点决定是否现场生成一次。
    """

    try:
        from src.repositories.capital_regime_repo import CapitalRegimeRepository

        return CapitalRegimeRepository().load(as_of=as_of)
    except Exception as exc:  # noqa: BLE001 - 读缓存失败退化为实时取数
        logger.warning("load capital regime snapshot failed: %s", exc)
        return None


def persist_snapshot(snapshot: RegimeSnapshot) -> None:
    """把快照按 as_of 日期写进本地库，同一天重复刷新只覆盖当日行。

    落库失败只记日志，不影响本次返回——缓存是优化，不是正确性前提。
    """

    import os

    if os.getenv("CAPITAL_REGIME_PERSIST_SNAPSHOT", "1").strip().lower() in {"0", "false", "no", "off"}:
        return

    try:
        from src.repositories.capital_regime_repo import CapitalRegimeRepository

        CapitalRegimeRepository().save(
            payload=snapshot.to_dict(),
            generated_at=snapshot.generated_at,
            as_of=snapshot.as_of,
        )
    except Exception as exc:  # noqa: BLE001 - 落库失败不影响读数
        logger.warning("persist capital regime snapshot failed: %s", exc)


def _persist_cnh_snapshot(quote: Any) -> None:
    """把 USDCNH 即期读数按日落库，供后续做历史序列（D9）。

    新浪只给实时快照，没有历史接口；每天读一次就存一条，是最稳的积累方式。
    任何失败都只记日志，绝不影响指标读数本身。
    """

    import os
    from datetime import date as _date, datetime as _dt

    if os.getenv("CAPITAL_REGIME_PERSIST_FX", "1").strip().lower() in {"0", "false", "no", "off"}:
        return

    value = getattr(quote, "value", None)
    if not value or value <= 0:
        return

    rate_date = None
    stamp = getattr(quote, "quote_time", None)
    if isinstance(stamp, str) and len(stamp) >= 10:
        try:
            rate_date = _date.fromisoformat(stamp[:10])
        except ValueError:
            rate_date = None
    if rate_date is None:
        rate_date = _dt.now().date()

    try:
        from src.repositories.portfolio_repo import PortfolioRepository

        PortfolioRepository().save_fx_rate(
            from_currency="USD",
            to_currency="CNH",
            rate_date=rate_date,
            rate=float(value),
            source="sina_cnh",
            is_stale=False,
        )
    except Exception as exc:  # noqa: BLE001 - 落库失败不影响读数
        logger.warning("persist USDCNH snapshot failed: %s", exc)


# Which upstream sources each metric needs.
SOURCE_BY_METRIC: dict[str, tuple[str, ...]] = {
    "E1": ("hs300_pe",),
    "E2": ("bond",),
    "E3": ("bond",),
    "E4": ("bond",),
    "E5": ("dr007",),
    "E6": ("dr007",),
    "E7": ("ncd",),
    "E8": ("omo",),
    "E9": ("cnh",),
    "E10": ("hibor",),
    "S1": ("snapshot", "gdp"),
    "S2": ("market_pe",),
    "S3": ("market_pe", "bond"),
    "S4": ("sovereign",),
    "S5": ("if_main", "hs300"),
    "S6": ("etf_shares",),
    "S7": ("hsi",),
    "V1": ("snapshot",),
    "V2": ("snapshot",),
    "V3": ("snapshot",),
    "V4": ("index_amount",),
    "V5": ("option_pcr",),
}


# Per-source wall clock budget. The CNH HIBOR upstream pages through its
# history and can degrade to tens of seconds per page; a slow source must
# never hold the whole snapshot hostage.
SOURCE_TIMEOUT_SECONDS: dict[str, float] = {
    "hibor": 75.0,
    "snapshot": 60.0,
    "bond": 45.0,
    "hsi": 45.0,
    "hs300_pe": 45.0,
    "dr007": 45.0,
    "gdp": 45.0,
    "cnh": 20.0,
    "market_pe": 45.0,
    "if_main": 45.0,
    "hs300": 45.0,
    "index_amount": 45.0,
    "option_pcr": 30.0,
    "ncd": 45.0,
    "omo": 60.0,
    "etf_shares": 110.0,
    "sovereign": 90.0,
}
_DEFAULT_SOURCE_TIMEOUT = 45.0


class CapitalRegimeService:
    """Builds the observation snapshot for one date."""

    def __init__(self, *, as_of: str | date | None = None) -> None:
        self._as_of = as_of

    # -------------------------------------------------------------- sources
    def _load_sources(self, needed: set[str] | None = None) -> dict[str, Any]:
        """Fetch the required upstream sources once; failures are captured."""

        jobs: dict[str, Callable[[], Any]] = {
            "hs300_pe": fetchers.fetch_hs300_pe,
            "bond": fetchers.fetch_bond_rates,
            "dr007": fetchers.fetch_dr007,
            "ncd": fetchers.fetch_ncd_1y_yield,
            "omo": fetchers.fetch_omo_operations,
            "cnh": fetchers.fetch_cnh_spot,
            "hibor": fetchers.fetch_hibor_overnight,
            "snapshot": fetchers.fetch_market_snapshot,
            "gdp": fetchers.fetch_gdp_quarterly,
            "hsi": fetchers.fetch_hsi_daily,
            "market_pe": fetchers.fetch_market_pe_monthly,
            "if_main": fetchers.fetch_if_main_daily,
            "hs300": fetchers.fetch_hs300_daily,
            "index_amount": fetchers.fetch_cn_index_amount_daily,
            "option_pcr": fetchers.fetch_option_daily_stats,
            "etf_shares": fetchers.fetch_broad_etf_shares,
            "sovereign": fetchers.fetch_sovereign_fund_holdings,
        }
        if needed is not None:
            jobs = {name: fn for name, fn in jobs.items() if name in needed}

        results: dict[str, Any] = {}
        pool = ThreadPoolExecutor(max_workers=len(jobs))
        try:
            futures = {name: pool.submit(fn) for name, fn in jobs.items()}
            for name, fut in futures.items():
                budget = SOURCE_TIMEOUT_SECONDS.get(name, _DEFAULT_SOURCE_TIMEOUT)
                try:
                    results[name] = fut.result(timeout=budget)
                except Exception as exc:  # noqa: BLE001 - recorded per source
                    logger.warning("capital-regime source %s failed: %s", name, exc)
                    results[name] = exc
        finally:
            # Do not wait for a timed-out upstream to drain; the worker may keep
            # running but must not extend the request latency.
            pool.shutdown(wait=False)
        return results

    # -------------------------------------------------------------- builders
    def _build(self, sources: dict[str, Any]) -> dict[str, MetricResult]:
        out: dict[str, MetricResult] = {}

        # E1
        spec = spec_by_id_or_none("E1")
        if spec:
            src = sources.get("hs300_pe")
            out["E1"] = (
                _mk(spec, compute_e1_pe_percentile(src, self._as_of))
                if not isinstance(src, Exception) and src is not None
                else _failed(spec, src) if isinstance(src, Exception)
                else _gap(spec, "hs300 pe series unavailable")
            )

        # E2 / E3
        bond = sources.get("bond")
        for mid, col in (("E2", "cn_10y"), ("E3", "us_10y")):
            spec = spec_by_id_or_none(mid)
            if not spec:
                continue
            if isinstance(bond, Exception):
                out[mid] = _failed(spec, bond)
            elif bond is None:
                out[mid] = _gap(spec, "bond series unavailable")
            else:
                out[mid] = _mk(spec, compute_bond_yield(bond, col, self._as_of))

        # E4
        spec = spec_by_id_or_none("E4")
        if spec:
            if isinstance(bond, Exception):
                out["E4"] = _failed(spec, bond)
            elif bond is None:
                out["E4"] = _gap(spec, "bond series unavailable")
            else:
                out["E4"] = _mk(spec, compute_e4_spread(bond, self._as_of))

        # E5
        dr007_src = sources.get("dr007")
        dr007_reading: Reading
        spec = spec_by_id_or_none("E5")
        if spec:
            if isinstance(dr007_src, Exception):
                out["E5"] = _failed(spec, dr007_src)
                dr007_reading = Reading(None, None, DataStatus.FAILED, {})
            elif dr007_src is None:
                out["E5"] = _gap(spec, "dr007 series unavailable")
                dr007_reading = Reading(None, None, DataStatus.MISSING, {})
            else:
                dr007_reading = compute_dr007(dr007_src, self._as_of)
                out["E5"] = _mk(spec, dr007_reading)

        # E6
        spec = spec_by_id_or_none("E6")
        if spec:
            reading = compute_e6_gap(dr007_reading, self._as_of)
            impl = ImplementationStatus.IMPLEMENTED
            if dr007_reading.status is DataStatus.FAILED:
                out["E6"] = _failed(spec, RuntimeError("dr007 source failed"))
            else:
                out["E6"] = _mk(spec, reading, implementation=impl)

        # E7
        spec = spec_by_id_or_none("E7")
        if spec:
            src = sources.get("ncd")
            if isinstance(src, Exception):
                out["E7"] = _failed(spec, src)
            elif src is None:
                out["E7"] = _gap(spec, "negotiable-CD curve unavailable")
            else:
                out["E7"] = _mk(spec, compute_e7_ncd(src, self._as_of))

        # E8
        spec = spec_by_id_or_none("E8")
        if spec:
            src = sources.get("omo")
            if isinstance(src, Exception):
                out["E8"] = _failed(spec, src)
            elif src is None:
                out["E8"] = _gap(spec, "OMO announcements unavailable")
            else:
                out["E8"] = _mk(spec, compute_e8_omo(src, self._as_of))

        # E9
        spec = spec_by_id_or_none("E9")
        if spec:
            src = sources.get("cnh")
            if isinstance(src, Exception):
                out["E9"] = _failed(spec, src)
            elif src is None:
                out["E9"] = _gap(spec, "cnh quote unavailable")
            else:
                _persist_cnh_snapshot(src)
                out["E9"] = _mk(spec, compute_e9_cnh(src))

        # E10
        spec = spec_by_id_or_none("E10")
        if spec:
            src = sources.get("hibor")
            if isinstance(src, Exception):
                out["E10"] = _failed(spec, src)
            elif src is None:
                out["E10"] = _gap(spec, "hibor series unavailable")
            else:
                out["E10"] = _mk(spec, compute_e10_hibor(src, self._as_of))

        # S1
        spec = spec_by_id_or_none("S1")
        if spec:
            snap, gdp = sources.get("snapshot"), sources.get("gdp")
            if isinstance(snap, Exception) or isinstance(gdp, Exception):
                out["S1"] = _failed(spec, snap if isinstance(snap, Exception) else gdp)
            elif snap is None or gdp is None:
                out["S1"] = _gap(spec, "snapshot or gdp unavailable")
            else:
                out["S1"] = _mk(spec, compute_s1_cap_gdp(snap, gdp))

        # S7
        spec = spec_by_id_or_none("S7")
        if spec:
            src = sources.get("hsi")
            if isinstance(src, Exception):
                out["S7"] = _failed(spec, src)
            elif src is None:
                out["S7"] = _gap(spec, "hsi series unavailable")
            else:
                out["S7"] = _mk(spec, compute_s7_hsi(src, self._as_of))

        # S2
        spec = spec_by_id_or_none("S2")
        if spec:
            src = sources.get("market_pe")
            if isinstance(src, Exception):
                out["S2"] = _failed(spec, src)
            elif src is None:
                out["S2"] = _gap(spec, "market pe series unavailable")
            else:
                out["S2"] = _mk(spec, compute_s2_market_pe_percentile(src, self._as_of))

        # S3
        spec = spec_by_id_or_none("S3")
        if spec:
            pe_src, bond_src = sources.get("market_pe"), sources.get("bond")
            if isinstance(pe_src, Exception) or isinstance(bond_src, Exception):
                out["S3"] = _failed(spec, pe_src if isinstance(pe_src, Exception) else bond_src)
            elif pe_src is None or bond_src is None:
                out["S3"] = _gap(spec, "market pe or bond series unavailable")
            else:
                out["S3"] = _mk(spec, compute_s3_erp(pe_src, bond_src, self._as_of))

        # S4
        spec = spec_by_id_or_none("S4")
        if spec:
            src = sources.get("sovereign")
            if isinstance(src, Exception):
                out["S4"] = _failed(spec, src)
            elif src is None:
                out["S4"] = _gap(spec, "sovereign-fund holding period unavailable")
            else:
                out["S4"] = _mk(spec, compute_s4_sovereign_holdings(src, self._as_of))


        # S5
        spec = spec_by_id_or_none("S5")
        if spec:
            fut_src, spot_src = sources.get("if_main"), sources.get("hs300")
            if isinstance(fut_src, Exception) or isinstance(spot_src, Exception):
                out["S5"] = _failed(spec, fut_src if isinstance(fut_src, Exception) else spot_src)
            elif fut_src is None or spot_src is None:
                out["S5"] = _gap(spec, "if futures or hs300 spot unavailable")
            else:
                out["S5"] = _mk(spec, compute_s5_if_basis(fut_src, spot_src, self._as_of))

        # S6
        spec = spec_by_id_or_none("S6")
        if spec:
            src = sources.get("etf_shares")
            if isinstance(src, Exception):
                stored = _s6_from_store()
                out["S6"] = _mk(spec, stored) if stored is not None else _failed(spec, src)
            elif src is None:
                out["S6"] = _gap(spec, "broad ETF share series unavailable")
            else:
                out["S6"] = _mk(spec, _s6_with_history(src, self._as_of))

        # V1 / V2 / V3
        snap = sources.get("snapshot")
        breadth: dict[str, Reading]
        if isinstance(snap, Exception):
            breadth = {mid: Reading(None, None, DataStatus.FAILED, {"error": str(snap)}) for mid in ("V1", "V2", "V3")}
            use_failed = True
        elif snap is None:
            breadth = {mid: Reading(None, None, DataStatus.MISSING, {}) for mid in ("V1", "V2", "V3")}
            use_failed = False
        else:
            breadth = compute_breadth_block(snap)
            use_failed = False

        for mid in ("V1", "V2", "V3"):
            spec = spec_by_id_or_none(mid)
            if not spec:
                continue
            reading = breadth[mid]
            if use_failed:
                out[mid] = _failed(spec, RuntimeError("snapshot source failed"))
            else:
                out[mid] = _mk(spec, reading)

        # V5
        spec = spec_by_id_or_none("V5")
        if spec:
            src = sources.get("option_pcr")
            if isinstance(src, Exception):
                out["V5"] = _failed(spec, src)
            elif src is None:
                out["V5"] = _gap(spec, "SSE option daily stats unavailable")
            else:
                out["V5"] = _mk(spec, compute_v5_option_pcr(src, self._as_of))

        # V4
        spec = spec_by_id_or_none("V4")
        if spec:
            src = sources.get("index_amount")
            if isinstance(src, Exception):
                out["V4"] = _failed(spec, src)
            elif src is None:
                out["V4"] = _gap(spec, "index turnover series unavailable")
            else:
                out["V4"] = _mk(spec, compute_v4_turnover_ratio(src, self._as_of))

        return out

    # -------------------------------------------------------------- assemble
    def build_snapshot(self, layers: list[str] | None = None) -> RegimeSnapshot:
        wanted_layers = None
        if layers:
            wanted_layers = {lay.strip() for lay in layers if lay and lay.strip()}

        # Only fetch sources needed by the requested layers.
        needed: set[str] | None = None
        if wanted_layers is not None:
            needed = set()
            for spec in METRIC_SPECS:
                if spec.layer.value in wanted_layers:
                    needed.update(SOURCE_BY_METRIC.get(spec.id, ()))

        sources = self._load_sources(needed)
        computed = self._build(sources)

        grouped: dict[str, list[MetricResult]] = {}
        summaries: dict[str, LayerSummary] = {}
        overall_as_of: str | None = None

        for layer in LAYER_ORDER:
            if wanted_layers is not None and layer.value not in wanted_layers:
                continue
            metrics: list[MetricResult] = []
            for spec in METRIC_SPECS:
                if spec.layer is not layer:
                    continue
                metric = computed.get(spec.id) or _gap(spec, "no handler registered")
                metrics.append(metric)

            grouped[layer.value] = metrics
            summaries[layer.value] = _summarise(layer, metrics)
            for metric in metrics:
                if metric.as_of and (overall_as_of is None or metric.as_of > overall_as_of):
                    overall_as_of = metric.as_of

        notes = [DISCLAIMER]
        if self._as_of:
            notes.append(f"请求日期 {self._as_of}：各指标按最近可得日期返回，实际日期见 as_of。")

        return RegimeSnapshot(
            as_of=overall_as_of,
            generated_at=datetime.now().isoformat(timespec="seconds"),
            layers=grouped,
            summaries=summaries,
            notes=notes,
        )


def _etf_share_repo():
    from src.repositories.capital_regime_etf_repo import CapitalRegimeEtfShareRepository

    return CapitalRegimeEtfShareRepository()


def _s6_with_history(df: pd.DataFrame, as_of: str | date | None):
    """ETF 份额变化率：优先用当次取到的两日，否则退到库里最近一天。

    交易所接口只给单日快照且偶发返回空，所以每取到一天就先落库；当天只拿到
    一份数据时，用库里更早的一份当基准，跨期天数由 ``compute_s6_etf_share_change``
    如实标出（超过 5 天记 stale）。
    """

    normalized = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    dates = sorted(normalized.unique())
    latest = dates[-1]
    repo = None
    try:
        repo = _etf_share_repo()
        for day in dates:
            shares = df[normalized == day].groupby("code")["shares"].sum().to_dict()
            repo.save(day, {str(k): float(v) for k, v in shares.items()})
    except Exception as exc:  # noqa: BLE001 - 落库失败不影响读数
        logger.warning("persist etf shares failed: %s", exc)
        repo = None

    if len(dates) >= 2:
        return compute_s6_etf_share_change(df, as_of)

    previous = None
    if repo is not None:
        try:
            previous = repo.latest_before(latest)
        except Exception as exc:  # noqa: BLE001
            logger.warning("load etf share baseline failed: %s", exc)
    if not previous:
        return compute_s6_etf_share_change(df, as_of)

    prev_date, prev_map = previous
    baseline = pd.DataFrame(
        {
            "date": pd.to_datetime(prev_date),
            "code": list(prev_map),
            "name": list(prev_map),
            "shares": list(prev_map.values()),
        }
    )
    merged = pd.concat([baseline, df], ignore_index=True)
    reading = compute_s6_etf_share_change(merged, as_of)
    if reading.status is not DataStatus.MISSING:
        reading.note = (reading.note or "") + f"（今日仅取到一份快照，基准取自本地库 {prev_date}）"
    return reading


def _s6_from_store():
    """取数失败时的兜底：用本地库最近两天的份额算变化，并说明来源。"""

    try:
        rows = _etf_share_repo().latest(2)
    except Exception as exc:  # noqa: BLE001
        logger.warning("load stored etf shares failed: %s", exc)
        return None
    if len(rows) < 2:
        return None
    frames = [
        pd.DataFrame(
            {
                "date": pd.to_datetime(day),
                "code": list(payload),
                "name": list(payload),
                "shares": list(payload.values()),
            }
        )
        for day, payload in rows
    ]
    reading = compute_s6_etf_share_change(pd.concat(frames, ignore_index=True), None)
    if reading.status is DataStatus.MISSING:
        return None
    reading.note = (reading.note or "") + "（本次未取到新数据，读数取自本地库最近两个快照）"
    return reading


def _summarise(layer: Layer, metrics: list[MetricResult]) -> LayerSummary:
    counts = {status: 0 for status in DataStatus}
    impl = {status: 0 for status in ImplementationStatus}
    for m in metrics:
        counts[m.data_status] += 1
        impl[m.implementation_status] += 1
    return LayerSummary(
        layer=layer,
        total=len(metrics),
        ok=counts[DataStatus.OK],
        stale=counts[DataStatus.STALE],
        missing=counts[DataStatus.MISSING],
        failed=counts[DataStatus.FAILED],
        not_applicable=counts[DataStatus.NOT_APPLICABLE],
        implemented=impl[ImplementationStatus.IMPLEMENTED],
        pending_design=impl[ImplementationStatus.PENDING_DESIGN],
        not_implemented=impl[ImplementationStatus.NOT_IMPLEMENTED],
    )
