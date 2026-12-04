"""Transactional PostgreSQL data-access services for LokSuno citizen API."""

from __future__ import annotations

import json
import math
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg
from fastapi import HTTPException, status

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import record_audit_event
from app.schemas.citizen import (
    ALLOWED_RADIUS_SEARCH_PRESETS,
    AreaSearchGrievanceItem,
    AreaSearchRequest,
    AreaSearchResponse,
    CategoryMasterItem,
    CitizenHeatmapResponse,
    CitizenMapLayersResponse,
    CitizenProfileResponse,
    CreateGrievanceRequest,
    GrievanceAttachmentItem,
    GrievanceDetailResponse,
    GrievanceFilterGroup,
    GrievanceListItem,
    GrievanceListResponse,
    GrievanceLocationDetail,
    GrievanceStatusHistoryItem,
    GrievanceSummaryCounts,
    HeatmapCellItem,
    JurisdictionItem,
    MapBoundaryFeatureItem,
    MapGrievanceMarkerItem,
    MapLayerMetadata,
    RadiusSearchGrievanceItem,
    RadiusSearchResponse,
    UpdateCitizenProfileRequest,
    status_to_filter_group,
    status_to_label,
)

_IST = ZoneInfo("Asia/Kolkata")


def _compute_working_day_sla(created_at: datetime, sla_days: int, is_exempt_24x7: bool) -> datetime:
    """Compute SLA deadline using calendar days (24x7) or Mon-Fri working days (Asia/Kolkata)."""
    local_dt = created_at.astimezone(_IST)
    if is_exempt_24x7:
        return local_dt + timedelta(days=sla_days)

    cursor = local_dt
    remaining = sla_days
    while remaining > 0:
        cursor = cursor + timedelta(days=1)
        if cursor.isoweekday() <= 5:
            remaining -= 1
    return cursor


def get_citizen_profile(
    citizen: AuthenticatedCitizen,
    settings: Settings,
) -> CitizenProfileResponse:
    """Return current authenticated citizen profile strictly via RLS."""
    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        row = conn.execute(
            """
            SELECT id, display_name, preferred_language, created_at, updated_at
            FROM app.user_profiles
            WHERE id = %s;
            """,
            (citizen.user_id,),
        ).fetchone()

    if row is None:
        return CitizenProfileResponse(
            id=citizen.user_id,
            email=citizen.email,
            display_name=None,
            preferred_language="en",
            profile_complete=False,
        )

    display_name = row[1]
    return CitizenProfileResponse(
        id=row[0],
        email=citizen.email,
        display_name=display_name,
        preferred_language=row[2],
        profile_complete=bool(display_name and str(display_name).strip()),
        created_at=row[3],
        updated_at=row[4],
    )


def upsert_citizen_profile(
    citizen: AuthenticatedCitizen,
    payload: UpdateCitizenProfileRequest,
    settings: Settings,
) -> CitizenProfileResponse:
    """Create or update permitted profile fields for the authenticated citizen only."""
    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        row = conn.execute(
            """
            INSERT INTO app.user_profiles (id, display_name, preferred_language)
            VALUES (%s, %s, %s)
            ON CONFLICT (id) DO UPDATE
            SET display_name = EXCLUDED.display_name,
                preferred_language = EXCLUDED.preferred_language,
                updated_at = now()
            RETURNING id, display_name, preferred_language, created_at, updated_at;
            """,
            (citizen.user_id, payload.display_name, payload.preferred_language),
        ).fetchone()

        assert row is not None
        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=None,
                actor_user_id=citizen.user_id,
                actor_kind="citizen",
                action="CITIZEN_PROFILE_UPDATED",
                target_table="app.user_profiles",
                target_id=str(citizen.user_id),
                outcome="SUCCEEDED",
                safe_metadata={"preferred_language": payload.preferred_language},
            ),
            allow_unprovisioned_fallback=True,
        )

    return CitizenProfileResponse(
        id=row[0],
        email=citizen.email,
        display_name=row[1],
        preferred_language=row[2],
        profile_complete=True,
        created_at=row[3],
        updated_at=row[4],
    )


def list_categories(
    citizen: AuthenticatedCitizen,
    settings: Settings,
) -> list[CategoryMasterItem]:
    """Load approved categories and read-only department mappings from PostgreSQL."""
    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        rows = conn.execute(
            """
            SELECT
                cm.category_id,
                cm.category_name,
                cm.subcategory,
                d.id,
                d.source_department_id,
                d.department_name,
                cm.sla_days,
                cm.default_priority,
                cm.sensitive,
                cm.identity_hiding
            FROM app.category_master cm
            JOIN app.departments d ON d.id = cm.responsible_department_id
            ORDER BY cm.category_id ASC;
            """
        ).fetchall()

    return [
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
        for r in rows
    ]


def list_taluka_jurisdictions(
    citizen: AuthenticatedCitizen,
    settings: Settings,
) -> list[JurisdictionItem]:
    """Load approved TALUKA-level jurisdictions from PostgreSQL."""
    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        rows = conn.execute(
            """
            SELECT id, jurisdiction_code, name, jurisdiction_level
            FROM app.jurisdictions
            WHERE jurisdiction_level = 'TALUKA'
            ORDER BY name ASC;
            """
        ).fetchall()

    return [
        JurisdictionItem(
            id=r[0],
            jurisdiction_code=r[1],
            name=r[2],
            jurisdiction_level=r[3],
        )
        for r in rows
    ]


