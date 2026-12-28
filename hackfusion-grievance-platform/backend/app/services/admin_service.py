"""Service layer for Platform Admin people directory, staff appointments, and invites."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

import httpx
from fastapi import HTTPException, status
from psycopg import Connection, errors

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.schemas.admin import (
    AdminAppointOfficerRequest,
    AdminDepartmentOption,
    AdminInviteOfficerRequest,
    AdminJurisdictionOption,
    AdminOfficerActionResponse,
    AdminOptionsResponse,
    AdminProvisioningAuditItem,
    AdminSessionStatusResponse,
    AdminStaffAssignmentItem,
    AdminSummaryResponse,
    AdminUnstaffedScopeItem,
    AdminUnstaffedScopesResponse,
    AdminUserDetailResponse,
    AdminUserListItem,
    AdminUserListResponse,
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_VALID_STAFF_ROLES = {"officer", "supervisor", "admin"}


def _require_active_platform_admin(conn: Connection[Any], user_id: UUID) -> None:
    row = conn.execute(
        """
        SELECT is_active
        FROM app.platform_admins
        WHERE user_id = %s
          AND is_active = true;
        """,
        (user_id,),
    ).fetchone()
    if row is None or not bool(row[0]):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active platform administrator access required.",
        )


def _record_admin_audit(
    conn: Connection[Any],
    *,
    action: str,
    target_table: str,
    target_id: str,
    outcome: str,
    metadata: dict[str, Any],
) -> None:
    conn.execute(
        """
        SELECT app.append_audit_event(
            NULL::uuid,
            'system',
            %s,
            %s,
            %s,
            'admin-v1',
            %s,
            %s::jsonb
        );
        """,
        (action, target_table, target_id, outcome, json.dumps(metadata)),
    )


def _validate_reason_and_expiry(
    *,
    reason: str | None,
    expires_at: datetime | None,
) -> tuple[str | None, datetime | None]:
    clean_reason: str | None = None
    if reason is not None:
        stripped = reason.strip()
        if stripped and len(stripped) < 3:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Audit reason must be at least 3 characters when provided.",
            )
        clean_reason = stripped or None

    clean_expiry: datetime | None = None
    if expires_at is not None:
        if expires_at.tzinfo is None or expires_at.utcoffset() is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Expiration timestamp must include an explicit timezone offset.",
            )
        utc_expiry = expires_at.astimezone(UTC)
        if utc_expiry <= datetime.now(UTC):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Expiration timestamp must be in the future.",
            )
        clean_expiry = utc_expiry
    return clean_reason, clean_expiry


def _map_db_error(exc: Exception, *, conflict_detail: str) -> HTTPException:
    if isinstance(exc, errors.InsufficientPrivilege):
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc).split("\n")[0] or "Insufficient administrator privileges.",
        )
    if isinstance(exc, errors.NoDataFound):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc).split("\n")[0] or "Target record not found.",
        )
    if isinstance(exc, errors.UniqueViolation):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=conflict_detail)
    if isinstance(exc, (errors.SerializationFailure, errors.DeadlockDetected)):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Concurrent update conflict detected. Please retry this action.",
        )
    if isinstance(exc, (errors.UndefinedFunction, errors.UndefinedTable, errors.UndefinedColumn)):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Required database function or column is not deployed "
                "(apply migration 20261224000300_people_security_classification_and_lifecycle.sql)."
            ),
        )
    if isinstance(
        exc,
        (
            errors.RaiseException,
            errors.CheckViolation,
            errors.ForeignKeyViolation,
            errors.InvalidParameterValue,
        ),
    ):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc).split("\n")[0],
        )
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Database operation failed safely and rolled back.",
    )


def _parse_assignments_json(raw: Any) -> list[AdminStaffAssignmentItem]:
    if not raw:
        return []
    parsed = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(parsed, list):
        return []
    items: list[AdminStaffAssignmentItem] = []
    for entry in parsed:
        if not isinstance(entry, dict):
            continue
        try:
            items.append(AdminStaffAssignmentItem.model_validate(entry))
        except Exception:
            continue
    return items


def _parse_audit_history_json(raw: Any) -> list[AdminProvisioningAuditItem]:
    if not raw:
        return []
    parsed = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(parsed, list):
        return []
    items: list[AdminProvisioningAuditItem] = []
    for entry in parsed:
        if not isinstance(entry, dict):
            continue
        try:
            items.append(AdminProvisioningAuditItem.model_validate(entry))
        except Exception:
            continue
    return items


def verify_admin_session(
    actor: AuthenticatedCitizen,
    settings: Settings,
) -> AdminSessionStatusResponse:
    """Verify that the authenticated user is an active platform administrator."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _require_active_platform_admin(conn, actor.user_id)
    return AdminSessionStatusResponse(
        is_admin=True,
        user_id=actor.user_id,
        email=actor.email,
    )


