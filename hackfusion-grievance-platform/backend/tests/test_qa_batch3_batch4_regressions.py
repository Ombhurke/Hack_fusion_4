"""Regression tests for Adversarial QA Sprint Batches 3 & 4 (Families 6-10)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.features.ai_case.copilot_service import (
    CopilotBriefRequest,
    authorize_copilot_case_context,
)
from app.features.department_ai.incident_repository import PostgresIncidentRepository
from app.features.department_ai.tools import _OPEN_CASE_STATUSES
from app.main import create_app
from app.services.report_export_service import neutralize_formula_injection


def test_f8_07_open_case_statuses_cover_canonical_workflow() -> None:
    for required in (
        "SUBMITTED",
        "TRIAGE_PENDING",
        "NEEDS_CLARIFICATION",
        "ASSIGNED",
        "IN_PROGRESS",
        "RESOLUTION_PENDING_REVIEW",
        "REOPENED",
    ):
        assert required in _OPEN_CASE_STATUSES
    assert "TRIAGED" not in _OPEN_CASE_STATUSES
    assert "ESCALATED" not in _OPEN_CASE_STATUSES


def test_f8_02_decide_incident_link_requires_officer_or_admin_and_passes_actor_id() -> None:
    repo = PostgresIncidentRepository(Settings(database_url="postgresql://synthetic/test"))
    actor_id = uuid.uuid4()
    link_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    g_id = uuid.uuid4()

    calls: list[dict] = []

    class _FakeRes:
        def __init__(self, row=None) -> None:
            self._row = row

        def fetchone(self):
            return self._row

    class _FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def execute(self, sql: str, params=None):
            if "FROM app.incident_grievance_links" in sql and "JOIN app.incidents" in sql:
                return _FakeRes((dept_id, g_id, "PROPOSED"))
            if "is_platform_admin" in sql:
                return _FakeRes((False,))
            if "FROM app.staff_assignments" in sql:
                calls.append({"sql": sql, "params": params})
                # Confirm 3-role policy: supervisor excluded, expires_at checked
                assert "expires_at IS NULL OR expires_at > now()" in sql
                assert "supervisor" not in params[1]
                assert set(params[1]) == {"officer", "admin"}
                return _FakeRes((1,))
            return _FakeRes((link_id,))

    captured_kwargs: list[dict] = []

    def _fake_service_tx(_settings, **kwargs):
        captured_kwargs.append(kwargs)
        return _FakeConn()

    with (
        patch(
            "app.features.department_ai.incident_repository.open_rls_transaction",
            return_value=_FakeConn(),
        ),
        patch(
            "app.features.department_ai.incident_repository.open_backend_service_transaction",
            side_effect=_fake_service_tx,
        ),
        patch.object(repo, "_row_to_link", return_value=object()),
    ):
        repo.decide_incident_link(actor_id, link_id, decision="approve", note="Confirmed.")

    assert calls, "Expected staff role verification query"
    assert captured_kwargs and captured_kwargs[0].get("actor_user_id") == actor_id


def test_f8_04_copilot_blocks_dept_scoped_admin_on_identity_hiding_case() -> None:
    actor_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    jur_id = uuid.uuid4()
    g_id = uuid.uuid4()

    class _Cur:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def execute(self, _sql, _params=None):
            return None

        def fetchone(self):
            return (
                g_id,
                uuid.uuid4(),
                dept_id,
                "D001",
                "Public Works Department",
                jur_id,
                False,  # is_sensitive
                True,  # identity_hiding!
            )

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def cursor(self):
            return _Cur()

    dept_admin_scope = SimpleNamespace(
        assignment_id=uuid.uuid4(),
        role="admin",
        department_id=dept_id,
        department_code="D001",
        department_name="Public Works Department",
        jurisdiction_id=None,
        jurisdiction_name=None,
        is_active=True,
    )
    import pytest
    from fastapi import HTTPException

    with (
        patch(
            "app.features.ai_case.copilot_service.open_rls_transaction",
            return_value=_Conn(),
        ),
        patch(
            "app.features.ai_case.copilot_service.resolve_staff_scopes",
            return_value=[dept_admin_scope],
        ),
    ):
        with pytest.raises(HTTPException) as exc_info:
            authorize_copilot_case_context(
                actor_id,
                CopilotBriefRequest(
                    grievance_id=str(g_id),
                    title="Confidential case",
                    description="Identity hidden complaint.",
                ),
                Settings(database_url="postgresql://synthetic/test"),
            )
    assert exc_info.value.status_code == 403


def test_f9_05_readiness_endpoint_reports_unconfigured_db_503() -> None:
    app = create_app(Settings(database_url=""))
    client = TestClient(app)
    r_live = client.get("/api/v1/health")
    assert r_live.status_code == 200
    assert r_live.json()["status"] == "ok"

    r_ready = client.get("/api/v1/ready")
    assert r_ready.status_code == 503
    assert r_ready.json()["status"] == "not_ready"
    assert r_ready.json()["database"] == "unconfigured"


def test_f10_09_export_formula_neutralization_handles_leading_whitespace_and_newlines() -> None:
    assert neutralize_formula_injection("=SUM(A1:A2)").startswith("'")
    assert neutralize_formula_injection("  =CMD|' /C calc'!A0").startswith("'")
    assert neutralize_formula_injection("\n+1+1").startswith("'")
    assert neutralize_formula_injection("\r@SUM(1,2)").startswith("'")
    assert neutralize_formula_injection("Normal civic text") == "Normal civic text"
