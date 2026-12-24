"""Service logic for P6 Access Hierarchy and Role Permissions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from psycopg import Connection, errors

from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.access_hierarchy.schemas import (
    AccessCheckResponse,
    RolePermissionEntry,
    RolePermissionMatrixResponse,
    StaffProvisioningRequest,
    StaffProvisioningResponse,
    TierDefinition,
    UserTier,
)
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import record_audit_event
from app.features.governance_auth import is_active_platform_admin

_CANONICAL_PERMISSIONS: dict[UserTier, list[tuple[str, str, str]]] = {
    "citizen": [
        ("grievance:view_own", "View grievances submitted by self", "Grievance"),
        ("grievance:submit", "Submit new public or sensitive grievance", "Grievance"),
        ("profile:manage", "Update personal display name and language", "Profile"),
        ("timeline:view_public", "View public grievance activity events", "Timeline"),
        ("evidence:upload", "Upload secure evidence documents or photos", "Evidence"),
    ],
    "officer": [
        ("grievance:view_dept", "View cases assigned within departmental scope", "Grievance"),
        ("grievance:transition", "Update case redressal status in department", "Grievance"),
        ("notes:create_internal", "Record staff-only private notes", "Internal Notes"),
        ("evidence:redact", "Apply visual privacy redactions to evidence", "Evidence"),
    ],
    "supervisor": [
        ("grievance:assign", "Assign or reassign cases across officers", "Assignment"),
        ("grievance:supervisor_review", "Approve or reopen resolved cases", "Review"),
        ("sla:view_metrics", "Inspect department SLA breach timelines", "SLA"),
        ("sla:escalate", "Trigger manual or automated SLA escalations", "SLA"),
    ],
    "admin": [
        ("admin:manage_staff", "Assign, promote, or revoke staff roles", "Administration"),
        ("admin:view_audit", "Access immutable global audit trails", "Administration"),
        ("admin:configure_system", "Configure department rules and calendars", "Administration"),
        ("privacy:view_anonymised_export", "Export safe de-identified data", "Privacy"),
    ],
}


def get_all_permissions_for_tier(tier: UserTier) -> list[RolePermissionEntry]:
    """Return aggregated permissions inherited down the hierarchy."""
    tier_order: list[UserTier] = ["citizen", "officer", "supervisor", "admin"]
    idx = tier_order.index(tier)
    active_tiers = tier_order[: idx + 1]

    entries: list[RolePermissionEntry] = []
    seen: set[str] = set()
    for t in active_tiers:
        for code, desc, cat in _CANONICAL_PERMISSIONS.get(t, []):
            if code not in seen:
                seen.add(code)
                entries.append(
                    RolePermissionEntry(permission_code=code, description=desc, category=cat)
                )
    return entries


def get_permission_matrix() -> RolePermissionMatrixResponse:
    """Build the global hierarchical matrix."""
    tiers = [
        TierDefinition(
            role="citizen",
            tier_level=1,
            display_title="Citizen",
            permissions=get_all_permissions_for_tier("citizen"),
        ),
        TierDefinition(
            role="officer",
            tier_level=2,
            display_title="Departmental Officer",
            permissions=get_all_permissions_for_tier("officer"),
        ),
        TierDefinition(
            role="supervisor",
            tier_level=3,
            display_title="Jurisdictional Supervisor",
            permissions=get_all_permissions_for_tier("supervisor"),
        ),
        TierDefinition(
            role="admin",
            tier_level=4,
            display_title="System Administrator",
            permissions=get_all_permissions_for_tier("admin"),
        ),
    ]
    total_perms = len({p.permission_code for t in tiers for p in t.permissions})
    return RolePermissionMatrixResponse(tiers=tiers, total_permissions=total_perms)


def resolve_actor_tier(conn: Connection[Any], user_id: uuid.UUID) -> UserTier:
    """Determine highest active, unexpired staff role for a user."""
    now = datetime.now(UTC)
    if isinstance(conn, Connection):
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT p6_tier_exp")
                cur.execute(
                    """
                    SELECT role, expires_at FROM app.staff_assignments
                    WHERE user_id = %s AND is_active = true
                    """,
                    (user_id,),
                )
                rows = cur.fetchall()
                cur.execute("RELEASE SAVEPOINT p6_tier_exp")
        except errors.UndefinedColumn:
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT p6_tier_exp")
                cur.execute(
                    """
                    SELECT role FROM app.staff_assignments
                    WHERE user_id = %s AND is_active = true
                    """,
                    (user_id,),
                )
                rows = cur.fetchall()
    else:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT role FROM app.staff_assignments
                WHERE user_id = %s AND is_active = true
                """,
                (user_id,),
            )
            rows = cur.fetchall()

    roles: set[str] = set()
    for r in rows:
        if not r or not r[0]:
            continue
        if len(r) > 1 and isinstance(r[1], datetime):
            exp = r[1] if r[1].tzinfo else r[1].replace(tzinfo=UTC)
            if exp <= now:
                continue
        roles.add(str(r[0]).lower())
    if "admin" in roles:
        return "admin"
    if "supervisor" in roles:
        return "supervisor"
    if "officer" in roles:
        return "officer"
    return "citizen"