def create_manual_grievance(
    citizen: AuthenticatedCitizen,
    payload: CreateGrievanceRequest,
    settings: Settings,
) -> GrievanceDetailResponse:
    """Create grievance, private details, locality record, and initial status atomically."""
    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        profile = conn.execute(
            """
            SELECT display_name, preferred_language
            FROM app.user_profiles
            WHERE id = %s;
            """,
            (citizen.user_id,),
        ).fetchone()
        if profile is None or not (profile[0] and str(profile[0]).strip()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please complete your citizen profile before raising a grievance.",
            )

        cat_row = conn.execute(
            """
            SELECT
                cm.category_id,
                cm.category_name,
                cm.subcategory,
                cm.responsible_department_id,
                d.department_name,
                d.is_exempt_24x7,
                cm.sla_days,
                cm.sensitive,
                cm.identity_hiding,
                cm.default_priority,
                cm.auto_resolution_allowed
            FROM app.category_master cm
            JOIN app.departments d ON d.id = cm.responsible_department_id
            WHERE cm.category_id = %s;
            """,
            (payload.category_id.strip(),),
        ).fetchone()
        if cat_row is None or cat_row[2] != payload.subcategory:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Selected category and subcategory combination is invalid.",
            )

        juris_row = conn.execute(
            """
            SELECT id, name
            FROM app.jurisdictions
            WHERE id = %s AND jurisdiction_level = 'TALUKA';
            """,
            (payload.jurisdiction_id,),
        ).fetchone()
        if juris_row is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Selected taluka is invalid.",
            )

        (
            category_id,
            category_name,
            subcategory,
            department_id,
            department_name,
            is_exempt_24x7,
            sla_days,
            is_sensitive,
            identity_hiding,
            default_priority,
            auto_resolution_allowed,
        ) = cat_row
        jurisdiction_id, taluka_name = juris_row
        preferred_language = profile[1] or "en"
        reporter_name = str(profile[0]).strip()

        now_utc = datetime.now(_IST)
        sla_due_at = _compute_working_day_sla(now_utc, sla_days, bool(is_exempt_24x7))

        if is_sensitive:
            public_summary = f"Protected sensitive grievance in {taluka_name} ({category_name})."
        else:
            compact = " ".join(payload.description.split())
            public_summary = compact[:240]

        g_row = None
        for _ in range(5):
            tracking_ref = f"LS-{now_utc.year}-{secrets.token_hex(4).upper()}"
            try:
                g_row = conn.execute(
                    """
                    INSERT INTO app.grievances (
                        tracking_ref,
                        citizen_user_id,
                        category_id,
                        department_id,
                        jurisdiction_id,
                        assigned_officer_id,
                        status,
                        priority,
                        is_sensitive,
                        identity_hiding,
                        auto_resolution_allowed,
                        title,
                        public_summary,
                        broad_taluka,
                        broad_locality,
                        preferred_language,
                        sla_due_at,
                        sla_calendar_version
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, NULL,
                        'SUBMITTED', %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, 'MAHARASHTRA-DEFAULT-V1'
                    )
                    RETURNING id, tracking_ref, created_at, updated_at;
                    """,
                    (
                        tracking_ref,
                        citizen.user_id,
                        category_id,
                        department_id,
                        jurisdiction_id,
                        default_priority,
                        is_sensitive,
                        identity_hiding,
                        auto_resolution_allowed,
                        payload.title,
                        public_summary,
                        taluka_name,
                        payload.locality,
                        preferred_language,
                        sla_due_at,
                    ),
                ).fetchone()
                break
            except psycopg.errors.UniqueViolation:
                continue

        if g_row is None:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Unable to allocate a unique grievance reference. Please try again.",
            )

        grievance_id, tracking_ref, created_at, updated_at = g_row

        conn.execute(
            """
            INSERT INTO app.grievance_private_details (
                grievance_id,
                raw_complaint_text,
                reporter_display_name
            )
            VALUES (%s, %s, %s);
            """,
            (
                grievance_id,
                payload.description,
                None if identity_hiding else reporter_name,
            ),
        )

        if payload.location is None:
            conn.execute(
                """
                INSERT INTO app.grievance_locations (
                    grievance_id,
                    exact_point,
                    location_source
                )
                VALUES (%s, NULL, 'LOCALITY_FALLBACK');
                """,
                (grievance_id,),
            )
            location_detail = GrievanceLocationDetail(location_source="LOCALITY_FALLBACK")
        else:
            server_now_utc = datetime.now(UTC)
            raw_captured = payload.location.captured_at
            if raw_captured is None:
                captured_ts = server_now_utc
            else:
                aware_captured = (
                    raw_captured.replace(tzinfo=UTC)
                    if raw_captured.tzinfo is None
                    else raw_captured.astimezone(UTC)
                )
                captured_ts = min(aware_captured, server_now_utc)

            # PostGIS geography Point expects (longitude, latitude) in EPSG:4326 (WGS84).
            conn.execute(
                """
                INSERT INTO app.grievance_locations (
                    grievance_id,
                    exact_point,
                    location_source,
                    accuracy_metres,
                    consent_granted_at,
                    captured_at,
                    confirmed_by_citizen_at
                )
                VALUES (
                    %s,
                    extensions.ST_SetSRID(
                        extensions.ST_MakePoint(%s, %s), 4326
                    )::extensions.geography,
                    'BROWSER_GPS_CONFIRMED',
                    %s,
                    %s,
                    %s,
                    %s
                );
                """,
                (
                    grievance_id,
                    payload.location.longitude,
                    payload.location.latitude,
                    payload.location.accuracy_metres,
                    server_now_utc,
                    captured_ts,
                    server_now_utc,
                ),
            )
            location_detail = GrievanceLocationDetail(
                location_source="BROWSER_GPS_CONFIRMED",
                latitude=payload.location.latitude,
                longitude=payload.location.longitude,
                accuracy_metres=payload.location.accuracy_metres,
                captured_at=captured_ts,
                confirmed_by_citizen_at=server_now_utc,
            )

        hist_row = conn.execute(
            """
            INSERT INTO app.grievance_status_history (
                grievance_id,
                from_status,
                to_status,
                changed_by_user_id,
                actor_kind,
                reason_code,
                safe_note
            )
            VALUES (
                %s, NULL, 'SUBMITTED', %s, 'citizen', 'CITIZEN_SUBMITTED',
                'Grievance submitted via LokSuno citizen portal.'
            )
            RETURNING id, created_at;
            """,
            (grievance_id, citizen.user_id),
        ).fetchone()
        assert hist_row is not None

        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=grievance_id,
                actor_user_id=citizen.user_id,
                actor_kind="citizen",
                action="GRIEVANCE_SUBMITTED",
                target_table="app.grievances",
                target_id=str(grievance_id),
                policy_version="CATEGORY_MASTER_V1",
                outcome="SUCCEEDED",
                safe_metadata={
                    "tracking_ref": tracking_ref,
                    "category_id": category_id,
                    "department_id": str(department_id),
                    "is_sensitive": bool(is_sensitive),
                    "identity_hiding": bool(identity_hiding),
                },
            ),
            allow_unprovisioned_fallback=True,
        )

        # Enqueue Phase 3 classification workflow run/job inside intake tx.
        try:
            conn.execute("SAVEPOINT sp_enqueue_classification")
            conn.execute(
                "SELECT app.enqueue_grievance_classification_job(%s, %s)",
                (str(grievance_id), f"classify:{grievance_id}:v1"),
            )
            conn.execute("RELEASE SAVEPOINT sp_enqueue_classification")
        except psycopg.errors.UndefinedFunction:
            conn.execute("ROLLBACK TO SAVEPOINT sp_enqueue_classification")

    return GrievanceDetailResponse(
        id=grievance_id,
        tracking_ref=tracking_ref,
        title=payload.title,
        description=payload.description,
        category_id=category_id,
        category_name=category_name,
        subcategory=subcategory,
        department_name=department_name,
        taluka_name=taluka_name,
        locality=payload.locality,
        canonical_status="SUBMITTED",
        status_label=status_to_label("SUBMITTED"),
        priority=default_priority,
        is_sensitive=is_sensitive,
        identity_hiding=identity_hiding,
        sla_days=sla_days,
        sla_due_at=sla_due_at,
        created_at=created_at,
        updated_at=updated_at,
        status_history=[
            GrievanceStatusHistoryItem(
                id=hist_row[0],
                from_status=None,
                to_status="SUBMITTED",
                to_status_label=status_to_label("SUBMITTED"),
                actor_kind="citizen",
                reason_code="CITIZEN_SUBMITTED",
                safe_note="Grievance submitted via LokSuno citizen portal.",
                created_at=hist_row[1],
            )
        ],
        location=location_detail,
    )


