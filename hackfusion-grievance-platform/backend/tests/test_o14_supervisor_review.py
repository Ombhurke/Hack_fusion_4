"""Tests for O14 Supervisor Review Queue & Decision Controls."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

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
        self._current = self._responses.pop(0) if self._responses else []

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
        email="supervisor@nanded.gov.in",
    )
    return TestClient(app)


def test_o14_rejects_unauthenticated_and_plain_officer() -> None:
    """Reject 401 anon and strictly deny 403 for plain officer/citizen callers."""
    anon = TestClient(
        create_app(
            Settings(
                app_env="test",
                supabase_url="https://example.supabase.co",
                supabase_project_ref="example",
            )
        )
    )
    assert anon.get("/api/v1/supervisor/review-queue").status_code == 401

    client = _client(uuid.uuid4())

    @contextmanager
    def _plain_officer_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        # Supervisor role lookup returns empty for plain officer or citizen
        yield _FakeConnection([[]])

    with patch("app.features.supervisor_review.service.open_rls_transaction", _plain_officer_rls):
        assert client.get("/api/v1/supervisor/review-queue").status_code == 403
        assert (
            client.post(
                "/api/v1/supervisor/grievances/LS-2026-S1/decision",
                json={"decision": "APPROVE_RESOLUTION", "decision_note": "Verified fix"},
            ).status_code
            == 403
        )


def test_o14_supervisor_queue_and_approve_decision() -> None:
    """Supervisor views pending queue and approves resolution into RESOLVED."""
    actor_id = uuid.uuid4()
    gid = uuid.uuid4()
    dept_id = uuid.uuid4()
    hist_id = uuid.uuid4()
    now = datetime.now(UTC)
    client = _client(actor_id)

    @contextmanager
    def _queue_rls(_uid: uuid.UUID, settings: Settings | None = None) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [("supervisor",)],
                (1,),
                [
                    (
                        gid,
                        "LS-2026-REV1",
                        "Substation transformer repaired",
                        "RESOLUTION_PENDING_REVIEW",
                        "HIGH",
                        3,
                        dept_id,
                        "Electricity",
                        "Nanded",
                        uuid.uuid4(),
                        now + timedelta(days=1),
                        now,
                    )
                ],
            ]
        )

    with patch("app.features.supervisor_review.service.open_rls_transaction", _queue_rls):
        res_q = client.get("/api/v1/supervisor/review-queue?filter_mode=pending_review")

    assert res_q.status_code == 200
    assert res_q.json()["total"] == 1
    assert res_q.json()["items"][0]["tracking_ref"] == "LS-2026-REV1"

    @contextmanager
    def _approve_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [
                [("supervisor",)],
                (gid, "LS-2026-REV1", "RESOLUTION_PENDING_REVIEW", 3, None, None),
                (now,),
                (hist_id,),
                (),
            ]
        )

    with patch("app.features.supervisor_review.service.open_rls_transaction", _approve_rls):
        res_d = client.post(
            "/api/v1/supervisor/grievances/LS-2026-REV1/decision",
            json={
                "decision": "APPROVE_RESOLUTION",
                "decision_note": "Site photo & citizen callback verified.",
                "expected_version": 3,
            },
        )

    assert res_d.status_code == 200
    body = res_d.json()
    assert body["to_status"] == "RESOLVED"
    assert body["status_history_id"] == str(hist_id)


def test_o14_decision_version_conflict_and_invalid_state() -> None:
    """Reject stale version with 409 and invalid transition state with 422."""
    actor_id = uuid.uuid4()
    gid = uuid.uuid4()
    client = _client(actor_id)

    @contextmanager
    def _conflict_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection(
            [[("supervisor",)], (gid, "LS-2026-REV2", "RESOLUTION_PENDING_REVIEW", 5, None, None)]
        )

    with patch("app.features.supervisor_review.service.open_rls_transaction", _conflict_rls):
        assert (
            client.post(
                "/api/v1/supervisor/grievances/LS-2026-REV2/decision",
                json={
                    "decision": "APPROVE_RESOLUTION",
                    "decision_note": "Verified outcome",
                    "expected_version": 2,
                },
            ).status_code
            == 409
        )

    @contextmanager
    def _bad_state_rls(
        _uid: uuid.UUID, settings: Settings | None = None
    ) -> Iterator[_FakeConnection]:
        yield _FakeConnection([[("admin",)], (gid, "LS-2026-REV3", "CLOSED", 5, None, None)])

    with patch("app.features.supervisor_review.service.open_rls_transaction", _bad_state_rls):
        assert (
            client.post(
                "/api/v1/supervisor/grievances/LS-2026-REV3/decision",
                json={"decision": "RETURN_TO_OFFICER", "decision_note": "Rework requested"},
            ).status_code
            == 422
        )
