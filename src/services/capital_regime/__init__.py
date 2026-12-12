# -*- coding: utf-8 -*-
"""Macro funding environment observation module.

Records readings for 22 environment / structure / volatility metrics. It does
not produce regime tiers, scores, signals, or allocation actions.
"""

from src.services.capital_regime.models import (
    DataStatus,
    ImplementationStatus,
    Layer,
    MetricResult,
    RegimeSnapshot,
)
from src.services.capital_regime.registry import METRIC_SPECS, SPECS_BY_ID
from src.services.capital_regime.service import CapitalRegimeService

__all__ = [
    "CapitalRegimeService",
    "DataStatus",
    "ImplementationStatus",
    "Layer",
    "MetricResult",
    "RegimeSnapshot",
    "METRIC_SPECS",
    "SPECS_BY_ID",
]
