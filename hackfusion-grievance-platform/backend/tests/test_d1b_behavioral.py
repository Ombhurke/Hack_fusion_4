"""D1-B behavioral regression tests (no source-text grep assertions)."""

from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import patch

import psycopg.errors
import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.features.department_ai.agent_ops_routes import (
    PromoteFeedbackRequest,
    SubmitFeedbackRequest,
    get_agent_feedback_analytics,
    get_department_ai_readiness,
    promote_agent_feedback,
    submit_agent_feedback,
)
from app.features.department_ai.batch_b_services import run_safe_playground_preview
from app.features.department_ai.operations_schemas import (
    ConnectorHealthSummary,
    KnowledgeHealthSummary,
    OperationsDashboardResponse,
    QueueHealthSummary,
)
from app.features.department_ai.phase4_schemas import StaffSupervisorOverviewResponse


class _AllowSupSvc:
    def get_overview(self, _actor: Any) -> StaffSupervisorOverviewResponse:
        return StaffSupervisorOverviewResponse(
            work_items=[], assignments=[], approvals=[], execution_events=[]
        )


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


def test_d1_28_empty_permitted_tools_grants_zero_tools() -> None:
    res = run_safe_playground_preview(
        department_code="D002",
        employee_name="Water Bot",
        synthetic_complaint="Water pipeline leak near school",
        permitted_tools=[],
    )
    assert res["available_tools"] == []
    assert res["tool_selection_preview"] == []
    assert res["historical_reference_preview"] == []


def test_d1_28_explicit_tool_subset_never_sneaks_in_case_get() -> None:
    res = run_safe_playground_preview(
        department_code="D002",
        employee_name="Water Bot",
        synthetic_complaint="Water pipeline leak near school",
        permitted_tools=["knowledge.retrieve"],
    )
    assert res["available_tools"] == ["knowledge.retrieve"]
    assert res["tool_selection_preview"] == ["knowledge.retrieve"]
    assert "case.get" not in res["tool_selection_preview"]
    assert res["historical_reference_preview"] == []


def test_d1_25_submit_feedback_invokes_postgres_repo_and_503_when_unmigrated() -> None:
    actor = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@d002.gov.in")
    dept_uuid = uuid.uuid4()
    payload = SubmitFeedbackRequest(
        department_id="D002",
        recommendation_id="rec-123",
        kind="helpful",
        comment="Accurate SOP reference.",
    )
    with (
        patch(
            "app.features.department_ai.agent_ops_routes._resolve_authoritative_feedback_role",
            return_value=("officer", dept_uuid),
        ),
        patch(
            "app.features.department_ai.agent_memory_repository.PostgresAgentFeedbackRepository.insert_feedback",
            return_value={
                "feedback_id": str(uuid.uuid4()),
                "department_id": "D002",
                "kind": "helpful",
                "status": "pending_review",
                "created_at": "2026-12-22T06:00:00+00:00",
            },
        ) as mock_insert,
    ):
        out = submit_agent_feedback(payload=payload, actor=actor, supervisor_svc=_AllowSupSvc())  # type: ignore[arg-type]
    assert mock_insert.call_count == 1
    assert out["storage"] == "postgres"
    assert out["auto_applied"] is False

    # Missing migration table MUST produce explicit 503 (never silently downgrade to in-memory).
    with (
        patch(
            "app.features.department_ai.agent_ops_routes._resolve_authoritative_feedback_role",
            return_value=("officer", dept_uuid),
        ),
        patch(
            "app.features.department_ai.agent_memory_repository.PostgresAgentFeedbackRepository.insert_feedback",
            side_effect=psycopg.errors.UndefinedTable("relation missing"),
        ),
        pytest.raises(HTTPException) as exc,
    ):
        submit_agent_feedback(payload=payload, actor=actor, supervisor_svc=_AllowSupSvc())  # type: ignore[arg-type]
    assert exc.value.status_code == 503


def test_d1_25_analytics_returns_503_when_unmigrated() -> None:
    actor = AuthenticatedCitizen(user_id=uuid.uuid4(), email="sup@d002.gov.in")
    dept_uuid = uuid.uuid4()
    with (
        patch(
            "app.features.department_ai.agent_ops_routes._resolve_authoritative_feedback_role",
            return_value=("supervisor", dept_uuid),
        ),
        patch(
            "app.features.department_ai.agent_memory_repository.PostgresAgentFeedbackRepository.analytics",
            side_effect=psycopg.errors.UndefinedTable("relation missing"),
        ),
        pytest.raises(HTTPException) as exc,
    ):
        get_agent_feedback_analytics(
            department_id="D002",
            actor=actor,
            supervisor_svc=_AllowSupSvc(),  # type: ignore[arg-type]
        )
    assert exc.value.status_code == 503


def test_d1_26_promote_feedback_enforces_role_and_uuid_validation() -> None:
    sup = AuthenticatedCitizen(user_id=uuid.uuid4(), email="sup@d002.gov.in")
    dept_uuid = uuid.uuid4()
    fb_uuid = uuid.uuid4()
    with (
        patch(
            "app.features.department_ai.agent_ops_routes._resolve_authoritative_feedback_role",
            return_value=None,
        ),
        pytest.raises(HTTPException) as exc_403,
    ):
        promote_agent_feedback(
            feedback_id=str(fb_uuid),
            payload=PromoteFeedbackRequest(department_id="D002"),
            actor=sup,
        )
    assert exc_403.value.status_code == 403

    with (
        patch(
            "app.features.department_ai.agent_ops_routes._resolve_authoritative_feedback_role",
            return_value=("supervisor", dept_uuid),
        ),
        pytest.raises(HTTPException) as exc_400,
    ):
        promote_agent_feedback(
            feedback_id="not-a-uuid",
            payload=PromoteFeedbackRequest(department_id="D002"),
            actor=sup,
        )
    assert exc_400.value.status_code == 400

    with (
        patch(
            "app.features.department_ai.agent_ops_routes._resolve_authoritative_feedback_role",
            return_value=("supervisor", dept_uuid),
        ),
        patch(
            "app.features.department_ai.agent_memory_repository.PostgresAgentFeedbackRepository.promote_feedback",
            return_value={
                "feedback_id": str(fb_uuid),
                "promoted_to_memory_id": str(uuid.uuid4()),
                "department_id": "D002",
                "already_promoted": False,
            },
        ) as mock_promote,
    ):
        out = promote_agent_feedback(
            feedback_id=str(fb_uuid),
            payload=PromoteFeedbackRequest(department_id="D002"),
            actor=sup,
        )
    assert mock_promote.call_count == 1
    assert out["storage"] == "postgres"
    assert out["verified_role"] == "supervisor"


def test_d1_29_readiness_endpoint_blocks_non_admin() -> None:
    officer = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@d002.gov.in")
    with pytest.raises(HTTPException) as exc:
        get_department_ai_readiness(
            actor=officer,
            ops_svc=_StaffOnlyOpsSvc(),  # type: ignore[arg-type]
        )
    assert exc.value.status_code == 403
