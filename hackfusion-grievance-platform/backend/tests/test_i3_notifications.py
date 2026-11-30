"""Tests for I3 Email Notification Outbox, Retry, and Suppression."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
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
            email="system@nanded.gov.in",
        )
    return TestClient(app)


def test_i3_unauthenticated_request_rejected_401() -> None:
    client = _make_client()
    res = client.get("/api/v1/notifications/outbox")
    assert res.status_code == 401


def test_i3_enqueue_notification_returns_pending() -> None:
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
            return None  # not suppressed

    class _FakeConn:
        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

    @contextmanager
    def _fake_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConn]:
        yield _FakeConn()

    with patch("app.features.notifications.service.open_rls_transaction", _fake_rls):
        res = client.post(
            "/api/v1/notifications/enqueue",
            json={
                "recipient_email": "citizen@example.gov.in",
                "subject": "Grievance LS-2026-001 Updated",
                "body_text": "Your water pipeline issue has been assigned to an officer.",
                "idempotency_key": "IDEM-NOTIF-0001",
            },
        )

    assert res.status_code == 200
    data = res.json()
    assert data["recipient_email"] == "citizen@example.gov.in"
    assert data["status"] == "PENDING"
    assert data["retry_count"] == 0


def test_i3_suppressed_email_enqueues_as_suppressed() -> None:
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
            return (1,)  # Is suppressed

    class _FakeConn:
        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

    @contextmanager
    def _fake_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConn]:
        yield _FakeConn()

    with patch("app.features.notifications.service.open_rls_transaction", _fake_rls):
        res = client.post(
            "/api/v1/notifications/enqueue",
            json={
                "recipient_email": "bounced@example.gov.in",
                "subject": "Notification",
                "body_text": "Update",
                "idempotency_key": "IDEM-SUPPRESSED-0002",
            },
        )

    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "SUPPRESSED"


def test_i3_dispatch_outbox_batch() -> None:
    user_id = uuid.uuid4()
    client = _make_client(user_id)

    class _FakeCursor:
        def __init__(self) -> None:
            self._step = 0

        def __enter__(self) -> _FakeCursor:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, sql: str, params: object = None) -> None:
            return None

        def fetchall(self) -> list[tuple[object, ...]]:
            return [
                (uuid.uuid4(), "valid@nanded.gov.in", 0, 5),
                (uuid.uuid4(), "fail_transport@nanded.gov.in", 0, 5),
            ]

        def fetchone(self) -> tuple[object, ...] | None:
            return None  # not suppressed

    class _FakeConn:
        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

    @contextmanager
    def _fake_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConn]:
        yield _FakeConn()

    with patch("app.features.notifications.service.open_rls_transaction", _fake_rls):
        res = client.post("/api/v1/notifications/dispatch-outbox")

    assert res.status_code == 200
    data = res.json()
    assert data["dispatched_count"] == 1
    assert data["failed_count"] == 1


def test_i3_add_suppression_entry() -> None:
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

    with patch("app.features.notifications.service.open_rls_transaction", _fake_rls):
        res = client.post(
            "/api/v1/notifications/suppress",
            json={"email": "unsub@example.com", "reason": "User unsubscribed from notifications"},
        )

    assert res.status_code == 200
    data = res.json()
    assert data["email"] == "unsub@example.com"
    assert data["is_suppressed"] is True
