# -*- coding: utf-8 -*-
"""Schemas for the capital regime observation endpoint."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class MetricResultResponse(BaseModel):
    id: str = Field(description="Metric id, e.g. E1 / S1 / V1")
    name: str = Field(description="Human-readable metric name")
    layer: str = Field(description="env / struct / vol")
    value: float | None = Field(default=None, description="Reading, null when unavailable")
    unit: str
    data_status: str = Field(description="ok / stale / missing / failed / not_applicable")
    implementation_status: str = Field(description="implemented / pending_design / not_implemented")
    as_of: str | None = Field(default=None, description="Date of the underlying datum")
    source: str
    evidence: str = Field(description="Evidence grade A / B / C")
    is_derived: bool
    source_family: str = Field(description="Metrics sharing input data share a family")
    formula: str
    detail: dict[str, Any] = Field(default_factory=dict)
    note: str | None = None


class CoverageCount(BaseModel):
    numerator: int
    denominator: int


class LayerSummaryResponse(BaseModel):
    layer: str
    total: int
    data_status_count: dict[str, int]
    implementation_status_count: dict[str, int]
    coverage_manifest: CoverageCount = Field(
        description="Coverage over every metric in the layer, unimplemented ones included",
    )
    coverage_effective: CoverageCount = Field(
        description="Coverage over implemented metrics only; denominator is 0 when nothing is implemented",
    )


class CapitalRegimeResponse(BaseModel):
    as_of: str | None = Field(default=None, description="Latest date across returned metrics")
    generated_at: str
    layers: dict[str, list[MetricResultResponse]]
    summaries: dict[str, LayerSummaryResponse]
    notes: list[str] = Field(default_factory=list)
    served_from: str = Field(
        default="fresh",
        description="db = 读本地库缓存（页面默认）；fresh = 本次实时抓取上游",
    )
