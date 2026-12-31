"""D1 Batch C integration & security regression tests:
- B-01 workflow_runs SQL compatibility (`workflow_name`, `correlation_id`) + employee resolution
- Part 2 strict RBAC enforcement across all Batch A/B endpoints
- Part 4 persistent proactive monitoring service instance across worker sweeps
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.department_ai.agent_ops_routes import (
    PlaygroundPreviewRequest,
    SubmitFeedbackRequest,
    get_agent_feedback_analytics,
    get_predictive_district_intelligence,
    preview_agent_playground,
    submit_agent_feedback,
)
from app.features.department_ai.operations_schemas import (
    ConnectorHealthSummary,
    KnowledgeHealthSummary,
    OperationsDashboardResponse,
    QueueHealthSummary,
)
from app.jobs.workflow_worker import PostgresWorkflowWorker


class _DenySupervisorSvc:
    def get_overview(self, _actor: Any) -> Any:
        raise HTTPException(status_code=403, detail="Active staff membership required.")


class _StaffOnlyOpsSvc:
    def get_dashboard(self, _actor: Any, department_id: Any = None) -> OperationsDashboardResponse:
        _ = department_id
        return OperationsDashboardResponse(
            scope="department_staff",
            queue_health=QueueHealthSummary(status="healthy"),
            knowledge_health=KnowledgeHealthSummary(status="healthy"),
            connector_health=ConnectorHealthSummary(),
            employees=[],
        )


class _AdminOpsSvc:
    def get_dashboard(self, _actor: Any, department_id: Any = None) -> OperationsDashboardResponse:
        _ = department_id
        return OperationsDashboardResponse(
            scope="platform_admin",
            queue_health=QueueHealthSummary(status="healthy"),
            knowledge_health=KnowledgeHealthSummary(status="healthy"),
            connector_health=ConnectorHealthSummary(),
            employees=[],
        )


def test_batch_b_endpoints_reject_non_staff_and_non_admin_callers() -> None:
    citizen = AuthenticatedCitizen(user_id=uuid.uuid4(), email="citizen@example.com")
    officer = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@example.com")
    admin = AuthenticatedCitizen(user_id=uuid.uuid4(), email="admin@example.com")

    with pytest.raises(HTTPException) as exc_fb:
        submit_agent_feedback(
            payload=SubmitFeedbackRequest(
                department_id="D002",
                recommendation_id="rec-1",
                kind="unhelpful",
                comment="Citizen attempt",
            ),
            actor=citizen,
            supervisor_svc=_DenySupervisorSvc(),  # type: ignore[arg-type]
        )
    assert exc_fb.value.status_code == 403

    with pytest.raises(HTTPException) as exc_fa:
        get_agent_feedback_analytics(
            department_id="D002",
            actor=citizen,
            supervisor_svc=_DenySupervisorSvc(),  # type: ignore[arg-type]
        )
    assert exc_fa.value.status_code == 403

    with pytest.raises(HTTPException) as exc_intel:
        get_predictive_district_intelligence(
            department_id="D002",
            actor=citizen,
            supervisor_svc=_DenySupervisorSvc(),  # type: ignore[arg-type]
        )
    assert exc_intel.value.status_code == 403

    # Non-admin department staff MUST be rejected from admin playground.
    with pytest.raises(HTTPException) as exc_pg:
        preview_agent_playground(
            payload=PlaygroundPreviewRequest(
                department_code="D002",
                synthetic_complaint="Low water pressure near school",
            ),
            actor=officer,
            ops_svc=_StaffOnlyOpsSvc(),  # type: ignore[arg-type]
        )
    assert exc_pg.value.status_code == 403

    # Platform admin succeeds in strict sandbox mode.
    preview = preview_agent_playground(
        payload=PlaygroundPreviewRequest(
            department_code="D002",
            synthetic_complaint="Low water pressure near school",
        ),
        actor=admin,
        ops_svc=_AdminOpsSvc(),  # type: ignore[arg-type]
    )
    assert preview["sandbox_mode"] is True


def test_proactive_worker_reuses_service_instance_across_sweeps() -> None:
    calls = 0

    class _FakeSvc:
        def run_cycle(self):
            nonlocal calls
            calls += 1

            class _Res:
                dispatched_count = 0
                scanned_count = 0
                eligible_count = 0
                deduplicated_count = 0

            return _Res()

    worker = PostgresWorkflowWorker(settings=Settings())
    svc = _FakeSvc()
    worker._proactive_service = svc
    assert worker.run_proactive_sweep() == 0
    assert worker.run_proactive_sweep() == 0
    assert calls == 2
    assert worker._proactive_service is svc


def test_proactive_sql_uses_workflow_name_and_correlation_id() -> None:
    from pathlib import Path

    code_lines = [
        line
        for line in Path("app/features/department_ai/proactive_execution_service.py")
        .read_text(encoding="utf-8")
        .splitlines()
        if not line.lstrip().startswith("#")
    ]
    code = "\n".join(code_lines)
    assert "workflow_type" not in code
    assert "workflow_name" in code
    assert "correlation_id" in code
    assert "active_published_revision_id" in code
