"""Group 3 Service: Contractor Assignments, Multi-Channel Automation, Citizen Updates & Evidence."""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import threading
import uuid
from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from psycopg import Connection, errors

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_backend_service_transaction, open_rls_transaction
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import (
    AuditPersistenceError,
    record_audit_event,
    staff_actor_kind,
)
from app.features.contractor_automation.schemas import (
    BeforeAfterLocationComparison,
    ContractorAssignmentItem,
    ContractorCommunicationLogItem,
    ContractorCompletionEvidenceItem,
    ContractorDashboardSummary,
    ContractorPortalAssignmentView,
    ContractorRespondRequest,
    ContractorWorkspaceResponse,
    CreateContractorAssignmentRequest,
    OfficerProofAssessment,
    OfficerVerifyEvidenceRequest,
    ReassignContractorRequest,
    SweepTimeoutsResponse,
)
from app.features.contractor_automation.transports import (
    DeliveryOutcome,
    MultiChannelDispatcher,
    inspect_channel_readiness,
    mask_email_for_display,
    mask_phone_for_display,
    normalize_e164_phone,
    queue_meta_whatsapp,
    uses_meta_whatsapp,
)
from app.features.notifications.service import emit_operational_notification_in_tx
from app.features.officer_dashboard.service import (
    _lookup_grievance_filter,
    pick_primary_role,
    resolve_staff_scopes,
)
from app.services.evidence_service import (
    create_signed_url_server_side,
    download_storage_object_server_side,
    upload_storage_object_server_side,
)
from app.services.evidence_validation import (
    CAMERA_PHOTO_MAX_UPLOAD_MB,
    EvidenceValidationError,
    validate_lifecycle_media_payload,
)

logger = logging.getLogger("loksuno.group3.service")


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _is_n8n_owner(settings: Settings) -> bool:
    """True when n8n owns outbound channel delivery (prevents duplicate Python sends)."""
    return (getattr(settings, "communication_orchestrator_mode", "python") or "python").strip().lower() == "n8n"


def _normalize_evidence_role(raw_role: str | None) -> str:
    return "BEFORE" if str(raw_role or "").strip().upper() == "BEFORE" else "AFTER"


def _format_evidence_notes(role: str, notes: str) -> str:
    clean = (notes or "").strip()[:480]
    prefix = f"[{_normalize_evidence_role(role)}]"
    if clean.upper().startswith(("[BEFORE]", "[AFTER]")):
        return clean
    return f"{prefix} {clean}".strip()


def _parse_evidence_role_and_notes(notes: str | None) -> tuple[str, str]:
    raw = (notes or "").strip()
    if raw.upper().startswith("[BEFORE]"):
        return "BEFORE", raw[len("[BEFORE]") :].strip()
    if raw.upper().startswith("[AFTER]"):
        return "AFTER", raw[len("[AFTER]") :].strip()
    return "AFTER", raw


def _lookup_grievance_coords(
    conn: Connection[Any], grievance_id: uuid.UUID
) -> tuple[float | None, float | None, bool]:
    """Read grievance coordinates safely across PostGIS (`exact_point`) and legacy lat/lon schemas.

    Returns `(lat, lon, is_sensitive)`. Sensitive/identity-hiding cases return `(None, None, True)`.
    """
    if not hasattr(conn, "pgconn"):
        return None, None, False
    is_sensitive = False
    try:
        with conn.cursor() as cur:
            cur.execute("SAVEPOINT sp_g3_sens_chk")
            s_row = cur.execute(
                """
                SELECT COALESCE(g.is_sensitive, false) OR COALESCE(c.sensitive, false)
                       OR COALESCE(g.identity_hiding, false) OR COALESCE(c.identity_hiding, false)
                FROM app.grievances g
                LEFT JOIN app.category_master c ON c.category_id = g.category_id
                WHERE g.id = %s;
                """,
                (grievance_id,),
            ).fetchone()
            cur.execute("RELEASE SAVEPOINT sp_g3_sens_chk")
            is_sensitive = bool(s_row[0]) if s_row else False
    except Exception:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT sp_g3_sens_chk")
        except Exception:
            pass
    if is_sensitive:
        return None, None, True

    # Try PostGIS exact_point first (canonical Supabase schema), then latitude/longitude fallback.
    for sp_name, sql in (
        (
            "sp_g3_loc_postgis",
            """
            SELECT ST_Y(exact_point::geometry), ST_X(exact_point::geometry)
            FROM app.grievance_locations
            WHERE grievance_id = %s AND exact_point IS NOT NULL
            ORDER BY updated_at DESC
            LIMIT 1;
            """,
        ),
        (
            "sp_g3_loc_latlon",
            """
            SELECT latitude, longitude
            FROM app.grievance_locations
            WHERE grievance_id = %s AND latitude IS NOT NULL AND longitude IS NOT NULL
            ORDER BY updated_at DESC
            LIMIT 1;
            """,
        ),
    ):
        try:
            with conn.cursor() as cur:
                cur.execute(f"SAVEPOINT {sp_name}")
                loc_row = cur.execute(sql, (grievance_id,)).fetchone()
                cur.execute(f"RELEASE SAVEPOINT {sp_name}")
            if loc_row and loc_row[0] is not None and loc_row[1] is not None:
                return float(loc_row[0]), float(loc_row[1]), False
        except Exception:
            try:
                conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
            except Exception:
                pass
    return None, None, False


def _authorize_dept_jurisdiction(
    conn: Connection[Any],
    user_id: uuid.UUID,
    dept_id: uuid.UUID,
    jur_id: uuid.UUID | None,
) -> str:
    scopes = resolve_staff_scopes(conn, user_id)
    matching = [
        s
        for s in scopes
        if s.department_id == dept_id
        and (s.jurisdiction_id is None or s.jurisdiction_id == jur_id or s.role == "admin")
    ]
    if not matching:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized for this grievance's department or jurisdiction.",
        )
    return pick_primary_role(matching)


def _record_comm_log(
    conn: Connection[Any],
    *,
    assignment_id: uuid.UUID | None,
    grievance_id: uuid.UUID,
    audience: str,
    channel: str,
    event_stage: str,
    recipient_masked: str,
    subject: str | None,
    body_preview: str,
    outcome: DeliveryOutcome,
    retry_count: int = 0,
    idempotency_key: str,
) -> ContractorCommunicationLogItem:
    row = conn.execute(
        """
        INSERT INTO app.contractor_communication_logs (
            assignment_id, grievance_id, audience, channel, event_stage,
            recipient_masked, subject, body_preview, delivery_status,
            provider_name, provider_message_sid, error_code, error_detail,
            retry_count, idempotency_key
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (idempotency_key) DO UPDATE
            SET retry_count = app.contractor_communication_logs.retry_count
        RETURNING id, assignment_id, grievance_id, audience, channel, event_stage,
                  recipient_masked, subject, body_preview, delivery_status,
                  provider_name, provider_message_sid, error_code, error_detail,
                  retry_count, attempted_at;
        """,
        (
            assignment_id,
            grievance_id,
            audience,
            channel,
            event_stage,
            recipient_masked,
            subject,
            body_preview[:1000],
            outcome.delivery_status,
            outcome.provider_name,
            outcome.provider_message_sid,
            outcome.error_code,
            outcome.error_detail,
            retry_count,
            idempotency_key,
        ),
    ).fetchone()
    assert row is not None
    return ContractorCommunicationLogItem(
        id=row[0],
        assignment_id=row[1],
        grievance_id=row[2],
        audience=row[3],
        channel=row[4],
        event_stage=row[5],
        recipient_masked=row[6],
        subject=row[7],
        body_preview=row[8],
        delivery_status=row[9],
        provider_name=row[10],
        provider_message_sid=row[11],
        error_code=row[12],
        error_detail=row[13],
        retry_count=int(row[14]),
        attempted_at=row[15],
    )


def _send_whatsapp(
    conn: Connection[Any],
    settings: Settings,
    dispatcher: MultiChannelDispatcher,
    *,
    to_phone: str | None,
    body_text: str,
    **queue_fields: Any,
) -> DeliveryOutcome:
    """Meta goes through the shared WhatsApp queue; Twilio keeps its direct send."""
    if uses_meta_whatsapp(settings):
        return queue_meta_whatsapp(
            conn, settings, to_phone=to_phone, body_text=body_text, **queue_fields
        )
    return dispatcher.send_whatsapp(to_phone=to_phone, body_text=body_text)


def _assignment_template_variables(tracking_ref: Any, assignment_id: uuid.UUID) -> dict[str, str]:
    """Body fields of the approved contractor template, as documented in `.env.example`."""
    return {"1": str(tracking_ref), "2": str(assignment_id), "3": "Completion photos"}


# A queued message is sent later by the worker, so read its latest result from the shared queue.
_COMM_LOG_SELECT_SQL = """
    SELECT l.id, l.assignment_id, l.grievance_id, l.audience, l.channel, l.event_stage,
           l.recipient_masked, l.subject, l.body_preview,
           CASE
               WHEN l.delivery_status <> 'QUEUED' THEN l.delivery_status
               WHEN wd.status IN ('DELIVERED', 'READ') THEN 'DELIVERED'
               WHEN wd.status = 'SENT' THEN 'SENT'
               WHEN wd.status IN ('BLOCKED', 'FAILED', 'UNDELIVERED', 'UNKNOWN') THEN 'FAILED'
               ELSE l.delivery_status
           END,
           l.provider_name,
           COALESCE(l.provider_message_sid, wd.provider_message_sid),
           COALESCE(l.error_code, wd.provider_error_code),
           COALESCE(
               l.error_detail,
               NULLIF(CONCAT_WS(': ', wd.provider_error_code, wd.provider_error_message), '')
           ),
           l.retry_count, l.attempted_at
    FROM app.contractor_communication_logs l
    LEFT JOIN app.whatsapp_dispatches wd
        ON l.channel = 'WHATSAPP' AND wd.dispatch_idempotency_key = l.idempotency_key
"""


def _lookup_citizen_contacts(
    settings: Settings,
    citizen_user_id: uuid.UUID,
) -> tuple[str | None, str | None]:
    """Safely look up citizen email and verified opted-in WhatsApp E.164."""
    email: str | None = None
    wa_e164: str | None = None
    with open_backend_service_transaction(settings) as svc_conn:
        try:
            u_row = svc_conn.execute(
                "SELECT email FROM auth.users WHERE id = %s;",
                (citizen_user_id,),
            ).fetchone()
            if u_row and u_row[0]:
                email = str(u_row[0]).strip().lower()
        except Exception:
            pass
        try:
            p_row = svc_conn.execute(
                """
                SELECT whatsapp_e164, whatsapp_verified, whatsapp_opt_in,
                       whatsapp_opted_out_at, milestone_events_enabled
                FROM app.citizen_notification_preferences
                WHERE user_id = %s;
                """,
                (citizen_user_id,),
            ).fetchone()
            if p_row and p_row[0] and p_row[1] and p_row[2] and not p_row[3] and p_row[4]:
                wa_e164, valid = normalize_e164_phone(str(p_row[0]))
                if not valid:
                    wa_e164 = None
        except Exception:
            pass
    return email, wa_e164


def _dispatch_citizen_stage_notifications(
    *,
    conn: Connection[Any],
    settings: Settings,
    dispatcher: MultiChannelDispatcher,
    assignment_id: uuid.UUID | None,
    grievance_id: uuid.UUID,
    tracking_ref: str,
    citizen_user_id: uuid.UUID,
    event_stage: str,
    subject: str,
    body_text: str,
) -> None:
    """Send idempotent Email & WhatsApp milestone notifications to citizen when configured.

    When `COMMUNICATION_ORCHESTRATOR_MODE=n8n`, skips direct Python sends so n8n owns delivery.
    """
    if _is_n8n_owner(settings):
        idem_n8n = f"citizen:{event_stage}:n8n:{assignment_id or grievance_id}"
        _record_comm_log(
            conn,
            assignment_id=assignment_id,
            grievance_id=grievance_id,
            audience="CITIZEN",
            channel="IN_APP",
            event_stage=event_stage,
            recipient_masked="n8n-orchestrator",
            subject=subject,
            body_preview=body_text,
            outcome=DeliveryOutcome(
                delivery_status="QUEUED",
                provider_name="n8n_orchestrator",
            ),
            idempotency_key=idem_n8n,
        )
        return
    c_email, c_wa = _lookup_citizen_contacts(settings, citizen_user_id)

    if c_email:
        idem_e = f"citizen:{event_stage}:email:{assignment_id or grievance_id}"
        exists = conn.execute(
            "SELECT 1 FROM app.contractor_communication_logs WHERE idempotency_key = %s",
            (idem_e,),
        ).fetchone()
        if not exists:
            out_e = dispatcher.send_email(
                to_email=c_email,
                subject=subject,
                body_text=body_text,
                idempotency_key=idem_e,
            )
            _record_comm_log(
                conn,
                assignment_id=assignment_id,
                grievance_id=grievance_id,
                audience="CITIZEN",
                channel="EMAIL",
                event_stage=event_stage,
                recipient_masked=mask_email_for_display(c_email),
                subject=subject,
                body_preview=body_text,
                outcome=out_e,
                idempotency_key=idem_e,
            )

    if c_wa:
        idem_w = f"citizen:{event_stage}:wa:{assignment_id or grievance_id}"
        exists_w = conn.execute(
            "SELECT 1 FROM app.contractor_communication_logs WHERE idempotency_key = %s",
            (idem_w,),
        ).fetchone()
        if not exists_w:
            out_w = _send_whatsapp(
                conn,
                settings,
                dispatcher,
                to_phone=c_wa,
                body_text=body_text,
                audience="CITIZEN",
                assignment_id=assignment_id,
                grievance_id=grievance_id,
                tracking_ref=tracking_ref,
                idempotency_key=idem_w,
            )
            _record_comm_log(
                conn,
                assignment_id=assignment_id,
                grievance_id=grievance_id,
                audience="CITIZEN",
                channel="WHATSAPP",
                event_stage=event_stage,
                recipient_masked=mask_phone_for_display(c_wa),
                subject=None,
                body_preview=body_text,
                outcome=out_w,
                idempotency_key=idem_w,
            )
    elif not c_email:
        idem_na = f"citizen:{event_stage}:none:{assignment_id or grievance_id}"
        _record_comm_log(
            conn,
            assignment_id=assignment_id,
            grievance_id=grievance_id,
            audience="CITIZEN",
            channel="EMAIL",
            event_stage=event_stage,
            recipient_masked="no-verified-contact",
            subject=subject,
            body_preview=body_text,
            outcome=DeliveryOutcome(
                delivery_status="PROVIDER_NOT_CONFIGURED",
                provider_name="citizen_contact_directory",
                error_code="NO_CITIZEN_CONTACT",
                error_detail="Citizen has no verified email or opted-in WhatsApp contact.",
            ),
            idempotency_key=idem_na,
        )


def _hydrate_assignments(
    conn: Connection[Any],
    raw_rows: list[tuple[Any, ...]],
    settings: Settings | None = None,
) -> list[ContractorAssignmentItem]:
    if not raw_rows:
        return []
    a_ids = [r[0] for r in raw_rows]

    comms_by_a: dict[uuid.UUID, list[ContractorCommunicationLogItem]] = {}
    for cr in conn.execute(
        f"""
        {_COMM_LOG_SELECT_SQL}
        WHERE l.assignment_id = ANY(%s)
        ORDER BY l.attempted_at DESC;
        """,
        (a_ids,),
    ).fetchall():
        comms_by_a.setdefault(cr[1], []).append(
            ContractorCommunicationLogItem(
                id=cr[0],
                assignment_id=cr[1],
                grievance_id=cr[2],
                audience=cr[3],
                channel=cr[4],
                event_stage=cr[5],
                recipient_masked=cr[6],
                subject=cr[7],
                body_preview=cr[8],
                delivery_status=cr[9],
                provider_name=cr[10],
                provider_message_sid=cr[11],
                error_code=cr[12],
                error_detail=cr[13],
                retry_count=int(cr[14]),
                attempted_at=cr[15],
            )
        )

    ev_by_a: dict[uuid.UUID, list[ContractorCompletionEvidenceItem]] = {}
    coords_cache: dict[uuid.UUID, tuple[float | None, float | None, bool]] = {}
    from app.features.contractor_automation.safety_helpers import (
        evaluate_gps_proximity,
        select_latest_before_after_comparison,
    )

    max_dist = float(getattr(settings, "evidence_max_gps_distance_meters", 150.0)) if settings is not None else 150.0
    for er in conn.execute(
        """
        SELECT id, assignment_id, grievance_id, original_filename, verified_mime_type,
               file_size_bytes, sha256, gps_latitude, gps_longitude, gps_source,
               completion_notes, verification_status, review_reason, reviewed_at, submitted_at
        FROM app.contractor_completion_evidence
        WHERE assignment_id = ANY(%s)
        ORDER BY submitted_at DESC;
        """,
        (a_ids,),
    ).fetchall():
        ev_role, ev_clean_notes = _parse_evidence_role_and_notes(er[10])
        g_uid = er[2]
        if g_uid not in coords_cache:
            coords_cache[g_uid] = _lookup_grievance_coords(conn, g_uid)
        c_lat, c_lon, _c_sens = coords_cache[g_uid]
        prox = evaluate_gps_proximity(
            photo_lat=er[7],
            photo_lon=er[8],
            case_lat=c_lat,
            case_lon=c_lon,
            max_radius_meters=max_dist,
        )
        ev_by_a.setdefault(er[1], []).append(
            ContractorCompletionEvidenceItem(
                id=er[0],
                assignment_id=er[1],
                grievance_id=er[2],
                original_filename=er[3],
                verified_mime_type=er[4],
                file_size_bytes=int(er[5]),
                sha256=er[6],
                gps_latitude=er[7],
                gps_longitude=er[8],
                gps_source=er[9],
                gps_distance_meters=prox.distance_meters,
                gps_verification_status=prox.status,
                evidence_role=ev_role,  # type: ignore[arg-type]
                completion_notes=ev_clean_notes,
                verification_status=er[11],
                review_reason=er[12],
                reviewed_at=er[13],
                submitted_at=er[14],
            )
        )

    from dataclasses import asdict

    items: list[ContractorAssignmentItem] = []
    for r in raw_rows:
        assignment_evidence = ev_by_a.get(r[0], [])
        raw_comp = select_latest_before_after_comparison(
            assignment_evidence,
            max_radius_meters=max_dist,
        )
        comp_dto = BeforeAfterLocationComparison(**asdict(raw_comp)) if raw_comp is not None else None
        items.append(
            ContractorAssignmentItem(
                id=r[0],
                grievance_id=r[1],
                tracking_ref=str(r[2]),
                grievance_title=str(r[3]),
                grievance_summary=str(r[4] or ""),
                location_label=str(r[5] or ""),
                department_id=r[6],
                department_name=str(r[7]),
                contractor_contact_id=r[8],
                contractor_name=str(r[9]) if r[9] else None,
                contractor_field_team=str(r[10]) if r[10] else None,
                contractor_email_masked=mask_email_for_display(r[11]) if r[11] else None,
                contractor_phone_masked=mask_phone_for_display(r[12]) if r[12] else None,
                field_visit_schedule_id=r[13],
                assignment_status=r[14],
                work_instructions=r[15],
                visit_date=r[16],
                visit_window_start=r[17],
                visit_window_end=r[18],
                resolution_deadline=r[19],
                confirmation_deadline=r[20],
                confirmation_decision_note=r[21],
                confirmed_at=r[22],
                started_at=r[23],
                completed_at=r[24],
                reassigned_from_id=r[25],
                phone_fallback_attempts=int(r[26] or 0),
                phone_fallback_max_attempts=int(r[27] or 2),
                phone_fallback_next_at=r[28],
                phone_fallback_last_status=r[29],
                communications=comms_by_a.get(r[0], []),
                evidence=assignment_evidence,
                before_after_comparison=comp_dto,
                created_at=r[30],
                updated_at=r[31],
            )
        )
    return items


