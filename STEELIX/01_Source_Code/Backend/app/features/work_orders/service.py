"""Group 4 Service: Work Orders, Contractor Directory, Suitability & Performance."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import secrets
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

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
from app.features.contractor_automation.transports import normalize_e164_phone
from app.features.officer_dashboard.service import (
    _lookup_grievance_filter,
    pick_primary_role,
    resolve_staff_scopes,
)
from app.features.work_orders.schemas import (
    AssignWorkOrderContractorRequest,
    ContractorAssignmentHistoryItem,
    ContractorAvailabilityStatus,
    ContractorDetailResponse,
    ContractorDirectoryRecord,
    ContractorDirectoryResponse,
    ContractorDiscoveryCandidate,
    ContractorDiscoveryFactor,
    ContractorDiscoveryResponse,
    ContractorPerformanceItem,
    ContractorPerformanceResponse,
    ContractorSuitabilityItem,
    ContractorVerificationStatus,
    CreateContractorRequest,
    CreateWorkOrderRequest,
    DirectoryCategoryOption,
    DirectoryDepartmentOption,
    DirectoryJurisdictionOption,
    EligibleGrievanceForWorkOrder,
    ReassignWorkOrderRequest,
    RecordContractorAcknowledgementRequest,
    ToggleContractorStatusRequest,
    TransitionWorkOrderStatusRequest,
    UpdateContractorRequest,
    V4ActiveWorkOrderSummary,
    WorkOrderDomainEventItem,
    WorkOrderDomainEventType,
    WorkOrderEventsResponse,
    WorkOrderHistoryItem,
    WorkOrderItem,
    WorkOrderStatus,
    WorkOrderSummaryKPIs,
    WorkOrderWorkspaceResponse,
)

logger = logging.getLogger("loksuno.group4.work_orders")

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

_OFFICER_APPROVED_GRIEVANCE_STATUSES = {"ASSIGNED", "IN_PROGRESS", "REOPENED"}
_TERMINAL_WORK_ORDER_STATUSES: set[WorkOrderStatus] = {
    "COMPLETED",
    "CANCELLED",
    "REASSIGNED",
}

WORK_ORDER_ALLOWED_TRANSITIONS: dict[WorkOrderStatus, set[WorkOrderStatus]] = {
    "DRAFT": {"READY_FOR_ASSIGNMENT", "ASSIGNED", "AWAITING_CONFIRMATION", "CANCELLED"},
    "READY_FOR_ASSIGNMENT": {"ASSIGNED", "AWAITING_CONFIRMATION", "CANCELLED", "OVERDUE"},
    "ASSIGNED": {
        "AWAITING_CONFIRMATION",
        "ACCEPTED",
        "REJECTED",
        "IN_PROGRESS",
        "ON_HOLD",
        "OVERDUE",
        "CANCELLED",
        "REASSIGNED",
    },
    "AWAITING_CONFIRMATION": {
        "ACCEPTED",
        "REJECTED",
        "OVERDUE",
        "CANCELLED",
        "REASSIGNED",
    },
    "ACCEPTED": {
        "IN_PROGRESS",
        "ON_HOLD",
        "COMPLETION_SUBMITTED",
        "OVERDUE",
        "CANCELLED",
        "REASSIGNED",
    },
    "REJECTED": {"REASSIGNED", "READY_FOR_ASSIGNMENT", "CANCELLED"},
    "IN_PROGRESS": {
        "ON_HOLD",
        "COMPLETION_SUBMITTED",
        "COMPLETED",
        "OVERDUE",
        "CANCELLED",
        "REASSIGNED",
    },
    "ON_HOLD": {
        "IN_PROGRESS",
        "READY_FOR_ASSIGNMENT",
        "OVERDUE",
        "CANCELLED",
        "REASSIGNED",
    },
    "COMPLETION_SUBMITTED": {"COMPLETED", "IN_PROGRESS", "OVERDUE", "CANCELLED"},
    "OVERDUE": {
        "IN_PROGRESS",
        "ON_HOLD",
        "COMPLETION_SUBMITTED",
        "COMPLETED",
        "REASSIGNED",
        "CANCELLED",
    },
    "COMPLETED": set(),
    "CANCELLED": set(),
    "REASSIGNED": set(),
}


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in kilometers between two WGS84 points."""
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2.0 * r * math.asin(min(1.0, math.sqrt(a))), 3)


def _resolve_grievance_location_in_tx(
    conn: Connection[Any],
    grievance_id: uuid.UUID,
) -> tuple[float | None, float | None, str | None, float | None]:
    """Read verified grievance coordinates from app.grievance_locations when available."""
    if not hasattr(conn, "pgconn"):
        return None, None, None, None
    try:
        conn.execute("SAVEPOINT g4_gloc_sp;")
        row = conn.execute(
            """
            SELECT
                extensions.ST_Y(gl.exact_point::extensions.geometry),
                extensions.ST_X(gl.exact_point::extensions.geometry),
                gl.location_source,
                gl.accuracy_metres
            FROM app.grievance_locations gl
            WHERE gl.grievance_id = %s
              AND gl.exact_point IS NOT NULL
            LIMIT 1;
            """,
            (grievance_id,),
        ).fetchone()
        conn.execute("RELEASE SAVEPOINT g4_gloc_sp;")
        if row and row[0] is not None and row[1] is not None:
            return (
                float(row[0]),
                float(row[1]),
                str(row[2]) if row[2] else None,
                float(row[3]) if row[3] is not None else None,
            )
    except Exception:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT g4_gloc_sp;")
        except Exception:
            pass
    return None, None, None, None


def publish_work_order_domain_event(
    conn: Connection[Any],
    *,
    event_type: WorkOrderDomainEventType,
    grievance_id: uuid.UUID,
    department_id: uuid.UUID,
    work_order_id: uuid.UUID | None = None,
    work_order_number: str | None = None,
    assignment_id: uuid.UUID | None = None,
    contractor_contact_id: uuid.UUID | None = None,
    correlation_id: str | None = None,
    idempotency_key: str | None = None,
    delivery_status: str | None = None,
    contractor_response: str | None = None,
    payload: dict[str, Any] | None = None,
    force_in_mock: bool = False,
) -> None:
    """Publish a Group 4 domain event idempotently without conflating delivery with acceptance."""
    if not force_in_mock and not hasattr(conn, "pgconn"):
        return
    corr = (correlation_id or "").strip() or str(work_order_id or assignment_id or grievance_id)
    idem = (idempotency_key or "").strip()[:160] or None
    payload_json = json.dumps(payload or {}, default=str)
    try:
        conn.execute("SAVEPOINT g4_wo_domain_evt_sp;")
        conn.execute(
            """
            INSERT INTO app.work_order_domain_events (
                event_type, work_order_id, work_order_number, assignment_id,
                grievance_id, department_id, contractor_contact_id,
                correlation_id, idempotency_key, delivery_status,
                contractor_response, payload
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
            ON CONFLICT (idempotency_key) DO NOTHING;
            """,
            (
                event_type,
                work_order_id,
                work_order_number,
                assignment_id,
                grievance_id,
                department_id,
                contractor_contact_id,
                corr,
                idem,
                delivery_status,
                contractor_response,
                payload_json,
            ),
        )
        conn.execute("RELEASE SAVEPOINT g4_wo_domain_evt_sp;")
    except Exception:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT g4_wo_domain_evt_sp;")
        except Exception:
            pass


def _generate_work_order_number() -> str:
    yr = datetime.now(UTC).year
    suffix = secrets.token_hex(3).upper()
    return f"WO-{yr}-{suffix}"


def _authorize_department(
    conn: Connection[Any],
    user_id: uuid.UUID,
    department_id: uuid.UUID,
    jurisdiction_id: uuid.UUID | None = None,
) -> str:
    scopes = resolve_staff_scopes(conn, user_id)
    matching = [
        s
        for s in scopes
        if s.department_id == department_id
        and (
            jurisdiction_id is None
            or s.jurisdiction_id is None
            or s.jurisdiction_id == jurisdiction_id
            or s.role == "admin"
        )
    ]
    if not matching:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized for this department or jurisdiction.",
        )
    return pick_primary_role(matching)


def _clean_tags(raw: list[str] | None) -> list[str]:
    if not raw:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for item in raw:
        cleaned = item.strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            out.append(cleaned[:80])
    return out


def _append_work_order_history(
    conn: Connection[Any],
    *,
    work_order_id: uuid.UUID,
    grievance_id: uuid.UUID,
    event_type: str,
    from_status: str | None = None,
    to_status: str | None = None,
    previous_contractor_id: uuid.UUID | None = None,
    new_contractor_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    actor_role: str = "officer",
    reason: str = "",
    metadata_json: str = "{}",
) -> None:
    conn.execute(
        """
        INSERT INTO app.work_order_history (
            work_order_id, grievance_id, event_type, from_status, to_status,
            previous_contractor_id, new_contractor_id, actor_user_id, actor_role,
            reason, metadata_json
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb);
        """,
        (
            work_order_id,
            grievance_id,
            event_type,
            from_status,
            to_status,
            previous_contractor_id,
            new_contractor_id,
            actor_user_id,
            actor_role,
            reason[:600],
            metadata_json,
        ),
    )


def _validate_and_load_eligible_contractor(
    conn: Connection[Any],
    *,
    contractor_contact_id: uuid.UUID,
    department_id: uuid.UUID,
    visit_date: date | None = None,
    window_start: time | None = None,
    window_end: time | None = None,
) -> tuple[uuid.UUID, str, str | None, str | None]:
    """Enforce active, department-scoped, available, within-capacity, conflict-free contractor."""
    c_row = conn.execute(
        """
        SELECT id, department_id, full_name, email, whatsapp_phone, is_active,
               availability_status, max_concurrent_work_orders,
               COALESCE(verification_status, 'VERIFIED'),
               base_latitude, base_longitude, service_radius_km
        FROM app.field_contacts
        WHERE id = %s;
        """,
        (contractor_contact_id,),
    ).fetchone()
    if c_row is None:
        raise HTTPException(status_code=404, detail="Selected contractor was not found.")
    (
        c_id,
        c_dept_id,
        c_name,
        c_email,
        c_phone,
        c_active,
        c_avail,
        c_max_conc,
    ) = c_row[:8]
    c_ver = str(c_row[8]) if len(c_row) > 8 and c_row[8] else "VERIFIED"
    if c_dept_id != department_id:
        raise HTTPException(
            status_code=422,
            detail="Contractor belongs to a different department and is ineligible for this order.",
        )
    if not bool(c_active):
        raise HTTPException(
            status_code=409,
            detail=f"Contractor '{c_name}' is inactive and cannot be assigned work orders.",
        )
    if c_ver != "VERIFIED":
        raise HTTPException(
            status_code=409,
            detail=(
                f"Contractor '{c_name}' has verification status {c_ver} "
                "and must be VERIFIED before assignment."
            ),
        )
    if str(c_avail) in {"ON_LEAVE", "UNAVAILABLE"}:
        raise HTTPException(
            status_code=409,
            detail=f"Contractor '{c_name}' is currently {c_avail} and unavailable for assignment.",
        )

    active_load_row = conn.execute(
        """
        SELECT COUNT(*)
        FROM app.work_orders
        WHERE contractor_contact_id = %s
          AND status NOT IN ('COMPLETED', 'CANCELLED', 'REASSIGNED');
        """,
        (c_id,),
    ).fetchone()
    active_cnt = int(active_load_row[0]) if active_load_row else 0
    if active_cnt >= int(c_max_conc or 5):
        raise HTTPException(
            status_code=409,
            detail=(
                f"Contractor '{c_name}' is at capacity ({active_cnt}/{c_max_conc} "
                "active work orders)."
            ),
        )

    if visit_date is not None and window_start is not None and window_end is not None:
        conflict_row = conn.execute(
            """
            SELECT id, time_window_start, time_window_end
            FROM app.field_visit_schedules
            WHERE contractor_contact_id = %s
              AND scheduled_date = %s
              AND schedule_status IN ('SCHEDULED', 'RESCHEDULED')
              AND time_window_start < %s
              AND time_window_end > %s
            LIMIT 1;
            """,
            (c_id, visit_date, window_end, window_start),
        ).fetchone()
        if conflict_row is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Schedule conflict for '{c_name}' on {visit_date.isoformat()} "
                    f"between {conflict_row[1]} and {conflict_row[2]}."
                ),
            )

    return c_id, str(c_name or "Contractor"), c_email, c_phone


def _sync_schedule_and_assignment_in_tx(
    conn: Connection[Any],
    *,
    actor_user_id: uuid.UUID,
    actor_role: str,
    grievance_id: uuid.UUID,
    department_id: uuid.UUID,
    contractor_contact_id: uuid.UUID,
    work_instructions: str,
    visit_date: date,
    visit_window_start: time,
    visit_window_end: time,
    resolution_deadline: datetime,
    confirmation_deadline: datetime,
    await_confirmation: bool,
    existing_schedule_id: uuid.UUID | None,
    existing_assignment_id: uuid.UUID | None,
    schedule_action: str,
    note: str,
    max_call_retries: int,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Sync Work Order assignment cleanly with Group 2 scheduling and Group 3 assignments."""
    if existing_schedule_id is not None:
        conn.execute(
            """
            UPDATE app.field_visit_schedules
            SET schedule_status = 'CANCELLED', updated_at = now()
            WHERE id = %s AND schedule_status IN ('SCHEDULED', 'RESCHEDULED');
            """,
            (existing_schedule_id,),
        )

    if existing_assignment_id is not None:
        conn.execute(
            """
            UPDATE app.contractor_assignments
            SET assignment_status = 'REASSIGNED', updated_at = now()
            WHERE id = %s
              AND assignment_status NOT IN ('COMPLETED', 'REASSIGNED', 'CANCELLED');
            """,
            (existing_assignment_id,),
        )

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
            visit_window_start,
            visit_window_end,
            actor_user_id,
            contractor_contact_id,
            note or work_instructions[:300],
            actor_user_id,
            actor_user_id,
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
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s);
        """,
        (
            schedule_id,
            grievance_id,
            schedule_action,
            visit_date,
            visit_window_start,
            visit_window_end,
            note or "Work order contractor scheduled",
            actor_user_id,
            actor_role,
        ),
    )

    # Cancel any leftover active Group 3 assignment for the same grievance when linking/reassigning
    conn.execute(
        """
        UPDATE app.contractor_assignments
        SET assignment_status = 'REASSIGNED', updated_at = now()
        WHERE grievance_id = %s
          AND assignment_status IN ('PENDING_CONFIRMATION', 'ACCEPTED', 'IN_PROGRESS');
        """,
        (grievance_id,),
    )

    raw_tok = secrets.token_urlsafe(24)
    tok_hash = hashlib.sha256(raw_tok.encode("utf-8")).hexdigest()
    # IMPORTANT (P0): await_confirmation=False is a policy-authorized confirmation waiver,
    # NEVER an explicit contractor acceptance. Keep assignment_status='PENDING_CONFIRMATION'
    # and confirmed_at=NULL until the contractor explicitly acknowledges.
    waiver_note = (
        None
        if await_confirmation
        else f"CONFIRMATION_WAIVED by {actor_user_id} at {datetime.now(UTC).isoformat()}"
    )
    a_row = conn.execute(
        """
        INSERT INTO app.contractor_assignments (
            grievance_id, department_id, contractor_contact_id,
            field_visit_schedule_id, assigned_by_officer_id,
            assignment_status, work_instructions, visit_date,
            visit_window_start, visit_window_end,
            resolution_deadline, confirmation_deadline,
            confirmation_token_hash, confirmation_decision_note,
            reassigned_from_id, confirmed_at, phone_fallback_max_attempts
        )
        VALUES (
            %s, %s, %s, %s, %s, 'PENDING_CONFIRMATION', %s, %s, %s, %s, %s, %s, %s, %s, %s,
            NULL, %s
        )
        RETURNING id;
        """,
        (
            grievance_id,
            department_id,
            contractor_contact_id,
            schedule_id,
            actor_user_id,
            work_instructions,
            visit_date,
            visit_window_start,
            visit_window_end,
            resolution_deadline,
            confirmation_deadline,
            tok_hash,
            waiver_note,
            existing_assignment_id,
            max(1, max_call_retries),
        ),
    ).fetchone()
    assert a_row is not None
    return schedule_id, a_row[0]


