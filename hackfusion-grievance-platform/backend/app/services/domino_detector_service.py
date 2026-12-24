"""Cross-Department Domino Effect Detector (#3).

Detects when an active grievance is within 100m and 21 days of an active
grievance owned by a DIFFERENT municipal department (e.g. Water Supply leak
near a Road pothole, or Drainage work near underground Electricity lines) and
recommends a safe execution sequence to prevent duplicate digging/rework.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import HTTPException, status
from psycopg import Connection
from pydantic import BaseModel

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction

DOMINO_RADIUS_METERS = 100
DOMINO_WINDOW_DAYS = 21

# Lower rank = should execute FIRST before surface/finishing departments
_SUBSURFACE_FIRST_KEYWORDS = ("water", "drain", "sewer", "pipe", "sanitation", "electric", "power", "cable")
_SURFACE_LAST_KEYWORDS = ("road", "pwd", "pothole", "footpath", "resurfac", "street")


class DominoCoordinationContext(BaseModel):
    """Cross-department spatial-temporal dependency alert."""

    has_cross_dept_dependency: bool = False
    peer_grievance_id: uuid.UUID | None = None
    peer_tracking_ref: str | None = None
    peer_department_name: str | None = None
    peer_category_id: str | None = None
    distance_meters: int | None = None
    recommended_sequence: str | None = None
    coordination_reason: str | None = None


def _is_subsurface(dept_or_cat: str) -> bool:
    low = dept_or_cat.lower()
    return any(k in low for k in _SUBSURFACE_FIRST_KEYWORDS)


def _is_surface(dept_or_cat: str) -> bool:
    low = dept_or_cat.lower()
    return any(k in low for k in _SURFACE_LAST_KEYWORDS)


def recommend_sequence(
    dept_a: str,
    cat_a: str,
    dept_b: str,
    cat_b: str,
) -> str:
    """Determine which department should act first to avoid duplicate digging/rework."""
    a_sub = _is_subsurface(f"{dept_a} {cat_a}")
    b_sub = _is_subsurface(f"{dept_b} {cat_b}")
    a_surf = _is_surface(f"{dept_a} {cat_a}")
    b_surf = _is_surface(f"{dept_b} {cat_b}")

    if b_sub and a_surf:
        return f"Resolve {dept_b} BEFORE {dept_a} surface work"
    if a_sub and b_surf:
        return f"Resolve {dept_a} BEFORE {dept_b} surface work"
    return f"Coordinate joint field inspection between {dept_a} and {dept_b}"


def detect_domino_dependency(
    conn: Connection,
    *,
    grievance_id: uuid.UUID,
    department_id: uuid.UUID,
    department_name: str,
    category_id: str,
    latitude: float | None,
    longitude: float | None,
    created_at: datetime,
    radius_meters: int = DOMINO_RADIUS_METERS,
    window_days: int = DOMINO_WINDOW_DAYS,
) -> DominoCoordinationContext:
    """Detect active peer grievance from a different department within 100m & 21 days."""
    if latitude is None or longitude is None:
        return DominoCoordinationContext(has_cross_dept_dependency=False)

    try:
        row = conn.execute(
            """
            SELECT
                peer.id,
                peer.tracking_ref,
                d.department_name,
                peer.category_id,
                ROUND(
                    extensions.ST_Distance(
                        peer_loc.exact_point,
                        extensions.ST_SetSRID(
                            extensions.ST_MakePoint(%s, %s),
                            4326
                        )::extensions.geography
                    )
                )::int AS dist_m
            FROM app.grievances peer
            JOIN app.grievance_locations peer_loc ON peer_loc.grievance_id = peer.id
            JOIN app.departments d ON d.id = peer.department_id
            WHERE peer.id != %s
              AND peer.department_id != %s
              AND peer.is_sensitive = false
              AND peer.status NOT IN ('DRAFT', 'RESOLVED', 'CLOSED')
              AND peer_loc.exact_point IS NOT NULL
              AND peer.created_at >= (%s::timestamptz - (%s || ' days')::interval)
              AND peer.created_at <= (%s::timestamptz + (%s || ' days')::interval)
              AND extensions.ST_DWithin(
                    peer_loc.exact_point,
                    extensions.ST_SetSRID(
                        extensions.ST_MakePoint(%s, %s),
                        4326
                    )::extensions.geography,
                    %s
                  )
            ORDER BY dist_m ASC, peer.created_at ASC
            LIMIT 1;
            """,
            (
                longitude,
                latitude,
                grievance_id,
                department_id,
                created_at,
                window_days,
                created_at,
                window_days,
                longitude,
                latitude,
                radius_meters,
            ),
        ).fetchone()
    except Exception:
        return DominoCoordinationContext(has_cross_dept_dependency=False)

    if row is None:
        return DominoCoordinationContext(has_cross_dept_dependency=False)

    peer_id = row[0]
    peer_ref = str(row[1])
    peer_dept = str(row[2])
    peer_cat = str(row[3])
    dist_m = int(row[4]) if row[4] is not None else 0

    sequence = recommend_sequence(department_name, category_id, peer_dept, peer_cat)
    reason = f"Joint Action · {dist_m}m from {peer_ref} ({peer_dept}) — {sequence}"

    return DominoCoordinationContext(
        has_cross_dept_dependency=True,
        peer_grievance_id=peer_id,
        peer_tracking_ref=peer_ref,
        peer_department_name=peer_dept,
        peer_category_id=peer_cat,
        distance_meters=dist_m,
        recommended_sequence=sequence,
        coordination_reason=reason,
    )


def get_grievance_domino_status(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    settings: Settings,
) -> DominoCoordinationContext:
    """On-demand cross-department Domino check under verified staff RLS."""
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
                g.department_id,
                d.department_name,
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
            JOIN app.departments d ON d.id = g.department_id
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

        if bool(row[5]):
            return DominoCoordinationContext(has_cross_dept_dependency=False)

        lat = float(row[6]) if row[6] is not None else None
        lon = float(row[7]) if row[7] is not None else None
        return detect_domino_dependency(
            conn,
            grievance_id=row[0],
            department_id=row[1],
            department_name=str(row[2]),
            category_id=str(row[3]),
            latitude=lat,
            longitude=lon,
            created_at=row[4],
        )