_ASSIGNMENT_SELECT_SQL = """
    SELECT
        a.id, a.grievance_id, g.tracking_ref, g.title, g.public_summary,
        COALESCE(NULLIF(CONCAT_WS(', ', g.broad_locality, g.broad_taluka), ''), 'Not specified'),
        a.department_id, d.department_name, a.contractor_contact_id,
        fc.full_name, fc.field_team, fc.email, fc.whatsapp_phone,
        a.field_visit_schedule_id, a.assignment_status, a.work_instructions,
        a.visit_date, a.visit_window_start, a.visit_window_end,
        a.resolution_deadline, a.confirmation_deadline, a.confirmation_decision_note,
        a.confirmed_at, a.started_at, a.completed_at, a.reassigned_from_id,
        a.phone_fallback_attempts, a.phone_fallback_max_attempts,
        a.phone_fallback_next_at, a.phone_fallback_last_status,
        a.created_at, a.updated_at
    FROM app.contractor_assignments a
    JOIN app.grievances g ON g.id = a.grievance_id
    JOIN app.departments d ON d.id = a.department_id
    JOIN app.field_contacts fc ON fc.id = a.contractor_contact_id
"""


def get_contractor_workspace(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    department_id: uuid.UUID | None = None,
    grievance_ref_or_id: str | None = None,
) -> ContractorWorkspaceResponse:
    """List Group 3 contractor assignments, readiness, KPIs, and communication logs."""
    now = datetime.now(UTC)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        dept_ids = [s.department_id for s in scopes if s.department_id is not None]
        if department_id is not None and department_id not in dept_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-department contractor workspace access is denied.",
            )
        target_dept = department_id or (dept_ids[0] if dept_ids else None)
        readiness = inspect_channel_readiness(settings, conn=conn, department_id=target_dept)

        filters = ["a.department_id = ANY(%s)"]
        params: list[Any] = [([department_id] if department_id else dept_ids)]
        if grievance_ref_or_id:
            w_col, w_val = _lookup_grievance_filter(grievance_ref_or_id)
            filters.append(w_col)
            params.append(w_val)

        rows = conn.execute(
            f"""
            {_ASSIGNMENT_SELECT_SQL}
            WHERE {" AND ".join(filters)}
            ORDER BY a.created_at DESC
            LIMIT 50;
            """,
            tuple(params),
        ).fetchall()
        assignments = _hydrate_assignments(conn, rows)

        comm_rows = conn.execute(
            f"""
            {_COMM_LOG_SELECT_SQL}
            JOIN app.grievances g ON g.id = l.grievance_id
            WHERE g.department_id = ANY(%s)
            ORDER BY l.attempted_at DESC
            LIMIT 40;
            """,
            (([department_id] if department_id else dept_ids),),
        ).fetchall()
        recent_comms = [
            ContractorCommunicationLogItem(
                id=cr[0],
                assignment_id=cr[1],
                grievance_id=cr[2],
                audience=cr[3],
                channel=cr[4],
                event_stage=cr[5],
                recipient_masked=cr[6],
                subject=cr[7],
                body_preview=cr[8],
                delivery_status=cr[9],
                provider_name=cr[10],
                provider_message_sid=cr[11],
                error_code=cr[12],
                error_detail=cr[13],
                retry_count=int(cr[14]),
                attempted_at=cr[15],
            )
            for cr in comm_rows
        ]

    summary = ContractorDashboardSummary(
        total_active=sum(
            1
            for a in assignments
            if a.assignment_status in {"PENDING_CONFIRMATION", "ACCEPTED", "IN_PROGRESS"}
        ),
        pending_confirmation=sum(
            1 for a in assignments if a.assignment_status == "PENDING_CONFIRMATION"
        ),
        accepted=sum(1 for a in assignments if a.assignment_status == "ACCEPTED"),
        in_progress=sum(1 for a in assignments if a.assignment_status == "IN_PROGRESS"),
        awaiting_evidence_verification=sum(
            1
            for a in assignments
            if any(ev.verification_status == "PENDING_REVIEW" for ev in a.evidence)
        ),
        rejected_or_expired=sum(
            1 for a in assignments if a.assignment_status in {"REJECTED", "EXPIRED"}
        ),
        overdue_confirmations=sum(
            1
            for a in assignments
            if a.assignment_status == "PENDING_CONFIRMATION"
            and (
                a.confirmation_deadline
                if a.confirmation_deadline.tzinfo
                else a.confirmation_deadline.replace(tzinfo=UTC)
            )
            < now
        ),
        overdue_resolutions=sum(
            1
            for a in assignments
            if a.assignment_status in {"ACCEPTED", "IN_PROGRESS"}
            and (
                a.resolution_deadline
                if a.resolution_deadline.tzinfo
                else a.resolution_deadline.replace(tzinfo=UTC)
            )
            < now
        ),
        failed_notifications=sum(
            1 for c in recent_comms if c.delivery_status in {"FAILED", "PROVIDER_NOT_CONFIGURED"}
        ),
    )

    return ContractorWorkspaceResponse(
        readiness=readiness,
        summary=summary,
        assignments=assignments,
        recent_communications=recent_comms,
    )


def resolve_department_workers(
    conn: Connection[Any],
    *,
    department_id: uuid.UUID,
    jurisdiction_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    """Dynamically resolve active, available field workers assigned to a department.

    Strictly scoped to `department_id` (zero cross-department fallback, zero hardcoded names,
    never assumes an officer is a field worker).
    """
    rows = conn.execute(
        """
        SELECT id, full_name, email, email_valid, whatsapp_phone,
               whatsapp_phone_valid, whatsapp_opt_in_status,
               jurisdiction_id, zone_or_ward, availability_status
        FROM app.field_contacts
        WHERE department_id = %s
          AND is_active = true
          AND COALESCE(availability_status, 'AVAILABLE') = 'AVAILABLE'
        ORDER BY
            CASE WHEN %s::uuid IS NOT NULL AND jurisdiction_id = %s::uuid THEN 0 ELSE 1 END,
            full_name ASC;
        """,
        (department_id, jurisdiction_id, jurisdiction_id),
    ).fetchall()
    return [
        {
            "id": r[0],
            "full_name": str(r[1] or ""),
            "email": str(r[2]) if r[2] else None,
            "email_valid": bool(r[3]),
            "whatsapp_phone": str(r[4]) if r[4] else None,
            "whatsapp_phone_valid": bool(r[5]),
            "whatsapp_opt_in_status": str(r[6] or "unknown"),
            "jurisdiction_id": r[7],
            "zone_or_ward": str(r[8] or "") if r[8] else None,
            "availability_status": str(r[9] or "AVAILABLE"),
        }
        for r in rows
    ]


def ensure_department_worker_assignment_in_tx(
    conn: Connection[Any],
    *,
    settings: Settings,
    grievance_id: uuid.UUID,
    department_id: uuid.UUID,
    worker_id: uuid.UUID,
    officer_user_id: uuid.UUID,
    work_instructions: str,
    sla_due_at: datetime | None = None,
) -> tuple[uuid.UUID, uuid.UUID, bool]:
    """Ensure a real active `app.contractor_assignments` row exists for auto-dispatched work.

    Respects `uq_contractor_assignment_active_grievance` (one active row per grievance):
    - If an active assignment already exists (`PENDING_CONFIRMATION`, `ACCEPTED`, `IN_PROGRESS`),
      reuses and returns `(assignment_id, contractor_contact_id, False)`.
    - Otherwise inserts a linked `app.field_visit_schedules` row + `PENDING_CONFIRMATION`
      assignment row with a 2-hour confirmation deadline and returns `(id, worker_id, True)`.
    """
    existing = conn.execute(
        """
        SELECT id, contractor_contact_id
        FROM app.contractor_assignments
        WHERE grievance_id = %s
          AND assignment_status IN ('PENDING_CONFIRMATION', 'ACCEPTED', 'IN_PROGRESS')
        ORDER BY created_at DESC
        LIMIT 1;
        """,
        (grievance_id,),
    ).fetchone()
    if existing is not None:
        return existing[0], existing[1], False

    now = datetime.now(UTC)
    visit_date = (now + timedelta(days=1)).date()
    win_start = datetime.strptime("10:00", "%H:%M").time()
    win_end = datetime.strptime("12:00", "%H:%M").time()
    conf_hours = max(1, int(getattr(settings, "contractor_confirmation_timeout_hours", 2)))
    conf_dl = now + timedelta(hours=conf_hours)
    res_dl = sla_due_at if (sla_due_at is not None and sla_due_at > now) else now + timedelta(days=2)
    raw_instructions = (work_instructions or "").strip()
    if len(raw_instructions) < 5:
        fallback_base = f"Inspect and resolve assigned grievance ({grievance_id})."
        clean_instructions = (
            f"{fallback_base} (Note: {raw_instructions})" if raw_instructions else fallback_base
        )
    else:
        clean_instructions = raw_instructions
    clean_instructions = clean_instructions[:600]
    token_hash = _hash_token(secrets.token_urlsafe(32))
    idem_key = f"auto-assign:{grievance_id}:{worker_id}"

    conn.execute("SAVEPOINT sp_ensure_auto_assign")
    try:
        sched_row = conn.execute(
            """
            INSERT INTO app.field_visit_schedules (
                grievance_id, department_id, scheduled_date, time_window_start,
                time_window_end, assigned_officer_id, contractor_contact_id,
                schedule_status, notes, created_by_user_id, updated_by_user_id
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'SCHEDULED', %s, %s, %s)
            RETURNING id;
            """,
            (
                grievance_id,
                department_id,
                visit_date,
                win_start,
                win_end,
                officer_user_id,
                worker_id,
                clean_instructions,
                officer_user_id,
                officer_user_id,
            ),
        ).fetchone()
        assert sched_row is not None
        schedule_id = sched_row[0]

        conn.execute(
            """
            INSERT INTO app.field_visit_schedule_history (
                schedule_id, grievance_id, action, new_date, new_window_start,
                new_window_end, reason, changed_by_user_id, actor_role
            )
            VALUES (%s, %s, 'SCHEDULED', %s, %s, %s, %s, %s, 'officer');
            """,
            (
                schedule_id,
                grievance_id,
                visit_date,
                win_start,
                win_end,
                "Auto-created on officer acceptance for department field worker",
                officer_user_id,
            ),
        )

        a_row = conn.execute(
            """
            INSERT INTO app.contractor_assignments (
                grievance_id, department_id, contractor_contact_id,
                field_visit_schedule_id, assigned_by_officer_id,
                assignment_status, work_instructions, visit_date,
                visit_window_start, visit_window_end,
                resolution_deadline, confirmation_deadline,
                confirmation_token_hash, phone_fallback_max_attempts,
                idempotency_key
            )
            VALUES (
                %s, %s, %s, %s, %s, 'PENDING_CONFIRMATION', %s, %s, %s, %s,
                %s, %s, %s, %s, %s
            )
            RETURNING id;
            """,
            (
                grievance_id,
                department_id,
                worker_id,
                schedule_id,
                officer_user_id,
                clean_instructions,
                visit_date,
                win_start,
                win_end,
                res_dl,
                conf_dl,
                token_hash,
                max(1, int(getattr(settings, "contractor_call_max_retries", 2))),
                idem_key,
            ),
        ).fetchone()
        assert a_row is not None
        conn.execute("RELEASE SAVEPOINT sp_ensure_auto_assign")
        return a_row[0], worker_id, True
    except errors.UniqueViolation:
        conn.execute("ROLLBACK TO SAVEPOINT sp_ensure_auto_assign")
        fallback = conn.execute(
            """
            SELECT id, contractor_contact_id
            FROM app.contractor_assignments
            WHERE grievance_id = %s
              AND assignment_status IN ('PENDING_CONFIRMATION', 'ACCEPTED', 'IN_PROGRESS')
            ORDER BY created_at DESC
            LIMIT 1;
            """,
            (grievance_id,),
        ).fetchone()
        if fallback is not None:
            return fallback[0], fallback[1], False
        raise


def notify_officer_no_worker_in_tx(
    conn: Connection[Any],
    *,
    officer_user_id: uuid.UUID,
    grievance_id: uuid.UUID,
    tracking_ref: str,
    department_id: uuid.UUID,
    department_name: str,
) -> None:
    """Alert the department officer when no valid worker is configured for their department."""
    emit_operational_notification_in_tx(
        conn,
        recipient_user_id=officer_user_id,
        grievance_id=grievance_id,
        notification_type="FIELD_TASK_DELEGATED",
        template_key="no_department_worker_configured",
        safe_message=(
            f"No active available field worker is configured for {department_name} "
            f"(grievance {tracking_ref}). Please ask an administrator to assign a worker."
        ),
        idempotency_key=f"notif:no_worker:{department_id}:{grievance_id}",
    )
    from app.features.communications.outbox_publisher import try_emit_domain_event_in_tx

    try_emit_domain_event_in_tx(
        conn,
        aggregate_type="grievance",
        aggregate_id=grievance_id,
        event_type="staff.assignment_changed",
        correlation_id=uuid.uuid5(
            uuid.NAMESPACE_URL, f"loksuno-no-worker:{department_id}:{grievance_id}"
        ),
        actor_kind="system",
        actor_id="backend",
        idempotency_key=f"no_worker_alert:{department_id}:{grievance_id}",
        safe_payload={
            "grievance_id": str(grievance_id),
            "tracking_ref": str(tracking_ref),
            "department_id": str(department_id),
            "reason": "NO_ACTIVE_DEPARTMENT_WORKER",
            "audience": "officer",
        },
    )


def create_contractor_assignment(
    actor: AuthenticatedCitizen,
    payload: CreateContractorAssignmentRequest,
    settings: Settings,
) -> ContractorAssignmentItem:
    """Assign contractor, persist schedule, dispatch Email+WhatsApp & notify citizen."""
    now = datetime.now(UTC)
    if payload.visit_window_end <= payload.visit_window_start:
        raise HTTPException(
            status_code=422, detail="visit_window_end must be strictly after visit_window_start."
        )
    conf_dl = (
        payload.confirmation_deadline
        if payload.confirmation_deadline.tzinfo
        else payload.confirmation_deadline.replace(tzinfo=UTC)
    )
    res_dl = (
        payload.resolution_deadline
        if payload.resolution_deadline.tzinfo
        else payload.resolution_deadline.replace(tzinfo=UTC)
    )
    if conf_dl <= now:
        raise HTTPException(status_code=422, detail="confirmation_deadline must be in the future.")
    if res_dl <= now:
        raise HTTPException(status_code=422, detail="resolution_deadline must be in the future.")

    dispatcher = MultiChannelDispatcher(settings)
    where_col, where_val = _lookup_grievance_filter(payload.grievance_ref_or_id)
    raw_token = secrets.token_urlsafe(24)
    token_hash = _hash_token(raw_token)

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        g_row = conn.execute(
            f"""
            SELECT g.id, g.tracking_ref, g.title, g.public_summary,
                   COALESCE(
                       NULLIF(CONCAT_WS(', ', g.broad_locality, g.broad_taluka), ''),
                       'Not specified'
                   ),
                   g.department_id, d.department_name, g.jurisdiction_id,
                   g.status, g.citizen_user_id
            FROM app.grievances g
            JOIN app.departments d ON d.id = g.department_id
            WHERE {where_col}
            FOR UPDATE OF g;
            """,
            (where_val,),
        ).fetchone()
        if g_row is None:
            raise HTTPException(
                status_code=404, detail="Grievance not found or outside your operational scope."
            )
        (
            g_id,
            tracking_ref,
            g_title,
            g_summary,
            loc_label,
            dept_id,
            dept_name,
            jur_id,
            cur_status,
            citizen_uid,
        ) = g_row
        actor_role = _authorize_dept_jurisdiction(conn, actor.user_id, dept_id, jur_id)

        if str(cur_status) in {"RESOLVED", "CLOSED"}:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot assign contractor to terminal grievance ({cur_status}).",
            )
        if str(cur_status) in {"DRAFT", "NEEDS_CLARIFICATION"}:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Grievance {tracking_ref} must be reviewed/approved by the officer "
                    f"before field-worker assignment (current status: {cur_status})."
                ),
            )

        # Idempotent retry guard or active duplicate guard
        if payload.idempotency_key:
            dup_idem = conn.execute(
                f"{_ASSIGNMENT_SELECT_SQL} WHERE a.idempotency_key = %s",
                (payload.idempotency_key.strip(),),
            ).fetchall()
            if dup_idem:
                return _hydrate_assignments(conn, dup_idem)[0]

        active_dup = conn.execute(
            """
            SELECT id, assignment_status FROM app.contractor_assignments
            WHERE grievance_id = %s
              AND assignment_status IN ('PENDING_CONFIRMATION', 'ACCEPTED', 'IN_PROGRESS')
            LIMIT 1;
            """,
            (g_id,),
        ).fetchone()
        if active_dup is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Grievance {tracking_ref} already has an active contractor assignment "
                    f"({active_dup[1]}). Use Reassign instead."
                ),
            )

        c_row = conn.execute(
            """
            SELECT id, full_name, field_team, email, whatsapp_phone, is_active
            FROM app.field_contacts
            WHERE id = %s AND department_id = %s;
            """,
            (payload.contractor_contact_id, dept_id),
        ).fetchone()
        if c_row is None or not bool(c_row[5]):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Selected contractor must be an active directory contact "
                    "in this department."
                ),
            )
        con_id, con_name, _con_team, con_email, con_phone, _ = c_row

        # Persist linked field visit schedule cleanly (Group 2 table reuse)
        sched_row = conn.execute(
            """
            INSERT INTO app.field_visit_schedules (
                grievance_id, department_id, scheduled_date, time_window_start,
                time_window_end, assigned_officer_id, contractor_contact_id,
                schedule_status, notes, created_by_user_id, updated_by_user_id
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'SCHEDULED', %s, %s, %s)
            RETURNING id;
            """,
            (
                g_id,
                dept_id,
                payload.visit_date,
                payload.visit_window_start,
                payload.visit_window_end,
                actor.user_id,
                con_id,
                payload.work_instructions.strip(),
                actor.user_id,
                actor.user_id,
            ),
        ).fetchone()
        assert sched_row is not None
        schedule_id = sched_row[0]

        conn.execute(
            """
            INSERT INTO app.field_visit_schedule_history (
                schedule_id, grievance_id, action, new_date, new_window_start,
                new_window_end, reason, changed_by_user_id, actor_role
            )
            VALUES (%s, %s, 'SCHEDULED', %s, %s, %s, %s, %s, %s);
            """,
            (
                schedule_id,
                g_id,
                payload.visit_date,
                payload.visit_window_start,
                payload.visit_window_end,
                "Contractor assignment & field visit scheduled",
                actor.user_id,
                actor_role,
            ),
        )

        # Insert assignment row
        try:
            a_row = conn.execute(
                """
                INSERT INTO app.contractor_assignments (
                    grievance_id, department_id, contractor_contact_id,
                    field_visit_schedule_id, assigned_by_officer_id,
                    assignment_status, work_instructions, visit_date,
                    visit_window_start, visit_window_end,
                    resolution_deadline, confirmation_deadline,
                    confirmation_token_hash, phone_fallback_max_attempts,
                    idempotency_key
                )
                VALUES (
                    %s, %s, %s, %s, %s, 'PENDING_CONFIRMATION', %s, %s, %s, %s,
                    %s, %s, %s, %s, %s
                )
                RETURNING id;
                """,
                (
                    g_id,
                    dept_id,
                    con_id,
                    schedule_id,
                    actor.user_id,
                    payload.work_instructions.strip(),
                    payload.visit_date,
                    payload.visit_window_start,
                    payload.visit_window_end,
                    res_dl,
                    conf_dl,
                    token_hash,
                    max(1, settings.contractor_call_max_retries),
                    payload.idempotency_key.strip() if payload.idempotency_key else None,
                ),
            ).fetchone()
        except errors.UniqueViolation as exc:
            raise HTTPException(
                status_code=409,
                detail=f"Duplicate active contractor assignment blocked for {tracking_ref}.",
            ) from exc
        assert a_row is not None
        assignment_id = a_row[0]

        if str(cur_status) in {"SUBMITTED", "TRIAGE_PENDING"}:
            conn.execute(
                "UPDATE app.grievances SET status = 'ASSIGNED', updated_at = now() WHERE id = %s;",
                (g_id,),
            )
            conn.execute(
                """
                INSERT INTO app.grievance_status_history (
                    grievance_id, from_status, to_status, changed_by_user_id,
                    actor_kind, reason_code, safe_note
                )
                VALUES (%s, %s, 'ASSIGNED', %s, %s, 'CONTRACTOR_ASSIGNED', %s);
                """,
                (
                    g_id,
                    cur_status,
                    actor.user_id,
                    actor_role,
                    (
                        f"Scheduled field visit on {payload.visit_date} "
                        "and dispatched contractor request."
                    ),
                ),
            )

        base_portal = (
            getattr(settings, "frontend_base_url", None)
            or settings.contractor_portal_base_url
            or settings.public_app_base_url
            or "http://127.0.0.1:5173"
        ).rstrip("/")
        confirm_url = (
            f"{base_portal}/contractor/respond?assignment={assignment_id}&token={raw_token}"
        )
        from app.features.contractor_automation.safety_helpers import build_google_maps_url

        case_lat, case_lon, _is_sens = _lookup_grievance_coords(conn, g_id)
        maps_url = build_google_maps_url(case_lat, case_lon)
        maps_line = f"Maps: {maps_url}\n" if maps_url else ""
        win_start = payload.visit_window_start.strftime("%H:%M")
        win_end = payload.visit_window_end.strftime("%H:%M")
        win_str = f"{win_start} - {win_end}"
        contractor_msg = (
            f"LokSuno Task [{tracking_ref}]\n"
            f"Issue: {g_title}\n"
            f"Location: {loc_label}\n"
            f"{maps_line}"
            f"Instructions: {payload.work_instructions.strip()}\n"
            f"Visit: {payload.visit_date.isoformat()} ({win_str})\n"
            f"Confirm by: {conf_dl.strftime('%Y-%m-%d %H:%M UTC')}\n"
            f"Deadline: {res_dl.strftime('%Y-%m-%d %H:%M UTC')}\n\n"
            f"Reply ACCEPT or REJECT on WhatsApp.\n"
            f"Upload BEFORE/AFTER proof photos & GPS form: {confirm_url}"
        )

        from app.features.communications.outbox_publisher import try_emit_domain_event_in_tx

        try_emit_domain_event_in_tx(
            conn,
            aggregate_type="contractor_assignment",
            aggregate_id=assignment_id,
            event_type="contractor.assigned",
            correlation_id=uuid.uuid5(uuid.NAMESPACE_URL, f"loksuno-assign:{assignment_id}"),
            actor_kind=staff_actor_kind(actor_role),
            actor_id=str(actor.user_id),
            idempotency_key=f"contractor.assigned:{assignment_id}",
            safe_payload={
                "assignment_id": str(assignment_id),
                "grievance_id": str(g_id),
                "tracking_ref": str(tracking_ref),
                "department_id": str(dept_id),
                "confirmation_deadline": conf_dl.isoformat(),
                "resolution_deadline": res_dl.isoformat(),
                "audience": "contractor",
            },
        )

        if _is_n8n_owner(settings):
            _record_comm_log(
                conn,
                assignment_id=assignment_id,
                grievance_id=g_id,
                audience="CONTRACTOR",
                channel="EMAIL",
                event_stage="ASSIGNMENT_DISPATCH",
                recipient_masked=mask_email_for_display(str(con_email)) if con_email else "none",
                subject=f"[{tracking_ref}] LokSuno Field Assignment",
                body_preview=contractor_msg,
                outcome=DeliveryOutcome(
                    delivery_status="QUEUED", provider_name="n8n_orchestrator"
                ),
                idempotency_key=f"assign:{assignment_id}:contractor:email",
            )
            wa_out = DeliveryOutcome(delivery_status="QUEUED", provider_name="n8n_orchestrator")
        else:
            if con_email:
                email_out = dispatcher.send_email(
                    to_email=str(con_email),
                    subject=(
                        f"[{tracking_ref}] LokSuno Field Assignment — "
                        f"Confirm by {conf_dl.strftime('%d %b %H:%M UTC')}"
                    ),
                    body_text=contractor_msg,
                    idempotency_key=f"assign:{assignment_id}:contractor:email",
                )
                _record_comm_log(
                    conn,
                    assignment_id=assignment_id,
                    grievance_id=g_id,
                    audience="CONTRACTOR",
                    channel="EMAIL",
                    event_stage="ASSIGNMENT_DISPATCH",
                    recipient_masked=mask_email_for_display(str(con_email)),
                    subject=f"[{tracking_ref}] LokSuno Field Assignment",
                    body_preview=contractor_msg,
                    outcome=email_out,
                    idempotency_key=f"assign:{assignment_id}:contractor:email",
                )

            wa_out = _send_whatsapp(
                conn,
                settings,
                dispatcher,
                to_phone=con_phone,
                body_text=contractor_msg,
                audience="CONTRACTOR",
                assignment_id=assignment_id,
                grievance_id=g_id,
                tracking_ref=str(tracking_ref),
                idempotency_key=f"assign:{assignment_id}:contractor:whatsapp",
                template_variables=_assignment_template_variables(tracking_ref, assignment_id),
                approved_by_user_id=actor.user_id,
            )
        _record_comm_log(
            conn,
            assignment_id=assignment_id,
            grievance_id=g_id,
            audience="CONTRACTOR",
            channel="WHATSAPP",
            event_stage="ASSIGNMENT_DISPATCH",
            recipient_masked=mask_phone_for_display(con_phone),
            subject=None,
            body_preview=contractor_msg,
            outcome=wa_out,
            idempotency_key=f"assign:{assignment_id}:contractor:whatsapp",
        )

        # Citizen milestone notification: reviewed & scheduled (NOT contractor confirmation yet!)
        visit_iso = payload.visit_date.isoformat()
        citizen_sched_msg = (
            f"Update on LokSuno Grievance {tracking_ref} ({dept_name}): "
            f"An officer has reviewed and scheduled field inspection for {visit_iso} "
            f"({win_str}). Expected resolution deadline: {res_dl.strftime('%Y-%m-%d %H:%M UTC')}. "
            f"Awaiting contractor confirmation."
        )
        _dispatch_citizen_stage_notifications(
            conn=conn,
            settings=settings,
            dispatcher=dispatcher,
            assignment_id=assignment_id,
            grievance_id=g_id,
            tracking_ref=str(tracking_ref),
            citizen_user_id=citizen_uid,
            event_stage="CITIZEN_SCHEDULED",
            subject=f"[{tracking_ref}] Field Work Scheduled ({dept_name})",
            body_text=citizen_sched_msg,
        )

        try:
            record_audit_event(
                conn,
                AuditEventInput(
                    grievance_id=g_id,
                    actor_user_id=actor.user_id,
                    actor_kind=staff_actor_kind(actor_role),
                    action="contractor.assignment_created",
                    target_table="app.contractor_assignments",
                    target_id=str(assignment_id),
                    safe_metadata={
                        "tracking_ref": str(tracking_ref),
                        "contractor_name": con_name,
                        "visit_date": payload.visit_date.isoformat(),
                        "confirmation_deadline": conf_dl.isoformat(),
                        "resolution_deadline": res_dl.isoformat(),
                        "whatsapp_status": wa_out.delivery_status,
                    },
                ),
            )
        except AuditPersistenceError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        loaded = conn.execute(
            f"{_ASSIGNMENT_SELECT_SQL} WHERE a.id = %s;",
            (assignment_id,),
        ).fetchall()
        item = _hydrate_assignments(conn, loaded)[0]

    return item.model_copy(update={"confirmation_link_preview": confirm_url})