def list_citizen_grievances(
    citizen: AuthenticatedCitizen,
    status_filter: GrievanceFilterGroup,
    settings: Settings,
) -> GrievanceListResponse:
    """List grievances belonging only to the signed-in citizen with live database counts."""
    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        rows = conn.execute(
            """
            SELECT
                g.id,
                g.tracking_ref,
                g.title,
                g.category_id,
                cm.category_name,
                cm.subcategory,
                d.department_name,
                COALESCE(g.broad_taluka, j.name, '') AS taluka_name,
                COALESCE(g.broad_locality, '') AS locality,
                g.status,
                g.is_sensitive,
                cm.sla_days,
                g.sla_due_at,
                g.created_at,
                g.updated_at
            FROM app.grievances g
            JOIN app.category_master cm ON cm.category_id = g.category_id
            JOIN app.departments d ON d.id = g.department_id
            LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
            WHERE g.citizen_user_id = %s
            ORDER BY g.created_at DESC;
            """,
            (citizen.user_id,),
        ).fetchall()

    counts_map = {"under_review": 0, "in_progress": 0, "resolved": 0, "closed": 0}
    all_items: list[GrievanceListItem] = []

    for r in rows:
        canonical = str(r[9])
        group = status_to_filter_group(canonical)
        counts_map[group] += 1
        item = GrievanceListItem(
            id=r[0],
            tracking_ref=r[1],
            title=r[2],
            category_id=r[3],
            category_name=r[4],
            subcategory=r[5],
            department_name=r[6],
            taluka_name=r[7],
            locality=r[8],
            canonical_status=canonical,
            status_label=status_to_label(canonical),
            status_group=group,
            is_sensitive=r[10],
            sla_days=r[11],
            sla_due_at=r[12],
            created_at=r[13],
            updated_at=r[14],
        )
        if status_filter == "all" or item.status_group == status_filter:
            all_items.append(item)

    return GrievanceListResponse(
        counts=GrievanceSummaryCounts(
            total=len(rows),
            under_review=counts_map["under_review"],
            in_progress=counts_map["in_progress"],
            resolved=counts_map["resolved"],
            closed=counts_map["closed"],
        ),
        items=all_items,
    )


