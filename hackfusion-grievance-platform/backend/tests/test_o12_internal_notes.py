"""Tests for O12 Private Internal Officer Notes."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import patch

from fastapi.testclient import TestClient
from psycopg import errors

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.main import create_app


class _FakeCursor:
    def __init__(self, responses: list[object]) -> None:
        self._responses = responses
        self._current: object = None

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, _sql: str, _params: object = None) -> None:
        if self._responses:
            nxt = self._responses.pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            self._current = nxt
        else:
            self._current = []

    def fetchall(self) -> list[tuple[object, ...]]:
        return self._current if isinstance(self._current, list) else []

    def fetchone(self) -> tuple[object, ...] | None:
        return self._current if isinstance(self._current, tuple) else None


class _FakeConnection:
    def __init__(self, responses: list[object]) -> None:
        self._responses = list(responses)

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self._responses)


def _client(actor_id: uuid.UUID) -> TestClient:
    app = create_app(
        Settings(
            app_env="test",
            supabase_url="https://example.supabase.co",
            supabase_project_ref="example",
        )
    )
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
        user_id=actor_id,
        email="officer@nanded.gov.in",
    )
    return TestClient(app)


def test_o12_rejects_unauthenticated_and_non_staff() -> None:
    """Reject 401 anon and 403 non-staff citizen callers."""
    anon = TestClient(
        create_app(
            Settings(
                app_env="test",
                supabase_url="https://example.supabase.co",
                supabase_project_ref="example",
            )
        )
    )
    assert anon.get("/api/v1/officer/grievances/LS-2026-1/internal-notes").status_code == 401

    client = _client(uuid.uuid4())

    @contextmanager
    def _citizen_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection([[]])

    with patch("app.features.internal_notes.service.open_rls_transaction", _citizen_rls):
        assert client.get("/api/v1/officer/grievances/LS-2026-1/internal-notes").status_code == 403


def test_o12_graceful_migration_pending_when_table_missing() -> None:
    """GET falls back cleanly to migration_pending when table is not yet created."""
    actor_id = uuid.uuid4()
    gid = uuid.uuid4()
    client = _client(actor_id)

    @contextmanager
    def _pending_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [("officer",)],
                (gid, "LS-2026-N12"),
                (),  # SAVEPOINT
                errors.UndefinedTable("relation app.grievance_internal_notes does not exist"),
                (),  # ROLLBACK TO SAVEPOINT
            ]
        )

    with patch("app.features.internal_notes.service.open_rls_transaction", _pending_rls):
        res = client.get("/api/v1/officer/grievances/LS-2026-N12/internal-notes")

    assert res.status_code == 200
    assert res.json()["storage_mode"] == "migration_pending"
    assert res.json()["items"] == []


def test_o12_create_and_read_internal_notes() -> None:
    """Staff can create and read internal-only notes hidden from citizens."""
    actor_id = uuid.uuid4()
    gid = uuid.uuid4()
    note_id = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)

    @contextmanager
    def _write_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [("officer",)],
                (gid, "LS-2026-N12"),
                (),  # SAVEPOINT
                (note_id, now),
                (),  # audit_events
                (),  # RELEASE SAVEPOINT
            ]
        )

    with patch("app.features.internal_notes.service.open_rls_transaction", _write_rls):
        res_post = client.post(
            "/api/v1/officer/grievances/LS-2026-N12/internal-notes",
            json={
                "note_type": "INVESTIGATION",
                "note_body": "Contractor site inspection scheduled tomorrow at 09:00.",
            },
        )
    assert res_post.status_code == 201
    assert res_post.json()["is_internal_only"] is True
    assert res_post.json()["note_type"] == "INVESTIGATION"

    @contextmanager
    def _read_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [("supervisor",)],
                (gid, "LS-2026-N12"),
                (),  # SAVEPOINT
                [(note_id, gid, actor_id, "INVESTIGATION", "Contractor check", now)],
                (),  # RELEASE
            ]
        )

    with patch("app.features.internal_notes.service.open_rls_transaction", _read_rls):
        res_get = client.get("/api/v1/officer/grievances/LS-2026-N12/internal-notes")
    assert res_get.status_code == 200
    assert len(res_get.json()["items"]) == 1
