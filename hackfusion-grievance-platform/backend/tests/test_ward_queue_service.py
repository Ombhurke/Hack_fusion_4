"""Unit tests for Group 1 Live Ward Queue service."""

from __future__ import annotations

from app.services.ward_queue_service import (
    WardQueueStatusResponse,
    _derive_processing_stage,
)


def test_derive_processing_stage_covers_core_lifecycle() -> None:
    assert _derive_processing_stage("RECEIVED", None) == "Received and queued for triage"
    assert _derive_processing_stage("UNDER_REVIEW", None) == "Under officer review"
    assert _derive_processing_stage("ASSIGNED", None) == "Assigned to department officer"
    assert _derive_processing_stage("IN_PROGRESS", None) == "Department action in progress"
    assert (
        _derive_processing_stage("IN_PROGRESS", "Contractor confirmed availability")
        == "Contractor confirmed availability"
    )
    assert (
        _derive_processing_stage("IN_PROGRESS", "Work started")
        == "Field work in progress"
    )
    assert (
        _derive_processing_stage("RESOLVED", None)
        == "Resolution recorded — awaiting citizen review"
    )
    assert _derive_processing_stage("REOPENED", None) == "Reopened for further department review"
    assert _derive_processing_stage("CLOSED", None) == "Closed"


def test_queue_status_response_never_fabricates_defaults() -> None:
    resp = WardQueueStatusResponse(
        grievance_id="00000000-0000-0000-0000-000000000001",
        tracking_ref="LS-2026-TEST01",
        canonical_status="RECEIVED",
        status_label="Received",
        processing_stage="Received and queued for triage",
        department_name="Water Supply Department",
    )
    assert resp.queue_available is False
    assert resp.queue_position is None
    assert resp.total_in_ward_queue is None
    assert resp.contractor_status is None
    assert resp.expected_visit_window is None


def test_ward_queue_uses_real_schema_columns_and_rejects_non_owner(monkeypatch) -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    import pytest
    from fastapi import HTTPException

    from app.core.auth import AuthenticatedCitizen
    from app.core.config import Settings
    from app.services import ward_queue_service as wq

    owner_id = uuid4()
    other_id = uuid4()
    gid = uuid4()
    dept_id = uuid4()
    jur_id = uuid4()
    queries: list[str] = []

    class _FakeRes:
        def __init__(self, row):
            self._row = row

        def fetchone(self):
            return self._row

    class _RlsConn:
        def __init__(self, uid):
            self.uid = uid

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=()):
            q = " ".join(sql.split())
            queries.append(q)
            assert "canonical_status" not in q
            if "FROM app.grievances g" in q:
                if params[1] != owner_id:
                    return _FakeRes(None)
                return _FakeRes(
                    (gid, "LS-2026-CA9F0DFD", "IN_PROGRESS", dept_id, "Sanitation", jur_id, "Nanded", datetime.now(UTC), None, False)
                )
            if "FROM app.grievance_status_history" in q:
                return _FakeRes(("Work order approved", "APPROVED", datetime.now(UTC)))
            raise AssertionError(f"Unexpected RLS SQL: {q}")

    class _SvcConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=()):
            q = " ".join(sql.split())
            queries.append(q)
            assert "canonical_status" not in q
            if "COUNT(*) FILTER" in q:
                return _FakeRes((2, 5))
            if "FROM app.field_work_tasks" in q:
                assert "workflow_state" in q and "promised_completion_at" in q
                assert "due_at" not in q
                return _FakeRes(("AWAITING_RESPONSE", None))
            raise AssertionError(f"Unexpected service SQL: {q}")

    monkeypatch.setattr(wq, "open_rls_transaction", lambda uid, settings=None: _RlsConn(uid))
    monkeypatch.setattr(wq, "open_backend_service_transaction", lambda settings: _SvcConn())

    cfg = Settings(database_url="postgresql://u:p@localhost:5432/db")

    # Non-owner is denied with 404 (no existence or queue leak).
    with pytest.raises(HTTPException) as exc:
        wq.get_citizen_ward_queue_status(AuthenticatedCitizen(user_id=other_id, email="x@example.com"), "LS-2026-CA9F0DFD", cfg)
    assert exc.value.status_code == 404

    # Owner gets real aggregate + safe workflow_state + NO fabricated visit ETA from due_at.
    out = wq.get_citizen_ward_queue_status(AuthenticatedCitizen(user_id=owner_id, email="owner@example.com"), "LS-2026-CA9F0DFD", cfg)
    assert out.canonical_status == "IN_PROGRESS"
    assert out.queue_available is True
    assert out.queue_position == 2
    assert out.total_in_ward_queue == 5
    assert out.contractor_status == "Awaiting field team response"
    assert out.expected_visit_window is None
