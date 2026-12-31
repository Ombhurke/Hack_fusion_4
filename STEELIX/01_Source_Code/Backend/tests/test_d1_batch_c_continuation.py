"""D1 Batch C continuation tests:
- Authoritative role & cross-department promotion refusal
- InvestigationContinuationService idempotency across D1/D2/D3 event triggers
- Hybrid history.search wiring in tools.py
- Additive migration SQL integrity checks (memory, feedback, scan cursor, RLS)
- Live isolated playground RBAC refusal for non-admins
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.features.department_ai.agent_ops_routes import (
    PlaygroundPreviewRequest,
    PromoteFeedbackRequest,
    promote_agent_feedback,
    run_live_isolated_playground,
)
from app.features.department_ai.continuation_service import (
    ContinuationEvent,
    InvestigationContinuationService,
)
from app.features.department_ai.operations_schemas import (
    ConnectorHealthSummary,
    EmployeeOperationsItem,
    KnowledgeHealthSummary,
    OperationsDashboardResponse,
    QueueHealthSummary,
)


class _DeptScopedOpsSvc:
    def __init__(self, scope: str, dept_code: str | None = None) -> None:
        self._scope = scope
        self._dept_code = dept_code

    def get_dashboard(self, _actor: Any, department_id: Any = None) -> OperationsDashboardResponse:
        _ = department_id
        emps = (
            [
                EmployeeOperationsItem(
                    department_id=uuid.uuid4(),
                    source_department_id=self._dept_code,
                    department_name="Dept",
                    employee_name="Bot",
                    status="active",
                )
            ]
            if self._dept_code
            else []
        )
        return OperationsDashboardResponse(
            scope=self._scope,  # type: ignore[arg-type]
            queue_health=QueueHealthSummary(status="healthy"),
            knowledge_health=KnowledgeHealthSummary(status="healthy"),
            connector_health=ConnectorHealthSummary(),
            employees=emps,
        )


def test_promote_feedback_blocks_cross_department_supervisor() -> None:
    from unittest.mock import patch

    sup = AuthenticatedCitizen(user_id=uuid.uuid4(), email="sup@d001.gov.in")
    with (
        patch(
            "app.features.department_ai.agent_ops_routes._resolve_authoritative_feedback_role",
            return_value=None,
        ),
        pytest.raises(HTTPException) as exc,
    ):
        promote_agent_feedback(
            feedback_id="fb-nonexistent",
            payload=PromoteFeedbackRequest(department_id="D002"),
            actor=sup,
        )
    assert exc.value.status_code == 403


def test_live_playground_blocks_non_admin() -> None:
    officer = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@d002.gov.in")
    with pytest.raises(HTTPException) as exc:
        run_live_isolated_playground(
            payload=PlaygroundPreviewRequest(
                department_code="D002",
                synthetic_complaint="Low water pressure near school",
            ),
            actor=officer,
            ops_svc=_DeptScopedOpsSvc(scope="department_staff", dept_code="D002"),  # type: ignore[arg-type]
        )
    assert exc.value.status_code == 403


def test_continuation_service_handles_triggers_idempotently() -> None:
    svc = InvestigationContinuationService()
    ev = ContinuationEvent(
        event_id="evt-100",
        grievance_id="g-100",
        trigger="new_evidence",
        previous_version=1,
        current_version=2,
        previous_revision=1,
        completed_tool_ids=("case.get", "status.propose"),
        consequential_tool_ids=("status.propose",),
    )
    dec1, is_new1 = svc.handle_event(ev)
    assert is_new1 is True
    assert dec1.should_continue is True
    assert "status.propose" in dec1.reuse_completed_tools
    assert "case.get" in dec1.invalidate_completed_tools

    dec2, is_new2 = svc.handle_event(ev)
    assert is_new2 is False
    assert dec2.checkpoint_digest == dec1.checkpoint_digest


def test_tools_wires_hybrid_historical_search() -> None:
    tools_src = Path("app/features/department_ai/tools.py").read_text(encoding="utf-8")
    assert "search_historical_grievances_hybrid" in tools_src


def test_additive_migration_defines_rls_and_tables() -> None:
    mig = (
        Path(__file__).resolve().parents[2]
        / "supabase"
        / "migrations"
        / "20261222000100_d1_agent_memory_and_feedback.sql"
    )
    sql = mig.read_text(encoding="utf-8")
    assert "app.agent_memory_records" in sql
    assert "app.agent_feedback_records" in sql
    assert "app.proactive_scan_state" in sql
    assert "FORCE ROW LEVEL SECURITY" in sql
    assert "chk_agent_memory_unverified_not_approved" in sql