_CONTRACTOR_SELECT_SQL = """
    SELECT
        fc.id,
        fc.department_id,
        d.department_name,
        fc.jurisdiction_id,
        COALESCE(fc.jurisdiction_label, j.name),
        fc.zone_or_ward,
        COALESCE(fc.full_name, 'Unnamed Contractor'),
        fc.email,
        fc.email_valid,
        fc.whatsapp_phone,
        fc.whatsapp_phone_valid,
        fc.designation,
        fc.field_team,
        fc.responsibilities,
        COALESCE(fc.skills, '{}'::text[]),
        COALESCE(fc.service_categories, '{}'::text[]),
        COALESCE(fc.availability_status, 'AVAILABLE'),
        COALESCE(fc.max_concurrent_work_orders, 5),
        fc.is_active,
        COALESCE(fc.notes, ''),
        fc.created_at,
        COALESCE(fc.updated_at, fc.created_at),
        fc.organization_name,
        COALESCE(fc.verification_status, 'VERIFIED'),
        COALESCE(fc.service_areas, '{}'::text[]),
        fc.base_latitude,
        fc.base_longitude,
        fc.service_radius_km
    FROM app.field_contacts fc
    JOIN app.departments d ON d.id = fc.department_id
    LEFT JOIN app.jurisdictions j ON j.id = fc.jurisdiction_id
"""


def _hydrate_contractors(
    conn: Connection[Any],
    raw_rows: list[tuple[Any, ...]],
) -> list[ContractorDirectoryRecord]:
    if not raw_rows:
        return []
    c_ids = [r[0] for r in raw_rows]

    wo_loads: dict[uuid.UUID, int] = {}
    wo_statuses: dict[uuid.UUID, list[str]] = {}
    for wr in conn.execute(
        """
        SELECT contractor_contact_id, status
        FROM app.work_orders
        WHERE contractor_contact_id = ANY(%s)
          AND status NOT IN ('COMPLETED', 'CANCELLED', 'REASSIGNED');
        """,
        (c_ids,),
    ).fetchall():
        wo_loads[wr[0]] = wo_loads.get(wr[0], 0) + 1
        wo_statuses.setdefault(wr[0], []).append(str(wr[1]))

    assign_loads: dict[uuid.UUID, int] = {}
    for ar in conn.execute(
        """
        SELECT ca.contractor_contact_id, ca.assignment_status
        FROM app.contractor_assignments ca
        WHERE ca.contractor_contact_id = ANY(%s)
          AND ca.assignment_status IN ('PENDING_CONFIRMATION', 'ACCEPTED', 'IN_PROGRESS')
          AND NOT EXISTS (
              SELECT 1 FROM app.work_orders wo
              WHERE wo.contractor_assignment_id = ca.id
                AND wo.status NOT IN ('COMPLETED', 'CANCELLED', 'REASSIGNED')
          );
        """,
        (c_ids,),
    ).fetchall():
        assign_loads[ar[0]] = assign_loads.get(ar[0], 0) + 1
        wo_statuses.setdefault(ar[0], []).append(str(ar[1]))

    sched_loads: dict[uuid.UUID, int] = {}
    for sr in conn.execute(
        """
        SELECT contractor_contact_id, COUNT(*)
        FROM app.field_visit_schedules
        WHERE contractor_contact_id = ANY(%s)
          AND schedule_status IN ('SCHEDULED', 'RESCHEDULED')
          AND scheduled_date >= CURRENT_DATE
        GROUP BY contractor_contact_id;
        """,
        (c_ids,),
    ).fetchall():
        sched_loads[sr[0]] = int(sr[1])

    out: list[ContractorDirectoryRecord] = []
    for r in raw_rows:
        cid = r[0]
        wo_cnt = wo_loads.get(cid, 0)
        asg_cnt = assign_loads.get(cid, 0)
        total_active = wo_cnt + asg_cnt
        max_conc = max(1, int(r[17] or 5))
        util = round((total_active / max_conc) * 100.0, 1)
        over_cap = total_active >= max_conc
        is_active = bool(r[18])
        avail: ContractorAvailabilityStatus = r[16] or "AVAILABLE"
        org_name = str(r[22]) if len(r) > 22 and r[22] else None
        ver_status: ContractorVerificationStatus = (
            r[23] if len(r) > 23 and r[23] else "VERIFIED"
        )
        svc_areas = list(r[24] or []) if len(r) > 24 else []
        base_lat = float(r[25]) if len(r) > 25 and r[25] is not None else None
        base_lon = float(r[26]) if len(r) > 26 and r[26] is not None else None
        svc_rad = float(r[27]) if len(r) > 27 and r[27] is not None else None
        blockers: list[str] = []
        if not is_active:
            blockers.append("Contractor profile is deactivated")
        if ver_status != "VERIFIED":
            blockers.append(f"Verification status is {ver_status}")
        if avail in {"ON_LEAVE", "UNAVAILABLE"}:
            blockers.append(f"Availability is {avail}")
        elif avail == "BUSY":
            blockers.append("Marked BUSY in directory")
        if over_cap:
            blockers.append(f"At concurrent capacity ({total_active}/{max_conc})")

        out.append(
            ContractorDirectoryRecord(
                id=cid,
                department_id=r[1],
                department_name=str(r[2]),
                jurisdiction_id=r[3],
                jurisdiction_label=r[4],
                zone_or_ward=r[5],
                full_name=str(r[6]),
                organization_name=org_name,
                email=r[7],
                email_valid=bool(r[8]),
                whatsapp_phone=r[9],
                whatsapp_phone_valid=bool(r[10]),
                designation=r[11],
                field_team=r[12],
                responsibilities=r[13],
                skills=list(r[14] or []),
                service_categories=list(r[15] or []),
                service_areas=svc_areas,
                base_latitude=base_lat,
                base_longitude=base_lon,
                service_radius_km=svc_rad,
                verification_status=ver_status,
                availability_status=avail,
                max_concurrent_work_orders=max_conc,
                is_active=is_active,
                notes=str(r[19] or ""),
                active_work_orders_count=wo_cnt,
                active_assignments_count=asg_cnt,
                scheduled_visits_count=sched_loads.get(cid, 0),
                current_assignment_statuses=wo_statuses.get(cid, []),
                capacity_utilization_pct=util,
                is_over_capacity=over_cap,
                is_eligible_for_assignment=len(blockers) == 0,
                eligibility_blockers=blockers,
                created_at=r[20],
                updated_at=r[21],
            )
        )
    return out


def eligible_coordination_contacts_in_tx(
    conn: Connection[Any],
    *,
    department_id: str,
    jurisdiction_id: str | None,
    category_id: str,
) -> list[ContractorDirectoryRecord]:
    """Verified Group 4 contacts for inspection coordination, not contract authority.

    Require exact category and jurisdiction; unknown scope fails closed. Reuse the
    canonical live workload calculation instead of duplicating capacity state.
    """
    if not department_id or not jurisdiction_id or not category_id:
        return []
    raw_rows = conn.execute(
        f"""
        {_CONTRACTOR_SELECT_SQL}
        WHERE fc.department_id = %s::uuid
          AND fc.jurisdiction_id = %s::uuid
          AND fc.is_active = true
          AND fc.verification_status = 'VERIFIED'
          AND fc.availability_status = 'AVAILABLE'
          AND %s = ANY(fc.service_categories)
        ORDER BY fc.id
        """,
        (department_id, jurisdiction_id, category_id),
    ).fetchall()
    records = [
        c
        for c in _hydrate_contractors(conn, raw_rows)
        if c.is_eligible_for_assignment and c.availability_status == "AVAILABLE"
    ]
    return sorted(
        records,
        key=lambda c: (
            c.capacity_utilization_pct,
            len(c.service_categories),
            str(c.id),
        ),
    )


def verified_contract_providers_in_tx(
    conn: Connection[Any], *, department_code: str
) -> list[tuple[Any, ...]]:
    """Contractors with an approved, active contract: id, contact version, directory version.

    The registry tables are optional. Without them nobody has verified contract authority, so the
    caller uses approved coordination contacts, exactly as with an empty registry.
    """
    registry = conn.execute(
        """
        SELECT to_regclass('app.v4_contractor_providers') IS NOT NULL
           AND to_regclass('app.v4_contractor_contracts') IS NOT NULL
        """
    ).fetchone()
    if registry is None or not registry[0]:
        return []
    return conn.execute(
        """
        SELECT cp.contractor_id, cp.contact_version, cp.directory_version
        FROM app.v4_contractor_providers cp
        JOIN app.v4_contractor_contracts cc ON cc.provider_pk = cp.id
        WHERE cp.department_id = %s
          AND cp.contact_revoked = false
          AND cp.approval_status = 'APPROVED'
          AND cc.contract_status = 'ACTIVE'
          AND (cc.valid_to IS NULL OR cc.valid_to >= CURRENT_DATE)
          AND cc.active_jobs < cc.max_jobs
        ORDER BY cp.contractor_id
        LIMIT 10
        """,
        (department_code,),
    ).fetchall()


def list_contractor_directory(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    department_id: uuid.UUID | None = None,
    include_inactive: bool = True,
    availability: str | None = None,
    skill: str | None = None,
    search: str | None = None,
) -> ContractorDirectoryResponse:
    """List contractors with real live workload, departments, jurisdictions & categories."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        dept_ids = [s.department_id for s in scopes if s.department_id is not None]
        if department_id is not None and department_id not in dept_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-department contractor directory access denied.",
            )
        target_depts = [department_id] if department_id else dept_ids
        if not target_depts:
            return ContractorDirectoryResponse()

        filters = ["fc.department_id = ANY(%s)"]
        params: list[Any] = [target_depts]
        if not include_inactive:
            filters.append("fc.is_active = true")
        if availability and availability.strip():
            filters.append("fc.availability_status = %s")
            params.append(availability.strip().upper())
        if skill and skill.strip():
            filters.append("EXISTS (SELECT 1 FROM unnest(fc.skills) sk WHERE lower(sk) LIKE %s)")
            params.append(f"%{skill.strip().lower()}%")
        if search and search.strip():
            like = f"%{search.strip().lower()}%"
            filters.append(
                "(lower(COALESCE(fc.full_name, '')) LIKE %s "
                "OR lower(COALESCE(fc.field_team, '')) LIKE %s "
                "OR lower(COALESCE(fc.zone_or_ward, '')) LIKE %s "
                "OR lower(COALESCE(fc.jurisdiction_label, '')) LIKE %s)"
            )
            params.extend([like, like, like, like])

        c_rows = conn.execute(
            f"""
            {_CONTRACTOR_SELECT_SQL}
            WHERE {" AND ".join(filters)}
            ORDER BY fc.is_active DESC, fc.full_name ASC
            LIMIT 200;
            """,
            tuple(params),
        ).fetchall()
        contractors = _hydrate_contractors(conn, c_rows)

        dept_rows = conn.execute(
            """
            SELECT id, department_name, service_scope
            FROM app.departments
            WHERE id = ANY(%s) AND is_active = true
            ORDER BY department_name ASC;
            """,
            (dept_ids,),
        ).fetchall()
        jur_rows = conn.execute(
            """
            SELECT id, name, jurisdiction_code, jurisdiction_level
            FROM app.jurisdictions
            ORDER BY name ASC
            LIMIT 100;
            """
        ).fetchall()
        cat_rows = conn.execute(
            """
            SELECT category_id, category_name, subcategory, responsible_department_id
            FROM app.category_master
            WHERE responsible_department_id = ANY(%s)
            ORDER BY category_name ASC;
            """,
            (dept_ids,),
        ).fetchall()

    return ContractorDirectoryResponse(
        contractors=contractors,
        departments=[
            DirectoryDepartmentOption(
                department_id=r[0],
                department_name=str(r[1]),
                service_scope=str(r[2] or ""),
            )
            for r in dept_rows
        ],
        jurisdictions=[
            DirectoryJurisdictionOption(
                jurisdiction_id=r[0],
                name=str(r[1]),
                jurisdiction_code=str(r[2] or ""),
                jurisdiction_level=str(r[3] or ""),
            )
            for r in jur_rows
        ],
        categories=[
            DirectoryCategoryOption(
                category_id=str(r[0]),
                category_name=str(r[1]),
                subcategory=str(r[2] or ""),
                department_id=r[3],
            )
            for r in cat_rows
        ],
    )


def create_contractor(
    actor: AuthenticatedCitizen,
    payload: CreateContractorRequest,
    settings: Settings,
) -> ContractorDirectoryRecord:
    """Register a new contractor/worker directly in the centralized department directory."""
    clean_email = payload.email.strip() if payload.email and payload.email.strip() else None
    email_valid = bool(clean_email and _EMAIL_RE.match(clean_email))
    if clean_email and not email_valid:
        raise HTTPException(status_code=422, detail="Invalid contractor email address.")

    norm_phone, phone_valid = normalize_e164_phone(payload.phone)
    if payload.phone and payload.phone.strip() and not phone_valid:
        raise HTTPException(
            status_code=422,
            detail="Invalid phone format. Supply 10-digit Indian mobile or E.164 format.",
        )

    skills = _clean_tags(payload.skills)
    cats = _clean_tags(payload.service_categories)
    service_areas = _clean_tags(payload.service_areas)
    if (payload.base_latitude is None) != (payload.base_longitude is None):
        raise HTTPException(
            status_code=422,
            detail="Provide both base_latitude and base_longitude, or omit both.",
        )

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        actor_role = _authorize_department(conn, actor.user_id, payload.department_id)
        row = conn.execute(
            """
            INSERT INTO app.field_contacts (
                department_id, sheet_name, row_number, full_name, organization_name,
                email, email_valid, whatsapp_phone, whatsapp_phone_valid,
                designation, field_team, responsibilities, jurisdiction_id,
                jurisdiction_label, zone_or_ward, skills, service_categories,
                service_areas, base_latitude, base_longitude, service_radius_km,
                verification_status, availability_status, max_concurrent_work_orders,
                notes, is_active, updated_at
            )
            VALUES (
                %s, 'DirectDirectory', 1, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s,
                %s, %s, now()
            )
            RETURNING id;
            """,
            (
                payload.department_id,
                payload.full_name.strip(),
                payload.organization_name.strip() if payload.organization_name else None,
                clean_email,
                email_valid,
                norm_phone,
                phone_valid,
                payload.designation.strip() if payload.designation else None,
                payload.field_team.strip() if payload.field_team else None,
                ", ".join(skills) if skills else None,
                payload.jurisdiction_id,
                payload.jurisdiction_label.strip() if payload.jurisdiction_label else None,
                payload.zone_or_ward.strip() if payload.zone_or_ward else None,
                skills,
                cats,
                service_areas,
                payload.base_latitude,
                payload.base_longitude,
                payload.service_radius_km,
                payload.verification_status,
                payload.availability_status,
                payload.max_concurrent_work_orders,
                payload.notes.strip(),
                payload.is_active,
            ),
        ).fetchone()
        assert row is not None
        cid = row[0]

        try:
            record_audit_event(
                conn,
                AuditEventInput(
                    grievance_id=None,
                    actor_user_id=actor.user_id,
                    actor_kind=staff_actor_kind(actor_role),
                    action="contractor.directory_created",
                    target_table="app.field_contacts",
                    target_id=str(cid),
                    safe_metadata={
                        "department_id": str(payload.department_id),
                        "contractor_name": payload.full_name.strip(),
                        "availability_status": payload.availability_status,
                        "is_active": payload.is_active,
                    },
                ),
            )
        except AuditPersistenceError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

        loaded = conn.execute(
            f"{_CONTRACTOR_SELECT_SQL} WHERE fc.id = %s;",
            (cid,),
        ).fetchall()
        return _hydrate_contractors(conn, loaded)[0]


def update_contractor(
    actor: AuthenticatedCitizen,
    contractor_id: uuid.UUID,
    payload: UpdateContractorRequest,
    settings: Settings,
) -> ContractorDirectoryRecord:
    """Update contractor details, jurisdiction, skills, categories, availability, and capacity."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        cur = conn.execute(
            "SELECT department_id FROM app.field_contacts WHERE id = %s FOR UPDATE;",
            (contractor_id,),
        ).fetchone()
        if cur is None:
            raise HTTPException(status_code=404, detail="Contractor not found.")
        actor_role = _authorize_department(conn, actor.user_id, cur[0])

        sets: list[str] = ["updated_at = now()"]
        params: list[Any] = []
        if payload.full_name is not None:
            sets.append("full_name = %s")
            params.append(payload.full_name.strip())
        if payload.organization_name is not None:
            sets.append("organization_name = %s")
            params.append(payload.organization_name.strip() or None)
        if payload.email is not None:
            c_em = payload.email.strip() or None
            em_v = bool(c_em and _EMAIL_RE.match(c_em))
            if c_em and not em_v:
                raise HTTPException(status_code=422, detail="Invalid contractor email address.")
            sets.extend(["email = %s", "email_valid = %s"])
            params.extend([c_em, em_v])
        if payload.phone is not None:
            n_ph, ph_v = normalize_e164_phone(payload.phone)
            if payload.phone.strip() and not ph_v:
                raise HTTPException(status_code=422, detail="Invalid contractor phone number.")
            sets.extend(["whatsapp_phone = %s", "whatsapp_phone_valid = %s"])
            params.extend([n_ph, ph_v])
        if payload.designation is not None:
            sets.append("designation = %s")
            params.append(payload.designation.strip() or None)
        if payload.field_team is not None:
            sets.append("field_team = %s")
            params.append(payload.field_team.strip() or None)
        if payload.jurisdiction_id is not None:
            sets.append("jurisdiction_id = %s")
            params.append(payload.jurisdiction_id)
        if payload.jurisdiction_label is not None:
            sets.append("jurisdiction_label = %s")
            params.append(payload.jurisdiction_label.strip() or None)
        if payload.zone_or_ward is not None:
            sets.append("zone_or_ward = %s")
            params.append(payload.zone_or_ward.strip() or None)
        if payload.skills is not None:
            sets.append("skills = %s")
            params.append(_clean_tags(payload.skills))
        if payload.service_categories is not None:
            sets.append("service_categories = %s")
            params.append(_clean_tags(payload.service_categories))
        if payload.service_areas is not None:
            sets.append("service_areas = %s")
            params.append(_clean_tags(payload.service_areas))
        if (payload.base_latitude is None) != (payload.base_longitude is None):
            raise HTTPException(
                status_code=422,
                detail="Provide both base_latitude and base_longitude together.",
            )
        if payload.base_latitude is not None and payload.base_longitude is not None:
            sets.extend(["base_latitude = %s", "base_longitude = %s"])
            params.extend([payload.base_latitude, payload.base_longitude])
        if payload.service_radius_km is not None:
            sets.append("service_radius_km = %s")
            params.append(payload.service_radius_km)
        if payload.verification_status is not None:
            sets.append("verification_status = %s")
            params.append(payload.verification_status)
        if payload.availability_status is not None:
            sets.append("availability_status = %s")
            params.append(payload.availability_status)
        if payload.max_concurrent_work_orders is not None:
            sets.append("max_concurrent_work_orders = %s")
            params.append(payload.max_concurrent_work_orders)
        if payload.notes is not None:
            sets.append("notes = %s")
            params.append(payload.notes.strip())

        params.append(contractor_id)
        conn.execute(
            f"UPDATE app.field_contacts SET {', '.join(sets)} WHERE id = %s;",
            tuple(params),
        )

        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=None,
                actor_user_id=actor.user_id,
                actor_kind=staff_actor_kind(actor_role),
                action="contractor.directory_updated",
                target_table="app.field_contacts",
                target_id=str(contractor_id),
                safe_metadata={
                    "updated_fields": sorted(payload.model_fields_set),
                },
            ),
        )

        loaded = conn.execute(
            f"{_CONTRACTOR_SELECT_SQL} WHERE fc.id = %s;",
            (contractor_id,),
        ).fetchall()
        return _hydrate_contractors(conn, loaded)[0]


