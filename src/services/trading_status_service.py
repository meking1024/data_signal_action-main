# -*- coding: utf-8 -*-
"""D10 停复牌显式状态（第一步：只做状态与诊断，不改买卖逻辑）。

背景（简报 D10）：全仓库没有停牌日历，只有「行情缺价即跳过」的隐式过滤，
无法区分「全天停牌 / 临时停牌 / 无成交 / 数据缺失」四种情况。

本模块只回答一件事：**某只 A 股在指定交易日是否落在交易所停牌清单内**。
数据源 ``ak.stock_tfp_em(date=YYYYMMDD)``，注意它返回的是「停牌事件清单」，
不是「当日停牌名单」——``停牌时间`` 可能在未来、``停牌截止时间`` 可能为空，
因此必须按日期区间判定，不能「在清单里就算停牌」。

不负责的事（留给后续批次）：
- 「无成交」与「数据缺失」需由行情层判定（有停牌清单但当日无 bar ⇒ 疑似无成交；
  清单取不到且无 bar ⇒ 数据缺失）。
- 复牌首日无涨跌幅限制等回测规则，等状态字段稳定后再定。
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)

STATUS_ACTIVE = "active"
STATUS_SUSPENDED = "suspended"
STATUS_UNKNOWN = "unknown"
STATUS_NOT_APPLICABLE = "not_applicable"

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CACHE_DIR = REPO_ROOT / "data" / "cache" / "suspension"

# 进程内缓存：避免并发分析时对同一日期重复打东财接口（key = 缓存目录 + 日期）
_MEMORY_CACHE: Dict[Any, List[Dict[str, Any]]] = {}

_CN_CODE_RE = re.compile(r"^(?:(?:sh|sz|bj)\.?)?(\d{6})(?:\.(?:sh|sz|bj))?$", re.IGNORECASE)

_FIELD_CODE = "代码"
_FIELD_NAME = "名称"
_FIELD_START = "停牌时间"
_FIELD_END = "停牌截止时间"
_FIELD_TYPE = "停牌期限"
_FIELD_REASON = "停牌原因"
_FIELD_EXPECT = "预计复牌时间"


def normalize_cn_code(code: Any) -> Optional[str]:
    """把 ``600519.SH`` / ``sh600519`` / ``600519`` 归一成 6 位代码。

    非 A 股（港股 5 位、美股字母代码、指数伪代码）返回 ``None``，
    表示停牌清单不适用，而不是「未知」。
    """
    text = str(code or "").strip()
    if not text:
        return None
    match = _CN_CODE_RE.match(text)
    if not match:
        return None
    digits = match.group(1)
    # 6 位全数字：A 股主板/创业板/科创板/北交所
    if digits[0] in ("0", "3", "4", "6", "8", "9"):
        return digits
    return None


def _to_iso_date(value: Any) -> Optional[str]:
    """把 pandas Timestamp / datetime / 'YYYY-MM-DD' 统一成 ISO 日期串。"""
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text or text.lower() in ("nat", "nan", "none", "-"):
            return None
        return text[:10]
    # pandas.NaT 是 datetime 的子类实例，必须先排除，否则 strftime 会抛 ValueError
    try:
        if value != value:  # NaT / NaN 自比较为 False
            return None
    except Exception:
        pass
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d")
    try:
        return value.strftime("%Y-%m-%d")
    except Exception:
        return None


def _row_to_record(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    code = normalize_cn_code(row.get(_FIELD_CODE))
    if code is None:
        return None
    return {
        "code": code,
        "name": str(row.get(_FIELD_NAME) or "").strip(),
        "suspension_type": str(row.get(_FIELD_TYPE) or "").strip() or None,
        "reason": str(row.get(_FIELD_REASON) or "").strip() or None,
        "start": _to_iso_date(row.get(_FIELD_START)),
        "end": _to_iso_date(row.get(_FIELD_END)),
        "expected_resume": _to_iso_date(row.get(_FIELD_EXPECT)),
        "market": str(row.get("所属市场") or "").strip() or None,
    }


def _default_fetch(date_str: str) -> Iterable[Dict[str, Any]]:
    import akshare as ak

    df = ak.stock_tfp_em(date=date_str.replace("-", ""))
    if df is None or getattr(df, "empty", True):
        return []
    return df.to_dict("records")


def _cache_path(cache_dir: Path, date_str: str) -> Path:
    return Path(cache_dir) / f"{date_str}.json"


def load_suspension_records(
    date_str: str,
    fetch: Optional[Callable[[str], Iterable[Dict[str, Any]]]] = None,
    cache_dir: Optional[Path] = None,
    use_cache: bool = True,
) -> List[Dict[str, Any]]:
    """读取指定日期的停牌事件清单，带按日文件缓存。

    缓存只写成功结果；取数失败直接抛异常，由调用方降级为 ``unknown``——
    不能把「取不到清单」当成「没有停牌」。
    """
    cache_dir = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
    path = _cache_path(cache_dir, date_str)
    memory_key = (str(cache_dir), date_str)

    if use_cache and memory_key in _MEMORY_CACHE:
        return [dict(item) for item in _MEMORY_CACHE[memory_key]]

    if use_cache and path.exists():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            records = payload.get("records") if isinstance(payload, dict) else None
            if isinstance(records, list):
                cleaned = [item for item in records if isinstance(item, dict)]
                _MEMORY_CACHE[memory_key] = cleaned
                return [dict(item) for item in cleaned]
        except Exception as exc:  # 缓存损坏则重新取数，不影响主流程
            logger.warning("停牌清单缓存损坏，重新拉取 %s: %s", path, exc)

    raw_rows = (fetch or _default_fetch)(date_str)
    records = []
    for row in raw_rows or []:
        record = _row_to_record(dict(row))
        if record is not None:
            records.append(record)

    if use_cache:
        _MEMORY_CACHE[memory_key] = records
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            tmp_path = path.with_suffix(".json.tmp")
            tmp_path.write_text(
                json.dumps(
                    {"date": date_str, "fetched_at": datetime.now().isoformat(timespec="seconds"), "records": records},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            os.replace(tmp_path, path)
        except Exception as exc:
            logger.warning("写停牌清单缓存失败 %s: %s", path, exc)
    return records


def find_suspension(
    records: Iterable[Dict[str, Any]],
    code: str,
    as_of: str,
) -> Optional[Dict[str, Any]]:
    """在停牌事件清单里找命中 ``as_of`` 的那一条（区间判定）。

    ``end`` 为空表示截止日未确定（持续停牌），按「仍在停」处理；
    ``start`` 在未来则不命中——这是清单与「当日停牌名单」的关键差异。
    """
    for record in records:
        if record.get("code") != code:
            continue
        start = record.get("start")
        end = record.get("end")
        if not start or start > as_of:
            continue
        if end and as_of > end:
            continue
        return record
    return None


def get_trading_status(
    code: Any,
    as_of: Optional[str] = None,
    fetch: Optional[Callable[[str], Iterable[Dict[str, Any]]]] = None,
    cache_dir: Optional[Path] = None,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """返回某标的在 ``as_of`` 的停牌状态（诊断用，不阻断分析）。

    返回结构::

        {"status": "active"|"suspended"|"unknown"|"not_applicable",
         "as_of": "YYYY-MM-DD",
         "source": "akshare.stock_tfp_em",
         "suspension": {...} | None,   # status=suspended 时给出
         "note": "..."}                # 为什么是 unknown / 不适用
    """
    cn_code = normalize_cn_code(code)
    as_of = as_of or date.today().strftime("%Y-%m-%d")
    base = {"as_of": as_of, "source": "akshare.stock_tfp_em", "suspension": None}

    if cn_code is None:
        return {
            **base,
            "status": STATUS_NOT_APPLICABLE,
            "note": "停牌清单只覆盖 A 股，港股/美股/指数不适用",
        }

    try:
        records = load_suspension_records(as_of, fetch=fetch, cache_dir=cache_dir, use_cache=use_cache)
    except Exception as exc:
        logger.warning("停牌清单取数失败 %s: %s", as_of, exc)
        return {
            **base,
            "status": STATUS_UNKNOWN,
            "note": f"停牌清单不可用（{type(exc).__name__}），不能据此判断是否停牌",
        }

    hit = find_suspension(records, cn_code, as_of)
    if hit is None:
        return {**base, "status": STATUS_ACTIVE, "note": "未在交易所停牌清单中命中当日区间"}
    return {
        **base,
        "status": STATUS_SUSPENDED,
        "suspension": {
            "type": hit.get("suspension_type"),
            "reason": hit.get("reason"),
            "start": hit.get("start"),
            "end": hit.get("end"),
            "expected_resume": hit.get("expected_resume"),
        },
        "note": "命中交易所停牌事件区间：行情可能缺价，结论不代表当日可成交",
    }