def _apply_contractor_decision_in_tx(
    conn: Connection[Any],
    *,
    settings: Settings,
    assignment_id: uuid.UUID,
    decision: str,
    note: str,
    actor_user_id: uuid.UUID | None,
    actor_kind: str,
    source_channel: str,
) -> ContractorAssignmentItem:
    row = conn.execute(
        """
        SELECT a.id, a.grievance_id, g.tracking_ref, g.citizen_user_id,
               g.department_id, d.department_name, g.status,
               a.assignment_status, a.visit_date, a.visit_window_start,
               a.visit_window_end, a.resolution_deadline, a.assigned_by_officer_id,
               a.field_visit_schedule_id, fc.full_name
        FROM app.contractor_assignments a
        JOIN app.grievances g ON g.id = a.grievance_id
        JOIN app.departments d ON d.id = a.department_id
        JOIN app.field_contacts fc ON fc.id = a.contractor_contact_id
        WHERE a.id = %s
        FOR UPDATE OF a;
        """,
        (assignment_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Contractor assignment not found.")

    (
        aid,
        g_id,
        tracking_ref,
        citizen_uid,
        dept_id,
        dept_name,
        g_status,
        cur_a_status,
        visit_date,
        ws,
        we,
        res_dl,
        officer_uid,
        sched_id,
        con_name,
    ) = row

    clean_note = note.strip()
    dispatcher = MultiChannelDispatcher(settings)

    if decision == "ACCEPT":
        if cur_a_status != "PENDING_CONFIRMATION":
            raise HTTPException(
                status_code=409,
                detail=f"Cannot accept assignment in status {cur_a_status}.",
            )
        conn.execute(
            """
            UPDATE app.contractor_assignments
            SET assignment_status = 'ACCEPTED',
                confirmed_at = now(),
                confirmation_decision_note = %s,
                updated_at = now()
            WHERE id = %s;
            """,
            (clean_note or f"Accepted via {source_channel}.", aid),
        )
        win_str = f"{ws.strftime('%H:%M')} - {we.strftime('%H:%M')}"
        citizen_msg = (
            f"LokSuno Confirmation [{tracking_ref}]: The {dept_name} field team "
            f"has accepted your municipal work assignment. Scheduled visit: "
            f"{visit_date.isoformat()} ({win_str}). Expected resolution deadline: "
            f"{res_dl.strftime('%Y-%m-%d %H:%M UTC')}."
        )
        _dispatch_citizen_stage_notifications(
            conn=conn,
            settings=settings,
            dispatcher=dispatcher,
            assignment_id=aid,
            grievance_id=g_id,
            tracking_ref=str(tracking_ref),
            citizen_user_id=citizen_uid,
            event_stage="CITIZEN_CONTRACTOR_CONFIRMED",
            subject=f"[{tracking_ref}] Contractor Assignment Confirmed",
            body_text=citizen_msg,
        )
        audit_action = "contractor.assignment_accepted"
        if hasattr(conn, "pgconn"):
            from app.features.work_orders.service import sync_work_order_from_contractor_event

            sync_work_order_from_contractor_event(
                conn,
                assignment_id=aid,
                target_work_order_status="ACCEPTED",
                event_type="STATUS_CHANGED",
                reason=clean_note or f"Contractor accepted via {source_channel}",
                actor_user_id=actor_user_id,
                actor_role=actor_kind,
            )
    elif decision == "REJECT":
        if cur_a_status != "PENDING_CONFIRMATION":
            raise HTTPException(
                status_code=409,
                detail=f"Cannot reject assignment in status {cur_a_status}.",
            )
        rej_reason = clean_note or "Rejected by contractor."
        conn.execute(
            """
            UPDATE app.contractor_assignments
            SET assignment_status = 'REJECTED',
                confirmed_at = now(),
                confirmation_decision_note = %s,
                updated_at = now()
            WHERE id = %s;
            """,
            (rej_reason, aid),
        )
        if sched_id is not None:
            conn.execute(
                """
                UPDATE app.field_visit_schedules
                SET schedule_status = 'CANCELLED', updated_at = now()
                WHERE id = %s;
                """,
                (sched_id,),
            )
        emit_operational_notification_in_tx(
            conn,
            recipient_user_id=officer_uid,
            grievance_id=g_id,
            notification_type="CASE_REASSIGNED",
            template_key="contractor_rejected_assignment",
            safe_message=(
                f"Contractor rejected assignment for {tracking_ref} ({rej_reason[:120]}). "
                "Please reassign to another available contractor."
            ),
            idempotency_key=f"notif:contractor_rejected:{aid}",
        )
        audit_action = "contractor.assignment_rejected"
        if hasattr(conn, "pgconn"):
            from app.features.work_orders.service import sync_work_order_from_contractor_event

            sync_work_order_from_contractor_event(
                conn,
                assignment_id=aid,
                target_work_order_status="REJECTED",
                event_type="STATUS_CHANGED",
                reason=rej_reason,
                actor_user_id=actor_user_id,
                actor_role=actor_kind,
            )
    else:  # START_WORK
        if cur_a_status != "ACCEPTED":
            raise HTTPException(
                status_code=409,
                detail=f"Work can only start after contractor ACCEPTED (current: {cur_a_status}).",
            )
        conn.execute(
            """
            UPDATE app.contractor_assignments
            SET assignment_status = 'IN_PROGRESS',
                started_at = now(),
                updated_at = now()
            WHERE id = %s;
            """,
            (aid,),
        )
        if str(g_status) in {"ASSIGNED", "REOPENED"}:
            conn.execute(
                """
                UPDATE app.grievances
                SET status = 'IN_PROGRESS', updated_at = now()
                WHERE id = %s;
                """,
                (g_id,),
            )
            conn.execute(
                """
                INSERT INTO app.grievance_status_history (
                    grievance_id, from_status, to_status, changed_by_user_id,
                    actor_kind, reason_code, safe_note
                )
                VALUES (%s, %s, 'IN_PROGRESS', %s, %s, 'CONTRACTOR_STARTED_WORK', %s);
                """,
                (
                    g_id,
                    g_status,
                    actor_user_id or officer_uid,
                    actor_kind,
                    clean_note or "Assigned contractor commenced field execution.",
                ),
            )
        audit_action = "contractor.work_started"
        if hasattr(conn, "pgconn"):
            from app.features.work_orders.service import sync_work_order_from_contractor_event

            sync_work_order_from_contractor_event(
                conn,
                assignment_id=aid,
                target_work_order_status="IN_PROGRESS",
                event_type="STATUS_CHANGED",
                reason=clean_note or "Contractor commenced field execution",
                actor_user_id=actor_user_id,
                actor_role=actor_kind,
            )

    if actor_kind == "system":
        conn.execute(
            """
            SELECT app.append_system_audit_event(
                %s::uuid, 'system', %s::text, %s::text, %s::text, %s::text, %s::text, %s::jsonb
            );
            """,
            (
                g_id,
                audit_action,
                "app.contractor_assignments",
                str(aid),
                "GROUP3_AUTOMATION_V1",
                "SUCCEEDED",
                f'{{"channel":"{source_channel}"}}',
            ),
        )
    else:
        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=g_id,
                actor_user_id=actor_user_id,
                actor_kind="officer" if actor_kind == "officer" else "admin",
                action=audit_action,
                target_table="app.contractor_assignments",
                target_id=str(aid),
                safe_metadata={"channel": source_channel, "note": clean_note[:200]},
            ),
        )

    loaded = conn.execute(
        f"{_ASSIGNMENT_SELECT_SQL} WHERE a.id = %s;",
        (aid,),
    ).fetchall()
    return _hydrate_assignments(conn, loaded)[0]


