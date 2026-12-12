# -*- coding: utf-8 -*-
# Derived from AlphaSift revision 9f522747caafd3c0b1ddb7e14d5cf44c8580b6cf.
# Licensed under Apache-2.0 and modified for daily_stock_analysis.
"""涨停题材（同花顺官方涨停原因）到热点题材行的转换。

数据口径：`GET /api/a-share/special-data/limit-up-pool` 的 `limit_up_reason`
（如「存储芯片+拟收购嘉合劲威+智慧城市」），按 `+` / `、` / `,` 拆分后聚合。

与东财板块口径的差异：
- 板块口径的 `change_pct`、`rank` 来自行情榜单；
- 涨停口径的 `change_pct` 是涨停股平均涨幅，`rank` 按涨停家数与封单额排序，
  热度分由「涨停家数 + 最高连板 + 封单额」三项线性合成，口径完全可解释。
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict
from typing import Any, Iterable, Optional

from src.services.screening.hotspot import HotspotDetail, HotspotStock, HotspotSummary

logger = logging.getLogger(__name__)

LIMIT_UP_SOURCE = "hithink_limit_up"
_REASON_SPLIT_PATTERN = re.compile(r"[+＋,，、;；/|]")
_TOPIC_SUFFIXES = ("概念板块", "概念", "板块", "指数")
_GENERIC_TAGS = {
    "",
    "公告",
    "业绩",
    "业绩增长",
    "三季报增长",
    "中报增长",
    "年报增长",
    "拟收购",
    "拟减持",
    "拟增持",
    "其他",
}


def normalize_topic(value: Any) -> str:
    """去掉空白与「概念/板块/指数」后缀，用于跨口径去重。"""
    text = re.sub(r"\s+", "", str(value or ""))
    for suffix in _TOPIC_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix):
            text = text[: -len(suffix)]
            break
    return text


def parse_limit_up_reason(reason: Any) -> list[str]:
    """把 `limit_up_reason` 拆成题材标签。"""
    text = str(reason or "").strip()
    if not text:
        return []
    tags: list[str] = []
    for raw in _REASON_SPLIT_PATTERN.split(text):
        tag = raw.strip()
        tag = tag.strip("（）()[]【】 ")
        if not tag or tag in _GENERIC_TAGS:
            continue
        if len(tag) < 2:
            continue
        if tag not in tags:
            tags.append(tag)
    return tags


def _safe_float(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None  # filter NaN


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _heat_score(*, count: int, max_continue: int, seal_money: float) -> float:
    """可解释的热度分：家数 40 + 连板 25 + 封单 25，上限 100。"""
    count_part = min(40.0, count * 8.0)
    continue_part = min(25.0, max(0, max_continue - 1) * 12.5)
    seal_part = min(25.0, seal_money / 5e8 * 25.0)
    return round(20.0 + count_part + continue_part + seal_part, 2)


def _stage_for(max_continue: int) -> str:
    if max_continue >= 3:
        return "主升加速"
    if max_continue == 2:
        return "持续发酵"
    return "初次异动"


def _role_for(index: int) -> str:
    if index == 0:
        return "龙头"
    if index <= 2:
        return "前排"
    return "跟风"


def build_limit_up_topics(items: Iterable[dict[str, Any]], *, top: int = 50) -> list[dict[str, Any]]:
    """把涨停池原始 item 聚合成题材行（dict，字段对齐热点缓存结构）。"""
    buckets: dict[str, dict[str, Any]] = {}
    display: dict[str, str] = {}

    for item in items:
        if not isinstance(item, dict):
            continue
        tags = parse_limit_up_reason(item.get("limit_up_reason"))
        if not tags:
            continue
        change_pct = _safe_float(item.get("price_change_ratio_pct"))
        continue_cnt = max(1, _safe_int(item.get("continue_day_cnt"), 1))
        seal_money = _safe_float(item.get("seal_money")) or 0.0
        raw_reason = str(item.get("limit_up_reason") or "")
        stock = {
            "code": str(item.get("ticker") or item.get("thscode") or "").split(".")[0],
            "name": str(item.get("name") or ""),
            "change_pct": change_pct,
            "continue_day_cnt": continue_cnt,
            "continue_day_text": str(item.get("continue_day_text") or ""),
            "seal_money": seal_money,
            "limit_up_time": str(item.get("limit_up_time") or ""),
            "limit_up_reason": raw_reason,
        }
        for tag in tags:
            key = normalize_topic(tag)
            if not key:
                continue
            display.setdefault(key, tag)
            bucket = buckets.setdefault(
                key,
                {
                    "topic": display[key],
                    "limit_up_count": 0,
                    "max_continue": 0,
                    "seal_money": 0.0,
                    "changes": [],
                    "stocks": [],
                    "reasons": [],
                },
            )
            bucket["limit_up_count"] += 1
            bucket["max_continue"] = max(bucket["max_continue"], continue_cnt)
            bucket["seal_money"] += seal_money
            if change_pct is not None:
                bucket["changes"].append(change_pct)
            bucket["stocks"].append(stock)
            if raw_reason and raw_reason not in bucket["reasons"]:
                bucket["reasons"].append(raw_reason)

    rows: list[dict[str, Any]] = []
    for bucket in buckets.values():
        stocks = sorted(
            bucket["stocks"],
            key=lambda s: (-s["continue_day_cnt"], -s["seal_money"], s["limit_up_time"]),
        )
        leaders = [s["name"] for s in stocks if s["name"]][:3]
        changes = bucket["changes"]
        avg_change = round(sum(changes) / len(changes), 4) if changes else None
        rows.append(
            {
                "topic": bucket["topic"],
                "name": bucket["topic"],
                "source": LIMIT_UP_SOURCE,
                "change_pct": avg_change,
                "heat_score": _heat_score(
                    count=bucket["limit_up_count"],
                    max_continue=bucket["max_continue"],
                    seal_money=bucket["seal_money"],
                ),
                "stage": _stage_for(bucket["max_continue"]),
                "canonical_topic": bucket["topic"],
                "aliases": [bucket["topic"]],
                "sample_stock_count": len(stocks),
                "leaders": leaders,
                "leader_stocks": [
                    {
                        "code": s["code"],
                        "name": s["name"],
                        "change_pct": s["change_pct"],
                        "is_limit_up": True,
                        "role": _role_for(index),
                        "source": LIMIT_UP_SOURCE,
                        "continue_day_cnt": s["continue_day_cnt"],
                        "seal_money": s["seal_money"],
                        "limit_up_time": s["limit_up_time"],
                        "limit_up_reason": s["limit_up_reason"],
                    }
                    for index, s in enumerate(stocks[:10])
                ],
                "limit_up_count": bucket["limit_up_count"],
                "limit_up_max_continue": bucket["max_continue"],
                "limit_up_seal_money": round(bucket["seal_money"], 2),
                "limit_up_reason": "；".join(bucket["reasons"][:5]),
            }
        )

    rows.sort(
        key=lambda row: (
            -int(row.get("limit_up_count") or 0),
            -(_safe_float(row.get("limit_up_seal_money")) or 0.0),
            -(_safe_float(row.get("change_pct")) or 0.0),
            str(row.get("topic") or ""),
        )
    )
    for index, row in enumerate(rows, start=1):
        row["rank"] = index
    return rows[: max(0, int(top))]


def merge_limit_up_rows(
    board_rows: list[dict[str, Any]],
    limit_up_rows: list[dict[str, Any]],
    *,
    top: int,
    reserved: int,
) -> tuple[list[dict[str, Any]], int]:
    """把涨停题材行并入板块热点行。

    - 同题材（去后缀归一后同名）只增强统计字段，不改变原有排序与热度口径；
    - 新题材保留最多 `reserved` 个位置，其余位置仍交给板块口径。
    """
    top_count = max(0, int(top))
    reserve = max(0, min(int(reserved), top_count))
    existing_by_key: dict[str, dict[str, Any]] = {}
    for row in board_rows:
        if not isinstance(row, dict):
            continue
        key = normalize_topic(row.get("topic") or row.get("name"))
        if key and key not in existing_by_key:
            existing_by_key[key] = row

    additions: list[dict[str, Any]] = []
    for row in limit_up_rows:
        if not isinstance(row, dict):
            continue
        key = normalize_topic(row.get("topic"))
        existing = existing_by_key.get(key)
        if existing is not None:
            existing["limit_up_count"] = row.get("limit_up_count")
            existing["limit_up_max_continue"] = row.get("limit_up_max_continue")
            existing["limit_up_seal_money"] = row.get("limit_up_seal_money")
            existing["limit_up_reason"] = row.get("limit_up_reason")
            if not existing.get("leaders") and row.get("leaders"):
                existing["leaders"] = row.get("leaders")
            continue
        additions.append(row)

    if not additions or reserve == 0:
        return board_rows[:top_count], 0

    additions = additions[:reserve]
    base_slots = max(0, top_count - len(additions))
    merged = list(board_rows[:base_slots]) + additions
    merged = merged[:top_count] if top_count else []
    return merged, len(additions)


def build_limit_up_detail(topic: str, items: Iterable[dict[str, Any]], *, top_stocks: int = 30) -> Optional[dict[str, Any]]:
    """为涨停题材构造详情（summary + stocks），题材不存在时返回 None。"""
    key = normalize_topic(topic)
    if not key:
        return None
    rows = build_limit_up_topics(items, top=200)
    target = next((row for row in rows if normalize_topic(row.get("topic")) == key), None)
    if target is None:
        return None

    summary = HotspotSummary(
        topic=str(target["topic"]),
        name=str(target["name"]),
        source=LIMIT_UP_SOURCE,
        rank=target.get("rank"),
        change_pct=target.get("change_pct"),
        heat_score=float(target.get("heat_score") or 0.0),
        stage=str(target.get("stage") or "初次异动"),
        canonical_topic=str(target.get("canonical_topic") or target["topic"]),
        aliases=list(target.get("aliases") or [target["topic"]]),
        sample_stock_count=int(target.get("sample_stock_count") or 0),
        leaders=list(target.get("leaders") or []),
        quality_status="complete",
        provider_used=LIMIT_UP_SOURCE,
        limit_up_count=int(target.get("limit_up_count") or 0),
        limit_up_max_continue=int(target.get("limit_up_max_continue") or 0),
        limit_up_seal_money=target.get("limit_up_seal_money"),
        limit_up_reason=str(target.get("limit_up_reason") or ""),
    )
    stocks: list[HotspotStock] = []
    for raw in list(target.get("leader_stocks") or [])[: max(1, int(top_stocks))]:
        stocks.append(
            HotspotStock(
                code=str(raw.get("code") or ""),
                name=str(raw.get("name") or ""),
                change_pct=_safe_float(raw.get("change_pct")),
                is_limit_up=True,
                role=str(raw.get("role") or ""),
                source=LIMIT_UP_SOURCE,
                continue_day_cnt=_safe_int(raw.get("continue_day_cnt")),
                seal_money=_safe_float(raw.get("seal_money")),
                limit_up_time=str(raw.get("limit_up_time") or ""),
                limit_up_reason=str(raw.get("limit_up_reason") or ""),
            )
        )
    summary.leader_stocks = stocks[:3]
    detail = HotspotDetail(summary=summary, stocks=stocks, timeline=[], route=[])
    return asdict(detail)
