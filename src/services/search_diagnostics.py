# -*- coding: utf-8 -*-
"""搜索链路诊断落盘（简报 1-3）。

问题背景：新闻检索「有结果但最终 0 条」时，只能翻 stdout 日志，无法事后追溯
是哪家 provider、哪个分类、在第几道过滤掉的。本模块把每次 provider 调用和
每次日期过滤的统计追加写入 JSONL，便于「为什么 0 条」直接查询：

    jq -c 'select(.kind=="date_filter" and .kept==0)' logs/search-diagnostics.jsonl | tail -20

设计约束：
- 纯追加写、单文件滚动（默认 5MB → .1），不引入新表、不改数据库 schema。
- 任何异常静默吞掉：诊断本身不能影响搜索主链路。
- 可用环境变量关闭：`SEARCH_DIAGNOSTICS=0`；换路径：`SEARCH_DIAGNOSTICS_PATH`。
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_PATH = _PROJECT_ROOT / "logs" / "search-diagnostics.jsonl"
_MAX_BYTES = 5 * 1024 * 1024
_LOCK = threading.Lock()

_FALSEY = {"0", "false", "no", "off"}


def _enabled() -> bool:
    return os.getenv("SEARCH_DIAGNOSTICS", "1").strip().lower() not in _FALSEY


def _path() -> Path:
    override = os.getenv("SEARCH_DIAGNOSTICS_PATH", "").strip()
    return Path(override) if override else _DEFAULT_PATH


def _rotate(path: Path) -> None:
    try:
        if path.exists() and path.stat().st_size > _MAX_BYTES:
            os.replace(path, path.with_name(path.name + ".1"))
    except OSError:
        pass


def record(event: dict[str, Any]) -> None:
    """追加一条诊断事件；失败不抛。"""
    if not _enabled():
        return
    payload = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), **event}
    path = _path()
    try:
        with _LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            _rotate(path)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
    except Exception:  # noqa: BLE001 - 诊断写盘不能影响搜索
        pass


def record_provider_run(
    *,
    provider: str,
    operation: str,
    success: bool,
    record_count: Optional[int] = None,
    latency_ms: Optional[int] = None,
    cache_hit: Optional[bool] = None,
    error_type: Optional[str] = None,
    error_message: Optional[Any] = None,
    data_type: str = "news_search",
) -> None:
    record(
        {
            "kind": "provider_run",
            "data_type": data_type,
            "provider": provider,
            "operation": operation,
            "success": bool(success),
            "record_count": record_count,
            "latency_ms": latency_ms,
            "cache_hit": cache_hit,
            "error_type": error_type,
            "error": str(error_message)[:300] if error_message else None,
        }
    )


def record_date_filter(
    *,
    provider: str,
    scope: str,
    total: int,
    kept: int,
    dropped_unknown: int,
    dropped_old: int,
    dropped_future: int,
    window_start: Optional[str] = None,
    window_end: Optional[str] = None,
) -> None:
    record(
        {
            "kind": "date_filter",
            "provider": provider,
            "scope": scope,
            "total": total,
            "kept": kept,
            "dropped_unknown": dropped_unknown,
            "dropped_old": dropped_old,
            "dropped_future": dropped_future,
            "window": [window_start, window_end],
        }
    )