def toggle_contractor_status(
    actor: AuthenticatedCitizen,
    contractor_id: uuid.UUID,
    payload: ToggleContractorStatusRequest,
    settings: Settings,
) -> ContractorDirectoryRecord:
    """Activate or deactivate a contractor while auditing state transition."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        cur = conn.execute(
            "SELECT department_id, is_active FROM app.field_contacts WHERE id = %s FOR UPDATE;",
            (contractor_id,),
        ).fetchone()
        if cur is None:
            raise HTTPException(status_code=404, detail="Contractor not found.")
        dept_id, prev_active = cur
        actor_role = _authorize_department(conn, actor.user_id, dept_id)

        conn.execute(
            "UPDATE app.field_contacts SET is_active = %s, updated_at = now() WHERE id = %s;",
            (payload.is_active, contractor_id),
        )

        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=None,
                actor_user_id=actor.user_id,
                actor_kind=staff_actor_kind(actor_role),
                action="contractor.activated" if payload.is_active else "contractor.deactivated",
                target_table="app.field_contacts",
                target_id=str(contractor_id),
                safe_metadata={
                    "previous_active": bool(prev_active),
                    "new_active": payload.is_active,
                    "reason": payload.reason.strip()[:200],
                },
            ),
        )

        loaded = conn.execute(
            f"{_CONTRACTOR_SELECT_SQL} WHERE fc.id = %s;",
            (contractor_id,),
        ).fetchall()
        return _hydrate_contractors(conn, loaded)[0]


_WORK_ORDER_SELECT_SQL = """
    SELECT
        wo.id, wo.work_order_number, wo.grievance_id, g.tracking_ref, g.status,
        wo.department_id, d.department_name, wo.jurisdiction_id, j.name,
        wo.contractor_contact_id, fc.full_name, fc.field_team,
        wo.field_visit_schedule_id, wo.contractor_assignment_id,
        ca.assignment_status, wo.status, wo.priority, wo.title,
        wo.issue_description, wo.location_label, wo.service_category,
        COALESCE(wo.required_skills, '{}'::text[]), wo.work_instructions,
        wo.visit_date, wo.visit_window_start, wo.visit_window_end,
        wo.confirmation_deadline, wo.resolution_deadline,
        wo.accepted_at, wo.started_at, wo.completion_submitted_at,
        wo.completed_at, wo.cancelled_at, wo.reassigned_from_id,
        wo.reassignment_reason, wo.cancellation_reason,
        wo.version, wo.created_at, wo.updated_at
    FROM app.work_orders wo
    JOIN app.grievances g ON g.id = wo.grievance_id
    JOIN app.departments d ON d.id = wo.department_id
    LEFT JOIN app.jurisdictions j ON j.id = wo.jurisdiction_id
    LEFT JOIN app.field_contacts fc ON fc.id = wo.contractor_contact_id
    LEFT JOIN app.contractor_assignments ca ON ca.id = wo.contractor_assignment_id
"""


def _hydrate_work_orders(
    conn: Connection[Any],
    raw_rows: list[tuple[Any, ...]],
) -> list[WorkOrderItem]:
    if not raw_rows:
        return []
    now = datetime.now(UTC)
    wo_ids = [r[0] for r in raw_rows]

    hist_map: dict[uuid.UUID, list[WorkOrderHistoryItem]] = {}
    for hr in conn.execute(
        """
        SELECT h.id, h.work_order_id, h.grievance_id, h.event_type,
               h.from_status, h.to_status, h.previous_contractor_id,
               pfc.full_name, h.new_contractor_id, nfc.full_name,
               h.actor_user_id, h.actor_role, h.reason, h.created_at
        FROM app.work_order_history h
        LEFT JOIN app.field_contacts pfc ON pfc.id = h.previous_contractor_id
        LEFT JOIN app.field_contacts nfc ON nfc.id = h.new_contractor_id
        WHERE h.work_order_id = ANY(%s)
        ORDER BY h.created_at DESC;
        """,
        (wo_ids,),
    ).fetchall():
        hist_map.setdefault(hr[1], []).append(
            WorkOrderHistoryItem(
                id=hr[0],
                work_order_id=hr[1],
                grievance_id=hr[2],
                event_type=str(hr[3]),
                from_status=hr[4],
                to_status=hr[5],
                previous_contractor_id=hr[6],
                previous_contractor_name=hr[7],
                new_contractor_id=hr[8],
                new_contractor_name=hr[9],
                actor_user_id=hr[10],
                actor_role=str(hr[11]),
                reason=str(hr[12] or ""),
                created_at=hr[13],
            )
        )

    out: list[WorkOrderItem] = []
    for r in raw_rows:
        st: WorkOrderStatus = r[15]
        res_dl: datetime | None = r[27]
        aware_dl = (
            res_dl if (res_dl is None or res_dl.tzinfo is not None) else res_dl.replace(tzinfo=UTC)
        )
        overdue = (st == "OVERDUE") or (
            aware_dl is not None and aware_dl < now and st not in _TERMINAL_WORK_ORDER_STATUSES
        )
        allowed_next = sorted(WORK_ORDER_ALLOWED_TRANSITIONS.get(st, set()))
        out.append(
            WorkOrderItem(
                id=r[0],
                work_order_number=str(r[1]),
                grievance_id=r[2],
                tracking_ref=str(r[3]),
                grievance_status=str(r[4]),
                department_id=r[5],
                department_name=str(r[6]),
                jurisdiction_id=r[7],
                jurisdiction_name=r[8],
                contractor_contact_id=r[9],
                contractor_name=r[10],
                contractor_field_team=r[11],
                field_visit_schedule_id=r[12],
                contractor_assignment_id=r[13],
                contractor_assignment_status=r[14],
                status=st,
                priority=r[16],
                title=str(r[17]),
                issue_description=str(r[18] or ""),
                location_label=str(r[19] or ""),
                service_category=r[20],
                required_skills=list(r[21] or []),
                work_instructions=str(r[22]),
                visit_date=r[23],
                visit_window_start=r[24],
                visit_window_end=r[25],
                confirmation_deadline=r[26],
                resolution_deadline=r[27],
                is_overdue=overdue,
                accepted_at=r[28],
                started_at=r[29],
                completion_submitted_at=r[30],
                completed_at=r[31],
                cancelled_at=r[32],
                reassigned_from_id=r[33],
                reassignment_reason=r[34],
                cancellation_reason=r[35],
                allowed_next_statuses=allowed_next,
                history=hist_map.get(r[0], []),
                version=int(r[36] or 1),
                created_at=r[37],
                updated_at=r[38],
            )
        )
    return out


def _flag_overdue_work_orders_in_tx(conn: Connection[Any], dept_ids: list[uuid.UUID]) -> None:
    """Automatically promote past-deadline non-terminal work orders to OVERDUE with audit trail."""
    if not dept_ids:
        return
    overdue_rows = conn.execute(
        """
        SELECT id, grievance_id, status
        FROM app.work_orders
        WHERE department_id = ANY(%s)
          AND resolution_deadline IS NOT NULL
          AND resolution_deadline < now()
          AND status NOT IN ('COMPLETED', 'CANCELLED', 'REASSIGNED', 'OVERDUE')
        FOR UPDATE SKIP LOCKED;
        """,
        (dept_ids,),
    ).fetchall()
    for wo_id, gid, old_st in overdue_rows:
        conn.execute(
            """
            UPDATE app.work_orders
            SET status = 'OVERDUE', version = version + 1, updated_at = now()
            WHERE id = %s;
            """,
            (wo_id,),
        )
        _append_work_order_history(
            conn,
            work_order_id=wo_id,
            grievance_id=gid,
            event_type="OVERDUE_FLAGGED",
            from_status=str(old_st),
            to_status="OVERDUE",
            actor_user_id=None,
            actor_role="system",
            reason="Resolution deadline elapsed before work order completion.",
        )


def get_work_orders_workspace(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    department_id: uuid.UUID | None = None,
    status_filter: str | None = None,
    priority: str | None = None,
    overdue_only: bool = False,
    search: str | None = None,
    grievance_ref_or_id: str | None = None,
) -> WorkOrderWorkspaceResponse:
    """Return Group 4 Work Order KPIs, filtered work orders, eligible grievances & directory."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        dept_ids = [s.department_id for s in scopes if s.department_id is not None]
        if department_id is not None and department_id not in dept_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-department work order workspace access denied.",
            )
        target_depts = [department_id] if department_id else dept_ids
        if not target_depts:
            return WorkOrderWorkspaceResponse(kpis=WorkOrderSummaryKPIs())

        _flag_overdue_work_orders_in_tx(conn, target_depts)

        # Fetch all dept work orders for accurate KPI totals before UI filter subset
        all_rows = conn.execute(
            f"""
            {_WORK_ORDER_SELECT_SQL}
            WHERE wo.department_id = ANY(%s)
            ORDER BY wo.created_at DESC
            LIMIT 200;
            """,
            (target_depts,),
        ).fetchall()
        all_items = _hydrate_work_orders(conn, all_rows)

        c_rows = conn.execute(
            f"""
            {_CONTRACTOR_SELECT_SQL}
            WHERE fc.department_id = ANY(%s)
            ORDER BY fc.is_active DESC, fc.full_name ASC
            LIMIT 200;
            """,
            (target_depts,),
        ).fetchall()
        contractors = _hydrate_contractors(conn, c_rows)

        g_rows = conn.execute(
            """
            SELECT g.id, g.tracking_ref, g.title, g.status, g.priority,
                   g.department_id, d.department_name, g.category_id,
                   cm.category_name,
                   COALESCE(
                       NULLIF(CONCAT_WS(', ', g.broad_locality, g.broad_taluka), ''),
                       'Not specified'
                   ),
                   g.sla_due_at,
                   EXISTS (
                       SELECT 1 FROM app.work_orders wo
                       WHERE wo.grievance_id = g.id
                         AND wo.status NOT IN ('COMPLETED', 'CANCELLED', 'REASSIGNED')
                   )
            FROM app.grievances g
            JOIN app.departments d ON d.id = g.department_id
            LEFT JOIN app.category_master cm ON cm.category_id = g.category_id
            WHERE g.department_id = ANY(%s)
              AND g.status IN ('ASSIGNED', 'IN_PROGRESS', 'REOPENED')
            ORDER BY g.created_at DESC
            LIMIT 80;
            """,
            (target_depts,),
        ).fetchall()

        v4_tasks: list[V4ActiveWorkOrderSummary] = []
        has_v4_tasks = conn.execute(
            "SELECT to_regclass('app.v4_work_order_tasks') IS NOT NULL"
        ).fetchone()
        if has_v4_tasks and has_v4_tasks[0]:
            now_utc = datetime.now(UTC)
            v4_rows = conn.execute(
                """
                SELECT
                    t.id::text,
                    t.task_id,
                    t.case_id,
                    g.tracking_ref,
                    t.title,
                    g.department_id,
                    d.department_name,
                    g.priority,
                    t.status,
                    COALESCE(fc.full_name, t.responsible_party_id),
                    t.task_revision,
                    t.due_at,
                    t.updated_at
                FROM app.v4_work_order_tasks t
                JOIN app.grievances g
                  ON g.id::text = t.case_id OR g.tracking_ref = t.case_id
                JOIN app.departments d ON d.id = g.department_id
                LEFT JOIN app.field_contacts fc
                  ON fc.department_id = g.department_id
                 AND (
                     fc.id::text = t.responsible_party_id
                     OR fc.contact_id = t.responsible_party_id
                 )
                WHERE g.department_id = ANY(%s)
                ORDER BY t.updated_at DESC NULLS LAST, t.created_at DESC
                LIMIT 120;
                """,
                (target_depts,),
            ).fetchall()
            for r in v4_rows:
                st = str(r[8] or "PLANNED")
                due_at = r[11]
                is_overdue = bool(
                    due_at is not None
                    and due_at < now_utc
                    and st not in {"COMPLETED", "CANCELLED", "CLOSED"}
                )
                v4_tasks.append(
                    V4ActiveWorkOrderSummary(
                        id=str(r[0]),
                        task_id=str(r[1]),
                        case_id=str(r[2]),
                        tracking_ref=str(r[3]) if r[3] else None,
                        title=str(r[4] or ""),
                        department_id=r[5],
                        department_name=str(r[6]) if r[6] else None,
                        priority=str(r[7]) if r[7] else None,  # type: ignore[arg-type]
                        status=st,
                        responsible_label=str(r[9]) if r[9] else None,
                        task_revision=int(r[10] or 1),
                        due_at=due_at,
                        is_overdue=is_overdue,
                        updated_at=r[12],
                    )
                )

    kpis = WorkOrderSummaryKPIs(
        total_work_orders=len(all_items),
        draft_or_ready=sum(1 for w in all_items if w.status in {"DRAFT", "READY_FOR_ASSIGNMENT"}),
        assigned_or_awaiting=sum(
            1 for w in all_items if w.status in {"ASSIGNED", "AWAITING_CONFIRMATION"}
        ),
        accepted_or_in_progress=sum(
            1 for w in all_items if w.status in {"ACCEPTED", "IN_PROGRESS"}
        ),
        completion_submitted=sum(1 for w in all_items if w.status == "COMPLETION_SUBMITTED"),
        completed=sum(1 for w in all_items if w.status == "COMPLETED"),
        overdue=sum(1 for w in all_items if w.is_overdue),
        rejected_or_reassigned=sum(1 for w in all_items if w.status in {"REJECTED", "REASSIGNED"}),
        active_contractors=sum(1 for c in contractors if c.is_active),
    )

    filtered = all_items
    if status_filter and status_filter.strip():
        sf = status_filter.strip().upper()
        filtered = [w for w in filtered if w.status == sf]
    if priority and priority.strip():
        pf = priority.strip().upper()
        filtered = [w for w in filtered if w.priority == pf]
    if overdue_only:
        filtered = [w for w in filtered if w.is_overdue]
    if grievance_ref_or_id and grievance_ref_or_id.strip():
        qref = grievance_ref_or_id.strip().lower()
        filtered = [
            w
            for w in filtered
            if w.tracking_ref.lower() == qref or str(w.grievance_id).lower() == qref
        ]
    if search and search.strip():
        sq = search.strip().lower()
        filtered = [
            w
            for w in filtered
            if sq in w.work_order_number.lower()
            or sq in w.tracking_ref.lower()
            or sq in w.title.lower()
            or sq in w.location_label.lower()
            or sq in (w.contractor_name or "").lower()
        ]

    return WorkOrderWorkspaceResponse(
        kpis=kpis,
        work_orders=filtered,
        v4_tasks=v4_tasks,
        eligible_grievances=[
            EligibleGrievanceForWorkOrder(
                grievance_id=gr[0],
                tracking_ref=str(gr[1]),
                title=str(gr[2]),
                status=str(gr[3]),
                priority=str(gr[4] or "MEDIUM"),  # type: ignore[arg-type]
                department_id=gr[5],
                department_name=str(gr[6]),
                category_id=str(gr[7]) if gr[7] else None,
                category_name=str(gr[8]) if gr[8] else None,
                location_label=str(gr[9] or ""),
                sla_resolution_due_at=gr[10],
                has_active_work_order=bool(gr[11]),
            )
            for gr in g_rows
        ],
        contractors=contractors,
    )


