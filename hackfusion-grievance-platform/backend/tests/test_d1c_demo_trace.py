"""D1-C behavioral tests for authoritative server-side redacted demo trace viewer."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.features.department_ai.agent_ops_routes import (
    _DEMO_TRACE_SHARES,
    PublishDemoTraceRequest,
    get_redacted_demo_trace,
    publish_redacted_demo_trace,
    revoke_redacted_demo_trace,
)
from app.features.department_ai.classification_schemas import DepartmentWorkItemRecord
from app.features.department_ai.operations_schemas import (
    ConnectorHealthSummary,
    KnowledgeHealthSummary,
    OperationsDashboardResponse,
    QueueHealthSummary,
)
from app.features.department_ai.phase4_schemas import (
    DepartmentWorkExecutionRecord,
    StaffSupervisorOverviewResponse,
)


class _OpsStub:
    def __init__(self, scope: str) -> None:
        self._scope = scope

    def get_dashboard(self, _actor: Any, department_id: Any = None) -> OperationsDashboardResponse:
        _ = department_id
        return OperationsDashboardResponse(
            scope=self._scope,  # type: ignore[arg-type]
            queue_health=QueueHealthSummary(status="healthy"),
            knowledge_health=KnowledgeHealthSummary(status="healthy"),
            connector_health=ConnectorHealthSummary(),
            employees=[],
        )


class _RepoStub:
    def __init__(self, sensitive: bool = False, identity_hiding: bool = False) -> None:
        self._flags = (sensitive, identity_hiding)

    def get_grievance_sensitivity_flags(
        self, _actor_id: Any, _grievance_id: Any
    ) -> tuple[bool, bool]:
        return self._flags


class _SupStub:
    def __init__(
        self,
        items: list[DepartmentWorkExecutionRecord],
        *,
        sensitive: bool = False,
        identity_hiding: bool = False,
    ) -> None:
        self._items = items
        self._repo = _RepoStub(sensitive=sensitive, identity_hiding=identity_hiding)

    def get_overview(self, _actor: Any) -> StaffSupervisorOverviewResponse:
        return StaffSupervisorOverviewResponse(
            work_items=self._items, assignments=[], approvals=[], execution_events=[]
        )


def _make_work_exec(
    run_id: uuid.UUID, receipts: list[dict[str, Any]]
) -> DepartmentWorkExecutionRecord:
    now = datetime.now(UTC)
    wi = DepartmentWorkItemRecord(
        id=uuid.uuid4(),
        grievance_id=uuid.uuid4(),
        department_id=uuid.uuid4(),
        workflow_run_id=uuid.uuid4(),
        priority="HIGH",
        status="COMPLETED",
        created_at=now,
        updated_at=now,
    )
    return DepartmentWorkExecutionRecord(
        work_item=wi,
        employee_run_id=run_id,
        tracking_ref="LS-2026-DEMO",
        department_code="D002",
        department_name="Water Supply Department",
        tool_receipts=receipts,
    )


def test_demo_trace_authoritative_lookup_sensitivity_redaction_and_revoke() -> None:
    _DEMO_TRACE_SHARES.clear()
    admin = AuthenticatedCitizen(user_id=uuid.uuid4(), email="admin@gov.in")
    officer = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@gov.in")
    run_id = uuid.uuid4()
    exec_rec = _make_work_exec(
        run_id,
        [
            {
                "call_id": "c1",
                "tool_name": "knowledge.retrieve",
                "allowed": True,
                "policy_outcome": "SUCCEEDED",
                "visibility": "public",
                "summary": "Retrieved public SOP reference",
            },
            {
                "call_id": "c2",
                "tool_name": "case.get",
                "allowed": True,
                "policy_outcome": "SUCCEEDED",
                "visibility": "staff_restricted",
                "summary": "PRIVATE CITIZEN PHONE 9999999999",
            },
        ],
    )

    # Non-admin refused (403)
    with pytest.raises(HTTPException) as exc_role:
        publish_redacted_demo_trace(
            PublishDemoTraceRequest(run_id=run_id, title="Demo run"),
            actor=officer,
            ops_svc=_OpsStub("department_staff"),  # type: ignore[arg-type]
            supervisor_svc=_SupStub([exec_rec]),  # type: ignore[arg-type]
        )
    assert exc_role.value.status_code == 403

    # Missing sensitivity lookup MUST fail closed (403)
    sup_no_flags = _SupStub([exec_rec])
    sup_no_flags._repo = object()  # type: ignore[assignment]
    with pytest.raises(HTTPException) as exc_missing_flags:
        publish_redacted_demo_trace(
            PublishDemoTraceRequest(run_id=run_id, title="No flags repo"),
            actor=admin,
            ops_svc=_OpsStub("platform_admin"),  # type: ignore[arg-type]
            supervisor_svc=sup_no_flags,  # type: ignore[arg-type]
        )
    assert exc_missing_flags.value.status_code == 403

    # Missing run refused (404)
    with pytest.raises(HTTPException) as exc_404_run:
        publish_redacted_demo_trace(
            PublishDemoTraceRequest(run_id=uuid.uuid4(), title="Missing run"),
            actor=admin,
            ops_svc=_OpsStub("platform_admin"),  # type: ignore[arg-type]
            supervisor_svc=_SupStub([exec_rec]),  # type: ignore[arg-type]
        )
    assert exc_404_run.value.status_code == 404

    # Authoritatively sensitive run refused (403) even though client cannot set sensitivity flag
    with pytest.raises(HTTPException) as exc_sens:
        publish_redacted_demo_trace(
            PublishDemoTraceRequest(run_id=run_id, title="Sensitive run"),
            actor=admin,
            ops_svc=_OpsStub("platform_admin"),  # type: ignore[arg-type]
            supervisor_svc=_SupStub([exec_rec], sensitive=True),  # type: ignore[arg-type]
        )
    assert exc_sens.value.status_code == 403

    # Empty public-safe events refused (422)
    empty_run_id = uuid.uuid4()
    empty_rec = _make_work_exec(empty_run_id, [])
    with pytest.raises(HTTPException) as exc_empty:
        publish_redacted_demo_trace(
            PublishDemoTraceRequest(run_id=empty_run_id, title="Empty run"),
            actor=admin,
            ops_svc=_OpsStub("platform_admin"),  # type: ignore[arg-type]
            supervisor_svc=_SupStub([empty_rec]),  # type: ignore[arg-type]
        )
    assert exc_empty.value.status_code == 422

    # Valid publish includes only public-allowlist events & sets noindex + no-store headers
    pub = publish_redacted_demo_trace(
        PublishDemoTraceRequest(run_id=run_id, title="Water pipeline demo", expires_in_minutes=30),
        actor=admin,
        ops_svc=_OpsStub("platform_admin"),  # type: ignore[arg-type]
        supervisor_svc=_SupStub([exec_rec]),  # type: ignore[arg-type]
    )
    assert pub["included_events"] == 1
    assert pub["omitted_restricted_count"] == 1
    assert pub["viewer_path"].startswith("/trace/")

    token = pub["share_token"]
    resp = get_redacted_demo_trace(token)
    assert resp.headers.get("X-Robots-Tag") == "noindex, nofollow"
    assert resp.headers.get("Cache-Control") == "no-store"
    body = json.loads(resp.body.decode("utf-8"))
    assert body["visibility"] == "public_demo_redacted"
    assert body["department_name"] == "Water Supply Department"
    assert "9999999999" not in resp.body.decode("utf-8")

    # Revoke immediately returns 404
    revoke_redacted_demo_trace(
        token,
        actor=admin,
        ops_svc=_OpsStub("platform_admin"),  # type: ignore[arg-type]
    )
    with pytest.raises(HTTPException) as exc_rev:
        get_redacted_demo_trace(token)
    assert exc_rev.value.status_code == 404

    # Expired token returns 404
    pub2 = publish_redacted_demo_trace(
        PublishDemoTraceRequest(run_id=run_id, title="Expired demo", expires_in_minutes=5),
        actor=admin,
        ops_svc=_OpsStub("platform_admin"),  # type: ignore[arg-type]
        supervisor_svc=_SupStub([exec_rec]),  # type: ignore[arg-type]
    )
    _DEMO_TRACE_SHARES[pub2["share_token"]]["expires_ts"] = 0
    with pytest.raises(HTTPException) as exc_exp:
        get_redacted_demo_trace(pub2["share_token"])
    assert exc_exp.value.status_code == 404
