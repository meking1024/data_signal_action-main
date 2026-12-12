# -*- coding: utf-8 -*-
"""Capital regime observation endpoint.

Read-only. Returns raw readings for the 22 environment / structure /
volatility metrics. It never returns a regime tier, score, or allocation
action.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query

from api.v1.schemas.capital_regime import CapitalRegimeResponse
from api.v1.schemas.common import ErrorResponse
from src.services.capital_regime import CapitalRegimeService

logger = logging.getLogger(__name__)

router = APIRouter()

_ALLOWED_LAYERS = {"env", "struct", "vol"}


@router.get(
    "",
    response_model=CapitalRegimeResponse,
    responses={400: {"model": ErrorResponse}, 500: {"model": ErrorResponse}},
    summary="Get macro funding environment readings",
    description=(
        "Return the 22 observation metrics of the three-layer macro funding "
        "framework. Missing and unimplemented metrics are returned explicitly "
        "with their status instead of being hidden. This endpoint does not "
        "constitute investment advice and contains no regime or allocation logic."
    ),
)
def get_capital_regime(
    date: str | None = Query(
        default=None,
        description="Target date (YYYY-MM-DD). Defaults to the latest available reading.",
    ),
    layers: str | None = Query(
        default=None,
        description="Comma-separated layer filter: env, struct, vol. Defaults to all three.",
    ),
) -> CapitalRegimeResponse:
    layer_filter: list[str] | None = None
    if layers:
        parsed = [item.strip() for item in layers.split(",") if item.strip()]
        invalid = [item for item in parsed if item not in _ALLOWED_LAYERS]
        if invalid:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_layers",
                    "message": f"Unknown layer(s): {', '.join(invalid)}. Allowed: env, struct, vol.",
                },
            )
        layer_filter = parsed or None

    if date is not None:
        try:
            from datetime import date as _date

            _date.fromisoformat(date)
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "invalid_date",
                    "message": "date must be formatted as YYYY-MM-DD",
                },
            ) from exc

    try:
        snapshot = CapitalRegimeService(as_of=date).build_snapshot(layers=layer_filter)
        return CapitalRegimeResponse.model_validate(snapshot.to_dict())
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - keep the API boundary fail-open
        logger.error("Failed to build capital regime snapshot: %s", exc, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": "internal_error",
                "message": "Failed to build capital regime snapshot",
            },
        ) from exc