def respond_with_token_or_staff(
    *,
    assignment_id: uuid.UUID,
    payload: ContractorRespondRequest,
    settings: Settings,
    actor: AuthenticatedCitizen | None = None,
) -> ContractorAssignmentItem:
    """Confirm, reject, or start assignment via valid contractor token or authorized officer."""
    if actor is None:
        if not payload.token or not payload.token.strip():
            raise HTTPException(
                status_code=401,
                detail="Valid contractor confirmation token or staff authentication required.",
            )
        with open_backend_service_transaction(settings) as conn:
            chk = conn.execute(
                "SELECT confirmation_token_hash FROM app.contractor_assignments WHERE id = %s;",
                (assignment_id,),
            ).fetchone()
            if chk is None:
                raise HTTPException(status_code=404, detail="Assignment not found.")
            if not _verify_contractor_assignment_token(
                settings,
                stored_hash=str(chk[0]),
                assignment_id=assignment_id,
                candidate_token=payload.token,
            ):
                raise HTTPException(status_code=403, detail="Invalid confirmation token.")
            item = _apply_contractor_decision_in_tx(
                conn,
                settings=settings,
                assignment_id=assignment_id,
                decision=payload.decision,
                note=payload.note,
                actor_user_id=None,
                actor_kind="system",
                source_channel="contractor_portal",
            )
        if payload.decision == "ACCEPT":
            from app.features.communications.live_local_dispatch import (
                schedule_worker_accepted_confirmation,
            )

            schedule_worker_accepted_confirmation(settings, assignment_id=assignment_id)
        return item

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        a_row = conn.execute(
            """
            SELECT a.department_id, g.jurisdiction_id
            FROM app.contractor_assignments a
            JOIN app.grievances g ON g.id = a.grievance_id
            WHERE a.id = %s;
            """,
            (assignment_id,),
        ).fetchone()
        if a_row is None:
            raise HTTPException(status_code=404, detail="Assignment not found.")
        role = _authorize_dept_jurisdiction(conn, actor.user_id, a_row[0], a_row[1])
        item = _apply_contractor_decision_in_tx(
            conn,
            settings=settings,
            assignment_id=assignment_id,
            decision=payload.decision,
            note=payload.note,
            actor_user_id=actor.user_id,
            actor_kind="admin" if role == "admin" else "officer",
            source_channel="officer_console",
        )
    if payload.decision == "ACCEPT":
        from app.features.communications.live_local_dispatch import (
            schedule_worker_accepted_confirmation,
        )

        schedule_worker_accepted_confirmation(settings, assignment_id=assignment_id)
    return item


def get_contractor_portal_assignment(
    assignment_id: uuid.UUID,
    token: str,
    settings: Settings,
) -> ContractorPortalAssignmentView:
    """Return sanitized assignment view to a contractor holding the valid token."""
    if not token or not token.strip():
        raise HTTPException(status_code=401, detail="Confirmation token is required.")
    with open_backend_service_transaction(settings) as conn:
        row = conn.execute(
            """
            SELECT a.id, a.confirmation_token_hash, g.tracking_ref, g.title, g.public_summary,
                   COALESCE(
                       NULLIF(CONCAT_WS(', ', g.broad_locality, g.broad_taluka), ''),
                       'Not specified'
                   ),
                   d.department_name, fc.full_name, a.assignment_status, a.work_instructions,
                   a.visit_date, a.visit_window_start, a.visit_window_end,
                   a.resolution_deadline, a.confirmation_deadline, a.confirmation_decision_note,
                   a.confirmed_at, a.grievance_id
            FROM app.contractor_assignments a
            JOIN app.grievances g ON g.id = a.grievance_id
            JOIN app.departments d ON d.id = a.department_id
            JOIN app.field_contacts fc ON fc.id = a.contractor_contact_id
            WHERE a.id = %s;
            """,
            (assignment_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Assignment not found.")
        if not _verify_contractor_assignment_token(
            settings,
            stored_hash=str(row[1]),
            assignment_id=assignment_id,
            candidate_token=token,
        ):
            raise HTTPException(status_code=403, detail="Invalid confirmation token.")
        case_lat, case_lon, _is_sens = _lookup_grievance_coords(conn, row[17])
        ev_rows = conn.execute(
            """
            SELECT id, assignment_id, grievance_id, original_filename, verified_mime_type,
                   file_size_bytes, sha256, gps_latitude, gps_longitude, gps_source,
                   completion_notes, verification_status, review_reason, reviewed_at, submitted_at
            FROM app.contractor_completion_evidence
            WHERE assignment_id = %s
            ORDER BY submitted_at DESC;
            """,
            (assignment_id,),
        ).fetchall()
    from dataclasses import asdict

    from app.features.contractor_automation.safety_helpers import (
        build_google_maps_url,
        evaluate_gps_proximity,
        select_latest_before_after_comparison,
    )

    max_dist = float(getattr(settings, "evidence_max_gps_distance_meters", 150.0))
    ev_items: list[ContractorCompletionEvidenceItem] = []
    for e in ev_rows:
        role, clean_notes = _parse_evidence_role_and_notes(e[10])
        prox = evaluate_gps_proximity(
            photo_lat=e[7],
            photo_lon=e[8],
            case_lat=case_lat,
            case_lon=case_lon,
            max_radius_meters=max_dist,
        )
        ev_items.append(
            ContractorCompletionEvidenceItem(
                id=e[0],
                assignment_id=e[1],
                grievance_id=e[2],
                original_filename=e[3],
                verified_mime_type=e[4],
                file_size_bytes=int(e[5]),
                sha256=e[6],
                gps_latitude=e[7],
                gps_longitude=e[8],
                gps_source=e[9],
                gps_distance_meters=prox.distance_meters,
                gps_verification_status=prox.status,
                evidence_role=role,  # type: ignore[arg-type]
                completion_notes=clean_notes,
                verification_status=e[11],
                review_reason=e[12],
                reviewed_at=e[13],
                submitted_at=e[14],
            )
        )
    raw_comp = select_latest_before_after_comparison(ev_items, max_radius_meters=max_dist)
    comp_dto = BeforeAfterLocationComparison(**asdict(raw_comp)) if raw_comp is not None else None
    return ContractorPortalAssignmentView(
        assignment_id=row[0],
        tracking_ref=str(row[2]),
        grievance_title=str(row[3]),
        grievance_summary=str(row[4] or ""),
        location_label=str(row[5]),
        case_latitude=case_lat,
        case_longitude=case_lon,
        google_maps_url=build_google_maps_url(case_lat, case_lon),
        max_gps_distance_meters=max_dist,
        department_name=str(row[6]),
        contractor_name=str(row[7]) if row[7] else None,
        assignment_status=row[8],
        work_instructions=row[9],
        visit_date=row[10],
        visit_window_start=row[11],
        visit_window_end=row[12],
        resolution_deadline=row[13],
        confirmation_deadline=row[14],
        confirmation_decision_note=row[15],
        confirmed_at=row[16],
        evidence=ev_items,
        before_after_comparison=comp_dto,
    )


def reassign_contractor(
    actor: AuthenticatedCitizen,
    assignment_id: uuid.UUID,
    payload: ReassignContractorRequest,
    settings: Settings,
) -> ContractorAssignmentItem:
    """Reassign assignment cleanly after rejection, expiry, or officer reallocation."""
    now = datetime.now(UTC)
    dispatcher = MultiChannelDispatcher(settings)
    raw_token = secrets.token_urlsafe(24)
    token_hash = _hash_token(raw_token)

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        prev = conn.execute(
            """
            SELECT a.id, a.grievance_id, g.tracking_ref, g.title,
                   COALESCE(
                       NULLIF(CONCAT_WS(', ', g.broad_locality, g.broad_taluka), ''),
                       'Not specified'
                   ),
                   a.department_id, d.department_name, g.jurisdiction_id, g.citizen_user_id,
                   a.contractor_contact_id, a.field_visit_schedule_id, a.assignment_status,
                   a.work_instructions, a.visit_date, a.visit_window_start, a.visit_window_end,
                   a.resolution_deadline, a.confirmation_deadline
            FROM app.contractor_assignments a
            JOIN app.grievances g ON g.id = a.grievance_id
            JOIN app.departments d ON d.id = a.department_id
            WHERE a.id = %s
            FOR UPDATE OF a;
            """,
            (assignment_id,),
        ).fetchone()
        if prev is None:
            raise HTTPException(status_code=404, detail="Assignment not found.")
        (
            prev_id,
            g_id,
            tracking_ref,
            g_title,
            loc_label,
            dept_id,
            dept_name,
            jur_id,
            citizen_uid,
            old_con_id,
            sched_id,
            prev_status,
            old_inst,
            old_vdate,
            old_ws,
            old_we,
            old_res_dl,
            old_conf_dl,
        ) = prev
        actor_role = _authorize_dept_jurisdiction(conn, actor.user_id, dept_id, jur_id)

        if str(prev_status) in {"COMPLETED", "REASSIGNED", "CANCELLED"}:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot reassign assignment in status {prev_status}.",
            )
        if payload.new_contractor_contact_id == old_con_id:
            raise HTTPException(
                status_code=422,
                detail="Select a different active contractor for reassignment.",
            )

        c_row = conn.execute(
            """
            SELECT id, full_name, email, whatsapp_phone, is_active
            FROM app.field_contacts
            WHERE id = %s AND department_id = %s;
            """,
            (payload.new_contractor_contact_id, dept_id),
        ).fetchone()
        if c_row is None or not bool(c_row[4]):
            raise HTTPException(
                status_code=422,
                detail="New contractor must be active in this department.",
            )
        new_con_id, new_con_name, new_email, new_phone, _ = c_row

        v_date = payload.visit_date or old_vdate
        ws = payload.visit_window_start or old_ws
        we = payload.visit_window_end or old_we
        if we <= ws:
            raise HTTPException(
                status_code=422,
                detail="visit_window_end must be strictly after visit_window_start.",
            )
        res_dl = payload.resolution_deadline or old_res_dl
        conf_dl = payload.confirmation_deadline or (
            now + timedelta(hours=max(1, int(getattr(settings, "contractor_confirmation_timeout_hours", 2))))
        )
        work_inst = (payload.work_instructions or old_inst).strip()

        conn.execute(
            """
            UPDATE app.contractor_assignments
            SET assignment_status = 'REASSIGNED',
                updated_at = now()
            WHERE id = %s;
            """,
            (prev_id,),
        )

        new_sched_row = conn.execute(
            """
            INSERT INTO app.field_visit_schedules (
                grievance_id, department_id, scheduled_date, time_window_start,
                time_window_end, assigned_officer_id, contractor_contact_id,
                schedule_status, notes, created_by_user_id, updated_by_user_id
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'SCHEDULED', %s, %s, %s)
            RETURNING id;
            """,
            (
                g_id,
                dept_id,
                v_date,
                ws,
                we,
                actor.user_id,
                new_con_id,
                f"Reassigned: {payload.reason.strip()}",
                actor.user_id,
                actor.user_id,
            ),
        ).fetchone()
        assert new_sched_row is not None
        new_sched_id = new_sched_row[0]

        conn.execute(
            """
            INSERT INTO app.field_visit_schedule_history (
                schedule_id, grievance_id, action, new_date, new_window_start,
                new_window_end, reason, changed_by_user_id, actor_role
            )
            VALUES (%s, %s, 'REASSIGNED', %s, %s, %s, %s, %s, %s);
            """,
            (
                new_sched_id,
                g_id,
                v_date,
                ws,
                we,
                payload.reason.strip(),
                actor.user_id,
                actor_role,
            ),
        )

        new_a_row = conn.execute(
            """
            INSERT INTO app.contractor_assignments (
                grievance_id, department_id, contractor_contact_id,
                field_visit_schedule_id, assigned_by_officer_id,
                assignment_status, work_instructions, visit_date,
                visit_window_start, visit_window_end,
                resolution_deadline, confirmation_deadline,
                confirmation_token_hash, reassigned_from_id,
                phone_fallback_max_attempts
            )
            VALUES (
                %s, %s, %s, %s, %s, 'PENDING_CONFIRMATION', %s, %s, %s, %s,
                %s, %s, %s, %s, %s
            )
            RETURNING id;
            """,
            (
                g_id,
                dept_id,
                new_con_id,
                new_sched_id,
                actor.user_id,
                work_inst,
                v_date,
                ws,
                we,
                res_dl,
                conf_dl,
                token_hash,
                prev_id,
                max(1, settings.contractor_call_max_retries),
            ),
        ).fetchone()
        assert new_a_row is not None
        new_aid = new_a_row[0]

        base_portal = (
            getattr(settings, "frontend_base_url", None)
            or settings.contractor_portal_base_url
            or settings.public_app_base_url
            or "http://127.0.0.1:5173"
        ).rstrip("/")
        confirm_url = f"{base_portal}/contractor/respond?assignment={new_aid}&token={raw_token}"
        from app.features.contractor_automation.safety_helpers import build_google_maps_url

        case_lat, case_lon, _ = _lookup_grievance_coords(conn, g_id)
        maps_url = build_google_maps_url(case_lat, case_lon)
        maps_line = f"Maps: {maps_url}\n" if maps_url else ""
        win_str = f"{ws.strftime('%H:%M')} - {we.strftime('%H:%M')}"
        contractor_msg = (
            f"LokSuno Reassigned Task [{tracking_ref}]\n"
            f"Issue: {g_title}\n"
            f"Location: {loc_label}\n"
            f"{maps_line}"
            f"Instructions: {work_inst}\n"
            f"Visit: {v_date.isoformat()} ({win_str})\n"
            f"Confirm by: {conf_dl.strftime('%Y-%m-%d %H:%M UTC')}\n\n"
            f"Reply ACCEPT or REJECT on WhatsApp.\n"
            f"Upload BEFORE/AFTER proof photos & GPS form: {confirm_url}"
        )
        from app.features.communications.outbox_publisher import try_emit_domain_event_in_tx

        try_emit_domain_event_in_tx(
            conn,
            aggregate_type="contractor_assignment",
            aggregate_id=new_aid,
            event_type="grievance.reassigned",
            correlation_id=uuid.uuid5(uuid.NAMESPACE_URL, f"loksuno-reassign:{new_aid}"),
            actor_kind=staff_actor_kind(actor_role),
            actor_id=str(actor.user_id),
            idempotency_key=f"grievance.reassigned:{new_aid}",
            safe_payload={
                "assignment_id": str(new_aid),
                "grievance_id": str(g_id),
                "tracking_ref": str(tracking_ref),
                "department_id": str(dept_id),
                "confirmation_deadline": conf_dl.isoformat(),
                "audience": "contractor",
            },
        )
        if _is_n8n_owner(settings):
            _record_comm_log(
                conn,
                assignment_id=new_aid,
                grievance_id=g_id,
                audience="CONTRACTOR",
                channel="EMAIL",
                event_stage="ASSIGNMENT_DISPATCH",
                recipient_masked=mask_email_for_display(str(new_email)) if new_email else "none",
                subject=f"[{tracking_ref}] Reassigned Work Order",
                body_preview=contractor_msg,
                outcome=DeliveryOutcome(delivery_status="QUEUED", provider_name="n8n_orchestrator"),
                idempotency_key=f"assign:{new_aid}:contractor:email",
            )
            w_out = DeliveryOutcome(delivery_status="QUEUED", provider_name="n8n_orchestrator")
        else:
            if new_email:
                e_out = dispatcher.send_email(
                    to_email=str(new_email),
                    subject=f"[{tracking_ref}] Reassigned LokSuno Work Order",
                    body_text=contractor_msg,
                    idempotency_key=f"assign:{new_aid}:contractor:email",
                )
                _record_comm_log(
                    conn,
                    assignment_id=new_aid,
                    grievance_id=g_id,
                    audience="CONTRACTOR",
                    channel="EMAIL",
                    event_stage="ASSIGNMENT_DISPATCH",
                    recipient_masked=mask_email_for_display(str(new_email)),
                    subject=f"[{tracking_ref}] Reassigned Work Order",
                    body_preview=contractor_msg,
                    outcome=e_out,
                    idempotency_key=f"assign:{new_aid}:contractor:email",
                )
            w_out = _send_whatsapp(
                conn,
                settings,
                dispatcher,
                to_phone=new_phone,
                body_text=contractor_msg,
                audience="CONTRACTOR",
                assignment_id=new_aid,
                grievance_id=g_id,
                tracking_ref=str(tracking_ref),
                idempotency_key=f"assign:{new_aid}:contractor:whatsapp",
                template_variables=_assignment_template_variables(tracking_ref, new_aid),
                approved_by_user_id=actor.user_id,
            )
        _record_comm_log(
            conn,
            assignment_id=new_aid,
            grievance_id=g_id,
            audience="CONTRACTOR",
            channel="WHATSAPP",
            event_stage="ASSIGNMENT_DISPATCH",
            recipient_masked=mask_phone_for_display(new_phone),
            subject=None,
            body_preview=contractor_msg,
            outcome=w_out,
            idempotency_key=f"assign:{new_aid}:contractor:whatsapp",
        )

        # Citizen reassignment update
        citizen_msg = (
            f"Update on LokSuno Grievance {tracking_ref} ({dept_name}): "
            f"Work assignment has been reassigned to another authorized {dept_name} field team member "
            f"(visit planned for {v_date.isoformat()} {win_str}, "
            f"expected resolution: {res_dl.strftime('%Y-%m-%d %H:%M UTC')}). "
            "Awaiting confirmation."
        )
        _dispatch_citizen_stage_notifications(
            conn=conn,
            settings=settings,
            dispatcher=dispatcher,
            assignment_id=new_aid,
            grievance_id=g_id,
            tracking_ref=str(tracking_ref),
            citizen_user_id=citizen_uid,
            event_stage="CITIZEN_REASSIGNED",
            subject=f"[{tracking_ref}] Contractor Reassignment Update",
            body_text=citizen_msg,
        )

        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=g_id,
                actor_user_id=actor.user_id,
                actor_kind=staff_actor_kind(actor_role),
                action="contractor.reassigned",
                target_table="app.contractor_assignments",
                target_id=str(new_aid),
                safe_metadata={
                    "previous_assignment_id": str(prev_id),
                    "new_contractor": new_con_name,
                    "reason": payload.reason.strip(),
                },
            ),
        )

        loaded = conn.execute(
            f"{_ASSIGNMENT_SELECT_SQL} WHERE a.id = %s;",
            (new_aid,),
        ).fetchall()
        item = _hydrate_assignments(conn, loaded)[0]

    return item.model_copy(update={"confirmation_link_preview": confirm_url})