def create_work_order(
    actor: AuthenticatedCitizen,
    payload: CreateWorkOrderRequest,
    settings: Settings,
) -> WorkOrderItem:
    """Generate structured work order from an officer-approved grievance without duplicates."""
    now = datetime.now(UTC)
    where_col, lookup_val = _lookup_grievance_filter(payload.grievance_ref_or_id)

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        g_row = conn.execute(
            f"""
            SELECT g.id, g.tracking_ref, g.title, g.public_summary,
                   COALESCE(
                       NULLIF(CONCAT_WS(', ', g.broad_locality, g.broad_taluka), ''),
                       'Not specified'
                   ),
                   g.department_id, d.department_name, g.jurisdiction_id,
                   g.status, g.priority, cm.category_name, g.sla_due_at
            FROM app.grievances g
            JOIN app.departments d ON d.id = g.department_id
            LEFT JOIN app.category_master cm ON cm.category_id = g.category_id
            WHERE {where_col};
            """,
            (lookup_val,),
        ).fetchone()
        if g_row is None:
            raise HTTPException(
                status_code=404, detail="Grievance not found or outside officer scope."
            )
        (
            g_id,
            tracking_ref,
            g_title,
            g_summary,
            loc_label,
            dept_id,
            _dept_name,
            jur_id,
            g_status,
            g_prio,
            cat_name,
            sla_due,
        ) = g_row
        actor_role = _authorize_department(conn, actor.user_id, dept_id, jur_id)

        if str(g_status) not in _OFFICER_APPROVED_GRIEVANCE_STATUSES:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Work orders require an officer-approved grievance "
                    f"(ASSIGNED, IN_PROGRESS, or REOPENED); "
                    f"{tracking_ref} is currently {g_status}."
                ),
            )

        dup = conn.execute(
            """
            SELECT id, work_order_number, status
            FROM app.work_orders
            WHERE grievance_id = %s
              AND status NOT IN ('COMPLETED', 'CANCELLED', 'REASSIGNED')
            LIMIT 1;
            """,
            (g_id,),
        ).fetchone()
        if dup is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Active work order {dup[1]} ({dup[2]}) already exists for {tracking_ref}."
                ),
            )

        res_dl = payload.resolution_deadline or sla_due or (now + timedelta(hours=48))
        conf_dl = payload.confirmation_deadline or (now + timedelta(hours=12))
        if res_dl.tzinfo is None:
            res_dl = res_dl.replace(tzinfo=UTC)
        if conf_dl.tzinfo is None:
            conf_dl = conf_dl.replace(tzinfo=UTC)

        v_date = payload.visit_date
        ws = payload.visit_window_start
        we = payload.visit_window_end
        if (v_date or ws or we) and not (v_date and ws and we):
            raise HTTPException(
                status_code=422,
                detail="Provide complete visit_date, visit_window_start, and visit_window_end.",
            )
        if ws and we and we <= ws:
            raise HTTPException(
                status_code=422,
                detail="visit_window_end must be strictly after visit_window_start.",
            )

        skills = _clean_tags(payload.required_skills)
        wo_num = _generate_work_order_number()

        con_id: uuid.UUID | None = None
        sched_id: uuid.UUID | None = None
        assign_id: uuid.UUID | None = None
        initial_wo_status: WorkOrderStatus = payload.initial_status

        if payload.contractor_contact_id is not None:
            use_date = v_date or (now + timedelta(days=1)).date()
            use_ws = ws or time(10, 0)
            use_we = we or time(13, 0)
            con_id, _c_name, _c_em, _c_ph = _validate_and_load_eligible_contractor(
                conn,
                contractor_contact_id=payload.contractor_contact_id,
                department_id=dept_id,
                visit_date=use_date,
                window_start=use_ws,
                window_end=use_we,
            )
            sched_id, assign_id = _sync_schedule_and_assignment_in_tx(
                conn,
                actor_user_id=actor.user_id,
                actor_role=actor_role,
                grievance_id=g_id,
                department_id=dept_id,
                contractor_contact_id=con_id,
                work_instructions=payload.work_instructions.strip(),
                visit_date=use_date,
                visit_window_start=use_ws,
                visit_window_end=use_we,
                resolution_deadline=res_dl,
                confirmation_deadline=conf_dl,
                await_confirmation=True,
                existing_schedule_id=None,
                existing_assignment_id=None,
                schedule_action="SCHEDULED",
                note=f"Work Order {wo_num} scheduled",
                max_call_retries=settings.contractor_call_max_retries,
            )
            v_date, ws, we = use_date, use_ws, use_we
            initial_wo_status = "AWAITING_CONFIRMATION"

        try:
            wo_row = conn.execute(
                """
                INSERT INTO app.work_orders (
                    work_order_number, grievance_id, department_id, jurisdiction_id,
                    contractor_contact_id, field_visit_schedule_id,
                    contractor_assignment_id, created_by_officer_id,
                    assigned_by_officer_id, status, priority, title,
                    issue_description, location_label, service_category,
                    required_skills, work_instructions, visit_date,
                    visit_window_start, visit_window_end,
                    confirmation_deadline, resolution_deadline
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s, %s, %s
                )
                RETURNING id;
                """,
                (
                    wo_num,
                    g_id,
                    dept_id,
                    jur_id,
                    con_id,
                    sched_id,
                    assign_id,
                    actor.user_id,
                    actor.user_id if con_id else None,
                    initial_wo_status,
                    str(g_prio or "MEDIUM"),
                    str(g_title),
                    str(g_summary or g_title),
                    loc_label,
                    str(cat_name) if cat_name else None,
                    skills,
                    payload.work_instructions.strip(),
                    v_date,
                    ws,
                    we,
                    conf_dl,
                    res_dl,
                ),
            ).fetchone()
        except errors.UniqueViolation as exc:
            raise HTTPException(
                status_code=409,
                detail=f"Duplicate active work order blocked for {tracking_ref}.",
            ) from exc
        assert wo_row is not None
        wo_id = wo_row[0]

        _append_work_order_history(
            conn,
            work_order_id=wo_id,
            grievance_id=g_id,
            event_type="CREATED",
            from_status=None,
            to_status=initial_wo_status,
            new_contractor_id=con_id,
            actor_user_id=actor.user_id,
            actor_role=actor_role,
            reason="Structured work order generated from officer-approved grievance.",
        )

        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=g_id,
                actor_user_id=actor.user_id,
                actor_kind=staff_actor_kind(actor_role),
                action="work_order.created",
                target_table="app.work_orders",
                target_id=str(wo_id),
                safe_metadata={
                    "work_order_number": wo_num,
                    "status": initial_wo_status,
                    "contractor_contact_id": str(con_id) if con_id else None,
                },
            ),
        )

        loaded = conn.execute(
            f"{_WORK_ORDER_SELECT_SQL} WHERE wo.id = %s;",
            (wo_id,),
        ).fetchall()
        return _hydrate_work_orders(conn, loaded)[0]


