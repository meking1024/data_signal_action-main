# -*- coding: utf-8 -*-
"""宏观资金环境快照的本地缓存仓储。

设计取舍：快照是「一段时间内不变的观察结果」，不是原始行情。页面每次打开
都重抓上游既慢又浪费额度，所以按 as_of 日期落一行 JSON；只有显式刷新才覆盖。

按日期一行的好处：既满足「页面只看缓存」，又顺带积累了每日历史，方便以后
回看某一天的三层读数。
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import desc, select

from src.storage import CapitalRegimeSnapshotRecord, DatabaseManager

logger = logging.getLogger(__name__)


class CapitalRegimeRepository:
    """读写 capital_regime_snapshots 表。"""

    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.db = db_manager or DatabaseManager.get_instance()

    # ------------------------------------------------------------------ write
    def save(
        self,
        *,
        payload: dict[str, Any],
        generated_at: str,
        as_of: str | None = None,
    ) -> None:
        """按 as_of 日期 upsert：同一天重复刷新只覆盖那一行。"""

        snapshot_date = self._snapshot_date(as_of)
        generated = self._parse_datetime(generated_at) or datetime.now()
        body = json.dumps(payload, ensure_ascii=False)

        with self.db.get_session() as session:
            existing = session.execute(
                select(CapitalRegimeSnapshotRecord)
                .where(CapitalRegimeSnapshotRecord.snapshot_date == snapshot_date)
                .limit(1)
            ).scalar_one_or_none()
            if existing is None:
                session.add(
                    CapitalRegimeSnapshotRecord(
                        snapshot_date=snapshot_date,
                        generated_at=generated,
                        payload=body,
                    )
                )
            else:
                existing.generated_at = generated
                existing.payload = body
                existing.updated_at = datetime.now()
            session.commit()

    # ------------------------------------------------------------------- read
    def load(self, *, as_of: str | None = None) -> Optional[dict[str, Any]]:
        """读取指定日期的快照；不给日期时取最新一行。"""

        with self.db.get_session() as session:
            stmt = select(CapitalRegimeSnapshotRecord)
            if as_of:
                stmt = stmt.where(
                    CapitalRegimeSnapshotRecord.snapshot_date == self._snapshot_date(as_of)
                )
            row = session.execute(
                stmt.order_by(desc(CapitalRegimeSnapshotRecord.snapshot_date)).limit(1)
            ).scalar_one_or_none()

        if row is None:
            return None
        try:
            return json.loads(row.payload)
        except (TypeError, ValueError) as exc:
            logger.warning("capital regime snapshot payload unusable: %s", exc)
            return None

    def latest_snapshot_date(self) -> Optional[date]:
        with self.db.get_session() as session:
            row = session.execute(
                select(CapitalRegimeSnapshotRecord.snapshot_date)
                .order_by(desc(CapitalRegimeSnapshotRecord.snapshot_date))
                .limit(1)
            ).scalar_one_or_none()
        return row

    # ----------------------------------------------------------------- helpers
    @staticmethod
    def _snapshot_date(as_of: str | None) -> date:
        if as_of:
            try:
                return date.fromisoformat(as_of[:10])
            except ValueError:
                pass
        return datetime.now().date()

    @staticmethod
    def _parse_datetime(value: str | None) -> Optional[datetime]:
        if not value:
            return None
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None