def is_staff_role_expired(
    conn: Connection[Any],
    user_id: uuid.UUID,
    *,
    department_id: uuid.UUID | None = None,
    reference_now: datetime | None = None,
) -> bool:
    """Check whether a staff member's active role(s) have expired (additive-column safe)."""
    now = reference_now or datetime.now(UTC)
    try:
        with conn.cursor() as cur:
            cur.execute("SAVEPOINT p6_role_expiry_chk")
            if department_id is not None:
                cur.execute(
                    """
                    SELECT expires_at
                    FROM app.staff_assignments
                    WHERE user_id = %s AND department_id = %s AND is_active = true
                    """,
                    (user_id, department_id),
                )
            else:
                cur.execute(
                    """
                    SELECT expires_at
                    FROM app.staff_assignments
                    WHERE user_id = %s AND is_active = true
                    """,
                    (user_id,),
                )
            rows = cur.fetchall()
            cur.execute("RELEASE SAVEPOINT p6_role_expiry_chk")
    except errors.UndefinedColumn, errors.UndefinedTable:
        with conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT p6_role_expiry_chk")
        return False

    if not rows:
        return False
    for row in rows:
        exp = row[0] if row else None
        if exp is None:
            return False
        if isinstance(exp, datetime):
            aware = exp if exp.tzinfo else exp.replace(tzinfo=UTC)
            if aware > now:
                return False
    return True


def evaluate_access(
    user_id: uuid.UUID,
    permission_code: str,
    settings: Settings,
) -> AccessCheckResponse:
    """Check if the calling user holds the requested departmental permission token.

    Platform administrator access is intentionally kept separate from departmental
    case-handling assignments (AQA-12): a platform admin with no active staff
    assignment remains `citizen` tier for case-handling permissions while
    `is_platform_admin=True` surfaces governance scope accurately.
    """
    with open_rls_transaction(user_id, settings=settings) as conn:
        tier = resolve_actor_tier(conn, user_id)
        is_plat_admin = is_active_platform_admin(conn, user_id)

    allowed_codes = {p.permission_code for p in get_all_permissions_for_tier(tier)}
    is_allowed = permission_code in allowed_codes
    if is_allowed:
        reason = f"Permission granted via active staff assignment ('{tier}' tier)."
    elif is_plat_admin:
        reason = (
            f"Platform administrator scope is active for governance and configuration, "
            f"but '{permission_code}' requires an active departmental staff assignment "
            f"(case-handling tier: '{tier}')."
        )
    else:
        reason = f"Permission '{permission_code}' is not granted to '{tier}' tier."

    return AccessCheckResponse(
        permission_code=permission_code,
        is_allowed=is_allowed,
        effective_role=tier,
        is_platform_admin=is_plat_admin,
        reason=reason,
    )