def upload_completion_evidence(
    *,
    assignment_id: uuid.UUID,
    filename: str | None,
    content_type: str | None,
    raw_bytes: bytes,
    completion_notes: str,
    device_latitude: float | None,
    device_longitude: float | None,
    settings: Settings,
    evidence_role: str = "AFTER",
    token: str | None = None,
    actor: AuthenticatedCitizen | None = None,
) -> ContractorCompletionEvidenceItem:
    """Validate BEFORE/AFTER photo, extract EXIF GPS & timestamp before strip, check 150m radius."""
    if not raw_bytes:
        raise HTTPException(status_code=422, detail="Uploaded photo cannot be empty.")
    norm_role = _normalize_evidence_role(evidence_role)
    if (device_latitude is None) != (device_longitude is None):
        raise HTTPException(
            status_code=422,
            detail="Both device latitude and longitude are required when sending GPS coordinates.",
        )
    if device_latitude is not None and device_longitude is not None:
        import math

        if (
            not math.isfinite(float(device_latitude))
            or not math.isfinite(float(device_longitude))
            or not (-90.0 <= float(device_latitude) <= 90.0)
            or not (-180.0 <= float(device_longitude) <= 180.0)
        ):
            raise HTTPException(status_code=422, detail="Invalid GPS coordinate bounds.")

    # Verify auth (token OR scoped officer)
    if actor is None:
        if not token or not token.strip():
            raise HTTPException(
                status_code=401, detail="Confirmation token or officer authentication required."
            )
        with open_backend_service_transaction(settings) as conn:
            a_row = conn.execute(
                """
                SELECT a.id, a.grievance_id, a.department_id, a.assignment_status,
                       a.confirmation_token_hash, g.tracking_ref, g.status, a.assigned_by_officer_id
                FROM app.contractor_assignments a
                JOIN app.grievances g ON g.id = a.grievance_id
                WHERE a.id = %s;
                """,
                (assignment_id,),
            ).fetchone()
            if a_row is None:
                raise HTTPException(status_code=404, detail="Assignment not found.")
            if not _verify_contractor_assignment_token(
                settings,
                stored_hash=str(a_row[4]),
                assignment_id=assignment_id,
                candidate_token=token,
            ):
                raise HTTPException(status_code=403, detail="Invalid confirmation token.")
            actor_uid = a_row[7]
            actor_kind = "system"
    else:
        with open_rls_transaction(actor.user_id, settings=settings) as conn:
            a_row = conn.execute(
                """
                SELECT a.id, a.grievance_id, a.department_id, a.assignment_status,
                       a.confirmation_token_hash, g.tracking_ref, g.status, g.jurisdiction_id
                FROM app.contractor_assignments a
                JOIN app.grievances g ON g.id = a.grievance_id
                WHERE a.id = %s;
                """,
                (assignment_id,),
            ).fetchone()
            if a_row is None:
                raise HTTPException(status_code=404, detail="Assignment not found.")
            role = _authorize_dept_jurisdiction(conn, actor.user_id, a_row[2], a_row[7])
            actor_uid = actor.user_id
            actor_kind = "admin" if role == "admin" else "officer"

    g_id = a_row[1]
    a_status = str(a_row[3])
    tracking_ref = str(a_row[5])
    cur_g_status = str(a_row[6])
    if a_status not in {"ACCEPTED", "IN_PROGRESS", "COMPLETED"}:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot upload completion photos while assignment is {a_status}.",
        )
    if cur_g_status in {"RESOLVED", "CLOSED"}:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot upload completion photos after grievance is {cur_g_status}.",
        )
    with open_backend_service_transaction(settings) as chk_conn:
        if hasattr(chk_conn, "pgconn"):
            already_approved_after = chk_conn.execute(
                """
                SELECT 1 FROM app.contractor_completion_evidence
                WHERE assignment_id = %s
                  AND verification_status = 'APPROVED'
                  AND upper(COALESCE(completion_notes, '')) NOT LIKE '[BEFORE]%%'
                LIMIT 1;
                """,
                (assignment_id,),
            ).fetchone()
            if already_approved_after is not None:
                raise HTTPException(
                    status_code=409,
                    detail="AFTER completion evidence has already been approved for this assignment.",
                )

    # Extract EXIF GPS + capture timestamp + integrity BEFORE any metadata stripping!
    from app.features.contractor_automation.transports import extract_exif_metadata_from_image_bytes

    exif_lat, exif_lon, gps_source, exif_captured_at, exif_integrity = (
        extract_exif_metadata_from_image_bytes(raw_bytes)
    )
    if exif_lat is None and device_latitude is not None and device_longitude is not None:
        exif_lat, exif_lon, gps_source = (
            round(float(device_latitude), 6),
            round(float(device_longitude), 6),
            "device_reported",
        )
    try:
        validated = validate_lifecycle_media_payload(
            raw_bytes=raw_bytes,
            raw_filename=filename,
            declared_mime_type=content_type,
            purpose="RESOLUTION_EVIDENCE",
            grievance_id=g_id,
            scope_id=assignment_id,
            max_image_size_mb=settings.resolution_image_max_file_size_mb,
            max_upload_size_mb=CAMERA_PHOTO_MAX_UPLOAD_MB,
            max_image_dimension_px=settings.resolution_image_max_dimension_px,
            video_enabled=False,
            max_video_size_mb=settings.resolution_video_max_file_size_mb,
        )
    except EvidenceValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    object_key = f"contractor-completion/{assignment_id}/{validated.storage_object_key}"
    bucket = settings.evidence_storage_bucket
    upload_storage_object_server_side(
        settings=settings,
        bucket=bucket,
        object_key=object_key,
        data=validated.sanitized_bytes,
        content_type=validated.verified_mime_type,
    )

    with open_backend_service_transaction(settings, actor_user_id=actor_uid) as conn:
        # PostGIS-safe canonical grievance coordinates lookup for 150m GPS verification (advisory flag!).
        case_lat, case_lon, _ = _lookup_grievance_coords(conn, g_id)
        from app.features.contractor_automation.safety_helpers import (
        evaluate_gps_proximity,
        select_latest_before_after_comparison,
    )

        prox = evaluate_gps_proximity(
            photo_lat=exif_lat,
            photo_lon=exif_lon,
            case_lat=case_lat,
            case_lon=case_lon,
            max_radius_meters=float(getattr(settings, "evidence_max_gps_distance_meters", 150.0)),
        )
        # Check duplicate SHA-256 against citizen's before-photo & previous completion uploads!
        dup_warning: str | None = None
        dup_before = conn.execute(
            """
            SELECT 1 FROM app.grievance_attachments
            WHERE grievance_id = %s AND sha256 = %s AND deleted_at IS NULL
            LIMIT 1;
            """,
            (g_id, validated.sha256),
        ).fetchone()
        if dup_before is not None:
            dup_warning = "MATCHES_CITIZEN_BEFORE_PHOTO"
        else:
            dup_prev = conn.execute(
                """
                SELECT 1 FROM app.contractor_completion_evidence
                WHERE grievance_id = %s AND sha256 = %s
                LIMIT 1;
                """,
                (g_id, validated.sha256),
            ).fetchone()
            if dup_prev is not None:
                dup_warning = "DUPLICATE_PREVIOUS_COMPLETION_PHOTO"

        ev_row = conn.execute(
            """
            INSERT INTO app.contractor_completion_evidence (
                assignment_id, grievance_id, storage_bucket, storage_object_key,
                original_filename, verified_mime_type, file_size_bytes, sha256,
                gps_latitude, gps_longitude, gps_source, completion_notes,
                verification_status
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'PENDING_REVIEW')
            RETURNING id, assignment_id, grievance_id, original_filename, verified_mime_type,
                      file_size_bytes, sha256, gps_latitude, gps_longitude, gps_source,
                      completion_notes, verification_status, review_reason, reviewed_at,
                      submitted_at;
            """,
            (
                assignment_id,
                g_id,
                bucket,
                object_key,
                validated.original_filename,
                validated.verified_mime_type,
                validated.file_size_bytes,
                validated.sha256,
                exif_lat,
                exif_lon,
                gps_source,
                _format_evidence_notes(norm_role, completion_notes),
            ),
        ).fetchone()
        assert ev_row is not None

        conn.execute(
            """
            UPDATE app.contractor_assignments
            SET assignment_status = CASE
                    WHEN %s = 'AFTER' THEN 'COMPLETED'
                    ELSE assignment_status
                END,
                completed_at = CASE
                    WHEN %s = 'AFTER' THEN COALESCE(completed_at, now())
                    ELSE completed_at
                END,
                updated_at = now()
            WHERE id = %s;
            """,
            (norm_role, norm_role, assignment_id),
        )

        # NEVER move grievance directly to RESOLVED/CLOSED — strictly RESOLUTION_PENDING_REVIEW!
        if norm_role == "AFTER" and cur_g_status not in {"RESOLUTION_PENDING_REVIEW", "RESOLVED", "CLOSED"}:
            conn.execute(
                """
                UPDATE app.grievances
                SET status = 'RESOLUTION_PENDING_REVIEW',
                    updated_at = now()
                WHERE id = %s;
                """,
                (g_id,),
            )
            conn.execute(
                """
                INSERT INTO app.grievance_status_history (
                    grievance_id, from_status, to_status, changed_by_user_id,
                    actor_kind, reason_code, safe_note
                )
                VALUES (
                    %s, %s, 'RESOLUTION_PENDING_REVIEW', %s, %s,
                    'CONTRACTOR_EVIDENCE_SUBMITTED', %s
                );
                """,
                (
                    g_id,
                    cur_g_status,
                    actor_uid,
                    actor_kind,
                    (
                        f"Completion photo submitted ({validated.original_filename}); "
                        "awaiting officer verification."
                    ),
                ),
            )

        # Notify supervising officer
        off_row = conn.execute(
            "SELECT assigned_by_officer_id FROM app.contractor_assignments WHERE id = %s;",
            (assignment_id,),
        ).fetchone()
        if off_row and off_row[0]:
            emit_operational_notification_in_tx(
                conn,
                recipient_user_id=off_row[0],
                grievance_id=g_id,
                notification_type="FIELD_TASK_DELEGATED",
                template_key="completion_evidence_submitted",
                safe_message=(
                    f"Contractor uploaded completion evidence for {tracking_ref}. "
                    "Officer verification is required before closing the grievance."
                ),
                idempotency_key=f"notif:evidence_submitted:{ev_row[0]}",
            )
        if hasattr(conn, "pgconn"):
            from app.features.work_orders.service import sync_work_order_from_contractor_event

            sync_work_order_from_contractor_event(
                conn,
                assignment_id=assignment_id,
                target_work_order_status="COMPLETION_SUBMITTED",
                event_type="EVIDENCE_SUBMITTED",
                reason=f"Completion photo uploaded ({validated.original_filename})",
                actor_user_id=actor_uid,
                actor_role=actor_kind,
            )

    return ContractorCompletionEvidenceItem(
        id=ev_row[0],
        assignment_id=ev_row[1],
        grievance_id=ev_row[2],
        original_filename=ev_row[3],
        verified_mime_type=ev_row[4],
        file_size_bytes=int(ev_row[5]),
        sha256=ev_row[6],
        gps_latitude=ev_row[7],
        gps_longitude=ev_row[8],
        gps_source=ev_row[9],
        gps_distance_meters=prox.distance_meters,
        gps_verification_status=prox.status,
        evidence_role=norm_role,  # type: ignore[arg-type]
        exif_captured_at=exif_captured_at,
        exif_integrity_status=exif_integrity,
        duplicate_match_warning=dup_warning,
        completion_notes=_parse_evidence_role_and_notes(ev_row[10])[1],
        verification_status=ev_row[11],
        review_reason=ev_row[12],
        reviewed_at=ev_row[13],
        submitted_at=ev_row[14],
    )