def get_citizen_grievance_detail(
    citizen: AuthenticatedCitizen,
    ref_or_id: str,
    settings: Settings,
) -> GrievanceDetailResponse:
    """Fetch a single citizen-owned grievance by UUID or tracking_ref with status history."""
    lookup = ref_or_id.strip()
    try:
        parsed_uuid: uuid.UUID | None = uuid.UUID(lookup)
    except ValueError:
        parsed_uuid = None

    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        if parsed_uuid is not None:
            row = conn.execute(
                """
                SELECT
                    g.id,
                    g.tracking_ref,
                    g.title,
                    COALESCE(pd.raw_complaint_text, g.public_summary) AS full_description,
                    g.category_id,
                    cm.category_name,
                    cm.subcategory,
                    d.department_name,
                    COALESCE(g.broad_taluka, j.name, '') AS taluka_name,
                    COALESCE(g.broad_locality, '') AS locality,
                    g.status,
                    g.priority,
                    g.is_sensitive,
                    g.identity_hiding,
                    cm.sla_days,
                    g.sla_due_at,
                    g.created_at,
                    g.updated_at
                FROM app.grievances g
                JOIN app.category_master cm ON cm.category_id = g.category_id
                JOIN app.departments d ON d.id = g.department_id
                LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
                LEFT JOIN app.grievance_private_details pd ON pd.grievance_id = g.id
                WHERE g.id = %s AND g.citizen_user_id = %s;
                """,
                (parsed_uuid, citizen.user_id),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT
                    g.id,
                    g.tracking_ref,
                    g.title,
                    COALESCE(pd.raw_complaint_text, g.public_summary) AS full_description,
                    g.category_id,
                    cm.category_name,
                    cm.subcategory,
                    d.department_name,
                    COALESCE(g.broad_taluka, j.name, '') AS taluka_name,
                    COALESCE(g.broad_locality, '') AS locality,
                    g.status,
                    g.priority,
                    g.is_sensitive,
                    g.identity_hiding,
                    cm.sla_days,
                    g.sla_due_at,
                    g.created_at,
                    g.updated_at
                FROM app.grievances g
                JOIN app.category_master cm ON cm.category_id = g.category_id
                JOIN app.departments d ON d.id = g.department_id
                LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
                LEFT JOIN app.grievance_private_details pd ON pd.grievance_id = g.id
                WHERE g.tracking_ref = %s AND g.citizen_user_id = %s;
                """,
                (lookup, citizen.user_id),
            ).fetchone()

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found.",
            )

        grievance_id = row[0]
        hist_rows = conn.execute(
            """
            SELECT id, from_status, to_status, actor_kind, reason_code, safe_note, created_at
            FROM app.grievance_status_history
            WHERE grievance_id = %s
            ORDER BY created_at ASC;
            """,
            (grievance_id,),
        ).fetchall()

        attachment_rows = conn.execute(
            """
            SELECT
                id,
                grievance_id,
                original_filename,
                COALESCE(verified_mime_type, declared_mime_type),
                file_size_bytes,
                sha256,
                scan_status,
                visibility,
                created_at
            FROM app.grievance_attachments
            WHERE grievance_id = %s AND deleted_at IS NULL
            ORDER BY created_at ASC;
            """,
            (grievance_id,),
        ).fetchall()

        loc_row = conn.execute(
            """
            SELECT
                location_source,
                CASE
                    WHEN exact_point IS NOT NULL
                        THEN extensions.ST_Y(exact_point::extensions.geometry)
                    ELSE NULL
                END AS latitude,
                CASE
                    WHEN exact_point IS NOT NULL
                        THEN extensions.ST_X(exact_point::extensions.geometry)
                    ELSE NULL
                END AS longitude,
                accuracy_metres,
                captured_at,
                confirmed_by_citizen_at
            FROM app.grievance_locations
            WHERE grievance_id = %s;
            """,
            (grievance_id,),
        ).fetchone()

    location_detail = (
        GrievanceLocationDetail(
            location_source=loc_row[0],
            latitude=round(float(loc_row[1]), 6) if loc_row[1] is not None else None,
            longitude=round(float(loc_row[2]), 6) if loc_row[2] is not None else None,
            accuracy_metres=loc_row[3],
            captured_at=loc_row[4],
            confirmed_by_citizen_at=loc_row[5],
        )
        if loc_row is not None
        else None
    )

    return GrievanceDetailResponse(
        id=row[0],
        tracking_ref=row[1],
        title=row[2],
        description=row[3],
        category_id=row[4],
        category_name=row[5],
        subcategory=row[6],
        department_name=row[7],
        taluka_name=row[8],
        locality=row[9],
        canonical_status=row[10],
        status_label=status_to_label(row[10]),
        priority=row[11],
        is_sensitive=row[12],
        identity_hiding=row[13],
        sla_days=row[14],
        sla_due_at=row[15],
        created_at=row[16],
        updated_at=row[17],
        status_history=[
            GrievanceStatusHistoryItem(
                id=h[0],
                from_status=h[1],
                to_status=h[2],
                to_status_label=status_to_label(h[2]),
                actor_kind=h[3],
                reason_code=h[4],
                safe_note=h[5],
                created_at=h[6],
            )
            for h in hist_rows
        ],
        attachments=[
            GrievanceAttachmentItem(
                id=a[0],
                grievance_id=a[1],
                original_filename=a[2],
                verified_mime_type=str(a[3]),
                file_size_bytes=int(a[4]),
                sha256=a[5],
                scan_status=a[6],
                visibility=a[7],
                exif_stripped=str(a[3]).startswith("image/"),
                created_at=a[8],
            )
            for a in attachment_rows
        ],
        location=location_detail,
    )


def get_citizen_map_layers(
    citizen: AuthenticatedCitizen,
    settings: Settings,
) -> CitizenMapLayersResponse:
    """Return privacy-scoped overlay markers and verified administrative boundaries.

    Sensitive or identity-hiding grievances are explicitly excluded so protected
    coordinates are never emitted through map overlay APIs. Administrative boundary
    layers remain unavailable unless verified database polygons are non-NULL.
    """
    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        marker_rows = conn.execute(
            """
            SELECT
                g.id,
                g.tracking_ref,
                g.title,
                g.category_id,
                cm.category_name,
                g.status,
                extensions.ST_Y(gl.exact_point::extensions.geometry) AS latitude,
                extensions.ST_X(gl.exact_point::extensions.geometry) AS longitude,
                gl.accuracy_metres,
                g.created_at
            FROM app.grievances g
            JOIN app.category_master cm ON cm.category_id = g.category_id
            JOIN app.grievance_locations gl ON gl.grievance_id = g.id
            WHERE g.citizen_user_id = %s
              AND g.is_sensitive = false
              AND g.identity_hiding = false
              AND gl.location_source = 'BROWSER_GPS_CONFIRMED'
              AND gl.exact_point IS NOT NULL
              AND gl.confirmed_by_citizen_at IS NOT NULL
            ORDER BY g.created_at DESC
            LIMIT 100;
            """,
            (citizen.user_id,),
        ).fetchall()

        taluka_rows = conn.execute(
            """
            SELECT
                id,
                jurisdiction_code,
                name,
                extensions.ST_AsGeoJSON(boundary)::text AS boundary_geojson
            FROM app.jurisdictions
            WHERE jurisdiction_level = 'TALUKA'
              AND boundary IS NOT NULL
            ORDER BY name ASC;
            """
        ).fetchall()

    my_grievances = [
        MapGrievanceMarkerItem(
            id=row[0],
            tracking_ref=row[1],
            title=row[2],
            category_id=row[3],
            category_name=row[4],
            canonical_status=row[5],
            status_label=status_to_label(row[5]),
            latitude=round(float(row[6]), 6),
            longitude=round(float(row[7]), 6),
            accuracy_metres=row[8],
            created_at=row[9],
        )
        for row in marker_rows
        if row[6] is not None and row[7] is not None
    ]

    taluka_boundaries: list[MapBoundaryFeatureItem] = []
    for row in taluka_rows:
        raw_geojson = row[3]
        if not raw_geojson:
            continue
        parsed_geom = json.loads(raw_geojson) if isinstance(raw_geojson, str) else raw_geojson
        if isinstance(parsed_geom, dict):
            taluka_boundaries.append(
                MapBoundaryFeatureItem(
                    id=row[0],
                    code=row[1],
                    name=row[2],
                    geometry=parsed_geom,
                )
            )

    department_service_areas: list[MapBoundaryFeatureItem] = []

    layers = [
        MapLayerMetadata(
            id="my_submitted_grievances",
            available=True,
            unavailable_reason=None,
            feature_count=len(my_grievances),
        ),
        MapLayerMetadata(
            id="grievance_clusters",
            available=True,
            unavailable_reason=None,
            feature_count=len(my_grievances),
        ),
        MapLayerMetadata(
            id="grievance_heatmap",
            available=True,
            unavailable_reason=None,
            feature_count=len(my_grievances),
        ),
        MapLayerMetadata(
            id="shared_grievance_heatmap",
            available=False,
            unavailable_reason="CROSS_CITIZEN_AGGREGATION_NOT_AUTHORISED",
            feature_count=0,
        ),
        MapLayerMetadata(
            id="taluka_boundaries",
            available=len(taluka_boundaries) > 0,
            unavailable_reason=(
                None if len(taluka_boundaries) > 0 else "NO_VERIFIED_BOUNDARY_GEOMETRY"
            ),
            feature_count=len(taluka_boundaries),
        ),
        MapLayerMetadata(
            id="department_service_areas",
            available=len(department_service_areas) > 0,
            unavailable_reason=(
                None if len(department_service_areas) > 0 else "NO_VERIFIED_SERVICE_AREA_GEOMETRY"
            ),
            feature_count=len(department_service_areas),
        ),
    ]

    return CitizenMapLayersResponse(
        layers=layers,
        my_grievances=my_grievances,
        taluka_boundaries=taluka_boundaries,
        department_service_areas=department_service_areas,
    )


def _grid_size_for_zoom(zoom: int | None, default_grid_deg: float) -> float:
    """Resolve an EPSG:4326 snap-to-grid cell size constrained to privacy bounds."""
    if zoom is None:
        return min(max(default_grid_deg, 0.0025), 0.05)
    if zoom <= 11:
        return 0.02
    if zoom <= 13:
        return 0.01
    if zoom <= 15:
        return 0.005
    return 0.0025


def get_citizen_heatmap(
    citizen: AuthenticatedCitizen,
    settings: Settings,
    category_id: str | None = None,
    zoom: int | None = None,
) -> CitizenHeatmapResponse:
    """Aggregate citizen-owned non-sensitive confirmed GPS records into spatial grid cells.

    - Strictly scoped to the authenticated citizen under RLS.
    - Excludes sensitive, identity-hiding, unconfirmed, or locality-fallback records.
    - Suppresses cells below `settings.heatmap_min_cell_threshold`.
    - Keeps shared/cross-citizen aggregation explicitly unavailable without policy approval.
    """
    grid_size = _grid_size_for_zoom(zoom, settings.heatmap_grid_size_deg)
    min_threshold = max(1, settings.heatmap_min_cell_threshold)
    clean_category = category_id.strip() if category_id and category_id.strip() else None

    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        if clean_category is not None:
            rows = conn.execute(
                """
                SELECT
                    extensions.ST_Y(
                        extensions.ST_SnapToGrid(gl.exact_point::extensions.geometry, %s)
                    ) AS cell_lat,
                    extensions.ST_X(
                        extensions.ST_SnapToGrid(gl.exact_point::extensions.geometry, %s)
                    ) AS cell_lng,
                    COUNT(*)::int AS cell_count
                FROM app.grievances g
                JOIN app.grievance_locations gl ON gl.grievance_id = g.id
                WHERE g.citizen_user_id = %s
                  AND g.is_sensitive = false
                  AND g.identity_hiding = false
                  AND gl.location_source = 'BROWSER_GPS_CONFIRMED'
                  AND gl.exact_point IS NOT NULL
                  AND gl.confirmed_by_citizen_at IS NOT NULL
                  AND g.category_id = %s
                GROUP BY 1, 2
                ORDER BY cell_count DESC;
                """,
                (grid_size, grid_size, citizen.user_id, clean_category),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT
                    extensions.ST_Y(
                        extensions.ST_SnapToGrid(gl.exact_point::extensions.geometry, %s)
                    ) AS cell_lat,
                    extensions.ST_X(
                        extensions.ST_SnapToGrid(gl.exact_point::extensions.geometry, %s)
                    ) AS cell_lng,
                    COUNT(*)::int AS cell_count
                FROM app.grievances g
                JOIN app.grievance_locations gl ON gl.grievance_id = g.id
                WHERE g.citizen_user_id = %s
                  AND g.is_sensitive = false
                  AND g.identity_hiding = false
                  AND gl.location_source = 'BROWSER_GPS_CONFIRMED'
                  AND gl.exact_point IS NOT NULL
                  AND gl.confirmed_by_citizen_at IS NOT NULL
                GROUP BY 1, 2
                ORDER BY cell_count DESC;
                """,
                (grid_size, grid_size, citizen.user_id),
            ).fetchall()

    total_eligible = sum(int(r[2]) for r in rows)
    kept_rows = [r for r in rows if int(r[2]) >= min_threshold]
    suppressed_records = sum(int(r[2]) for r in rows if int(r[2]) < min_threshold)
    max_cell_count = max((int(r[2]) for r in kept_rows), default=0)

    cells = [
        HeatmapCellItem(
            cell_lat=round(float(r[0]), 6),
            cell_lng=round(float(r[1]), 6),
            count=int(r[2]),
            intensity=round(int(r[2]) / max_cell_count, 3) if max_cell_count > 0 else 0.0,
        )
        for r in kept_rows
        if r[0] is not None and r[1] is not None
    ]

    return CitizenHeatmapResponse(
        available=True,
        unavailable_reason=None,
        scope="citizen_own",
        grid_size_deg=grid_size,
        min_cell_threshold=min_threshold,
        total_eligible_records=total_eligible,
        suppressed_records=suppressed_records,
        max_cell_count=max_cell_count,
        cells=cells,
        shared_heatmap_available=False,
        shared_heatmap_unavailable_reason="CROSS_CITIZEN_AGGREGATION_NOT_AUTHORISED",
    )


