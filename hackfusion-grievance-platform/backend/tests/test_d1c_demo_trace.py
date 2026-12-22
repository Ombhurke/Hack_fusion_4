"""D1-C behavioral tests for redacted public demo trace viewer & B6 safety controls."""

from __future__ import annotations

import json
import uuid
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
from app.features.department_ai.operations_schemas import (
    ConnectorHealthSummary,
    KnowledgeHealthSummary,
    OperationsDashboardResponse,
    QueueHealthSummary,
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


def test_demo_trace_publish_auth_sensitivity_redaction_and_revoke() -> None:
    _DEMO_TRACE_SHARES.clear()
    admin = AuthenticatedCitizen(user_id=uuid.uuid4(), email="admin@gov.in")
    officer = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@gov.in")

    # Non-admin refused
    with pytest.raises(HTTPException) as exc_role:
        publish_redacted_demo_trace(
            PublishDemoTraceRequest(title="Demo run", events=[]),
            actor=officer,
            ops_svc=_OpsStub("department_staff"),  # type: ignore[arg-type]
        )
    assert exc_role.value.status_code == 403

    # Sensitive case refused
    with pytest.raises(HTTPException) as exc_sens:
        publish_redacted_demo_trace(
            PublishDemoTraceRequest(title="Sensitive run", is_sensitive=True, events=[]),
            actor=admin,
            ops_svc=_OpsStub("platform_admin"),  # type: ignore[arg-type]
        )
    assert exc_sens.value.status_code == 403

    # Valid publish includes only public-allowlist events & sets noindex header
    pub = publish_redacted_demo_trace(
        PublishDemoTraceRequest(
            title="Water pipeline demo",
            expires_in_minutes=30,
            events=[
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
        ),
        actor=admin,
        ops_svc=_OpsStub("platform_admin"),  # type: ignore[arg-type]
    )
    assert pub["included_events"] == 1
    assert pub["omitted_restricted_count"] == 1

    token = pub["share_token"]
    resp = get_redacted_demo_trace(token)
    assert resp.headers.get("X-Robots-Tag") == "noindex, nofollow"
    body = json.loads(resp.body.decode("utf-8"))
    assert body["visibility"] == "public_demo_redacted"
    assert "9999999999" not in resp.body.decode("utf-8")

    # Revoke immediately makes token return 404
    revoke_redacted_demo_trace(
        token,
        actor=admin,
        ops_svc=_OpsStub("platform_admin"),  # type: ignore[arg-type]
    )
    with pytest.raises(HTTPException) as exc_404:
        get_redacted_demo_trace(token)
    assert exc_404.value.status_code == 404

    # Expired token returns 404
    pub2 = publish_redacted_demo_trace(
        PublishDemoTraceRequest(title="Expired demo", expires_in_minutes=5, events=[]),
        actor=admin,
        ops_svc=_OpsStub("platform_admin"),  # type: ignore[arg-type]
    )
    _DEMO_TRACE_SHARES[pub2["share_token"]]["expires_ts"] = 0
    with pytest.raises(HTTPException) as exc_exp:
        get_redacted_demo_trace(pub2["share_token"])
    assert exc_exp.value.status_code == 404