def assign_contractor_to_work_order(
    actor: AuthenticatedCitizen,
    work_order_id: uuid.UUID,
    payload: AssignWorkOrderContractorRequest,
    settings: Settings,
) -> WorkOrderItem:
    """Assign an eligible contractor & sync Group 2 schedule + Group 3 assignment record."""
    now = datetime.now(UTC)
    if payload.visit_window_end <= payload.visit_window_start:
        raise HTTPException(
            status_code=422, detail="visit_window_end must be strictly after visit_window_start."
        )
    res_dl = (
        payload.resolution_deadline
        if payload.resolution_deadline.tzinfo
        else payload.resolution_deadline.replace(tzinfo=UTC)
    )
    conf_dl = payload.confirmation_deadline or (now + timedelta(hours=12))
    if conf_dl.tzinfo is None:
        conf_dl = conf_dl.replace(tzinfo=UTC)

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        cur = conn.execute(
            """
            SELECT wo.id, wo.work_order_number, wo.grievance_id, wo.department_id,
                   wo.jurisdiction_id, wo.status, wo.work_instructions,
                   wo.field_visit_schedule_id, wo.contractor_assignment_id,
                   wo.contractor_contact_id, wo.version
            FROM app.work_orders wo
            WHERE wo.id = %s
            FOR UPDATE OF wo;
            """,
            (work_order_id,),
        ).fetchone()
        if cur is None:
            raise HTTPException(status_code=404, detail="Work order not found.")
        (
            wo_id,
            wo_num,
            g_id,
            dept_id,
            jur_id,
            cur_st,
            old_inst,
            old_sched_id,
            old_assign_id,
            prev_con_id,
        ) = cur[:10]
        cur_version = int(cur[10]) if len(cur) > 10 and cur[10] is not None else 1
        actor_role = _authorize_department(conn, actor.user_id, dept_id, jur_id)

        if payload.expected_version is not None and cur_version != payload.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Concurrent update conflict on {wo_num}: expected version "
                    f"{payload.expected_version}, found {cur_version}."
                ),
            )

        if payload.idempotency_key and hasattr(conn, "pgconn"):
            existing_evt = conn.execute(
                """
                SELECT work_order_id
                FROM app.work_order_domain_events
                WHERE idempotency_key = %s;
                """,
                (f"assign_wo:{payload.idempotency_key.strip()}",),
            ).fetchone()
            if existing_evt is not None:
                loaded_dup = conn.execute(
                    f"{_WORK_ORDER_SELECT_SQL} WHERE wo.id = %s;",
                    (wo_id,),
                ).fetchall()
                return _hydrate_work_orders(conn, loaded_dup)[0]

        if str(cur_st) not in {"DRAFT", "READY_FOR_ASSIGNMENT", "REJECTED", "ON_HOLD"}:
            raise HTTPException(
                status_code=409,
                detail=(f"Cannot assign work order in status {cur_st}; use Reassign instead."),
            )

        con_id, con_name, _em, _ph = _validate_and_load_eligible_contractor(
            conn,
            contractor_contact_id=payload.contractor_contact_id,
            department_id=dept_id,
            visit_date=payload.visit_date,
            window_start=payload.visit_window_start,
            window_end=payload.visit_window_end,
        )
        inst = (payload.work_instructions or old_inst).strip()

        sched_id, assign_id = _sync_schedule_and_assignment_in_tx(
            conn,
            actor_user_id=actor.user_id,
            actor_role=actor_role,
            grievance_id=g_id,
            department_id=dept_id,
            contractor_contact_id=con_id,
            work_instructions=inst,
            visit_date=payload.visit_date,
            visit_window_start=payload.visit_window_start,
            visit_window_end=payload.visit_window_end,
            resolution_deadline=res_dl,
            confirmation_deadline=conf_dl,
            await_confirmation=payload.await_confirmation,
            existing_schedule_id=old_sched_id,
            existing_assignment_id=old_assign_id,
            schedule_action="SCHEDULED",
            note=payload.note.strip() or f"Assigned to {con_name}",
            max_call_retries=settings.contractor_call_max_retries,
        )

        # IMPORTANT (P0): Client-supplied `waiver_policy_authorized` is NEVER trusted as policy
        # authority. Until Dev A's active EffectivePolicyDecision exposes a server-side waiver
        # permission rule, fail closed on waiver requests so no caller can self-authorize.
        confirmation_waived = not payload.await_confirmation
        waiver_reason: str | None = None
        waiver_at_iso: str | None = None
        if confirmation_waived:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "WAIVER_POLICY_UNAVAILABLE: Server-side effective policy does not authorize "
                    "confirmation waivers yet. Client-supplied waiver flags are ignored."
                ),
            )
        target_st: WorkOrderStatus = (
            "AWAITING_CONFIRMATION" if payload.await_confirmation else "ASSIGNED"
        )
        conn.execute(
            """
            UPDATE app.work_orders
            SET contractor_contact_id = %s,
                field_visit_schedule_id = %s,
                contractor_assignment_id = %s,
                assigned_by_officer_id = %s,
                status = %s,
                work_instructions = %s,
                visit_date = %s,
                visit_window_start = %s,
                visit_window_end = %s,
                confirmation_deadline = %s,
                resolution_deadline = %s,
                version = version + 1,
                updated_at = now()
            WHERE id = %s;
            """,
            (
                con_id,
                sched_id,
                assign_id,
                actor.user_id,
                target_st,
                inst,
                payload.visit_date,
                payload.visit_window_start,
                payload.visit_window_end,
                conf_dl,
                res_dl,
                wo_id,
            ),
        )

        _append_work_order_history(
            conn,
            work_order_id=wo_id,
            grievance_id=g_id,
            event_type="CONTRACTOR_ASSIGNED",
            from_status=str(cur_st),
            to_status=target_st,
            previous_contractor_id=prev_con_id,
            new_contractor_id=con_id,
            actor_user_id=actor.user_id,
            actor_role=actor_role,
            reason=(
                f"CONFIRMATION_WAIVED: {waiver_reason}"
                if confirmation_waived
                else (payload.note.strip() or f"Assigned contractor {con_name}.")
            ),
        )

        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=g_id,
                actor_user_id=actor.user_id,
                actor_kind=staff_actor_kind(actor_role),
                action=(
                    "work_order.confirmation_waived"
                    if confirmation_waived
                    else "work_order.contractor_assigned"
                ),
                target_table="app.work_orders",
                target_id=str(wo_id),
                safe_metadata={
                    "work_order_number": wo_num,
                    "contractor_contact_id": str(con_id),
                    "new_status": target_st,
                    "confirmation_waived": confirmation_waived,
                    "contractor_acknowledged": False,
                    **(
                        {
                            "waiver_reason": waiver_reason,
                            "waiver_actor_id": str(actor.user_id),
                            "waiver_at": waiver_at_iso,
                        }
                        if confirmation_waived
                        else {}
                    ),
                },
            ),
        )

        corr_id = (payload.correlation_id or "").strip() or str(wo_id)
        idem_prefix = (
            f"assign_wo:{payload.idempotency_key.strip()}"
            if payload.idempotency_key
            else f"assign:{assign_id}:created"
        )
        publish_work_order_domain_event(
            conn,
            event_type="contractor.assignment.created",
            work_order_id=wo_id,
            work_order_number=wo_num,
            assignment_id=assign_id,
            grievance_id=g_id,
            department_id=dept_id,
            contractor_contact_id=con_id,
            correlation_id=corr_id,
            idempotency_key=idem_prefix,
            delivery_status="PENDING_DISPATCH",
            contractor_response=None,
            payload={
                "status": target_st,
                "visit_date": payload.visit_date.isoformat(),
                "visit_window_start": payload.visit_window_start.isoformat(),
                "visit_window_end": payload.visit_window_end.isoformat(),
                "await_confirmation": payload.await_confirmation,
                "confirmation_waived": confirmation_waived,
                "contractor_acknowledged": False,
                **(
                    {
                        "waiver_reason": waiver_reason,
                        "waiver_actor_id": str(actor.user_id),
                        "waiver_at": waiver_at_iso,
                    }
                    if confirmation_waived
                    else {}
                ),
            },
        )
        if payload.await_confirmation:
            publish_work_order_domain_event(
                conn,
                event_type="contractor.acknowledgement.requested",
                work_order_id=wo_id,
                work_order_number=wo_num,
                assignment_id=assign_id,
                grievance_id=g_id,
                department_id=dept_id,
                contractor_contact_id=con_id,
                correlation_id=corr_id,
                idempotency_key=f"ack_req:{assign_id}",
                delivery_status="PENDING_DISPATCH",
                contractor_response="AWAITING_CONFIRMATION",
                payload={"confirmation_deadline": conf_dl.isoformat()},
            )

        loaded = conn.execute(
            f"{_WORK_ORDER_SELECT_SQL} WHERE wo.id = %s;",
            (wo_id,),
        ).fetchall()
        return _hydrate_work_orders(conn, loaded)[0]


def transition_work_order_status(
    actor: AuthenticatedCitizen,
    work_order_id: uuid.UUID,
    payload: TransitionWorkOrderStatusRequest,
    settings: Settings,
) -> WorkOrderItem:
    """Validate and commit an explicit Work Order lifecycle transition with full audit history."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        cur = conn.execute(
            """
            SELECT id, work_order_number, grievance_id, department_id, jurisdiction_id,
                   status, contractor_assignment_id, field_visit_schedule_id, version
            FROM app.work_orders
            WHERE id = %s
            FOR UPDATE;
            """,
            (work_order_id,),
        ).fetchone()
        if cur is None:
            raise HTTPException(status_code=404, detail="Work order not found.")
        (
            wo_id,
            wo_num,
            g_id,
            dept_id,
            jur_id,
            cur_st_raw,
            assign_id,
            sched_id,
        ) = cur[:8]
        cur_version = int(cur[8]) if len(cur) > 8 and cur[8] is not None else 1
        actor_role = _authorize_department(conn, actor.user_id, dept_id, jur_id)
        if payload.expected_version is not None and cur_version != payload.expected_version:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Concurrent update conflict on {wo_num}: expected version "
                    f"{payload.expected_version}, found {cur_version}."
                ),
            )
        cur_st: WorkOrderStatus = cur_st_raw

        allowed = WORK_ORDER_ALLOWED_TRANSITIONS.get(cur_st, set())
        if payload.to_status not in allowed:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Invalid work order transition {cur_st} -> {payload.to_status}. "
                    f"Allowed next states: {', '.join(sorted(allowed)) or 'None (terminal)'}."
                ),
            )

        reason = payload.reason.strip()
        if payload.to_status in {"CANCELLED", "REJECTED"} and len(reason) < 5:
            raise HTTPException(
                status_code=422,
                detail=f"Reason of at least 5 characters is required for {payload.to_status}.",
            )

        if payload.to_status == "COMPLETED" and assign_id is not None:
            unverified = conn.execute(
                """
                SELECT COUNT(*)
                FROM app.contractor_completion_evidence
                WHERE assignment_id = %s AND verification_status = 'PENDING_REVIEW';
                """,
                (assign_id,),
            ).fetchone()
            if unverified and int(unverified[0]) > 0:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Pending contractor completion evidence must be verified & approved "
                        "through officer verification before completing this work order."
                    ),
                )

        ts_clauses: list[str] = ["status = %s", "version = version + 1", "updated_at = now()"]
        params: list[Any] = [payload.to_status]
        if payload.to_status == "ACCEPTED":
            ts_clauses.append("accepted_at = COALESCE(accepted_at, now())")
        elif payload.to_status == "IN_PROGRESS":
            ts_clauses.append("started_at = COALESCE(started_at, now())")
        elif payload.to_status == "COMPLETION_SUBMITTED":
            ts_clauses.append("completion_submitted_at = COALESCE(completion_submitted_at, now())")
        elif payload.to_status == "COMPLETED":
            ts_clauses.append("completed_at = COALESCE(completed_at, now())")
        elif payload.to_status == "CANCELLED":
            ts_clauses.extend(
                [
                    "cancelled_at = COALESCE(cancelled_at, now())",
                    "cancellation_reason = %s",
                ]
            )
            params.append(reason)

        params.append(wo_id)
        conn.execute(
            f"UPDATE app.work_orders SET {', '.join(ts_clauses)} WHERE id = %s;",
            tuple(params),
        )

        # Keep synced Group 3 assignment & Group 2 schedule aligned on direct status updates
        if assign_id is not None:
            a_map = {
                "ACCEPTED": "ACCEPTED",
                "REJECTED": "REJECTED",
                "IN_PROGRESS": "IN_PROGRESS",
                "COMPLETION_SUBMITTED": "COMPLETED",
                "COMPLETED": "COMPLETED",
                "CANCELLED": "CANCELLED",
            }.get(payload.to_status)
            if a_map:
                conn.execute(
                    """
                    UPDATE app.contractor_assignments
                    SET assignment_status = %s, updated_at = now()
                    WHERE id = %s AND assignment_status NOT IN ('REASSIGNED', 'CANCELLED');
                    """,
                    (a_map, assign_id),
                )
        if sched_id is not None and payload.to_status in {"COMPLETED", "CANCELLED"}:
            conn.execute(
                """
                UPDATE app.field_visit_schedules
                SET schedule_status = %s, updated_at = now()
                WHERE id = %s;
                """,
                ("COMPLETED" if payload.to_status == "COMPLETED" else "CANCELLED", sched_id),
            )

        _append_work_order_history(
            conn,
            work_order_id=wo_id,
            grievance_id=g_id,
            event_type="STATUS_CHANGED",
            from_status=cur_st,
            to_status=payload.to_status,
            actor_user_id=actor.user_id,
            actor_role=actor_role,
            reason=reason or f"Transitioned to {payload.to_status}",
        )

        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=g_id,
                actor_user_id=actor.user_id,
                actor_kind=staff_actor_kind(actor_role),
                action="work_order.status_transitioned",
                target_table="app.work_orders",
                target_id=str(wo_id),
                safe_metadata={
                    "work_order_number": wo_num,
                    "from_status": cur_st,
                    "to_status": payload.to_status,
                    "reason": reason[:200],
                },
            ),
        )

        publish_work_order_domain_event(
            conn,
            event_type=(
                "contractor.assignment.timeout"
                if payload.to_status == "OVERDUE"
                else "contractor.assignment.updated"
            ),
            work_order_id=wo_id,
            work_order_number=wo_num,
            assignment_id=assign_id,
            grievance_id=g_id,
            department_id=dept_id,
            contractor_contact_id=None,
            correlation_id=(payload.correlation_id or "").strip() or str(wo_id),
            idempotency_key=f"transition:{wo_id}:{cur_st}:{payload.to_status}",
            contractor_response=payload.to_status,
            payload={"from_status": cur_st, "to_status": payload.to_status, "reason": reason[:300]},
        )

        loaded = conn.execute(
            f"{_WORK_ORDER_SELECT_SQL} WHERE wo.id = %s;",
            (wo_id,),
        ).fetchall()
        return _hydrate_work_orders(conn, loaded)[0]


def reassign_work_order(
    actor: AuthenticatedCitizen,
    work_order_id: uuid.UUID,
    payload: ReassignWorkOrderRequest,
    settings: Settings,
) -> WorkOrderItem:
    """Mark superseded work order REASSIGNED & create linked replacement with preserved history."""
    now = datetime.now(UTC)
    reason = payload.reason.strip()
    if len(reason) < 5:
        raise HTTPException(
            status_code=422, detail="Mandatory reassignment reason (min 5 chars) is required."
        )

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        prev = conn.execute(
            """
            SELECT wo.id, wo.work_order_number, wo.grievance_id, wo.department_id,
                   wo.jurisdiction_id, wo.contractor_contact_id,
                   wo.field_visit_schedule_id, wo.contractor_assignment_id,
                   wo.status, wo.priority, wo.title, wo.issue_description,
                   wo.location_label, wo.service_category,
                   COALESCE(wo.required_skills, '{}'::text[]), wo.work_instructions,
                   wo.visit_date, wo.visit_window_start, wo.visit_window_end,
                   wo.confirmation_deadline, wo.resolution_deadline
            FROM app.work_orders wo
            WHERE wo.id = %s
            FOR UPDATE OF wo;
            """,
            (work_order_id,),
        ).fetchone()
        if prev is None:
            raise HTTPException(status_code=404, detail="Work order not found.")
        (
            prev_id,
            prev_num,
            g_id,
            dept_id,
            jur_id,
            old_con_id,
            old_sched_id,
            old_assign_id,
            prev_status,
            prio,
            title,
            desc,
            loc_label,
            svc_cat,
            req_skills,
            old_inst,
            old_vdate,
            old_ws,
            old_we,
            old_conf_dl,
            old_res_dl,
        ) = prev
        actor_role = _authorize_department(conn, actor.user_id, dept_id, jur_id)

        if "REASSIGNED" not in WORK_ORDER_ALLOWED_TRANSITIONS.get(prev_status, set()):
            raise HTTPException(
                status_code=409,
                detail=f"Cannot reassign work order in status {prev_status}.",
            )
        if old_con_id is not None and payload.new_contractor_contact_id == old_con_id:
            raise HTTPException(
                status_code=422,
                detail="Select a different eligible contractor when reassigning.",
            )

        v_date = payload.visit_date or old_vdate or (now + timedelta(days=1)).date()
        ws = payload.visit_window_start or old_ws or time(10, 0)
        we = payload.visit_window_end or old_we or time(13, 0)
        if we <= ws:
            raise HTTPException(
                status_code=422,
                detail="visit_window_end must be strictly after visit_window_start.",
            )
        res_dl = payload.resolution_deadline or old_res_dl or (now + timedelta(hours=48))
        conf_dl = payload.confirmation_deadline or old_conf_dl or (now + timedelta(hours=12))
        if res_dl.tzinfo is None:
            res_dl = res_dl.replace(tzinfo=UTC)
        if conf_dl.tzinfo is None:
            conf_dl = conf_dl.replace(tzinfo=UTC)

        new_con_id, new_con_name, _em, _ph = _validate_and_load_eligible_contractor(
            conn,
            contractor_contact_id=payload.new_contractor_contact_id,
            department_id=dept_id,
            visit_date=v_date,
            window_start=ws,
            window_end=we,
        )
        inst = (payload.work_instructions or old_inst).strip()

        # Mark old work order terminal REASSIGNED BEFORE creating replacement
        # so partial unique index passes cleanly
        conn.execute(
            """
            UPDATE app.work_orders
            SET status = 'REASSIGNED',
                reassignment_reason = %s,
                version = version + 1,
                updated_at = now()
            WHERE id = %s;
            """,
            (reason, prev_id),
        )
        _append_work_order_history(
            conn,
            work_order_id=prev_id,
            grievance_id=g_id,
            event_type="CONTRACTOR_REASSIGNED",
            from_status=str(prev_status),
            to_status="REASSIGNED",
            previous_contractor_id=old_con_id,
            new_contractor_id=new_con_id,
            actor_user_id=actor.user_id,
            actor_role=actor_role,
            reason=reason,
        )

        new_sched_id, new_assign_id = _sync_schedule_and_assignment_in_tx(
            conn,
            actor_user_id=actor.user_id,
            actor_role=actor_role,
            grievance_id=g_id,
            department_id=dept_id,
            contractor_contact_id=new_con_id,
            work_instructions=inst,
            visit_date=v_date,
            visit_window_start=ws,
            visit_window_end=we,
            resolution_deadline=res_dl,
            confirmation_deadline=conf_dl,
            await_confirmation=True,
            existing_schedule_id=old_sched_id,
            existing_assignment_id=old_assign_id,
            schedule_action="REASSIGNED",
            note=f"Reassigned from {prev_num}: {reason}",
            max_call_retries=settings.contractor_call_max_retries,
        )

        new_num = _generate_work_order_number()
        new_row = conn.execute(
            """
            INSERT INTO app.work_orders (
                work_order_number, grievance_id, department_id, jurisdiction_id,
                contractor_contact_id, field_visit_schedule_id,
                contractor_assignment_id, created_by_officer_id,
                assigned_by_officer_id, status, priority, title,
                issue_description, location_label, service_category,
                required_skills, work_instructions, visit_date,
                visit_window_start, visit_window_end,
                confirmation_deadline, resolution_deadline,
                reassigned_from_id, reassignment_reason
            )
            VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, 'AWAITING_CONFIRMATION',
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
            )
            RETURNING id;
            """,
            (
                new_num,
                g_id,
                dept_id,
                jur_id,
                new_con_id,
                new_sched_id,
                new_assign_id,
                actor.user_id,
                actor.user_id,
                prio,
                title,
                desc,
                loc_label,
                svc_cat,
                req_skills,
                inst,
                v_date,
                ws,
                we,
                conf_dl,
                res_dl,
                prev_id,
                reason,
            ),
        ).fetchone()
        assert new_row is not None
        new_wo_id = new_row[0]

        _append_work_order_history(
            conn,
            work_order_id=new_wo_id,
            grievance_id=g_id,
            event_type="CREATED",
            from_status=None,
            to_status="AWAITING_CONFIRMATION",
            previous_contractor_id=old_con_id,
            new_contractor_id=new_con_id,
            actor_user_id=actor.user_id,
            actor_role=actor_role,
            reason=f"Replacement work order reassigned to {new_con_name}: {reason}",
        )

        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=g_id,
                actor_user_id=actor.user_id,
                actor_kind=staff_actor_kind(actor_role),
                action="work_order.reassigned",
                target_table="app.work_orders",
                target_id=str(new_wo_id),
                safe_metadata={
                    "previous_work_order_id": str(prev_id),
                    "previous_work_order_number": prev_num,
                    "new_work_order_number": new_num,
                    "new_contractor_id": str(new_con_id),
                    "reason": reason[:200],
                },
            ),
        )

        corr_id = (payload.correlation_id or "").strip() or str(new_wo_id)
        publish_work_order_domain_event(
            conn,
            event_type="contractor.assignment.updated",
            work_order_id=new_wo_id,
            work_order_number=new_num,
            assignment_id=new_assign_id,
            grievance_id=g_id,
            department_id=dept_id,
            contractor_contact_id=new_con_id,
            correlation_id=corr_id,
            idempotency_key=f"reassign:{prev_id}:{new_wo_id}",
            delivery_status="PENDING_DISPATCH",
            contractor_response="AWAITING_CONFIRMATION",
            payload={
                "previous_work_order_id": str(prev_id),
                "previous_contractor_id": str(old_con_id) if old_con_id else None,
                "new_contractor_id": str(new_con_id),
                "reason": reason[:300],
            },
        )
        publish_work_order_domain_event(
            conn,
            event_type="contractor.acknowledgement.requested",
            work_order_id=new_wo_id,
            work_order_number=new_num,
            assignment_id=new_assign_id,
            grievance_id=g_id,
            department_id=dept_id,
            contractor_contact_id=new_con_id,
            correlation_id=corr_id,
            idempotency_key=f"ack_req:{new_assign_id}",
            delivery_status="PENDING_DISPATCH",
            contractor_response="AWAITING_CONFIRMATION",
            payload={"confirmation_deadline": conf_dl.isoformat()},
        )

        loaded = conn.execute(
            f"{_WORK_ORDER_SELECT_SQL} WHERE wo.id = %s;",
            (new_wo_id,),
        ).fetchall()
        return _hydrate_work_orders(conn, loaded)[0]


def get_suitable_contractors(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    department_id: uuid.UUID,
    grievance_ref_or_id: str | None = None,
    visit_date: date | None = None,
    visit_window_start: time | None = None,
    visit_window_end: time | None = None,
) -> list[ContractorSuitabilityItem]:
    """Rank suitable contractors by department, jurisdiction, skills, capacity, conflict & score."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _authorize_department(conn, actor.user_id, department_id)

        g_jur_id: uuid.UUID | None = None
        g_loc = ""
        g_cat = ""
        if grievance_ref_or_id and grievance_ref_or_id.strip():
            wc, lv = _lookup_grievance_filter(grievance_ref_or_id)
            gr = conn.execute(
                f"""
                SELECT g.jurisdiction_id, COALESCE(g.broad_locality, ''),
                       COALESCE(cm.category_name, ''), COALESCE(cm.category_id, '')
                FROM app.grievances g
                LEFT JOIN app.category_master cm ON cm.category_id = g.category_id
                WHERE {wc};
                """,
                (lv,),
            ).fetchone()
            if gr:
                g_jur_id, g_loc, g_cat, _g_cat_id = gr[0], str(gr[1]), str(gr[2]), str(gr[3])

        c_rows = conn.execute(
            f"""
            {_CONTRACTOR_SELECT_SQL}
            WHERE fc.department_id = %s
            ORDER BY fc.is_active DESC, fc.full_name ASC;
            """,
            (department_id,),
        ).fetchall()
        contractors = _hydrate_contractors(conn, c_rows)

        conflicted_ids: set[uuid.UUID] = set()
        if visit_date and visit_window_start and visit_window_end:
            for cr in conn.execute(
                """
                SELECT DISTINCT contractor_contact_id
                FROM app.field_visit_schedules
                WHERE department_id = %s
                  AND scheduled_date = %s
                  AND contractor_contact_id IS NOT NULL
                  AND schedule_status IN ('SCHEDULED', 'RESCHEDULED')
                  AND time_window_start < %s
                  AND time_window_end > %s;
                """,
                (department_id, visit_date, visit_window_end, visit_window_start),
            ).fetchall():
                conflicted_ids.add(cr[0])

        perf = _compute_performance_map(conn, [department_id])

    ranked: list[ContractorSuitabilityItem] = []
    loc_low = g_loc.lower()
    cat_low = g_cat.lower()

    for c in contractors:
        blockers = list(c.eligibility_blockers)
        sched_conflict = c.id in conflicted_ids
        if sched_conflict:
            blockers.append(f"Overlapping visit schedule on {visit_date}")

        eligible = len(blockers) == 0
        score = 50
        reasons: list[str] = ["Same department authorized"]

        if c.availability_status == "AVAILABLE" and c.is_active:
            score += 15
            reasons.append("Active & marked AVAILABLE")
        if g_jur_id and c.jurisdiction_id == g_jur_id:
            score += 20
            reasons.append("Matches exact jurisdiction")
        elif loc_low and (
            (c.zone_or_ward and c.zone_or_ward.lower() in loc_low)
            or (c.jurisdiction_label and c.jurisdiction_label.lower() in loc_low)
        ):
            score += 12
            reasons.append("Covers grievance locality/ward")

        if cat_low and any(
            cat_low in tag.lower() or tag.lower() in cat_low
            for tag in [*c.service_categories, *c.skills]
        ):
            score += 15
            reasons.append("Service category / skill match")

        # Lower workload gets mild boost
        score += max(0, 10 - int(c.capacity_utilization_pct / 10))
        perf_item = perf.get(c.id)
        rel_score = perf_item.reliability_score if perf_item else None
        if rel_score is not None:
            score += int((rel_score - 50) * 0.2)

        if not eligible:
            score = max(0, score - 60)

        ranked.append(
            ContractorSuitabilityItem(
                contractor=c,
                suitability_score=max(0, min(100, score)),
                eligible=eligible,
                schedule_conflict=sched_conflict,
                match_reasons=reasons,
                blocking_reasons=blockers,
                reliability_score=rel_score,
            )
        )

    ranked.sort(key=lambda x: (not x.eligible, -x.suitability_score, x.contractor.full_name))
    return ranked


