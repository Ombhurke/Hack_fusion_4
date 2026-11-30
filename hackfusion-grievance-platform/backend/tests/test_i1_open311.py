"""Tests for I1 Open311 GeoReport v2 Integration Adapter."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.main import create_app


def _make_client(user_id: uuid.UUID | None = None) -> TestClient:
    app = create_app(
        Settings(
            app_env="test",
            supabase_url="https://example.supabase.co",
            supabase_project_ref="example",
        )
    )
    if user_id is not None:
        app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
            user_id=user_id,
            email="partner@open311.org",
        )
    return TestClient(app)


def test_i1_get_services_returns_catalog() -> None:
    client = _make_client()
    res = client.get("/api/v1/open311/services.json")
    assert res.status_code == 200
    services = res.json()
    assert len(services) >= 4
    codes = [s["service_code"] for s in services]
    assert "ROAD_POTHOLE" in codes
    assert "WATER_LEAK" in codes


def test_i1_unauthenticated_request_creation_rejected_401() -> None:
    client = _make_client()
    res = client.post(
        "/api/v1/open311/requests.json",
        json={"service_code": "ROAD_POTHOLE", "description": "Large pothole on highway"},
    )
    assert res.status_code == 401


def test_i1_create_request_success() -> None:
    user_id = uuid.uuid4()
    client = _make_client(user_id)

    class _FakeCursor:
        def __enter__(self) -> _FakeCursor:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, sql: str, params: object = None) -> None:
            return None

    class _FakeConn:
        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

    @contextmanager
    def _fake_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConn]:
        yield _FakeConn()

    with patch("app.features.open311.service.open_rls_transaction", _fake_rls):
        res = client.post(
            "/api/v1/open311/requests.json",
            json={
                "service_code": "ROAD_POTHOLE",
                "description": "Deep asphalt trench near railway crossing",
                "address_string": "Railway Station Road, Nanded",
                "lat": 19.155,
                "long": 77.315,
            },
        )

    assert res.status_code == 200
    data = res.json()
    assert isinstance(data, list)
    assert len(data) == 1
    assert data[0]["service_request_id"].startswith("311-")
    assert "accepted" in data[0]["service_notice"].lower()


def test_i1_unknown_service_code_rejected_400() -> None:
    user_id = uuid.uuid4()
    client = _make_client(user_id)

    res = client.post(
        "/api/v1/open311/requests.json",
        json={
            "service_code": "ALIEN_INVASION",
            "description": "Flying saucer landed in municipal park",
        },
    )
    assert res.status_code == 400
    assert "unknown service_code" in res.json()["detail"].lower()


def test_i1_get_request_status_open_and_closed() -> None:
    user_id = uuid.uuid4()
    client = _make_client(user_id)
    now = datetime.now(UTC)

    mock_row = (
        uuid.uuid4(),
        "311-TEST9999",
        "Pothole and Road Damage at Main St",
        "Deep hole in left lane",
        "IN_PROGRESS",
        "Roads & Bridges",
        "Main St, Nanded",
        "Public Works Department",
        now,
        now,
    )

    class _FakeCursor:
        def __enter__(self) -> _FakeCursor:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, sql: str, params: object = None) -> None:
            return None

        def fetchone(self) -> tuple[object, ...] | None:
            return mock_row

    class _FakeConn:
        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

    @contextmanager
    def _fake_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConn]:
        yield _FakeConn()

    with patch("app.features.open311.service.open_rls_transaction", _fake_rls):
        res = client.get("/api/v1/open311/requests/311-TEST9999.json")

    assert res.status_code == 200
    data = res.json()
    assert data["service_request_id"] == "311-TEST9999"
    assert data["status"] == "open"
    assert data["agency_responsible"] == "Public Works Department"


def test_i1_not_found_returns_404() -> None:
    user_id = uuid.uuid4()
    client = _make_client(user_id)

    class _FakeCursor:
        def __enter__(self) -> _FakeCursor:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, sql: str, params: object = None) -> None:
            return None

        def fetchone(self) -> tuple[object, ...] | None:
            return None

    class _FakeConn:
        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

    @contextmanager
    def _fake_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConn]:
        yield _FakeConn()

    with patch("app.features.open311.service.open_rls_transaction", _fake_rls):
        res = client.get("/api/v1/open311/requests/311-NONEXIST.json")
    assert res.status_code == 404