def _is_provisioning_admin(
    conn: Connection[Any], user_id: uuid.UUID, department_id: uuid.UUID | None = None
) -> bool:
    """Authorize active platform_admins globally or unexpired staff admin for target department."""
    if is_active_platform_admin(conn, user_id):
        return True
    if department_id is None:
        return False
    now = datetime.now(UTC)
    with conn.cursor() as cur:
        try:
            cur.execute("SAVEPOINT p6_dept_admin_chk")
            cur.execute(
                """
                SELECT expires_at
                FROM app.staff_assignments
                WHERE user_id = %s
                  AND department_id = %s
                  AND is_active = true
                  AND role = 'admin'
                """,
                (user_id, department_id),
            )
            rows = cur.fetchall()
            cur.execute("RELEASE SAVEPOINT p6_dept_admin_chk")
        except errors.UndefinedColumn:
            cur.execute("ROLLBACK TO SAVEPOINT p6_dept_admin_chk")
            cur.execute(
                """
                SELECT 1
                FROM app.staff_assignments
                WHERE user_id = %s
                  AND department_id = %s
                  AND is_active = true
                  AND role = 'admin'
                """,
                (user_id, department_id),
            )
            return bool(cur.fetchall())
    for row in rows:
        exp = row[0] if row else None
        if exp is None:
            return True
        if isinstance(exp, datetime):
            aware = exp if exp.tzinfo else exp.replace(tzinfo=UTC)
            if aware > now:
                return True
    return False


