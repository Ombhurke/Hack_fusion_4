"""Database-backed Group 2 Field Work Scheduling, Conflict Detection & Contractor Status Service.

Architecture invariants:
- Reuses existing `app.field_work_tasks`, `app.field_contacts`, and `app.field_work_communications`
  / `app.whatsapp_dispatches` without building any duplicate communication engine.
- Never marks a contractor as Accepted simply because a schedule or task was created;
  contractor response status is strictly derived from persisted communication records.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import HTTPException, status
from psycopg import Connection, errors

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import (
    AuditPersistenceError,
    record_audit_event,
    staff_actor_kind,
)
from app.features.officer_dashboard.service import (
    _lookup_grievance_filter,
    pick_primary_role,
    resolve_staff_scopes,
)
from app.features.officer_scheduling.schemas import (
    CONTRACTOR_RESPONSE_LABELS,
    ContractorResponseStatus,
    CreateFieldVisitScheduleRequest,
    FieldVisitScheduleItem,
    PendingFieldWorkCandidate,
    RescheduleFieldVisitRequest,
    ScheduleConflictItem,
    ScheduleHistoryItem,
    ScheduleWorkspaceResponse,
)
from app.services.officer_queue_service import (
    _build_scope_predicates,
    _load_active_staff_scope,
)
from app.services.officer_workload_service import _privacy_officer_label, scoped_officer_key


def derive_contractor_response_status(
    *,
    schedule_status: str,
    reschedule_count: int,
    has_reassignment_history: bool,
    workflow_state: str | None,
    accepted_at: datetime | None,
    due_at: datetime | None,
    reminders_sent: int,
    max_reminders: int,
    outbound_sent_count: int,
    latest_inbound_interpretation: str | None,
    now_utc: datetime | None = None,
) -> tuple[ContractorResponseStatus, str, str | None]:
    """Deterministically map persisted task & communication rows to contractor response state.

    Never returns ACCEPTED merely because an assignment or schedule exists.
    """
    now = now_utc or datetime.now(UTC)
    if has_reassignment_history and outbound_sent_count == 0 and accepted_at is None:
        return (
            "REASSIGNED",
            CONTRACTOR_RESPONSE_LABELS["REASSIGNED"],
            "Schedule/task was reassigned to a new contractor or officer.",
        )

    if accepted_at is not None or latest_inbound_interpretation in (
        "acknowledgment",
        "work_in_progress",
        "claimed_completion",
    ):
        return (
            "ACCEPTED",
            CONTRACTOR_RESPONSE_LABELS["ACCEPTED"],
            f"Verified inbound response ({latest_inbound_interpretation or 'acknowledged'}).",
        )

    if latest_inbound_interpretation == "unsuccessful_repair" or workflow_state == "BLOCKED":
        return (
            "DECLINED",
            CONTRACTOR_RESPONSE_LABELS["DECLINED"],
            f"Contractor reported inability/block ({latest_inbound_interpretation or 'blocked'}).",
        )

    if has_reassignment_history:
        return (
            "REASSIGNED",
            CONTRACTOR_RESPONSE_LABELS["REASSIGNED"],
            f"Reassigned across {reschedule_count} schedule update(s).",
        )

    if outbound_sent_count > 0:
        aware_due = (
            due_at
            if (due_at is None or due_at.tzinfo is not None)
            else due_at.replace(tzinfo=UTC)
        )
        expired = (aware_due is not None and aware_due < now) or (
            max_reminders > 0 and reminders_sent >= max_reminders
        )
        if expired:
            return (
                "FAILED_TO_RESPOND",
                CONTRACTOR_RESPONSE_LABELS["FAILED_TO_RESPOND"],
                "Response deadline elapsed without inbound contractor confirmation.",
            )
        return (
            "AWAITING_RESPONSE",
            CONTRACTOR_RESPONSE_LABELS["AWAITING_RESPONSE"],
            f"{outbound_sent_count} outbound dispatch(es) sent; awaiting reply.",
        )

    if schedule_status == "CANCELLED":
        return (
            "DECLINED",
            CONTRACTOR_RESPONSE_LABELS["DECLINED"],
            "Visit cancelled prior to dispatch.",
        )

    return (
        "NOT_CONTACTED",
        CONTRACTOR_RESPONSE_LABELS["NOT_CONTACTED"],
        "No outbound dispatch confirmed yet via email or WhatsApp.",
    )


def _check_schedule_conflicts(
    conn: Connection[Any],
    *,
    scheduled_date: date,
    time_window_start: time,
    time_window_end: time,
    assigned_officer_id: uuid.UUID | None,
    contractor_contact_id: uuid.UUID | None,
    exclude_schedule_id: uuid.UUID | None = None,
) -> list[ScheduleConflictItem]:
    if assigned_officer_id is None and contractor_contact_id is None:
        return []

    rows = conn.execute(
        """
        SELECT
            s.id,
            g.tracking_ref,
            s.scheduled_date,
            s.time_window_start,
            s.time_window_end,
            s.assigned_officer_id,
            s.contractor_contact_id
        FROM app.field_visit_schedules s
        JOIN app.grievances g ON g.id = s.grievance_id
        WHERE s.scheduled_date = %s
          AND s.schedule_status IN ('SCHEDULED', 'RESCHEDULED')
          AND (%s::uuid IS NULL OR s.id <> %s::uuid)
          AND s.time_window_start < %s
          AND s.time_window_end > %s
          AND (
              (%s::uuid IS NOT NULL AND s.assigned_officer_id = %s::uuid)
              OR (%s::uuid IS NOT NULL AND s.contractor_contact_id = %s::uuid)
          );
        """,
        (
            scheduled_date,
            exclude_schedule_id,
            exclude_schedule_id,
            time_window_end,
            time_window_start,
            assigned_officer_id,
            assigned_officer_id,
            contractor_contact_id,
            contractor_contact_id,
        ),
    ).fetchall()

    conflicts: list[ScheduleConflictItem] = []
    for r in rows:
        sid, ref, dt, ws, we, r_off, r_con = r
        kind = (
            "CONTRACTOR_OVERLAP"
            if contractor_contact_id is not None and r_con == contractor_contact_id
            else "OFFICER_OVERLAP"
        )
        who = "contractor" if kind == "CONTRACTOR_OVERLAP" else "officer"
        conflicts.append(
            ScheduleConflictItem(
                conflicting_schedule_id=sid,
                conflicting_tracking_ref=str(ref),
                scheduled_date=dt,
                time_window_start=ws,
                time_window_end=we,
                conflict_kind=kind,
                detail=(
                    f"Overlapping {who} visit on {dt.isoformat()} "
                    f"({ws.strftime('%H:%M')}-{we.strftime('%H:%M')}) for {ref}."
                ),
            )
        )
    return conflicts


def _hydrate_schedules(
    conn: Connection[Any],
    actor_user_id: uuid.UUID,
    raw_rows: list[tuple[Any, ...]],
) -> list[FieldVisitScheduleItem]:
    if not raw_rows:
        return []
    now_utc = datetime.now(UTC)
    schedule_ids = [r[0] for r in raw_rows]
    task_ids = [r[11] for r in raw_rows if r[11] is not None]
    grievance_ids = list({r[1] for r in raw_rows})

    history_by_sched: dict[uuid.UUID, list[ScheduleHistoryItem]] = {}
    reassigned_scheds: set[uuid.UUID] = set()
    if isinstance(conn, Connection):
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT g2_sched_hist")
                cur.execute(
                    """
                    SELECT
                        id, schedule_id, action, previous_date, previous_window_start,
                        previous_window_end, new_date, new_window_start, new_window_end,
                        reason, changed_by_user_id, actor_role, created_at
                    FROM app.field_visit_schedule_history
                    WHERE schedule_id = ANY(%s)
                    ORDER BY created_at DESC;
                    """,
                    (schedule_ids,),
                )
                for hr in cur.fetchall():
                    sid = hr[1]
                    if hr[2] == "REASSIGNED":
                        reassigned_scheds.add(sid)
                    history_by_sched.setdefault(sid, []).append(
                        ScheduleHistoryItem(
                            id=hr[0],
                            action=str(hr[2]),
                            previous_date=hr[3],
                            previous_window_start=hr[4],
                            previous_window_end=hr[5],
                            new_date=hr[6],
                            new_window_start=hr[7],
                            new_window_end=hr[8],
                            reason=str(hr[9] or ""),
                            changed_by_user_id=hr[10],
                            actor_role=str(hr[11]),
                            created_at=hr[12],
                        )
                    )
                cur.execute("RELEASE SAVEPOINT g2_sched_hist")
        except (errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege):
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT g2_sched_hist")

    comm_stats_by_task: dict[uuid.UUID, tuple[int, str | None]] = {}
    comm_stats_by_grievance: dict[uuid.UUID, tuple[int, str | None]] = {}
    if isinstance(conn, Connection) and (task_ids or grievance_ids):
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT g2_sched_comms")
                cur.execute(
                    """
                    SELECT
                        field_work_task_id,
                        grievance_id,
                        direction,
                        delivery_status,
                        interpretation,
                        created_at
                    FROM app.field_work_communications
                    WHERE (field_work_task_id = ANY(%s) OR grievance_id = ANY(%s))
                      AND delivery_status <> 'QUARANTINED'
                    ORDER BY created_at DESC;
                    """,
                    (task_ids or [uuid.UUID(int=0)], grievance_ids),
                )
                for tid, gid, direction, d_status, interp, _cat in cur.fetchall():
                    sent_inc = 1 if (direction == "OUTBOUND" and d_status == "SENT") else 0
                    if tid is not None:
                        prev_cnt, prev_interp = comm_stats_by_task.get(tid, (0, None))
                        comm_stats_by_task[tid] = (
                            prev_cnt + sent_inc,
                            prev_interp if prev_interp is not None else interp,
                        )
                    if gid is not None:
                        prev_gcnt, prev_ginterp = comm_stats_by_grievance.get(gid, (0, None))
                        comm_stats_by_grievance[gid] = (
                            prev_gcnt + sent_inc,
                            prev_ginterp if prev_ginterp is not None else interp,
                        )
                cur.execute("RELEASE SAVEPOINT g2_sched_comms")
        except (errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege):
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT g2_sched_comms")

    # Compute peer overlap conflicts inside the loaded set
    items: list[FieldVisitScheduleItem] = []
    for r in raw_rows:
        (
            sid,
            gid,
            tracking_ref,
            g_title,
            dept_id,
            dept_name,
            sched_date,
            ws,
            we,
            off_id,
            con_id,
            task_id,
            sched_status,
            resched_cnt,
            resched_reason,
            notes,
            created_at,
            updated_at,
            con_name,
            con_team,
            con_email,
            con_wa,
            task_state,
            task_accepted_at,
            task_due_at,
            task_rem_sent,
            task_max_rem,
        ) = r

        peer_conflicts: list[ScheduleConflictItem] = []
        if sched_status in ("SCHEDULED", "RESCHEDULED"):
            for peer in raw_rows:
                p_id, _, p_ref, _, _, _, p_date, p_ws, p_we, p_off, p_con, _, p_st = peer[:13]
                if p_id == sid or p_st not in ("SCHEDULED", "RESCHEDULED"):
                    continue
                if p_date != sched_date or not (p_ws < we and p_we > ws):
                    continue
                if con_id is not None and p_con == con_id:
                    peer_conflicts.append(
                        ScheduleConflictItem(
                            conflicting_schedule_id=p_id,
                            conflicting_tracking_ref=str(p_ref),
                            scheduled_date=p_date,
                            time_window_start=p_ws,
                            time_window_end=p_we,
                            conflict_kind="CONTRACTOR_OVERLAP",
                            detail=f"Contractor already scheduled on {p_ref}.",
                        )
                    )
                elif off_id is not None and p_off == off_id:
                    peer_conflicts.append(
                        ScheduleConflictItem(
                            conflicting_schedule_id=p_id,
                            conflicting_tracking_ref=str(p_ref),
                            scheduled_date=p_date,
                            time_window_start=p_ws,
                            time_window_end=p_we,
                            conflict_kind="OFFICER_OVERLAP",
                            detail=f"Officer already scheduled on {p_ref}.",
                        )
                    )

        outbound_cnt, latest_interp = (
            comm_stats_by_task.get(task_id, (0, None))
            if task_id is not None
            else (0, None)
        )
        if outbound_cnt == 0 and latest_interp is None and con_id is None and task_id is None:
            outbound_cnt, latest_interp = (0, None)
        elif outbound_cnt == 0 and latest_interp is None and task_id is None:
            outbound_cnt, latest_interp = comm_stats_by_grievance.get(gid, (0, None))

        c_status, c_label, c_note = derive_contractor_response_status(
            schedule_status=str(sched_status),
            reschedule_count=int(resched_cnt or 0),
            has_reassignment_history=(sid in reassigned_scheds),
            workflow_state=str(task_state) if task_state else None,
            accepted_at=task_accepted_at,
            due_at=task_due_at,
            reminders_sent=int(task_rem_sent or 0),
            max_reminders=int(task_max_rem or 0),
            outbound_sent_count=outbound_cnt,
            latest_inbound_interpretation=latest_interp,
            now_utc=now_utc,
        )

        off_label: str | None = None
        if off_id is not None:
            off_label = _privacy_officer_label(
                scoped_officer_key(off_id), is_current_actor=(off_id == actor_user_id)
            )

        items.append(
            FieldVisitScheduleItem(
                id=sid,
                grievance_id=gid,
                tracking_ref=str(tracking_ref),
                grievance_title=str(g_title),
                department_id=dept_id,
                department_name=str(dept_name),
                scheduled_date=sched_date,
                time_window_start=ws,
                time_window_end=we,
                assigned_officer_id=off_id,
                assigned_officer_label=off_label,
                contractor_contact_id=con_id,
                contractor_name=str(con_name) if con_name else None,
                contractor_field_team=str(con_team) if con_team else None,
                contractor_email=str(con_email) if con_email else None,
                contractor_whatsapp=str(con_wa) if con_wa else None,
                field_work_task_id=task_id,
                contractor_response_status=c_status,
                contractor_response_label=c_label,
                contractor_response_note=c_note,
                schedule_status=sched_status,
                reschedule_count=int(resched_cnt or 0),
                reschedule_reason=str(resched_reason) if resched_reason else None,
                notes=str(notes or ""),
                has_conflict=bool(peer_conflicts),
                conflicts=peer_conflicts,
                history=history_by_sched.get(sid, []),
                created_at=created_at,
                updated_at=updated_at,
            )
        )
    return items


def list_schedule_workspace(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    department_id: uuid.UUID | None = None,
    grievance_id: uuid.UUID | None = None,
) -> ScheduleWorkspaceResponse:
    """List scheduled field visits, conflicts, and unscheduled active grievances."""
    today = datetime.now(UTC).date()
    eff_start = start_date or (today - timedelta(days=3))
    eff_end = end_date or (eff_start + timedelta(days=21))
    if eff_start > eff_end:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="start_date must not be later than end_date.",
        )

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        permitted_depts = _load_active_staff_scope(conn, actor.user_id)
        if department_id is not None and department_id not in {
            d.department_id for d in permitted_depts
        }:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-department scheduling access is denied.",
            )
        scope_sql, scope_params = _build_scope_predicates(
            actor.user_id, permitted_depts, department_id
        )

        extra_filters = ""
        extra_params: list[Any] = []
        if grievance_id is not None:
            extra_filters = " AND s.grievance_id = %s"
            extra_params.append(grievance_id)

        sched_rows = conn.execute(
            f"""
            SELECT
                s.id,
                s.grievance_id,
                g.tracking_ref,
                g.title,
                s.department_id,
                d.department_name,
                s.scheduled_date,
                s.time_window_start,
                s.time_window_end,
                s.assigned_officer_id,
                s.contractor_contact_id,
                s.field_work_task_id,
                s.schedule_status,
                s.reschedule_count,
                s.reschedule_reason,
                s.notes,
                s.created_at,
                s.updated_at,
                fc.full_name,
                fc.field_team,
                fc.email,
                fc.whatsapp_phone,
                fwt.workflow_state,
                fwt.accepted_at,
                fwt.due_at,
                fwt.reminders_sent,
                fwt.max_reminders
            FROM app.field_visit_schedules s
            JOIN app.grievances g ON g.id = s.grievance_id
            JOIN app.departments d ON d.id = s.department_id
            LEFT JOIN app.field_contacts fc ON fc.id = s.contractor_contact_id
            LEFT JOIN app.field_work_tasks fwt ON fwt.id = s.field_work_task_id
            WHERE {scope_sql}
              AND s.scheduled_date BETWEEN %s AND %s
              {extra_filters}
            ORDER BY s.scheduled_date ASC, s.time_window_start ASC, s.created_at DESC;
            """,
            (*scope_params, eff_start, eff_end, *extra_params),
        ).fetchall()

        pending_rows = conn.execute(
            f"""
            SELECT
                g.id,
                g.tracking_ref,
                g.title,
                g.department_id,
                d.department_name,
                g.status,
                g.priority,
                g.sla_due_at,
                g.assigned_officer_id
            FROM app.grievances g
            JOIN app.departments d ON d.id = g.department_id
            WHERE {scope_sql}
              AND g.status IN ('SUBMITTED', 'TRIAGE_PENDING', 'ASSIGNED', 'IN_PROGRESS', 'REOPENED')
              AND NOT EXISTS (
                  SELECT 1 FROM app.field_visit_schedules s2
                  WHERE s2.grievance_id = g.id
                    AND s2.schedule_status IN ('SCHEDULED', 'RESCHEDULED')
                    AND s2.scheduled_date >= %s
              )
            ORDER BY
                CASE g.priority
                    WHEN 'CRITICAL' THEN 1
                    WHEN 'HIGH' THEN 2
                    WHEN 'MEDIUM' THEN 3
                    ELSE 4
                END ASC,
                g.sla_due_at ASC NULLS LAST
            LIMIT 25;
            """,
            (*scope_params, today),
        ).fetchall()

        schedules = _hydrate_schedules(conn, actor.user_id, sched_rows)
    total_conflicts = sum(1 for s in schedules if s.has_conflict)
    pending = [
        PendingFieldWorkCandidate(
            grievance_id=r[0],
            tracking_ref=str(r[1]),
            title=str(r[2]),
            department_id=r[3],
            department_name=str(r[4]),
            canonical_status=str(r[5]),
            priority=str(r[6]) if r[6] else None,
            sla_due_at=r[7],
            assigned_officer_id=r[8],
        )
        for r in pending_rows
    ]
    return ScheduleWorkspaceResponse(
        start_date=eff_start,
        end_date=eff_end,
        schedules=schedules,
        pending_field_work=pending,
        total_conflicts=total_conflicts,
        contractor_availability_note=(
            "Conflicts are detected across persisted department field visit schedules. "
            "Contractor response status is derived strictly from communication logs."
        ),
    )


def create_field_visit_schedule(
    actor: AuthenticatedCitizen,
    payload: CreateFieldVisitScheduleRequest,
    settings: Settings,
) -> FieldVisitScheduleItem:
    """Persist a new field visit schedule with conflict check and immutable history row."""
    if payload.time_window_end <= payload.time_window_start:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="time_window_end must be strictly after time_window_start.",
        )

    where_clause, lookup_val = _lookup_grievance_filter(payload.grievance_ref_or_id)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        g_row = conn.execute(
            f"""
            SELECT g.id, g.tracking_ref, g.department_id, g.jurisdiction_id, g.status
            FROM app.grievances g
            WHERE {where_clause};
            """,
            (lookup_val,),
        ).fetchone()
        if g_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found or outside your operational scope.",
            )
        g_id, tracking_ref, g_dept_id, g_jur_id, g_status = g_row
        target_dept_id = payload.department_id or g_dept_id

        matching = [
            s
            for s in scopes
            if s.department_id == g_dept_id
            and (s.jurisdiction_id is None or s.jurisdiction_id == g_jur_id or s.role == "admin")
        ]
        if not matching or (
            target_dept_id != g_dept_id
            and target_dept_id not in {s.department_id for s in scopes}
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to schedule field visits for this grievance/department.",
            )
        actor_role = pick_primary_role(matching)

        if str(g_status) in ("RESOLVED", "CLOSED"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot schedule field visit on terminal grievance ({g_status}).",
            )

        conflicts = _check_schedule_conflicts(
            conn,
            scheduled_date=payload.scheduled_date,
            time_window_start=payload.time_window_start,
            time_window_end=payload.time_window_end,
            assigned_officer_id=payload.assigned_officer_id,
            contractor_contact_id=payload.contractor_contact_id,
        )
        if conflicts and not payload.allow_conflict_override:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=conflicts[0].detail,
            )

        ins = conn.execute(
            """
            INSERT INTO app.field_visit_schedules (
                grievance_id, department_id, scheduled_date, time_window_start, time_window_end,
                assigned_officer_id, contractor_contact_id, field_work_task_id,
                schedule_status, notes, created_by_user_id, updated_by_user_id
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'SCHEDULED', %s, %s, %s)
            RETURNING id;
            """,
            (
                g_id,
                target_dept_id,
                payload.scheduled_date,
                payload.time_window_start,
                payload.time_window_end,
                payload.assigned_officer_id,
                payload.contractor_contact_id,
                payload.field_work_task_id,
                payload.notes.strip(),
                actor.user_id,
                actor.user_id,
            ),
        ).fetchone()
        assert ins is not None
        schedule_id = ins[0]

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
                payload.scheduled_date,
                payload.time_window_start,
                payload.time_window_end,
                payload.notes.strip() or "Initial field visit scheduled",
                actor.user_id,
                actor_role,
            ),
        )

        try:
            record_audit_event(
                conn,
                AuditEventInput(
                    grievance_id=g_id,
                    actor_user_id=actor.user_id,
                    actor_kind=staff_actor_kind(actor_role),
                    action="field_visit.scheduled",
                    target_table="app.field_visit_schedules",
                    target_id=str(schedule_id),
                    safe_metadata={
                        "tracking_ref": str(tracking_ref),
                        "scheduled_date": payload.scheduled_date.isoformat(),
                        "time_window_start": payload.time_window_start.isoformat(),
                        "time_window_end": payload.time_window_end.isoformat(),
                        "has_contractor": payload.contractor_contact_id is not None,
                        "conflict_override": bool(conflicts and payload.allow_conflict_override),
                    },
                ),
            )
        except AuditPersistenceError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            ) from exc

        loaded = conn.execute(
            """
            SELECT
                s.id, s.grievance_id, g.tracking_ref, g.title, s.department_id,
                d.department_name, s.scheduled_date, s.time_window_start,
                s.time_window_end, s.assigned_officer_id, s.contractor_contact_id,
                s.field_work_task_id, s.schedule_status, s.reschedule_count,
                s.reschedule_reason, s.notes, s.created_at, s.updated_at,
                fc.full_name, fc.field_team, fc.email, fc.whatsapp_phone,
                fwt.workflow_state, fwt.accepted_at, fwt.due_at,
                fwt.reminders_sent, fwt.max_reminders
            FROM app.field_visit_schedules s
            JOIN app.grievances g ON g.id = s.grievance_id
            JOIN app.departments d ON d.id = s.department_id
            LEFT JOIN app.field_contacts fc ON fc.id = s.contractor_contact_id
            LEFT JOIN app.field_work_tasks fwt ON fwt.id = s.field_work_task_id
            WHERE s.id = %s;
            """,
            (schedule_id,),
        ).fetchall()

        return _hydrate_schedules(conn, actor.user_id, loaded)[0]


def reschedule_field_visit(
    actor: AuthenticatedCitizen,
    schedule_id: uuid.UUID,
    payload: RescheduleFieldVisitRequest,
    settings: Settings,
) -> FieldVisitScheduleItem:
    """Reschedule an existing field visit with mandatory reason & immutable history row."""
    if payload.time_window_end <= payload.time_window_start:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="time_window_end must be strictly after time_window_start.",
        )
    reason = payload.reschedule_reason.strip()
    if len(reason) < 5:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Mandatory reschedule_reason of at least 5 characters is required.",
        )

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        existing = conn.execute(
            """
            SELECT
                s.id, s.grievance_id, s.department_id, g.jurisdiction_id,
                s.scheduled_date, s.time_window_start, s.time_window_end,
                s.assigned_officer_id, s.contractor_contact_id, s.schedule_status,
                s.reschedule_count, g.tracking_ref
            FROM app.field_visit_schedules s
            JOIN app.grievances g ON g.id = s.grievance_id
            WHERE s.id = %s
            FOR UPDATE;
            """,
            (schedule_id,),
        ).fetchone()
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Field visit schedule not found or outside your operational scope.",
            )

        (
            _,
            g_id,
            dept_id,
            jur_id,
            prev_date,
            prev_ws,
            prev_we,
            prev_off,
            prev_con,
            cur_status,
            cur_cnt,
            tracking_ref,
        ) = existing
        matching = [
            s
            for s in scopes
            if s.department_id == dept_id
            and (s.jurisdiction_id is None or s.jurisdiction_id == jur_id or s.role == "admin")
        ]
        if not matching:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to reschedule visits for this department/jurisdiction.",
            )
        actor_role = pick_primary_role(matching)

        if str(cur_status) == "CANCELLED":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot reschedule a cancelled visit.",
            )

        next_off = (
            payload.assigned_officer_id
            if payload.assigned_officer_id is not None
            else prev_off
        )
        next_con = (
            payload.contractor_contact_id
            if payload.contractor_contact_id is not None
            else prev_con
        )
        reassigned = (next_off != prev_off) or (next_con != prev_con)

        conflicts = _check_schedule_conflicts(
            conn,
            scheduled_date=payload.scheduled_date,
            time_window_start=payload.time_window_start,
            time_window_end=payload.time_window_end,
            assigned_officer_id=next_off,
            contractor_contact_id=next_con,
            exclude_schedule_id=schedule_id,
        )
        if conflicts and not payload.allow_conflict_override:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=conflicts[0].detail,
            )

        conn.execute(
            """
            UPDATE app.field_visit_schedules
            SET scheduled_date = %s,
                time_window_start = %s,
                time_window_end = %s,
                assigned_officer_id = %s,
                contractor_contact_id = %s,
                schedule_status = 'RESCHEDULED',
                reschedule_count = reschedule_count + 1,
                reschedule_reason = %s,
                updated_by_user_id = %s,
                updated_at = now()
            WHERE id = %s;
            """,
            (
                payload.scheduled_date,
                payload.time_window_start,
                payload.time_window_end,
                next_off,
                next_con,
                reason,
                actor.user_id,
                schedule_id,
            ),
        )

        hist_action = "REASSIGNED" if reassigned else "RESCHEDULED"
        conn.execute(
            """
            INSERT INTO app.field_visit_schedule_history (
                schedule_id, grievance_id, action,
                previous_date, previous_window_start, previous_window_end,
                new_date, new_window_start, new_window_end,
                reason, changed_by_user_id, actor_role
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
            """,
            (
                schedule_id,
                g_id,
                hist_action,
                prev_date,
                prev_ws,
                prev_we,
                payload.scheduled_date,
                payload.time_window_start,
                payload.time_window_end,
                reason,
                actor.user_id,
                actor_role,
            ),
        )

        try:
            record_audit_event(
                conn,
                AuditEventInput(
                    grievance_id=g_id,
                    actor_user_id=actor.user_id,
                    actor_kind=staff_actor_kind(actor_role),
                    action="field_visit.rescheduled",
                    target_table="app.field_visit_schedules",
                    target_id=str(schedule_id),
                    safe_metadata={
                        "tracking_ref": str(tracking_ref),
                        "previous_date": prev_date.isoformat() if prev_date else None,
                        "new_date": payload.scheduled_date.isoformat(),
                        "reason": reason,
                        "reassigned": reassigned,
                        "reschedule_count": int(cur_cnt or 0) + 1,
                    },
                ),
            )
        except AuditPersistenceError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            ) from exc

        loaded = conn.execute(
            """
            SELECT
                s.id, s.grievance_id, g.tracking_ref, g.title, s.department_id,
                d.department_name, s.scheduled_date, s.time_window_start,
                s.time_window_end, s.assigned_officer_id, s.contractor_contact_id,
                s.field_work_task_id, s.schedule_status, s.reschedule_count,
                s.reschedule_reason, s.notes, s.created_at, s.updated_at,
                fc.full_name, fc.field_team, fc.email, fc.whatsapp_phone,
                fwt.workflow_state, fwt.accepted_at, fwt.due_at,
                fwt.reminders_sent, fwt.max_reminders
            FROM app.field_visit_schedules s
            JOIN app.grievances g ON g.id = s.grievance_id
            JOIN app.departments d ON d.id = s.department_id
            LEFT JOIN app.field_contacts fc ON fc.id = s.contractor_contact_id
            LEFT JOIN app.field_work_tasks fwt ON fwt.id = s.field_work_task_id
            WHERE s.id = %s;
            """,
            (schedule_id,),
        ).fetchall()

        return _hydrate_schedules(conn, actor.user_id, loaded)[0]
