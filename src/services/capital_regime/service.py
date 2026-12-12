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

from src.services.capital_regime import fetchers
from src.services.capital_regime.metrics import (
    Reading,
    compute_bond_yield,
    compute_breadth_block,
    compute_dr007,
    compute_e1_pe_percentile,
    compute_e4_spread,
    compute_e6_gap,
    compute_e9_cnh,
    compute_e10_hibor,
    compute_s1_cap_gdp,
    compute_s7_hsi,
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
    "本接口仅记录宏观资金环境读数，不输出档位判定、评分或配置动作，"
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


# Which upstream sources each metric needs.
SOURCE_BY_METRIC: dict[str, tuple[str, ...]] = {
    "E1": ("hs300_pe",),
    "E2": ("bond",),
    "E3": ("bond",),
    "E4": ("bond",),
    "E5": ("dr007",),
    "E6": ("dr007",),
    "E9": ("cnh",),
    "E10": ("hibor",),
    "S1": ("snapshot", "gdp"),
    "S7": ("hsi",),
    "V1": ("snapshot",),
    "V2": ("snapshot",),
    "V3": ("snapshot",),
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
            "cnh": fetchers.fetch_cnh_spot,
            "hibor": fetchers.fetch_hibor_overnight,
            "snapshot": fetchers.fetch_market_snapshot,
            "gdp": fetchers.fetch_gdp_quarterly,
            "hsi": fetchers.fetch_hsi_daily,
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

        # E9
        spec = spec_by_id_or_none("E9")
        if spec:
            src = sources.get("cnh")
            if isinstance(src, Exception):
                out["E9"] = _failed(spec, src)
            elif src is None:
                out["E9"] = _gap(spec, "cnh quote unavailable")
            else:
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
