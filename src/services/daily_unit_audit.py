# -*- coding: utf-8 -*-
"""U4/U8 单位量级自检（只读诊断，不改数据）。

简报 U4：目标口径是「成交量（股）」、金额（元），但换算分散在各源内部
（`akshare_fetcher` 反推手/股、`tickflow_fetcher` 直乘 100），没有全局归一化层，
一旦换源差 100 倍，事后只能靠肉眼发现。

简报 U8：不同源返回「元 / 万元 / 亿元」，硬编码绝对区间（如总市值 50–200 万亿）
迟早误报。正确做法是基于字段定义 + 来源 + **可配置**量级范围，并优先做
「同一指标跨源交叉比对」。

本模块只做一件事：给定日线记录，用 ``amount ≈ volume × close`` 做量级自洽检查。
正常 A 股该比值约等于 1（元 /（股 × 元））；价格是区间均价而非收盘价，所以
比值本身会偏离 1，但只要不在 ``[ratio_min, ratio_max]`` 内就说明单位可疑。
阈值可配置，**不写死业务区间**。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional

logger = logging.getLogger(__name__)

# amount / (volume × close) 的合理区间。1 附近是常态（均价与收盘价的差），
# 超出两个数量级基本只可能是单位不同（元 vs 万元/亿元、股 vs 手）。
DEFAULT_RATIO_MIN = 0.01
DEFAULT_RATIO_MAX = 100.0


@dataclass(frozen=True)
class UnitSuspect:
    """一条量级可疑的日线记录。"""

    date: Any
    close: float
    volume: float
    amount: float
    ratio: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "date": str(self.date),
            "close": self.close,
            "volume": self.volume,
            "amount": self.amount,
            "ratio": round(self.ratio, 6),
        }


def _as_positive_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number <= 0:  # NaN / 非正数
        return None
    return number


def audit_daily_units(
    records: Iterable[Mapping[str, Any]],
    *,
    ratio_min: float = DEFAULT_RATIO_MIN,
    ratio_max: float = DEFAULT_RATIO_MAX,
) -> List[UnitSuspect]:
    """返回 ``amount / (volume × close)`` 越界的行。

    - 任一字段缺失或非正数 → 跳过（缺数据不是单位问题）。
    - 只做判定，不修改传入记录。
    """
    suspects: List[UnitSuspect] = []
    for record in records:
        close = _as_positive_float(record.get("close"))
        volume = _as_positive_float(record.get("volume"))
        amount = _as_positive_float(record.get("amount"))
        if close is None or volume is None or amount is None:
            continue
        ratio = amount / (volume * close)
        if ratio < ratio_min or ratio > ratio_max:
            suspects.append(
                UnitSuspect(
                    date=record.get("date"),
                    close=close,
                    volume=volume,
                    amount=amount,
                    ratio=ratio,
                )
            )
    return suspects


def warn_if_unit_suspect(
    records: Iterable[Mapping[str, Any]],
    *,
    code: str,
    data_source: str,
    ratio_min: float = DEFAULT_RATIO_MIN,
    ratio_max: float = DEFAULT_RATIO_MAX,
    max_detail: int = 3,
) -> List[UnitSuspect]:
    """落库前调用：发现单位可疑只告警，不阻断写入、不改数值。"""
    rows = list(records)
    suspects = audit_daily_units(rows, ratio_min=ratio_min, ratio_max=ratio_max)
    if not suspects:
        return suspects
    sample = ", ".join(
        f"{item.date}(ratio={item.ratio:.4g})" for item in suspects[:max_detail]
    )
    logger.warning(
        "[DailyUnits] 成交量/金额量级可疑: code=%s source=%s 可疑 %s/%s 条；样例 %s；"
        "检查该源的 volume 是否为「股」、amount 是否为「元」",
        code,
        data_source,
        len(suspects),
        len(rows),
        sample,
    )
    return suspects
