"""Citizen-scoped Live Ward Queue status service (Group 1).

Returns only real database-backed queue position, processing stage, department,
contractor assignment status, expected visit window, and latest progress update.
Never fabricates queue positions, ETAs, or contractor confirmations.
"""

from __future__ import annotations

import uuid
from datetime import datetime

import psycopg.errors
from fastapi import HTTPException, status
from pydantic import BaseModel

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.schemas.citizen import status_to_label

_TERMINAL_STATUSES = frozenset({"RESOLVED", "CLOSED", "CANCELLED"})


class WardQueueStatusResponse(BaseModel):
    grievance_id: str
    tracking_ref: str
    canonical_status: str
    status_label: str
    processing_stage: str
    department_name: str
    taluka_name: str | None = None
    queue_position: int | None = None
    total_in_ward_queue: int | None = None
    queue_available: bool = False
    contractor_status: str | None = None
    expected_visit_window: str | None = None
    latest_update_text: str | None = None
    latest_update_at: datetime | None = None
    sla_due_at: datetime | None = None


def _derive_processing_stage(canonical_status: str, contractor_status: str | None) -> str:
    st = canonical_status.upper()
    if st == "CLOSED":
        return "Closed"
    if st == "RESOLVED":
        return "Resolution recorded — awaiting citizen review"
    if st == "REOPENED":
        return "Reopened for further department review"
    if st == "NEEDS_CLARIFICATION":
        return "Awaiting citizen clarification"
    if contractor_status:
        low = contractor_status.lower()
        if "complete" in low or "evidence" in low:
            return "Completion evidence submitted — pending officer verification"
        if "progress" in low or "started" in low:
            return "Field work in progress"
        if "confirm" in low or "accepted" in low:
            return "Contractor confirmed availability"
        return f"Contractor task: {contractor_status}"
    if st == "IN_PROGRESS":
        return "Department action in progress"
    if st == "ASSIGNED":
        return "Assigned to department officer"
    if st == "UNDER_REVIEW":
        return "Under officer review"
    return "Received and queued for triage"


def get_citizen_ward_queue_status(
    citizen: AuthenticatedCitizen,
    ref_or_id: str,
    settings: Settings,
) -> WardQueueStatusResponse:
    """Return authoritative queue & field-work status for a citizen-owned grievance."""
    key = ref_or_id.strip()
    if not key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Grievance not found.",
        )

    parsed_uuid: uuid.UUID | None = None
    try:
        parsed_uuid = uuid.UUID(key)
    except ValueError:
        parsed_uuid = None

    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        if parsed_uuid is not None:
            row = conn.execute(
                """
                SELECT g.id, g.tracking_ref, g.canonical_status, g.department_id,
                       d.department_name, g.jurisdiction_id, j.name,
                       g.created_at, g.sla_due_at
                FROM app.grievances g
                JOIN app.departments d ON d.id = g.department_id
                LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
                WHERE g.id = %s AND g.citizen_user_id = %s;
                """,
                (parsed_uuid, citizen.user_id),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT g.id, g.tracking_ref, g.canonical_status, g.department_id,
                       d.department_name, g.jurisdiction_id, j.name,
                       g.created_at, g.sla_due_at
                FROM app.grievances g
                JOIN app.departments d ON d.id = g.department_id
                LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
                WHERE g.tracking_ref = %s AND g.citizen_user_id = %s;
                """,
                (key, citizen.user_id),
            ).fetchone()

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found.",
            )

        g_id, tracking_ref, canonical_status, dept_id, dept_name, jur_id, taluka_name, created_at, sla_due_at = row
        status_str = str(canonical_status)

        # Latest real status update from history
        hist_row = conn.execute(
            """
            SELECT safe_note, reason_code, created_at
            FROM app.grievance_status_history
            WHERE grievance_id = %s
            ORDER BY created_at DESC
            LIMIT 1;
            """,
            (g_id,),
        ).fetchone()
        latest_update_text: str | None = None
        latest_update_at: datetime | None = None
        if hist_row is not None:
            note, reason, hist_at = hist_row
            latest_update_text = (str(note).strip() if note else None) or (
                str(reason).replace("_", " ").capitalize() if reason else None
            )
            latest_update_at = hist_at  # type: ignore[assignment]

        # Real queue position only for open grievances with valid department & jurisdiction
        queue_position: int | None = None
        total_in_queue: int | None = None
        queue_available = False
        if (
            status_str.upper() not in _TERMINAL_STATUSES
            and dept_id is not None
            and jur_id is not None
        ):
            try:
                conn.execute("SAVEPOINT sp_queue_count;")
                qrow = conn.execute(
                    """
                    SELECT
                        COUNT(*) FILTER (WHERE created_at <= %s)::int AS pos,
                        COUNT(*)::int AS total
                    FROM app.grievances
                    WHERE department_id = %s
                      AND jurisdiction_id = %s
                      AND UPPER(canonical_status) NOT IN ('RESOLVED', 'CLOSED', 'CANCELLED');
                    """,
                    (created_at, dept_id, jur_id),
                ).fetchone()
                conn.execute("RELEASE SAVEPOINT sp_queue_count;")
                if qrow is not None and qrow[1] and int(qrow[1]) >= 1:
                    pos = int(qrow[0]) if qrow[0] else 1
                    total = int(qrow[1])
                    queue_position = max(1, min(pos, total))
                    total_in_queue = total
                    queue_available = True
            except psycopg.errors.Error:
                conn.execute("ROLLBACK TO SAVEPOINT sp_queue_count;")

        # Optional real field-work / contractor task status (never fabricated)
        contractor_status: str | None = None
        expected_visit_window: str | None = None
        try:
            conn.execute("SAVEPOINT sp_field_task;")
            task_row = conn.execute(
                """
                SELECT status, due_at
                FROM app.field_work_tasks
                WHERE grievance_id = %s
                ORDER BY updated_at DESC
                LIMIT 1;
                """,
                (g_id,),
            ).fetchone()
            conn.execute("RELEASE SAVEPOINT sp_field_task;")
            if task_row is not None:
                t_status, t_due = task_row
                contractor_status = str(t_status).replace("_", " ").capitalize() if t_status else None
                if t_due is not None:
                    expected_visit_window = t_due.strftime("%d %b %Y, %I:%M %p")
        except psycopg.errors.Error:
            conn.execute("ROLLBACK TO SAVEPOINT sp_field_task;")

    return WardQueueStatusResponse(
        grievance_id=str(g_id),
        tracking_ref=str(tracking_ref),
        canonical_status=status_str,
        status_label=status_to_label(status_str),
        processing_stage=_derive_processing_stage(status_str, contractor_status),
        department_name=str(dept_name),
        taluka_name=str(taluka_name) if taluka_name else None,
        queue_position=queue_position,
        total_in_ward_queue=total_in_queue,
        queue_available=queue_available,
        contractor_status=contractor_status,
        expected_visit_window=expected_visit_window,
        latest_update_text=latest_update_text,
        latest_update_at=latest_update_at,
        sla_due_at=sla_due_at,  # type: ignore[arg-type]
    )
