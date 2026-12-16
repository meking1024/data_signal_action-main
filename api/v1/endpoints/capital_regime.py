# -*- coding: utf-8 -*-
"""Capital regime observation endpoint.

Read-only. Returns raw readings for the 22 environment / structure /
volatility metrics. It never returns a regime tier, score, or allocation
action.

快照默认从本地库读（页面打开即返回），只有显式 `refresh=true` 才重新抓上游
并按日期覆盖当日缓存。库里没有记录时，第一次请求会现场生成一次并落库。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query

from api.v1.schemas.capital_regime import CapitalRegimeResponse
from api.v1.schemas.common import ErrorResponse
from src.services.capital_regime import (
    CapitalRegimeService,
    load_persisted_snapshot,
    persist_snapshot,
)

logger = logging.getLogger(__name__)

router = APIRouter()

_ALLOWED_LAYERS = {"env", "struct", "vol"}


def _filter_layers(payload: dict, layer_filter: list[str] | None) -> dict:
    """缓存里存的是全量三层，按请求参数裁剪后再返回。"""

    if not layer_filter:
        return payload
    keep = set(layer_filter)
    return {
        **payload,
        "layers": {k: v for k, v in payload.get("layers", {}).items() if k in keep},
        "summaries": {k: v for k, v in payload.get("summaries", {}).items() if k in keep},
    }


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
    refresh: bool = Query(
        default=False,
        description=(
            "false (default) 读本地库缓存；true 重新抓上游并按 as_of 覆盖当日缓存。"
            "缓存不存在时总会现场生成一次。"
        ),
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
        served_from = "fresh"
        payload = None if refresh else load_persisted_snapshot(as_of=date)

        if payload is None:
            snapshot = CapitalRegimeService(as_of=date).build_snapshot(layers=layer_filter)
            payload = snapshot.to_dict()
            # 只有全量快照才落库，避免把「只取了一层」的半份数据写成当日缓存
            if layer_filter is None:
                persist_snapshot(snapshot)
        else:
            served_from = "db"

        response = _filter_layers(payload, layer_filter)
        response["served_from"] = served_from
        return CapitalRegimeResponse.model_validate(response)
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