def _validate_radius_search_params(
    *,
    latitude: float,
    longitude: float,
    radius_metres: int,
    page: int,
    page_size: int,
) -> tuple[float, float, int, int, int]:
    """Validate WGS84 coordinates, allowed preset radii, and pagination limits."""
    if not math.isfinite(latitude) or latitude < -90.0 or latitude > 90.0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Latitude must be a finite WGS84 number between -90 and 90.",
        )
    if not math.isfinite(longitude) or longitude < -180.0 or longitude > 180.0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Longitude must be a finite WGS84 number between -180 and 180.",
        )
    if radius_metres not in ALLOWED_RADIUS_SEARCH_PRESETS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Search radius must be one of the approved presets: "
                "250, 500, 1000, 2000, or 5000 metres."
            ),
        )
    if page < 1 or page > 100:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Page must be between 1 and 100.",
        )
    if page_size < 1 or page_size > 50:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Page size must be between 1 and 50.",
        )
    return round(float(latitude), 6), round(float(longitude), 6), radius_metres, page, page_size


def search_citizen_grievances_within_radius(
    citizen: AuthenticatedCitizen,
    settings: Settings,
    *,
    latitude: float,
    longitude: float,
    radius_metres: int = 1000,
    page: int = 1,
    page_size: int = 20,
) -> RadiusSearchResponse:
    """Search authenticated citizen's own non-sensitive confirmed GPS grievances within radius.

    Adapted from FixMyStreet `ST_DWithin` geography point queries and Sahana Eden's
    `get_features_in_radius` PostGIS filter pattern:
    - Uses GiST-indexed `ST_DWithin(exact_point, search_center::geography, radius_metres)`
      before computing `ST_Distance` (avoids full-table distance scans).
    - Preserves PostGIS (longitude, latitude) axis order in `ST_MakePoint`.
    - Strictly scoped to `citizen.user_id` under RLS; excludes NULL/unconfirmed coordinates,
      sensitive cases, and identity-hidden cases.
    """
    center_lat, center_lng, valid_radius, valid_page, valid_page_size = (
        _validate_radius_search_params(
            latitude=latitude,
            longitude=longitude,
            radius_metres=radius_metres,
            page=page,
            page_size=page_size,
        )
    )
    offset = (valid_page - 1) * valid_page_size

    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        rows = conn.execute(
            """
            SELECT
                g.id,
                g.tracking_ref,
                g.title,
                g.category_id,
                cm.category_name,
                cm.subcategory,
                g.status,
                g.created_at,
                extensions.ST_Distance(
                    gl.exact_point,
                    extensions.ST_SetSRID(
                        extensions.ST_MakePoint(%s, %s), 4326
                    )::extensions.geography
                ) AS distance_metres,
                extensions.ST_Y(gl.exact_point::extensions.geometry) AS latitude,
                extensions.ST_X(gl.exact_point::extensions.geometry) AS longitude,
                COUNT(*) OVER()::int AS total_count
            FROM app.grievances g
            JOIN app.category_master cm ON cm.category_id = g.category_id
            JOIN app.grievance_locations gl ON gl.grievance_id = g.id
            WHERE g.citizen_user_id = %s
              AND g.is_sensitive = false
              AND g.identity_hiding = false
              AND gl.location_source = 'BROWSER_GPS_CONFIRMED'
              AND gl.exact_point IS NOT NULL
              AND gl.confirmed_by_citizen_at IS NOT NULL
              AND extensions.ST_DWithin(
                  gl.exact_point,
                  extensions.ST_SetSRID(
                      extensions.ST_MakePoint(%s, %s), 4326
                  )::extensions.geography,
                  %s
              )
            ORDER BY distance_metres ASC, g.created_at DESC, g.id ASC
            LIMIT %s OFFSET %s;
            """,
            (
                center_lng,
                center_lat,
                citizen.user_id,
                center_lng,
                center_lat,
                float(valid_radius),
                valid_page_size,
                offset,
            ),
        ).fetchall()

    total_count = int(rows[0][11]) if rows else 0
    items = [
        RadiusSearchGrievanceItem(
            id=row[0],
            tracking_ref=row[1],
            title=row[2],
            category_id=row[3],
            category_name=row[4],
            subcategory=row[5],
            canonical_status=row[6],
            status_label=status_to_label(row[6]),
            created_at=row[7],
            distance_metres=round(float(row[8]), 1),
            latitude=round(float(row[9]), 6),
            longitude=round(float(row[10]), 6),
        )
        for row in rows
    ]

    return RadiusSearchResponse(
        center_lat=center_lat,
        center_lng=center_lng,
        radius_metres=valid_radius,
        total_count=total_count,
        page=valid_page,
        page_size=valid_page_size,
        has_more=(offset + len(items)) < total_count,
        items=items,
    )