def _compute_performance_map(
    conn: Connection[Any],
    dept_ids: list[uuid.UUID],
) -> dict[uuid.UUID, ContractorPerformanceItem]:
    if not dept_ids:
        return {}
    rows = conn.execute(
        """
        SELECT
            fc.id,
            COALESCE(fc.full_name, 'Unnamed Contractor'),
            fc.department_id,
            d.department_name,
            fc.field_team,
            fc.is_active,
            COALESCE(fc.availability_status, 'AVAILABLE'),
            COUNT(wo.id) AS total_assigned,
            COUNT(wo.id) FILTER (
                WHERE wo.accepted_at IS NOT NULL
                   OR wo.status IN ('ACCEPTED', 'IN_PROGRESS', 'COMPLETION_SUBMITTED', 'COMPLETED')
            ) AS accepted_count,
            COUNT(wo.id) FILTER (WHERE wo.status = 'REJECTED') AS rejected_count,
            COUNT(wo.id) FILTER (WHERE wo.status = 'COMPLETED') AS completed_count,
            COUNT(wo.id) FILTER (
                WHERE wo.status = 'OVERDUE'
                   OR (
                       wo.resolution_deadline IS NOT NULL
                       AND wo.status NOT IN ('COMPLETED', 'CANCELLED', 'REASSIGNED')
                       AND wo.resolution_deadline < now()
                   )
                   OR (
                       wo.status = 'COMPLETED'
                       AND wo.completed_at IS NOT NULL
                       AND wo.resolution_deadline IS NOT NULL
                       AND wo.completed_at > wo.resolution_deadline
                   )
            ) AS overdue_count,
            COUNT(wo.id) FILTER (WHERE wo.status = 'REASSIGNED') AS reassigned_count,
            AVG(
                EXTRACT(EPOCH FROM (wo.completed_at - wo.created_at)) / 3600.0
            ) FILTER (WHERE wo.status = 'COMPLETED' AND wo.completed_at IS NOT NULL) AS avg_hrs,
            COUNT(wo.id) FILTER (
                WHERE wo.status = 'COMPLETED'
                  AND (wo.resolution_deadline IS NULL OR wo.completed_at <= wo.resolution_deadline)
            ) AS on_time_completed
        FROM app.field_contacts fc
        JOIN app.departments d ON d.id = fc.department_id
        LEFT JOIN app.work_orders wo ON wo.contractor_contact_id = fc.id
        WHERE fc.department_id = ANY(%s)
        GROUP BY fc.id, fc.full_name, fc.department_id, d.department_name,
                 fc.field_team, fc.is_active, fc.availability_status
        ORDER BY fc.full_name ASC;
        """,
        (dept_ids,),
    ).fetchall()

    out: dict[uuid.UUID, ContractorPerformanceItem] = {}
    for r in rows:
        cid = r[0]
        total = int(r[7] or 0)
        acc = int(r[8] or 0)
        rej = int(r[9] or 0)
        comp = int(r[10] or 0)
        ovd = int(r[11] or 0)
        reasg = int(r[12] or 0)
        avg_hrs = round(float(r[13]), 2) if r[13] is not None else None
        on_time_cnt = int(r[14] or 0)

        on_time_pct = round((on_time_cnt / comp) * 100.0, 1) if comp > 0 else None
        reasg_pct = round((reasg / total) * 100.0, 1) if total > 0 else None

        outcomes = comp + rej + reasg + ovd
        rel_score: float | None = None
        data_status: Literal["SUFFICIENT_DATA", "INSUFFICIENT_HISTORY"] = "INSUFFICIENT_HISTORY"
        if total > 0 and (comp > 0 or outcomes > 0):
            data_status = "SUFFICIENT_DATA"
            acc_rate = (acc / total) * 100.0
            ontime_component = on_time_pct if on_time_pct is not None else acc_rate
            penalty = min(
                40.0,
                (rej / total) * 35.0 + (reasg / total) * 25.0 + (ovd / total) * 20.0,
            )
            raw_score = 0.65 * ontime_component + 0.35 * acc_rate - penalty
            rel_score = round(max(0.0, min(100.0, raw_score)), 1)

        out[cid] = ContractorPerformanceItem(
            contractor_id=cid,
            contractor_name=str(r[1]),
            department_id=r[2],
            department_name=str(r[3]),
            field_team=r[4],
            is_active=bool(r[5]),
            availability_status=r[6] or "AVAILABLE",
            total_assigned=total,
            accepted_count=acc,
            rejected_count=rej,
            completed_count=comp,
            overdue_count=ovd,
            reassigned_count=reasg,
            average_resolution_hours=avg_hrs,
            on_time_completion_rate_pct=on_time_pct,
            reassignment_frequency_pct=reasg_pct,
            reliability_score=rel_score,
            data_status=data_status,
        )
    return out


def get_contractor_performance_metrics(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    department_id: uuid.UUID | None = None,
) -> ContractorPerformanceResponse:
    """Compute real database-backed KPIs and reliability scores for department contractors."""
    now = datetime.now(UTC)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        dept_ids = [s.department_id for s in scopes if s.department_id is not None]
        if department_id is not None and department_id not in dept_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-department performance access denied.",
            )
        target_depts = [department_id] if department_id else dept_ids
        perf_map = _compute_performance_map(conn, target_depts)

    items = sorted(
        perf_map.values(),
        key=lambda x: (
            x.reliability_score is None,
            -(x.reliability_score or 0.0),
            x.contractor_name,
        ),
    )
    return ContractorPerformanceResponse(items=items, generated_at=now)


