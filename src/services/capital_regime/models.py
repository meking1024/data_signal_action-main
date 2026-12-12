# -*- coding: utf-8 -*-
"""Data models for the capital regime observation module.

This module only records the macro funding environment. It does not emit
regime tiers, scores, signals, or allocation actions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class DataStatus(str, Enum):
    """Freshness / availability of a single metric reading."""

    OK = "ok"
    STALE = "stale"
    MISSING = "missing"
    FAILED = "failed"
    NOT_APPLICABLE = "not_applicable"


class ImplementationStatus(str, Enum):
    """Engineering progress of a metric inside this module."""

    IMPLEMENTED = "implemented"
    PENDING_DESIGN = "pending_design"
    NOT_IMPLEMENTED = "not_implemented"


class Layer(str, Enum):
    ENV = "env"
    STRUCT = "struct"
    VOL = "vol"


@dataclass
class MetricResult:
    """A single observation reading."""

    id: str
    name: str
    layer: Layer
    value: float | None
    unit: str
    data_status: DataStatus
    implementation_status: ImplementationStatus
    as_of: str | None
    source: str
    evidence: str
    is_derived: bool
    source_family: str
    formula: str
    detail: dict[str, Any] = field(default_factory=dict)
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "layer": self.layer.value,
            "value": self.value,
            "unit": self.unit,
            "data_status": self.data_status.value,
            "implementation_status": self.implementation_status.value,
            "as_of": self.as_of,
            "source": self.source,
            "evidence": self.evidence,
            "is_derived": self.is_derived,
            "source_family": self.source_family,
            "formula": self.formula,
            "detail": self.detail,
            "note": self.note,
        }


@dataclass
class LayerSummary:
    """Per-layer counters.

    ``coverage_manifest`` counts every metric in the layer (including
    unimplemented ones). ``coverage_effective`` excludes metrics whose
    implementation status is not ``implemented``. Both are reported as
    numerator / denominator pairs and are never collapsed into a single
    "regime coverage" number.
    """

    layer: Layer
    total: int
    ok: int
    stale: int
    missing: int
    failed: int
    not_applicable: int
    implemented: int
    pending_design: int
    not_implemented: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer": self.layer.value,
            "total": self.total,
            "data_status_count": {
                "ok": self.ok,
                "stale": self.stale,
                "missing": self.missing,
                "failed": self.failed,
                "not_applicable": self.not_applicable,
            },
            "implementation_status_count": {
                "implemented": self.implemented,
                "pending_design": self.pending_design,
                "not_implemented": self.not_implemented,
            },
            "coverage_manifest": {
                "numerator": self.ok,
                "denominator": self.total,
            },
            "coverage_effective": {
                "numerator": self.ok,
                "denominator": self.implemented,
            },
        }


@dataclass
class RegimeSnapshot:
    """The full observation snapshot returned by the endpoint."""

    as_of: str | None
    generated_at: str
    layers: dict[str, list[MetricResult]]
    summaries: dict[str, LayerSummary]
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of,
            "generated_at": self.generated_at,
            "layers": {
                name: [m.to_dict() for m in metrics]
                for name, metrics in self.layers.items()
            },
            "summaries": {
                name: summary.to_dict() for name, summary in self.summaries.items()
            },
            "notes": self.notes,
        }
