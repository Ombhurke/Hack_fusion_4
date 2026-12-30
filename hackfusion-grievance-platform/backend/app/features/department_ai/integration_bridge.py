"""Group 3 <-> Group 4 <-> Group 2 unified event envelope & integration bridge.

Normalizes existing database records (`app.ai_action_approvals`, `app.department_ai_runs`,
`app.work_order_domain_events`) into one canonical SharedDomainEvent envelope without
creating duplicate tables or fabricating events/acceptances.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

import psycopg.errors
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.core.database import open_rls_transaction
from app.features.department_ai.agent_registry_routes import _require_staff_or_admin

integration_router = APIRouter()


class SharedDomainEvent(BaseModel):
    """Canonical cross-group event envelope shared by Groups 2, 3, 4 & n8n."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    event_type: str
    event_version: str = "1.0"
    occurred_at: datetime
    correlation_id: str
    grievance_id: str
    work_order_id: str | None = None
    assignment_id: str | None = None
    contractor_id: str | None = None
    status: str | None = None
    # Strictly keep delivery status separate from contractor acceptance!
    delivery_status: str | None = None
    contractor_response: str | None = None
    source_group: Literal["group2_approval", "group3_agent", "group4_work_order"]
    payload: dict[str, Any] = Field(default_factory=dict)


class UnifiedTimelineResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grievance_id: str
    tracking_ref: str
    total_events: int = 0
    events: list[SharedDomainEvent] = Field(default_factory=list)
    data_available: bool = True
    unavailable_reason: str | None = None


class IntegrationSubsystemStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subsystem: str
    status: Literal["operational", "configured_unverified", "not_configured", "unavailable"]
    note: str


class IntegrationReadinessResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subsystems: list[IntegrationSubsystemStatus] = Field(default_factory=list)
    delivery_vs_acceptance_separated: Literal[True] = True
    duplicate_tables_created: Literal[False] = False


def normalize_work_order_domain_event(
    *,
    event_id: Any,
    event_type: Any,
    occurred_at: datetime,
    correlation_id: Any,
    grievance_id: Any,
    work_order_id: Any = None,
    assignment_id: Any = None,
    contractor_contact_id: Any = None,
    delivery_status: Any = None,
    contractor_response: Any = None,
    payload: dict[str, Any] | None = None,
) -> SharedDomainEvent:
    """Normalize a Group 4 `app.work_order_domain_events` row into the shared envelope.

    Never marks an assignment accepted based solely on delivery_status.
    """
    resp_str = str(contractor_response) if contractor_response else None
    deliv_str = str(delivery_status) if delivery_status else None
    # Derive honest high-level status without conflating delivery and acceptance
    derived_status = resp_str or deliv_str or "recorded"
    return SharedDomainEvent(
        event_id=str(event_id),
        event_type=str(event_type),
        event_version="1.0",
        occurred_at=occurred_at,
        correlation_id=str(correlation_id or work_order_id or grievance_id),
        grievance_id=str(grievance_id),
        work_order_id=str(work_order_id) if work_order_id else None,
        assignment_id=str(assignment_id) if assignment_id else None,
        contractor_id=str(contractor_contact_id) if contractor_contact_id else None,
        status=derived_status,
        delivery_status=deliv_str,
        contractor_response=resp_str,
        source_group="group4_work_order",
        payload=dict(payload or {}),
    )


def deduplicate_events_chronologically(events: list[SharedDomainEvent]) -> list[SharedDomainEvent]:
    """Idempotently deduplicate events by (event_id, event_type) and sort chronologically."""
    seen: set[tuple[str, str]] = set()
    unique: list[SharedDomainEvent] = []
    for ev in events:
        key = (ev.event_id, ev.event_type)
        if key in seen:
            continue
        seen.add(key)
        unique.append(ev)
    unique.sort(key=lambda e: e.occurred_at)
    return unique


