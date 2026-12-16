# -*- coding: utf-8 -*-
"""宏观资金环境快照缓存：仓储读写 + 端点读缓存/显式刷新。

不触网：上游与 service 都替换为假实现。
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from api.v1.endpoints import capital_regime as endpoint
from src.repositories.capital_regime_repo import CapitalRegimeRepository
from src.storage import Base, CapitalRegimeSnapshotRecord


class _StubDB:
    """最小 DatabaseManager 替身：只要 get_session()，不碰全局单例。"""

    def __init__(self, url: str):
        self.engine = create_engine(url)
        Base.metadata.create_all(self.engine)
        self._session_factory = sessionmaker(bind=self.engine)

    @contextmanager
    def get_session(self):
        session = self._session_factory()
        try:
            yield session
        finally:
            session.close()


@pytest.fixture
def repo(tmp_path):
    return CapitalRegimeRepository(db_manager=_StubDB(f"sqlite:///{tmp_path/'cache.db'}"))


def _metric(metric_id: str, layer: str, value: float) -> dict:
    return {
        "id": metric_id,
        "name": f"name-{metric_id}",
        "layer": layer,
        "value": value,
        "unit": "%",
        "data_status": "ok",
        "implementation_status": "implemented",
        "as_of": "2026-12-16",
        "source": "fixture",
        "evidence": "B",
        "is_derived": False,
        "source_family": "fixture",
        "formula": "raw",
        "detail": {},
        "note": None,
    }


def _payload(as_of: str = "2026-12-16", generated_at: str = "2026-12-16T20:00:00", e6: float = 3.0) -> dict:
    summary = {
        "layer": "env",
        "total": 1,
        "data_status_count": {"ok": 1},
        "implementation_status_count": {"implemented": 1},
        "coverage_manifest": {"numerator": 1, "denominator": 1},
        "coverage_effective": {"numerator": 1, "denominator": 1},
    }
    return {
        "as_of": as_of,
        "generated_at": generated_at,
        "layers": {"env": [_metric("E6", "env", e6)], "struct": [], "vol": []},
        "summaries": {"env": summary},
        "notes": ["fixture"],
    }


class _FakeService:
    calls: list[str | None] = []

    def __init__(self, *, as_of=None):
        self.as_of = as_of

    def build_snapshot(self, layers=None):
        _FakeService.calls.append(self.as_of)

        class _Snapshot:
            as_of = "2026-12-16"
            generated_at = "2026-12-16T21:00:00"

            def to_dict(self_inner):
                return _payload(e6=9.0)

        return _Snapshot()


def test_save_then_load_roundtrip(repo):
    repo.save(payload=_payload(), generated_at="2026-12-16T20:00:00", as_of="2026-12-16")

    loaded = repo.load()
    assert loaded is not None
    assert loaded["layers"]["env"][0]["id"] == "E6"
    assert repo.latest_snapshot_date() == date(2026, 12, 16)


def test_same_day_refresh_overwrites_single_row(repo):
    repo.save(payload=_payload(e6=3.0), generated_at="2026-12-16T20:00:00", as_of="2026-12-16")
    repo.save(payload=_payload(e6=41.0), generated_at="2026-12-16T21:00:00", as_of="2026-12-16")

    loaded = repo.load()
    assert loaded is not None
    assert loaded["layers"]["env"][0]["value"] == 41.0

    with repo.db.get_session() as session:
        total = session.execute(select(func.count()).select_from(CapitalRegimeSnapshotRecord)).scalar_one()
    assert total == 1


def test_load_specific_date_returns_none_when_absent(repo):
    repo.save(payload=_payload(), generated_at="2026-12-16T20:00:00", as_of="2026-12-16")
    assert repo.load(as_of="2026-12-01") is None


def test_endpoint_serves_cache_without_calling_upstream(monkeypatch, repo):
    repo.save(payload=_payload(e6=3.0), generated_at="2026-12-16T20:00:00", as_of="2026-12-16")

    monkeypatch.setattr(endpoint, "load_persisted_snapshot", lambda as_of=None: repo.load(as_of=as_of))
    monkeypatch.setattr(endpoint, "persist_snapshot", lambda snapshot: pytest.fail("缓存命中时不应落库"))
    monkeypatch.setattr(endpoint, "CapitalRegimeService", _FakeService)
    _FakeService.calls = []

    response = endpoint.get_capital_regime(date=None, layers=None, refresh=False)

    assert _FakeService.calls == []
    assert response.served_from == "db"
    assert response.layers["env"][0].value == 3.0


def test_endpoint_builds_and_persists_when_cache_missing(monkeypatch):
    written: list[dict] = []

    monkeypatch.setattr(endpoint, "load_persisted_snapshot", lambda as_of=None: None)
    monkeypatch.setattr(endpoint, "persist_snapshot", lambda snapshot: written.append(snapshot.to_dict()))
    monkeypatch.setattr(endpoint, "CapitalRegimeService", _FakeService)
    _FakeService.calls = []

    response = endpoint.get_capital_regime(date=None, layers=None, refresh=False)

    assert response.served_from == "fresh"
    assert _FakeService.calls == [None]
    assert len(written) == 1


def test_refresh_bypasses_cache_and_overwrites(monkeypatch):
    written: list[dict] = []
    cached = _payload(e6=3.0)

    monkeypatch.setattr(endpoint, "load_persisted_snapshot", lambda as_of=None: cached)
    monkeypatch.setattr(endpoint, "persist_snapshot", lambda snapshot: written.append(snapshot.to_dict()))
    monkeypatch.setattr(endpoint, "CapitalRegimeService", _FakeService)
    _FakeService.calls = []

    response = endpoint.get_capital_regime(date=None, layers=None, refresh=True)

    assert response.served_from == "fresh"
    assert response.layers["env"][0].value == 9.0
    assert len(written) == 1


def test_partial_layer_request_is_not_persisted(monkeypatch):
    written: list[dict] = []

    monkeypatch.setattr(endpoint, "load_persisted_snapshot", lambda as_of=None: None)
    monkeypatch.setattr(endpoint, "persist_snapshot", lambda snapshot: written.append(snapshot.to_dict()))
    monkeypatch.setattr(endpoint, "CapitalRegimeService", _FakeService)
    _FakeService.calls = []

    response = endpoint.get_capital_regime(date=None, layers="struct", refresh=True)

    assert response.served_from == "fresh"
    assert written == []


def test_cached_payload_is_filtered_by_layer(monkeypatch, repo):
    repo.save(payload=_payload(), generated_at="2026-12-16T20:00:00", as_of="2026-12-16")
    monkeypatch.setattr(endpoint, "load_persisted_snapshot", lambda as_of=None: repo.load(as_of=as_of))
    monkeypatch.setattr(endpoint, "CapitalRegimeService", _FakeService)

    response = endpoint.get_capital_regime(date=None, layers="vol", refresh=False)

    assert "vol" in response.layers
    assert "env" not in response.layers
    assert response.served_from == "db"