"""90-Day Zombie-Fix Relapse Radar & Fix-Durability service (#2).

Detects when a newly filed grievance occurs within 50m and 90 days of a
previously RESOLVED or CLOSED grievance in the same category, computes how
many days the prior fix survived, and calculates department Fix Durability Rate.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException, status
from psycopg import Connection
from pydantic import BaseModel, Field

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_backend_service_transaction, open_rls_transaction
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import record_audit_event, staff_actor_kind

RELAPSE_RADIUS_METERS = 50
RELAPSE_WINDOW_DAYS = 90


class RelapseContext(BaseModel):
    """Explainable 90-day relapse context when a resolved spot breaks again."""

    is_relapse: bool = False
    prior_grievance_id: uuid.UUID | None = None
    prior_tracking_ref: str | None = None
    distance_meters: int | None = None
    survival_days: int | None = None
    relapse_reason: str | None = None


class DepartmentDurabilitySummary(BaseModel):
    """Department Fix Durability scorecard metric (% fixes surviving > 90 days)."""

    department_id: uuid.UUID | None = None
    window_days: int = RELAPSE_WINDOW_DAYS
    total_closed_fixes: int = 0
    relapsed_fixes: int = 0
    durability_rate_pct: float = 100.0
    avg_survival_days: float | None = None


def detect_relapse_for_grievance(
    conn: Connection,
    *,
    grievance_id: uuid.UUID,
    category_id: str,
    latitude: float | None,
    longitude: float | None,
    created_at: datetime,
    radius_meters: int = RELAPSE_RADIUS_METERS,
    window_days: int = RELAPSE_WINDOW_DAYS,
) -> RelapseContext:
    """Check if a prior RESOLVED/CLOSED same-category ticket exists within 50m & 90 days."""
    if latitude is None or longitude is None:
        return RelapseContext(is_relapse=False)

    try:
        row = conn.execute(
            """
            SELECT
                prev.id,
                prev.tracking_ref,
                COALESCE(prev.resolved_at, prev.closed_at, prev.updated_at) AS fixed_at,
                ROUND(
                    extensions.ST_Distance(
                        prev_loc.exact_point,
                        extensions.ST_SetSRID(
                            extensions.ST_MakePoint(%s, %s),
                            4326
                        )::extensions.geography
                    )
                )::int AS dist_m
            FROM app.grievances prev
            JOIN app.grievance_locations prev_loc ON prev_loc.grievance_id = prev.id
            WHERE prev.id != %s
              AND prev.category_id = %s
              AND prev.is_sensitive = false
              AND prev.status IN ('RESOLVED', 'CLOSED')
              AND prev_loc.exact_point IS NOT NULL
              AND COALESCE(prev.resolved_at, prev.closed_at, prev.updated_at)
                  >= (%s::timestamptz - (%s || ' days')::interval)
              AND COALESCE(prev.resolved_at, prev.closed_at, prev.updated_at) <= %s::timestamptz
              AND extensions.ST_DWithin(
                    prev_loc.exact_point,
                    extensions.ST_SetSRID(
                        extensions.ST_MakePoint(%s, %s),
                        4326
                    )::extensions.geography,
                    %s
                  )
            ORDER BY fixed_at DESC, dist_m ASC
            LIMIT 1;
            """,
            (
                longitude,
                latitude,
                grievance_id,
                category_id,
                created_at,
                window_days,
                created_at,
                longitude,
                latitude,
                radius_meters,
            ),
        ).fetchone()
    except Exception:
        return RelapseContext(is_relapse=False)

    if row is None:
        return RelapseContext(is_relapse=False)

    prior_id = row[0]
    prior_ref = str(row[1])
    fixed_at: datetime = row[2]
    dist_m = int(row[3]) if row[3] is not None else 0

    created_utc = (
        created_at.astimezone(UTC) if created_at.tzinfo else created_at.replace(tzinfo=UTC)
    )
    fixed_utc = fixed_at.astimezone(UTC) if fixed_at.tzinfo else fixed_at.replace(tzinfo=UTC)
    survival_days = max(0, (created_utc - fixed_utc).days)

    reason = (
        f"Zombie-Fix Relapse · {dist_m}m from {prior_ref} "
        f"(fix survived {survival_days} day{'s' if survival_days != 1 else ''})"
    )
    return RelapseContext(
        is_relapse=True,
        prior_grievance_id=prior_id,
        prior_tracking_ref=prior_ref,
        distance_meters=dist_m,
        survival_days=survival_days,
        relapse_reason=reason,
    )


def compute_durability_metrics(
    total_closed: int,
    relapsed_count: int,
    survival_days_list: list[int],
    *,
    department_id: uuid.UUID | None = None,
    window_days: int = RELAPSE_WINDOW_DAYS,
) -> DepartmentDurabilitySummary:
    """Compute Fix Durability Rate (%) and average survival days."""
    if total_closed <= 0:
        return DepartmentDurabilitySummary(
            department_id=department_id,
            window_days=window_days,
            total_closed_fixes=0,
            relapsed_fixes=0,
            durability_rate_pct=100.0,
            avg_survival_days=None,
        )
    clamped_relapsed = min(max(0, relapsed_count), total_closed)
    durability = round(((total_closed - clamped_relapsed) / total_closed) * 100.0, 1)
    avg_days = (
        round(sum(survival_days_list) / len(survival_days_list), 1)
        if survival_days_list
        else None
    )
    return DepartmentDurabilitySummary(
        department_id=department_id,
        window_days=window_days,
        total_closed_fixes=total_closed,
        relapsed_fixes=clamped_relapsed,
        durability_rate_pct=durability,
        avg_survival_days=avg_days,
    )


class LegacyClosedRecordRequest(BaseModel):
    """Staff-submitted historical/legacy closed municipal record for 90-day relapse tracking."""

    title: str = Field(..., min_length=5, max_length=160)
    category_id: str = Field(..., min_length=1, max_length=120)
    department_id: uuid.UUID
    jurisdiction_id: uuid.UUID | None = None
    locality: str = Field(..., min_length=2, max_length=160)
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    closed_at: datetime
    prior_reference: str | None = Field(default=None, max_length=80)


class LegacyClosedRecordResponse(BaseModel):
    """Persisted legacy closed grievance record ready for 90-day Relapse Radar."""

    grievance_id: uuid.UUID
    tracking_ref: str
    closed_at: datetime
    status: str = "CLOSED"


def create_legacy_closed_record(
    actor: AuthenticatedCitizen,
    payload: LegacyClosedRecordRequest,
    settings: Settings,
) -> LegacyClosedRecordResponse:
    """Persist a historical closed municipal record under verified staff RLS."""
    closed_utc = (
        payload.closed_at.astimezone(UTC)
        if payload.closed_at.tzinfo is not None
        else payload.closed_at.replace(tzinfo=UTC)
    )
    if closed_utc > datetime.now(UTC):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Legacy closed_at timestamp cannot be in the future.",
        )

    with open_rls_transaction(actor.user_id, settings) as conn:
        role_row = conn.execute(
            """
            SELECT role
            FROM app.staff_assignments
            WHERE user_id = %s
              AND is_active = true
              AND role IN ('officer', 'supervisor', 'admin')
              AND (department_id IS NULL OR department_id = %s)
            LIMIT 1;
            """,
            (actor.user_id, payload.department_id),
        ).fetchone()
        if role_row is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Active officer or supervisor assignment for this department is required.",
            )
        actor_role = str(role_row[0])

    grievance_id = uuid.uuid4()
    suffix = str(grievance_id).split("-")[0].upper()
    tracking_ref = f"LEGACY-{closed_utc.strftime('%Y%m%d')}-{suffix}"
    summary_note = (
        f"Legacy closed record (prior ref: {payload.prior_reference.strip()})"
        if payload.prior_reference and payload.prior_reference.strip()
        else "Legacy closed municipal record imported via Officer Portal"
    )

    with open_backend_service_transaction(settings, actor_user_id=actor.user_id) as conn:
        conn.execute(
            """
            INSERT INTO app.grievances (
                id,
                tracking_ref,
                citizen_user_id,
                title,
                public_summary,
                category_id,
                department_id,
                jurisdiction_id,
                broad_locality,
                status,
                priority,
                is_sensitive,
                resolved_at,
                closed_at,
                created_at,
                updated_at
            )
            VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s,
                'CLOSED', 'MEDIUM', false, %s, %s, %s, %s
            );
            """,
            (
                grievance_id,
                tracking_ref,
                actor.user_id,
                payload.title.strip(),
                summary_note,
                payload.category_id.strip(),
                payload.department_id,
                payload.jurisdiction_id,
                payload.locality.strip(),
                closed_utc,
                closed_utc,
                closed_utc,
                closed_utc,
            ),
        )

        conn.execute(
            """
            INSERT INTO app.grievance_locations (
                grievance_id,
                exact_point,
                location_source
            )
            VALUES (
                %s,
                extensions.ST_SetSRID(extensions.ST_MakePoint(%s, %s), 4326)::extensions.geography,
                'LOCALITY_FALLBACK'
            );
            """,
            (grievance_id, payload.longitude, payload.latitude),
        )

        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=grievance_id,
                actor_user_id=actor.user_id,
                actor_kind=staff_actor_kind(actor_role),
                action="LEGACY_CLOSED_RECORD_LOGGED",
                target_table="app.grievances",
                target_id=str(grievance_id),
                outcome="SUCCEEDED",
                safe_metadata={
                    "tracking_ref": tracking_ref,
                    "category_id": payload.category_id.strip(),
                    "closed_at": closed_utc.isoformat(),
                },
            ),
        )

    return LegacyClosedRecordResponse(
        grievance_id=grievance_id,
        tracking_ref=tracking_ref,
        closed_at=closed_utc,
    )


def get_grievance_relapse_status(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    settings: Settings,
) -> RelapseContext:
    """On-demand relapse check for a specific grievance under verified staff RLS."""
    with open_rls_transaction(actor.user_id, settings) as conn:
        role_row = conn.execute(
            """
            SELECT 1 FROM app.staff_assignments
            WHERE user_id = %s AND is_active = true AND role IN ('officer', 'supervisor', 'admin')
            LIMIT 1;
            """,
            (actor.user_id,),
        ).fetchone()
        if role_row is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Active officer or supervisor role required.",
            )

        parsed_id: uuid.UUID | None = None
        try:
            parsed_id = uuid.UUID(ref_or_id)
        except ValueError:
            parsed_id = None

        row = conn.execute(
            """
            SELECT
                g.id,
                g.category_id,
                g.created_at,
                g.is_sensitive,
                CASE
                    WHEN gl.exact_point IS NOT NULL
                        THEN extensions.ST_Y(gl.exact_point::extensions.geometry)
                    ELSE NULL
                END AS lat,
                CASE
                    WHEN gl.exact_point IS NOT NULL
                        THEN extensions.ST_X(gl.exact_point::extensions.geometry)
                    ELSE NULL
                END AS lon
            FROM app.grievances g
            LEFT JOIN app.grievance_locations gl ON gl.grievance_id = g.id
            WHERE g.id = %s OR g.tracking_ref = %s
            LIMIT 1;
            """,
            (parsed_id, ref_or_id),
        ).fetchone()

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found or outside your operational scope.",
            )

        if bool(row[3]):
            return RelapseContext(is_relapse=False)

        lat = float(row[4]) if row[4] is not None else None
        lon = float(row[5]) if row[5] is not None else None
        return detect_relapse_for_grievance(
            conn,
            grievance_id=row[0],
            category_id=str(row[1]),
            latitude=lat,
            longitude=lon,
            created_at=row[2],
        )
