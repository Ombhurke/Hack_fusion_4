"""Tests confirming O14 Supervisor endpoints are removed and Officer review enforces 3-role RBAC."""

from __future__ import annotations

import importlib
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.main import create_app


class _FakeCursor:
    def __init__(
        self, responses: list[object], executed: list[tuple[str, object]] | None = None
    ) -> None:
        self._responses = responses
        self._current: object = None
        self._executed = executed if executed is not None else []

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, sql: str, params: object = None) -> None:
        self._executed.append((sql, params))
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
        self.executed: list[tuple[str, object]] = []

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self._responses, self.executed)

    def execute(self, sql: str, params: object = None) -> _FakeCursor:
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    @contextmanager
    def transaction(self) -> Iterator[None]:
        yield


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


def test_o14_supervisor_routes_and_module_removed() -> None:
    """Removed supervisor_review module and routes must stay absent (404)."""
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("app.features.supervisor_review.router")

    client = _client(uuid.uuid4())
    assert client.get("/api/v1/supervisor/review-queue").status_code == 404
    assert (
        client.post(
            "/api/v1/supervisor/grievances/LS-2026-S1/decision",
            json={"decision": "APPROVE_RESOLUTION", "decision_note": "Test"},
        ).status_code
        == 404
    )


def test_o14_removed_supervisor_role_and_citizens_cannot_resolve() -> None:
    """Callers without active officer/admin rows (including deprecated supervisor) get 403."""
    actor_id = uuid.uuid4()
    client = _client(actor_id)

    @contextmanager
    def _empty_staff_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        # Real SQL WHERE role IN ('officer', 'admin') excludes citizen & removed 'supervisor'
        yield _FakeConnection([[]])

    with patch("app.features.status_transitions.service.open_rls_transaction", _empty_staff_rls):
        res = client.post(
            "/api/v1/officer/grievances/LS-2026-REV1/status",
            json={"to_status": "RESOLVED", "reason_code": "OFFICER_VERIFIED"},
        )
    assert res.status_code == 403


def test_o14_authorized_officer_approves_resolution_into_resolved() -> None:
    """Authorized officer commits RESOLUTION_PENDING_REVIEW -> RESOLVED via O3 transitions."""
    actor_id = uuid.uuid4()
    gid = uuid.uuid4()
    hist_id = uuid.uuid4()
    audit_id = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)
    recorded: list[_FakeConnection] = []

    @contextmanager
    def _approve_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        conn = _FakeConnection(
            [
                [("officer",)],
                (gid, "LS-2026-REV1", "RESOLUTION_PENDING_REVIEW", 3, False, None, None),
                (4, now),
                (hist_id,),
                (audit_id,),
            ]
        )
        recorded.append(conn)
        yield conn

    with patch("app.features.status_transitions.service.open_rls_transaction", _approve_rls):
        res = client.post(
            "/api/v1/officer/grievances/LS-2026-REV1/status",
            json={
                "to_status": "RESOLVED",
                "reason_code": "OFFICER_VERIFIED",
                "safe_note": "Site photo verified.",
                "expected_version": 3,
            },
        )
    assert res.status_code == 200
    body = res.json()
    assert body["to_status"] == "RESOLVED"
    assert body["status_history_id"] == str(hist_id)
    audit_calls = [call for call in recorded[0].executed if "app.append_audit_event" in call[0]]
    assert len(audit_calls) == 1
    assert audit_calls[0][1][:5] == (
        gid,
        "officer",
        "grievance.status_transition",
        "app.grievances",
        str(gid),
    )
