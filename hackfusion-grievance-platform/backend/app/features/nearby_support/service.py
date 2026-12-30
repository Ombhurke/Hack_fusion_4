"""Domain logic for location-scoped nearby grievances, anti-spam weighted votes, and target SLA."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg.errors
from fastapi import HTTPException, status

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_backend_service_transaction
from app.features.department_ai.agent_registry_routes import _require_staff_or_admin
from app.features.nearby_support.schemas import (
    NearbyGrievanceItem,
    NearbyGrievancesResponse,
    OfficerSupportGroupSummary,
    RemoveSupportResponse,
    SupportCounts,
    SupportGrievanceRequest,
    SupportGrievanceResponse,
    TrustTier,
)

# Anti-abuse constants
MAX_RADIUS_METERS = 5000
DEFAULT_RADIUS_METERS = 2500
MAX_DAILY_SUPPORTS_PER_CITIZEN = 10
SURGE_WINDOW_MINUTES = 10
SURGE_UNVERIFIED_THRESHOLD = 5

TIER_WEIGHTS: dict[TrustTier, float] = {
    "photo_verified_report": 1.0,
    "nearby_gps": 0.6,
    "nearby_locality": 0.4,
    "unverified": 0.1,
}

BASE_SLA_HOURS: dict[str, int] = {
    "CRITICAL": 6,
    "HIGH": 18,
    "MEDIUM": 48,
    "LOW": 96,
}

PRIORITY_ORDER = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> int:
    """Great-circle distance in integer meters between two WGS84 points."""
    r = 6_371_000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return int(round(r * c))


def format_distance_band(distance_meters: int | None, basis: str) -> str:
    """Coarse privacy-preserving distance band — never exposes exact home coordinates."""
    if distance_meters is None:
        return "Same locality" if basis == "locality" else "Nearby area"
    if distance_meters < 250:
        return "Within 250 m"
    if distance_meters < 500:
        return "~300–500 m away"
    if distance_meters < 1000:
        rounded = int(round(distance_meters / 100.0) * 100)
        return f"~{rounded} m away"
    km = round(distance_meters / 1000.0, 1)
    return f"~{km} km away"


def classify_trust_tier(
    *,
    distance_meters: int | None,
    radius_meters: int,
    locality_matches: bool,
    has_photo_evidence: bool = False,
) -> tuple[TrustTier, float]:
    """Assign anti-fake-vote verification tier and weight strictly on the server."""
    if has_photo_evidence and distance_meters is not None and distance_meters <= radius_meters:
        return "photo_verified_report", TIER_WEIGHTS["photo_verified_report"]
    if distance_meters is not None and distance_meters <= radius_meters:
        return "nearby_gps", TIER_WEIGHTS["nearby_gps"]
    if locality_matches:
        return "nearby_locality", TIER_WEIGHTS["nearby_locality"]
    return "unverified", TIER_WEIGHTS["unverified"]


def compute_composite_target(
    *,
    base_priority: str | None,
    base_sla_days: int | None,
    supports: SupportCounts,
) -> tuple[str, int, int, str]:
    """Compute recommended priority & faster target hours from severity + verified support.

    Policy invariants (AGENTS.md):
    - Never relies on raw vote count alone (unverified votes carry zero escalation power).
    - Never lowers a CRITICAL/HIGH safety grievance due to low vote count.
    - Blocks automatic acceleration when suspicious_surge_flag is active.
    """
    norm_prio = (base_priority or "MEDIUM").upper()
    if norm_prio not in BASE_SLA_HOURS:
        norm_prio = "MEDIUM"
    base_hours = (
        int(base_sla_days) * 24
        if base_sla_days and int(base_sla_days) > 0
        else BASE_SLA_HOURS[norm_prio]
    )
    base_hours = min(base_hours, BASE_SLA_HOURS[norm_prio]) if norm_prio == "CRITICAL" else base_hours

    if supports.suspicious_surge_flag:
        return (
            norm_prio,
            base_hours,
            base_hours,
            "Suspicious vote surge detected — automatic SLA acceleration paused for officer review.",
        )

    # Verified score EXCLUDES unverified remote votes completely
    verified_score = (
        supports.photo_verified_count * TIER_WEIGHTS["photo_verified_report"]
        + supports.nearby_count * TIER_WEIGHTS["nearby_gps"]
    )

    idx = PRIORITY_ORDER.index(norm_prio)
    target_hours = base_hours
    reason = "Standard SLA target applies (no elevated verified community impact yet)."

    if verified_score >= 4.0:
        idx = min(len(PRIORITY_ORDER) - 1, idx + 2)
        target_hours = max(4, int(round(base_hours * 0.35)))
        reason = (
            f"High verified impact ({supports.photo_verified_count} photo-verified, "
            f"{supports.nearby_count} nearby). Recommended urgent dispatch & faster target."
        )
    elif verified_score >= 1.8:
        idx = min(len(PRIORITY_ORDER) - 1, idx + 1)
        target_hours = max(6, int(round(base_hours * 0.6)))
        reason = (
            f"Multiple verified residents affected ({supports.photo_verified_count} photo-verified, "
            f"{supports.nearby_count} nearby). Faster target window recommended."
        )
    elif supports.photo_verified_count >= 1 or supports.nearby_count >= 1:
        target_hours = max(8, int(round(base_hours * 0.85)))
        reason = "Confirmed by additional nearby resident support; minor schedule acceleration suggested."

    return PRIORITY_ORDER[idx], base_hours, target_hours, reason


def _norm_text(val: str | None) -> str:
    return (val or "").strip().lower()


def _locality_matches(
    req_locality: str | None,
    req_taluka: str | None,
    row_locality: str | None,
    row_taluka: str | None,
) -> bool:
    rl = _norm_text(row_locality)
    rt = _norm_text(row_taluka)
    ql = _norm_text(req_locality)
    qt = _norm_text(req_taluka)
    if ql and rl and (ql in rl or rl in ql):
        return True
    if qt and rt and (qt in rt or rt in qt):
        return True
    return False


def _aggregate_supports(conn: Any, grievance_ids: list[Any]) -> dict[str, SupportCounts]:
    if not grievance_ids:
        return {}
    cutoff = datetime.now(UTC) - timedelta(minutes=SURGE_WINDOW_MINUTES)
    try:
        conn.execute("SAVEPOINT sp_grievance_supports;")
        rows = conn.execute(
            """
            SELECT
                grievance_id,
                COUNT(*)::int AS total_cnt,
                COUNT(*) FILTER (WHERE trust_tier = 'photo_verified_report')::int AS photo_cnt,
                COUNT(*) FILTER (WHERE trust_tier IN ('nearby_gps', 'nearby_locality'))::int AS nearby_cnt,
                COUNT(*) FILTER (WHERE trust_tier = 'unverified')::int AS unverified_cnt,
                COALESCE(SUM(weight), 0)::float AS w_sum,
                COUNT(*) FILTER (
                    WHERE trust_tier IN ('unverified', 'nearby_locality')
                      AND created_at >= %s
                )::int AS recent_low_trust
            FROM app.grievance_supports
            WHERE grievance_id = ANY(%s)
            GROUP BY grievance_id;
            """,
            (cutoff, grievance_ids),
        ).fetchall()
        conn.execute("RELEASE SAVEPOINT sp_grievance_supports;")
    except psycopg.errors.Error:
        conn.execute("ROLLBACK TO SAVEPOINT sp_grievance_supports;")
        return {}
    out: dict[str, SupportCounts] = {}
    for gid, tot, photo, nearby, unv, wsum, surge in rows:
        out[str(gid)] = SupportCounts(
            total_supporters=int(tot or 0),
            photo_verified_count=int(photo or 0),
            nearby_count=int(nearby or 0),
            unverified_count=int(unv or 0),
            weighted_score=round(float(wsum or 0.0), 2),
            suspicious_surge_flag=int(surge or 0) >= SURGE_UNVERIFIED_THRESHOLD,
        )
    return out


def list_nearby_grievances(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    latitude: float | None = None,
    longitude: float | None = None,
    radius_meters: int = DEFAULT_RADIUS_METERS,
    locality: str | None = None,
    taluka: str | None = None,
) -> NearbyGrievancesResponse:
    """Return ONLY nearby, non-sensitive grievances with zero complainant PII."""
    safe_radius = max(250, min(int(radius_meters), MAX_RADIUS_METERS))
    has_gps = latitude is not None and longitude is not None
    has_loc = bool(_norm_text(locality) or _norm_text(taluka))
    basis = "gps" if has_gps else ("locality" if has_loc else "none")
    if basis == "none":
        return NearbyGrievancesResponse(radius_meters=safe_radius, location_basis="none", items=[])

    from app.features.versioned_policy.evaluator import get_authoritative_protected_category_ids

    protected_ids = sorted(get_authoritative_protected_category_ids("V4"))
    with open_backend_service_transaction(settings) as conn:
        rows = conn.execute(
            """
            SELECT
                g.id,
                g.tracking_ref,
                g.citizen_user_id,
                COALESCE(g.title, ''),
                COALESCE(g.public_summary, ''),
                cm.category_name,
                d.department_name,
                g.broad_locality,
                g.broad_taluka,
                g.status,
                g.priority,
                g.sla_due_at,
                g.created_at,
                cm.sla_days,
                ST_Y(gl.exact_point::geometry) AS lat,
                ST_X(gl.exact_point::geometry) AS lon
            FROM app.grievances g
            LEFT JOIN app.category_master cm ON cm.category_id = g.category_id
            LEFT JOIN app.departments d ON d.id = g.department_id
            LEFT JOIN app.grievance_locations gl ON gl.grievance_id = g.id
            WHERE COALESCE(g.is_sensitive, false) = false
              AND COALESCE(g.identity_hiding, false) = false
              AND COALESCE(cm.sensitive, false) = false
              AND COALESCE(cm.identity_hiding, false) = false
              AND NOT (UPPER(COALESCE(g.category_id, '')) = ANY(%s))
              AND g.status NOT IN ('CLOSED', 'REJECTED', 'DRAFT', 'WITHDRAWN')
            ORDER BY g.created_at DESC
            LIMIT 250;
            """,
            (protected_ids,),
        ).fetchall()

        matched: list[tuple[tuple[Any, ...], int | None]] = []
        for row in rows:
            row_loc, row_tal = row[7], row[8]
            row_lat, row_lon = row[14], row[15]
            dist: int | None = None
            if has_gps and row_lat is not None and row_lon is not None:
                dist = haversine_meters(latitude, longitude, float(row_lat), float(row_lon))  # type: ignore[arg-type]
                if dist <= safe_radius:
                    matched.append((row, dist))
                    continue
            if _locality_matches(locality, taluka, row_loc, row_tal):
                matched.append((row, dist))

        gids = [r[0] for r, _ in matched]
        support_map = _aggregate_supports(conn, gids)

        my_supported: set[str] = set()
        if gids:
            try:
                conn.execute("SAVEPOINT sp_my_supports;")
                my_rows = conn.execute(
                    """
                    SELECT grievance_id
                    FROM app.grievance_supports
                    WHERE citizen_user_id = %s AND grievance_id = ANY(%s);
                    """,
                    (actor.user_id, gids),
                ).fetchall()
                conn.execute("RELEASE SAVEPOINT sp_my_supports;")
                my_supported = {str(r[0]) for r in my_rows}
            except psycopg.errors.Error:
                conn.execute("ROLLBACK TO SAVEPOINT sp_my_supports;")

    items: list[NearbyGrievanceItem] = []
    for row, dist in matched:
        gid = str(row[0])
        counts = support_map.get(gid, SupportCounts())
        _, _, target_hrs, _ = compute_composite_target(
            base_priority=row[10],
            base_sla_days=row[13],
            supports=counts,
        )
        items.append(
            NearbyGrievanceItem(
                grievance_id=gid,
                tracking_ref=str(row[1]),
                title=str(row[3]) or "Civic Issue",
                public_summary=str(row[4]) or str(row[3]) or "",
                category_name=str(row[5]) if row[5] else None,
                department_name=str(row[6]) if row[6] else None,
                broad_locality=str(row[7]) if row[7] else None,
                broad_taluka=str(row[8]) if row[8] else None,
                distance_band=format_distance_band(dist, basis),
                distance_meters=dist,
                status=str(row[9]),
                priority=str(row[10]) if row[10] else None,
                sla_due_at=row[11],
                created_at=row[12],
                supports=counts,
                has_supported=gid in my_supported,
                is_own_report=str(row[2]) == str(actor.user_id),
                recommended_target_hours=target_hrs,
            )
        )

    items.sort(key=lambda it: (it.distance_meters is None, it.distance_meters or 999999, -it.supports.weighted_score))
    return NearbyGrievancesResponse(
        radius_meters=safe_radius,
        location_basis=basis,  # type: ignore[arg-type]
        items=items[:60],
        total=len(items),
    )


def _lookup_grievance_row(conn: Any, ref_or_id: str) -> tuple[Any, ...] | None:
    cleaned = ref_or_id.strip()
    try:
        gid = uuid.UUID(cleaned)
        cond, val = "g.id = %s", gid
    except ValueError:
        cond, val = "UPPER(g.tracking_ref) = UPPER(%s)", cleaned
    from app.features.versioned_policy.evaluator import get_authoritative_protected_category_ids

    protected_ids = sorted(get_authoritative_protected_category_ids("V4"))
    return conn.execute(
        f"""
        SELECT
            g.id, g.tracking_ref, g.citizen_user_id,
            (COALESCE(g.is_sensitive, false) OR COALESCE(g.identity_hiding, false)) AS is_sensitive,
            (COALESCE(cm.sensitive, false) OR COALESCE(cm.identity_hiding, false)
             OR UPPER(COALESCE(g.category_id, '')) = ANY(%s)) AS cat_sensitive,
            g.broad_locality, g.broad_taluka, g.priority, cm.sla_days,
            g.status, ST_Y(gl.exact_point::geometry), ST_X(gl.exact_point::geometry)
        FROM app.grievances g
        LEFT JOIN app.category_master cm ON cm.category_id = g.category_id
        LEFT JOIN app.grievance_locations gl ON gl.grievance_id = g.id
        WHERE {cond};
        """,
        (protected_ids, val),
    ).fetchone()


def add_grievance_support(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    payload: SupportGrievanceRequest,
    settings: Settings,
) -> SupportGrievanceResponse:
    """Record 1 verified nearby support vote per citizen with anti-spam rate limit."""
    with open_backend_service_transaction(settings) as conn:
        grow = _lookup_grievance_row(conn, ref_or_id)
        if (
            grow is None
            or bool(grow[3])
            or bool(grow[4])
            or str(grow[9] or "").upper() in {"CLOSED", "REJECTED", "DRAFT", "WITHDRAWN"}
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Nearby grievance not found or unavailable for community support.",
            )
        gid, tracking_ref = grow[0], str(grow[1])
        if str(grow[2]) == str(actor.user_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="You already submitted this grievance — your report is counted automatically.",
            )

        # Daily per-citizen anti-spam limit
        day_ago = datetime.now(UTC) - timedelta(hours=24)
        try:
            conn.execute("SAVEPOINT sp_support_limit;")
            recent_cnt = conn.execute(
                """
                SELECT COUNT(*)::int
                FROM app.grievance_supports
                WHERE citizen_user_id = %s AND created_at >= %s;
                """,
                (actor.user_id, day_ago),
            ).fetchone()[0]
            conn.execute("RELEASE SAVEPOINT sp_support_limit;")
        except psycopg.errors.UndefinedTable as exc:
            conn.execute("ROLLBACK TO SAVEPOINT sp_support_limit;")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "Community support table is not migrated yet. "
                    "Apply supabase/migrations/20261230000300_nearby_grievance_support_groups.sql."
                ),
            ) from exc
        if int(recent_cnt or 0) >= MAX_DAILY_SUPPORTS_PER_CITIZEN:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Daily limit reached ({MAX_DAILY_SUPPORTS_PER_CITIZEN} nearby supports per 24h).",
            )

        dist: int | None = None
        if payload.latitude is not None and payload.longitude is not None and grow[10] is not None and grow[11] is not None:
            dist = haversine_meters(payload.latitude, payload.longitude, float(grow[10]), float(grow[11]))
        loc_match = _locality_matches(payload.locality, payload.taluka, grow[5], grow[6])

        tier, weight = classify_trust_tier(
            distance_meters=dist,
            radius_meters=DEFAULT_RADIUS_METERS,
            locality_matches=loc_match,
        )
        # Reject clearly out-of-area remote attempts if they have neither GPS proximity nor locality match
        if tier == "unverified":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Only citizens within the affected area (matching GPS radius or locality) "
                    "can confirm this grievance."
                ),
            )

        conn.execute(
            """
            INSERT INTO app.grievance_supports
                (grievance_id, citizen_user_id, trust_tier, weight, distance_meters, support_note)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (grievance_id, citizen_user_id) DO NOTHING;
            """,
            (gid, actor.user_id, tier, weight, dist, (payload.note or "").strip() or None),
        )
        counts = _aggregate_supports(conn, [gid]).get(str(gid), SupportCounts())
        rec_prio, _, rec_hrs, _ = compute_composite_target(
            base_priority=grow[7],
            base_sla_days=grow[8],
            supports=counts,
        )

    return SupportGrievanceResponse(
        grievance_id=str(gid),
        tracking_ref=tracking_ref,
        trust_tier=tier,
        weight=weight,
        distance_meters=dist,
        supports=counts,
        recommended_priority=rec_prio,
        recommended_target_hours=rec_hrs,
        message=(
            "Thank you — your verified nearby support has been recorded."
            if not counts.suspicious_surge_flag
            else "Recorded, and flagged for officer review due to rapid vote activity."
        ),
    )


def remove_grievance_support(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    settings: Settings,
) -> RemoveSupportResponse:
    with open_backend_service_transaction(settings) as conn:
        grow = _lookup_grievance_row(conn, ref_or_id)
        if grow is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grievance not found.")
        gid, tracking_ref = grow[0], str(grow[1])
        cur = conn.execute(
            """
            DELETE FROM app.grievance_supports
            WHERE grievance_id = %s AND citizen_user_id = %s;
            """,
            (gid, actor.user_id),
        )
        removed = (cur.rowcount or 0) > 0
        counts = _aggregate_supports(conn, [gid]).get(str(gid), SupportCounts())
    return RemoveSupportResponse(
        grievance_id=str(gid),
        tracking_ref=tracking_ref,
        removed=removed,
        supports=counts,
    )


def get_officer_support_summary(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    settings: Settings,
) -> OfficerSupportGroupSummary:
    """Authorized officer view of weighted support breakdown & contractor target briefing."""
    _require_staff_or_admin(actor, settings)
    with open_backend_service_transaction(settings) as conn:
        grow = _lookup_grievance_row(conn, ref_or_id)
        if grow is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grievance not found.")
        gid, tracking_ref = grow[0], str(grow[1])
        counts = _aggregate_supports(conn, [gid]).get(str(gid), SupportCounts())
        rec_prio, base_hrs, rec_hrs, reason = compute_composite_target(
            base_priority=grow[7],
            base_sla_days=grow[8],
            supports=counts,
        )

    briefing = (
        f"PRIORITY DISPATCH — {tracking_ref}\n"
        f"Priority: {rec_prio} (base: {grow[7] or 'MEDIUM'})\n"
        f"Verified community impact: {counts.total_supporters} supporter(s) "
        f"({counts.photo_verified_count} photo-verified, {counts.nearby_count} nearby, "
        f"{counts.unverified_count} unverified excluded from SLA).\n"
        f"Target completion window: within {rec_hrs} hour(s) (standard: {base_hrs}h).\n"
        f"Please confirm acceptance & scheduled visit time via WhatsApp or Email."
    )

    return OfficerSupportGroupSummary(
        grievance_id=str(gid),
        tracking_ref=tracking_ref,
        base_priority=str(grow[7] or "MEDIUM"),
        recommended_priority=rec_prio,
        base_sla_hours=base_hrs,
        recommended_target_hours=rec_hrs,
        acceleration_reason=reason,
        supports=counts,
        contractor_briefing_text=briefing,
    )
