"""Transactional PostgreSQL data-access services for LokSuno citizen API."""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import record_audit_event
from app.schemas.citizen import (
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
    JurisdictionItem,
    RadiusSearchResponse,
    UpdateCitizenProfileRequest,
    status_to_filter_group,
    status_to_label,
)
from app.services.citizen_geo_service import (
    get_citizen_heatmap as _geo_get_citizen_heatmap,
)
from app.services.citizen_geo_service import (
    get_citizen_map_layers as _geo_get_citizen_map_layers,
)
from app.services.citizen_geo_service import (
    search_citizen_grievances_within_area as _geo_search_area,
)
from app.services.citizen_geo_service import (
    search_citizen_grievances_within_radius as _geo_search_radius,
)
from app.services.grievance_intake_service import create_manual_grievance_idempotent

_DEFAULT_TZ = "Asia/Kolkata"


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
    detail, _created = create_manual_grievance_idempotent(
        citizen,
        payload,
        settings,
        conn_factory=open_rls_transaction,
    )
    return detail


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
    return _geo_get_citizen_map_layers(citizen, settings, open_rls_tx=open_rls_transaction)


def get_citizen_heatmap(
    citizen: AuthenticatedCitizen,
    settings: Settings,
    category_id: str | None = None,
    zoom: int | None = None,
) -> CitizenHeatmapResponse:
    return _geo_get_citizen_heatmap(
        citizen,
        settings,
        category_id=category_id,
        zoom=zoom,
        open_rls_tx=open_rls_transaction,
    )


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
    return _geo_search_radius(
        citizen,
        settings,
        latitude=latitude,
        longitude=longitude,
        radius_metres=radius_metres,
        page=page,
        page_size=page_size,
        open_rls_tx=open_rls_transaction,
    )


def search_citizen_grievances_within_area(
    citizen: AuthenticatedCitizen,
    settings: Settings,
    payload: AreaSearchRequest,
) -> AreaSearchResponse:
    return _geo_search_area(citizen, settings, payload, open_rls_tx=open_rls_transaction)