def _orientation(p: list[float], q: list[float], r: list[float]) -> int:
    val = (q[1] - p[1]) * (r[0] - q[0]) - (q[0] - p[0]) * (r[1] - q[1])
    if abs(val) <= 1e-12:
        return 0
    return 1 if val > 0 else 2


def _on_segment(p: list[float], q: list[float], r: list[float]) -> bool:
    return (
        min(p[0], r[0]) - 1e-12 <= q[0] <= max(p[0], r[0]) + 1e-12
        and min(p[1], r[1]) - 1e-12 <= q[1] <= max(p[1], r[1]) + 1e-12
    )


def _segments_intersect(p1: list[float], q1: list[float], p2: list[float], q2: list[float]) -> bool:
    o1 = _orientation(p1, q1, p2)
    o2 = _orientation(p1, q1, q2)
    o3 = _orientation(p2, q2, p1)
    o4 = _orientation(p2, q2, q1)

    if o1 != o2 and o3 != o4:
        return True
    if o1 == 0 and _on_segment(p1, p2, q1):
        return True
    if o2 == 0 and _on_segment(p1, q2, q1):
        return True
    if o3 == 0 and _on_segment(p2, p1, q2):
        return True
    if o4 == 0 and _on_segment(p2, q1, q2):
        return True
    return False