def get_admin_summary(
    actor: AuthenticatedCitizen,
    settings: Settings,
) -> AdminSummaryResponse:
    """Return live effective user, staff, officer, platform admin, and unstaffed scope counts."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _require_active_platform_admin(conn, actor.user_id)
        try:
            conn.execute("SAVEPOINT admin_sum_v2_sp;")
            row = conn.execute(
                """
                SELECT
                    total_users,
                    total_staff,
                    active_staff,
                    total_officers,
                    active_officers,
                    platform_admins,
                    pending_invites,
                    unstaffed_scopes
                FROM app.admin_get_user_summary_v2();
                """
            ).fetchone()
            conn.execute("RELEASE SAVEPOINT admin_sum_v2_sp;")
            if row is not None and len(row) >= 8:
                effective_unstaffed = int(row[7])
                if settings.hackfusion_strict_profile:
                    from app.core.database import open_backend_service_transaction
                    from app.services.canonical_catalog_service import (
                        CANONICAL_NANDED_16_NORMALIZED,
                    )

                    with open_backend_service_transaction(settings) as svc_conn:
                        strict_row = svc_conn.execute(
                            """
                            SELECT COUNT(*)::int
                            FROM app.department_jurisdictions dj
                            JOIN app.jurisdictions j ON j.id = dj.jurisdiction_id
                            WHERE j.jurisdiction_level = 'TALUKA'
                              AND LOWER(j.name) = ANY(%s)
                              AND NOT EXISTS (
                                  SELECT 1 FROM app.staff_assignments sa
                                  WHERE sa.department_id = dj.department_id
                                    AND sa.is_active = true
                                    AND (sa.expires_at IS NULL OR sa.expires_at > now())
                                    AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = dj.jurisdiction_id)
                              )
                            """,
                            (sorted(CANONICAL_NANDED_16_NORMALIZED),),
                        ).fetchone()
                    effective_unstaffed = int(strict_row[0]) if strict_row else 0
                return AdminSummaryResponse(
                    total_users=int(row[0]),
                    total_staff=int(row[1]),
                    active_staff=int(row[2]),
                    total_officers=int(row[3]),
                    active_officers=int(row[4]),
                    platform_admins=int(row[5]),
                    pending_invites=int(row[6]),
                    unstaffed_scopes=effective_unstaffed,
                )
        except errors.UndefinedFunction:
            conn.execute("ROLLBACK TO SAVEPOINT admin_sum_v2_sp;")

        row = conn.execute(
            "SELECT total_users, total_officers, active_officers FROM app.admin_get_user_summary();"
        ).fetchone()
    if row is None:
        return AdminSummaryResponse(total_users=0, total_officers=0, active_officers=0)
    return AdminSummaryResponse(
        total_users=int(row[0]),
        total_officers=int(row[1]),
        active_officers=int(row[2]),
    )


def list_admin_users(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    user_type: Literal[
        "all", "staff", "citizen", "officer", "supervisor", "dept_admin", "admin"
    ] = "all",
    officer_status: Literal["all", "active", "expired", "inactive", "pending"] = "all",
    department_id: UUID | None = None,
    jurisdiction_id: UUID | None = None,
    search: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> AdminUserListResponse:
    """List deduplicated users and staff with accurate roles, expiry, and intersecting filters."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _require_active_platform_admin(conn, actor.user_id)
        try:
            conn.execute("SAVEPOINT admin_list_people_sp;")
            rows = conn.execute(
                """
                SELECT
                    user_id,
                    display_name,
                    email,
                    user_type,
                    is_platform_admin,
                    staff_roles,
                    department_id,
                    department_name,
                    jurisdiction_id,
                    jurisdiction_name,
                    assigned_departments,
                    assignment_count,
                    status,
                    assignment_id,
                    assignments_json,
                    created_at,
                    total_count
                FROM app.admin_list_people(%s, %s, %s, %s, %s, %s, %s);
                """,
                (user_type, officer_status, department_id, jurisdiction_id, search, limit, offset),
            ).fetchall()
            conn.execute("RELEASE SAVEPOINT admin_list_people_sp;")
            total = int(rows[0][16]) if rows else 0
            items = [
                AdminUserListItem(
                    user_id=r[0],
                    display_name=str(r[1]),
                    email=str(r[2]),
                    user_type=r[3],
                    is_platform_admin=bool(r[4]),
                    staff_roles=[
                        role for role in (r[5] or []) if str(role) in _VALID_STAFF_ROLES
                    ],
                    department_id=r[6],
                    department_name=r[7],
                    jurisdiction_id=r[8],
                    jurisdiction_name=r[9],
                    assigned_departments=[str(d) for d in (r[10] or [])],
                    assignment_count=int(r[11] or 0),
                    status=r[12],
                    assignment_id=r[13],
                    assignments=_parse_assignments_json(r[14]),
                    created_at=r[15],
                )
                for r in rows
            ]
            return AdminUserListResponse(items=items, total=total, limit=limit, offset=offset)
        except errors.UndefinedFunction:
            conn.execute("ROLLBACK TO SAVEPOINT admin_list_people_sp;")

        if user_type in {"staff", "supervisor", "dept_admin"} or officer_status in {
            "expired",
            "pending",
        }:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "Accurate multi-role and expiry directory filtering requires "
                    "migration 20261224000300_people_security_classification_and_lifecycle.sql."
                ),
            )

        legacy_rows = conn.execute(
            """
            SELECT
                user_id,
                display_name,
                email,
                user_type,
                department_id,
                department_name,
                jurisdiction_id,
                jurisdiction_name,
                status,
                assignment_id,
                created_at,
                total_count
            FROM app.admin_list_users_and_officers(%s, %s, %s, %s, %s, %s, %s);
            """,
            (user_type, officer_status, department_id, jurisdiction_id, search, limit, offset),
        ).fetchall()

    total = int(legacy_rows[0][11]) if legacy_rows else 0
    items = [
        AdminUserListItem(
            user_id=r[0],
            display_name=str(r[1]),
            email=str(r[2]),
            user_type="Admin" if (r[0] == actor.user_id and r[3] == "Citizen") else r[3],
            is_platform_admin=(r[3] == "Admin" or r[0] == actor.user_id),
            staff_roles=["officer"] if r[3] == "Officer" else [],
            department_id=r[4],
            department_name=r[5],
            jurisdiction_id=r[6],
            jurisdiction_name=r[7],
            assigned_departments=[str(r[5])] if r[5] else [],
            assignment_count=1 if r[9] else 0,
            status=r[8],
            assignment_id=r[9],
            created_at=r[10],
        )
        for r in legacy_rows
    ]
    return AdminUserListResponse(items=items, total=total, limit=limit, offset=offset)


