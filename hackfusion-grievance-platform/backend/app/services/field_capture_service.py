"""I7 Offline Field-Staff Capture service & O1/O2 staff assignment adapter.

Enforces fail-closed staff authorization, department/jurisdiction scope,
server-side idempotency, stale-version conflict detection, and C1 attachment
validation without ever creating duplicate grievances or bypassing RLS.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

from fastapi import HTTPException, status

from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.schemas.field_capture import (
    FieldCaptureConflictDetail,
    FieldCaptureSyncRequest,
    FieldCaptureSyncResponse,
    StaffContextResponse,
)


class StaffAssignmentProvider(Protocol):
    """Typed O1/O2 adapter contract for staff identity and assignment lookup."""

    def get_active_staff_context(
        self,
        *,
        user_id: UUID,
        settings: Settings,
    ) -> StaffContextResponse:
        """Return active staff assignment or raise 403 fail-closed."""


class PostgresStaffAssignmentProvider:
    """Default provider reading app.staff_assignments under RLS."""

    def get_active_staff_context(
        self,
        *,
        user_id: UUID,
        settings: Settings,
    ) -> StaffContextResponse:
        with open_rls_transaction(user_id, settings=settings) as conn:
            row = conn.execute(
                """
                SELECT role, department_id, jurisdiction_id, is_active
                FROM app.staff_assignments
                WHERE user_id = %s
                  AND is_active = true
                ORDER BY
                    CASE role WHEN 'admin' THEN 1 WHEN 'supervisor' THEN 2 ELSE 3 END
                LIMIT 1;
                """,
                (user_id,),
            ).fetchone()

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Active authorised field-staff assignment required.",
            )

        return StaffContextResponse(
            user_id=user_id,
            role=row[0],
            department_id=row[1],
            jurisdiction_id=row[2],
            is_active=bool(row[3]),
        )


def get_staff_assignment_provider() -> StaffAssignmentProvider:
    """FastAPI dependency for the active O1/O2 staff assignment adapter."""
    return PostgresStaffAssignmentProvider()


def _payload_digest(payload: FieldCaptureSyncRequest) -> str:
    canonical = json.dumps(
        {
            "title": payload.title,
            "category_id": payload.category_id,
            "subcategory": payload.subcategory,
            "description": payload.description,
            "jurisdiction_id": str(payload.jurisdiction_id),
            "locality": payload.locality,
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _generate_tracking_ref() -> str:
    date_part = datetime.now(UTC).strftime("%Y%m%d")
    token = secrets.token_hex(3).upper()
    return f"LS-{date_part}-{token}"


def sync_field_capture(
    *,
    actor_user_id: UUID,
    payload: FieldCaptureSyncRequest,
    settings: Settings,
    staff_provider: StaffAssignmentProvider,
) -> FieldCaptureSyncResponse:
    """Idempotently persist an offline field-staff capture with conflict detection."""
    staff = staff_provider.get_active_staff_context(
        user_id=actor_user_id,
        settings=settings,
    )

    # Enforce jurisdiction scope when staff assignment is jurisdiction-bound
    if (
        staff.role != "admin"
        and staff.jurisdiction_id is not None
        and payload.jurisdiction_id != staff.jurisdiction_id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Field staff assignment is not authorised for this jurisdiction.",
        )

    digest = _payload_digest(payload)

    with open_rls_transaction(actor_user_id, settings=settings) as conn:
        # 1. Validate category & enforce department scope
        cat_row = conn.execute(
            """
            SELECT
                responsible_department_id,
                is_sensitive,
                identity_hiding,
                auto_resolution_allowed,
                default_priority
            FROM app.category_master
            WHERE category_id = %s
              AND subcategory = %s;
            """,
            (payload.category_id, payload.subcategory),
        ).fetchone()
        if cat_row is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Invalid category_id or subcategory.",
            )

        dept_id: UUID = cat_row[0]
        if staff.role != "admin" and dept_id != staff.department_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Field staff assignment is not authorised for this category's department.",
            )

        # 2. Validate jurisdiction
        jur_row = conn.execute(
            "SELECT name FROM app.jurisdictions WHERE id = %s;",
            (payload.jurisdiction_id,),
        ).fetchone()
        if jur_row is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Invalid jurisdiction_id.",
            )
        taluka_name: str = jur_row[0]

        # 3. Check server-side idempotency record
        existing_row = conn.execute(
            """
            SELECT
                i.actor_user_id,
                i.grievance_id,
                i.tracking_ref,
                i.payload_sha256,
                i.server_version,
                i.server_accepted_at,
                g.title,
                g.status,
                g.version
            FROM app.field_capture_idempotency i
            JOIN app.grievances g ON g.id = i.grievance_id
            WHERE i.idempotency_key = %s;
            """,
            (payload.idempotency_key,),
        ).fetchone()

        if existing_row is not None:
            (
                owner_id,
                g_id,
                t_ref,
                saved_sha,
                _saved_ver,
                accepted_at,
                srv_title,
                srv_status,
                srv_ver,
            ) = existing_row
            if owner_id != actor_user_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Idempotency key belongs to a different staff actor.",
                )

            current_version = int(srv_ver)
            is_stale = (
                payload.client_base_version is not None
                and payload.client_base_version < current_version
            )
            is_divergent = saved_sha != digest

            if payload.resolution_strategy == "FAIL_ON_CONFLICT" and (is_stale or is_divergent):
                return FieldCaptureSyncResponse(
                    status="CONFLICT",
                    idempotency_key=payload.idempotency_key,
                    grievance_id=g_id,
                    tracking_ref=t_ref,
                    server_version=current_version,
                    client_captured_at=payload.client_captured_at,
                    server_accepted_at=accepted_at,
                    conflict_detail=FieldCaptureConflictDetail(
                        server_version=current_version,
                        client_base_version=payload.client_base_version,
                        server_title=srv_title,
                        server_status=srv_status,
                        reason=(
                            "STALE_VERSION_CONFLICT" if is_stale else "PAYLOAD_MISMATCH_CONFLICT"
                        ),
                    ),
                    message=(
                        "Server record differs or has a newer version; "
                        "review conflict before overwriting."
                    ),
                )

            if payload.resolution_strategy == "OVERWRITE_WITH_CLIENT":
                next_ver = current_version + 1
                conn.execute(
                    """
                    UPDATE app.grievances
                    SET title = %s,
                        public_summary = %s,
                        broad_locality = %s,
                        version = %s,
                        updated_at = now()
                    WHERE id = %s;
                    """,
                    (
                        payload.title,
                        payload.description[:280],
                        payload.locality,
                        next_ver,
                        g_id,
                    ),
                )
                conn.execute(
                    """
                    UPDATE app.field_capture_idempotency
                    SET payload_sha256 = %s,
                        server_version = %s
                    WHERE idempotency_key = %s;
                    """,
                    (digest, next_ver, payload.idempotency_key),
                )
                return FieldCaptureSyncResponse(
                    status="ACCEPTED",
                    idempotency_key=payload.idempotency_key,
                    grievance_id=g_id,
                    tracking_ref=t_ref,
                    server_version=next_ver,
                    client_captured_at=payload.client_captured_at,
                    server_accepted_at=accepted_at,
                    message="Conflict resolved with client payload.",
                )

            return FieldCaptureSyncResponse(
                status="DUPLICATE_IDEMPOTENT",
                idempotency_key=payload.idempotency_key,
                grievance_id=g_id,
                tracking_ref=t_ref,
                server_version=current_version,
                client_captured_at=payload.client_captured_at,
                server_accepted_at=accepted_at,
                message="Duplicate submission prevented via idempotency key.",
            )

        # 4. New submission: persist grievance + idempotency record
        tracking_ref = _generate_tracking_ref()
        is_sensitive, identity_hiding, auto_res, default_priority = (
            bool(cat_row[1]),
            bool(cat_row[2]),
            bool(cat_row[3]),
            str(cat_row[4]),
        )
        inserted_g = conn.execute(
            """
            INSERT INTO app.grievances (
                tracking_ref,
                citizen_user_id,
                category_id,
                department_id,
                jurisdiction_id,
                status,
                priority,
                is_sensitive,
                identity_hiding,
                auto_resolution_allowed,
                title,
                public_summary,
                broad_taluka,
                broad_locality
            )
            VALUES (%s, %s, %s, %s, %s, 'SUBMITTED', %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id, version, created_at;
            """,
            (
                tracking_ref,
                actor_user_id,
                payload.category_id,
                dept_id,
                payload.jurisdiction_id,
                default_priority,
                is_sensitive,
                identity_hiding,
                auto_res,
                payload.title,
                payload.description[:280],
                taluka_name,
                payload.locality,
            ),
        ).fetchone()

        grievance_id: UUID = inserted_g[0]
        server_version = int(inserted_g[1])
        server_accepted_at: datetime = inserted_g[2]

        conn.execute(
            """
            INSERT INTO app.field_capture_idempotency (
                idempotency_key,
                actor_user_id,
                grievance_id,
                tracking_ref,
                payload_sha256,
                server_version,
                client_captured_at,
                server_accepted_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
            """,
            (
                payload.idempotency_key,
                actor_user_id,
                grievance_id,
                tracking_ref,
                digest,
                server_version,
                payload.client_captured_at,
                server_accepted_at,
            ),
        )

    return FieldCaptureSyncResponse(
        status="ACCEPTED",
        idempotency_key=payload.idempotency_key,
        grievance_id=grievance_id,
        tracking_ref=tracking_ref,
        server_version=server_version,
        client_captured_at=payload.client_captured_at,
        server_accepted_at=server_accepted_at,
        message="Field capture accepted and registered on server.",
    )
