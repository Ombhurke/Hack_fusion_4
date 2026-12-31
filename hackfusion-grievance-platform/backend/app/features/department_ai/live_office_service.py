"""Read-only Admin Live Office & Grievance Digital Twin projection service.

Composes existing PostgreSQL tables and services without duplicating workflows,
triggering model calls, sending messages, or bypassing officer-only approvals.
Includes a compact typed capability adapter registry so future channels/stations
(such as the independently developed Twilio WhatsApp read adapter) plug in cleanly.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException

from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction
from app.features.ai_case.guardrails import redact_secrets
from app.features.department_ai.classification_service import sanitize_safe_summary
from app.features.department_ai.live_office_schemas import (
    CapabilityAdapterDescriptor,
    CapabilityAvailability,
    CaseEpochGroup,
    CaseTimelineResponse,
    DigitalTwinEvent,
    LiveOfficeActiveTask,
    LiveOfficeActivityStripItem,
    LiveOfficeCounts,
    LiveOfficeDepartmentOption,
    LiveOfficeDepartmentsResponse,
    LiveOfficeEmployeeState,
    LiveOfficeGrievanceRow,
    LiveOfficeSnapshotResponse,
    LiveOfficeSpecialistActivityItem,
    LiveOfficeSpecialistDescriptor,
    LiveOfficeSpecialistsResponse,
    LiveOfficeStationSummary,
    ProviderNeutralCommunicationRecord,
    SpecialistExecutionStatus,
    StationDecisionEntry,
    StationDetailResponse,
    StationHistoryEntry,
    StationId,
    StationLiveEntry,
    StationQueueEntry,
    WorkerFreshness,
)

logger = logging.getLogger("loksuno.live_office")

STATION_LABELS: dict[StationId, str] = {
    "intake": "Intake Desk",
    "evidence": "Evidence Lab",
    "memory": "Memory & History Library",
    "contacts": "Contact Directory",
    "field_ops": "Field & Contractor Desk",
    "comms": "Communications PC",
    "queue": "Waiting & Queue Board",
    "feedback": "Citizen Feedback Desk",
    "officer_review": "Officer Review Desk",
    "avatar": "AI Employee Desk",
}

STATION_ORDER: tuple[StationId, ...] = (
    "intake",
    "evidence",
    "memory",
    "contacts",
    "field_ops",
    "comms",
    "queue",
    "feedback",
    "officer_review",
    "avatar",
)

_STALE_HEARTBEAT_SECONDS = 180.0
_RECENT_IDLE_SECONDS = 600.0


def _mask_email(addr: str | None) -> str | None:
    if not addr or "@" not in addr:
        return None
    local, domain = addr.split("@", 1)
    if len(local) <= 2:
        masked = local[:1] + "*"
    else:
        masked = local[:2] + "***" + local[-1:]
    return f"{masked}@{domain}"


def _mask_phone(val: str | None) -> str | None:
    if not val:
        return None
    raw = str(val).strip()
    if len(raw) <= 4:
        return "****"
    prefix = raw[:3] if raw.startswith("+") and len(raw) > 7 else ""
    tail = raw[-4:]
    stars = "*" * max(3, min(8, len(raw) - len(prefix) - len(tail)))
    return f"{prefix}{stars}{tail}"


def _safe_table_query(
    conn: Any,
    sp_name: str,
    sql: str,
    params: tuple[Any, ...] = (),
) -> list[Any]:
    """Run an optional read-only query inside a SAVEPOINT so missing tables never abort tx."""
    try:
        conn.execute(f"SAVEPOINT {sp_name}")
        rows = conn.execute(sql, params).fetchall()
        conn.execute(f"RELEASE SAVEPOINT {sp_name}")
        return list(rows)
    except Exception:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
            conn.execute(f"RELEASE SAVEPOINT {sp_name}")
        except Exception:
            pass
        return []


def _safe_table_scalar(
    conn: Any,
    sp_name: str,
    sql: str,
    params: tuple[Any, ...] = (),
    default: int = 0,
) -> int:
    rows = _safe_table_query(conn, sp_name, sql, params)
    if not rows or rows[0][0] is None:
        return default
    return int(rows[0][0])


def _format_window(date_val: Any, start_val: Any, end_val: Any) -> str:
    parts: list[str] = []
    if date_val:
        parts.append(str(date_val))
    if start_val and end_val:
        s_txt = str(start_val)[:5]
        e_txt = str(end_val)[:5]
        parts.append(f"{s_txt}–{e_txt}")
    elif start_val:
        parts.append(str(start_val)[:5])
    return " ".join(parts) if parts else "Unscheduled"


def _meta_whatsapp_availability(ctx: dict[str, Any]) -> tuple[CapabilityAvailability, str | None]:
    provider = str(ctx.get("whatsapp_provider") or "").lower()
    enabled = bool(ctx.get("whatsapp_enabled"))
    has_token = bool(ctx.get("meta_whatsapp_has_token"))
    has_phone_id = bool(ctx.get("meta_whatsapp_has_phone_id"))
    if provider != "meta_cloud":
        return (
            "not_configured",
            "Meta WhatsApp Cloud is not selected as the active WhatsApp provider.",
        )
    if not enabled:
        return (
            "not_configured",
            "Meta WhatsApp Cloud is currently paused in this environment.",
        )
    if not has_token or not has_phone_id:
        return (
            "degraded",
            "Meta WhatsApp Cloud is partially configured in this environment.",
        )
    if not ctx.get("whatsapp_send_enabled"):
        return (
            "degraded",
            "Meta WhatsApp Cloud is running in preview mode (outbound sends paused).",
        )
    return ("ready", None)


def _twilio_whatsapp_availability(ctx: dict[str, Any]) -> tuple[CapabilityAvailability, str | None]:
    provider = str(ctx.get("whatsapp_provider") or "").lower()
    enabled = bool(ctx.get("whatsapp_enabled"))
    has_sender = bool(ctx.get("twilio_whatsapp_has_sender"))
    if provider == "twilio" and enabled and has_sender:
        return ("ready", None)
    if provider == "meta_cloud":
        return (
            "not_available",
            (
                "Read-side adapter boundary registered for future Twilio WhatsApp "
                "integration. Active outbound WhatsApp traffic currently routes through Meta Cloud."
            ),
        )
    return (
        "not_available",
        (
            "Read-side adapter boundary registered for future Twilio WhatsApp "
            "integration (developed independently). No WhatsApp messages are fetched "
            "or sent here."
        ),
    )


def _voice_fallback_availability(ctx: dict[str, Any]) -> tuple[CapabilityAvailability, str | None]:
    if not ctx.get("voice_integration_enabled"):
        return (
            "not_configured",
            "Voice fallback is paused in this environment.",
        )
    if not ctx.get("voice_has_el_key"):
        return (
            "degraded",
            "Voice fallback credentials are not set in this environment.",
        )
    if not ctx.get("voice_live_calls_enabled"):
        return (
            "degraded",
            "Browser voice is active; outbound phone calls are paused.",
        )
    return ("ready", None)


def _transactional_email_availability(
    ctx: dict[str, Any],
) -> tuple[CapabilityAvailability, str | None]:
    mode = str(ctx.get("email_delivery_mode") or "disabled").lower()
    has_resend = bool(ctx.get("email_has_resend"))
    if mode == "disabled":
        return ("not_configured", "Transactional email is paused in this environment.")
    if not has_resend:
        return ("degraded", "Transactional email provider key is not set.")
    if mode == "sandbox":
        return (
            "degraded",
            "Running in sandbox mode (test allowlist recipients only).",
        )
    return ("ready", None)


def _safe_text(val: Any, *, max_len: int = 240) -> str:
    if val is None:
        return ""
    return sanitize_safe_summary(redact_secrets(str(val)), max_len=max_len)


def _safe_markdown(val: Any, *, max_len: int = 2400) -> str:
    """Redact secrets while preserving Markdown line breaks and structure."""
    if val is None:
        return ""
    cleaned = redact_secrets(str(val)).replace("\r\n", "\n").strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip() + "…"


def _map_comm_activity_label(direction: str, status: str) -> tuple[StationId, str]:
    """Map communication direction + delivery status truthfully (never label DRAFT as sending)."""
    d_low = (direction or "").lower()
    s_up = (status or "").upper()
    if s_up == "QUARANTINED" or "quarantin" in d_low:
        return ("comms", "Quarantined")
    if d_low == "inbound" or s_up == "RECEIVED":
        return ("comms", "Evaluating Reply")
    if s_up == "DRAFT":
        return ("comms", "Drafting Message")
    if s_up == "PENDING_APPROVAL":
        return ("officer_review", "Awaiting Approval")
    if s_up == "APPROVED":
        return ("comms", "Awaiting Dispatch")
    if s_up in {"SENDING", "QUEUED"}:
        return ("comms", "Dispatch Attempted")
    if s_up in {"SENT", "DELIVERED", "RECONCILED_ALREADY_SENT"}:
        return ("comms", "Message Sent")
    if s_up == "PROVIDER_NOT_CONFIGURED":
        return ("comms", "Provider Not Configured")
    if s_up in {"FAILED", "UNCERTAIN", "REJECTED"}:
        return ("comms", "Dispatch Failed")
    return ("comms", "Communication Recorded")


def map_activity_to_station_and_label(
    *,
    canonical_status: str | None = None,
    workflow_cursor: str | None = None,
    workflow_status: str | None = None,
    job_type: str | None = None,
    job_status: str | None = None,
    event_type: str | None = None,
    is_sensitive: bool = False,
) -> tuple[StationId, str]:
    """Deterministically map real persisted state to station + readable activity label.

    Waiting states never occupy the worker avatar; they point to their corresponding
    functional station (Comms, Officer Review, Citizen Feedback, Queue).
    Past events map to past-tense recorded outcomes, never fake live activity.
    """
    evt = (event_type or "").lower()
    jtype = (job_type or "").lower()
    jstatus = (job_status or "").upper()
    cursor = (workflow_cursor or "").upper()
    wstatus = (workflow_status or "").upper()
    cstatus = (canonical_status or "").upper()

    # Specific recorded execution events (past/recorded receipts)
    if evt:
        if evt.startswith("tool."):
            tool_name = evt[5:]
            if any(k in tool_name for k in ("sop", "knowledge", "memory")):
                return ("memory", f"Tool: {tool_name}")
            if any(k in tool_name for k in ("incident", "evidence", "proof")):
                return ("evidence", f"Tool: {tool_name}")
            if "contact" in tool_name:
                return ("contacts", f"Tool: {tool_name}")
            if any(k in tool_name for k in ("email", "draft", "reply", "comm")):
                return ("comms", f"Tool: {tool_name}")
            return ("avatar", f"Tool: {tool_name}")
        if evt == "department_employee.work_started":
            return ("avatar", "Work Started")
        if evt == "department_ai.work_dispatched":
            return ("queue", "Work Dispatched")
        if evt == "department_ai.run_started":
            return ("avatar", "Run Started")
        if evt == "department_ai.model_requested_tools":
            return ("avatar", "Requested Tools")
        if evt == "department_ai.checkpoint_saved":
            return ("avatar", "Checkpoint Saved")
        if evt == "grievance.classification_enqueued":
            return ("intake", "Classification Queued")
        if evt == "grievance.classification_validated":
            return ("intake", "Classification Validated")
        if evt == "grievance.classified_and_dispatched":
            return ("intake", "Classified & Dispatched")
        if evt == "grievance.classification_failed":
            return ("queue", "Classification Failed")
        if evt == "v4.workflow_step_enqueued":
            return ("queue", "Workflow Step Queued")
        if evt == "investigation.completed":
            return ("evidence", "Investigation Completed")
        if "classif" in evt:
            return ("intake", "Classification Event")
        if "memory" in evt:
            return ("memory", "Memory Event")
        if "evidence" in evt or "proof" in evt:
            return ("evidence", "Evidence Event")
        if "contact" in evt:
            return ("contacts", "Contact Event")
        if "contractor" in evt or "assignment" in evt:
            return ("field_ops", "Contractor Event")
        if "schedule" in evt or "visit" in evt:
            return ("field_ops", "Visit Scheduled")
        if "notification" in evt:
            return ("feedback", "Notification Sent")
        if "draft" in evt:
            return ("comms", "Draft Saved")
        if "reply" in evt or "inbound" in evt:
            return ("comms", "Reply Recorded")
        if "email" in evt and "sent" in evt:
            return ("comms", "Message Sent")
        if "approval" in evt:
            return ("officer_review", "Approval Event")
        if "consultation" in evt:
            return ("feedback", "Consultation Event")
        if "report" in evt or "briefing" in evt:
            return ("avatar", "Report Event")

    if jstatus == "FAILED":
        return ("queue", "Retry Scheduled")
    if jstatus == "DEAD_LETTER":
        if cstatus in {"CLOSED", "REJECTED"}:
            return ("queue", "Archived Failure")
        return ("officer_review", "Blocked (Dead Letter)")

    # V4 durable thread cursor mappings
    if "AWAITING_OFFICER" in cursor or "REVIEW_REQUIRED" in cursor or "UNCERTAIN" in cursor:
        if "CITIZEN" in cursor:
            return ("feedback", "Awaiting Feedback")
        return ("officer_review", "Awaiting Approval")
    if "AWAITING_FIELD_RESPONSE" in cursor or "AWAITING_REPLY" in cursor:
        return ("comms", "Awaiting Reply")
    if "AWAITING_DISPATCH" in cursor:
        return ("comms", "Awaiting Dispatch")
    if "AWAITING_CITIZEN" in cursor:
        return ("feedback", "Awaiting Feedback")
    if "AWAITING_PROOF" in cursor or "VERIFICATION" in cursor:
        return ("evidence", "Awaiting Proof")
    if "BLOCKED" in cursor or "FAILED" in cursor:
        return ("officer_review", "Blocked")
    if "INVESTIGAT" in cursor:
        if jstatus == "LEASED":
            return ("evidence", "Checking Evidence")
        return ("evidence", "Investigation Ready")

    if jstatus == "LEASED":
        if "classif" in jtype:
            return ("intake", "Classifying Issue")
        if "v4_" in jtype or "work" in jtype or "department_employee" in jtype:
            return ("avatar", "Preparing Report")
        return ("intake", "Classifying Issue")

    if jstatus == "PENDING":
        return ("queue", "Queued")

    if cstatus == "RESOLUTION_PENDING_REVIEW":
        return ("feedback", "Awaiting Feedback")
    if cstatus in {"TRIAGE_PENDING", "SUBMITTED"}:
        return ("intake", "Awaiting Triage")
    if cstatus == "NEEDS_CLARIFICATION":
        return ("feedback", "Awaiting Feedback")
    if cstatus == "CLOSED":
        return ("officer_review", "Closed")
    if cstatus == "REJECTED":
        return ("officer_review", "Rejected")
    if cstatus == "RESOLVED":
        return ("officer_review", "Resolved")
    if cstatus == "COMPLETED":
        return ("avatar", "Completed")
    if wstatus == "WAITING":
        return ("queue", "Waiting")
    if is_sensitive and cstatus not in {"RESOLVED", "CLOSED"}:
        return ("officer_review", "Awaiting Approval")
    if cstatus == "ASSIGNED":
        return ("avatar", "Assigned")
    if cstatus == "IN_PROGRESS":
        return ("avatar", "In Progress")
    return ("avatar", "No Active Job")


@dataclass(frozen=True)
class RegisteredStationAdapter:
    """Extensible read-side adapter contract for Live Office capabilities."""

    capability_id: str
    station_id: StationId
    label: str
    contract_version: str
    channel: str | None = None
    provider: str | None = None
    check_availability: Callable[[dict[str, Any]], tuple[CapabilityAvailability, str | None]] = (
        lambda _ctx: ("ready", None)
    )


def _build_capability_registry() -> tuple[RegisteredStationAdapter, ...]:
    """Central typed registry — add future stations/channels here without rewriting the UI."""
    return (
        RegisteredStationAdapter(
            capability_id="intake.grievance_classification",
            station_id="intake",
            label="Grievance Intake & Classification",
            contract_version="1.0.0",
            check_availability=lambda ctx: (
                "ready" if ctx.get("employee_published") else "not_configured",
                None
                if ctx.get("employee_published")
                else "Department AI employee has no active published revision yet.",
            ),
        ),
        RegisteredStationAdapter(
            capability_id="evidence.proof_verification",
            station_id="evidence",
            label="Evidence Lab & Proof Verification",
            contract_version="1.0.0",
        ),
        RegisteredStationAdapter(
            capability_id="memory.scoped_department_store",
            station_id="memory",
            label="Scoped Memory & Knowledge Library",
            contract_version="1.0.0",
            check_availability=lambda ctx: (
                "ready" if ctx.get("memory_table_ready", True) else "not_available",
                None
                if ctx.get("memory_table_ready", True)
                else "Department memory tables are unavailable.",
            ),
        ),
        RegisteredStationAdapter(
            capability_id="contacts.directory",
            station_id="contacts",
            label="Authorized Contact Directory",
            contract_version="1.0.0",
            check_availability=lambda ctx: (
                "ready" if ctx.get("active_contact_count", 0) > 0 else "not_configured",
                None
                if ctx.get("active_contact_count", 0) > 0
                else "No active external contact directory uploaded for this department.",
            ),
        ),
        RegisteredStationAdapter(
            capability_id="field_ops.contractor_dispatch",
            station_id="field_ops",
            label="Contractor Dispatch & Field Visit Scheduling",
            contract_version="1.0.0",
            check_availability=lambda ctx: (
                "ready" if ctx.get("field_ops_ready", True) else "not_available",
                None
                if ctx.get("field_ops_ready", True)
                else "Contractor assignment or visit schedule tables are unavailable.",
            ),
        ),
        RegisteredStationAdapter(
            capability_id="comms.gmail.email",
            station_id="comms",
            label="Department Gmail Coordination",
            contract_version="1.0.0",
            channel="email",
            provider="gmail",
            check_availability=lambda ctx: (
                "ready" if ctx.get("gmail_connected") else "not_configured",
                None
                if ctx.get("gmail_connected")
                else "Department Gmail mailbox is not connected yet.",
            ),
        ),
        RegisteredStationAdapter(
            capability_id="comms.whatsapp.meta_cloud",
            station_id="comms",
            label="Meta WhatsApp Cloud Coordination",
            contract_version="1.0.0",
            channel="whatsapp",
            provider="meta_cloud",
            check_availability=_meta_whatsapp_availability,
        ),
        RegisteredStationAdapter(
            capability_id="comms.whatsapp.read",
            station_id="comms",
            label="WhatsApp Coordination (Plug-in Slot)",
            contract_version="0.1.0",
            channel="whatsapp",
            provider="twilio",
            check_availability=_twilio_whatsapp_availability,
        ),
        RegisteredStationAdapter(
            capability_id="comms.voice.fallback",
            station_id="comms",
            label="Voice Call Fallback (ElevenLabs)",
            contract_version="1.0.0",
            channel="voice",
            provider="elevenlabs",
            check_availability=_voice_fallback_availability,
        ),
        RegisteredStationAdapter(
            capability_id="comms.email.transactional",
            station_id="comms",
            label="Citizen Transactional Email (Resend)",
            contract_version="1.0.0",
            channel="email",
            provider="resend",
            check_availability=_transactional_email_availability,
        ),
        RegisteredStationAdapter(
            capability_id="queue.durable_workflows",
            station_id="queue",
            label="PostgreSQL Queue & Durable Waits",
            contract_version="1.0.0",
        ),
        RegisteredStationAdapter(
            capability_id="feedback.citizen_consultation",
            station_id="feedback",
            label="Citizen Verification & Consultation",
            contract_version="1.0.0",
        ),
        RegisteredStationAdapter(
            capability_id="officer_review.approvals",
            station_id="officer_review",
            label="Officer Review & Approvals Gate",
            contract_version="1.0.0",
        ),
        RegisteredStationAdapter(
            capability_id="avatar.employee_runtime",
            station_id="avatar",
            label="Autonomous AI Employee Runtime",
            contract_version="1.0.0",
            check_availability=lambda ctx: (
                "ready" if ctx.get("employee_published") else "not_configured",
                None
                if ctx.get("employee_published")
                else "Publish an AI employee revision in AI Studio to activate execution.",
            ),
        ),
    )


CAPABILITY_REGISTRY: tuple[RegisteredStationAdapter, ...] = _build_capability_registry()


class LiveOfficeService:
    """Strictly read-only, department-isolated projection service for Admin Live Office."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def _resolve_department(self, conn: Any, department_ref: str) -> dict[str, Any]:
        cleaned = (department_ref or "").strip()
        if not cleaned:
            raise HTTPException(status_code=400, detail="Department identifier is required.")
        try:
            dep_uuid = str(UUID(cleaned))
            row = conn.execute(
                """
                SELECT id, source_department_id, department_name, service_scope, is_active
                FROM app.departments
                WHERE id = %s::uuid
                LIMIT 1
                """,
                (dep_uuid,),
            ).fetchone()
        except ValueError:
            row = conn.execute(
                """
                SELECT id, source_department_id, department_name, service_scope, is_active
                FROM app.departments
                WHERE UPPER(source_department_id) = UPPER(%s)
                LIMIT 1
                """,
                (cleaned,),
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Department not found.")
        return {
            "id": str(row[0]),
            "code": str(row[1]),
            "name": str(row[2]),
            "service_scope": str(row[3]) if row[3] else None,
            "is_active": bool(row[4]),
        }

    def _resolve_capabilities(
        self, conn: Any, dept: dict[str, Any], *, employee_published: bool
    ) -> list[CapabilityAdapterDescriptor]:
        contact_cnt = _safe_table_scalar(
            conn,
            "sp_lo_cap_contacts",
            """
            SELECT count(*) FROM app.field_contacts
            WHERE department_id = %s::uuid AND is_active = true
            """,
            (dept["id"],),
        )
        m_rows = _safe_table_query(
            conn,
            "sp_lo_cap_gmail",
            """
            SELECT status FROM app.department_mailbox_connections
            WHERE department_id = %s::uuid
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (dept["id"],),
        )
        gmail_connected = bool(
            m_rows and str(m_rows[0][0]).lower() in {"connected", "active"}
        )
        wa_active_windows = _safe_table_scalar(
            conn,
            "sp_lo_cap_wa_win",
            """
            SELECT count(*) FROM app.whatsapp_service_windows
            WHERE expires_at > now()
              AND COALESCE(upper(opt_out_status), 'OPTED_IN') <> 'OPTED_OUT'
            """,
        )
        field_ops_rows = _safe_table_query(
            conn,
            "sp_lo_cap_field_ops",
            "SELECT to_regclass('app.contractor_assignments')",
        )
        field_ops_ready = bool(field_ops_rows and field_ops_rows[0][0] is not None)

        ctx = {
            "employee_published": employee_published,
            "active_contact_count": contact_cnt,
            "gmail_connected": gmail_connected,
            "memory_table_ready": True,
            "field_ops_ready": field_ops_ready,
            "whatsapp_provider": getattr(self._settings, "whatsapp_provider", "twilio"),
            "whatsapp_enabled": bool(getattr(self._settings, "whatsapp_enabled", False)),
            "whatsapp_send_enabled": bool(getattr(self._settings, "whatsapp_send_enabled", False)),
            "meta_whatsapp_has_token": bool(
                getattr(self._settings, "meta_whatsapp_access_token", None)
            ),
            "meta_whatsapp_has_phone_id": bool(
                getattr(self._settings, "meta_whatsapp_phone_number_id", None)
            ),
            "twilio_whatsapp_has_sender": bool(
                getattr(self._settings, "twilio_whatsapp_sender", None)
                or getattr(self._settings, "twilio_whatsapp_from", None)
            ),
            "whatsapp_active_windows": wa_active_windows,
            "voice_integration_enabled": bool(
                getattr(self._settings, "voice_integration_enabled", False)
            ),
            "voice_live_calls_enabled": bool(
                getattr(self._settings, "voice_live_calls_enabled", False)
            ),
            "voice_has_el_key": bool(getattr(self._settings, "voice_elevenlabs_api_key", None)),
            "email_delivery_mode": getattr(self._settings, "email_delivery_mode", "disabled"),
            "email_has_resend": bool(getattr(self._settings, "resend_api_key", None)),
        }
        descriptors: list[CapabilityAdapterDescriptor] = []
        for adapter in CAPABILITY_REGISTRY:
            avail, reason = adapter.check_availability(ctx)
            descriptors.append(
                CapabilityAdapterDescriptor(
                    capability_id=adapter.capability_id,
                    station_id=adapter.station_id,
                    label=adapter.label,
                    contract_version=adapter.contract_version,
                    availability=avail,
                    reason=reason,
                    channel=adapter.channel,
                    provider=adapter.provider,
                )
            )
        return descriptors

    def list_specialists(self) -> LiveOfficeSpecialistsResponse:
        """Return real 7-specialist contracts + dynamic DB-discovered configured employees."""
        from app.features.specialists.registry import SPECIALIST_DEFINITIONS, SPECIALIST_ORDER
        from app.features.specialists.runtime_bridge import (
            SPECIALIST_GRAPH_REVISION,
            SPECIALIST_RUNTIME_OWNERS,
        )
        from app.features.v4_runtime.runner import get_v4_worker_handler
        from app.services.canonical_catalog_service import discover_configured_employees

        items: list[LiveOfficeSpecialistDescriptor] = []
        for sid in SPECIALIST_ORDER:
            defn = SPECIALIST_DEFINITIONS[sid]
            owner = SPECIALIST_RUNTIME_OWNERS[sid]
            items.append(
                LiveOfficeSpecialistDescriptor(
                    specialist_id=defn.specialist_id,
                    display_name=defn.display_name,
                    capability_code=defn.capability_code,
                    station_id=defn.station_id,
                    memory_scope=defn.memory_scope,
                    allowed_tools=list(defn.allowed_tools),
                    uses_llm_on_tick=defn.uses_llm_on_tick,
                    can_auto_reject=defn.can_auto_reject,
                    runtime_entrypoint=owner["entrypoint"],
                    job_type=owner["job_type"],
                    pinned_revision=owner["pinned_revision"],
                )
            )

        configured_codes: list[str] = []
        source_label = "db_unavailable"
        if self._settings.database_url:
            try:
                with open_backend_service_transaction(self._settings) as conn:
                    emps = discover_configured_employees(conn)
                    configured_codes = [e.source_department_id for e in emps]
                    source_label = "app.department_agents"
            except Exception as exc:
                logger.warning("Specialist employee discovery unavailable: %s", type(exc).__name__)
                source_label = "db_unavailable"

        return LiveOfficeSpecialistsResponse(
            specialists=items,
            parallel_controller_registered=get_v4_worker_handler(SPECIALIST_GRAPH_REVISION)
            is not None,
            configured_department_codes=configured_codes,
            configured_departments_source=source_label,
            snapshot_watermark=datetime.now(UTC),
        )

    def list_departments(self) -> LiveOfficeDepartmentsResponse:
        now = datetime.now(UTC)
        with open_backend_service_transaction(self._settings) as conn:
            rows = conn.execute(
                """
                SELECT
                    d.id,
                    d.source_department_id,
                    d.department_name,
                    d.service_scope,
                    d.is_active,
                    da.employee_name,
                    COALESCE(da.status, 'unconfigured') AS employee_status,
                    dar.revision_number,
                    (SELECT count(*) FROM app.grievances g WHERE g.department_id = d.id) AS g_cnt,
                    (
                        SELECT count(*) FROM app.workflow_jobs wj
                        LEFT JOIN app.grievances g2 ON g2.id = wj.grievance_id
                        WHERE COALESCE(wj.department_id, g2.department_id) = d.id
                          AND wj.status = 'LEASED'
                          AND wj.lease_until > now()
                    ) AS active_cnt,
                    (
                        SELECT count(*) FROM app.v4_workflow_threads t
                        WHERE t.department_code = d.source_department_id
                          AND t.status = 'WAITING'
                    ) AS waiting_cnt,
                    (
                        SELECT count(*) FROM app.ai_action_approvals ap
                        WHERE ap.department_id = d.id AND ap.status = 'PENDING'
                    ) AS review_cnt
                FROM app.departments d
                LEFT JOIN app.department_agents da ON da.department_id = d.id
                LEFT JOIN app.department_agent_revisions dar
                  ON dar.id = da.active_published_revision_id
                ORDER BY
                    CASE WHEN da.id IS NOT NULL THEN 0 ELSE 1 END,
                    d.source_department_id
                """
            ).fetchall()
        items = [
            LiveOfficeDepartmentOption(
                department_id=str(r[0]),
                department_code=str(r[1]),
                department_name=str(r[2]),
                service_scope=str(r[3]) if r[3] else None,
                is_active=bool(r[4]),
                employee_name=str(r[5]) if r[5] else None,
                employee_status=str(r[6]),
                active_revision_number=int(r[7]) if r[7] is not None else None,
                grievance_count=int(r[8] or 0),
                active_task_count=int(r[9] or 0),
                waiting_count=int(r[10] or 0),
                officer_review_count=int(r[11] or 0),
            )
            for r in rows
        ]
        return LiveOfficeDepartmentsResponse(items=items, snapshot_watermark=now)

    def get_department_snapshot(
        self,
        department_ref: str,
        *,
        search: str | None = None,
        status_filter: str | None = None,
        limit: int = 30,
    ) -> LiveOfficeSnapshotResponse:
        now = datetime.now(UTC)
        safe_limit = max(1, min(int(limit), 50))
        with open_backend_service_transaction(self._settings) as conn:
            dept = self._resolve_department(conn, department_ref)
            dept_id = dept["id"]
            dept_code = dept["code"]

            emp_row = conn.execute(
                """
                SELECT
                    da.id, da.employee_name, da.status, da.model_provider, da.model_name,
                    da.active_published_revision_id, dar.revision_number
                FROM app.department_agents da
                LEFT JOIN app.department_agent_revisions dar
                  ON dar.id = da.active_published_revision_id
                WHERE da.department_id = %s::uuid
                LIMIT 1
                """,
                (dept_id,),
            ).fetchone()
            employee_published = bool(emp_row and emp_row[5] is not None)
            capabilities = self._resolve_capabilities(
                conn, dept, employee_published=employee_published
            )

            # Active leased jobs strictly scoped to this department.
            active_job_rows = conn.execute(
                """
                SELECT
                    j.id, j.job_type, j.grievance_id, g.tracking_ref, g.status,
                    j.status, j.lease_owner, j.heartbeat_at, j.lease_until,
                    j.attempt_count, j.created_at, t.checkpoint_cursor
                FROM app.workflow_jobs j
                LEFT JOIN app.grievances g ON g.id = j.grievance_id
                LEFT JOIN app.v4_workflow_threads t ON t.grievance_id = j.grievance_id
                WHERE COALESCE(j.department_id, g.department_id) = %s::uuid
                  AND j.status = 'LEASED'
                  AND j.lease_until IS NOT NULL
                  AND j.lease_until > now()
                ORDER BY j.heartbeat_at DESC NULLS LAST, j.updated_at DESC
                LIMIT 10
                """,
                (dept_id,),
            ).fetchall()

            active_tasks: list[LiveOfficeActiveTask] = []
            for aj in active_job_rows:
                st_id, act_lbl = map_activity_to_station_and_label(
                    canonical_status=aj[4],
                    workflow_cursor=aj[11],
                    job_type=aj[1],
                    job_status=aj[5],
                )
                active_tasks.append(
                    LiveOfficeActiveTask(
                        job_id=str(aj[0]),
                        job_type=str(aj[1]),
                        case_id=str(aj[2]) if aj[2] else None,
                        tracking_ref=str(aj[3]) if aj[3] else None,
                        station_id=st_id,
                        activity_label=act_lbl,
                        worker_job_state=str(aj[5]),
                        lease_owner=str(aj[6]) if aj[6] else None,
                        heartbeat_at=aj[7],
                        lease_until=aj[8],
                        attempt_count=int(aj[9] or 0),
                        started_at=aj[10],
                    )
                )

            # Last recorded job activity (NOT a daemon heartbeat — no daemon table exists).
            hb_row = conn.execute(
                """
                SELECT MAX(COALESCE(j.heartbeat_at, j.updated_at))
                FROM app.workflow_jobs j
                LEFT JOIN app.grievances g ON g.id = j.grievance_id
                WHERE COALESCE(j.department_id, g.department_id) = %s::uuid
                """,
                (dept_id,),
            ).fetchone()
            last_job_ts = hb_row[0] if hb_row else None
            job_age: float | None = None
            if last_job_ts is not None:
                job_age = max(0.0, (now - last_job_ts).total_seconds())

            last_lease_hb: datetime | None = None
            lease_hb_age: float | None = None
            if active_tasks:
                freshness: WorkerFreshness = "active"
                primary = active_tasks[0]
                last_lease_hb = primary.heartbeat_at
                if last_lease_hb is not None:
                    lease_hb_age = max(0.0, (now - last_lease_hb).total_seconds())
                    if lease_hb_age > _STALE_HEARTBEAT_SECONDS:
                        freshness = "stale"
                cur_station = primary.station_id
                cur_label = primary.activity_label
                cur_case_id = primary.case_id
                cur_tracking_ref = primary.tracking_ref
                inst_note = (
                    "Active lease heartbeat is older than 3 minutes; lease may be stalled."
                    if freshness == "stale"
                    else None
                )
            else:
                # No daemon heartbeat source exists in the DB, so do not fabricate online/offline.
                freshness = "unknown"
                cur_station = "avatar"
                cur_label = "No Active Job" if employee_published else "Unconfigured"
                cur_case_id = None
                cur_tracking_ref = None
                inst_note = (
                    "No published AI employee revision; worker daemon heartbeat not recorded."
                    if not employee_published
                    else (
                        "No active leased jobs. Worker daemon health is unknown "
                        "(no separate daemon heartbeat table); last job activity shown separately."
                    )
                )

            employee = LiveOfficeEmployeeState(
                employee_id=str(emp_row[0]) if emp_row else None,
                employee_name=str(emp_row[1]) if emp_row else f"{dept['name']} AI (Unconfigured)",
                status=str(emp_row[2]) if emp_row else "unconfigured",
                model_provider=str(emp_row[3]) if emp_row and emp_row[3] else None,
                model_name=str(emp_row[4]) if emp_row and emp_row[4] else None,
                active_revision_id=str(emp_row[5]) if emp_row and emp_row[5] else None,
                active_revision_number=(
                    int(emp_row[6]) if emp_row and emp_row[6] is not None else None
                ),
                worker_freshness=freshness,
                daemon_heartbeat_available=False,
                last_heartbeat_at=last_lease_hb,
                heartbeat_age_seconds=(
                    round(lease_hb_age, 1) if lease_hb_age is not None else None
                ),
                last_job_activity_at=last_job_ts,
                job_activity_age_seconds=round(job_age, 1) if job_age is not None else None,
                current_station_id=cur_station,
                current_activity_label=cur_label,
                current_case_id=cur_case_id,
                current_tracking_ref=cur_tracking_ref,
                active_tasks=active_tasks,
                instrumentation_note=inst_note,
            )

            # Counts strictly scoped to dept_id / dept_code; separate open vs closed-case failures.
            j_counts = conn.execute(
                """
                SELECT
                    count(*) FILTER (
                        WHERE j.status = 'PENDING'
                          AND COALESCE(g.status, '') NOT IN ('CLOSED', 'REJECTED')
                    ),
                    count(*) FILTER (
                        WHERE j.status = 'FAILED'
                          AND COALESCE(g.status, '') NOT IN ('CLOSED', 'REJECTED')
                    ),
                    count(*) FILTER (
                        WHERE j.status = 'DEAD_LETTER'
                          AND COALESCE(g.status, '') NOT IN ('CLOSED', 'REJECTED')
                    ),
                    count(*) FILTER (
                        WHERE j.status IN ('FAILED', 'DEAD_LETTER')
                          AND COALESCE(g.status, '') IN ('CLOSED', 'REJECTED')
                    )
                FROM app.workflow_jobs j
                LEFT JOIN app.grievances g ON g.id = j.grievance_id
                WHERE COALESCE(j.department_id, g.department_id) = %s::uuid
                """,
                (dept_id,),
            ).fetchone()
            w_cnt = conn.execute(
                """
                SELECT
                    count(*) FILTER (WHERE status = 'WAITING'),
                    count(*) FILTER (
                        WHERE status = 'WAITING'
                          AND (
                              checkpoint_cursor ILIKE '%%OFFICER%%'
                              OR checkpoint_cursor ILIKE '%%REVIEW%%'
                              OR checkpoint_cursor ILIKE '%%UNCERTAIN%%'
                          )
                    )
                FROM app.v4_workflow_threads
                WHERE department_code = %s
                """,
                (dept_code,),
            ).fetchone()
            aw_cnt = conn.execute(
                """
                SELECT count(*)
                FROM app.v4_workflow_waits w
                JOIN app.v4_workflow_threads t ON t.id = w.thread_id
                WHERE t.department_code = %s AND w.status = 'WAITING'
                """,
                (dept_code,),
            ).fetchone()
            ap_cnt = conn.execute(
                "SELECT count(*) FROM app.ai_action_approvals WHERE department_id = %s::uuid AND status = 'PENDING'",
                (dept_id,),
            ).fetchone()
            mem_cnt = conn.execute(
                """
                SELECT
                    count(*) FILTER (WHERE review_status = 'approved' AND revoked_at IS NULL),
                    count(*) FILTER (WHERE review_status = 'pending_review' AND revoked_at IS NULL)
                FROM app.agent_memory_records
                WHERE department_id = %s::uuid
                """,
                (dept_id,),
            ).fetchone()
            k_cnt = conn.execute(
                """
                SELECT count(*) FROM app.department_knowledge_sources
                WHERE department_id = %s::uuid AND is_active = true AND deleted_at IS NULL
                """,
                (dept_id,),
            ).fetchone()

            # Unfiltered department total keeps workstation counts invariant under search/filter.
            dept_total_grievances = int(
                conn.execute(
                    "SELECT count(*) FROM app.grievances WHERE department_id = %s::uuid",
                    (dept_id,),
                ).fetchone()[0]
            )

            # Compact searchable grievance list (strictly scoped to dept_id).
            g_clauses = ["g.department_id = %s::uuid"]
            g_params: list[Any] = [dept_id]
            if status_filter and status_filter != "all":
                g_clauses.append("g.status = %s")
                g_params.append(status_filter)
            if search and search.strip():
                esc = search.strip().replace("!", "!!").replace("%", "!%").replace("_", "!_")
                pat = f"%{esc}%"
                g_clauses.append(
                    "(g.tracking_ref ILIKE %s ESCAPE '!' OR g.title ILIKE %s ESCAPE '!')"
                )
                g_params.extend([pat, pat])
            g_where = " AND ".join(g_clauses)

            g_total = int(
                conn.execute(
                    f"SELECT count(*) FROM app.grievances g WHERE {g_where}",
                    tuple(g_params),
                ).fetchone()[0]
            )
            g_rows = conn.execute(
                f"""
                SELECT
                    g.id, g.tracking_ref, g.title, g.priority, g.status,
                    g.sla_due_at, g.is_sensitive, g.identity_hiding, g.updated_at,
                    t.checkpoint_cursor, t.status AS wf_status, t.epoch,
                    lj.status AS job_status, lj.job_type
                FROM app.grievances g
                LEFT JOIN app.v4_workflow_threads t ON t.grievance_id = g.id
                LEFT JOIN LATERAL (
                    SELECT j.status, j.job_type
                    FROM app.workflow_jobs j
                    WHERE j.grievance_id = g.id
                    ORDER BY j.updated_at DESC
                    LIMIT 1
                ) lj ON true
                WHERE {g_where}
                ORDER BY
                    CASE g.priority WHEN 'CRITICAL' THEN 0 WHEN 'HIGH' THEN 1 WHEN 'MEDIUM' THEN 2 ELSE 3 END,
                    g.updated_at DESC
                LIMIT %s
                """,
                tuple([*g_params, safe_limit]),
            ).fetchall()

            grievances: list[LiveOfficeGrievanceRow] = []
            for gr in g_rows:
                st_id, act_lbl = map_activity_to_station_and_label(
                    canonical_status=gr[4],
                    workflow_cursor=gr[9],
                    workflow_status=gr[10],
                    job_type=gr[13],
                    job_status=gr[12],
                    is_sensitive=bool(gr[6]),
                )
                grievances.append(
                    LiveOfficeGrievanceRow(
                        case_id=str(gr[0]),
                        tracking_ref=str(gr[1]),
                        title=_safe_text(gr[2], max_len=140),
                        priority=str(gr[3]),
                        canonical_status=str(gr[4]),
                        workflow_phase=str(gr[9]) if gr[9] else None,
                        workflow_status=str(gr[10]) if gr[10] else None,
                        epoch=int(gr[11]) if gr[11] is not None else None,
                        worker_job_state=str(gr[12]) if gr[12] else None,
                        activity_label=act_lbl,
                        station_id=st_id,
                        sla_due_at=gr[5],
                        is_sensitive=bool(gr[6]),
                        identity_hiding=bool(gr[7]),
                        updated_at=gr[8],
                    )
                )

            # Recent activity strip strictly for this department's grievances.
            ev_rows = conn.execute(
                """
                SELECT
                    e.event_id, e.occurred_at, e.event_type, e.actor_kind,
                    e.grievance_id, g.tracking_ref, e.workflow_run_id, e.safe_payload
                FROM app.execution_events e
                JOIN app.grievances g ON g.id = e.grievance_id
                WHERE g.department_id = %s::uuid
                ORDER BY e.occurred_at DESC, e.seq_id DESC
                LIMIT 15
                """,
                (dept_id,),
            ).fetchall()
            recent_activity: list[LiveOfficeActivityStripItem] = []
            for ev in ev_rows:
                st_id, act_lbl = map_activity_to_station_and_label(event_type=str(ev[2]))
                payload = ev[7] if isinstance(ev[7], dict) else {}
                raw_sum = (
                    payload.get("summary")
                    or payload.get("safe_summary")
                    or payload.get("reason")
                    or str(ev[2])
                )
                recent_activity.append(
                    LiveOfficeActivityStripItem(
                        event_id=str(ev[0]),
                        timestamp=ev[1],
                        station_id=st_id,
                        activity_label=act_lbl,
                        actor_kind=str(ev[3]),
                        case_id=str(ev[4]) if ev[4] else None,
                        tracking_ref=str(ev[5]) if ev[5] else None,
                        run_id=str(ev[6]) if ev[6] else None,
                        status=str(payload.get("status") or ""),
                        summary=_safe_text(raw_sum, max_len=180),
                        source_table="app.execution_events",
                        source_id=str(ev[0]),
                    )
                )

            # Lightweight per-station counts for the pixel floor plan (unfiltered dept-wide).
            counts = LiveOfficeCounts(
                total_grievances=dept_total_grievances,
                active_tasks=len(active_tasks),
                queued_jobs=int(j_counts[0] or 0) if j_counts else 0,
                deferred_retry_jobs=int(j_counts[1] or 0) if j_counts else 0,
                failed_or_dlq_jobs=int(j_counts[2] or 0) if j_counts else 0,
                closed_case_failed_jobs=int(j_counts[3] or 0) if j_counts else 0,
                waiting_cases=int(w_cnt[0] or 0) if w_cnt else 0,
                armed_waits=int(aw_cnt[0] or 0) if aw_cnt else 0,
                officer_review_cases=int(w_cnt[1] or 0) if w_cnt else 0,
                pending_approvals=int(ap_cnt[0] or 0) if ap_cnt else 0,
                trusted_memories=int(mem_cnt[0] or 0) if mem_cnt else 0,
                pending_memories=int(mem_cnt[1] or 0) if mem_cnt else 0,
                active_knowledge_docs=int(k_cnt[0] or 0) if k_cnt else 0,
            )

            ev_cnt = _safe_table_scalar(
                conn,
                "sp_lo_cnt_ev",
                """
                SELECT count(*) FROM app.execution_events e
                JOIN app.grievances g ON g.id = e.grievance_id
                WHERE g.department_id = %s::uuid
                """,
                (dept_id,),
            )
            comm_cnt = _safe_table_scalar(
                conn,
                "sp_lo_cnt_comm",
                "SELECT count(*) FROM app.field_work_communications WHERE department_id = %s::uuid",
                (dept_id,),
            )
            wa_disp_cnt = _safe_table_scalar(
                conn,
                "sp_lo_cnt_wa",
                "SELECT count(*) FROM app.whatsapp_dispatches WHERE department_id = %s::uuid",
                (dept_id,),
            )
            wa_queued_cnt = _safe_table_scalar(
                conn,
                "sp_lo_cnt_wa_q",
                """
                SELECT count(*) FROM app.whatsapp_dispatches
                WHERE department_id = %s::uuid AND status IN ('QUEUED', 'PENDING', 'RETRY')
                """,
                (dept_id,),
            )
            ccl_rows = _safe_table_query(
                conn,
                "sp_lo_cnt_ccl",
                """
                SELECT
                    count(*),
                    count(*) FILTER (WHERE upper(delivery_status) IN ('QUEUED', 'PENDING')),
                    count(*) FILTER (WHERE upper(audience) = 'CITIZEN')
                FROM app.contractor_communication_logs ccl
                JOIN app.grievances g ON g.id = ccl.grievance_id
                WHERE g.department_id = %s::uuid
                """,
                (dept_id,),
            )
            ccl_total = int(ccl_rows[0][0] or 0) if ccl_rows else 0
            ccl_queued = int(ccl_rows[0][1] or 0) if ccl_rows else 0
            ccl_citizen = int(ccl_rows[0][2] or 0) if ccl_rows else 0

            ca_rows = _safe_table_query(
                conn,
                "sp_lo_cnt_ca",
                """
                SELECT
                    count(*),
                    count(*) FILTER (WHERE upper(assignment_status) IN ('ACCEPTED', 'IN_PROGRESS')),
                    count(*) FILTER (WHERE upper(assignment_status) = 'PENDING_CONFIRMATION'),
                    count(DISTINCT contractor_contact_id) FILTER (
                        WHERE upper(assignment_status) IN ('PENDING_CONFIRMATION', 'ACCEPTED', 'IN_PROGRESS')
                    )
                FROM app.contractor_assignments
                WHERE department_id = %s::uuid
                """,
                (dept_id,),
            )
            ca_total = int(ca_rows[0][0] or 0) if ca_rows else 0
            ca_active = int(ca_rows[0][1] or 0) if ca_rows else 0
            ca_pending = int(ca_rows[0][2] or 0) if ca_rows else 0
            active_assigned_contractors = int(ca_rows[0][3] or 0) if ca_rows else 0

            fvs_rows = _safe_table_query(
                conn,
                "sp_lo_cnt_fvs",
                """
                SELECT
                    count(*),
                    count(*) FILTER (WHERE upper(schedule_status) IN ('SCHEDULED', 'RESCHEDULED'))
                FROM app.field_visit_schedules
                WHERE department_id = %s::uuid
                """,
                (dept_id,),
            )
            fvs_total = int(fvs_rows[0][0] or 0) if fvs_rows else 0
            fvs_scheduled = int(fvs_rows[0][1] or 0) if fvs_rows else 0

            fwt_rows = _safe_table_query(
                conn,
                "sp_lo_cnt_fwt",
                """
                SELECT
                    count(*),
                    count(*) FILTER (WHERE upper(workflow_state) NOT IN ('COMPLETED', 'CANCELLED', 'CLOSED'))
                FROM app.field_work_tasks
                WHERE department_id = %s::uuid
                """,
                (dept_id,),
            )
            fwt_total = int(fwt_rows[0][0] or 0) if fwt_rows else 0
            fwt_open = int(fwt_rows[0][1] or 0) if fwt_rows else 0

            consult_cnt = _safe_table_scalar(
                conn,
                "sp_lo_cnt_consult",
                """
                SELECT count(*) FROM app.v4_consultation_cycles c
                JOIN app.grievances g ON g.id = c.grievance_id
                WHERE g.department_id = %s::uuid AND c.status = 'ACTIVE'
                """,
                (dept_id,),
            )
            notif_cnt = _safe_table_scalar(
                conn,
                "sp_lo_cnt_notif",
                """
                SELECT count(*) FROM app.notifications n
                JOIN app.grievances g ON g.id = n.grievance_id
                WHERE g.department_id = %s::uuid
                """,
                (dept_id,),
            )
            proof_cnt = _safe_table_scalar(
                conn,
                "sp_lo_cnt_proof",
                """
                SELECT count(*) FROM app.v4_proof_evidence pe
                JOIN app.grievances g ON g.id = pe.case_id
                WHERE g.department_id = %s::uuid
                """,
                (dept_id,),
            )
            ce_rows = _safe_table_query(
                conn,
                "sp_lo_cnt_ce",
                """
                SELECT
                    count(*),
                    count(*) FILTER (WHERE upper(verification_status) IN ('PENDING', 'PENDING_REVIEW', 'SUBMITTED'))
                FROM app.contractor_completion_evidence ce
                JOIN app.grievances g ON g.id = ce.grievance_id
                WHERE g.department_id = %s::uuid
                """,
                (dept_id,),
            )
            ce_total = int(ce_rows[0][0] or 0) if ce_rows else 0
            ce_pending = int(ce_rows[0][1] or 0) if ce_rows else 0

            att_cnt = _safe_table_scalar(
                conn,
                "sp_lo_cnt_att",
                """
                SELECT count(*) FROM app.grievance_attachments ga
                JOIN app.grievances g ON g.id = ga.grievance_id
                WHERE g.department_id = %s::uuid AND ga.deleted_at IS NULL
                """,
                (dept_id,),
            )
            active_contacts = _safe_table_scalar(
                conn,
                "sp_lo_cnt_fc",
                """
                SELECT count(*) FROM app.field_contacts
                WHERE department_id = %s::uuid AND is_active = true
                """,
                (dept_id,),
            )

            # Merge recent automation records into the department Event feed.
            extra_recent_ca = _safe_table_query(
                conn,
                "sp_lo_rec_ca",
                """
                SELECT ca.id, ca.updated_at, ca.assignment_status, ca.grievance_id, g.tracking_ref,
                       ca.visit_date
                FROM app.contractor_assignments ca
                JOIN app.grievances g ON g.id = ca.grievance_id
                WHERE ca.department_id = %s::uuid
                ORDER BY ca.updated_at DESC
                LIMIT 8
                """,
                (dept_id,),
            )
            for row in extra_recent_ca:
                if row[1] is None:
                    continue
                recent_activity.append(
                    LiveOfficeActivityStripItem(
                        event_id=f"ca:{row[0]}",
                        timestamp=row[1],
                        station_id="field_ops",
                        activity_label=f"Assignment {str(row[2]).replace('_', ' ').title()}",
                        actor_kind="contractor_ops",
                        case_id=str(row[3]) if row[3] else None,
                        tracking_ref=str(row[4]) if row[4] else None,
                        status=str(row[2]),
                        summary=_safe_text(
                            f"Contractor assignment {row[2]}"
                            + (f" · visit {row[5]}" if row[5] else ""),
                            max_len=180,
                        ),
                        source_table="app.contractor_assignments",
                        source_id=str(row[0]),
                    )
                )

            extra_recent_ce = _safe_table_query(
                conn,
                "sp_lo_rec_ce",
                """
                SELECT ce.id, COALESCE(ce.reviewed_at, ce.submitted_at), ce.verification_status,
                       ce.grievance_id, g.tracking_ref, ce.original_filename
                FROM app.contractor_completion_evidence ce
                JOIN app.grievances g ON g.id = ce.grievance_id
                WHERE g.department_id = %s::uuid
                ORDER BY COALESCE(ce.reviewed_at, ce.submitted_at) DESC
                LIMIT 6
                """,
                (dept_id,),
            )
            for row in extra_recent_ce:
                if row[1] is None:
                    continue
                recent_activity.append(
                    LiveOfficeActivityStripItem(
                        event_id=f"ce:{row[0]}",
                        timestamp=row[1],
                        station_id="evidence",
                        activity_label=f"Proof {str(row[2]).replace('_', ' ').title()}",
                        actor_kind="contractor",
                        case_id=str(row[3]) if row[3] else None,
                        tracking_ref=str(row[4]) if row[4] else None,
                        status=str(row[2]),
                        summary=_safe_text(
                            f"Completion photo {row[5] or 'upload'} ({row[2]})",
                            max_len=180,
                        ),
                        source_table="app.contractor_completion_evidence",
                        source_id=str(row[0]),
                    )
                )

            extra_recent_ccl = _safe_table_query(
                conn,
                "sp_lo_rec_ccl",
                """
                SELECT ccl.id, ccl.attempted_at, ccl.channel, ccl.audience, ccl.event_stage,
                       ccl.delivery_status, ccl.provider_name, ccl.grievance_id, g.tracking_ref,
                       ccl.error_code
                FROM app.contractor_communication_logs ccl
                JOIN app.grievances g ON g.id = ccl.grievance_id
                WHERE g.department_id = %s::uuid
                ORDER BY ccl.attempted_at DESC
                LIMIT 8
                """,
                (dept_id,),
            )
            for row in extra_recent_ccl:
                if row[1] is None:
                    continue
                is_citizen = str(row[3] or "").upper() == "CITIZEN"
                err_suffix = f" ({row[9]})" if row[9] else ""
                recent_activity.append(
                    LiveOfficeActivityStripItem(
                        event_id=f"ccl:{row[0]}",
                        timestamp=row[1],
                        station_id="feedback" if is_citizen else "comms",
                        activity_label=f"{str(row[2]).title()} {str(row[5]).replace('_', ' ').title()}",
                        actor_kind=str(row[6] or row[2]),
                        case_id=str(row[7]) if row[7] else None,
                        tracking_ref=str(row[8]) if row[8] else None,
                        status=str(row[5]),
                        summary=_safe_text(
                            f"{row[3]} · {row[4]} via {row[6]}{err_suffix}",
                            max_len=180,
                        ),
                        source_table="app.contractor_communication_logs",
                        source_id=str(row[0]),
                    )
                )

            recent_activity.sort(key=lambda item: item.timestamp, reverse=True)
            recent_activity = recent_activity[:20]

            caps_by_station: dict[StationId, list[CapabilityAdapterDescriptor]] = {
                s: [] for s in STATION_ORDER
            }
            for c in capabilities:
                caps_by_station[c.station_id].append(c)

            # tuple = (active_count, queue_count, waiting_count, history_count, archived_count)
            station_metrics: dict[StationId, tuple[int, int, int, int, int]] = {
                "intake": (
                    sum(1 for t in active_tasks if t.station_id == "intake"),
                    counts.queued_jobs,
                    0,
                    counts.total_grievances,
                    0,
                ),
                "evidence": (
                    sum(1 for t in active_tasks if t.station_id == "evidence"),
                    ce_pending,
                    0,
                    proof_cnt + ce_total + att_cnt,
                    0,
                ),
                "memory": (
                    0,
                    counts.pending_memories,
                    0,
                    counts.trusted_memories + counts.active_knowledge_docs,
                    0,
                ),
                "contacts": (
                    active_assigned_contractors,
                    0,
                    0,
                    active_contacts,
                    0,
                ),
                "field_ops": (
                    ca_active,
                    fvs_scheduled + fwt_open,
                    ca_pending,
                    ca_total + fvs_total + fwt_total,
                    0,
                ),
                "comms": (
                    sum(1 for t in active_tasks if t.station_id == "comms"),
                    wa_queued_cnt + ccl_queued,
                    0,
                    comm_cnt + wa_disp_cnt + ccl_total,
                    0,
                ),
                "queue": (
                    len(active_tasks),
                    counts.queued_jobs + counts.deferred_retry_jobs + counts.failed_or_dlq_jobs,
                    counts.armed_waits,
                    counts.failed_or_dlq_jobs,
                    counts.closed_case_failed_jobs,
                ),
                "feedback": (
                    0,
                    0,
                    consult_cnt,
                    consult_cnt + notif_cnt + ccl_citizen,
                    0,
                ),
                "officer_review": (
                    0,
                    counts.pending_approvals + ce_pending,
                    counts.officer_review_cases,
                    counts.failed_or_dlq_jobs,
                    counts.closed_case_failed_jobs,
                ),
                "avatar": (
                    len(active_tasks),
                    counts.queued_jobs,
                    counts.waiting_cases,
                    ev_cnt,
                    0,
                ),
            }

            stations: list[LiveOfficeStationSummary] = []
            for st_id in STATION_ORDER:
                st_caps = caps_by_station[st_id]
                # A station is ready if at least one registered capability is ready.
                has_ready = any(c.availability == "ready" for c in st_caps)
                avail: CapabilityAvailability = (
                    "ready"
                    if has_ready
                    else (st_caps[0].availability if st_caps else "not_available")
                )
                reason = None if has_ready else (st_caps[0].reason if st_caps else "Unavailable")
                act_c, q_c, w_c, h_c, arch_c = station_metrics[st_id]
                emp_here = employee.current_station_id == st_id
                stations.append(
                    LiveOfficeStationSummary(
                        station_id=st_id,
                        label=STATION_LABELS[st_id],
                        availability=avail,
                        unavailable_reason=reason,
                        active_count=act_c,
                        queue_count=q_c,
                        waiting_count=w_c,
                        history_count=h_c,
                        archived_count=arch_c,
                        is_employee_here=emp_here,
                        current_activity_label=(
                            employee.current_activity_label if emp_here else "No Active Job"
                        ),
                        active_tracking_ref=employee.current_tracking_ref if emp_here else None,
                        capabilities=st_caps,
                    )
                )

            return LiveOfficeSnapshotResponse(
                department_id=dept_id,
                department_code=dept_code,
                department_name=dept["name"],
                service_scope=dept["service_scope"],
                employee=employee,
                counts=counts,
                stations=stations,
                capabilities=capabilities,
                grievances=grievances,
                grievances_total=g_total,
                recent_activity=recent_activity,
                snapshot_watermark=now,
                read_only=True,
            )

    def _load_comms_for_scope(
        self,
        conn: Any,
        *,
        dept_id: str,
        case_id: str | None = None,
        limit: int = 20,
    ) -> list[ProviderNeutralCommunicationRecord]:
        clauses = ["c.department_id = %s::uuid"]
        params: list[Any] = [dept_id]
        if case_id:
            clauses.append("c.grievance_id = %s::uuid")
            params.append(case_id)
        where_sql = " AND ".join(clauses)
        rows = conn.execute(
            f"""
            SELECT
                c.id, c.grievance_id, g.tracking_ref, c.department_id,
                c.dispatch_id, c.field_work_task_id, c.direction,
                c.delivery_status, c.recipient_email, c.sender_email,
                c.subject, c.provider_message_id, c.rfc822_message_id,
                c.interpretation, c.interpretation_summary, c.attachments_json,
                c.quarantine_reason, c.sent_at, c.created_at,
                dr.pinned_epoch, dr.reminder_count
            FROM app.field_work_communications c
            LEFT JOIN app.grievances g ON g.id = c.grievance_id
            LEFT JOIN app.v4_dispatch_records dr ON dr.id = c.dispatch_id
            WHERE {where_sql}
            ORDER BY COALESCE(c.sent_at, c.created_at) DESC
            LIMIT %s
            """,
            tuple([*params, max(1, min(limit, 50))]),
        ).fetchall()
        out: list[ProviderNeutralCommunicationRecord] = []
        for r in rows:
            raw_atts = r[15] if isinstance(r[15], list) else []
            att_refs = [
                str(a.get("filename") or a.get("id") or "attachment")[:100]
                for a in raw_atts[:10]
                if isinstance(a, dict)
            ]
            direction_raw = str(r[6] or "outbound").lower()
            direction = (
                "inbound"
                if "in" in direction_raw
                else ("draft" if "draft" in direction_raw else "outbound")
            )
            out.append(
                ProviderNeutralCommunicationRecord(
                    record_id=str(r[0]),
                    case_id=str(r[1]) if r[1] else None,
                    tracking_ref=str(r[2]) if r[2] else None,
                    department_id=str(r[3]),
                    epoch=int(r[19]) if r[19] is not None else None,
                    dispatch_id=str(r[4]) if r[4] else None,
                    work_order_id=str(r[5]) if r[5] else None,
                    attempt=int(r[20]) if r[20] is not None else None,
                    channel="email",
                    provider="gmail",
                    direction=direction,  # type: ignore[arg-type]
                    message_id=str(r[11]) if r[11] else None,
                    receipt_id=str(r[12]) if r[12] else None,
                    status=str(r[7] or "unknown"),
                    timestamp=r[17] or r[18],
                    sent_at=r[17],
                    recipient_masked=_mask_email(r[8] if direction != "inbound" else r[9]),
                    subject=_safe_text(r[10], max_len=140) if r[10] else None,
                    assessment_ref=f"comm_eval:{r[0]}" if r[13] else None,
                    interpretation=str(r[13]) if r[13] else None,
                    interpretation_summary=_safe_text(r[14], max_len=240) if r[14] else None,
                    attachment_refs=att_refs,
                    blocker=str(r[16]) if r[16] else None,
                    next_wake_condition="contractor.reply_correlated"
                    if direction == "outbound"
                    else None,
                    source_table="app.field_work_communications",
                )
            )

        safe_lim = max(1, min(limit, 50))
        wa_case_sql = "AND wd.grievance_id = %s::uuid" if case_id else ""
        wa_params: tuple[Any, ...] = (dept_id, case_id, safe_lim) if case_id else (dept_id, safe_lim)
        wa_rows = _safe_table_query(
            conn,
            "sp_lo_comms_wa",
            f"""
            SELECT
                wd.id, wd.grievance_id, COALESCE(g.tracking_ref, wd.tracking_ref),
                wd.department_id, wd.case_epoch, wd.work_order_id, wd.attempt_count,
                wd.provider, wd.flow_kind, wd.template_key, wd.draft_subject,
                wd.recipient_address, wd.status, wd.provider_message_sid,
                wd.provider_status, wd.provider_error_code, wd.provider_error_message,
                wd.body_text, wd.sent_at, wd.delivered_at, wd.read_at, wd.created_at
            FROM app.whatsapp_dispatches wd
            LEFT JOIN app.grievances g ON g.id = wd.grievance_id
            WHERE wd.department_id = %s::uuid {wa_case_sql}
            ORDER BY COALESCE(wd.sent_at, wd.created_at) DESC
            LIMIT %s
            """,
            wa_params,
        )
        for wr in wa_rows:
            status_str = str(wr[12] or "QUEUED")
            if wr[20]:
                delivery_note = f"Read at {wr[20].isoformat()[:19]}Z"
            elif wr[19]:
                delivery_note = f"Delivered at {wr[19].isoformat()[:19]}Z"
            elif wr[18]:
                delivery_note = f"Attempted at {wr[18].isoformat()[:19]}Z"
            else:
                delivery_note = _safe_text(wr[17], max_len=160) or None
            err_blocker = None
            if wr[15] or wr[16]:
                err_blocker = _safe_text(f"{wr[15] or ''}: {wr[16] or ''}".strip(": "), max_len=200)
            subject_label = wr[10] or (
                f"{str(wr[8] or 'whatsapp').replace('_', ' ').title()}"
                + (f" ({wr[9]})" if wr[9] else "")
            )
            out.append(
                ProviderNeutralCommunicationRecord(
                    record_id=f"wa:{wr[0]}",
                    case_id=str(wr[1]) if wr[1] else None,
                    tracking_ref=str(wr[2]) if wr[2] else None,
                    department_id=str(wr[3]),
                    epoch=int(wr[4]) if wr[4] is not None else None,
                    work_order_id=str(wr[5]) if wr[5] else None,
                    attempt=int(wr[6]) if wr[6] is not None else None,
                    channel="whatsapp",
                    provider=str(wr[7] or "meta_cloud"),
                    direction="outbound",
                    message_id=str(wr[13]) if wr[13] else None,
                    receipt_id=str(wr[14]) if wr[14] else None,
                    status=status_str,
                    timestamp=wr[20] or wr[19] or wr[18] or wr[21],
                    sent_at=wr[18],
                    recipient_masked=_mask_phone(wr[11]),
                    subject=_safe_text(subject_label, max_len=140),
                    interpretation_summary=delivery_note,
                    blocker=err_blocker,
                    next_wake_condition="contractor.confirmation_or_reply",
                    source_table="app.whatsapp_dispatches",
                )
            )

        ccl_case_sql = "AND ccl.grievance_id = %s::uuid" if case_id else ""
        ccl_params: tuple[Any, ...] = (dept_id, case_id, safe_lim) if case_id else (dept_id, safe_lim)
        ccl_rows = _safe_table_query(
            conn,
            "sp_lo_comms_ccl",
            f"""
            SELECT
                ccl.id, ccl.grievance_id, g.tracking_ref, g.department_id,
                ccl.assignment_id, ccl.audience, ccl.channel, ccl.event_stage,
                ccl.recipient_masked, ccl.subject, ccl.body_preview,
                ccl.delivery_status, ccl.provider_name, ccl.provider_message_sid,
                ccl.error_code, ccl.error_detail, ccl.retry_count, ccl.attempted_at
            FROM app.contractor_communication_logs ccl
            JOIN app.grievances g ON g.id = ccl.grievance_id
            WHERE g.department_id = %s::uuid {ccl_case_sql}
            ORDER BY ccl.attempted_at DESC
            LIMIT %s
            """,
            ccl_params,
        )
        for cr in ccl_rows:
            err_txt = None
            if cr[14] or cr[15]:
                err_txt = _safe_text(f"{cr[14] or ''}: {cr[15] or ''}".strip(": "), max_len=200)
            subj = cr[9] or f"{cr[5]} · {str(cr[7] or '').replace('_', ' ').title()}"
            out.append(
                ProviderNeutralCommunicationRecord(
                    record_id=f"ccl:{cr[0]}",
                    case_id=str(cr[1]) if cr[1] else None,
                    tracking_ref=str(cr[2]) if cr[2] else None,
                    department_id=str(cr[3]),
                    work_order_id=str(cr[4]) if cr[4] else None,
                    attempt=int(cr[16]) if cr[16] is not None else None,
                    channel=str(cr[6] or "email").lower(),
                    provider=str(cr[12] or "automation"),
                    direction="outbound",
                    message_id=str(cr[13]) if cr[13] else None,
                    status=str(cr[11] or "RECORDED"),
                    timestamp=cr[17],
                    sent_at=cr[17],
                    recipient_masked=str(cr[8]) if cr[8] else None,
                    subject=_safe_text(subj, max_len=140),
                    interpretation=str(cr[7]) if cr[7] else None,
                    interpretation_summary=_safe_text(
                        cr[10] or f"Audience: {cr[5]} · Stage: {cr[7]}",
                        max_len=240,
                    ),
                    blocker=err_txt,
                    source_table="app.contractor_communication_logs",
                )
            )

        out.sort(
            key=lambda item: item.timestamp or datetime.min.replace(tzinfo=UTC),
            reverse=True,
        )
        return out[:safe_lim]

    def get_station_detail(
        self,
        department_ref: str,
        station_id: StationId,
        *,
        case_id: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> StationDetailResponse:
        if station_id not in STATION_LABELS:
            raise HTTPException(status_code=404, detail="Unknown workstation ID.")
        now = datetime.now(UTC)
        safe_limit = max(1, min(int(limit), 50))
        safe_offset = max(0, int(offset))

        with open_backend_service_transaction(self._settings) as conn:
            dept = self._resolve_department(conn, department_ref)
            dept_id = dept["id"]
            dept_code = dept["code"]

            # If a case filter is given, validate it strictly belongs to this department!
            validated_case_id: str | None = None
            if case_id and case_id.strip():
                c_row = conn.execute(
                    """
                    SELECT id FROM app.grievances
                    WHERE (id::text = %s OR tracking_ref = %s) AND department_id = %s::uuid
                    LIMIT 1
                    """,
                    (case_id.strip(), case_id.strip(), dept_id),
                ).fetchone()
                if c_row is None:
                    raise HTTPException(
                        status_code=404,
                        detail="Referenced case not found in the selected department.",
                    )
                validated_case_id = str(c_row[0])

            emp_row = conn.execute(
                "SELECT active_published_revision_id FROM app.department_agents WHERE department_id = %s::uuid LIMIT 1",
                (dept_id,),
            ).fetchone()
            caps = [
                c
                for c in self._resolve_capabilities(
                    conn, dept, employee_published=bool(emp_row and emp_row[0])
                )
                if c.station_id == station_id
            ]
            has_ready = any(c.availability == "ready" for c in caps)
            avail: CapabilityAvailability = (
                "ready" if has_ready else (caps[0].availability if caps else "not_available")
            )
            reason = None if has_ready else (caps[0].reason if caps else "Unavailable")

            live: list[StationLiveEntry] = []
            decisions: list[StationDecisionEntry] = []
            queue: list[StationQueueEntry] = []
            history: list[StationHistoryEntry] = []
            comms: list[ProviderNeutralCommunicationRecord] = []
            history_total = 0

            case_filter_g = "AND g.id = %s::uuid" if validated_case_id else ""
            case_param = (validated_case_id,) if validated_case_id else ()

            if station_id in {"intake", "avatar"}:
                rows = conn.execute(
                    f"""
                    SELECT wi.id, wi.grievance_id, g.tracking_ref, g.title, g.status,
                           wi.status, wi.safe_summary, wi.result_summary, wi.blocked_reason,
                           wi.started_at, wi.updated_at, wi.employee_run_id, wi.priority,
                           wj.status AS linked_job_status, wj.last_error_code AS linked_error_code
                    FROM app.department_ai_work_items wi
                    JOIN app.grievances g ON g.id = wi.grievance_id
                    LEFT JOIN app.workflow_jobs wj ON wj.id = wi.workflow_job_id
                    WHERE wi.department_id = %s::uuid {case_filter_g}
                    ORDER BY wi.updated_at DESC
                    LIMIT %s
                    """,
                    (dept_id, *case_param, safe_limit),
                ).fetchall()
                for r in rows:
                    linked_job_status = str(r[13]) if r[13] else None
                    linked_err = str(r[14]) if r[14] else None
                    eff_job_status = (
                        linked_job_status
                        if linked_job_status in {"DEAD_LETTER", "CANCELLED", "LEASED", "FAILED"}
                        else str(r[5])
                    )
                    st_id_m, act_lbl = map_activity_to_station_and_label(
                        canonical_status=r[4], job_status=eff_job_status
                    )
                    if linked_job_status == "CANCELLED":
                        act_lbl = (
                            "Superseded by V4"
                            if linked_err == "SUPERSEDED_BY_V4_WORKFLOW"
                            else "Cancelled"
                        )
                    display_status = (
                        "DEAD_LETTER" if linked_job_status == "DEAD_LETTER" else str(r[5])
                    )
                    live.append(
                        StationLiveEntry(
                            item_id=str(r[0]),
                            title=_safe_text(r[3], max_len=120),
                            case_id=str(r[1]),
                            tracking_ref=str(r[2]),
                            canonical_status=str(r[4]),
                            worker_job_state=linked_job_status,
                            activity_label=act_lbl,
                            status=display_status,
                            started_at=r[9],
                            updated_at=r[10],
                            blocker=_safe_text(r[8] or linked_err, max_len=200)
                            if (r[8] or linked_err)
                            else None,
                            source_table="app.department_ai_work_items",
                            source_id=str(r[0]),
                            link_path=f"/admin/executions/{r[11]}" if r[11] else None,
                            metadata=(
                                {
                                    "work_item_status": str(r[5]),
                                    "linked_job_status": linked_job_status,
                                }
                                if linked_job_status
                                else {}
                            ),
                        )
                    )
                    if r[7]:
                        md_text = _safe_markdown(r[7], max_len=2400)
                        decisions.append(
                            StationDecisionEntry(
                                decision_id=str(r[0]),
                                case_id=str(r[1]),
                                tracking_ref=str(r[2]),
                                explanation=md_text,
                                summary_excerpt=_safe_text(r[6] or r[7], max_len=220),
                                is_markdown=True,
                                policy_result=str(r[5]),
                                source_refs=[f"work_item:{r[0]}"],
                                timestamp=r[10],
                                source_table="app.department_ai_work_items",
                                source_id=str(r[0]),
                                link_path=f"/admin/executions/{r[11]}" if r[11] else None,
                            )
                        )
                # Surface actual recorded tool-call/result receipts for this department/case.
                ti_rows = conn.execute(
                    f"""
                    SELECT ti.run_id, ti.call_id, ti.tool_name, ti.status,
                           ti.receipt_json, ti.created_at, wi.grievance_id, g.tracking_ref
                    FROM app.department_ai_tool_invocations ti
                    JOIN app.department_ai_work_items wi ON wi.employee_run_id = ti.run_id
                    JOIN app.grievances g ON g.id = wi.grievance_id
                    WHERE wi.department_id = %s::uuid {case_filter_g}
                    ORDER BY ti.created_at DESC
                    LIMIT %s OFFSET %s
                    """,
                    (dept_id, *case_param, safe_limit, safe_offset),
                ).fetchall()
                for ti in ti_rows:
                    rj = ti[4] if isinstance(ti[4], dict) else {}
                    t_sum = rj.get("summary") or f"Executed {ti[2]} ({ti[3]})"
                    history.append(
                        StationHistoryEntry(
                            event_id=f"tool:{ti[0]}:{ti[1]}",
                            action=f"tool.{ti[2]}",
                            status=str(ti[3] or "recorded"),
                            case_id=str(ti[6]) if ti[6] else None,
                            tracking_ref=str(ti[7]) if ti[7] else None,
                            actor_kind="ai_employee",
                            timestamp=ti[5],
                            summary=_safe_text(t_sum, max_len=260),
                            tool_name=str(ti[2]),
                            call_id=str(ti[1]),
                            is_tool_receipt=True,
                            source_table="app.department_ai_tool_invocations",
                            source_id=str(ti[1]),
                            link_path=f"/admin/executions/{ti[0]}",
                        )
                    )
                ev_rows = conn.execute(
                    f"""
                    SELECT e.event_id, e.event_type, e.actor_kind, e.occurred_at,
                           e.grievance_id, g.tracking_ref, e.workflow_run_id, e.safe_payload
                    FROM app.execution_events e
                    JOIN app.grievances g ON g.id = e.grievance_id
                    WHERE g.department_id = %s::uuid {case_filter_g}
                    ORDER BY e.occurred_at DESC, e.seq_id DESC
                    LIMIT %s OFFSET %s
                    """,
                    (dept_id, *case_param, safe_limit, safe_offset),
                ).fetchall()
                history_total = int(
                    conn.execute(
                        f"""
                        SELECT count(*) FROM app.execution_events e
                        JOIN app.grievances g ON g.id = e.grievance_id
                        WHERE g.department_id = %s::uuid {case_filter_g}
                        """,
                        (dept_id, *case_param),
                    ).fetchone()[0]
                )
                for ev in ev_rows:
                    p = ev[7] if isinstance(ev[7], dict) else {}
                    history.append(
                        StationHistoryEntry(
                            event_id=str(ev[0]),
                            action=str(ev[1]),
                            status=str(p.get("status") or "recorded"),
                            case_id=str(ev[4]) if ev[4] else None,
                            tracking_ref=str(ev[5]) if ev[5] else None,
                            actor_kind=str(ev[2]),
                            timestamp=ev[3],
                            duration_ms=int(p["duration_ms"])
                            if isinstance(p.get("duration_ms"), (int, float))
                            else None,
                            summary=_safe_text(
                                p.get("summary") or p.get("safe_summary") or ev[1], max_len=240
                            ),
                            source_table="app.execution_events",
                            source_id=str(ev[0]),
                            link_path=f"/admin/executions/{ev[6]}" if ev[6] else None,
                        )
                    )

            if station_id == "evidence":
                ev_rows = conn.execute(
                    f"""
                    SELECT pe.evidence_id, pe.case_id, g.tracking_ref, pe.original_filename,
                           pe.verified_mime_type, pe.upload_state, pe.quarantine_reason,
                           pe.received_at, pe.source_role, pe.flagged_reuse,
                           v.decision, v.format_status, v.relevance_status, v.adequacy_status, v.rationale
                    FROM app.v4_proof_evidence pe
                    JOIN app.grievances g ON g.id = pe.case_id
                    LEFT JOIN LATERAL (
                        SELECT decision, format_status, relevance_status, adequacy_status, rationale
                        FROM app.v4_evidence_verifications ev
                        WHERE ev.source_ref_id = pe.evidence_id AND ev.is_current = true
                        ORDER BY ev.created_at DESC
                        LIMIT 1
                    ) v ON true
                    WHERE g.department_id = %s::uuid {case_filter_g}
                    ORDER BY pe.received_at DESC
                    LIMIT %s
                    """,
                    (dept_id, *case_param, safe_limit),
                ).fetchall()
                for r in ev_rows:
                    live.append(
                        StationLiveEntry(
                            item_id=str(r[0]),
                            title=_safe_text(r[3] or "Evidence item", max_len=120),
                            case_id=str(r[1]),
                            tracking_ref=str(r[2]),
                            activity_label="Verifying Proof" if r[10] else "Checking Evidence",
                            status=str(r[10] or r[5]),
                            updated_at=r[7],
                            blocker=str(r[6]) if r[6] else None,
                            source_table="app.v4_proof_evidence",
                            source_id=str(r[0]),
                            metadata={
                                "mime_type": str(r[4] or ""),
                                "source_role": str(r[8] or ""),
                                "flagged_reuse": bool(r[9]),
                                "format_status": str(r[11] or ""),
                                "relevance_status": str(r[12] or ""),
                                "adequacy_status": str(r[13] or ""),
                            },
                        )
                    )
                    if r[10] or r[14]:
                        decisions.append(
                            StationDecisionEntry(
                                decision_id=str(r[0]),
                                case_id=str(r[1]),
                                tracking_ref=str(r[2]),
                                explanation=_safe_text(
                                    r[14] or f"Evidence decision: {r[10]}", max_len=300
                                ),
                                policy_result=str(r[10] or r[5]),
                                source_refs=[f"proof:{r[0]}"],
                                timestamp=r[7],
                                source_table="app.v4_evidence_verifications",
                                source_id=str(r[0]),
                            )
                        )
                # Contractor completion evidence (BEFORE / AFTER photos + GPS + officer review)
                ce_rows = _safe_table_query(
                    conn,
                    "sp_lo_st_ce",
                    f"""
                    SELECT ce.id, ce.assignment_id, ce.grievance_id, g.tracking_ref,
                           ce.original_filename, ce.verified_mime_type, ce.gps_latitude,
                           ce.gps_longitude, ce.gps_source, ce.completion_notes,
                           ce.verification_status, ce.review_reason, ce.submitted_at, ce.reviewed_at
                    FROM app.contractor_completion_evidence ce
                    JOIN app.grievances g ON g.id = ce.grievance_id
                    WHERE g.department_id = %s::uuid {case_filter_g}
                    ORDER BY ce.submitted_at DESC
                    LIMIT %s
                    """,
                    (dept_id, *case_param, safe_limit),
                )
                for ce in ce_rows:
                    gps_txt = (
                        f"{float(ce[6]):.5f}, {float(ce[7]):.5f}"
                        if ce[6] is not None and ce[7] is not None
                        else ""
                    )
                    live.append(
                        StationLiveEntry(
                            item_id=f"ce:{ce[0]}",
                            title=_safe_text(ce[4] or "Completion photo", max_len=120),
                            case_id=str(ce[2]),
                            tracking_ref=str(ce[3]),
                            activity_label="Completion Evidence",
                            status=str(ce[10] or "SUBMITTED"),
                            started_at=ce[12],
                            updated_at=ce[13] or ce[12],
                            blocker=_safe_text(ce[11], max_len=200)
                            if ce[11] and str(ce[10]).upper() == "REJECTED"
                            else None,
                            source_table="app.contractor_completion_evidence",
                            source_id=str(ce[0]),
                            metadata={
                                "mime_type": str(ce[5] or ""),
                                "gps": gps_txt,
                                "gps_source": str(ce[8] or ""),
                                "notes": _safe_text(ce[9], max_len=100),
                            },
                        )
                    )
                    if ce[11] or ce[13]:
                        decisions.append(
                            StationDecisionEntry(
                                decision_id=f"ce:{ce[0]}",
                                case_id=str(ce[2]),
                                tracking_ref=str(ce[3]),
                                explanation=_safe_text(
                                    ce[11]
                                    or f"Completion photo {ce[4]} marked {ce[10]}",
                                    max_len=300,
                                ),
                                policy_result=str(ce[10]),
                                source_refs=[f"completion_evidence:{ce[0]}"],
                                timestamp=ce[13] or ce[12],
                                source_table="app.contractor_completion_evidence",
                                source_id=str(ce[0]),
                            )
                        )
                    history.append(
                        StationHistoryEntry(
                            event_id=f"ce:{ce[0]}",
                            action="contractor_completion_evidence",
                            status=str(ce[10] or "SUBMITTED"),
                            case_id=str(ce[2]),
                            tracking_ref=str(ce[3]),
                            actor_kind="contractor",
                            timestamp=ce[13] or ce[12],
                            summary=_safe_text(
                                f"{ce[4] or 'photo'} ({ce[5] or 'image'})"
                                + (f" · GPS {gps_txt}" if gps_txt else ""),
                                max_len=240,
                            ),
                            source_table="app.contractor_completion_evidence",
                            source_id=str(ce[0]),
                        )
                    )

                # Also show intake attachments for cases without v4_proof_evidence yet.
                att_rows = _safe_table_query(
                    conn,
                    "sp_lo_st_att",
                    f"""
                    SELECT ga.id, ga.grievance_id, g.tracking_ref, ga.original_filename,
                           ga.verified_mime_type, ga.scan_status, ga.created_at
                    FROM app.grievance_attachments ga
                    JOIN app.grievances g ON g.id = ga.grievance_id
                    WHERE g.department_id = %s::uuid AND ga.deleted_at IS NULL {case_filter_g}
                    ORDER BY ga.created_at DESC
                    LIMIT %s OFFSET %s
                    """,
                    (dept_id, *case_param, safe_limit, safe_offset),
                )
                history_total = len(att_rows) + len(ev_rows) + len(ce_rows)
                for a in att_rows:
                    history.append(
                        StationHistoryEntry(
                            event_id=str(a[0]),
                            action="intake_attachment",
                            status=str(a[5] or "uploaded"),
                            case_id=str(a[1]),
                            tracking_ref=str(a[2]),
                            actor_kind="citizen",
                            timestamp=a[6],
                            summary=f"{_safe_text(a[3], max_len=100)} ({a[4] or 'file'})",
                            source_table="app.grievance_attachments",
                            source_id=str(a[0]),
                        )
                    )

            if station_id == "memory":
                mem_rows = conn.execute(
                    f"""
                    SELECT m.id, m.grievance_id, g.tracking_ref, m.memory_type, m.trust_tier,
                           m.review_status, m.content, m.source_ref, m.retrieval_count, m.created_at
                    FROM app.agent_memory_records m
                    LEFT JOIN app.grievances g ON g.id = m.grievance_id
                    WHERE m.department_id = %s::uuid AND m.is_sensitive = false
                      {"AND m.grievance_id = %s::uuid" if validated_case_id else ""}
                    ORDER BY m.created_at DESC
                    LIMIT %s
                    """,
                    (dept_id, *case_param, safe_limit),
                ).fetchall()
                for m in mem_rows:
                    live.append(
                        StationLiveEntry(
                            item_id=str(m[0]),
                            title=_safe_text(m[6], max_len=110),
                            case_id=str(m[1]) if m[1] else None,
                            tracking_ref=str(m[2]) if m[2] else None,
                            activity_label="Retrieving Memory",
                            status=str(m[5]),
                            updated_at=m[9],
                            source_table="app.agent_memory_records",
                            source_id=str(m[0]),
                            link_path=f"/admin/departments/{dept_code}/employee?section=memory",
                            metadata={
                                "memory_type": str(m[3]),
                                "trust_tier": str(m[4]),
                                "source_ref": str(m[7]),
                                "retrieval_count": int(m[8] or 0),
                            },
                        )
                    )
                k_rows = conn.execute(
                    """
                    SELECT id, title, source_type, version, ingestion_status, updated_at
                    FROM app.department_knowledge_sources
                    WHERE department_id = %s::uuid AND is_active = true AND deleted_at IS NULL
                    ORDER BY updated_at DESC
                    LIMIT 10
                    """,
                    (dept_id,),
                ).fetchall()
                for k in k_rows:
                    decisions.append(
                        StationDecisionEntry(
                            decision_id=str(k[0]),
                            explanation=f"Active SOP / Knowledge: {_safe_text(k[1], max_len=160)} (v{k[3]})",
                            policy_result=str(k[4]),
                            source_refs=[f"knowledge:{k[0]}"],
                            timestamp=k[5],
                            source_table="app.department_knowledge_sources",
                            source_id=str(k[0]),
                            link_path=f"/admin/departments/{dept_code}?section=knowledge",
                        )
                    )
                rcpt_rows = conn.execute(
                    """
                    SELECT id, action, actor_kind, safe_summary, status, grievance_id, created_at
                    FROM app.agent_memory_receipts
                    WHERE department_id = %s::uuid
                    ORDER BY created_at DESC
                    LIMIT %s OFFSET %s
                    """,
                    (dept_id, safe_limit, safe_offset),
                ).fetchall()
                history_total = len(rcpt_rows)
                for rc in rcpt_rows:
                    history.append(
                        StationHistoryEntry(
                            event_id=str(rc[0]),
                            action=f"memory.{rc[1]}",
                            status=str(rc[4]),
                            case_id=str(rc[5]) if rc[5] else None,
                            actor_kind=str(rc[2]),
                            timestamp=rc[6],
                            summary=_safe_text(rc[3], max_len=240),
                            source_table="app.agent_memory_receipts",
                            source_id=str(rc[0]),
                            link_path=f"/admin/departments/{dept_code}/employee?section=memory",
                        )
                    )

            if station_id == "contacts":
                c_rows = _safe_table_query(
                    conn,
                    "sp_lo_st_fc",
                    """
                    SELECT id, full_name, email, whatsapp_phone, designation, field_team,
                           jurisdiction_label, zone_or_ward, email_valid, whatsapp_phone_valid,
                           preferred_channel, is_active, created_at
                    FROM app.field_contacts
                    WHERE department_id = %s::uuid
                    ORDER BY is_active DESC, full_name
                    LIMIT %s OFFSET %s
                    """,
                    (dept_id, safe_limit, safe_offset),
                )
                for r in c_rows:
                    live.append(
                        StationLiveEntry(
                            item_id=str(r[0]),
                            title=_safe_text(r[1], max_len=120),
                            activity_label="Directory Contact",
                            status="active" if r[11] else "inactive",
                            updated_at=r[12],
                            blocker=(
                                "Invalid email address"
                                if not r[8] and not r[9]
                                else None
                            ),
                            source_table="app.field_contacts",
                            source_id=str(r[0]),
                            metadata={
                                "email_masked": _mask_email(r[2]),
                                "whatsapp_masked": _mask_phone(r[3]),
                                "preferred_channel": str(r[10] or ""),
                                "designation": _safe_text(r[4], max_len=80),
                                "field_team": _safe_text(r[5], max_len=80),
                                "jurisdiction": _safe_text(r[6], max_len=80),
                                "zone_or_ward": _safe_text(r[7], max_len=80),
                            },
                        )
                    )
                ca_hist = _safe_table_query(
                    conn,
                    "sp_lo_st_fc_ca",
                    f"""
                    SELECT ca.id, ca.grievance_id, g.tracking_ref, fc.full_name,
                           ca.assignment_status, ca.visit_date, ca.phone_fallback_attempts,
                           ca.updated_at
                    FROM app.contractor_assignments ca
                    JOIN app.grievances g ON g.id = ca.grievance_id
                    LEFT JOIN app.field_contacts fc ON fc.id = ca.contractor_contact_id
                    WHERE ca.department_id = %s::uuid {case_filter_g}
                    ORDER BY ca.updated_at DESC
                    LIMIT %s
                    """,
                    (dept_id, *case_param, safe_limit),
                )
                for cah in ca_hist:
                    history.append(
                        StationHistoryEntry(
                            event_id=f"ca_dir:{cah[0]}",
                            action="contractor.assigned",
                            status=str(cah[4]),
                            case_id=str(cah[1]),
                            tracking_ref=str(cah[2]),
                            actor_kind="officer",
                            timestamp=cah[7],
                            summary=_safe_text(
                                f"{cah[3] or 'Contractor'} · visit {cah[5] or 'TBD'} · phone attempts {cah[6] or 0}",
                                max_len=240,
                            ),
                            source_table="app.contractor_assignments",
                            source_id=str(cah[0]),
                        )
                    )
                history_total = len(c_rows) + len(ca_hist)

            if station_id == "field_ops":
                ca_rows = _safe_table_query(
                    conn,
                    "sp_lo_fo_ca",
                    f"""
                    SELECT ca.id, ca.grievance_id, g.tracking_ref, g.title,
                           ca.assignment_status, ca.work_instructions, ca.visit_date,
                           ca.visit_window_start, ca.visit_window_end,
                           ca.confirmation_deadline, ca.resolution_deadline,
                           ca.confirmation_decision_note, ca.confirmed_at,
                           ca.started_at, ca.completed_at, ca.phone_fallback_attempts,
                           ca.phone_fallback_max_attempts, ca.phone_fallback_last_status,
                           ca.updated_at, fc.full_name, fc.whatsapp_phone, fc.email
                    FROM app.contractor_assignments ca
                    JOIN app.grievances g ON g.id = ca.grievance_id
                    LEFT JOIN app.field_contacts fc ON fc.id = ca.contractor_contact_id
                    WHERE ca.department_id = %s::uuid {case_filter_g}
                    ORDER BY ca.updated_at DESC
                    LIMIT %s
                    """,
                    (dept_id, *case_param, safe_limit),
                )
                for ca in ca_rows:
                    st_up = str(ca[4] or "PENDING_CONFIRMATION").upper()
                    visit_lbl = _format_window(ca[6], ca[7], ca[8])
                    live.append(
                        StationLiveEntry(
                            item_id=f"ca:{ca[0]}",
                            title=_safe_text(ca[19] or ca[3] or "Contractor assignment", max_len=120),
                            case_id=str(ca[1]),
                            tracking_ref=str(ca[2]),
                            activity_label=st_up.replace("_", " ").title(),
                            status=st_up,
                            started_at=ca[12] or ca[13],
                            updated_at=ca[14] or ca[18],
                            blocker=(
                                f"Phone fallback: {ca[17]}"
                                if ca[17] and "FAIL" in str(ca[17]).upper()
                                else None
                            ),
                            source_table="app.contractor_assignments",
                            source_id=str(ca[0]),
                            metadata={
                                "visit": visit_lbl,
                                "phone_masked": _mask_phone(ca[20]),
                                "email_masked": _mask_email(ca[21]),
                                "phone_attempts": f"{ca[15] or 0}/{ca[16] or 0}",
                                "instructions": _safe_text(ca[5], max_len=90),
                            },
                        )
                    )
                    if st_up == "PENDING_CONFIRMATION":
                        queue.append(
                            StationQueueEntry(
                                item_id=f"ca_q:{ca[0]}",
                                kind="contractor_confirmation",
                                title=_safe_text(f"Confirm: {ca[19] or ca[3]}", max_len=120),
                                case_id=str(ca[1]),
                                tracking_ref=str(ca[2]),
                                status=st_up,
                                dependency="Contractor accept/reject response",
                                next_wake_at=ca[9],
                                sla_due_at=ca[10],
                                source_table="app.contractor_assignments",
                                source_id=str(ca[0]),
                            )
                        )
                    if ca[11]:
                        decisions.append(
                            StationDecisionEntry(
                                decision_id=f"ca_dec:{ca[0]}",
                                case_id=str(ca[1]),
                                tracking_ref=str(ca[2]),
                                explanation=_safe_text(ca[11], max_len=280),
                                policy_result=st_up,
                                source_refs=[f"assignment:{ca[0]}"],
                                timestamp=ca[12] or ca[18],
                                source_table="app.contractor_assignments",
                                source_id=str(ca[0]),
                            )
                        )
                    history.append(
                        StationHistoryEntry(
                            event_id=f"ca_h:{ca[0]}",
                            action="contractor.assignment",
                            status=st_up,
                            case_id=str(ca[1]),
                            tracking_ref=str(ca[2]),
                            actor_kind="contractor_ops",
                            timestamp=ca[14] or ca[12] or ca[18],
                            summary=_safe_text(
                                f"{ca[19] or 'Contractor'} · {visit_lbl} · status {st_up}",
                                max_len=240,
                            ),
                            source_table="app.contractor_assignments",
                            source_id=str(ca[0]),
                        )
                    )

                fvs_rows = _safe_table_query(
                    conn,
                    "sp_lo_fo_fvs",
                    f"""
                    SELECT fvs.id, fvs.grievance_id, g.tracking_ref, fvs.scheduled_date,
                           fvs.time_window_start, fvs.time_window_end, fvs.schedule_status,
                           fvs.reschedule_count, fvs.reschedule_reason, fvs.notes, fvs.updated_at
                    FROM app.field_visit_schedules fvs
                    JOIN app.grievances g ON g.id = fvs.grievance_id
                    WHERE fvs.department_id = %s::uuid {case_filter_g}
                    ORDER BY fvs.scheduled_date ASC, fvs.updated_at DESC
                    LIMIT %s
                    """,
                    (dept_id, *case_param, safe_limit),
                )
                for fvs in fvs_rows:
                    win_lbl = _format_window(fvs[3], fvs[4], fvs[5])
                    st_up = str(fvs[6] or "SCHEDULED").upper()
                    if st_up in {"SCHEDULED", "RESCHEDULED"}:
                        queue.append(
                            StationQueueEntry(
                                item_id=f"fvs:{fvs[0]}",
                                kind="field_visit",
                                title=f"Field visit: {win_lbl}",
                                case_id=str(fvs[1]),
                                tracking_ref=str(fvs[2]),
                                status=st_up,
                                dependency=f"reschedules={fvs[7] or 0}" if fvs[7] else None,
                                blocker=_safe_text(fvs[8], max_len=160) if fvs[8] else None,
                                source_table="app.field_visit_schedules",
                                source_id=str(fvs[0]),
                            )
                        )
                    history.append(
                        StationHistoryEntry(
                            event_id=f"fvs_h:{fvs[0]}",
                            action="field_visit.schedule",
                            status=st_up,
                            case_id=str(fvs[1]),
                            tracking_ref=str(fvs[2]),
                            actor_kind="scheduler",
                            timestamp=fvs[10],
                            summary=_safe_text(
                                f"Visit {win_lbl} ({st_up})"
                                + (f" · {fvs[9]}" if fvs[9] else ""),
                                max_len=240,
                            ),
                            source_table="app.field_visit_schedules",
                            source_id=str(fvs[0]),
                        )
                    )

                fvsh_rows = _safe_table_query(
                    conn,
                    "sp_lo_fo_fvsh",
                    f"""
                    SELECT h.id, h.grievance_id, g.tracking_ref, h.action,
                           h.new_date, h.new_window_start, h.new_window_end,
                           h.reason, h.actor_role, h.created_at
                    FROM app.field_visit_schedule_history h
                    JOIN app.grievances g ON g.id = h.grievance_id
                    WHERE g.department_id = %s::uuid {case_filter_g}
                    ORDER BY h.created_at DESC
                    LIMIT %s
                    """,
                    (dept_id, *case_param, safe_limit),
                )
                for h in fvsh_rows:
                    history.append(
                        StationHistoryEntry(
                            event_id=f"fvsh:{h[0]}",
                            action=f"schedule.{str(h[3] or 'update').lower()}",
                            status="recorded",
                            case_id=str(h[1]),
                            tracking_ref=str(h[2]),
                            actor_kind=str(h[8] or "system"),
                            timestamp=h[9],
                            summary=_safe_text(
                                f"{_format_window(h[4], h[5], h[6])}"
                                + (f" · {h[7]}" if h[7] else ""),
                                max_len=240,
                            ),
                            source_table="app.field_visit_schedule_history",
                            source_id=str(h[0]),
                        )
                    )

                fwt_rows = _safe_table_query(
                    conn,
                    "sp_lo_fo_fwt",
                    f"""
                    SELECT t.id, t.grievance_id, g.tracking_ref, t.action_required,
                           t.workflow_state, t.priority, t.preferred_channel, t.due_at,
                           t.cancel_reason, t.completed_at, t.updated_at
                    FROM app.field_work_tasks t
                    JOIN app.grievances g ON g.id = t.grievance_id
                    WHERE t.department_id = %s::uuid {case_filter_g}
                    ORDER BY t.updated_at DESC
                    LIMIT %s
                    """,
                    (dept_id, *case_param, safe_limit),
                )
                for t in fwt_rows:
                    st_up = str(t[4] or "OPEN").upper()
                    live.append(
                        StationLiveEntry(
                            item_id=f"fwt:{t[0]}",
                            title=_safe_text(t[3] or "Field work task", max_len=120),
                            case_id=str(t[1]),
                            tracking_ref=str(t[2]),
                            activity_label=st_up.replace("_", " ").title(),
                            status=st_up,
                            updated_at=t[9] or t[10],
                            blocker=_safe_text(t[8], max_len=180) if t[8] else None,
                            source_table="app.field_work_tasks",
                            source_id=str(t[0]),
                            metadata={
                                "priority": str(t[5] or ""),
                                "channel": str(t[6] or ""),
                                "due_at": t[7].isoformat()[:10] if t[7] else "",
                            },
                        )
                    )
                history_total = len(ca_rows) + len(fvs_rows) + len(fvsh_rows) + len(fwt_rows)

            if station_id == "comms":
                comms = self._load_comms_for_scope(
                    conn, dept_id=dept_id, case_id=validated_case_id, limit=safe_limit
                )
                for cm in comms:
                    live.append(
                        StationLiveEntry(
                            item_id=cm.record_id,
                            title=cm.subject or f"{cm.direction.title()} {cm.channel}",
                            case_id=cm.case_id,
                            tracking_ref=cm.tracking_ref,
                            epoch=cm.epoch,
                            activity_label=_map_comm_activity_label(cm.direction, cm.status)[1],
                            status=cm.status,
                            updated_at=cm.timestamp,
                            blocker=cm.blocker,
                            source_table=cm.source_table,
                            source_id=cm.record_id,
                        )
                    )
                    if cm.interpretation:
                        decisions.append(
                            StationDecisionEntry(
                                decision_id=cm.record_id,
                                case_id=cm.case_id,
                                tracking_ref=cm.tracking_ref,
                                explanation=cm.interpretation_summary or cm.interpretation,
                                policy_result=cm.interpretation,
                                source_refs=[cm.assessment_ref] if cm.assessment_ref else [],
                                timestamp=cm.timestamp,
                                source_table=cm.source_table,
                                source_id=cm.record_id,
                            )
                        )
                    history.append(
                        StationHistoryEntry(
                            event_id=cm.record_id,
                            action=f"{cm.channel}.{cm.direction}",
                            status=cm.status,
                            case_id=cm.case_id,
                            tracking_ref=cm.tracking_ref,
                            actor_kind=cm.provider,
                            timestamp=cm.timestamp,
                            summary=cm.interpretation_summary
                            or cm.subject
                            or f"{cm.direction} ({cm.status})",
                            source_table=cm.source_table,
                            source_id=cm.record_id,
                        )
                    )
                history_total = len(comms)

            if station_id in {"queue", "avatar", "intake", "officer_review"}:
                q_rows = conn.execute(
                    f"""
                    SELECT j.id, j.job_type, j.grievance_id, g.tracking_ref, g.priority,
                           j.status, j.attempt_count, j.next_retry_at, j.wake_at,
                           g.sla_due_at, j.last_error_code, j.created_at, g.status AS g_status
                    FROM app.workflow_jobs j
                    LEFT JOIN app.grievances g ON g.id = j.grievance_id
                    WHERE COALESCE(j.department_id, g.department_id) = %s::uuid
                      {"AND j.grievance_id = %s::uuid" if validated_case_id else ""}
                      AND j.status IN ('PENDING', 'LEASED', 'FAILED', 'DEAD_LETTER')
                    ORDER BY
                        CASE WHEN COALESCE(g.status, '') IN ('CLOSED', 'REJECTED') THEN 1 ELSE 0 END,
                        CASE j.status
                            WHEN 'LEASED' THEN 0
                            WHEN 'PENDING' THEN 1
                            WHEN 'FAILED' THEN 2
                            ELSE 3
                        END,
                        j.created_at DESC
                    LIMIT %s
                    """,
                    (dept_id, *case_param, safe_limit),
                ).fetchall()
                for j in q_rows:
                    j_status = str(j[5])
                    g_status = str(j[12]) if j[12] else None
                    archived = g_status in {"CLOSED", "REJECTED"}
                    # Terminal DEAD_LETTER and archived failures must never show an upcoming wake.
                    wake_val = None if (j_status == "DEAD_LETTER" or archived) else (j[8] or j[7])
                    queue.append(
                        StationQueueEntry(
                            item_id=str(j[0]),
                            kind="archived_terminal_job" if archived else "workflow_job",
                            title=str(j[1]),
                            case_id=str(j[2]) if j[2] else None,
                            tracking_ref=str(j[3]) if j[3] else None,
                            priority=str(j[4]) if j[4] else None,
                            status=j_status,
                            attempt_count=int(j[6] or 0),
                            next_wake_at=wake_val,
                            sla_due_at=j[9],
                            blocker=str(j[10]) if j[10] else None,
                            is_archived=archived,
                            canonical_status=g_status,
                            source_table="app.workflow_jobs",
                            source_id=str(j[0]),
                        )
                    )
                w_rows = conn.execute(
                    f"""
                    SELECT w.id, w.wait_kind, w.resume_event_kind, w.case_id, g.tracking_ref,
                           w.status, w.wake_at, w.pinned_epoch, w.task_id
                    FROM app.v4_workflow_waits w
                    JOIN app.v4_workflow_threads t ON t.id = w.thread_id
                    LEFT JOIN app.grievances g ON g.id = t.grievance_id
                    WHERE t.department_code = %s
                      {"AND t.grievance_id = %s::uuid" if validated_case_id else ""}
                      AND w.status = 'WAITING'
                    ORDER BY w.wake_at ASC NULLS LAST
                    LIMIT %s
                    """,
                    (dept_code, *case_param, safe_limit),
                ).fetchall()
                for w in w_rows:
                    queue.append(
                        StationQueueEntry(
                            item_id=str(w[0]),
                            kind="durable_wait",
                            title=f"{w[1]} (epoch {w[7]})",
                            case_id=str(w[3]) if w[3] else None,
                            tracking_ref=str(w[4]) if w[4] else None,
                            status=str(w[5]),
                            dependency=str(w[2]) if w[2] else None,
                            next_wake_at=w[6],
                            source_table="app.v4_workflow_waits",
                            source_id=str(w[0]),
                        )
                    )

            if station_id == "feedback":
                cy_rows = conn.execute(
                    f"""
                    SELECT c.cycle_id, c.grievance_id, g.tracking_ref, c.attempt_number,
                           c.epoch, c.status, c.citizen_due_at, c.created_at,
                           r.outcome, r.is_late, r.is_effective, r.server_received_at, r.note
                    FROM app.v4_consultation_cycles c
                    JOIN app.grievances g ON g.id = c.grievance_id
                    LEFT JOIN LATERAL (
                        SELECT outcome, is_late, is_effective, server_received_at, note
                        FROM app.v4_consultation_replies cr
                        WHERE cr.cycle_id = c.cycle_id
                        ORDER BY cr.is_effective DESC, cr.server_received_at DESC
                        LIMIT 1
                    ) r ON true
                    WHERE g.department_id = %s::uuid {case_filter_g}
                    ORDER BY c.created_at DESC
                    LIMIT %s
                    """,
                    (dept_id, *case_param, safe_limit),
                ).fetchall()
                for cy in cy_rows:
                    live.append(
                        StationLiveEntry(
                            item_id=str(cy[0]),
                            title=f"Verification cycle #{cy[3]} ({cy[5]})",
                            case_id=str(cy[1]),
                            tracking_ref=str(cy[2]),
                            epoch=int(cy[4]),
                            activity_label="Awaiting Feedback"
                            if not cy[8]
                            else f"Response: {cy[8]}",
                            status=str(cy[8] or cy[5]),
                            started_at=cy[7],
                            updated_at=cy[11] or cy[7],
                            blocker="Late response" if cy[9] else None,
                            source_table="app.v4_consultation_cycles",
                            source_id=str(cy[0]),
                            metadata={"citizen_due_at": cy[6].isoformat() if cy[6] else None},
                        )
                    )
                    if cy[8]:
                        decisions.append(
                            StationDecisionEntry(
                                decision_id=str(cy[0]),
                                case_id=str(cy[1]),
                                tracking_ref=str(cy[2]),
                                explanation=_safe_text(
                                    cy[12] or f"Citizen outcome: {cy[8]}", max_len=240
                                ),
                                policy_result="late_review" if cy[9] else str(cy[8]),
                                source_refs=[f"cycle:{cy[0]}"],
                                timestamp=cy[11],
                                source_table="app.v4_consultation_replies",
                                source_id=str(cy[0]),
                            )
                        )
                notif_rows = _safe_table_query(
                    conn,
                    "sp_lo_fb_notif",
                    f"""
                    SELECT n.id, n.grievance_id, g.tracking_ref, n.notification_type,
                           n.template_key, n.safe_message, n.read_at, n.created_at
                    FROM app.notifications n
                    JOIN app.grievances g ON g.id = n.grievance_id
                    WHERE g.department_id = %s::uuid {case_filter_g}
                    ORDER BY n.created_at DESC
                    LIMIT %s
                    """,
                    (dept_id, *case_param, safe_limit),
                )
                for n in notif_rows:
                    live.append(
                        StationLiveEntry(
                            item_id=f"notif:{n[0]}",
                            title=_safe_text(n[4] or n[3] or "Notification", max_len=120),
                            case_id=str(n[1]),
                            tracking_ref=str(n[2]),
                            activity_label=str(n[3] or "Notification").replace("_", " ").title(),
                            status="READ" if n[6] else "RECORDED",
                            updated_at=n[7],
                            source_table="app.notifications",
                            source_id=str(n[0]),
                            metadata={"message": _safe_text(n[5], max_len=100)},
                        )
                    )
                    history.append(
                        StationHistoryEntry(
                            event_id=f"notif:{n[0]}",
                            action=f"notification.{str(n[3] or 'event').lower()}",
                            status="READ" if n[6] else "RECORDED",
                            case_id=str(n[1]),
                            tracking_ref=str(n[2]),
                            actor_kind="notification_service",
                            timestamp=n[7],
                            summary=_safe_text(n[5] or n[4] or n[3], max_len=240),
                            source_table="app.notifications",
                            source_id=str(n[0]),
                        )
                    )

                cit_ccl_rows = _safe_table_query(
                    conn,
                    "sp_lo_fb_ccl",
                    f"""
                    SELECT ccl.id, ccl.grievance_id, g.tracking_ref, ccl.channel,
                           ccl.event_stage, ccl.delivery_status, ccl.provider_name,
                           ccl.error_code, ccl.error_detail, ccl.attempted_at
                    FROM app.contractor_communication_logs ccl
                    JOIN app.grievances g ON g.id = ccl.grievance_id
                    WHERE g.department_id = %s::uuid
                      AND upper(ccl.audience) = 'CITIZEN'
                      {case_filter_g}
                    ORDER BY ccl.attempted_at DESC
                    LIMIT %s
                    """,
                    (dept_id, *case_param, safe_limit),
                )
                for cr in cit_ccl_rows:
                    err_txt = (
                        _safe_text(f"{cr[7] or ''}: {cr[8] or ''}".strip(": "), max_len=200)
                        if (cr[7] or cr[8])
                        else None
                    )
                    live.append(
                        StationLiveEntry(
                            item_id=f"cit_ccl:{cr[0]}",
                            title=_safe_text(
                                f"Citizen {cr[3]} · {str(cr[4] or '').replace('_', ' ').title()}",
                                max_len=120,
                            ),
                            case_id=str(cr[1]),
                            tracking_ref=str(cr[2]),
                            activity_label="Citizen Update",
                            status=str(cr[5]),
                            updated_at=cr[9],
                            blocker=err_txt,
                            source_table="app.contractor_communication_logs",
                            source_id=str(cr[0]),
                            metadata={"provider": str(cr[6] or "")},
                        )
                    )
                    history.append(
                        StationHistoryEntry(
                            event_id=f"cit_ccl:{cr[0]}",
                            action=f"citizen.{str(cr[4] or 'update').lower()}",
                            status=str(cr[5]),
                            case_id=str(cr[1]),
                            tracking_ref=str(cr[2]),
                            actor_kind=str(cr[6] or "citizen_notifier"),
                            timestamp=cr[9],
                            summary=_safe_text(err_txt or f"Channel {cr[3]} ({cr[5]})", max_len=240),
                            source_table="app.contractor_communication_logs",
                            source_id=str(cr[0]),
                        )
                    )

                history_total = len(cy_rows) + len(notif_rows) + len(cit_ccl_rows)

            if station_id == "officer_review":
                ce_rev_rows = _safe_table_query(
                    conn,
                    "sp_lo_or_ce",
                    f"""
                    SELECT ce.id, ce.grievance_id, g.tracking_ref, ce.original_filename,
                           ce.verification_status, ce.review_reason, ce.submitted_at, ce.reviewed_at
                    FROM app.contractor_completion_evidence ce
                    JOIN app.grievances g ON g.id = ce.grievance_id
                    WHERE g.department_id = %s::uuid {case_filter_g}
                    ORDER BY COALESCE(ce.reviewed_at, ce.submitted_at) DESC
                    LIMIT %s
                    """,
                    (dept_id, *case_param, safe_limit),
                )
                for ce in ce_rev_rows:
                    st_up = str(ce[4] or "PENDING").upper()
                    if st_up in {"PENDING", "PENDING_REVIEW", "SUBMITTED"}:
                        live.append(
                            StationLiveEntry(
                                item_id=f"or_ce:{ce[0]}",
                                title=_safe_text(f"Verify proof: {ce[3] or 'photo'}", max_len=120),
                                case_id=str(ce[1]),
                                tracking_ref=str(ce[2]),
                                activity_label="Awaiting Photo Review",
                                status=st_up,
                                started_at=ce[6],
                                updated_at=ce[7] or ce[6],
                                source_table="app.contractor_completion_evidence",
                                source_id=str(ce[0]),
                            )
                        )
                    decisions.append(
                        StationDecisionEntry(
                            decision_id=f"or_ce:{ce[0]}",
                            case_id=str(ce[1]),
                            tracking_ref=str(ce[2]),
                            explanation=_safe_text(
                                ce[5] or f"Completion proof {ce[3]} ({st_up})",
                                max_len=280,
                            ),
                            policy_result=st_up,
                            source_refs=[f"completion_evidence:{ce[0]}"],
                            timestamp=ce[7] or ce[6],
                            source_table="app.contractor_completion_evidence",
                            source_id=str(ce[0]),
                        )
                    )
                    history.append(
                        StationHistoryEntry(
                            event_id=f"or_ce:{ce[0]}",
                            action="evidence.review",
                            status=st_up,
                            case_id=str(ce[1]),
                            tracking_ref=str(ce[2]),
                            actor_kind="officer" if ce[7] else "contractor",
                            timestamp=ce[7] or ce[6],
                            summary=_safe_text(ce[5] or f"Photo {ce[3]} ({st_up})", max_len=240),
                            source_table="app.contractor_completion_evidence",
                            source_id=str(ce[0]),
                        )
                    )
                ap_rows = conn.execute(
                    f"""
                    SELECT ap.id, ap.grievance_id, g.tracking_ref, ap.tool_name,
                           ap.action_type, ap.status, ap.rationale, ap.decision_note,
                           ap.created_at, ap.decided_at, ap.run_id
                    FROM app.ai_action_approvals ap
                    JOIN app.grievances g ON g.id = ap.grievance_id
                    WHERE ap.department_id = %s::uuid {case_filter_g}
                    ORDER BY ap.created_at DESC
                    LIMIT %s OFFSET %s
                    """,
                    (dept_id, *case_param, safe_limit, safe_offset),
                ).fetchall()
                history_total = len(ap_rows)
                for ap in ap_rows:
                    entry_status = str(ap[5])
                    if entry_status == "PENDING":
                        live.append(
                            StationLiveEntry(
                                item_id=str(ap[0]),
                                title=f"{ap[3]} · {ap[4]}",
                                case_id=str(ap[1]),
                                tracking_ref=str(ap[2]),
                                activity_label="Awaiting Approval",
                                status=entry_status,
                                started_at=ap[8],
                                updated_at=ap[9] or ap[8],
                                source_table="app.ai_action_approvals",
                                source_id=str(ap[0]),
                                link_path=f"/admin/executions/{ap[10]}" if ap[10] else None,
                            )
                        )
                    decisions.append(
                        StationDecisionEntry(
                            decision_id=str(ap[0]),
                            case_id=str(ap[1]),
                            tracking_ref=str(ap[2]),
                            explanation=_safe_text(ap[6] or f"Approval for {ap[3]}", max_len=300),
                            policy_result=entry_status,
                            recommended_next_action=_safe_text(ap[7], max_len=160)
                            if ap[7]
                            else None,
                            source_refs=[f"approval:{ap[0]}"],
                            timestamp=ap[9] or ap[8],
                            source_table="app.ai_action_approvals",
                            source_id=str(ap[0]),
                            link_path=f"/admin/executions/{ap[10]}" if ap[10] else None,
                        )
                    )
                    history.append(
                        StationHistoryEntry(
                            event_id=str(ap[0]),
                            action=f"approval.{ap[3]}",
                            status=entry_status,
                            case_id=str(ap[1]),
                            tracking_ref=str(ap[2]),
                            actor_kind="officer",
                            timestamp=ap[9] or ap[8],
                            summary=_safe_text(ap[7] or ap[6] or ap[4], max_len=240),
                            source_table="app.ai_action_approvals",
                            source_id=str(ap[0]),
                            link_path=f"/admin/executions/{ap[10]}" if ap[10] else None,
                        )
                    )

            history.sort(
                key=lambda h: h.timestamp or datetime.min.replace(tzinfo=UTC),
                reverse=True,
            )

            return StationDetailResponse(
                department_id=dept_id,
                department_code=dept_code,
                station_id=station_id,
                label=STATION_LABELS[station_id],
                availability=avail,
                unavailable_reason=reason,
                capabilities=caps,
                live=live,
                decisions=decisions,
                queue=queue,
                history=history,
                communications=comms,
                history_total=history_total,
                limit=safe_limit,
                offset=safe_offset,
                snapshot_watermark=now,
                read_only=True,
            )

    @staticmethod
    def project_specialist_activity(
        checkpoint_payload: dict[str, Any] | None,
    ) -> tuple[list[LiveOfficeSpecialistActivityItem], SpecialistExecutionStatus, dict[str, Any] | None]:
        """Project ONLY real persisted `specialist_receipts` from V4 thread checkpoints.

        Never fabricates agent activity or inflates counts. Returns `no_data` honestly when empty.
        """
        payload = checkpoint_payload if isinstance(checkpoint_payload, dict) else {}
        raw_rcpts = payload.get("specialist_receipts")
        sla_risk = payload.get("sla_risk_assessment")
        sla_dict = dict(sla_risk) if isinstance(sla_risk, dict) else None
        if not isinstance(raw_rcpts, list) or not raw_rcpts:
            return ([], "no_data", sla_dict)

        status_map: dict[str, SpecialistExecutionStatus] = {
            "COMPLETED": "completed",
            "HELD_FOR_REVIEW": "held",
            "BLOCKED": "held",
            "FAILED": "failed",
            "DEGRADED": "failed",
            "WAITING": "waiting",
            "QUEUED": "queued",
            "RUNNING": "running",
            "UNAVAILABLE": "unavailable",
            "REPLAYED": "replayed",
        }
        items: list[LiveOfficeSpecialistActivityItem] = []
        for entry in raw_rcpts:
            if not isinstance(entry, dict) or not entry.get("specialist_id"):
                continue
            raw_status = str(entry.get("status") or "").upper()
            mapped = status_map.get(raw_status, "unavailable")
            raw_ts = entry.get("timestamp")
            parsed_ts: datetime | None = None
            if isinstance(raw_ts, str):
                try:
                    parsed_ts = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                except ValueError:
                    parsed_ts = None
            elif isinstance(raw_ts, datetime):
                parsed_ts = raw_ts
            raw_station = str(entry.get("station_id") or "avatar")
            station: StationId = (
                raw_station  # type: ignore[assignment]
                if raw_station in STATION_ORDER
                else "avatar"
            )
            items.append(
                LiveOfficeSpecialistActivityItem(
                    receipt_id=str(entry.get("receipt_id") or ""),
                    idempotency_key=(
                        str(entry["idempotency_key"]) if entry.get("idempotency_key") else None
                    ),
                    specialist_id=str(entry["specialist_id"]),
                    specialist_role=str(entry.get("specialist_role") or entry["specialist_id"]),
                    specialist_revision=(
                        str(entry["specialist_revision"])
                        if entry.get("specialist_revision")
                        else None
                    ),
                    station_id=station,
                    status=mapped,
                    case_id=str(entry.get("case_id") or ""),
                    department_id=str(entry.get("department_id") or ""),
                    epoch=int(entry["epoch"]) if entry.get("epoch") is not None else None,
                    version=int(entry["version"]) if entry.get("version") is not None else None,
                    model=str(entry["model"]) if entry.get("model") else None,
                    confidence=(
                        float(entry["confidence"])
                        if isinstance(entry.get("confidence"), int | float)
                        else None
                    ),
                    policy_gate=str(entry["policy_gate"]) if entry.get("policy_gate") else None,
                    retrieval_mode=(
                        str(entry["retrieval_mode"]) if entry.get("retrieval_mode") else None
                    ),
                    trace_delivered=(
                        bool(entry["trace_delivered"])
                        if isinstance(entry.get("trace_delivered"), bool)
                        else None
                    ),
                    source_ids=[str(s) for s in (entry.get("source_ids") or ())][:12],
                    tools_invoked=[str(t) for t in (entry.get("tools_invoked") or ())][:10],
                    summary=_safe_text(entry.get("summary") or "", max_len=240),
                    timestamp=parsed_ts,
                    source_table="app.v4_workflow_threads",
                )
            )

        if not items:
            return ([], "no_data", sla_dict)
        overall: SpecialistExecutionStatus = "completed"
        states = {it.status for it in items}
        if "failed" in states:
            overall = "failed"
        elif "held" in states:
            overall = "held"
        elif "waiting" in states:
            overall = "waiting"
        elif "running" in states:
            overall = "running"
        elif "queued" in states:
            overall = "queued"
        return (items, overall, sla_dict)

    def get_case_timeline(
        self,
        department_ref: str,
        case_ref: str,
        *,
        after_cursor: str | None = None,
        limit: int = 250,
    ) -> CaseTimelineResponse:
        import re as _re

        now = datetime.now(UTC)
        safe_limit = max(1, min(int(limit), 500))
        cursor_ts: datetime | None = None
        cursor_id: str | None = None
        if after_cursor and "|" in after_cursor:
            raw_ts, raw_id = after_cursor.split("|", 1)
            try:
                cursor_ts = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                cursor_id = raw_id
            except ValueError:
                cursor_ts = None
                cursor_id = None

        with open_backend_service_transaction(self._settings) as conn:
            dept = self._resolve_department(conn, department_ref)
            dept_id = dept["id"]
            dept_code = dept["code"]

            g_row = conn.execute(
                """
                SELECT
                    g.id, g.tracking_ref, g.title, g.priority, g.status,
                    g.sla_due_at, g.is_sensitive, g.identity_hiding,
                    t.checkpoint_cursor, t.status AS wf_status, t.epoch,
                    lj.status AS job_status, lj.job_type
                FROM app.grievances g
                LEFT JOIN app.v4_workflow_threads t ON t.grievance_id = g.id
                LEFT JOIN LATERAL (
                    SELECT j.status, j.job_type FROM app.workflow_jobs j
                    WHERE j.grievance_id = g.id ORDER BY j.updated_at DESC LIMIT 1
                ) lj ON true
                WHERE (g.id::text = %s OR g.tracking_ref = %s)
                  AND g.department_id = %s::uuid
                LIMIT 1
                """,
                (case_ref.strip(), case_ref.strip(), dept_id),
            ).fetchone()
            if g_row is None:
                raise HTTPException(
                    status_code=404,
                    detail="Grievance not found inside the selected department.",
                )

            gid = str(g_row[0])
            tracking_ref = str(g_row[1])
            events: list[DigitalTwinEvent] = []
            missing_inst: list[str] = []
            truncated_sources: list[str] = []
            active_wait_summary: str | None = None
            src_cap = 200

            def _check_cap(label: str, rows: list[Any], cap: int) -> list[Any]:
                if len(rows) > cap:
                    truncated_sources.append(label)
                    return rows[:cap]
                return rows

            # 1. Canonical status history
            sh_rows = _check_cap(
                "grievance_status_history",
                conn.execute(
                    """
                    SELECT id, from_status, to_status, actor_kind, reason_code, safe_note, created_at
                    FROM app.grievance_status_history
                    WHERE grievance_id = %s::uuid
                    ORDER BY created_at ASC
                    LIMIT %s
                    """,
                    (gid, src_cap + 1),
                ).fetchall(),
                src_cap,
            )
            for r in sh_rows:
                events.append(
                    DigitalTwinEvent(
                        event_id=f"status:{r[0]}",
                        timestamp=r[6],
                        execution_group="canonical",
                        station_id="intake"
                        if r[2] in {"SUBMITTED", "TRIAGE_PENDING"}
                        else "officer_review",
                        activity_label=f"Status: {r[2]}",
                        category="status",
                        actor_kind=str(r[3] or "system"),
                        status=str(r[2]),
                        title=f"{r[1] or 'NEW'} -> {r[2]}",
                        summary=_safe_text(
                            r[5] or r[4] or f"Status transitioned to {r[2]}", max_len=240
                        ),
                        source_table="app.grievance_status_history",
                        source_id=str(r[0]),
                    )
                )

            # 1b. Durable worker jobs (queued, leased/completed/failed/retry checkpoints)
            job_rows = _check_cap(
                "workflow_jobs",
                conn.execute(
                    """
                    SELECT id, job_type, status, attempt_count, lease_owner,
                           checkpoint_cursor, workflow_epoch, created_at, updated_at,
                           last_error_code, cancel_reason
                    FROM app.workflow_jobs
                    WHERE grievance_id = %s::uuid
                    ORDER BY created_at ASC
                    LIMIT %s
                    """,
                    (gid, src_cap + 1),
                ).fetchall(),
                src_cap,
            )
            for j in job_rows:
                j_id, j_type, j_status, attempts, lease_owner = (
                    str(j[0]),
                    str(j[1]),
                    str(j[2]),
                    int(j[3] or 0),
                    str(j[4]) if j[4] else None,
                )
                cp_cursor = str(j[5]) if j[5] else None
                wf_ep = int(j[6]) if j[6] is not None else None
                j_created, j_updated = j[7], j[8]
                err_code = str(j[9]) if j[9] else None
                cancel_reason = str(j[10]) if j[10] else None

                q_st: StationId = "intake" if "classif" in j_type.lower() else "queue"
                # Historical enqueue event MUST use strictly immutable creation metadata;
                # never reconstruct past state from current mutable attempt_count or lease_owner.
                events.append(
                    DigitalTwinEvent(
                        event_id=f"job_q:{j_id}",
                        timestamp=j_created,
                        epoch=wf_ep,
                        execution_group=f"job:{j_id}",
                        station_id=q_st,
                        activity_label=(
                            f"Queued: {cp_cursor}" if cp_cursor else f"Job queued: {j_type}"
                        ),
                        category="job",
                        actor_kind="system",
                        status="QUEUED",
                        title=f"Worker job queued: {j_type}",
                        summary=_safe_text(
                            f"checkpoint={cp_cursor or 'none'}, attempt=unknown (not recorded at enqueue)"
                            + (f", epoch={wf_ep}" if wf_ep is not None else ""),
                            max_len=240,
                        ),
                        source_table="app.workflow_jobs",
                        source_id=j_id,
                    )
                )
                if j_updated and j_updated > j_created and j_status != "PENDING":
                    end_st: StationId = (
                        "queue"
                        if j_status in {"FAILED", "DEAD_LETTER", "CANCELLED"}
                        else ("intake" if "classif" in j_type.lower() else "avatar")
                    )
                    end_lbl = (
                        "Retry Scheduled"
                        if j_status == "FAILED"
                        else (
                            "Job Dead-Lettered"
                            if j_status == "DEAD_LETTER"
                            else (
                                "Job Cancelled"
                                if j_status == "CANCELLED"
                                else f"Job {j_status.title()}"
                            )
                        )
                    )
                    detail_parts = [f"status={j_status}", f"attempt={attempts}"]
                    if cp_cursor:
                        detail_parts.append(f"cursor={cp_cursor}")
                    if err_code:
                        detail_parts.append(f"error={err_code}")
                    if cancel_reason:
                        detail_parts.append(f"reason={cancel_reason}")
                    if lease_owner:
                        detail_parts.append(f"worker={lease_owner}")
                    events.append(
                        DigitalTwinEvent(
                            event_id=f"job_end:{j_id}:{j_status}",
                            timestamp=j_updated,
                            epoch=wf_ep,
                            execution_group=f"job:{j_id}",
                            station_id=end_st,
                            activity_label=end_lbl,
                            category="job",
                            actor_kind=lease_owner or "worker",
                            status=j_status,
                            title=f"Worker job {j_status.lower()}: {j_type}",
                            summary=_safe_text(", ".join(detail_parts), max_len=240),
                            source_table="app.workflow_jobs",
                            source_id=j_id,
                        )
                    )

            # 1c. Durable V4 workflow waits (armed, woken, cancelled, expired)
            wait_rows = _check_cap(
                "v4_workflow_waits",
                conn.execute(
                    """
                    SELECT w.id, w.wait_kind, w.resume_event_kind, w.status,
                           w.pinned_epoch, w.created_at, w.wake_at, w.woken_at,
                           w.woke_by_event_id
                    FROM app.v4_workflow_waits w
                    LEFT JOIN app.v4_workflow_threads t ON t.id = w.thread_id
                    WHERE w.case_id = %s OR w.case_id = %s OR t.grievance_id = %s::uuid
                    ORDER BY w.created_at ASC
                    LIMIT %s
                    """,
                    (gid, tracking_ref, gid, src_cap + 1),
                ).fetchall(),
                src_cap,
            )
            for w in wait_rows:
                w_id = str(w[0])
                w_kind = str(w[1] or "EVENT")
                w_evt = str(w[2] or "event")
                w_status = str(w[3] or "WAITING")
                w_epoch = int(w[4]) if w[4] is not None else None
                w_created, w_wake_at, w_woken_at = w[5], w[6], w[7]
                woke_by = str(w[8]) if w[8] else None
                w_upper = w_evt.upper()
                if "OFFICER" in w_upper or "APPROVAL" in w_upper:
                    w_station: StationId = "officer_review"
                    w_label = "Presenting for Approval"
                elif "CITIZEN" in w_upper or "CONSULT" in w_upper:
                    w_station = "feedback"
                    w_label = "Awaiting Citizen Reply"
                elif "REPLY" in w_upper or "EMAIL" in w_upper or "DISPATCH" in w_upper:
                    w_station = "comms"
                    w_label = "Awaiting Reply"
                elif "PROOF" in w_upper or "EVIDENCE" in w_upper:
                    w_station = "evidence"
                    w_label = "Awaiting Proof"
                else:
                    w_station = "queue"
                    w_label = "Wait Armed"

                if w_status == "WAITING":
                    ep_lbl = w_epoch if w_epoch is not None else 0
                    active_wait_summary = f"Waiting for {w_evt} (epoch {ep_lbl})"
                events.append(
                    DigitalTwinEvent(
                        event_id=f"wait_arm:{w_id}",
                        timestamp=w_created,
                        epoch=w_epoch,
                        execution_group=f"epoch:{w_epoch}" if w_epoch is not None else "wait",
                        station_id=w_station,
                        activity_label=w_label,
                        category="wait",
                        actor_kind="workflow",
                        status="WAITING" if w_status == "WAITING" else "ARMED",
                        title=f"Wait armed: {w_evt}",
                        summary=_safe_text(
                            f"kind={w_kind} (wait armed at this step)"
                            + (f", deadline={w_wake_at.isoformat()}" if w_wake_at else ""),
                            max_len=240,
                        ),
                        source_table="app.v4_workflow_waits",
                        source_id=w_id,
                    )
                )
                if w_woken_at is not None:
                    events.append(
                        DigitalTwinEvent(
                            event_id=f"wait_res:{w_id}",
                            timestamp=w_woken_at,
                            epoch=w_epoch,
                            execution_group=f"epoch:{w_epoch}" if w_epoch is not None else "wait",
                            station_id=w_station,
                            activity_label=f"Wait {w_status.replace('_', ' ').title()}",
                            category="wait",
                            actor_kind="workflow",
                            status=w_status,
                            title=f"Wait resolved ({w_status}): {w_evt}",
                            summary=_safe_text(f"woke_by={woke_by or 'none'}", max_len=240),
                            source_table="app.v4_workflow_waits",
                            source_id=w_id,
                            source_refs=[woke_by] if woke_by else [],
                        )
                    )

            # 2. Execution events (tools, decisions, runs)
            ev_rows = _check_cap(
                "execution_events",
                conn.execute(
                    """
                    SELECT event_id, event_type, actor_kind, workflow_run_id,
                           safe_payload, occurred_at
                    FROM app.execution_events
                    WHERE grievance_id = %s::uuid
                    ORDER BY occurred_at ASC, seq_id ASC
                    LIMIT %s
                    """,
                    (gid, src_cap + 1),
                ).fetchall(),
                src_cap,
            )
            for ev in ev_rows:
                st_id, act_lbl = map_activity_to_station_and_label(event_type=str(ev[1]))
                p = ev[4] if isinstance(ev[4], dict) else {}
                cat = "tool" if str(ev[1]).startswith("tool.") else "workflow"
                events.append(
                    DigitalTwinEvent(
                        event_id=f"exec:{ev[0]}",
                        timestamp=ev[5],
                        execution_group=f"run:{ev[3]}" if ev[3] else "workflow",
                        station_id=st_id,
                        activity_label=act_lbl,
                        category=cat,  # type: ignore[arg-type]
                        actor_kind=str(ev[2]),
                        status=str(p.get("status") or "recorded"),
                        title=str(ev[1]),
                        summary=_safe_text(
                            p.get("summary") or p.get("safe_summary") or ev[1], max_len=260
                        ),
                        source_table="app.execution_events",
                        source_id=str(ev[0]),
                        duration_ms=int(p["duration_ms"])
                        if isinstance(p.get("duration_ms"), (int, float))
                        else None,
                        link_path=f"/admin/executions/{ev[3]}" if ev[3] else None,
                    )
                )

            # 2b. Actual tool-call receipts (app.department_ai_tool_invocations)
            ti_rows = _check_cap(
                "department_ai_tool_invocations",
                conn.execute(
                    """
                    SELECT ti.run_id, ti.call_id, ti.tool_name, ti.status,
                           ti.receipt_json, ti.created_at
                    FROM app.department_ai_tool_invocations ti
                    JOIN app.department_ai_work_items wi ON wi.employee_run_id = ti.run_id
                    WHERE wi.grievance_id = %s::uuid AND wi.department_id = %s::uuid
                    ORDER BY ti.created_at ASC
                    LIMIT %s
                    """,
                    (gid, dept_id, src_cap + 1),
                ).fetchall(),
                src_cap,
            )
            for ti in ti_rows:
                rj = ti[4] if isinstance(ti[4], dict) else {}
                st_id, act_lbl = map_activity_to_station_and_label(event_type=f"tool.{ti[2]}")
                t_sum = rj.get("summary") or f"Executed {ti[2]} ({ti[3]})"
                events.append(
                    DigitalTwinEvent(
                        event_id=f"tool:{ti[0]}:{ti[1]}",
                        timestamp=ti[5],
                        execution_group=f"run:{ti[0]}",
                        station_id=st_id,
                        activity_label=act_lbl,
                        category="tool",
                        actor_kind="ai_employee",
                        status=str(ti[3] or "recorded"),
                        title=f"Tool receipt: {ti[2]}",
                        summary=_safe_text(t_sum, max_len=260),
                        tool_name=str(ti[2]),
                        call_id=str(ti[1]),
                        is_tool_receipt=True,
                        source_table="app.department_ai_tool_invocations",
                        source_id=str(ti[1]),
                        source_refs=[f"call:{ti[1]}", f"run:{ti[0]}"],
                        link_path=f"/admin/executions/{ti[0]}",
                    )
                )

            # 3. V4 investigation runs
            inv_rows = _check_cap(
                "v4_investigation_runs",
                conn.execute(
                    """
                    SELECT id, epoch, intake_routing, risk_level, created_at
                    FROM app.v4_investigation_runs
                    WHERE grievance_id = %s::uuid
                    ORDER BY created_at ASC
                    LIMIT %s
                    """,
                    (gid, src_cap + 1),
                ).fetchall(),
                src_cap,
            )
            for inv in inv_rows:
                events.append(
                    DigitalTwinEvent(
                        event_id=f"inv:{inv[0]}",
                        timestamp=inv[4],
                        epoch=int(inv[1]),
                        execution_group=f"epoch:{inv[1]}",
                        station_id="evidence",
                        activity_label="Reviewing Evidence",
                        category="investigation",
                        actor_kind="ai_employee",
                        status=str(inv[2]),
                        title=f"Investigation (epoch {inv[1]})",
                        summary=f"Routing={inv[2]}, risk={inv[3]}",
                        source_table="app.v4_investigation_runs",
                        source_id=str(inv[0]),
                    )
                )

            # 4. Scoped memory receipts (distinguish recall vs proposal + review status!)
            mr_rows = _check_cap(
                "agent_memory_receipts",
                conn.execute(
                    """
                    SELECT r.id, r.action, r.actor_kind, r.safe_summary, r.status,
                           r.pinned_epoch, r.source_refs, r.created_at,
                           m.review_status
                    FROM app.agent_memory_receipts r
                    LEFT JOIN app.agent_memory_records m ON m.id = r.memory_id
                    WHERE r.department_id = %s::uuid AND r.grievance_id = %s::uuid
                    ORDER BY r.created_at ASC
                    LIMIT %s
                    """,
                    (dept_id, gid, src_cap + 1),
                ).fetchall(),
                src_cap,
            )
            for mr in mr_rows:
                action_raw = str(mr[1] or "").lower()
                raw_summary = str(mr[3] or "")
                rev_status = str(mr[8]) if mr[8] else None
                retrieved_cnt: int | None = None
                if "recall" in action_raw:
                    mem_kind = "recall"
                    m_cnt = _re.search(r"Recalled\s+(\d+)\s+", raw_summary, _re.IGNORECASE)
                    if m_cnt:
                        retrieved_cnt = int(m_cnt.group(1))
                    if retrieved_cnt == 0:
                        mem_title = "Memory recall (0 useful records)"
                        mem_label = "Searched Library (0 found)"
                        mem_status = "empty_recall"
                    else:
                        mem_title = (
                            f"Memory recall ({retrieved_cnt} record(s))"
                            if retrieved_cnt is not None
                            else "Memory recall"
                        )
                        mem_label = "Searching Library"
                        mem_status = str(mr[4])
                elif "propos" in action_raw:
                    mem_kind = "proposal"
                    mem_label = "Proposing Memory"
                    if (
                        rev_status == "pending_review"
                        or "pending supervisor review" in raw_summary.lower()
                    ):
                        mem_title = "Memory proposal (pending supervisor review)"
                        mem_status = "pending_review"
                    else:
                        mem_title = f"Memory proposal ({rev_status or mr[4]})"
                        mem_status = rev_status or str(mr[4])
                elif "approv" in action_raw:
                    mem_kind = "approved"
                    mem_label = "Memory Approved"
                    mem_title = "Memory approved"
                    mem_status = rev_status or str(mr[4])
                else:
                    mem_kind = "other"
                    mem_label = "Memory Event"
                    mem_title = f"Memory {mr[1]}"
                    mem_status = rev_status or str(mr[4])

                events.append(
                    DigitalTwinEvent(
                        event_id=f"mem:{mr[0]}",
                        timestamp=mr[7],
                        epoch=int(mr[5]) if mr[5] is not None else None,
                        execution_group=f"epoch:{mr[5]}" if mr[5] is not None else "memory",
                        station_id="memory",
                        activity_label=mem_label,
                        category="memory",
                        actor_kind=str(mr[2]),
                        status=mem_status,
                        title=mem_title,
                        summary=_safe_text(raw_summary, max_len=240),
                        memory_kind=mem_kind,  # type: ignore[arg-type]
                        memory_review_status=rev_status,
                        retrieved_count=retrieved_cnt,
                        source_table="app.agent_memory_receipts",
                        source_id=str(mr[0]),
                        source_refs=[str(x)[:120] for x in (mr[6] or [])[:10]]
                        if isinstance(mr[6], list)
                        else [],
                    )
                )

            # 4b. Work order tasks
            wo_rows = _check_cap(
                "v4_work_order_tasks",
                conn.execute(
                    """
                    SELECT task_id, title, status, officer_reviewed, created_at, updated_at
                    FROM app.v4_work_order_tasks
                    WHERE case_id = %s OR case_id = %s
                    ORDER BY created_at ASC
                    LIMIT %s
                    """,
                    (gid, tracking_ref, src_cap + 1),
                ).fetchall(),
                src_cap,
            )
            for wo in wo_rows:
                events.append(
                    DigitalTwinEvent(
                        event_id=f"wo:{wo[0]}",
                        timestamp=wo[5] or wo[4],
                        execution_group="work_order",
                        station_id="officer_review",
                        activity_label=(
                            "Work Order Reviewed" if wo[3] else "Presenting for Approval"
                        ),
                        category="work_order",
                        actor_kind="officer" if wo[3] else "ai_employee",
                        status=str(wo[2]),
                        title=f"Work order: {_safe_text(wo[1] or wo[0], max_len=100)}",
                        summary=_safe_text(
                            f"status={wo[2]}, officer_reviewed={bool(wo[3])}", max_len=200
                        ),
                        source_table="app.v4_work_order_tasks",
                        source_id=str(wo[0]),
                    )
                )

            # 4c. Proof evidence receipts
            pe_rows = _check_cap(
                "v4_proof_evidence",
                conn.execute(
                    """
                    SELECT evidence_id, original_filename, upload_state,
                           source_role, quarantine_reason, received_at
                    FROM app.v4_proof_evidence
                    WHERE case_id = %s::uuid
                    ORDER BY received_at ASC
                    LIMIT %s
                    """,
                    (gid, src_cap + 1),
                ).fetchall(),
                src_cap,
            )
            for pe in pe_rows:
                events.append(
                    DigitalTwinEvent(
                        event_id=f"proof:{pe[0]}",
                        timestamp=pe[5],
                        execution_group="evidence",
                        station_id="evidence",
                        activity_label="Reviewing Evidence",
                        category="evidence",
                        actor_kind=str(pe[3] or "system"),
                        status=str(pe[2]),
                        title=f"Evidence received: {_safe_text(pe[1] or pe[0], max_len=100)}",
                        summary=_safe_text(pe[4] or f"state={pe[2]}, role={pe[3]}", max_len=220),
                        source_table="app.v4_proof_evidence",
                        source_id=str(pe[0]),
                    )
                )

            # 4d. Intake grievance attachments
            att_tl_rows = _check_cap(
                "grievance_attachments",
                _safe_table_query(
                    conn,
                    "sp_lo_tl_att",
                    """
                    SELECT id, original_filename, verified_mime_type, scan_status, created_at
                    FROM app.grievance_attachments
                    WHERE grievance_id = %s::uuid AND deleted_at IS NULL
                    ORDER BY created_at ASC
                    LIMIT %s
                    """,
                    (gid, src_cap + 1),
                ),
                src_cap,
            )
            for a in att_tl_rows:
                events.append(
                    DigitalTwinEvent(
                        event_id=f"att:{a[0]}",
                        timestamp=a[4],
                        execution_group="intake_evidence",
                        station_id="evidence",
                        activity_label="Intake Photo Uploaded",
                        category="evidence",
                        actor_kind="citizen",
                        status=str(a[3] or "UPLOADED"),
                        title=f"Attachment: {_safe_text(a[1] or 'file', max_len=100)}",
                        summary=_safe_text(f"{a[2] or 'file'} · scan={a[3] or 'recorded'}", max_len=200),
                        source_table="app.grievance_attachments",
                        source_id=str(a[0]),
                    )
                )

            # 4e. Contractor assignments & field visit schedules
            ca_tl_rows = _check_cap(
                "contractor_assignments",
                _safe_table_query(
                    conn,
                    "sp_lo_tl_ca",
                    """
                    SELECT ca.id, ca.assignment_status, ca.visit_date, ca.visit_window_start,
                           ca.visit_window_end, ca.confirmation_decision_note,
                           ca.created_at, ca.confirmed_at, ca.started_at, ca.completed_at,
                           fc.full_name
                    FROM app.contractor_assignments ca
                    LEFT JOIN app.field_contacts fc ON fc.id = ca.contractor_contact_id
                    WHERE ca.grievance_id = %s::uuid AND ca.department_id = %s::uuid
                    ORDER BY ca.created_at ASC
                    LIMIT %s
                    """,
                    (gid, dept_id, src_cap + 1),
                ),
                src_cap,
            )
            for ca in ca_tl_rows:
                win_lbl = _format_window(ca[2], ca[3], ca[4])
                who = _safe_text(ca[10] or "Contractor", max_len=80)
                if ca[6]:
                    events.append(
                        DigitalTwinEvent(
                            event_id=f"ca_new:{ca[0]}",
                            timestamp=ca[6],
                            execution_group=f"assignment:{ca[0]}",
                            station_id="field_ops",
                            activity_label="Contractor Assigned",
                            category="assignment",
                            actor_kind="officer",
                            status="ASSIGNED",
                            title=f"Assigned to {who}",
                            summary=_safe_text(f"Visit scheduled {win_lbl}", max_len=220),
                            source_table="app.contractor_assignments",
                            source_id=str(ca[0]),
                        )
                    )
                if ca[7]:
                    events.append(
                        DigitalTwinEvent(
                            event_id=f"ca_conf:{ca[0]}",
                            timestamp=ca[7],
                            execution_group=f"assignment:{ca[0]}",
                            station_id="field_ops",
                            activity_label="Contractor Confirmed",
                            category="assignment",
                            actor_kind="contractor",
                            status="ACCEPTED",
                            title=f"{who} confirmed assignment",
                            summary=_safe_text(ca[5] or f"Visit {win_lbl}", max_len=220),
                            source_table="app.contractor_assignments",
                            source_id=str(ca[0]),
                        )
                    )
                if ca[8]:
                    events.append(
                        DigitalTwinEvent(
                            event_id=f"ca_start:{ca[0]}",
                            timestamp=ca[8],
                            execution_group=f"assignment:{ca[0]}",
                            station_id="field_ops",
                            activity_label="Field Work Started",
                            category="assignment",
                            actor_kind="contractor",
                            status="IN_PROGRESS",
                            title=f"{who} started field work",
                            summary=_safe_text(f"Visit {win_lbl}", max_len=220),
                            source_table="app.contractor_assignments",
                            source_id=str(ca[0]),
                        )
                    )
                if ca[9]:
                    events.append(
                        DigitalTwinEvent(
                            event_id=f"ca_done:{ca[0]}",
                            timestamp=ca[9],
                            execution_group=f"assignment:{ca[0]}",
                            station_id="field_ops",
                            activity_label="Field Work Completed",
                            category="assignment",
                            actor_kind="contractor",
                            status="COMPLETED",
                            title=f"{who} marked work complete",
                            summary=_safe_text(ca[5] or f"Visit {win_lbl}", max_len=220),
                            source_table="app.contractor_assignments",
                            source_id=str(ca[0]),
                        )
                    )

            fvsh_tl_rows = _check_cap(
                "field_visit_schedule_history",
                _safe_table_query(
                    conn,
                    "sp_lo_tl_fvsh",
                    """
                    SELECT id, action, new_date, new_window_start, new_window_end,
                           reason, actor_role, created_at
                    FROM app.field_visit_schedule_history
                    WHERE grievance_id = %s::uuid
                    ORDER BY created_at ASC
                    LIMIT %s
                    """,
                    (gid, src_cap + 1),
                ),
                src_cap,
            )
            for h in fvsh_tl_rows:
                win_lbl = _format_window(h[2], h[3], h[4])
                events.append(
                    DigitalTwinEvent(
                        event_id=f"fvsh:{h[0]}",
                        timestamp=h[7],
                        execution_group="field_schedule",
                        station_id="field_ops",
                        activity_label=f"Visit {str(h[1] or 'Updated').replace('_', ' ').title()}",
                        category="schedule",
                        actor_kind=str(h[6] or "scheduler"),
                        status=str(h[1] or "SCHEDULED"),
                        title=f"Field visit {str(h[1] or 'scheduled').lower()}: {win_lbl}",
                        summary=_safe_text(h[5] or f"Scheduled window {win_lbl}", max_len=220),
                        source_table="app.field_visit_schedule_history",
                        source_id=str(h[0]),
                    )
                )

            # 4f. Contractor completion evidence (submitted + reviewed)
            ce_tl_rows = _check_cap(
                "contractor_completion_evidence",
                _safe_table_query(
                    conn,
                    "sp_lo_tl_ce",
                    """
                    SELECT id, original_filename, gps_latitude, gps_longitude, gps_source,
                           completion_notes, verification_status, review_reason,
                           submitted_at, reviewed_at
                    FROM app.contractor_completion_evidence
                    WHERE grievance_id = %s::uuid
                    ORDER BY submitted_at ASC
                    LIMIT %s
                    """,
                    (gid, src_cap + 1),
                ),
                src_cap,
            )
            for ce in ce_tl_rows:
                gps_lbl = (
                    f"GPS {float(ce[2]):.5f}, {float(ce[3]):.5f}"
                    if ce[2] is not None and ce[3] is not None
                    else "no GPS"
                )
                if ce[8]:
                    events.append(
                        DigitalTwinEvent(
                            event_id=f"ce_sub:{ce[0]}",
                            timestamp=ce[8],
                            execution_group="completion_evidence",
                            station_id="evidence",
                            activity_label="Completion Proof Submitted",
                            category="evidence",
                            actor_kind="contractor",
                            status="SUBMITTED",
                            title=f"Proof photo: {_safe_text(ce[1] or 'photo', max_len=100)}",
                            summary=_safe_text(
                                f"{gps_lbl} ({ce[4] or 'upload'})"
                                + (f" · {ce[5]}" if ce[5] else ""),
                                max_len=220,
                            ),
                            source_table="app.contractor_completion_evidence",
                            source_id=str(ce[0]),
                        )
                    )
                if ce[9]:
                    events.append(
                        DigitalTwinEvent(
                            event_id=f"ce_rev:{ce[0]}",
                            timestamp=ce[9],
                            execution_group="completion_evidence",
                            station_id="officer_review",
                            activity_label=f"Proof {str(ce[6] or 'Reviewed').title()}",
                            category="approval",
                            actor_kind="officer",
                            status=str(ce[6] or "REVIEWED"),
                            title=f"Photo review ({ce[6]}): {_safe_text(ce[1] or 'photo', max_len=90)}",
                            summary=_safe_text(ce[7] or f"{gps_lbl} verified", max_len=220),
                            source_table="app.contractor_completion_evidence",
                            source_id=str(ce[0]),
                        )
                    )

            # 4g. Notifications (citizen/officer/SLA alerts)
            notif_tl_rows = _check_cap(
                "notifications",
                _safe_table_query(
                    conn,
                    "sp_lo_tl_notif",
                    """
                    SELECT id, notification_type, template_key, safe_message, read_at, created_at
                    FROM app.notifications
                    WHERE grievance_id = %s::uuid
                    ORDER BY created_at ASC
                    LIMIT %s
                    """,
                    (gid, src_cap + 1),
                ),
                src_cap,
            )
            for n in notif_tl_rows:
                events.append(
                    DigitalTwinEvent(
                        event_id=f"notif:{n[0]}",
                        timestamp=n[5],
                        execution_group="notifications",
                        station_id="feedback",
                        activity_label="Notification Recorded",
                        category="notification",
                        actor_kind="notification_service",
                        status="READ" if n[4] else "RECORDED",
                        title=f"Notification: {_safe_text(n[2] or n[1] or 'alert', max_len=90)}",
                        summary=_safe_text(n[3] or str(n[1] or ""), max_len=220),
                        source_table="app.notifications",
                        source_id=str(n[0]),
                    )
                )

            # 5. Communications (provider-neutral: Gmail + Meta WhatsApp + Contractor Logs)
            comms = self._load_comms_for_scope(conn, dept_id=dept_id, case_id=gid, limit=50)
            for cm in comms:
                if cm.timestamp is None:
                    continue
                is_citizen_log = cm.source_table == "app.contractor_communication_logs" and (
                    (cm.interpretation or "").upper().startswith("CITIZEN")
                    or (cm.subject or "").upper().startswith("CITIZEN")
                )
                cm_station, cm_label = (
                    ("feedback", "Citizen Update Gap" if cm.blocker else "Citizen Update")
                    if is_citizen_log
                    else _map_comm_activity_label(cm.direction, cm.status)
                )
                events.append(
                    DigitalTwinEvent(
                        event_id=f"comm:{cm.record_id}",
                        timestamp=cm.timestamp,
                        epoch=cm.epoch,
                        execution_group=f"epoch:{cm.epoch}" if cm.epoch is not None else "comms",
                        station_id=cm_station,
                        activity_label=cm_label,
                        category="communication",
                        actor_kind=cm.provider,
                        status=cm.status,
                        title=f"{cm.channel.title()} {cm.direction}: {cm.subject or cm.status}",
                        summary=cm.blocker
                        or cm.interpretation_summary
                        or f"{cm.direction} via {cm.provider}",
                        source_table=cm.source_table,
                        source_id=cm.record_id,
                    )
                )

            # 6. Approvals
            ap_rows = _check_cap(
                "ai_action_approvals",
                conn.execute(
                    """
                    SELECT id, tool_name, status, rationale, decision_note, created_at, decided_at
                    FROM app.ai_action_approvals
                    WHERE department_id = %s::uuid AND grievance_id = %s::uuid
                    ORDER BY created_at ASC
                    LIMIT %s
                    """,
                    (dept_id, gid, src_cap + 1),
                ).fetchall(),
                src_cap,
            )
            for ap in ap_rows:
                events.append(
                    DigitalTwinEvent(
                        event_id=f"appr:{ap[0]}",
                        timestamp=ap[6] or ap[5],
                        execution_group="approval",
                        station_id="officer_review",
                        activity_label="Presenting for Approval"
                        if ap[2] == "PENDING"
                        else f"Approval {ap[2]}",
                        category="approval",
                        actor_kind="officer",
                        status=str(ap[2]),
                        title=f"Approval: {ap[1]}",
                        summary=_safe_text(ap[4] or ap[3] or ap[2], max_len=240),
                        source_table="app.ai_action_approvals",
                        source_id=str(ap[0]),
                    )
                )

            # 7. Citizen consultation replies
            cr_rows = _check_cap(
                "v4_consultation_replies",
                conn.execute(
                    """
                    SELECT reply_id, epoch, outcome, is_late, is_effective, note, server_received_at
                    FROM app.v4_consultation_replies
                    WHERE grievance_id = %s::uuid
                    ORDER BY server_received_at ASC
                    LIMIT %s
                    """,
                    (gid, src_cap + 1),
                ).fetchall(),
                src_cap,
            )
            effective_outcome: str | None = None
            for cr in cr_rows:
                if cr[4]:
                    effective_outcome = str(cr[2])
                events.append(
                    DigitalTwinEvent(
                        event_id=f"consult:{cr[0]}",
                        timestamp=cr[6],
                        epoch=int(cr[1]),
                        execution_group=f"epoch:{cr[1]}",
                        station_id="feedback",
                        activity_label="Citizen Feedback",
                        category="consultation",
                        actor_kind="citizen",
                        status="late" if cr[3] else str(cr[2]),
                        title=f"Citizen verification: {cr[2]}",
                        summary=_safe_text(
                            cr[5] or (f"Effective={cr[4]}, late={cr[3]}"),
                            max_len=240,
                        ),
                        source_table="app.v4_consultation_replies",
                        source_id=str(cr[0]),
                    )
                )

            # Deterministic chronological ordering by actual timestamp + stable event_id
            events.sort(key=lambda e: (e.timestamp, e.event_id))
            total_events = len(events)
            latest_cursor = (
                f"{events[-1].timestamp.isoformat()}|{events[-1].event_id}" if events else None
            )

            # Build epoch groups over full event set before optional cursor slice
            epoch_map: dict[int | None, list[DigitalTwinEvent]] = {}
            for ev in events:
                epoch_map.setdefault(ev.epoch, []).append(ev)
            epoch_groups = [
                CaseEpochGroup(
                    epoch=ep,
                    label=f"Epoch {ep}" if ep is not None else "Canonical / Cross-epoch",
                    event_count=len(evs),
                    first_at=evs[0].timestamp,
                    last_at=evs[-1].timestamp,
                )
                for ep, evs in sorted(epoch_map.items(), key=lambda p: (p[0] is None, p[0] or 0))
            ]

            if cursor_ts is not None and cursor_id is not None:
                events = [e for e in events if (e.timestamp, e.event_id) > (cursor_ts, cursor_id)]

            has_more = len(events) > safe_limit
            if has_more:
                events = events[:safe_limit]

            if not ev_rows:
                missing_inst.append("No structured execution_events recorded for this case.")
            if not mr_rows:
                missing_inst.append(
                    "No scoped memory retrieval/write receipts recorded for this case."
                )
            if truncated_sources:
                missing_inst.append(
                    "History truncated at source limit for: " + ", ".join(truncated_sources)
                )

            _, act_lbl = map_activity_to_station_and_label(
                canonical_status=g_row[4],
                workflow_cursor=g_row[8],
                workflow_status=g_row[9],
                job_type=g_row[12],
                job_status=g_row[11],
                is_sensitive=bool(g_row[6]),
            )

            cp_row = conn.execute(
                """
                SELECT checkpoint_payload
                FROM app.v4_workflow_threads
                WHERE grievance_id = %s::uuid
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (gid,),
            ).fetchone()
            spec_items, spec_status, sla_risk_dict = self.project_specialist_activity(
                cp_row[0] if cp_row and isinstance(cp_row[0], dict) else None
            )
            # Also project persisted AI_SYSTEM audit events (reply/final verification/etc.)
            # strictly read-only — ZERO invented confidence, ZERO Gmail/reply mutations.
            try:
                conn.execute("SAVEPOINT sp_lo_ai_audit")
                ae_rows = conn.execute(
                    """
                    SELECT id::text, action, outcome, safe_metadata, occurred_at
                    FROM app.audit_events
                    WHERE grievance_id = %s::uuid
                      AND safe_metadata->>'actor' = 'AI_SYSTEM'
                    ORDER BY occurred_at ASC
                    LIMIT 50
                    """,
                    (gid,),
                ).fetchall()
                conn.execute("RELEASE SAVEPOINT sp_lo_ai_audit")
            except Exception:
                try:
                    conn.execute("ROLLBACK TO SAVEPOINT sp_lo_ai_audit")
                    conn.execute("RELEASE SAVEPOINT sp_lo_ai_audit")
                except Exception:
                    pass
                ae_rows = []
            seen_idem = {it.idempotency_key for it in spec_items if it.idempotency_key}
            for ae in ae_rows:
                meta = ae[3] if isinstance(ae[3], dict) else {}
                idem = str(meta.get("idempotency_key") or "")
                if idem and idem in seen_idem:
                    continue
                if idem:
                    seen_idem.add(idem)
                raw_out = str(ae[2] or "").upper()
                mapped_st: SpecialistExecutionStatus = (
                    "failed"
                    if raw_out == "FAILED"
                    else ("held" if raw_out == "DENIED" else "completed")
                )
                sid_val = str(meta.get("specialist_id") or ae[1] or "evidence_verification_agent")
                raw_conf = meta.get("confidence")
                spec_items.append(
                    LiveOfficeSpecialistActivityItem(
                        receipt_id=str(ae[0]),
                        idempotency_key=idem or None,
                        specialist_id=sid_val,
                        specialist_role=str(meta.get("specialist_role") or sid_val),
                        specialist_revision=(
                            str(meta["specialist_revision"])
                            if meta.get("specialist_revision")
                            else None
                        ),
                        station_id="evidence" if "evidence" in sid_val else "avatar",
                        status=mapped_st,
                        case_id=gid,
                        department_id=str(meta.get("department_id") or dept_code),
                        epoch=int(meta["epoch"]) if isinstance(meta.get("epoch"), int) else None,
                        version=int(meta["version"]) if isinstance(meta.get("version"), int) else None,
                        model=str(meta["model"]) if meta.get("model") else None,
                        confidence=(
                            float(raw_conf) if isinstance(raw_conf, int | float) else None
                        ),
                        policy_gate=str(meta["policy_rule"]) if meta.get("policy_rule") else None,
                        source_ids=[str(s) for s in (meta.get("source_ids") or ())][:12],
                        tools_invoked=[str(t) for t in (meta.get("tool_calls") or ())][:10],
                        summary=_safe_text(str(meta.get("reasoning") or ""), max_len=240),
                        timestamp=ae[4],
                        source_table="app.audit_events",
                    )
                )
            if spec_items and spec_status == "no_data":
                states = {it.status for it in spec_items}
                spec_status = (
                    "failed"
                    if "failed" in states
                    else ("held" if "held" in states else "completed")
                )
            if not spec_items:
                missing_inst.append(
                    "No persisted specialist handoff receipts recorded on this workflow thread."
                )

            return CaseTimelineResponse(
                department_id=dept_id,
                department_code=dept_code,
                case_id=gid,
                tracking_ref=tracking_ref,
                title=_safe_text(g_row[2], max_len=160),
                priority=str(g_row[3]),
                canonical_status=str(g_row[4]),
                workflow_phase=str(g_row[8]) if g_row[8] else None,
                workflow_status=str(g_row[9]) if g_row[9] else None,
                epoch=int(g_row[10]) if g_row[10] is not None else None,
                worker_job_state=str(g_row[11]) if g_row[11] else None,
                activity_label=act_lbl,
                sla_due_at=g_row[5],
                is_sensitive=bool(g_row[6]),
                identity_hiding=bool(g_row[7]),
                effective_citizen_outcome=effective_outcome,
                epoch_groups=epoch_groups,
                events=events,
                events_total=total_events,
                latest_cursor=latest_cursor,
                specialist_activity=spec_items,
                specialist_activity_status=spec_status,
                sla_risk_assessment=sla_risk_dict,
                has_more=has_more,
                truncated_sources=truncated_sources,
                active_wait_summary=active_wait_summary,
                communications=comms,
                snapshot_watermark=now,
                read_only=True,
                missing_instrumentation=missing_inst,
            )