def get_admin_user_by_id(
    actor: AuthenticatedCitizen,
    user_id: UUID,
    settings: Settings,
) -> AdminUserDetailResponse:
    """Look up a single registered user with all assignments & audit history (no 100-row scan)."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _require_active_platform_admin(conn, actor.user_id)
        try:
            conn.execute("SAVEPOINT admin_person_detail_sp;")
            r = conn.execute(
                """
                SELECT
                    user_id,
                    display_name,
                    email,
                    user_type,
                    is_platform_admin,
                    staff_roles,
                    department_id,
                    department_name,
                    jurisdiction_id,
                    jurisdiction_name,
                    assigned_departments,
                    assignment_count,
                    status,
                    assignment_id,
                    assignments_json,
                    audit_history_json,
                    created_at
                FROM app.admin_get_person_detail(%s);
                """,
                (user_id,),
            ).fetchone()
            conn.execute("RELEASE SAVEPOINT admin_person_detail_sp;")
            if r is not None and len(r) >= 17:
                return AdminUserDetailResponse(
                    user_id=r[0],
                    display_name=str(r[1]),
                    email=str(r[2]),
                    user_type=r[3],
                    is_platform_admin=bool(r[4]),
                    staff_roles=[
                        role for role in (r[5] or []) if str(role) in _VALID_STAFF_ROLES
                    ],
                    department_id=r[6],
                    department_name=r[7],
                    jurisdiction_id=r[8],
                    jurisdiction_name=r[9],
                    assigned_departments=[str(d) for d in (r[10] or [])],
                    assignment_count=int(r[11] or 0),
                    status=r[12],
                    assignment_id=r[13],
                    assignments=_parse_assignments_json(r[14]),
                    audit_history=_parse_audit_history_json(r[15]),
                    created_at=r[16],
                )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No registered user matched identifier '{user_id}'.",
            )
        except errors.UndefinedFunction:
            conn.execute("ROLLBACK TO SAVEPOINT admin_person_detail_sp;")

        try:
            r = conn.execute(
                """
                SELECT
                    user_id,
                    display_name,
                    email,
                    user_type,
                    department_id,
                    department_name,
                    jurisdiction_id,
                    jurisdiction_name,
                    status,
                    assignment_id,
                    created_at
                FROM app.admin_get_user_by_id(%s);
                """,
                (user_id,),
            ).fetchone()
        except errors.UndefinedFunction as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "Direct user lookup requires database function app.admin_get_user_by_id "
                    "(migration 20261224000200_admin_get_user_by_id.sql)."
                ),
            ) from exc

    if r is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No registered user matched identifier '{user_id}'.",
        )

    return AdminUserDetailResponse(
        user_id=r[0],
        display_name=str(r[1]),
        email=str(r[2]),
        user_type="Admin" if (r[0] == actor.user_id and r[3] == "Citizen") else r[3],
        is_platform_admin=(r[3] == "Admin" or r[0] == actor.user_id),
        staff_roles=["officer"] if r[3] == "Officer" else [],
        department_id=r[4],
        department_name=r[5],
        jurisdiction_id=r[6],
        jurisdiction_name=r[7],
        assigned_departments=[str(r[5])] if r[5] else [],
        assignment_count=1 if r[9] else 0,
        status=r[8],
        assignment_id=r[9],
        created_at=r[10],
    )


def get_admin_options(
    actor: AuthenticatedCitizen,
    settings: Settings,
) -> AdminOptionsResponse:
    """Return department and jurisdiction options with authoritative scope mappings."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _require_active_platform_admin(conn, actor.user_id)
        dept_rows = conn.execute(
            """
            SELECT id, source_department_id, department_name
            FROM app.departments
            ORDER BY department_name ASC;
            """
        ).fetchall()
        jur_rows = conn.execute(
            """
            SELECT id, jurisdiction_code, name, jurisdiction_level
            FROM app.jurisdictions
            ORDER BY name ASC;
            """
        ).fetchall()
        dept_jur_rows = conn.execute(
            """
            SELECT department_id, jurisdiction_id
            FROM app.department_jurisdictions;
            """
        ).fetchall()

    from app.services.canonical_catalog_service import is_canonical_nanded_taluka

    filtered_jurs = [
        r
        for r in jur_rows
        if not settings.hackfusion_strict_profile
        or (str(r[3]) == "TALUKA" and is_canonical_nanded_taluka(str(r[2])))
    ]
    allowed_jur_ids = {r[0] for r in filtered_jurs}

    dept_jur_map: dict[UUID, list[UUID]] = {}
    for pair in dept_jur_rows:
        if pair and len(pair) >= 2:
            if settings.hackfusion_strict_profile and pair[1] not in allowed_jur_ids:
                continue
            dept_jur_map.setdefault(pair[0], []).append(pair[1])

    return AdminOptionsResponse(
        departments=[
            AdminDepartmentOption(
                id=r[0],
                source_department_id=str(r[1]),
                department_name=str(r[2]),
                jurisdiction_ids=dept_jur_map.get(r[0], []),
            )
            for r in dept_rows
        ],
        jurisdictions=[
            AdminJurisdictionOption(
                id=r[0],
                jurisdiction_code=str(r[1]),
                name=str(r[2]),
                jurisdiction_level=str(r[3]),
            )
            for r in filtered_jurs
        ],
    )