def provision_staff_role(
    admin_id: uuid.UUID,
    payload: StaffProvisioningRequest,
    settings: Settings,
) -> StaffProvisioningResponse:
    """Assign, modify, or scoped-revoke staff roles via canonical SECURITY DEFINER RPC."""
    if payload.target_user_id == admin_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Administrators cannot modify their own staff assignments or escalate privileges."
            ),
        )
    clean_reason = payload.reason.strip()
    if len(clean_reason) < 3:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Audit reason must be at least 3 characters.",
        )
    if payload.department_id is None and not (
        payload.action == "REVOKE" and payload.assignment_id is not None
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="department_id is required when provisioning or revoking staff assignments.",
        )
    if (
        payload.action != "REVOKE"
        and payload.assigned_role == "officer"
        and payload.jurisdiction_id is None
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Officer role assignment requires a valid jurisdiction_id.",
        )
    clean_expiry: datetime | None = None
    if payload.expires_at is not None and payload.action != "REVOKE":
        if payload.expires_at.tzinfo is None or payload.expires_at.utcoffset() is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Expiration timestamp must include an explicit timezone offset.",
            )
        clean_expiry = payload.expires_at.astimezone(UTC)
        if clean_expiry <= datetime.now(UTC):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Expiration timestamp must be in the future.",
            )

    with open_rls_transaction(admin_id, settings=settings) as conn:
        if not _is_provisioning_admin(conn, admin_id, payload.department_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Active platform administrator or target-department admin access required."
                ),
            )

        with conn.cursor() as cur:
            try:
                if payload.action == "REVOKE" and payload.assignment_id is not None:
                    cur.execute(
                        "SELECT app.admin_revoke_staff_assignment(%s)",
                        (payload.assignment_id,),
                    )
                elif clean_expiry is not None:
                    cur.execute(
                        "SELECT app.admin_provision_staff_role(%s, %s, %s, %s, %s, %s)",
                        (
                            payload.target_user_id,
                            payload.department_id,
                            payload.jurisdiction_id,
                            payload.assigned_role,
                            payload.action,
                            clean_expiry,
                        ),
                    )
                else:
                    cur.execute(
                        "SELECT app.admin_provision_staff_role(%s, %s, %s, %s, %s)",
                        (
                            payload.target_user_id,
                            payload.department_id,
                            payload.jurisdiction_id,
                            payload.assigned_role,
                            payload.action,
                        ),
                    )
                row = cur.fetchone()
                assignment_id = row[0] if row and row[0] is not None else None
            except errors.InsufficientPrivilege as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=str(exc).split("\n")[0]
                    or "Insufficient privileges for requested provisioning operation.",
                ) from exc
            except errors.NoDataFound as exc:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=str(exc).split("\n")[0]
                    or "No matching active staff assignment found for this scope.",
                ) from exc
            except errors.UniqueViolation as exc:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Target user already holds an active assignment for this scope.",
                ) from exc
            except (errors.SerializationFailure, errors.DeadlockDetected) as exc:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Concurrent provisioning conflict detected. Please retry.",
                ) from exc
            except errors.UndefinedFunction as exc:
                migration_hint = (
                    "20261224000400_phase1_rls_legal_hold_and_lifecycle_fixes.sql"
                    if (payload.action == "REVOKE" and payload.assignment_id is not None)
                    else "20261224000300_people_security_classification_and_lifecycle.sql"
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=(
                        "Requested provisioning capability requires migration "
                        f"{migration_hint}."
                    ),
                ) from exc
            except (
                errors.RaiseException,
                errors.CheckViolation,
                errors.ForeignKeyViolation,
                errors.InvalidParameterValue,
            ) as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=str(exc).split("\n")[0],
                ) from exc

            if payload.action == "REVOKE" and row is not None and assignment_id is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="No active staff assignment found for target user in this scope.",
                )

            prov_id = uuid.uuid4()
            try:
                cur.execute("SAVEPOINT p6_prov_sp;")
                cur.execute(
                    """
                    INSERT INTO app.staff_provisioning_audit (
                        id, admin_user_id, target_user_id, assigned_role,
                        department_id, action, reason
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        prov_id,
                        admin_id,
                        payload.target_user_id,
                        payload.assigned_role,
                        payload.department_id,
                        payload.action,
                        clean_reason,
                    ),
                )
                cur.execute("RELEASE SAVEPOINT p6_prov_sp;")
                audit_mode = "persisted"
            except errors.UndefinedTable, errors.UndefinedColumn:
                cur.execute("ROLLBACK TO SAVEPOINT p6_prov_sp;")
                audit_mode = "migration_pending"
            except errors.InsufficientPrivilege as exc:
                cur.execute("ROLLBACK TO SAVEPOINT p6_prov_sp;")
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Administrator lacks RLS permission to record staff provisioning audit.",
                ) from exc
            except Exception as exc:
                cur.execute("ROLLBACK TO SAVEPOINT p6_prov_sp;")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Unable to persist immutable staff provisioning audit record.",
                ) from exc

        record_audit_event(
            conn,
            AuditEventInput(
                grievance_id=None,
                actor_user_id=admin_id,
                actor_kind="system",
                action=f"staff_role.{payload.action.lower()}",
                target_table="app.staff_assignments",
                target_id=str(assignment_id or payload.target_user_id),
                policy_version="ACCESS_HIERARCHY_V1",
                outcome="SUCCEEDED",
                safe_metadata={
                    "target_user_id": str(payload.target_user_id),
                    "assigned_role": payload.assigned_role,
                    "department_id": str(payload.department_id),
                    "jurisdiction_id": str(payload.jurisdiction_id)
                    if payload.jurisdiction_id
                    else None,
                    "expires_at": clean_expiry.isoformat() if clean_expiry else None,
                    "action": payload.action,
                },
            ),
            allow_unprovisioned_fallback=True,
        )

    return StaffProvisioningResponse(
        provisioning_id=prov_id,
        target_user_id=payload.target_user_id,
        new_role="citizen" if payload.action == "REVOKE" else payload.assigned_role,
        action=payload.action,
        audit_storage_mode=audit_mode,  # type: ignore[arg-type]
    )