def get_work_order_detail(
    actor: AuthenticatedCitizen,
    work_order_id: uuid.UUID,
    settings: Settings,
) -> WorkOrderItem:
    """Fetch a single work order and its immutable timeline under officer RLS."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _authorize_dept_row = conn.execute(
            "SELECT department_id, jurisdiction_id FROM app.work_orders WHERE id = %s;",
            (work_order_id,),
        ).fetchone()
        if _authorize_dept_row is None:
            raise HTTPException(status_code=404, detail="Work order not found.")
        _authorize_department(conn, actor.user_id, _authorize_dept_row[0], _authorize_dept_row[1])
        rows = conn.execute(
            f"{_WORK_ORDER_SELECT_SQL} WHERE wo.id = %s;",
            (work_order_id,),
        ).fetchall()
        return _hydrate_work_orders(conn, rows)[0]


def sync_work_order_from_contractor_event(
    conn: Connection[Any],
    *,
    assignment_id: uuid.UUID,
    target_work_order_status: WorkOrderStatus,
    event_type: str,
    reason: str = "",
    actor_user_id: uuid.UUID | None = None,
    actor_role: str = "system",
) -> None:
    """Best-effort sync when Group 2 evidence review or Group 3 assignment updates lifecycle."""
    if not hasattr(conn, "pgconn"):
        return
    try:
        conn.execute("SAVEPOINT g4_wo_sync_sp;")
        row = conn.execute(
            """
            SELECT id, grievance_id, status
            FROM app.work_orders
            WHERE contractor_assignment_id = %s
              AND status NOT IN ('COMPLETED', 'CANCELLED', 'REASSIGNED')
            FOR UPDATE;
            """,
            (assignment_id,),
        ).fetchone()
        if row is None:
            conn.execute("RELEASE SAVEPOINT g4_wo_sync_sp;")
            return
        wo_id, gid, cur_st = row
        if str(cur_st) == target_work_order_status:
            conn.execute("RELEASE SAVEPOINT g4_wo_sync_sp;")
            return

        extra = ""
        if target_work_order_status == "ACCEPTED":
            extra = ", accepted_at = COALESCE(accepted_at, now())"
        elif target_work_order_status == "IN_PROGRESS":
            extra = ", started_at = COALESCE(started_at, now())"
        elif target_work_order_status == "COMPLETION_SUBMITTED":
            extra = ", completion_submitted_at = COALESCE(completion_submitted_at, now())"
        elif target_work_order_status == "COMPLETED":
            extra = ", completed_at = COALESCE(completed_at, now())"

        conn.execute(
            f"""
            UPDATE app.work_orders
            SET status = %s {extra}, version = version + 1, updated_at = now()
            WHERE id = %s;
            """,
            (target_work_order_status, wo_id),
        )
        _append_work_order_history(
            conn,
            work_order_id=wo_id,
            grievance_id=gid,
            event_type=event_type,
            from_status=str(cur_st),
            to_status=target_work_order_status,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            reason=reason,
        )
        wo_meta = conn.execute(
            """
            SELECT work_order_number, department_id, contractor_contact_id
            FROM app.work_orders
            WHERE id = %s;
            """,
            (wo_id,),
        ).fetchone()
        if wo_meta is not None:
            evt_map: dict[WorkOrderStatus, WorkOrderDomainEventType] = {
                "ACCEPTED": "contractor.assignment.accepted",
                "REJECTED": "contractor.assignment.declined",
                "IN_PROGRESS": "contractor.assignment.updated",
                "COMPLETION_SUBMITTED": "contractor.assignment.updated",
                "COMPLETED": "contractor.assignment.updated",
                "OVERDUE": "contractor.assignment.timeout",
            }
            dom_evt = evt_map.get(target_work_order_status)
            if target_work_order_status in {"ACCEPTED", "REJECTED"}:
                publish_work_order_domain_event(
                    conn,
                    event_type="contractor.acknowledgement.received",
                    work_order_id=wo_id,
                    work_order_number=str(wo_meta[0]),
                    assignment_id=assignment_id,
                    grievance_id=gid,
                    department_id=wo_meta[1],
                    contractor_contact_id=wo_meta[2],
                    correlation_id=str(wo_id),
                    idempotency_key=f"ack_recv:{assignment_id}:{target_work_order_status}",
                    contractor_response=target_work_order_status,
                    payload={"reason": reason[:300]},
                )
            if dom_evt is not None:
                publish_work_order_domain_event(
                    conn,
                    event_type=dom_evt,
                    work_order_id=wo_id,
                    work_order_number=str(wo_meta[0]),
                    assignment_id=assignment_id,
                    grievance_id=gid,
                    department_id=wo_meta[1],
                    contractor_contact_id=wo_meta[2],
                    correlation_id=str(wo_id),
                    idempotency_key=f"sync:{assignment_id}:{target_work_order_status}",
                    contractor_response=target_work_order_status,
                    payload={"reason": reason[:300], "event_type": event_type},
                )
        conn.execute("RELEASE SAVEPOINT g4_wo_sync_sp;")
    except Exception:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT g4_wo_sync_sp;")
        except Exception:
            pass


def sweep_overdue_work_orders_system(settings: Settings) -> int:
    """Periodic worker sweep promoting expired non-terminal work orders to OVERDUE."""
    with open_backend_service_transaction(settings) as conn:
        rows = conn.execute(
            """
            SELECT id, work_order_number, grievance_id, department_id,
                   contractor_contact_id, contractor_assignment_id, status
            FROM app.work_orders
            WHERE resolution_deadline IS NOT NULL
              AND resolution_deadline < now()
              AND status NOT IN ('COMPLETED', 'CANCELLED', 'REASSIGNED', 'OVERDUE')
            LIMIT 100
            FOR UPDATE SKIP LOCKED;
            """
        ).fetchall()
        for wo_id, wo_num, gid, dept_id, con_id, asg_id, old_st in rows:
            conn.execute(
                """
                UPDATE app.work_orders
                SET status = 'OVERDUE', version = version + 1, updated_at = now()
                WHERE id = %s;
                """,
                (wo_id,),
            )
            _append_work_order_history(
                conn,
                work_order_id=wo_id,
                grievance_id=gid,
                event_type="OVERDUE_FLAGGED",
                from_status=str(old_st),
                to_status="OVERDUE",
                actor_user_id=None,
                actor_role="system",
                reason="Background sweep: resolution deadline elapsed.",
            )
            publish_work_order_domain_event(
                conn,
                event_type="contractor.assignment.timeout",
                work_order_id=wo_id,
                work_order_number=str(wo_num),
                assignment_id=asg_id,
                grievance_id=gid,
                department_id=dept_id,
                contractor_contact_id=con_id,
                correlation_id=str(wo_id),
                idempotency_key=f"timeout:wo:{wo_id}",
                contractor_response="TIMEOUT",
                payload={"previous_status": str(old_st)},
            )
        return len(rows)


def get_contractor_detail(
    actor: AuthenticatedCitizen,
    contractor_id: uuid.UUID,
    settings: Settings,
) -> ContractorDetailResponse:
    """Return authorized contractor profile, real performance metrics & assignment history."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        rows = conn.execute(
            f"{_CONTRACTOR_SELECT_SQL} WHERE fc.id = %s;",
            (contractor_id,),
        ).fetchall()
        if not rows:
            raise HTTPException(status_code=404, detail="Contractor not found.")
        dept_id = rows[0][1]
        _authorize_department(conn, actor.user_id, dept_id)
        contractor = _hydrate_contractors(conn, rows)[0]
        perf_map = _compute_performance_map(conn, [dept_id])
        wo_rows = conn.execute(
            """
            SELECT wo.id, wo.work_order_number, wo.grievance_id, g.tracking_ref,
                   wo.title, wo.status, wo.priority, wo.visit_date,
                   wo.resolution_deadline, wo.accepted_at, wo.completed_at, wo.created_at
            FROM app.work_orders wo
            JOIN app.grievances g ON g.id = wo.grievance_id
            WHERE wo.contractor_contact_id = %s
            ORDER BY wo.created_at DESC
            LIMIT 40;
            """,
            (contractor_id,),
        ).fetchall()

    return ContractorDetailResponse(
        contractor=contractor,
        performance=perf_map.get(contractor_id),
        recent_work_orders=[
            ContractorAssignmentHistoryItem(
                work_order_id=r[0],
                work_order_number=str(r[1]),
                grievance_id=r[2],
                tracking_ref=str(r[3]),
                title=str(r[4]),
                status=str(r[5]),
                priority=str(r[6]),
                visit_date=r[7],
                resolution_deadline=r[8],
                accepted_at=r[9],
                completed_at=r[10],
                created_at=r[11],
            )
            for r in wo_rows
        ],
    )


def discover_contractors_for_work_order(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    grievance_ref_or_id: str,
    department_id: uuid.UUID | None = None,
    required_skills: list[str] | None = None,
    service_category: str | None = None,
    visit_date: date | None = None,
    visit_window_start: time | None = None,
    visit_window_end: time | None = None,
    max_distance_km: float | None = None,
) -> ContractorDiscoveryResponse:
    """Deterministic multi-factor contractor eligibility & nearest-candidate discovery."""
    now = datetime.now(UTC)
    wc, lv = _lookup_grievance_filter(grievance_ref_or_id)
    req_skills = _clean_tags(required_skills)

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        gr = conn.execute(
            f"""
            SELECT g.id, g.tracking_ref, g.department_id, d.department_name,
                   g.jurisdiction_id, j.name,
                   COALESCE(
                       NULLIF(CONCAT_WS(', ', g.broad_locality, g.broad_taluka, j.name), ''),
                       'Location not specified'
                   ),
                   COALESCE(cm.category_name, ''),
                   COALESCE(g.broad_locality, ''),
                   COALESCE(g.broad_taluka, '')
            FROM app.grievances g
            JOIN app.departments d ON d.id = g.department_id
            LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
            LEFT JOIN app.category_master cm ON cm.category_id = g.category_id
            WHERE {wc};
            """,
            (lv,),
        ).fetchone()
        if gr is None:
            raise HTTPException(
                status_code=404, detail="Grievance not found or outside officer scope."
            )
        (
            g_id,
            tracking_ref,
            g_dept_id,
            dept_name,
            g_jur_id,
            g_jur_name,
            loc_label,
            cat_name,
            g_locality,
            g_taluka,
        ) = gr
        target_dept_id = department_id or g_dept_id
        actor_role = _authorize_department(conn, actor.user_id, target_dept_id, g_jur_id)

        g_lat, g_lon, g_loc_src, g_loc_acc = _resolve_grievance_location_in_tx(conn, g_id)
        location_available = g_lat is not None and g_lon is not None
        loc_unavailable_reason: str | None = (
            None
            if location_available
            else (
                "Verified grievance coordinates are unavailable; "
                "distance calculations cannot be performed and coverage falls back to "
                "jurisdiction/service-area records."
            )
        )

        # Infer work-order skill tags if caller did not override
        wo_skills = list(req_skills)
        wo_cat = (service_category or "").strip() or (str(cat_name).strip() or None)
        if not wo_skills and hasattr(conn, "pgconn"):
            wo_row = conn.execute(
                """
                SELECT required_skills, service_category
                FROM app.work_orders
                WHERE grievance_id = %s
                  AND status NOT IN ('COMPLETED', 'CANCELLED', 'REASSIGNED')
                LIMIT 1;
                """,
                (g_id,),
            ).fetchone()
            if wo_row:
                wo_skills = _clean_tags(list(wo_row[0] or []))
                if not service_category and wo_row[1]:
                    wo_cat = str(wo_row[1]).strip()

        c_rows = conn.execute(
            f"""
            {_CONTRACTOR_SELECT_SQL}
            WHERE fc.department_id = %s
            ORDER BY fc.is_active DESC, fc.full_name ASC;
            """,
            (target_dept_id,),
        ).fetchall()
        contractors = _hydrate_contractors(conn, c_rows)

        conflicted_ids: set[uuid.UUID] = set()
        if visit_date and visit_window_start and visit_window_end:
            for cr in conn.execute(
                """
                SELECT DISTINCT contractor_contact_id
                FROM app.field_visit_schedules
                WHERE department_id = %s
                  AND scheduled_date = %s
                  AND contractor_contact_id IS NOT NULL
                  AND schedule_status IN ('SCHEDULED', 'RESCHEDULED')
                  AND time_window_start < %s
                  AND time_window_end > %s;
                """,
                (target_dept_id, visit_date, visit_window_end, visit_window_start),
            ).fetchall():
                conflicted_ids.add(cr[0])

        perf_map = _compute_performance_map(conn, [target_dept_id])

        loc_tokens = [
            t.lower()
            for t in [str(g_locality or ""), str(g_taluka or ""), str(g_jur_name or "")]
            if t and t.strip()
        ]

        candidates: list[ContractorDiscoveryCandidate] = []
        global_unavail: list[str] = []
        if not location_available:
            global_unavail.append("grievance_coordinates")

        for c in contractors:
            factors: list[ContractorDiscoveryFactor] = []
            reasons: list[str] = []
            blockers: list[str] = []
            unavail: list[str] = []

            # 1. Active + Verified
            if c.is_active and c.verification_status == "VERIFIED":
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="verification_and_active",
                        status="MATCHED",
                        detail="Active directory profile with VERIFIED status.",
                    )
                )
                reasons.append("Verified and active contractor")
            else:
                ver_msg = (
                    "Profile is deactivated"
                    if not c.is_active
                    else f"Verification status is {c.verification_status} (requires VERIFIED)"
                )
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="verification_and_active",
                        status="BLOCKED",
                        detail=ver_msg,
                    )
                )
                blockers.append(ver_msg)

            # 2. Department Scope
            factors.append(
                ContractorDiscoveryFactor(
                    factor="department_scope",
                    status="MATCHED",
                    detail=f"Authorized for {dept_name}.",
                )
            )
            reasons.append("Same department")

            # 3. Required Skill / Service Category (Deterministic: never bypass via proximity!)
            c_tags = [t.lower() for t in [*c.skills, *c.service_categories] if t]
            req_skill_tokens = [s.lower() for s in wo_skills if s and s.strip()]
            cat_token = wo_cat.lower() if wo_cat and wo_cat.strip() else None
            if not req_skill_tokens and not cat_token:
                skill_match: Literal["MATCHED", "MISMATCH", "UNSPECIFIED"] = "UNSPECIFIED"
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="skill_category",
                        status="UNAVAILABLE_DATA",
                        detail="No explicit skill or service category constraint supplied.",
                    )
                )
                unavail.append("required_skill_constraint")
            else:
                if req_skill_tokens:
                    sk_ok = bool(c_tags) and all(
                        any(sk in ct or ct in sk for ct in c_tags) for sk in req_skill_tokens
                    )
                else:
                    assert cat_token is not None
                    sk_ok = bool(c_tags) and any(
                        cat_token in ct or ct in cat_token for ct in c_tags
                    )

                if sk_ok:
                    skill_match = "MATCHED"
                    factors.append(
                        ContractorDiscoveryFactor(
                            factor="skill_category",
                            status="MATCHED",
                            detail="Contractor skills/categories satisfy work requirements.",
                        )
                    )
                    reasons.append("Matches required skill/category")
                else:
                    skill_match = "MISMATCH"
                    sk_msg = (
                        "Missing required skill or service category "
                        f"({', '.join(wo_skills or ([wo_cat] if wo_cat else []))})"
                    )
                    factors.append(
                        ContractorDiscoveryFactor(
                            factor="skill_category",
                            status="MISMATCH",
                            detail=sk_msg,
                        )
                    )
                    blockers.append(sk_msg)

            # 4. Distance calculation (only when both verified endpoints exist)
            dist_km: float | None = None
            dist_status: Literal["COMPUTED", "UNAVAILABLE"] = "UNAVAILABLE"
            if (
                location_available
                and g_lat is not None
                and g_lon is not None
                and c.base_latitude is not None
                and c.base_longitude is not None
            ):
                dist_km = _haversine_km(g_lat, g_lon, c.base_latitude, c.base_longitude)
                dist_status = "COMPUTED"
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="distance",
                        status="MATCHED"
                        if (max_distance_km is None or dist_km <= max_distance_km)
                        else "BLOCKED",
                        detail=f"Great-circle distance: {dist_km:.2f} km from grievance.",
                    )
                )
                reasons.append(f"{dist_km:.2f} km away")
                if max_distance_km is not None and dist_km > max_distance_km:
                    blockers.append(
                        f"Distance {dist_km:.2f} km exceeds filter limit ({max_distance_km:.1f} km)"
                    )
            else:
                why_dist = (
                    "Grievance coordinates unavailable"
                    if not location_available
                    else "Contractor base coordinates unavailable"
                )
                unavail.append("distance_km")
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="distance",
                        status="UNAVAILABLE_DATA",
                        detail=why_dist,
                    )
                )

            # 5. Service Area Coverage Validation
            c_areas = [
                a.lower()
                for a in [
                    *c.service_areas,
                    c.zone_or_ward or "",
                    c.jurisdiction_label or "",
                ]
                if a
            ]
            area_match_flag = False
            area_out_flag = False
            if dist_km is not None and c.service_radius_km is not None:
                if dist_km <= c.service_radius_km:
                    area_match_flag = True
                else:
                    area_out_flag = True
                    blockers.append(
                        f"Outside contractor service radius ({dist_km:.2f} km > "
                        f"{c.service_radius_km:.1f} km)"
                    )
            if g_jur_id and c.jurisdiction_id == g_jur_id and not area_out_flag:
                area_match_flag = True
            elif c_areas and loc_tokens and not area_out_flag:
                if any(ca in lt or lt in ca for ca in c_areas for lt in loc_tokens):
                    area_match_flag = True
                elif not c.jurisdiction_id:
                    area_out_flag = True
                    blockers.append("Contractor service areas do not cover grievance locality/ward")

            if area_out_flag:
                area_status: Literal["MATCHED", "OUT_OF_AREA", "UNAVAILABLE_DATA"] = "OUT_OF_AREA"
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="service_area",
                        status="MISMATCH",
                        detail="Outside configured jurisdiction, ward, or radius coverage.",
                    )
                )
            elif area_match_flag:
                area_status = "MATCHED"
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="service_area",
                        status="MATCHED",
                        detail="Verified jurisdiction / service-area or radius match.",
                    )
                )
                reasons.append("Covers service area")
            else:
                area_status = "UNAVAILABLE_DATA"
                unavail.append("service_area_match")
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="service_area",
                        status="UNAVAILABLE_DATA",
                        detail=(
                            "Service area coverage could not be verified from stored "
                            "jurisdiction/area tags."
                        ),
                    )
                )

            # 6. Availability & Schedule Conflict
            sched_conflict = c.id in conflicted_ids
            if sched_conflict:
                avail_match: Literal["AVAILABLE", "BUSY", "UNAVAILABLE", "SCHEDULE_CONFLICT"] = (
                    "SCHEDULE_CONFLICT"
                )
                blockers.append(f"Overlapping scheduled field visit on {visit_date}")
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="availability_and_schedule",
                        status="BLOCKED",
                        detail=f"Schedule conflict on {visit_date}.",
                    )
                )
            elif c.availability_status in {"ON_LEAVE", "UNAVAILABLE"}:
                avail_match = "UNAVAILABLE"
                blockers.append(f"Availability status is {c.availability_status}")
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="availability_and_schedule",
                        status="BLOCKED",
                        detail=f"Contractor is {c.availability_status}.",
                    )
                )
            elif c.availability_status == "BUSY":
                avail_match = "BUSY"
                blockers.append("Contractor marked BUSY")
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="availability_and_schedule",
                        status="BLOCKED",
                        detail="Contractor is currently marked BUSY.",
                    )
                )
            else:
                avail_match = "AVAILABLE"
                reasons.append("Marked AVAILABLE with no schedule conflict")
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="availability_and_schedule",
                        status="MATCHED",
                        detail="AVAILABLE with no overlapping visit window.",
                    )
                )

            # 7. Workload Capacity
            total_active = c.active_work_orders_count + c.active_assignments_count
            workload_summary = (
                f"{total_active}/{c.max_concurrent_work_orders} active "
                f"({c.capacity_utilization_pct:.0f}%)"
            )
            if c.is_over_capacity:
                blockers.append(
                    f"At concurrent capacity ({total_active}/{c.max_concurrent_work_orders})"
                )
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="workload_capacity",
                        status="BLOCKED",
                        detail=f"At capacity: {workload_summary}.",
                    )
                )
            else:
                reasons.append(f"Capacity open ({workload_summary})")
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="workload_capacity",
                        status="MATCHED",
                        detail=f"Workload within limit: {workload_summary}.",
                    )
                )

            # 8. Performance History (strictly real records)
            perf_item = perf_map.get(c.id)
            rel_score = perf_item.reliability_score if perf_item else None
            if perf_item and perf_item.data_status == "SUFFICIENT_DATA" and rel_score is not None:
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="performance_history",
                        status="ADVISORY",
                        detail=(
                            f"Reliability {rel_score:.1f}/100 across "
                            f"{perf_item.total_assigned} work orders."
                        ),
                    )
                )
                reasons.append(f"Historical reliability {rel_score:.1f}/100")
            else:
                unavail.append("performance_history")
                factors.append(
                    ContractorDiscoveryFactor(
                        factor="performance_history",
                        status="UNAVAILABLE_DATA",
                        detail="Insufficient historical work order records.",
                    )
                )

            eligible = len(blockers) == 0
            score = 40
            if skill_match == "MATCHED":
                score += 20
            if area_match_flag:
                score += 15
            if avail_match == "AVAILABLE":
                score += 10
            if dist_km is not None:
                # Closer contractors score higher, only within eligibility
                score += max(0, int(15 - min(dist_km, 15.0)))
            score += max(0, 10 - int(c.capacity_utilization_pct / 10))
            if rel_score is not None:
                score += int((rel_score - 50) * 0.2)
            if not eligible:
                score = max(0, min(39, score - 50))
            else:
                score = max(40, min(100, score))

            candidates.append(
                ContractorDiscoveryCandidate(
                    contractor=c,
                    eligible=eligible,
                    eligibility_result="ELIGIBLE" if eligible else "INELIGIBLE",
                    suitability_score=score,
                    distance_km=dist_km,
                    distance_status=dist_status,
                    skill_match=skill_match,
                    service_area_match=area_status,
                    availability_match=avail_match,
                    workload_summary=workload_summary,
                    schedule_conflict=sched_conflict,
                    reliability_score=rel_score,
                    matching_explanation=reasons,
                    blocking_reasons=blockers,
                    unavailable_fields=unavail,
                    factors=factors,
                )
            )

        candidates.sort(
            key=lambda x: (
                not x.eligible,
                -x.suitability_score,
                x.distance_km if x.distance_km is not None else 999999.0,
                x.contractor.full_name,
            )
        )
        eligible_candidates = [cand for cand in candidates if cand.eligible]
        recommended_id = eligible_candidates[0].contractor.id if eligible_candidates else None

        discovery_log_id: uuid.UUID | None = None
        if hasattr(conn, "pgconn"):
            try:
                conn.execute("SAVEPOINT g4_disc_log_sp;")
                snapshot = [
                    {
                        "contractor_id": str(c.contractor.id),
                        "eligible": c.eligible,
                        "suitability_score": c.suitability_score,
                        "distance_km": c.distance_km,
                        "skill_match": c.skill_match,
                        "service_area_match": c.service_area_match,
                        "blocking_reasons": c.blocking_reasons,
                    }
                    for c in candidates[:25]
                ]
                d_row = conn.execute(
                    """
                    INSERT INTO app.work_order_discovery_logs (
                        grievance_id, department_id, actor_user_id, location_available,
                        location_source, grievance_latitude, grievance_longitude,
                        total_evaluated, eligible_count, recommended_contractor_id,
                        unavailable_fields, candidates_snapshot
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)
                    RETURNING id;
                    """,
                    (
                        g_id,
                        target_dept_id,
                        actor.user_id,
                        location_available,
                        g_loc_src,
                        g_lat,
                        g_lon,
                        len(candidates),
                        len(eligible_candidates),
                        recommended_id,
                        json.dumps(global_unavail),
                        json.dumps(snapshot),
                    ),
                ).fetchone()
                if d_row:
                    discovery_log_id = d_row[0]
                conn.execute("RELEASE SAVEPOINT g4_disc_log_sp;")
            except Exception:
                try:
                    conn.execute("ROLLBACK TO SAVEPOINT g4_disc_log_sp;")
                except Exception:
                    pass

        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=g_id,
                actor_user_id=actor.user_id,
                actor_kind=staff_actor_kind(actor_role),
                action="work_order.contractor_discovery",
                target_table="app.work_orders",
                target_id=str(g_id),
                safe_metadata={
                    "tracking_ref": str(tracking_ref),
                    "total_evaluated": len(candidates),
                    "eligible_count": len(eligible_candidates),
                    "location_available": location_available,
                    "recommended_contractor_id": str(recommended_id) if recommended_id else None,
                    "discovery_log_id": str(discovery_log_id) if discovery_log_id else None,
                },
            ),
        )

    return ContractorDiscoveryResponse(
        grievance_id=g_id,
        tracking_ref=str(tracking_ref),
        department_id=target_dept_id,
        department_name=str(dept_name),
        jurisdiction_id=g_jur_id,
        jurisdiction_name=str(g_jur_name) if g_jur_name else None,
        location_label=str(loc_label),
        required_service_category=wo_cat,
        required_skills=wo_skills,
        location_available=location_available,
        grievance_latitude=g_lat,
        grievance_longitude=g_lon,
        location_source=g_loc_src,
        location_accuracy_metres=g_loc_acc,
        location_unavailable_reason=loc_unavailable_reason,
        total_evaluated=len(candidates),
        eligible_count=len(eligible_candidates),
        recommended_contractor_id=recommended_id,
        discovery_log_id=discovery_log_id,
        unavailable_fields=global_unavail,
        candidates=candidates,
        evaluated_at=now,
    )