def _validate_polygon_for_search(ring: list[list[float]], max_vertices: int) -> tuple[str, int]:
    """Validate closed polygon vertex ceiling, non-zero area, and non-self-intersection."""
    unique_vertex_count = len(ring) - 1
    if unique_vertex_count < 3:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Selection polygon must have at least 3 distinct vertices.",
        )
    if len(ring) > max_vertices:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Selection polygon cannot exceed {max_vertices} vertices.",
        )

    for i in range(unique_vertex_count):
        a1, a2 = ring[i], ring[i + 1]
        for j in range(i + 1, unique_vertex_count):
            # Adjacent edges naturally share a vertex; skip those comparisons.
            if j == i + 1 or (i == 0 and j == unique_vertex_count - 1):
                continue
            b1, b2 = ring[j], ring[j + 1]
            if _segments_intersect(a1, a2, b1, b2):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Self-intersecting polygons are not allowed.",
                )

    signed_area = 0.0
    for idx in range(unique_vertex_count):
        x1, y1 = ring[idx]
        x2, y2 = ring[idx + 1]
        signed_area += x1 * y2 - x2 * y1
    if abs(signed_area) * 0.5 <= 1e-12:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Selection polygon encloses zero area.",
        )

    canonical_geojson = json.dumps(
        {"type": "Polygon", "coordinates": [ring]},
        separators=(",", ":"),
    )
    return canonical_geojson, unique_vertex_count


