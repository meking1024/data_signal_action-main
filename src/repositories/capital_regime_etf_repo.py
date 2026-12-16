# -*- coding: utf-8 -*-
"""宽基 ETF 份额日频快照仓储。

S6 需要「今天 vs 上一个交易日」的份额，但上交所接口只给单日快照，而且
偶发返回空。把每天取到的份额按日期存一行，就能在当天只拿到一份数据时，
退回到库里最近一天做对比，并把跨期天数如实写进读数。
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import desc, select

from src.storage import CapitalRegimeEtfShareRecord, DatabaseManager

logger = logging.getLogger(__name__)


class CapitalRegimeEtfShareRepository:
    """读写 capital_regime_etf_shares 表。"""

    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.db = db_manager or DatabaseManager.get_instance()

    # ------------------------------------------------------------------ write
    def save(self, share_date: str, shares: dict[str, float]) -> None:
        """按日期 upsert：同一天重复刷新只覆盖那一行。"""

        if not shares:
            return
        day = self._to_date(share_date)
        body = json.dumps(shares, ensure_ascii=False)
        with self.db.get_session() as session:
            existing = session.execute(
                select(CapitalRegimeEtfShareRecord)
                .where(CapitalRegimeEtfShareRecord.share_date == day)
                .limit(1)
            ).scalar_one_or_none()
            if existing is None:
                session.add(CapitalRegimeEtfShareRecord(share_date=day, payload=body))
            else:
                existing.payload = body
                existing.updated_at = datetime.now()
            session.commit()

    # ------------------------------------------------------------------- read
    def load(self, share_date: str) -> Optional[dict[str, float]]:
        with self.db.get_session() as session:
            row = session.execute(
                select(CapitalRegimeEtfShareRecord).where(
                    CapitalRegimeEtfShareRecord.share_date == self._to_date(share_date)
                )
            ).scalar_one_or_none()
        return self._payload(row)

    def latest(self, limit: int = 2) -> list[tuple[str, dict[str, float]]]:
        """返回最近 limit 天的快照，按日期倒序。"""

        with self.db.get_session() as session:
            rows = session.execute(
                select(CapitalRegimeEtfShareRecord)
                .order_by(desc(CapitalRegimeEtfShareRecord.share_date))
                .limit(limit)
            ).scalars().all()
        out: list[tuple[str, dict[str, float]]] = []
        for row in rows:
            payload = self._payload(row)
            if payload:
                out.append((row.share_date.isoformat(), payload))
        return out

    def latest_before(self, share_date: str) -> Optional[tuple[str, dict[str, float]]]:
        """返回严格早于给定日期的最近一份快照。"""

        with self.db.get_session() as session:
            row = session.execute(
                select(CapitalRegimeEtfShareRecord)
                .where(CapitalRegimeEtfShareRecord.share_date < self._to_date(share_date))
                .order_by(desc(CapitalRegimeEtfShareRecord.share_date))
                .limit(1)
            ).scalar_one_or_none()
        if row is None:
            return None
        payload = self._payload(row)
        if not payload:
            return None
        return row.share_date.isoformat(), payload

    # ----------------------------------------------------------------- helpers
    def _payload(self, row: Any) -> Optional[dict[str, float]]:
        if row is None:
            return None
        try:
            data = json.loads(row.payload)
        except (TypeError, ValueError) as exc:
            logger.warning("etf share payload unusable: %s", exc)
            return None
        if not isinstance(data, dict):
            return None
        return {str(k): float(v) for k, v in data.items()}

    @staticmethod
    def _to_date(value: str) -> date:
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            return datetime.now().date()