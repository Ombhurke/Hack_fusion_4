"""D1 Batch A integration tests: A01-A07, durable proactive dedup & agent_ops_routes."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.department_ai.agent_ops_routes import (
    get_agent_performance_analytics,
    get_sanitized_trace_projection,
    list_ai_interventions,
)
from app.features.department_ai.classification_schemas import (
    CatalogueDepartmentEntry,
    ClassificationCatalogue,
    DepartmentWorkItemRecord,
)
from app.features.department_ai.model_client import (
    ModelTurnMessage,
    ModelTurnResponse,
    ToolSchemaSpec,
)
from app.features.department_ai.operations_schemas import OperationsDashboardResponse
from app.features.department_ai.phase4_schemas import (
    AiActionApprovalRecord,
    AiTaskAssignmentRecord,
    DepartmentWorkExecutionRecord,
    StaffSupervisorOverviewResponse,
    SupervisorCoordinateRequest,
)
from app.features.department_ai.proactive_execution_service import ProactiveExecutionService
from app.features.department_ai.proactive_monitoring import (
    ProactiveCaseSnapshot,
    assess_sla_risk,
)
from app.features.department_ai.supervisor_coordination_service import SupervisorCoordinationService


def test_a07_missing_sla_reports_unknown_not_low() -> None:
    res = assess_sla_risk(
        department_id="D002",
        category_id="C004",
        remaining_hours=None,
        sla_total_hours=None,
    )
    assert res.risk_level == "UNKNOWN"
    assert "unavailable" in res.risk_factors[0].lower()


def test_a02_durable_proactive_dedup_survives_restart_and_transient_failure() -> None:
    snap = ProactiveCaseSnapshot(
        grievance_id=str(uuid.uuid4()),
        grievance_version=1,
        department_id="D002",
        category_id="C004",
        status="IN_PROGRESS",
        assigned_officer_id="O-1",
        is_sensitive=False,
        identity_hiding=False,
        remaining_hours=2.0,
        sla_total_hours=72.0,
    )

    class _DurableStore:
        def __init__(self) -> None:
            self.keys: set[str] = set()
            self.fail_next = True

        def load_open_case_snapshots(self, *, limit: int) -> list[ProactiveCaseSnapshot]:
            return [snap]

        def enqueue_proactive_job(self, candidate: Any) -> bool:
            if self.fail_next:
                self.fail_next = False
                raise RuntimeError("transient db error")
            if candidate.dedup_key in self.keys:
                return False
            self.keys.add(candidate.dedup_key)
            return True

    store = _DurableStore()
    svc1 = ProactiveExecutionService(store=store)
    # Transient failure must NOT mark candidate as processed/deduplicated!
    try:
        svc1.run_cycle()
        raise AssertionError("Expected transient failure")
    except RuntimeError:
        pass

    r1 = svc1.run_cycle()
    assert r1.dispatched_count == 1
    assert r1.deduplicated_count == 0

    # Simulate worker restart (fresh service instance, same durable DB store)
    svc2 = ProactiveExecutionService(store=store)
    r2 = svc2.run_cycle()
    assert r2.dispatched_count == 0
    assert r2.deduplicated_count == 1


def test_a05_sensitivity_lookup_failure_blocks_before_model_call() -> None:
    model_called = False
    d_water = uuid.uuid4()
    now = datetime.now(UTC)

    class _SpyTransport:
        def complete_turn(
            self,
            *,
            provider: str,
            model: str,
            temperature: float,
            messages: list[ModelTurnMessage],
            tools: list[ToolSchemaSpec],
            timeout_seconds: float,
            max_tokens: int,
        ) -> ModelTurnResponse:
            nonlocal model_called
            model_called = True
            return ModelTurnResponse(text="Should never be called.")

    class _CatRepo:
        def load_catalogue(self, _u: uuid.UUID) -> ClassificationCatalogue:
            return ClassificationCatalogue(
                catalogue_version="v1",
                categories=[],
                jurisdictions=[],
                departments=[
                    CatalogueDepartmentEntry(
                        department_id=d_water,
                        source_department_id="D002",
                        department_name="Water Supply Department",
                        service_scope="Water",
                    )
                ],
            )

    class _BadRepo:
        def __init__(self) -> None:
            self.assignments: dict[uuid.UUID, AiTaskAssignmentRecord] = {}
            self.g_id = uuid.uuid4()

        def get_grievance_sensitivity_flags(self, _u: uuid.UUID, _gid: uuid.UUID):
            # Malformed string flags must NOT coerce to (False, False)!
            return ("false", "false")

        def create_supervisor_root_assignment(self, uid: uuid.UUID, **kw: Any):
            aid = uuid.uuid4()
            r = AiTaskAssignmentRecord(
                id=aid,
                root_id=aid,
                depth=0,
                assignment_kind="supervisor_root",
                grievance_id=self.g_id,
                tracking_ref=kw["grievance_ref_or_id"],
                requester_user_id=uid,
                requester_role="supervisor",
                target_department_id=d_water,
                workflow_run_id=uuid.uuid4(),
                correlation_id=uuid.uuid4(),
                idempotency_key=kw["idempotency_key"],
                brief=kw["brief"],
                status="running",
                last_activity_at=now,
                created_at=now,
                updated_at=now,
            )
            self.assignments[aid] = r
            return r

        def update_assignment_state(self, _u: uuid.UUID, aid: uuid.UUID, **kw: Any):
            cur = self.assignments[aid]
            upd = cur.model_copy(
                update={
                    k: v for k, v in kw.items() if v is not None and k in type(cur).model_fields
                }
            )
            self.assignments[aid] = upd
            return upd

        def list_execution_events(self, *_a: Any, **_kw: Any):
            return []

    class _NoExec:
        def execute_work_item(self, *a: Any, **kw: Any):
            raise AssertionError("Must not run child")

    svc = SupervisorCoordinationService(
        phase4_repo=_BadRepo(),  # type: ignore[arg-type]
        catalogue_repo=_CatRepo(),  # type: ignore[arg-type]
        work_executor=_NoExec(),  # type: ignore[arg-type]
        transport=_SpyTransport(),  # type: ignore[arg-type]
        settings=Settings(llm_provider="gemini", llm_model="gemini-3.5-flash-lite"),
    )
    res = svc.coordinate_task(
        AuthenticatedCitizen(user_id=uuid.uuid4(), email="sup@example.com"),
        SupervisorCoordinateRequest(grievance_ref_or_id="LS-2026-BAD", objective="Check case."),
    )
    assert model_called is False
    assert res.root_assignment.status == "blocked"
    assert res.consolidation is not None
    assert "AUTHORITATIVE_SENSITIVITY_LOOKUP_FAILED" in res.consolidation.get("errors", [])


def test_agent_ops_routes_inbox_analytics_and_sanitized_trace() -> None:
    now = datetime.now(UTC)
    dept_id = uuid.uuid4()
    wi = DepartmentWorkItemRecord(
        id=uuid.uuid4(),
        grievance_id=uuid.uuid4(),
        department_id=dept_id,
        workflow_run_id=uuid.uuid4(),
        priority="HIGH",
        status="FAILED",
        created_at=now,
        updated_at=now,
    )
    wi_rec = DepartmentWorkExecutionRecord(
        work_item=wi,
        tracking_ref="LS-2026-FAIL1",
        department_code="D002",
        error_detail="Provider timeout",
        tool_receipts=[
            {
                "call_id": "t1",
                "tool_name": "knowledge.retrieve",
                "allowed": True,
                "policy_outcome": "SUCCEEDED",
                "visibility": "public",
                "summary": "should not echo raw text",
            },
            {
                "call_id": "t2",
                "tool_name": "case.get",
                "allowed": True,
                "policy_outcome": "SUCCEEDED",
                "visibility": "staff_restricted",
                "summary": "PRIVATE CITIZEN NAME",
            },
        ],
    )
    appr = AiActionApprovalRecord(
        id=uuid.uuid4(),
        grievance_id=wi.grievance_id,
        department_id=dept_id,
        tool_name="status.propose",
        action_type="PROPOSE_STATUS_TRANSITION",
        target_id=str(wi.grievance_id),
        action_digest="sha256:abc",
        expected_case_version=1,
        rationale="Move to IN_PROGRESS",
        status="PENDING",
        expires_at=now,
        execution_idempotency_key="exec:1",
        created_at=now,
        updated_at=now,
    )
    overview = StaffSupervisorOverviewResponse(
        work_items=[wi_rec], assignments=[], approvals=[appr], execution_events=[]
    )

    class _SupSvc:
        def get_overview(self, _a: Any):
            return overview

    class _ApprSvc:
        def list_approvals(self, _a: Any, status_filter: str = "all"):
            return [appr]

    class _OpsSvc:
        def get_dashboard(self, _a: Any, department_id: Any = None):
            from app.features.department_ai.operations_schemas import (
                ConnectorHealthSummary,
                KnowledgeHealthSummary,
                QueueHealthSummary,
            )

            return OperationsDashboardResponse(
                scope="department_staff",
                queue_health=QueueHealthSummary(
                    pending_jobs=2, failed_jobs=1, dead_letter_jobs=0, status="degraded"
                ),
                knowledge_health=KnowledgeHealthSummary(status="healthy"),
                connector_health=ConnectorHealthSummary(),
                employees=[],
            )

    actor = AuthenticatedCitizen(user_id=uuid.uuid4(), email="sup@example.com")
    inbox = list_ai_interventions(
        department_id=None,
        kind=None,
        status_filter="all",
        actor=actor,
        supervisor_svc=_SupSvc(),  # type: ignore[arg-type]
        approval_svc=_ApprSvc(),  # type: ignore[arg-type]
    )
    assert inbox.total_count == 2
    assert inbox.pending_approvals_count == 1
    assert inbox.failed_count == 1

    analytics = get_agent_performance_analytics(
        department_id=None,
        actor=actor,
        supervisor_svc=_SupSvc(),  # type: ignore[arg-type]
        ops_svc=_OpsSvc(),  # type: ignore[arg-type]
    )
    assert analytics.data_available is True
    assert analytics.failed_investigations == 1
    assert analytics.total_tool_calls == 2
    assert analytics.avg_duration_ms is None

    trace = get_sanitized_trace_projection(
        actor=actor,
        supervisor_svc=_SupSvc(),  # type: ignore[arg-type]
    )
    assert trace.external_publication_enabled is False
    assert len(trace.events) == 1
    assert trace.omitted_restricted_count == 1
    assert "PRIVATE CITIZEN NAME" not in str(trace.events)
    assert "should not echo raw text" not in str(trace.events)