def verify_completion_evidence(
    actor: AuthenticatedCitizen,
    evidence_id: uuid.UUID,
    payload: OfficerVerifyEvidenceRequest,
    settings: Settings,
) -> ContractorCompletionEvidenceItem:
    """Officer approves completion photo (resolving grievance + citizen update) or rejects."""
    reason = payload.reason.strip()
    if payload.decision == "REJECT" and len(reason) < 5:
        raise HTTPException(
            status_code=422,
            detail="Rejection reason of at least 5 characters is required to return work.",
        )

    dispatcher = MultiChannelDispatcher(settings)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        row = conn.execute(
            """
            SELECT e.id, e.assignment_id, e.grievance_id, g.tracking_ref, g.department_id,
                   g.jurisdiction_id, g.status, g.citizen_user_id, d.department_name,
                   e.original_filename, e.gps_latitude, e.gps_longitude, e.gps_source,
                   a.field_visit_schedule_id, fc.email, fc.whatsapp_phone,
                   e.completion_notes, e.verification_status
            FROM app.contractor_completion_evidence e
            JOIN app.contractor_assignments a ON a.id = e.assignment_id
            JOIN app.grievances g ON g.id = e.grievance_id
            JOIN app.departments d ON d.id = g.department_id
            JOIN app.field_contacts fc ON fc.id = a.contractor_contact_id
            WHERE e.id = %s
            FOR UPDATE OF e;
            """,
            (evidence_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Completion evidence record not found.")

        (
            ev_id,
            aid,
            g_id,
            tracking_ref,
            dept_id,
            jur_id,
            cur_g_status,
            citizen_uid,
            dept_name,
            orig_name,
            gps_lat,
            gps_lon,
            gps_src,
            sched_id,
            con_email,
            con_phone,
        ) = row[:16]
        ev_raw_notes = row[16] if len(row) > 16 else ""
        ev_cur_status = str(row[17]) if len(row) > 17 and row[17] else "PENDING_REVIEW"
        ev_role, _ = _parse_evidence_role_and_notes(ev_raw_notes)
        actor_role = _authorize_dept_jurisdiction(conn, actor.user_id, dept_id, jur_id)
        if ev_cur_status != "PENDING_REVIEW":
            raise HTTPException(
                status_code=409,
                detail=f"Evidence has already been {ev_cur_status.lower()}.",
            )

        case_lat, case_lon, _ = _lookup_grievance_coords(conn, g_id)
        from app.features.contractor_automation.safety_helpers import (
        evaluate_gps_proximity,
        select_latest_before_after_comparison,
    )

        prox = evaluate_gps_proximity(
            photo_lat=gps_lat,
            photo_lon=gps_lon,
            case_lat=case_lat,
            case_lon=case_lon,
            max_radius_meters=float(getattr(settings, "evidence_max_gps_distance_meters", 150.0)),
        )

        if payload.decision == "APPROVE" and ev_role == "BEFORE":
            # Approving a BEFORE photo verifies baseline condition only — it MUST NOT
            # resolve the grievance or send the citizen a completion receipt!
            ev_upd = conn.execute(
                """
                UPDATE app.contractor_completion_evidence
                SET verification_status = 'APPROVED',
                    reviewed_by_officer_id = %s,
                    review_reason = %s,
                    reviewed_at = now()
                WHERE id = %s
                RETURNING id, assignment_id, grievance_id, original_filename, verified_mime_type,
                          file_size_bytes, sha256, gps_latitude, gps_longitude, gps_source,
                          completion_notes, verification_status, review_reason, reviewed_at,
                          submitted_at;
                """,
                (actor.user_id, reason or "BEFORE photo reviewed and approved.", ev_id),
            ).fetchone()
            assert ev_upd is not None
            audit_action = "contractor.before_evidence_approved"
        elif payload.decision == "APPROVE":
            target_status = payload.target_terminal_status
            ev_upd = conn.execute(
                """
                UPDATE app.contractor_completion_evidence
                SET verification_status = 'APPROVED',
                    reviewed_by_officer_id = %s,
                    review_reason = %s,
                    reviewed_at = now()
                WHERE id = %s
                RETURNING id, assignment_id, grievance_id, original_filename, verified_mime_type,
                          file_size_bytes, sha256, gps_latitude, gps_longitude, gps_source,
                          completion_notes, verification_status, review_reason, reviewed_at,
                          submitted_at;
                """,
                (actor.user_id, reason or "Verified and approved by officer.", ev_id),
            ).fetchone()
            assert ev_upd is not None

            conn.execute(
                """
                UPDATE app.grievances
                SET status = %s,
                    resolved_at = COALESCE(resolved_at, now()),
                    closed_at = CASE
                        WHEN %s = 'CLOSED' THEN COALESCE(closed_at, now())
                        ELSE closed_at
                    END,
                    updated_at = now()
                WHERE id = %s;
                """,
                (target_status, target_status, g_id),
            )
            conn.execute(
                """
                INSERT INTO app.grievance_status_history (
                    grievance_id, from_status, to_status, changed_by_user_id,
                    actor_kind, reason_code, safe_note
                )
                VALUES (%s, %s, %s, %s, %s, 'OFFICER_EVIDENCE_APPROVED', %s);
                """,
                (
                    g_id,
                    cur_g_status,
                    target_status,
                    actor.user_id,
                    actor_role,
                    reason or "Completion photo verified and grievance resolved.",
                ),
            )
            if sched_id is not None:
                conn.execute(
                    """
                    UPDATE app.field_visit_schedules
                    SET schedule_status = 'COMPLETED', updated_at = now()
                    WHERE id = %s;
                    """,
                    (sched_id,),
                )

            receipt_url_line = ""
            try:
                rlink = issue_citizen_receipt_link(settings, tracking_ref=str(tracking_ref))
                if rlink:
                    receipt_url_line = (
                        f" View verified receipt, confirm resolution, and rate the work: {rlink}"
                    )
            except Exception:
                receipt_url_line = ""
            citizen_done_msg = (
                f"LokSuno Grievance {tracking_ref} ({dept_name}) is now {target_status}. "
                f"Completion evidence has been verified and approved by the reviewing officer."
                f"{receipt_url_line}"
            )
            _dispatch_citizen_stage_notifications(
                conn=conn,
                settings=settings,
                dispatcher=dispatcher,
                assignment_id=aid,
                grievance_id=g_id,
                tracking_ref=str(tracking_ref),
                citizen_user_id=citizen_uid,
                event_stage="CITIZEN_COMPLETED",
                subject=f"[{tracking_ref}] Work Verified & {target_status}",
                body_text=citizen_done_msg,
            )
            from app.features.communications.outbox_publisher import try_emit_domain_event_in_tx

            try_emit_domain_event_in_tx(
                conn,
                aggregate_type="grievance",
                aggregate_id=g_id,
                event_type="grievance.resolved",
                correlation_id=uuid.uuid5(uuid.NAMESPACE_URL, f"loksuno-resolve:{ev_id}"),
                actor_kind=staff_actor_kind(actor_role),
                actor_id=str(actor.user_id),
                idempotency_key=f"grievance.resolved:{ev_id}",
                safe_payload={
                    "grievance_id": str(g_id),
                    "assignment_id": str(aid),
                    "tracking_ref": str(tracking_ref),
                    "to_status": target_status,
                    "audience": "citizen",
                },
            )
            audit_action = "contractor.evidence_approved"
            if hasattr(conn, "pgconn"):
                from app.features.work_orders.service import sync_work_order_from_contractor_event

                sync_work_order_from_contractor_event(
                    conn,
                    assignment_id=aid,
                    target_work_order_status="COMPLETED",
                    event_type="VERIFIED_COMPLETED",
                    reason=reason or "Completion evidence approved by officer",
                    actor_user_id=actor.user_id,
                    actor_role=actor_role,
                )
        else:
            ev_upd = conn.execute(
                """
                UPDATE app.contractor_completion_evidence
                SET verification_status = 'REJECTED',
                    reviewed_by_officer_id = %s,
                    review_reason = %s,
                    reviewed_at = now()
                WHERE id = %s
                RETURNING id, assignment_id, grievance_id, original_filename, verified_mime_type,
                          file_size_bytes, sha256, gps_latitude, gps_longitude, gps_source,
                          completion_notes, verification_status, review_reason, reviewed_at,
                          submitted_at;
                """,
                (actor.user_id, reason, ev_id),
            ).fetchone()
            assert ev_upd is not None

            if ev_role == "AFTER":
                conn.execute(
                    """
                    UPDATE app.contractor_assignments
                    SET assignment_status = 'IN_PROGRESS',
                        completed_at = NULL,
                        updated_at = now()
                    WHERE id = %s;
                    """,
                    (aid,),
                )
                if str(cur_g_status) not in {"IN_PROGRESS", "RESOLVED", "CLOSED"}:
                    conn.execute(
                        """
                        UPDATE app.grievances
                        SET status = 'IN_PROGRESS', updated_at = now()
                        WHERE id = %s;
                        """,
                        (g_id,),
                    )
                    conn.execute(
                        """
                        INSERT INTO app.grievance_status_history (
                            grievance_id, from_status, to_status, changed_by_user_id,
                            actor_kind, reason_code, safe_note
                        )
                        VALUES (%s, %s, 'IN_PROGRESS', %s, %s, 'EVIDENCE_REJECTED_REWORK', %s);
                        """,
                        (g_id, cur_g_status, actor.user_id, actor_role, reason),
                    )

            rework_msg = (
                f"LokSuno Evidence Rejected [{tracking_ref}]: Officer requested rework ({reason}). "
                "Please remediate and upload revised completion photographs."
            )
            from app.features.communications.outbox_publisher import try_emit_domain_event_in_tx

            try_emit_domain_event_in_tx(
                conn,
                aggregate_type="contractor_assignment",
                aggregate_id=aid,
                event_type="work_order.status_changed",
                correlation_id=uuid.uuid5(uuid.NAMESPACE_URL, f"loksuno-rework:{ev_id}"),
                actor_kind=staff_actor_kind(actor_role),
                actor_id=str(actor.user_id),
                idempotency_key=f"work_order.rework:{ev_id}",
                safe_payload={
                    "grievance_id": str(g_id),
                    "assignment_id": str(aid),
                    "tracking_ref": str(tracking_ref),
                    "reason": "EVIDENCE_REJECTED_REWORK",
                    "audience": "contractor",
                },
            )
            if _is_n8n_owner(settings):
                _record_comm_log(
                    conn,
                    assignment_id=aid,
                    grievance_id=g_id,
                    audience="CONTRACTOR",
                    channel="EMAIL",
                    event_stage="EVIDENCE_REVIEW",
                    recipient_masked=mask_email_for_display(str(con_email)) if con_email else "none",
                    subject=f"[{tracking_ref}] Rework Required",
                    body_preview=rework_msg,
                    outcome=DeliveryOutcome(
                        delivery_status="QUEUED", provider_name="n8n_orchestrator"
                    ),
                    idempotency_key=f"ev_reject:{ev_id}:email",
                )
            else:
                if con_email:
                    e_out = dispatcher.send_email(
                        to_email=str(con_email),
                        subject=f"[{tracking_ref}] Rework Required — Completion Evidence Rejected",
                        body_text=rework_msg,
                        idempotency_key=f"ev_reject:{ev_id}:email",
                    )
                    _record_comm_log(
                        conn,
                        assignment_id=aid,
                        grievance_id=g_id,
                        audience="CONTRACTOR",
                        channel="EMAIL",
                        event_stage="EVIDENCE_REVIEW",
                        recipient_masked=mask_email_for_display(str(con_email)),
                        subject=f"[{tracking_ref}] Rework Required",
                        body_preview=rework_msg,
                        outcome=e_out,
                        idempotency_key=f"ev_reject:{ev_id}:email",
                    )
                w_out = _send_whatsapp(
                    conn,
                    settings,
                    dispatcher,
                    to_phone=con_phone,
                    body_text=rework_msg,
                    audience="CONTRACTOR",
                    assignment_id=aid,
                    grievance_id=g_id,
                    tracking_ref=str(tracking_ref),
                    idempotency_key=f"ev_reject:{ev_id}:wa",
                    approved_by_user_id=actor.user_id,
                )
                _record_comm_log(
                    conn,
                    assignment_id=aid,
                    grievance_id=g_id,
                    audience="CONTRACTOR",
                    channel="WHATSAPP",
                    event_stage="EVIDENCE_REVIEW",
                    recipient_masked=mask_phone_for_display(con_phone),
                    subject=None,
                    body_preview=rework_msg,
                    outcome=w_out,
                    idempotency_key=f"ev_reject:{ev_id}:wa",
                )
            if hasattr(conn, "pgconn"):
                from app.features.work_orders.service import sync_work_order_from_contractor_event

                sync_work_order_from_contractor_event(
                    conn,
                    assignment_id=aid,
                    target_work_order_status="IN_PROGRESS",
                    event_type="STATUS_CHANGED",
                    reason=f"Evidence rejected for rework: {reason}",
                    actor_user_id=actor.user_id,
                    actor_role=actor_role,
                )
            audit_action = (
                "contractor.before_evidence_rejected"
                if ev_role == "BEFORE"
                else "contractor.evidence_rejected"
            )

        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=g_id,
                actor_user_id=actor.user_id,
                actor_kind=staff_actor_kind(actor_role),
                action=audit_action,
                target_table="app.contractor_completion_evidence",
                target_id=str(ev_id),
                safe_metadata={"decision": payload.decision, "reason": reason[:200]},
            ),
        )

    from app.features.communications.live_local_dispatch import (
        schedule_citizen_lifecycle_notification,
    )

    if payload.decision == "APPROVE" and ev_role == "AFTER":
        schedule_citizen_lifecycle_notification(
            settings,
            grievance_id=g_id,
            status_label=payload.target_terminal_status,
            event_type="grievance.resolved",
            note=reason or "Work verified and resolved by the reviewing officer.",
            dedupe_key=f"cit:resolved:{ev_id}",
        )
    elif payload.decision == "REJECT" and ev_role == "AFTER":
        schedule_citizen_lifecycle_notification(
            settings,
            grievance_id=g_id,
            status_label="IN_PROGRESS",
            event_type="grievance.status_changed",
            note="Additional corrective work requested after officer inspection.",
            dedupe_key=f"cit:rework:{ev_id}",
        )

    return ContractorCompletionEvidenceItem(
        id=ev_upd[0],
        assignment_id=ev_upd[1],
        grievance_id=ev_upd[2],
        original_filename=ev_upd[3],
        verified_mime_type=ev_upd[4],
        file_size_bytes=int(ev_upd[5]),
        sha256=ev_upd[6],
        gps_latitude=ev_upd[7],
        gps_longitude=ev_upd[8],
        gps_source=ev_upd[9],
        gps_distance_meters=prox.distance_meters,
        gps_verification_status=prox.status,
        evidence_role=ev_role,  # type: ignore[arg-type]
        completion_notes=_parse_evidence_role_and_notes(ev_upd[10])[1],
        verification_status=ev_upd[11],
        review_reason=ev_upd[12],
        reviewed_at=ev_upd[13],
        submitted_at=ev_upd[14],
    )