def search_citizen_grievances_within_area(
    citizen: AuthenticatedCitizen,
    payload: AreaSearchRequest,
    settings: Settings,
) -> AreaSearchResponse:
    """Search authenticated citizen's own GPS-confirmed grievances inside a temporary area shape.

    Adapted from Sahana Eden's `get_features_in_polygon` (`ST_Intersects` / WKT polygon
    validation) and FixMyStreet's viewport/bounding queries:
    - Uses GiST-compatible `ST_Covers(..., exact_point)` on `geography(Point, 4326)`
      so points inside or on the boundary match cleanly without full-table scans.
    - Enforces configurable max vertices and max selection area (`km^2`).
    - Temporary shape only: never mutates `app.jurisdictions` or persisted grievance routes.
    """
    max_vertices = max(4, settings.area_search_max_vertices)
    max_area_sq_km = max(0.1, settings.area_search_max_area_sq_km)
    ring = payload.geometry.coordinates[0]
    canonical_geojson, vertex_count = _validate_polygon_for_search(ring, max_vertices)
    offset = (payload.page - 1) * payload.page_size

    with open_rls_transaction(citizen.user_id, settings=settings) as conn:
        geom_check = conn.execute(
            """
            SELECT
                extensions.ST_IsValid(geom),
                extensions.ST_Area(geom::extensions.geography) / 1000000.0
            FROM (
                SELECT extensions.ST_SetSRID(
                    extensions.ST_GeomFromGeoJSON(%s), 4326
                ) AS geom
            ) AS parsed;
            """,
            (canonical_geojson,),
        ).fetchone()

        if geom_check is None or not bool(geom_check[0]):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Selection geometry is invalid or self-intersecting.",
            )
        area_sq_km = float(geom_check[1] or 0.0)
        if not math.isfinite(area_sq_km) or area_sq_km <= 0.0:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Selection geometry must enclose a positive geographical area.",
            )
        if area_sq_km > max_area_sq_km:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Selected area ({area_sq_km:.1f} sq km) exceeds the maximum allowed "
                    f"{max_area_sq_km:.0f} sq km limit."
                ),
            )

        rows = conn.execute(
            """
            SELECT
                g.id,
                g.tracking_ref,
                g.title,
                g.category_id,
                cm.category_name,
                cm.subcategory,
                g.status,
                g.created_at,
                extensions.ST_Y(gl.exact_point::extensions.geometry) AS latitude,
                extensions.ST_X(gl.exact_point::extensions.geometry) AS longitude,
                COUNT(*) OVER()::int AS total_count
            FROM app.grievances g
            JOIN app.category_master cm ON cm.category_id = g.category_id
            JOIN app.grievance_locations gl ON gl.grievance_id = g.id
            WHERE g.citizen_user_id = %s
              AND g.is_sensitive = false
              AND g.identity_hiding = false
              AND gl.location_source = 'BROWSER_GPS_CONFIRMED'
              AND gl.exact_point IS NOT NULL
              AND gl.confirmed_by_citizen_at IS NOT NULL
              AND extensions.ST_Covers(
                  extensions.ST_SetSRID(
                      extensions.ST_GeomFromGeoJSON(%s), 4326
                  )::extensions.geography,
                  gl.exact_point
              )
            ORDER BY g.created_at DESC, g.id ASC
            LIMIT %s OFFSET %s;
            """,
            (
                citizen.user_id,
                canonical_geojson,
                payload.page_size,
                offset,
            ),
        ).fetchall()

    total_count = int(rows[0][10]) if rows else 0
    items = [
        AreaSearchGrievanceItem(
            id=row[0],
            tracking_ref=row[1],
            title=row[2],
            category_id=row[3],
            category_name=row[4],
            subcategory=row[5],
            canonical_status=row[6],
            status_label=status_to_label(row[6]),
            created_at=row[7],
            latitude=round(float(row[8]), 6),
            longitude=round(float(row[9]), 6),
        )
        for row in rows
    ]

    return AreaSearchResponse(
        shape_kind=payload.shape_kind,
        vertex_count=vertex_count,
        area_sq_km=round(area_sq_km, 3),
        total_count=total_count,
        page=payload.page,
        page_size=payload.page_size,
        has_more=(offset + len(items)) < total_count,
        items=items,
    )
