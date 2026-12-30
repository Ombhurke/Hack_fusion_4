"""Database-backed O7 officer department work queue service enforcing RLS & scope."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time

from fastapi import HTTPException, status
from psycopg import Connection

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.schemas.citizen import (
    CANONICAL_STATUS_LABELS,
    CategoryMasterItem,
    JurisdictionItem,
    status_to_label,
)
from app.schemas.officer_queue import (
    AssignmentFilterScope,
    CanonicalStatus,
    CardSlaState,
    OfficerQueueAppliedFilters,
    OfficerQueueCaseCard,
    OfficerQueueFilterOptions,
    OfficerWorkQueueResponse,
    PriorityCountsSummary,
    PriorityLevel,
    QueueSlaState,
    QueueSortOption,
    StaffScopeDepartment,
)

PRIORITY_RANK_CASE_SQL = (
    "CASE g.priority "
    "WHEN 'CRITICAL' THEN 1 "
    "WHEN 'HIGH' THEN 2 "
    "WHEN 'MEDIUM' THEN 3 "
    "WHEN 'LOW' THEN 4 "
    "ELSE 5 END ASC"
)

VALID_PRIORITIES: frozenset[str] = frozenset({"CRITICAL", "HIGH", "MEDIUM", "LOW"})

ILIKE_ESCAPE_CHAR = "!"


def build_ilike_contains_pattern(
    value: str,
    *,
    escape_char: str = ILIKE_ESCAPE_CHAR,
) -> str:
    """Build a parameterized case-insensitive substring ILIKE pattern.

    Escapes the escape character itself first, then '%' and '_', ensuring
    PostgreSQL interprets all user-supplied characters literally under
    standard_conforming_strings = on with a single-character ESCAPE clause.
    """
    if len(escape_char) != 1:
        raise ValueError("ILIKE escape_char must be a single character.")
    escaped = (
        value.replace(escape_char, escape_char + escape_char)
        .replace("%", escape_char + "%")
        .replace("_", escape_char + "_")
    )
    return f"%{escaped}%"


SORT_ORDER_SQL: dict[QueueSortOption, str] = {
    "newest": "g.created_at DESC, g.id DESC",
    "oldest": "g.created_at ASC, g.id ASC",
    "recently_updated": "g.updated_at DESC, g.id DESC",
    "priority": f"{PRIORITY_RANK_CASE_SQL}, g.created_at DESC, g.id DESC",
    "sla_deadline": "g.sla_due_at ASC NULLS LAST, g.created_at ASC, g.id ASC",
    "priority_oldest": f"{PRIORITY_RANK_CASE_SQL}, g.created_at ASC, g.id ASC",
    "priority_newest": f"{PRIORITY_RANK_CASE_SQL}, g.created_at DESC, g.id DESC",
    "priority_recently_updated": f"{PRIORITY_RANK_CASE_SQL}, g.updated_at DESC, g.id DESC",
    "priority_sla_due": (
        f"{PRIORITY_RANK_CASE_SQL}, g.sla_due_at ASC NULLS LAST, g.created_at ASC, g.id ASC"
    ),
}

ALLOWED_QUEUE_ROLES = ("officer", "admin")
TERMINAL_STATUSES = frozenset({"RESOLVED", "CLOSED"})


@dataclass(frozen=True)
class OfficerQueueQuery:
    """Validated query parameters passed from API layer to work queue service."""

    department_id: uuid.UUID | None = None
    status_filter: CanonicalStatus | None = None
    category: str | None = None
    subcategory: str | None = None
    jurisdiction_id: uuid.UUID | None = None
    assigned_officer_id: uuid.UUID | None = None
    unassigned: bool = False
    assigned_scope: AssignmentFilterScope = "all"
    priority: PriorityLevel | None = None
    sla_state: QueueSlaState = "all"
    date_from: date | None = None
    date_to: date | None = None
    search: str | None = None
    sort: QueueSortOption = "newest"
    limit: int = 20
    offset: int = 0


def _compute_card_sla_state(
    canonical_status: str,
    sla_due_at: datetime | None,
    now_utc: datetime,
) -> tuple[CardSlaState, int | None, int | None]:
    """Compute honest SLA remaining/overdue state from verified timestamp."""
    if canonical_status in TERMINAL_STATUSES:
        return "terminal", None, None
    if sla_due_at is None:
        return "no_sla", None, None
    aware_due = sla_due_at if sla_due_at.tzinfo is not None else sla_due_at.replace(tzinfo=UTC)
    delta_secs = int((aware_due - now_utc).total_seconds())
    if delta_secs < 0:
        return "overdue", 0, abs(delta_secs)
    if delta_secs <= 24 * 3600:
        return "due_soon", delta_secs, 0
    return "on_track", delta_secs, 0


def _load_active_staff_scope(
    conn: Connection, actor_user_id: uuid.UUID
) -> list[StaffScopeDepartment]:
    """Load verified active officer/admin department scope from app.staff_assignments."""
    rows = conn.execute(
        """
        SELECT
            sa.department_id,
            d.source_department_id,
            d.department_name,
            sa.role,
            sa.jurisdiction_id,
            j.name
        FROM app.staff_assignments sa
        JOIN app.departments d ON d.id = sa.department_id
        LEFT JOIN app.jurisdictions j ON j.id = sa.jurisdiction_id
        WHERE sa.user_id = %s
          AND sa.is_active = true
          AND sa.role IN ('officer', 'admin')
          AND sa.department_id IS NOT NULL
        ORDER BY d.department_name ASC, sa.role ASC;
        """,
        (actor_user_id,),
    ).fetchall()

    if not rows:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active officer or admin department assignment is required.",
        )

    return [
        StaffScopeDepartment(
            department_id=row[0],
            department_code=row[1],
            department_name=row[2],
            role=row[3],
            jurisdiction_id=row[4],
            jurisdiction_name=row[5],
        )
        for row in rows
    ]


def _validate_query(
    query: OfficerQueueQuery, permitted_depts: list[StaffScopeDepartment]
) -> tuple[str | None, str | None, str | None]:
    """Validate filter coherence and authorize department filter against DB assignments."""
    if query.department_id is not None:
        allowed_ids = {dept.department_id for dept in permitted_depts}
        if query.department_id not in allowed_ids:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-department queue access is denied.",
            )

    if query.assigned_officer_id is not None and (
        query.unassigned or query.assigned_scope == "unassigned"
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot combine unassigned filter with a specific assigned_officer_id.",
        )

    if (
        query.date_from is not None
        and query.date_to is not None
        and query.date_from > query.date_to
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="date_from must not be later than date_to.",
        )

    clean_category = query.category.strip() if query.category and query.category.strip() else None
    clean_subcategory = (
        query.subcategory.strip() if query.subcategory and query.subcategory.strip() else None
    )
    clean_search = query.search.strip() if query.search and query.search.strip() else None
    return clean_category, clean_subcategory, clean_search


def _build_scope_predicates(
    actor_user_id: uuid.UUID,
    permitted_depts: list[StaffScopeDepartment],
    selected_department_id: uuid.UUID | None,
) -> tuple[str, list[object]]:
    """Build parameterized defense-in-depth visibility clauses matching RLS policies."""
    active_scopes = [
        d
        for d in permitted_depts
        if selected_department_id is None or d.department_id == selected_department_id
    ]
    branches: list[str] = []
    params: list[object] = []

    for scope in active_scopes:
        if scope.role == "officer":
            branches.append(
                "("
                "g.department_id = %s AND ("
                "g.assigned_officer_id = %s OR ("
                "g.is_sensitive = false AND ("
                "%s::uuid IS NULL OR g.jurisdiction_id = %s::uuid"
                ")"
                ")"
                ")"
                ")"
            )
            params.extend(
                [
                    scope.department_id,
                    actor_user_id,
                    scope.jurisdiction_id,
                    scope.jurisdiction_id,
                ]
            )
        elif scope.role == "admin":
            branches.append(
                "("
                "g.department_id = %s AND ("
                "%s::uuid IS NULL OR g.jurisdiction_id = %s::uuid"
                ")"
                ")"
            )
            params.extend(
                [
                    scope.department_id,
                    scope.jurisdiction_id,
                    scope.jurisdiction_id,
                ]
            )

    if not branches:
        return "FALSE", []
    return "(" + " OR ".join(branches) + ")", params


def list_department_work_queue(
    actor: AuthenticatedCitizen,
    query: OfficerQueueQuery,
    settings: Settings | None = None,
) -> OfficerWorkQueueResponse:
    """List paginated, filterable non-PII grievances scoped to officer department & RLS."""
    with open_rls_transaction(actor.user_id, settings) as conn:
        permitted_depts = _load_active_staff_scope(conn, actor.user_id)
        clean_cat, clean_subcat, clean_search = _validate_query(query, permitted_depts)

        scope_sql, scope_params = _build_scope_predicates(
            actor.user_id, permitted_depts, query.department_id
        )
        where_clauses: list[str] = [scope_sql]
        where_params: list[object] = list(scope_params)

        if query.status_filter is not None:
            where_clauses.append("g.status = %s")
            where_params.append(query.status_filter)

        if clean_cat is not None:
            where_clauses.append("(cm.category_id = %s OR LOWER(cm.category_name) = LOWER(%s))")
            where_params.extend([clean_cat, clean_cat])

        if clean_subcat is not None:
            where_clauses.append("LOWER(cm.subcategory) = LOWER(%s)")
            where_params.append(clean_subcat)

        if query.jurisdiction_id is not None:
            where_clauses.append("g.jurisdiction_id = %s")
            where_params.append(query.jurisdiction_id)

        effective_scope: AssignmentFilterScope = (
            "unassigned" if query.unassigned else query.assigned_scope
        )
        if query.assigned_officer_id is not None:
            where_clauses.append("g.assigned_officer_id = %s")
            where_params.append(query.assigned_officer_id)
        elif effective_scope == "assigned_to_me":
            where_clauses.append("g.assigned_officer_id = %s")
            where_params.append(actor.user_id)
        elif effective_scope == "unassigned":
            where_clauses.append("g.assigned_officer_id IS NULL")

        if query.priority is not None:
            where_clauses.append("g.priority = %s")
            where_params.append(query.priority)

        if query.sla_state == "overdue":
            where_clauses.append(
                "(g.status NOT IN ('RESOLVED', 'CLOSED') "
                "AND g.sla_due_at IS NOT NULL AND g.sla_due_at < now())"
            )
        elif query.sla_state == "due_soon":
            where_clauses.append(
                "(g.status NOT IN ('RESOLVED', 'CLOSED') "
                "AND g.sla_due_at IS NOT NULL AND g.sla_due_at >= now() "
                "AND g.sla_due_at <= now() + interval '24 hours')"
            )
        elif query.sla_state == "on_track":
            where_clauses.append(
                "(g.status NOT IN ('RESOLVED', 'CLOSED') "
                "AND g.sla_due_at IS NOT NULL AND g.sla_due_at > now() + interval '24 hours')"
            )
        elif query.sla_state == "no_sla":
            where_clauses.append(
                "(g.status NOT IN ('RESOLVED', 'CLOSED') AND g.sla_due_at IS NULL)"
            )

        if query.date_from is not None:
            where_clauses.append("g.created_at >= %s")
            where_params.append(datetime.combine(query.date_from, time.min, tzinfo=UTC))

        if query.date_to is not None:
            where_clauses.append("g.created_at <= %s")
            where_params.append(datetime.combine(query.date_to, time.max, tzinfo=UTC))

        if clean_search is not None:
            pattern = build_ilike_contains_pattern(clean_search)
            where_clauses.append(
                "("
                f"g.tracking_ref ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}' "
                f"OR g.title ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}' "
                f"OR g.public_summary ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}' "
                f"OR cm.category_name ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}' "
                f"OR cm.subcategory ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}' "
                f"OR COALESCE(g.broad_locality, '') ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}'"
                ")"
            )
            where_params.extend([pattern] * 6)

        combined_where = " AND ".join(where_clauses)
        order_sql = SORT_ORDER_SQL[query.sort]

        count_row = conn.execute(
            f"""
            SELECT
                COUNT(*)::int,
                COUNT(*) FILTER (WHERE g.priority = 'CRITICAL')::int,
                COUNT(*) FILTER (WHERE g.priority = 'HIGH')::int,
                COUNT(*) FILTER (WHERE g.priority = 'MEDIUM')::int,
                COUNT(*) FILTER (WHERE g.priority = 'LOW')::int,
                COUNT(*) FILTER (
                    WHERE g.priority IS NULL
                       OR g.priority NOT IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW')
                )::int
            FROM app.grievances g
            JOIN app.category_master cm ON cm.category_id = g.category_id
            WHERE {combined_where};
            """,
            tuple(where_params),
        ).fetchone()
        total_count = int(count_row[0]) if count_row else 0
        priority_counts = PriorityCountsSummary(
            critical=int(count_row[1]) if count_row and len(count_row) > 1 else 0,
            high=int(count_row[2]) if count_row and len(count_row) > 2 else 0,
            medium=int(count_row[3]) if count_row and len(count_row) > 3 else 0,
            low=int(count_row[4]) if count_row and len(count_row) > 4 else 0,
            unspecified=int(count_row[5]) if count_row and len(count_row) > 5 else 0,
            total=total_count,
        )

        list_rows = conn.execute(
            f"""
            SELECT
                g.id,
                g.tracking_ref,
                g.title,
                g.public_summary,
                g.category_id,
                cm.category_name,
                cm.subcategory,
                g.department_id,
                d.department_name,
                g.jurisdiction_id,
                COALESCE(g.broad_taluka, j.name, '') AS taluka_name,
                COALESCE(g.broad_locality, '') AS locality,
                g.status,
                g.priority,
                g.sla_due_at,
                g.assigned_officer_id,
                g.is_sensitive,
                g.created_at,
                g.updated_at
            FROM app.grievances g
            JOIN app.category_master cm ON cm.category_id = g.category_id
            JOIN app.departments d ON d.id = g.department_id
            LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
            WHERE {combined_where}
            ORDER BY {order_sql}
            LIMIT %s OFFSET %s;
            """,
            (*where_params, query.limit, query.offset),
        ).fetchall()

        dept_ids = list({d.department_id for d in permitted_depts})
        cat_rows = conn.execute(
            """
            SELECT
                cm.category_id,
                cm.category_name,
                cm.subcategory,
                cm.responsible_department_id,
                d.source_department_id,
                d.department_name,
                cm.sla_days,
                cm.default_priority,
                cm.sensitive,
                cm.identity_hiding
            FROM app.category_master cm
            JOIN app.departments d ON d.id = cm.responsible_department_id
            WHERE cm.responsible_department_id = ANY(%s)
            ORDER BY cm.category_id ASC;
            """,
            (dept_ids,),
        ).fetchall()

        jur_rows = conn.execute(
            """
            SELECT id, jurisdiction_code, name, jurisdiction_level
            FROM app.jurisdictions
            WHERE jurisdiction_level = 'TALUKA'
            ORDER BY name ASC;
            """
        ).fetchall()

        triage_recs: dict[uuid.UUID, tuple[PriorityLevel | None, str | None]] = {}
        grievance_ids = [row[0] for row in list_rows]
        if grievance_ids and isinstance(conn, Connection):
            from psycopg import errors as pg_errors

            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT o7_queue_triage_recs")
                    cur.execute(
                        """
                        SELECT DISTINCT ON (grievance_id)
                            grievance_id,
                            recommended_priority,
                            urgency_rationale
                        FROM app.grievance_triage_runs
                        WHERE grievance_id = ANY(%s)
                          AND classification_status = 'COMPLETED'
                        ORDER BY grievance_id, created_at DESC;
                        """,
                        (grievance_ids,),
                    )
                    for tr in cur.fetchall():
                        rec_p = tr[1] if tr[1] in VALID_PRIORITIES else None
                        triage_recs[tr[0]] = (rec_p, str(tr[2]) if tr[2] else None)
                    cur.execute("RELEASE SAVEPOINT o7_queue_triage_recs")
            except (
                pg_errors.UndefinedTable,
                pg_errors.UndefinedColumn,
                pg_errors.InsufficientPrivilege,
            ):
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT o7_queue_triage_recs")

    now_utc = datetime.now(UTC)
    items: list[OfficerQueueCaseCard] = []
    for row in list_rows:
        card_sla_state, rem_secs, overdue_secs = _compute_card_sla_state(
            str(row[12]), row[14], now_utc
        )
        rec_priority, rec_reason = triage_recs.get(row[0], (None, None))
        ai_risk = (
            "OVERDUE"
            if card_sla_state == "overdue"
            else ("APPROACHING" if card_sla_state == "due_soon" else None)
        )
        items.append(
            OfficerQueueCaseCard(
                id=row[0],
                tracking_ref=row[1],
                title=row[2],
                public_summary=row[3],
                category_id=row[4],
                category_name=row[5],
                subcategory=row[6],
                department_id=row[7],
                department_name=row[8],
                jurisdiction_id=row[9],
                taluka_name=row[10],
                locality=row[11],
                canonical_status=row[12],
                status_label=status_to_label(row[12]),
                priority=row[13] if row[13] in VALID_PRIORITIES else None,
                sla_due_at=row[14],
                sla_state=card_sla_state,
                sla_remaining_seconds=rem_secs,
                overdue_seconds=overdue_secs,
                recommended_priority=rec_priority,
                ai_risk_level=ai_risk,
                ai_recommendation_reason=rec_reason,
                assigned_officer_id=row[15],
                is_assigned_to_me=(row[15] == actor.user_id),
                is_sensitive=bool(row[16]),
                created_at=row[17],
                updated_at=row[18],
            )
        )

    categories = [
        CategoryMasterItem(
            category_id=r[0],
            category_name=r[1],
            subcategory=r[2],
            responsible_department_id=r[3],
            responsible_department_code=r[4],
            responsible_department_name=r[5],
            sla_days=r[6],
            default_priority=r[7],
            sensitive=r[8],
            identity_hiding=r[9],
        )
        for r in cat_rows
    ]

    jurisdictions = [
        JurisdictionItem(
            id=r[0],
            jurisdiction_code=r[1],
            name=r[2],
            jurisdiction_level=r[3],
        )
        for r in jur_rows
    ]

    staff_roles = sorted({d.role for d in permitted_depts})

    return OfficerWorkQueueResponse(
        actor_user_id=actor.user_id,
        staff_roles=staff_roles,
        permitted_departments=permitted_depts,
        total_count=total_count,
        priority_counts=priority_counts,
        limit=query.limit,
        offset=query.offset,
        has_more=(query.offset + len(items) < total_count),
        applied_filters=OfficerQueueAppliedFilters(
            department_id=query.department_id,
            status=query.status_filter,
            category=clean_cat,
            subcategory=clean_subcat,
            jurisdiction_id=query.jurisdiction_id,
            assigned_officer_id=query.assigned_officer_id,
            unassigned=(effective_scope == "unassigned"),
            assigned_scope=effective_scope,
            priority=query.priority,
            sla_state=query.sla_state,
            date_from=query.date_from,
            date_to=query.date_to,
            search=clean_search,
            sort=query.sort,
        ),
        filter_options=OfficerQueueFilterOptions(
            statuses=list(CANONICAL_STATUS_LABELS.keys()),
            priorities=["CRITICAL", "HIGH", "MEDIUM", "LOW"],
            departments=permitted_depts,
            categories=categories,
            jurisdictions=jurisdictions,
        ),
        items=items,
    )