def record_contractor_acknowledgement(
    actor: AuthenticatedCitizen,
    work_order_id: uuid.UUID,
    payload: RecordContractorAcknowledgementRequest,
    settings: Settings,
) -> WorkOrderItem:
    """Record explicit contractor acknowledgement (ACCEPTED/DECLINED) separately from comms."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        cur = conn.execute(
            """
            SELECT wo.id, wo.work_order_number, wo.grievance_id, wo.department_id,
                   wo.jurisdiction_id, wo.status, wo.contractor_contact_id,
                   wo.contractor_assignment_id, wo.field_visit_schedule_id
            FROM app.work_orders wo
            WHERE wo.id = %s
            FOR UPDATE OF wo;
            """,
            (work_order_id,),
        ).fetchone()
        if cur is None:
            raise HTTPException(status_code=404, detail="Work order not found.")
        (
            wo_id,
            wo_num,
            g_id,
            dept_id,
            jur_id,
            cur_st,
            con_id,
            assign_id,
            sched_id,
        ) = cur
        actor_role = _authorize_department(conn, actor.user_id, dept_id, jur_id)

        if str(cur_st) not in {"ASSIGNED", "AWAITING_CONFIRMATION"}:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Cannot record contractor acknowledgement while work order is {cur_st}."
                ),
            )
        target_st: WorkOrderStatus = "ACCEPTED" if payload.decision == "ACCEPTED" else "REJECTED"
        clean_note = (
            payload.note.strip()
            or f"Contractor {payload.decision.lower()} via {payload.channel}."
        )
        if target_st == "REJECTED" and len(clean_note) < 5:
            raise HTTPException(status_code=422, detail="Decline reason (min 5 chars) required.")

        extra_sql = (
            ", accepted_at = COALESCE(accepted_at, now())" if target_st == "ACCEPTED" else ""
        )
        conn.execute(
            f"""
            UPDATE app.work_orders
            SET status = %s {extra_sql}, version = version + 1, updated_at = now()
            WHERE id = %s;
            """,
            (target_st, wo_id),
        )
        if assign_id is not None:
            conn.execute(
                """
                UPDATE app.contractor_assignments
                SET assignment_status = %s,
                    confirmed_at = COALESCE(confirmed_at, now()),
                    confirmation_decision_note = %s,
                    updated_at = now()
                WHERE id = %s;
                """,
                ("ACCEPTED" if target_st == "ACCEPTED" else "REJECTED", clean_note, assign_id),
            )
        if target_st == "REJECTED" and sched_id is not None:
            conn.execute(
                """
                UPDATE app.field_visit_schedules
                SET schedule_status = 'CANCELLED', updated_at = now()
                WHERE id = %s;
                """,
                (sched_id,),
            )

        _append_work_order_history(
            conn,
            work_order_id=wo_id,
            grievance_id=g_id,
            event_type="CONTRACTOR_ACKNOWLEDGEMENT",
            from_status=str(cur_st),
            to_status=target_st,
            new_contractor_id=con_id,
            actor_user_id=actor.user_id,
            actor_role=actor_role,
            reason=clean_note,
        )
        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=g_id,
                actor_user_id=actor.user_id,
                actor_kind=staff_actor_kind(actor_role),
                action=f"work_order.contractor_{payload.decision.lower()}",
                target_table="app.work_orders",
                target_id=str(wo_id),
                safe_metadata={
                    "work_order_number": wo_num,
                    "channel": payload.channel,
                    "decision": payload.decision,
                },
            ),
        )

        corr_id = (payload.correlation_id or "").strip() or str(wo_id)
        publish_work_order_domain_event(
            conn,
            event_type="contractor.acknowledgement.received",
            work_order_id=wo_id,
            work_order_number=wo_num,
            assignment_id=assign_id,
            grievance_id=g_id,
            department_id=dept_id,
            contractor_contact_id=con_id,
            correlation_id=corr_id,
            idempotency_key=f"ack_recv:wo:{wo_id}:{payload.decision}",
            contractor_response=payload.decision,
            payload={"channel": payload.channel, "note": clean_note},
        )
        publish_work_order_domain_event(
            conn,
            event_type=(
                "contractor.assignment.accepted"
                if target_st == "ACCEPTED"
                else "contractor.assignment.declined"
            ),
            work_order_id=wo_id,
            work_order_number=wo_num,
            assignment_id=assign_id,
            grievance_id=g_id,
            department_id=dept_id,
            contractor_contact_id=con_id,
            correlation_id=corr_id,
            idempotency_key=f"ack_outcome:wo:{wo_id}:{payload.decision}",
            contractor_response=payload.decision,
            payload={"channel": payload.channel, "note": clean_note},
        )

        loaded = conn.execute(
            f"{_WORK_ORDER_SELECT_SQL} WHERE wo.id = %s;",
            (wo_id,),
        ).fetchall()
        return _hydrate_work_orders(conn, loaded)[0]


def list_work_order_events(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    work_order_id: uuid.UUID | None = None,
    grievance_ref_or_id: str | None = None,
    correlation_id: str | None = None,
    event_type: str | None = None,
) -> WorkOrderEventsResponse:
    """List Group 4 assignment & acknowledgement domain events for Group 3 / n8n / officers."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        dept_ids = [s.department_id for s in scopes if s.department_id is not None]
        if not dept_ids:
            return WorkOrderEventsResponse()

        filters = ["e.department_id = ANY(%s)"]
        params: list[Any] = [dept_ids]
        if work_order_id is not None:
            filters.append("e.work_order_id = %s")
            params.append(work_order_id)
        if grievance_ref_or_id and grievance_ref_or_id.strip():
            wc, lv = _lookup_grievance_filter(grievance_ref_or_id)
            gr = conn.execute(f"SELECT id FROM app.grievances g WHERE {wc};", (lv,)).fetchone()
            if gr is None:
                return WorkOrderEventsResponse()
            filters.append("e.grievance_id = %s")
            params.append(gr[0])
        if correlation_id and correlation_id.strip():
            filters.append("e.correlation_id = %s")
            params.append(correlation_id.strip())
        if event_type and event_type.strip():
            filters.append("e.event_type = %s")
            params.append(event_type.strip())

        rows = conn.execute(
            f"""
            SELECT e.id, e.event_type, e.work_order_id, e.work_order_number,
                   e.assignment_id, e.grievance_id, e.department_id,
                   e.contractor_contact_id, e.correlation_id, e.idempotency_key,
                   e.delivery_status, e.contractor_response, e.payload, e.occurred_at
            FROM app.work_order_domain_events e
            WHERE {" AND ".join(filters)}
            ORDER BY e.occurred_at DESC
            LIMIT 200;
            """,
            tuple(params),
        ).fetchall()

    return WorkOrderEventsResponse(
        events=[
            WorkOrderDomainEventItem(
                id=r[0],
                event_type=r[1],
                work_order_id=r[2],
                work_order_number=r[3],
                assignment_id=r[4],
                grievance_id=r[5],
                department_id=r[6],
                contractor_contact_id=r[7],
                correlation_id=str(r[8]),
                idempotency_key=r[9],
                delivery_status=r[10],
                contractor_response=r[11],
                payload=dict(r[12]) if isinstance(r[12], dict) else {},
                occurred_at=r[13],
            )
            for r in rows
        ]
    )