def get_admin_unstaffed_scopes(
    actor: AuthenticatedCitizen,
    settings: Settings,
    *,
    limit: int = 50,
) -> AdminUnstaffedScopesResponse:
    """Return real department/jurisdiction pairs without any effective active staff assignment."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _require_active_platform_admin(conn, actor.user_id)
        if settings.hackfusion_strict_profile:
            from app.core.database import open_backend_service_transaction
            from app.services.canonical_catalog_service import CANONICAL_NANDED_16_NORMALIZED

            nanded_names = sorted(CANONICAL_NANDED_16_NORMALIZED)
            with open_backend_service_transaction(settings) as svc_conn:
                cnt_row = svc_conn.execute(
                    """
                    SELECT COUNT(*)::int
                    FROM app.department_jurisdictions dj
                    JOIN app.jurisdictions j ON j.id = dj.jurisdiction_id
                    WHERE j.jurisdiction_level = 'TALUKA'
                      AND LOWER(j.name) = ANY(%s)
                      AND NOT EXISTS (
                          SELECT 1 FROM app.staff_assignments sa
                          WHERE sa.department_id = dj.department_id
                            AND sa.is_active = true
                            AND (sa.expires_at IS NULL OR sa.expires_at > now())
                            AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = dj.jurisdiction_id)
                      )
                    """,
                    (nanded_names,),
                ).fetchone()
                total = int(cnt_row[0]) if cnt_row else 0
                rows = svc_conn.execute(
                    """
                    SELECT d.id, d.department_name, j.id, j.name
                    FROM app.department_jurisdictions dj
                    JOIN app.departments d ON d.id = dj.department_id
                    JOIN app.jurisdictions j ON j.id = dj.jurisdiction_id
                    WHERE j.jurisdiction_level = 'TALUKA'
                      AND LOWER(j.name) = ANY(%s)
                      AND NOT EXISTS (
                          SELECT 1 FROM app.staff_assignments sa
                          WHERE sa.department_id = dj.department_id
                            AND sa.is_active = true
                            AND (sa.expires_at IS NULL OR sa.expires_at > now())
                            AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = dj.jurisdiction_id)
                      )
                    ORDER BY d.source_department_id ASC, j.name ASC
                    LIMIT %s
                    """,
                    (nanded_names, max(1, min(int(limit), 500))),
                ).fetchall()
            return AdminUnstaffedScopesResponse(
                items=[
                    AdminUnstaffedScopeItem(
                        department_id=r[0],
                        department_name=str(r[1]),
                        jurisdiction_id=r[2],
                        jurisdiction_name=str(r[3]),
                    )
                    for r in rows
                ],
                total=total,
            )
        try:
            rows = conn.execute(
                """
                SELECT
                    department_id,
                    department_name,
                    jurisdiction_id,
                    jurisdiction_name,
                    total_unstaffed
                FROM app.admin_get_unstaffed_scopes(%s);
                """,
                (limit,),
            ).fetchall()
        except errors.UndefinedFunction as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "Unstaffed scope reporting requires "
                    "migration 20261224000300_people_security_classification_and_lifecycle.sql."
                ),
            ) from exc

    total = int(rows[0][4]) if rows else 0
    return AdminUnstaffedScopesResponse(
        items=[
            AdminUnstaffedScopeItem(
                department_id=r[0],
                department_name=str(r[1]),
                jurisdiction_id=r[2],
                jurisdiction_name=str(r[3]),
            )
            for r in rows
        ],
        total=total,
    )


def _execute_staff_appointment_in_tx(
    conn: Connection[Any],
    *,
    actor_user_id: UUID,
    target_user_id: UUID,
    source_department_id: str,
    jurisdiction_code: str | None,
    role: Literal["officer", "supervisor", "admin"],
    expires_at: datetime | None,
    audit_action: str,
    reason: str | None,
    strict_nanded: bool = False,
) -> UUID:
    clean_jur = (jurisdiction_code or "").strip() or None
    if role == "officer" and not clean_jur:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Officer role assignment requires a valid jurisdiction_code.",
        )

    if strict_nanded and clean_jur:
        from app.services.canonical_catalog_service import is_canonical_nanded_taluka

        j_chk = conn.execute(
            "SELECT name, jurisdiction_level FROM app.jurisdictions WHERE jurisdiction_code = %s LIMIT 1;",
            (clean_jur,),
        ).fetchone()
        if j_chk is None or str(j_chk[1]) != "TALUKA" or not is_canonical_nanded_taluka(str(j_chk[0])):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Jurisdiction '{clean_jur}' is outside the 16 canonical Nanded "
                    "talukas permitted in strict HackFusion mode."
                ),
            )

    if role == "officer":
        assert clean_jur is not None
        try:
            if expires_at is not None:
                row = conn.execute(
                    "SELECT app.admin_appoint_officer(%s, %s, %s, %s);",
                    (target_user_id, source_department_id, clean_jur, expires_at),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT app.admin_appoint_officer(%s, %s, %s);",
                    (target_user_id, source_department_id, clean_jur),
                ).fetchone()
        except Exception as exc:
            raise _map_db_error(
                exc,
                conflict_detail=(
                    "User already has an active officer assignment "
                    "for this department and jurisdiction."
                ),
            ) from exc
    else:
        dept_row = conn.execute(
            "SELECT id FROM app.departments WHERE source_department_id = %s;",
            (source_department_id,),
        ).fetchone()
        if dept_row is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unknown department code '{source_department_id}'.",
            )
        dept_id = dept_row[0]
        jur_id: UUID | None = None
        if clean_jur:
            jur_row = conn.execute(
                """
                SELECT j.id
                FROM app.jurisdictions j
                JOIN app.department_jurisdictions dj
                  ON dj.jurisdiction_id = j.id
                 AND dj.department_id = %s
                WHERE j.jurisdiction_code = %s;
                """,
                (dept_id, clean_jur),
            ).fetchone()
            if jur_row is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Department '{source_department_id}' is not mapped to "
                        f"jurisdiction '{clean_jur}'."
                    ),
                )
            jur_id = jur_row[0]
        try:
            row = conn.execute(
                "SELECT app.admin_provision_staff_role(%s, %s, %s, %s, %s, %s);",
                (target_user_id, dept_id, jur_id, role, "ASSIGN", expires_at),
            ).fetchone()
        except Exception as exc:
            raise _map_db_error(
                exc,
                conflict_detail=(
                    "User already has an active assignment for this role, "
                    "department, and jurisdiction."
                ),
            ) from exc

    if row is None or row[0] is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Staff assignment RPC did not return an assignment identifier.",
        )

    assignment_id: UUID = row[0]
    _record_admin_audit(
        conn,
        action=audit_action,
        target_table="app.staff_assignments",
        target_id=str(assignment_id),
        outcome="SUCCEEDED",
        metadata={
            "admin_user_id": str(actor_user_id),
            "target_user_id": str(target_user_id),
            "source_department_id": source_department_id,
            "jurisdiction_code": clean_jur,
            "role": role,
            "expires_at": expires_at.isoformat() if expires_at else None,
            "reason": reason,
        },
    )
    return assignment_id


def appoint_existing_officer(
    actor: AuthenticatedCitizen,
    payload: AdminAppointOfficerRequest,
    settings: Settings,
) -> AdminOfficerActionResponse:
    """Assign an existing registered user to a department/jurisdiction staff role."""
    if payload.user_id == actor.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrators cannot appoint or escalate their own staff access.",
        )
    clean_reason, clean_expiry = _validate_reason_and_expiry(
        reason=payload.reason,
        expires_at=payload.expires_at,
    )
    clean_jur = (payload.jurisdiction_code or "").strip() or None
    if payload.role == "officer" and not clean_jur:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Officer role assignment requires a valid jurisdiction_code.",
        )

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _require_active_platform_admin(conn, actor.user_id)
        assignment_id = _execute_staff_appointment_in_tx(
            conn,
            actor_user_id=actor.user_id,
            target_user_id=payload.user_id,
            source_department_id=payload.source_department_id,
            jurisdiction_code=clean_jur,
            role=payload.role,
            expires_at=clean_expiry,
            audit_action="ADMIN_APPOINT_OFFICER",
            reason=clean_reason,
            strict_nanded=settings.hackfusion_strict_profile,
        )

    return AdminOfficerActionResponse(
        assignment_id=assignment_id,
        user_id=payload.user_id,
        role=payload.role,
        expires_at=clean_expiry,
        status="APPOINTED",
        message="Staff assignment saved successfully.",
    )


def invite_and_appoint_officer(
    actor: AuthenticatedCitizen,
    payload: AdminInviteOfficerRequest,
    settings: Settings,
) -> AdminOfficerActionResponse:
    """Invite a new user via Supabase Auth Admin API and assign a staff role idempotently."""
    normalized_email = payload.email.strip().lower()
    if not _EMAIL_RE.match(normalized_email):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Please enter a valid email address.",
        )
    if actor.email and normalized_email == actor.email.strip().lower():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrators cannot invite or escalate their own email account.",
        )
    clean_reason, clean_expiry = _validate_reason_and_expiry(
        reason=payload.reason,
        expires_at=payload.expires_at,
    )
    clean_jur = (payload.jurisdiction_code or "").strip() or None
    if payload.role == "officer" and not clean_jur:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Officer invitation requires a valid jurisdiction_code.",
        )

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _require_active_platform_admin(conn, actor.user_id)
        if clean_jur:
            dept_check = conn.execute(
                """
                SELECT d.id, j.id, j.name
                FROM app.departments d
                JOIN app.department_jurisdictions dj ON dj.department_id = d.id
                JOIN app.jurisdictions j ON j.id = dj.jurisdiction_id
                WHERE d.source_department_id = %s
                  AND j.jurisdiction_code = %s
                LIMIT 1;
                """,
                (payload.source_department_id, clean_jur),
            ).fetchone()
            if dept_check is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Department '{payload.source_department_id}' is not mapped to "
                        f"jurisdiction '{clean_jur}'."
                    ),
                )
            if settings.hackfusion_strict_profile:
                from app.services.canonical_catalog_service import is_canonical_nanded_taluka

                if not is_canonical_nanded_taluka(str(dept_check[2])):
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=(
                            f"Jurisdiction '{dept_check[2]}' is outside the 16 canonical Nanded "
                            "talukas permitted in strict HackFusion mode."
                        ),
                    )
        else:
            dept_only = conn.execute(
                "SELECT id FROM app.departments WHERE source_department_id = %s LIMIT 1;",
                (payload.source_department_id,),
            ).fetchone()
            if dept_only is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Unknown department code '{payload.source_department_id}'.",
                )

        # Idempotent duplicate-invite / existing-account prevention before external Auth call.
        try:
            conn.execute("SAVEPOINT admin_find_email_sp;")
            existing_row = conn.execute(
                "SELECT user_id, email, is_pending FROM app.admin_find_user_by_email(%s);",
                (normalized_email,),
            ).fetchone()
            conn.execute("RELEASE SAVEPOINT admin_find_email_sp;")
            if existing_row is not None and len(existing_row) >= 3:
                existing_id = existing_row[0]
                is_pending = bool(existing_row[2])
                if existing_id == actor.user_id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Administrators cannot invite or escalate their own account.",
                    )
                if is_pending:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=(
                            f"An invitation is already pending for {normalized_email} "
                            f"(user_id={existing_id}). No duplicate email was sent. "
                            "Use Add assignment on the existing account to adjust scope."
                        ),
                    )
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Account {normalized_email} already exists (user_id={existing_id}). "
                        "Use Add assignment on the existing user instead of sending an invite."
                    ),
                )
        except errors.UndefinedFunction:
            conn.execute("ROLLBACK TO SAVEPOINT admin_find_email_sp;")

    if not settings.supabase_url or not settings.supabase_secret_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase Auth Admin API is not configured on the backend.",
        )

    base_url = settings.supabase_url.rstrip("/")
    invite_body: dict[str, Any] = {"email": normalized_email}
    if payload.display_name and payload.display_name.strip():
        invite_body["data"] = {"display_name": payload.display_name.strip()}

    try:
        resp = httpx.post(
            f"{base_url}/auth/v1/invite",
            headers={
                "apikey": settings.supabase_secret_key,
                "Authorization": f"Bearer {settings.supabase_secret_key}",
                "Content-Type": "application/json",
            },
            json=invite_body,
            timeout=15.0,
        )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to reach Supabase Auth Admin invite service.",
        ) from exc

    if resp.status_code not in (200, 201):
        detail = "Failed to send staff invitation."
        try:
            err_json = resp.json()
            msg = (
                err_json.get("msg") or err_json.get("message") or err_json.get("error_description")
            )
            if msg:
                detail = str(msg)
        except Exception:
            pass
        code = (
            status.HTTP_409_CONFLICT
            if "already" in detail.lower()
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(status_code=code, detail=detail)

    try:
        invited_payload = resp.json()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Invitation service returned an unreadable non-JSON response.",
        ) from exc

    invited_id_raw = invited_payload.get("id") if isinstance(invited_payload, dict) else None
    if not invited_id_raw:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Invitation succeeded but did not return a user ID.",
        )
    try:
        invited_user_id = UUID(str(invited_id_raw))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Invitation returned an invalid non-UUID user ID.",
        ) from exc

    if invited_user_id == actor.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrators cannot invite or escalate their own account.",
        )

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        _require_active_platform_admin(conn, actor.user_id)
        try:
            assignment_id = _execute_staff_appointment_in_tx(
                conn,
                actor_user_id=actor.user_id,
                target_user_id=invited_user_id,
                source_department_id=payload.source_department_id,
                jurisdiction_code=clean_jur,
                role=payload.role,
                expires_at=clean_expiry,
                audit_action="ADMIN_INVITE_AND_APPOINT_OFFICER",
                reason=clean_reason,
            )
        except HTTPException as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=(
                    f"Invitation succeeded for {normalized_email} (user_id={invited_user_id}), "
                    f"but local staff assignment did not complete: {exc.detail.rstrip('.')}. "
                    "Use Add assignment on this existing user_id to complete setup."
                ),
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    f"Invitation succeeded for {normalized_email} (user_id={invited_user_id}), "
                    "but local role/audit persistence failed cleanly and rolled back. "
                    "Use Add assignment on this existing user_id to complete setup."
                ),
            ) from exc

    return AdminOfficerActionResponse(
        assignment_id=assignment_id,
        user_id=invited_user_id,
        email=normalized_email,
        role=payload.role,
        expires_at=clean_expiry,
        status="INVITED_AND_APPOINTED",
        message="Invitation sent and staff assignment saved.",
    )