def get_evidence_signed_url(
    actor: AuthenticatedCitizen,
    evidence_id: uuid.UUID,
    settings: Settings,
) -> dict[str, Any]:
    """Generate short-lived signed preview URL for authorized staff only."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        row = conn.execute(
            """
            SELECT e.storage_bucket, e.storage_object_key, g.department_id, g.jurisdiction_id
            FROM app.contractor_completion_evidence e
            JOIN app.grievances g ON g.id = e.grievance_id
            WHERE e.id = %s;
            """,
            (evidence_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Completion evidence not found.")
        _authorize_dept_jurisdiction(conn, actor.user_id, row[2], row[3])
        bucket, obj_key = str(row[0]), str(row[1])
    signed_url = create_signed_url_server_side(
        settings=settings,
        bucket=bucket,
        object_key=obj_key,
        expires_in_seconds=settings.evidence_signed_url_ttl_seconds,
    )
    return {
        "signed_url": signed_url,
        "expires_in_seconds": settings.evidence_signed_url_ttl_seconds,
    }


_PROOF_ASSESSMENT_LIMIT = 256
_PROOF_ASSESSMENTS: OrderedDict[tuple[Any, ...], OfficerProofAssessment] = OrderedDict()
_PROOF_ASSESSMENTS_LOCK = threading.Lock()


def _remember_proof_assessment(key: tuple[Any, ...], result: OfficerProofAssessment) -> None:
    with _PROOF_ASSESSMENTS_LOCK:
        _PROOF_ASSESSMENTS[key] = result
        _PROOF_ASSESSMENTS.move_to_end(key)
        while len(_PROOF_ASSESSMENTS) > _PROOF_ASSESSMENT_LIMIT:
            _PROOF_ASSESSMENTS.popitem(last=False)


def get_proof_assessment(
    actor: AuthenticatedCitizen,
    assignment_id: uuid.UUID,
    settings: Settings,
) -> OfficerProofAssessment:
    """Advisory comparison of the newest BEFORE and AFTER photo that is not rejected.

    A storage or image problem is an answer here, never an error: the officer's review goes on.
    """
    from app.features.contractor_automation.image_similarity import assess_before_after
    from app.features.contractor_automation.safety_helpers import (
        evaluate_before_after_proximity,
        evaluate_gps_proximity,
    )

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        row = conn.execute(
            """
            SELECT a.grievance_id, g.department_id, g.jurisdiction_id
            FROM app.contractor_assignments a
            JOIN app.grievances g ON g.id = a.grievance_id
            WHERE a.id = %s;
            """,
            (assignment_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Assignment not found.")
        _authorize_dept_jurisdiction(conn, actor.user_id, row[1], row[2])
        photos = conn.execute(
            """
            SELECT id, storage_bucket, storage_object_key, sha256, gps_latitude, gps_longitude,
                   completion_notes
            FROM app.contractor_completion_evidence
            WHERE assignment_id = %s AND verification_status <> 'REJECTED'
            ORDER BY submitted_at DESC;
            """,
            (assignment_id,),
        ).fetchall()
        case_lat, case_lon, _ = _lookup_grievance_coords(conn, row[0])

    newest: dict[str, Any] = {}
    for photo in photos:
        newest.setdefault(_parse_evidence_role_and_notes(photo[6])[0], photo)
    before, after = newest.get("BEFORE"), newest.get("AFTER")
    radius = float(settings.evidence_max_gps_distance_meters)
    proximity = evaluate_before_after_proximity(
        before_lat=before[4] if before else None,
        before_lon=before[5] if before else None,
        after_lat=after[4] if after else None,
        after_lon=after[5] if after else None,
        max_radius_meters=radius,
    )
    site = evaluate_gps_proximity(
        photo_lat=after[4] if after else None,
        photo_lon=after[5] if after else None,
        case_lat=case_lat,
        case_lon=case_lon,
        max_radius_meters=radius,
    )

    key: tuple[Any, ...] | None = None
    files: list[bytes | None] = [None, None]
    if before and after:
        # The place of the case can still be corrected, so its distance is part of the key.
        key = (before[0], before[3], after[0], after[3], round(radius), site.distance_meters)
        with _PROOF_ASSESSMENTS_LOCK:
            known = _PROOF_ASSESSMENTS.get(key)
        if known is not None:
            return known
        try:
            files = [
                download_storage_object_server_side(
                    settings=settings, bucket=str(p[1]), object_key=str(p[2])
                )
                for p in (before, after)
            ]
        except Exception as exc:  # advisory only: any storage failure is "no answer"
            logger.warning("Proof assessment photos unavailable: %s", type(exc).__name__)
            key = None  # try again next time

    result = assess_before_after(
        before_bytes=files[0],
        after_bytes=files[1],
        before_sha256=before[3] if before else None,
        after_sha256=after[3] if after else None,
        proximity=proximity,
        site_distance_metres=site.distance_meters,
    )
    view = OfficerProofAssessment(
        assignment_id=assignment_id,
        before_evidence_id=before[0] if before else None,
        after_evidence_id=after[0] if after else None,
        verdict=result.verdict,
        combined_score=result.combined_score,
        one_line_summary=(
            "Photos could not be loaded"
            if before and after and key is None
            else result.one_line_summary
        ),
        risk_flags=list(result.risk_flags),
        exact_sha256_match=result.exact_sha256_match,
        dhash_hamming_distance=result.dhash_hamming_distance,
        dhash_similarity_pct=result.dhash_similarity_pct,
        scene_edge_similarity_pct=result.scene_edge_similarity_pct,
        visual_change_pct=result.visual_change_pct,
        gps_distance_meters=result.gps_distance_meters,
    )
    if key is not None:
        _remember_proof_assessment(key, view)
    return view


def process_contractor_voice_fallback_job(
    settings: Settings,
    *,
    idempotency_key: str,
    planner_store: Any | None = None,
) -> dict[str, Any]:
    """Durable worker entrypoint executing contractor confirmation voice intents OUTSIDE DB locks.

    - Loads complete scoped intent from `app.outbox_events.safe_payload` (crash/restart safe!).
    - Reloads fresh authoritative DB snapshot (`g.version`, `t.epoch`, `wo.version`, `a.assignment_status`,
      `fc.whatsapp_phone`, `a.phone_fallback_last_status`) — zero caller-supplied version trust!
    - Never uses E.164 syntax as verification or infers voice consent from contractor phone.
    - Uses distinct `contractor_confirmation` planner event kind (never citizen `callback_requested`).
    - Never silently invokes legacy Twilio `client.calls.create`.
    """
    from app.features.work_orders.unified_binding import (
        CommunicationCommand,
        evaluate_pre_dispatch_fences,
    )

    with open_backend_service_transaction(settings) as conn:
        ob = conn.execute(
            """
            SELECT safe_payload
            FROM app.outbox_events
            WHERE idempotency_key = %s
              AND event_type = 'contractor.voice_fallback.requested'
            LIMIT 1;
            """,
            (idempotency_key,),
        ).fetchone()
        if ob is None or not isinstance(ob[0], dict):
            return {
                "outcome": "MISSING_DURABLE_OUTBOX_INTENT",
                "called": False,
                "idempotency_key": idempotency_key,
            }
        payload = ob[0]
        aid_raw = str(payload.get("assignment_id") or "")
        gid_raw = str(payload.get("grievance_id") or "")
        if not aid_raw or not gid_raw:
            return {
                "outcome": "INVALID_OUTBOX_INTENT",
                "called": False,
                "idempotency_key": idempotency_key,
            }
        aid = uuid.UUID(aid_raw)
        gid = uuid.UUID(gid_raw)
        expected_case_ver = int(payload.get("case_version") or 0)
        expected_epoch = int(payload.get("workflow_epoch") or 0)
        expected_order_ver = (
            int(payload["order_version"]) if payload.get("order_version") is not None else None
        )
        policy_ver = str(payload.get("policy_version") or "")

        row = conn.execute(
            """
            SELECT g.tracking_ref, g.version,
                   COALESCE((
                       SELECT t.epoch FROM app.v4_workflow_threads t
                       WHERE t.grievance_id = g.id OR t.case_id = g.id::text
                       ORDER BY t.updated_at DESC
                       LIMIT 1
                   ), 1),
                   wo.version,
                   a.assignment_status,
                   a.phone_fallback_last_status,
                   fc.whatsapp_phone,
                   fc.whatsapp_opt_in_status,
                   COALESCE(fc.voice_opt_in_status, 'unknown')
            FROM app.contractor_assignments a
            JOIN app.grievances g ON g.id = a.grievance_id
            JOIN app.field_contacts fc ON fc.id = a.contractor_contact_id
            LEFT JOIN app.work_orders wo ON wo.contractor_assignment_id = a.id
            WHERE a.id = %s AND a.grievance_id = %s
            LIMIT 1;
            """,
            (aid, gid),
        ).fetchone()

    if row is None:
        return {"outcome": "ASSIGNMENT_NOT_FOUND", "called": False, "idempotency_key": idempotency_key}

    case_ref = str(row[0])
    cur_case_ver = int(row[1])
    cur_epoch = int(row[2])
    cur_order_ver = int(row[3]) if row[3] is not None else None
    cur_status = str(row[4] or "")
    prior_status = str(row[5] or "")
    phone = row[6]
    # Explicit voice consent ONLY from canonical `field_contacts.voice_opt_in_status`.
    # Never inferred from WhatsApp opt-in or raw phone presence!
    voice_consent_active = str(row[8] if len(row) > 8 else "unknown").strip().lower() == "opted_in"

    from app.features.contractor_automation.safety_helpers import is_within_ist_calling_hours

    if not is_within_ist_calling_hours():
        return {"outcome": "DEFERRED_OUTSIDE_IST_CALLING_HOURS", "called": False, "idempotency_key": idempotency_key}

    if prior_status == "UNKNOWN_PENDING_RECONCILE":
        return {"outcome": "blocked_unknown_reconcile", "called": False, "idempotency_key": idempotency_key}
    if cur_status != "PENDING_CONFIRMATION":
        return {"outcome": "ASSIGNMENT_NO_LONGER_PENDING", "called": False, "idempotency_key": idempotency_key}
    # Never treat missing or "unresolved" policy version as authorization!
    if not policy_ver.strip() or policy_ver.strip().lower() == "unresolved":
        return {"outcome": "MISSING_POLICY_VERSION", "called": False, "idempotency_key": idempotency_key}

    e164, valid_phone = normalize_e164_phone(phone)
    cmd = CommunicationCommand(
        command_id=idempotency_key,
        case_ref=case_ref,
        grievance_id=gid,
        origin_kind="contractor_assignment",
        channel="voice",
        purpose="followup",
        recipient_scope="contractor",
        recipient_ref=str(aid),
        case_version=expected_case_ver,
        workflow_epoch=expected_epoch,
        policy_version=policy_ver.strip(),
        order_version=expected_order_ver,
        contractor_assignment_id=aid,
        consent_confirmed=voice_consent_active,
        requires_officer_approval=False,
    )
    fence = evaluate_pre_dispatch_fences(
        cmd,
        current_case_version=cur_case_ver,
        current_workflow_epoch=cur_epoch,
        current_policy_version=policy_ver.strip(),
        current_order_version=cur_order_ver,
        recipient_verified=bool(valid_phone and e164 and voice_consent_active),
    )
    if not fence.allowed:
        return {"outcome": fence.reason_code, "detail": fence.detail, "called": False, "idempotency_key": idempotency_key}

    # Strict lab mode & Manager pause gate at the LAST dispatch boundary —
    # queued voice intents defer safely without consuming a paid retry or falsely completing.
    from app.features.operations_intelligence.controls import is_channel_blocked
    from app.features.work_orders.policy_incident_adapter import resolve_server_lab_mock_mode

    if resolve_server_lab_mock_mode(settings):
        return {
            "outcome": "LAB_MOCK_ONLY_BLOCKED",
            "called": False,
            "idempotency_key": idempotency_key,
        }
    voice_blocked, voice_block_reason = is_channel_blocked(settings, "VOICE")
    if voice_blocked:
        return {
            "outcome": voice_block_reason or "CHANNEL_PAUSED",
            "called": False,
            "idempotency_key": idempotency_key,
        }

    planner = planner_store
    try:
        from app.features.voice_bridge.store import _load_planner_module

        planner_mod = _load_planner_module()
        if planner is None and settings.voice_integration_enabled:
            from app.features.voice_bridge.store import create_default_voice_store

            planner = getattr(create_default_voice_store(settings), "planner", None)
    except Exception:
        return {"outcome": "BLOCKED_PLANNER_UNAVAILABLE", "called": False, "idempotency_key": idempotency_key}

    if planner is None:
        return {"outcome": "BLOCKED_PLANNER_UNAVAILABLE", "called": False, "idempotency_key": idempotency_key}

    sig = planner_mod.CaseSignal(
        case_ref=case_ref,
        case_version=cur_case_ver,
        event_kind="contractor_confirmation",
        authorized_phone=e164,
        phone_verified=bool(valid_phone and e164),
        consent_active=voice_consent_active,
        summary=f"Contractor confirmation timeout for assignment {aid} (epoch {cur_epoch})",
    )
    enq = planner.plan_and_enqueue(sig)
    return {
        "outcome": str(enq.get("status") or "suppressed"),
        "intent_id": enq.get("intent_id"),
        "reason_code": enq.get("reason_code"),
        "called": False,
        "idempotency_key": idempotency_key,
    }


def sweep_confirmation_timeouts_and_calls(
    settings: Settings,
    *,
    department_id: uuid.UUID | None = None,
    planner_store: Any | None = None,
) -> SweepTimeoutsResponse:
    """Deadline sweep: persist crash-recoverable job + complete outbox payload in ONE DB tx.

    - Excludes audited confirmation-waived assignments via `app.audit_events` (zero note parsing!).
    - Zero Twilio / network calls inside PostgreSQL row locks.
    - Never relies on an in-memory post-commit list: the registered worker claims
      `contractor_voice_fallback_intent` jobs from `app.workflow_jobs` + `app.outbox_events`.
    - Never counts queued/suppressed/blocked intents as actual sent calls or expired tasks.
    """
    import json

    cooldown = timedelta(minutes=max(1, settings.contractor_call_retry_cooldown_minutes))
    scanned = 0
    calls_attempted = 0
    calls_sent = 0
    calls_unconfigured = 0
    expired = 0
    enqueued_keys: list[str] = []
    from app.features.operations_intelligence.controls import channel_paused

    auto_calling_enabled = bool(
        getattr(settings, "automated_contractor_calling_enabled", False)
    )
    voice_paused = (not auto_calling_enabled) or channel_paused(settings, "VOICE")

    with open_backend_service_transaction(settings) as conn:
        dept_filter = "AND a.department_id = %s" if department_id is not None else ""
        params: tuple[Any, ...] = (department_id,) if department_id is not None else ()
        due_rows = conn.execute(
            f"""
            SELECT a.id, a.grievance_id, g.tracking_ref, a.assigned_by_officer_id,
                   fc.whatsapp_phone, a.phone_fallback_attempts,
                   a.phone_fallback_max_attempts, a.phone_fallback_next_at,
                   g.version,
                   COALESCE((
                       SELECT t.epoch FROM app.v4_workflow_threads t
                       WHERE t.grievance_id = g.id OR t.case_id = g.id::text
                       ORDER BY t.updated_at DESC
                       LIMIT 1
                   ), 1),
                   wo.version,
                   a.phone_fallback_last_status
            FROM app.contractor_assignments a
            JOIN app.grievances g ON g.id = a.grievance_id
            JOIN app.field_contacts fc ON fc.id = a.contractor_contact_id
            LEFT JOIN app.work_orders wo ON wo.contractor_assignment_id = a.id
            WHERE a.assignment_status = 'PENDING_CONFIRMATION'
              AND a.confirmation_deadline <= now()
              AND NOT EXISTS (
                  SELECT 1 FROM app.audit_events ae
                  WHERE ae.target_table IN ('app.work_orders', 'app.contractor_assignments')
                    AND ae.target_id IN (a.id::text, COALESCE(wo.id::text, ''))
                    AND ae.action = 'work_order.confirmation_waived'
              )
              {dept_filter}
            ORDER BY a.confirmation_deadline ASC
            LIMIT 25
            FOR UPDATE OF a SKIP LOCKED;
            """,
            params,
        ).fetchall()

        # Load active policy snapshot version on real DB connections so queued voice intents carry real authority.
        active_policy_ver: str | None = None
        if due_rows and hasattr(conn, "pgconn"):
            try:
                conn.execute("SAVEPOINT sp_g3_active_pol;")
                active_pol_row = conn.execute(
                    "SELECT version_tag FROM app.policy_snapshots WHERE is_active = true ORDER BY activated_at DESC NULLS LAST LIMIT 1;"
                ).fetchone()
                conn.execute("RELEASE SAVEPOINT sp_g3_active_pol;")
                active_policy_ver = str(active_pol_row[0]) if active_pol_row and active_pol_row[0] else None
            except Exception:
                try:
                    conn.execute("ROLLBACK TO SAVEPOINT sp_g3_active_pol;")
                except Exception:
                    pass
                active_policy_ver = None

        now = datetime.now(UTC)
        for row in due_rows:
            aid, gid, ref, officer_uid, phone, attempts, max_att, next_at = row[:8]
            case_ver = int(row[8]) if len(row) > 8 and row[8] is not None else 1
            wf_epoch = int(row[9]) if len(row) > 9 and row[9] is not None else 1
            order_ver = int(row[10]) if len(row) > 10 and row[10] is not None else None
            prior_fallback_status = str(row[11] or "") if len(row) > 11 else ""

            scanned += 1
            att_i = int(attempts or 0)
            max_i = max(1, min(3, int(max_att or 3)))
            aware_next = (
                next_at
                if (next_at is None or next_at.tzinfo is not None)
                else next_at.replace(tzinfo=UTC)
            )
            if prior_fallback_status == "UNKNOWN_PENDING_RECONCILE":
                calls_unconfigured += 1
                continue
            if att_i < max_i and voice_paused:
                # No call and no expiry: the contractor must not lose a call because of a pause.
                continue

            if att_i < max_i and (aware_next is None or aware_next <= now):
                attempt_num = att_i + 1
                job_idem_key = f"voice_fallback:{aid}:attempt:{attempt_num}"
                safe_payload = {
                    "assignment_id": str(aid),
                    "grievance_id": str(gid),
                    "case_ref": str(ref),
                    "case_version": case_ver,
                    "workflow_epoch": wf_epoch,
                    "order_version": order_ver,
                    "policy_version": active_policy_ver,
                    "objective_type": "contractor_confirmation",
                    "attempt_number": attempt_num,
                }
                queued_outcome = DeliveryOutcome(
                    delivery_status="QUEUED",
                    provider_name="voice_planner",
                    error_code="QUEUED_FOR_PLANNER",
                    error_detail="Durable intent persisted in app.outbox_events + app.workflow_jobs.",
                )
                next_retry_at = now + cooldown
                _record_comm_log(
                    conn,
                    assignment_id=aid,
                    grievance_id=gid,
                    audience="CONTRACTOR",
                    channel="PHONE_CALL",
                    event_stage="PHONE_FALLBACK",
                    recipient_masked=mask_phone_for_display(phone),
                    subject="Phone Call Fallback Intent (Durable Outbox)",
                    body_preview="Durable contractor_confirmation job queued outside DB lock.",
                    outcome=queued_outcome,
                    retry_count=attempt_num,
                    idempotency_key=f"phone_fallback:{aid}:attempt:{attempt_num}",
                )
                if hasattr(conn, "pgconn"):
                    conn.execute(
                        """
                        INSERT INTO app.outbox_events (
                            aggregate_type, aggregate_id, event_type,
                            correlation_id, actor_kind, actor_id,
                            safe_payload, idempotency_key, delivery_status
                        ) VALUES (
                            'contractor_assignment', %s, 'contractor.voice_fallback.requested',
                            %s, 'system', 'group3_timeout_sweep',
                            %s::jsonb, %s, 'PENDING'
                        )
                        ON CONFLICT (idempotency_key) DO NOTHING;
                        """,
                        (aid, aid, json.dumps(safe_payload), job_idem_key),
                    )
                    conn.execute(
                        """
                        INSERT INTO app.workflow_jobs (
                            job_type, grievance_id, idempotency_key, status
                        ) VALUES ('contractor_voice_fallback_intent', %s, %s, 'PENDING')
                        ON CONFLICT (idempotency_key) DO NOTHING;
                        """,
                        (gid, job_idem_key),
                    )
                conn.execute(
                    """
                    UPDATE app.contractor_assignments
                    SET phone_fallback_attempts = %s,
                        phone_fallback_next_at = %s,
                        phone_fallback_last_status = %s,
                        updated_at = now()
                    WHERE id = %s;
                    """,
                    (attempt_num, next_retry_at, "QUEUED_FOR_PLANNER", aid),
                )
                enqueued_keys.append(job_idem_key)
                att_i += 1

            # Never expire purely because queued/suppressed intents hit a retry counter.
            if att_i >= max_i and prior_fallback_status not in {"QUEUED_FOR_PLANNER", "UNKNOWN_PENDING_RECONCILE"}:
                expired += 1
                conn.execute(
                    """
                    UPDATE app.contractor_assignments
                    SET assignment_status = 'EXPIRED',
                        confirmation_decision_note =
                            'Confirmation deadline expired after fallback retries.',
                        updated_at = now()
                    WHERE id = %s;
                    """,
                    (aid,),
                )
                emit_operational_notification_in_tx(
                    conn,
                    recipient_user_id=officer_uid,
                    grievance_id=gid,
                    notification_type="SAFE_QUEUE_FALLBACK",
                    template_key="contractor_confirmation_expired",
                    safe_message=(
                        f"Contractor confirmation expired for {ref} after phone fallback attempts. "
                        "Please reassign to another contractor."
                    ),
                    idempotency_key=f"notif:contractor_expired:{aid}",
                )
                conn.execute(
                    """
                    SELECT app.append_system_audit_event(
                        %s::uuid, 'system', 'contractor.confirmation_expired',
                        'app.contractor_assignments', %s::text,
                        'GROUP3_AUTOMATION_V1', 'SUCCEEDED', '{}'::jsonb
                    );
                    """,
                    (gid, str(aid)),
                )
                if hasattr(conn, "pgconn"):
                    from app.features.work_orders.service import publish_work_order_domain_event

                    a_meta = conn.execute(
                        """
                        SELECT department_id, contractor_contact_id
                        FROM app.contractor_assignments
                        WHERE id = %s;
                        """,
                        (aid,),
                    ).fetchone()
                    if a_meta:
                        publish_work_order_domain_event(
                            conn,
                            event_type="contractor.assignment.timeout",
                            assignment_id=aid,
                            grievance_id=gid,
                            department_id=a_meta[0],
                            contractor_contact_id=a_meta[1],
                            correlation_id=str(aid),
                            idempotency_key=f"timeout:assign:{aid}",
                            contractor_response="TIMEOUT",
                            payload={"tracking_ref": str(ref)},
                        )

    # All queued intents remain honestly counted as unconfigured/queued until the worker runs.
    calls_unconfigured += len(enqueued_keys)
    _ = planner_store  # Worker claims durable job from app.workflow_jobs; no in-memory handoff!

    return SweepTimeoutsResponse(
        scanned_count=scanned,
        calls_attempted=calls_attempted,
        calls_sent=calls_sent,
        calls_unconfigured=calls_unconfigured,
        expired_count=expired,
    )


def parse_contractor_decision(body_text: str | None) -> str | None:
    """Read ACCEPT / REJECT / START_WORK; unclear replies return None and are left to the officer."""
    text = (body_text or "").upper().replace("\u2019", "'")
    words = re.findall(r"[A-Z']+", text)
    found = set(words)
    accepts = bool(found & {"ACCEPT", "ACCEPTED", "YES", "CONFIRM", "OK"})
    # "NO" only counts alone, so that "no problem" is not a rejection.
    rejects = bool(found & {"REJECT", "REJECTED", "DECLINE", "CANNOT"}) or words == ["NO"]
    negated = bool(found & {"NOT", "NO", "NEVER", "DON'T", "DONT", "CAN'T", "CANT", "WON'T", "WONT"})
    if "?" in text or (accepts and (rejects or negated)):
        return None
    if accepts:
        return "ACCEPT"
    if rejects:
        not_rejecting = re.search(r"\b(NOT|NEVER|DON'?T|WON'?T) +(REJECT|DECLINE)", text)
        return None if not_rejecting else "REJECT"
    return "START_WORK" if "START" in found and not negated else None


def record_whatsapp_reply_in_tx(
    conn: Connection[Any],
    *,
    settings: Settings,
    assignment_id: uuid.UUID,
    from_e164: str,
    body_text: str,
    message_sid: str,
    provider_name: str,
) -> dict[str, Any]:
    """Log a verified contractor reply and apply its decision if the assignment still allows it."""
    row = conn.execute(
        """
        SELECT a.grievance_id, a.assignment_status, g.status
        FROM app.contractor_assignments a
        JOIN app.grievances g ON g.id = a.grievance_id
        WHERE a.id = %s
        FOR UPDATE OF a;
        """,
        (assignment_id,),
    ).fetchone()
    if row is None:
        return {"processed": False, "reason": "no_matching_active_assignment"}
    grievance_id, assignment_status, grievance_status = row

    _record_comm_log(
        conn,
        assignment_id=assignment_id,
        grievance_id=grievance_id,
        audience="CONTRACTOR",
        channel="WHATSAPP",
        event_stage="CONTRACTOR_REPLY",
        recipient_masked=mask_phone_for_display(from_e164),
        subject=None,
        body_preview=(body_text or "")[:500],
        outcome=DeliveryOutcome(
            delivery_status="RECEIVED",
            provider_name=provider_name,
            provider_message_sid=message_sid,
        ),
        idempotency_key=f"wa_inbound:{message_sid}",
    )
    decision = parse_contractor_decision(body_text)
    required = "ACCEPTED" if decision == "START_WORK" else "PENDING_CONFIRMATION"
    # A repeated or late reply is logged, but changes nothing.
    if assignment_status != required or grievance_status in {"RESOLVED", "CLOSED"}:
        decision = None
    if decision:
        _apply_contractor_decision_in_tx(
            conn,
            settings=settings,
            assignment_id=assignment_id,
            decision=decision,
            note=f"WhatsApp reply: {(body_text or '')[:200]}",
            actor_user_id=None,
            actor_kind="system",
            source_channel="whatsapp_inbound",
        )
    return {"processed": True, "assignment_id": str(assignment_id), "decision": decision}


def handle_inbound_whatsapp_reply(
    *,
    from_address: str,
    body_text: str,
    message_sid: str,
    settings: Settings,
) -> dict[str, Any]:
    """Correlate verified inbound WhatsApp reply to contractor assignment & update lifecycle."""
    from_e164, valid = normalize_e164_phone(from_address)
    if not from_e164 or not valid:
        return {"processed": False, "reason": "invalid_sender"}

    with open_backend_service_transaction(settings) as conn:
        match = conn.execute(
            """
            SELECT a.id
            FROM app.contractor_assignments a
            JOIN app.field_contacts fc ON fc.id = a.contractor_contact_id
            WHERE a.assignment_status IN ('PENDING_CONFIRMATION', 'ACCEPTED')
              AND regexp_replace(COALESCE(fc.whatsapp_phone, ''), '[^0-9+]', '', 'g') LIKE %s
            ORDER BY a.created_at DESC
            LIMIT 1;
            """,
            (f"%{from_e164[-10:]}",),
        ).fetchone()
        if match is None:
            return {"processed": False, "reason": "no_matching_active_assignment"}
        matched_aid = match[0]
        res = record_whatsapp_reply_in_tx(
            conn,
            settings=settings,
            assignment_id=matched_aid,
            from_e164=from_e164,
            body_text=body_text,
            message_sid=message_sid,
            provider_name="twilio_whatsapp",
        )
    if res.get("decision") == "ACCEPT":
        from app.features.communications.live_local_dispatch import (
            schedule_worker_accepted_confirmation,
        )

        schedule_worker_accepted_confirmation(settings, assignment_id=matched_aid)
    return res


def notify_citizen_grievance_forwarded_best_effort(
    *,
    grievance_id: uuid.UUID,
    tracking_ref: str,
    department_name: str,
    settings: Settings,
) -> bool:
    """Non-fatal milestone update when an officer forwards/routes a grievance to a department."""
    if not settings.database_url:
        return False
    try:
        with open_backend_service_transaction(settings) as conn:
            row = conn.execute(
                "SELECT citizen_user_id FROM app.grievances WHERE id = %s;",
                (grievance_id,),
            ).fetchone()
            if row is None or row[0] is None:
                return False
            citizen_user_id = row[0]
            dispatcher = MultiChannelDispatcher(settings)
            msg = (
                f"LokSuno Grievance Update [{tracking_ref}]: "
                f"Your grievance has been received and forwarded to {department_name} "
                "for review and field scheduling."
            )
            _dispatch_citizen_stage_notifications(
                conn=conn,
                settings=settings,
                dispatcher=dispatcher,
                assignment_id=None,
                grievance_id=grievance_id,
                tracking_ref=tracking_ref,
                citizen_user_id=citizen_user_id,
                event_stage="CITIZEN_FORWARDED",
                subject=f"[{tracking_ref}] Grievance Forwarded to {department_name}",
                body_text=msg,
            )
        return True
    except Exception:
        return False


# === Citizen Completion Receipt, Explicit YES/NO Confirmation & Separate Rating ===


def _receipt_signing_secret(settings: Settings) -> str:
    raw = (
        getattr(settings, "voice_webhook_secret", None)
        or getattr(settings, "meta_whatsapp_app_secret", None)
        or getattr(settings, "supabase_secret_key", None)
        or ""
    ).strip()
    if len(raw) < 16:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Receipt signing secret is not configured on the server.",
        )
    return raw


def _verify_contractor_assignment_token(
    settings: Settings,
    *,
    stored_hash: str,
    assignment_id: uuid.UUID,
    candidate_token: str,
) -> bool:
    """Verify legacy SHA-256 confirmation token OR HMAC-signed contractor portal token."""
    from app.features.contractor_automation.safety_helpers import (
        sanitize_action_token,
        verify_signed_action_token,
    )

    raw = sanitize_action_token(candidate_token)
    if not raw:
        logger.info(
            "contractor_token_rejected assignment=%s reason=EMPTY_TOKEN",
            assignment_id,
        )
        return False
    if secrets.compare_digest(str(stored_hash), _hash_token(raw)):
        return True
    try:
        ok, err_code = verify_signed_action_token(
            secret=_receipt_signing_secret(settings),
            token=raw,
            expected_purpose="contractor_portal",
            expected_target_id=str(assignment_id),
        )
        if not ok:
            logger.warning(
                "contractor_token_rejected assignment=%s reason=%s token_len=%d",
                assignment_id,
                err_code,
                len(raw),
            )
        return bool(ok)
    except HTTPException:
        raise
    except Exception:
        logger.warning(
            "contractor_token_rejected assignment=%s reason=VERIFY_EXCEPTION",
            assignment_id,
            exc_info=True,
        )
        return False


def issue_contractor_portal_link(
    settings: Settings,
    *,
    assignment_id: uuid.UUID | str,
    epoch: int = 1,
    ttl_seconds: int = 86_400 * 7,
) -> str | None:
    """Issue a signed contractor portal URL (`/contractor/respond?assignment=...&token=...`).

    Never emits localhost/127.0.0.1 links in production or staging environments.
    """
    base = (
        getattr(settings, "frontend_base_url", None)
        or getattr(settings, "contractor_portal_base_url", None)
        or getattr(settings, "public_app_base_url", None)
        or "http://127.0.0.1:5173"
    ).strip().rstrip("/")
    env_name = (getattr(settings, "app_env", None) or "").strip().lower()
    if env_name in {"production", "staging"} and any(
        h in base.lower() for h in ("127.0.0.1", "localhost", "0.0.0.0")
    ):
        return None
    from app.features.contractor_automation.safety_helpers import build_signed_action_token

    aid_str = str(assignment_id).strip()
    tok = build_signed_action_token(
        secret=_receipt_signing_secret(settings),
        purpose="contractor_portal",
        target_id=aid_str,
        epoch=epoch,
        ttl_seconds=ttl_seconds,
    )
    return f"{base}/contractor/respond?assignment={aid_str}&token={tok}"


def issue_citizen_track_link(
    settings: Settings,
    *,
    tracking_ref: str,
    epoch: int = 1,
    ttl_seconds: int = 86_400 * 30,
) -> str | None:
    """Issue a signed citizen status-tracking URL (`/track?ref=...&token=...`).

    Never emits localhost/127.0.0.1 links in production or staging environments.
    """
    base = (
        getattr(settings, "frontend_base_url", None)
        or getattr(settings, "public_app_base_url", None)
        or getattr(settings, "contractor_portal_base_url", None)
        or "http://127.0.0.1:5173"
    ).strip().rstrip("/")
    env_name = (getattr(settings, "app_env", None) or "").strip().lower()
    if env_name in {"production", "staging"} and any(
        h in base.lower() for h in ("127.0.0.1", "localhost", "0.0.0.0")
    ):
        return None
    from app.features.contractor_automation.safety_helpers import build_signed_action_token

    ref_clean = str(tracking_ref or "").strip().upper()
    if not ref_clean:
        return None
    tok = build_signed_action_token(
        secret=_receipt_signing_secret(settings),
        purpose="citizen_track",
        target_id=ref_clean,
        epoch=epoch,
        ttl_seconds=ttl_seconds,
    )
    return f"{base}/track?ref={ref_clean}&token={tok}"


def get_citizen_track_status(
    *,
    tracking_ref: str,
    token: str,
    settings: Settings,
) -> dict[str, Any]:
    """Read privacy-safe live grievance status & timeline via signed `citizen_track` token."""
    from app.features.contractor_automation.safety_helpers import verify_signed_action_token
    from app.schemas.citizen import CANONICAL_STATUS_LABELS

    ref = (tracking_ref or "").strip().upper()
    if not token or not token.strip():
        raise HTTPException(status_code=401, detail="Signed tracking token required.")
    ok, err = verify_signed_action_token(
        secret=_receipt_signing_secret(settings),
        token=token.strip(),
        expected_purpose="citizen_track",
        expected_target_id=ref,
    )
    if not ok:
        raise HTTPException(status_code=403, detail=f"Invalid tracking link ({err}).")

    with open_backend_service_transaction(settings) as conn:
        row = conn.execute(
            """
            SELECT g.id, g.tracking_ref, g.title, g.public_summary, g.status::text,
                   g.broad_taluka, g.created_at, g.updated_at, g.sla_due_at, g.resolved_at,
                   d.department_name,
                   COALESCE(g.is_sensitive, false) OR COALESCE(c.sensitive, false) AS is_sens,
                   COALESCE(g.identity_hiding, false) OR COALESCE(c.identity_hiding, false) AS id_hide
            FROM app.grievances g
            LEFT JOIN app.departments d ON d.id = g.department_id
            LEFT JOIN app.category_master c ON c.category_id = g.category_id
            WHERE upper(g.tracking_ref) = %s
            LIMIT 1;
            """,
            (ref,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Grievance not found.")
        gid = row[0]
        protected = bool(row[11] or row[12])
        cur_status = str(row[4] or "SUBMITTED").upper()
        hist_rows = conn.execute(
            """
            SELECT to_status::text, safe_note, created_at
            FROM app.grievance_status_history
            WHERE grievance_id = %s
            ORDER BY created_at ASC
            LIMIT 40;
            """,
            (gid,),
        ).fetchall()

    timeline = [
        {
            "status": str(h[0] or "").upper(),
            "status_label": CANONICAL_STATUS_LABELS.get(str(h[0] or "").upper(), str(h[0] or "")),
            "note": (
                "Status updated. Sign in to LokSuno for protected case details."
                if protected
                else str(h[1] or "")[:240]
            ),
            "changed_at": h[2].isoformat() if h[2] else None,
        }
        for h in hist_rows
    ]
    return {
        "public_reference": str(row[1]),
        "title": f"Grievance {row[1]}" if protected else str(row[2] or f"Grievance {row[1]}"),
        "public_summary": (
            "Protected grievance update. Sign in to LokSuno for full details."
            if protected
            else str(row[3] or "")[:400]
        ),
        "department_name": str(row[10] or "Concerned Department"),
        "broad_taluka": None if protected else (str(row[5]) if row[5] else None),
        "canonical_status": cur_status,
        "status_label": CANONICAL_STATUS_LABELS.get(cur_status, cur_status),
        "created_at": row[6].isoformat() if row[6] else None,
        "updated_at": row[7].isoformat() if row[7] else None,
        "sla_due_at": row[8].isoformat() if row[8] else None,
        "resolved_at": row[9].isoformat() if row[9] else None,
        "protected": protected,
        "receipt_available": cur_status in {"RESOLVED", "CLOSED"},
        "timeline": timeline,
    }


def issue_citizen_receipt_link(
    settings: Settings,
    *,
    tracking_ref: str,
    epoch: int = 1,
    ttl_seconds: int = 86_400 * 7,
) -> str | None:
    """Issue a signed citizen completion receipt URL scoped to case ref & epoch."""
    base = (
        getattr(settings, "frontend_base_url", None)
        or getattr(settings, "public_app_base_url", None)
        or getattr(settings, "contractor_portal_base_url", None)
        or "http://127.0.0.1:5173"
    ).strip().rstrip("/")
    env_name = (getattr(settings, "app_env", None) or "").strip().lower()
    if env_name in {"production", "staging"} and any(
        h in base.lower() for h in ("127.0.0.1", "localhost", "0.0.0.0")
    ):
        return None
    from app.features.contractor_automation.safety_helpers import build_signed_action_token

    tok = build_signed_action_token(
        secret=_receipt_signing_secret(settings),
        purpose="citizen_receipt",
        target_id=str(tracking_ref).strip().upper(),
        epoch=epoch,
        ttl_seconds=ttl_seconds,
    )
    return f"{base}/receipt?ref={tracking_ref}&token={tok}"


def get_citizen_completion_receipt(
    *,
    tracking_ref: str,
    settings: Settings,
    token: str | None = None,
    actor: AuthenticatedCitizen | None = None,
) -> dict[str, Any]:
    """Read privacy-safe completion receipt (signed token OR authenticated citizen owner)."""
    from app.features.contractor_automation.safety_helpers import verify_signed_action_token

    ref = (tracking_ref or "").strip().upper()
    if actor is None:
        if not token:
            raise HTTPException(status_code=401, detail="Signed receipt token or sign-in required.")
        ok, err = verify_signed_action_token(
            secret=_receipt_signing_secret(settings),
            token=token,
            expected_purpose="citizen_receipt",
            expected_target_id=ref,
        )
        if not ok:
            raise HTTPException(status_code=403, detail=f"Invalid receipt link ({err}).")

    with open_backend_service_transaction(settings) as conn:
        row = conn.execute(
            """
            SELECT g.id::text, g.tracking_ref, g.citizen_user_id::text, g.title,
                   g.status::text, g.broad_locality, g.broad_taluka,
                   g.sla_due_at, g.resolved_at, g.updated_at,
                   d.department_name, c.category_name,
                   COALESCE(g.is_sensitive, false) OR COALESCE(c.sensitive, false) AS is_sens,
                   COALESCE(g.identity_hiding, false) OR COALESCE(c.identity_hiding, false) AS id_hide,
                   COALESCE(c.auto_resolution_allowed, false) AS auto_res
            FROM app.grievances g
            LEFT JOIN app.departments d ON d.id = g.department_id
            LEFT JOIN app.category_master c ON c.category_id = g.category_id
            WHERE upper(g.tracking_ref) = %s
            LIMIT 1;
            """,
            (ref,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Grievance receipt not found.")
        if actor is not None and str(row[2]) != str(actor.user_id):
            raise HTTPException(status_code=403, detail="Not authorized to view this receipt.")

        gid = row[0]
        protected = bool(row[12] or row[13])
        ev = conn.execute(
            """
            SELECT id::text, storage_bucket, storage_object_key, original_filename,
                   gps_latitude, gps_longitude, gps_source, verification_status,
                   review_reason, submitted_at, reviewed_at
            FROM app.contractor_completion_evidence
            WHERE grievance_id = %s::uuid
              AND verification_status = 'APPROVED'
              AND upper(COALESCE(completion_notes, '')) NOT LIKE '[BEFORE]%%'
            ORDER BY reviewed_at DESC NULLS LAST, submitted_at DESC
            LIMIT 1;
            """,
            (gid,),
        ).fetchone()

    after_image_url: str | None = None
    evidence_summary: dict[str, Any] | None = None
    if ev is not None:
        if not protected and ev[1] and ev[2]:
            try:
                after_image_url = create_signed_url_server_side(
                    settings=settings,
                    bucket=str(ev[1]),
                    object_key=str(ev[2]),
                    expires_in_seconds=int(settings.evidence_signed_url_ttl_seconds),
                )
            except Exception:
                after_image_url = None
        evidence_summary = {
            "evidence_id": str(ev[0]),
            "filename": "Protected evidence" if protected else str(ev[3] or "completion_photo"),
            "gps_source": str(ev[6] or "unavailable"),
            "gps_available": ev[4] is not None and ev[5] is not None,
            "verification_status": str(ev[7]),
            "review_reason": ev[8],
            "submitted_at": ev[9].isoformat() if ev[9] else None,
            "reviewed_at": ev[10].isoformat() if ev[10] else None,
            "after_image_url": after_image_url,
            "image_redacted_for_privacy": protected,
        }

    loc_parts = [p.strip() for p in (row[5], row[6]) if p and str(p).strip()]
    return {
        "tracking_ref": str(row[1]),
        "title": "Protected grievance (details restricted)" if protected else str(row[3] or ""),
        "status": str(row[4]),
        "department_name": str(row[10] or ""),
        "category_name": str(row[11] or ""),
        "area": "Restricted (sensitive case)" if protected else (", ".join(dict.fromkeys(loc_parts)) or "Not specified"),
        "sla_due_at": row[7].isoformat() if row[7] else None,
        "resolved_at": row[8].isoformat() if row[8] else None,
        "updated_at": row[9].isoformat() if row[9] else None,
        "protected": protected,
        "requires_officer_final": protected or not bool(row[14]),
        "evidence": evidence_summary,
    }


def submit_citizen_completion_feedback(
    *,
    tracking_ref: str,
    is_resolved: str,
    rating: int | None,
    comment: str | None,
    settings: Settings,
    token: str | None = None,
    actor: AuthenticatedCitizen | None = None,
) -> dict[str, Any]:
    """Record explicit YES/NO resolution confirmation SEPARATELY from optional 1–5 star rating."""
    import json

    from app.features.contractor_automation.safety_helpers import (
        evaluate_citizen_receipt_submission,
        verify_signed_action_token,
    )
    from app.features.v4_investigation.policy_decision import compute_post_trigger_escalation

    ref = (tracking_ref or "").strip().upper()
    if actor is None:
        if not token:
            raise HTTPException(status_code=401, detail="Signed receipt token or sign-in required.")
        ok, err = verify_signed_action_token(
            secret=_receipt_signing_secret(settings),
            token=token,
            expected_purpose="citizen_receipt",
            expected_target_id=ref,
        )
        if not ok:
            raise HTTPException(status_code=403, detail=f"Invalid receipt link ({err}).")

    clean_ans = (is_resolved or "none").strip().lower()
    if clean_ans not in {"yes", "no", "unsure", "none"}:
        raise HTTPException(status_code=422, detail="is_resolved must be yes, no, unsure, or none.")
    if rating is not None and not (1 <= int(rating) <= 5):
        raise HTTPException(status_code=422, detail="rating must be between 1 and 5.")

    with open_backend_service_transaction(settings) as conn:
        row = conn.execute(
            """
            SELECT g.id::text, g.citizen_user_id::text, g.status::text,
                   COALESCE(g.is_sensitive, false) OR COALESCE(c.sensitive, false)
                       OR COALESCE(g.identity_hiding, false) OR COALESCE(c.identity_hiding, false) AS protected,
                   COALESCE(c.auto_resolution_allowed, false) AS auto_res,
                   c.escalation_supervisor_hours, c.escalation_senior_hours
            FROM app.grievances g
            LEFT JOIN app.category_master c ON c.category_id = g.category_id
            WHERE upper(g.tracking_ref) = %s
            LIMIT 1;
            """,
            (ref,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Grievance not found.")
        if actor is not None and str(row[1]) != str(actor.user_id):
            raise HTTPException(status_code=403, detail="Not authorized to submit feedback for this case.")

        gid, _, cur_status, protected, auto_res, sup_h, sen_h = row
        decision = evaluate_citizen_receipt_submission(
            is_resolved=clean_ans,  # type: ignore[arg-type]
            rating=int(rating) if rating is not None else None,
            requires_officer_final=(bool(protected) or not bool(auto_res)),
            sensitive_or_protected=bool(protected),
        )
        esc_info: dict[str, Any] | None = None
        if decision.trigger_escalation:
            esc = compute_post_trigger_escalation(
                triggered_at=datetime.now(UTC),
                current_level=0,
                supervisor_hours=int(sup_h) if sup_h else None,
                senior_hours=int(sen_h) if sen_h else None,
            )
            esc_info = {
                "level": esc.level,
                "hours_allowed": esc.hours_allowed,
                "escalated_due_at": esc.escalated_due_at.isoformat(),
                "preserve_original_sla": True,
            }

        conn.execute(
            """
            SELECT event_id, was_inserted
            FROM app.append_system_audit_event(
                %s::uuid, 'citizen'::text, 'CITIZEN_RECEIPT_FEEDBACK'::text,
                'app.grievances'::text, %s::text, 'receipt-v1'::text,
                'SUCCEEDED'::text, %s::jsonb
            )
            """,
            (
                gid,
                gid,
                json.dumps({
                    "tracking_ref": ref,
                    "is_resolved": clean_ans,
                    "rating": decision.rating,
                    "next_action": decision.next_action,
                    "reason_code": decision.reason_code,
                    "comment_preview": (comment or "").strip()[:240],
                    "escalation": esc_info,
                    "status_at_feedback": cur_status,
                }),
            ),
        )

    return {
        "tracking_ref": ref,
        "resolution_confirmed": decision.resolution_confirmed,
        "rating": decision.rating,
        "can_close_case": decision.can_close_case,
        "trigger_escalation": decision.trigger_escalation,
        "next_action": decision.next_action,
        "reason_code": decision.reason_code,
        "escalation": esc_info,
    }