@integration_router.get(
    "/officer/ai/integration-status",
    response_model=IntegrationReadinessResponse,
)
def get_integration_readiness(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> IntegrationReadinessResponse:
    """Honest runtime readiness status for Group 3, Group 4, Python comms & n8n."""
    _require_staff_or_admin(actor, settings)
    has_db = bool(settings.database_url)
    has_smtp = bool(getattr(settings, "smtp_host", None) and getattr(settings, "smtp_user", None))
    has_meta_wa = bool(
        getattr(settings, "whatsapp_enabled", False)
        and getattr(settings, "meta_whatsapp_access_token", None)
        and getattr(settings, "meta_whatsapp_phone_number_id", None)
    )
    has_meta_send = bool(has_meta_wa and getattr(settings, "whatsapp_send_enabled", False))
    has_twilio = bool(
        getattr(settings, "twilio_account_sid", None)
        and getattr(settings, "twilio_auth_token", None)
    )
    return IntegrationReadinessResponse(
        subsystems=[
            IntegrationSubsystemStatus(
                subsystem="group3_ai_control_center",
                status="operational" if has_db else "unavailable",
                note="Uses app.department_agents, app.department_ai_runs, app.ai_action_approvals.",
            ),
            IntegrationSubsystemStatus(
                subsystem="group4_work_orders",
                status="operational" if has_db else "unavailable",
                note="Uses app.work_order_domain_events and existing /officer/work-orders APIs.",
            ),
            IntegrationSubsystemStatus(
                subsystem="python_email_smtp",
                status="configured_unverified" if has_smtp else "not_configured",
                note=(
                    "SMTP credentials present; live delivery not probed by this endpoint."
                    if has_smtp
                    else "SMTP credentials not configured in server environment."
                ),
            ),
            IntegrationSubsystemStatus(
                subsystem="python_meta_whatsapp",
                status="configured_unverified" if has_meta_send else "not_configured",
                note=(
                    "Meta WhatsApp Cloud API credentials & send flag enabled; live send not probed."
                    if has_meta_send
                    else (
                        "Meta WhatsApp credentials present, but WHATSAPP_SEND_ENABLED is false."
                        if has_meta_wa
                        else "Meta WhatsApp Cloud API credentials not configured."
                    )
                ),
            ),
            IntegrationSubsystemStatus(
                subsystem="python_twilio_voice",
                status="configured_unverified" if has_twilio else "not_configured",
                note=(
                    "Twilio voice credentials present; live dispatch requires caller ID."
                    if has_twilio
                    else "Twilio voice fallback not configured (WhatsApp uses Meta Cloud API)."
                ),
            ),
            IntegrationSubsystemStatus(
                subsystem="n8n_orchestration",
                status="not_configured",
                note=(
                    "External n8n workflow URL not bound in backend; consumes "
                    "/officer/work-order-events & /officer/ai/event-contracts."
                ),
            ),
        ]
    )


@integration_router.get(
    "/officer/ai/unified-timeline/{grievance_ref_or_id}",
    response_model=UnifiedTimelineResponse,
)
def get_unified_grievance_timeline(
    grievance_ref_or_id: str,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> UnifiedTimelineResponse:
    """Return unified Group 2/3/4 chronological event timeline using canonical envelope."""
    _require_staff_or_admin(actor, settings)
    key = grievance_ref_or_id.strip()
    if not key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grievance not found.")

    if not settings.database_url:
        return UnifiedTimelineResponse(
            grievance_id="",
            tracking_ref=key,
            data_available=False,
            unavailable_reason="DATABASE_URL is not configured.",
        )

    parsed_uuid: uuid.UUID | None = None
    try:
        parsed_uuid = uuid.UUID(key)
    except ValueError:
        parsed_uuid = None

    events: list[SharedDomainEvent] = []
    unavailable: list[str] = []
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        if parsed_uuid is not None:
            grow = conn.execute(
                "SELECT id, tracking_ref FROM app.grievances WHERE id = %s;",
                (parsed_uuid,),
            ).fetchone()
        else:
            grow = conn.execute(
                "SELECT id, tracking_ref FROM app.grievances WHERE tracking_ref = %s;",
                (key,),
            ).fetchone()
        if grow is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found.",
            )
        g_id, tracking_ref = grow

        # 1. Group 2: Officer approvals (`app.ai_action_approvals`)
        try:
            conn.execute("SAVEPOINT sp_approvals;")
            arows = conn.execute(
                """
                SELECT id, action_type, status, created_at, decided_at
                FROM app.ai_action_approvals
                WHERE grievance_id = %s;
                """,
                (g_id,),
            ).fetchall()
            conn.execute("RELEASE SAVEPOINT sp_approvals;")
            for a_id, action_type, a_status, req_at, dec_at in arows:
                st = str(a_status or "pending")
                events.append(
                    SharedDomainEvent(
                        event_id=str(a_id),
                        event_type=(
                            "agent.approval.completed"
                            if dec_at is not None
                            else "agent.approval.requested"
                        ),
                        event_version="1.0",
                        occurred_at=dec_at or req_at,
                        correlation_id=str(g_id),
                        grievance_id=str(g_id),
                        status=st,
                        source_group="group2_approval",
                        payload={"action_type": str(action_type or "")},
                    )
                )
        except psycopg.errors.Error:
            conn.execute("ROLLBACK TO SAVEPOINT sp_approvals;")
            unavailable.append("approvals")

        # 2. Group 3: Agent executions (`app.department_ai_runs`)
        try:
            conn.execute("SAVEPOINT sp_runs;")
            rrows = conn.execute(
                """
                SELECT r.id, r.status, COALESCE(r.completed_at, r.started_at, r.created_at)
                FROM app.department_ai_runs r
                JOIN app.department_ai_threads t ON t.id = r.thread_id
                WHERE t.grievance_id = %s;
                """,
                (g_id,),
            ).fetchall()
            conn.execute("RELEASE SAVEPOINT sp_runs;")
            for r_id, r_status, r_at in rrows:
                st = str(r_status or "queued").lower()
                if st == "completed":
                    ev_type = "agent.execution.completed"
                elif st == "failed":
                    ev_type = "agent.execution.failed"
                else:
                    ev_type = "agent.execution.started"
                events.append(
                    SharedDomainEvent(
                        event_id=str(r_id),
                        event_type=ev_type,
                        event_version="1.0",
                        occurred_at=r_at,
                        correlation_id=str(r_id),
                        grievance_id=str(g_id),
                        status=st,
                        source_group="group3_agent",
                        payload={},
                    )
                )
        except psycopg.errors.Error:
            conn.execute("ROLLBACK TO SAVEPOINT sp_runs;")
            unavailable.append("AI runs")

        # 3. Group 4: Work-order, assignment, delivery & acknowledgement events
        try:
            conn.execute("SAVEPOINT sp_wo_events;")
            wrows = conn.execute(
                """
                SELECT id, event_type, work_order_id, assignment_id,
                       contractor_contact_id, correlation_id, delivery_status,
                       contractor_response, payload, occurred_at
                FROM app.work_order_domain_events
                WHERE grievance_id = %s;
                """,
                (g_id,),
            ).fetchall()
            conn.execute("RELEASE SAVEPOINT sp_wo_events;")
            for (
                w_ev_id,
                w_ev_type,
                wo_id,
                asgn_id,
                c_id,
                corr_id,
                deliv_st,
                c_resp,
                w_payload,
                occ_at,
            ) in wrows:
                events.append(
                    normalize_work_order_domain_event(
                        event_id=w_ev_id,
                        event_type=w_ev_type,
                        occurred_at=occ_at,
                        correlation_id=corr_id,
                        grievance_id=g_id,
                        work_order_id=wo_id,
                        assignment_id=asgn_id,
                        contractor_contact_id=c_id,
                        delivery_status=deliv_st,
                        contractor_response=c_resp,
                        payload=w_payload if isinstance(w_payload, dict) else {},
                    )
                )
        except psycopg.errors.Error:
            conn.execute("ROLLBACK TO SAVEPOINT sp_wo_events;")
            unavailable.append("work orders")

    deduped = deduplicate_events_chronologically(events)
    return UnifiedTimelineResponse(
        grievance_id=str(g_id),
        tracking_ref=str(tracking_ref),
        total_events=len(deduped),
        events=deduped,
        data_available=not unavailable,
        unavailable_reason=f"Timeline unavailable for {', '.join(unavailable)}."
        if unavailable
        else None,
    )
