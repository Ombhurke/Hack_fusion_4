"""Live Ward Queue Transparency service for citizens (#5).

Computes a privacy-safe live queue position and estimated visit window for a
citizen's own grievance inside its department + ward/jurisdiction, without
exposing any other citizen's identity or grievance text.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from pydantic import BaseModel

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.schemas.officer_queue import CanonicalStatus

TERMINAL_STATUSES: frozenset[str] = frozenset({"RESOLVED", "CLOSED"})


class WardQueueStatusResponse(BaseModel):
    """Privacy-safe live ward queue transparency summary for a citizen grievance."""

    tracking_ref: str
    department_name: str
    jurisdiction_name: str | None = None
    canonical_status: CanonicalStatus
    queue_position: int | None = None
    total_active_in_ward: int = 0
    higher_urgency_ahead: int = 0
    expected_visit_window: str
    transparency_note: str
    sla_due_at: datetime | None = None


def _estimate_visit_window(
    canonical_status: str,
    queue_position: int | None,
    sla_due_at: datetime | None,
) -> tuple[str, str]:
    if canonical_status in TERMINAL_STATUSES:
        return (
            "Completed",
            "This grievance has already been resolved or closed.",
        )

    if canonical_status == "NEEDS_CLARIFICATION":
        return (
            "Awaiting your clarification",
            "The department needs additional details from you before scheduling field crew.",
        )

    if queue_position is None or queue_position <= 1:
        return (
            "Today, 2:00 PM – 6:00 PM",
            "Your case is next in line for the ward crew.",
        )

    if queue_position <= 3:
        return (
            "Tomorrow, 10:00 AM – 2:00 PM",
            f"Your case is #{queue_position} in the active ward queue.",
        )

    if queue_position <= 6:
        return (
            "Within 48 hours (10:00 AM – 5:00 PM)",
            f"Your case is #{queue_position} in the active ward queue.",
        )

    if sla_due_at is not None:
        local_due = (sla_due_at + timedelta(hours=5, minutes=30)).strftime("%d %b %Y")
        return (
            f"Scheduled before {local_due}",
            f"Your case is #{queue_position} in the active ward queue, tracked against Citizen Charter SLA.",
        )

    return (
        "Within 3–5 working days",
        f"Your case is #{queue_position} in the active ward queue.",
    )


def get_citizen_ward_queue_status(
    actor: AuthenticatedCitizen,
    tracking_ref_or_id: str,
    settings: Settings,
) -> WardQueueStatusResponse:
    """Return live privacy-safe queue position for a citizen's own grievance."""
    with open_rls_transaction(actor.user_id, settings) as conn:
        # Resolve by UUID or tracking_ref strictly under citizen RLS
        parsed_id: uuid.UUID | None = None
        try:
            parsed_id = uuid.UUID(tracking_ref_or_id)
        except ValueError:
            parsed_id = None

        row = conn.execute(
            """
            SELECT
                g.id,
                g.tracking_ref,
                g.department_id,
                COALESCE(d.department_name, 'Municipal Department'),
                g.jurisdiction_id,
                j.name,
                g.status,
                g.priority,
                g.sla_due_at,
                g.created_at
            FROM app.grievances g
            LEFT JOIN app.departments d ON d.id = g.department_id
            LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
            WHERE (g.id = %s OR g.tracking_ref = %s)
              AND g.citizen_user_id = %s
            LIMIT 1;
            """,
            (parsed_id, tracking_ref_or_id, actor.user_id),
        ).fetchone()

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found.",
            )

        (
            grievance_id,
            tracking_ref,
            department_id,
            department_name,
            jurisdiction_id,
            jurisdiction_name,
            canonical_status,
            priority,
            sla_due_at,
            created_at,
        ) = row

        if canonical_status in TERMINAL_STATUSES:
            window, note = _estimate_visit_window(canonical_status, None, sla_due_at)
            return WardQueueStatusResponse(
                tracking_ref=tracking_ref,
                department_name=department_name,
                jurisdiction_name=jurisdiction_name,
                canonical_status=canonical_status,
                queue_position=None,
                total_active_in_ward=0,
                higher_urgency_ahead=0,
                expected_visit_window=window,
                transparency_note=note,
                sla_due_at=sla_due_at,
            )

        # Count active peer grievances in the same department + jurisdiction
        # using aggregate counts ONLY (zero PII or other-citizen data exposed).
        stats_row = conn.execute(
            """
            WITH ranked AS (
                SELECT
                    g.id,
                    g.priority,
                    CASE g.priority
                        WHEN 'CRITICAL' THEN 1
                        WHEN 'HIGH' THEN 2
                        WHEN 'MEDIUM' THEN 3
                        WHEN 'LOW' THEN 4
                        ELSE 5
                    END AS p_rank,
                    g.sla_due_at,
                    g.created_at
                FROM app.grievances g
                WHERE g.department_id = %s
                  AND (%s::uuid IS NULL OR g.jurisdiction_id = %s::uuid)
                  AND g.status NOT IN ('DRAFT', 'RESOLVED', 'CLOSED')
            ),
            ordered AS (
                SELECT
                    id,
                    priority,
                    ROW_NUMBER() OVER (
                        ORDER BY p_rank ASC, sla_due_at ASC NULLS LAST, created_at ASC, id ASC
                    ) AS pos
                FROM ranked
            )
            SELECT
                (SELECT COUNT(*) FROM ranked) AS total_active,
                (SELECT pos FROM ordered WHERE id = %s) AS my_pos,
                (
                    SELECT COUNT(*) FROM ordered o
                    WHERE o.pos < COALESCE((SELECT pos FROM ordered WHERE id = %s), 999999)
                      AND o.priority IN ('CRITICAL', 'HIGH')
                ) AS urgent_ahead;
            """,
            (department_id, jurisdiction_id, jurisdiction_id, grievance_id, grievance_id),
        ).fetchone()

        total_active = int(stats_row[0] or 0) if stats_row else 0
        my_pos = int(stats_row[1]) if stats_row and stats_row[1] is not None else 1
        urgent_ahead = int(stats_row[2] or 0) if stats_row else 0

        window, base_note = _estimate_visit_window(canonical_status, my_pos, sla_due_at)
        ward_label = jurisdiction_name or "your ward"
        if urgent_ahead > 0:
            note = (
                f"{base_note} ({urgent_ahead} higher-urgency safety case"
                f"{'s' if urgent_ahead != 1 else ''} ahead in {ward_label} · {department_name}.)"
            )
        else:
            note = f"{base_note} ({ward_label} · {department_name}.)"

        return WardQueueStatusResponse(
            tracking_ref=tracking_ref,
            department_name=department_name,
            jurisdiction_name=jurisdiction_name,
            canonical_status=canonical_status,
            queue_position=my_pos,
            total_active_in_ward=total_active,
            higher_urgency_ahead=urgent_ahead,
            expected_visit_window=window,
            transparency_note=note,
            sla_due_at=sla_due_at,
        )
