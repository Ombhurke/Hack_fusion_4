"""Service logic for P6 Access Hierarchy and Role Permissions."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, status
from psycopg import Connection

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
    """Determine highest active staff role for a user."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT role FROM app.staff_assignments
            WHERE user_id = %s AND is_active = true
            """,
            (user_id,),
        )
        rows = cur.fetchall()

    roles = {r[0].lower() for r in rows if r[0]}
    if "admin" in roles:
        return "admin"
    if "supervisor" in roles:
        return "supervisor"
    if "officer" in roles:
        return "officer"
    return "citizen"


def evaluate_access(
    user_id: uuid.UUID,
    permission_code: str,
    settings: Settings,
) -> AccessCheckResponse:
    """Check if the calling user holds the requested permission token."""
    with open_rls_transaction(user_id, settings=settings) as conn:
        tier = resolve_actor_tier(conn, user_id)

    allowed_codes = {p.permission_code for p in get_all_permissions_for_tier(tier)}
    is_allowed = permission_code in allowed_codes
    reason = (
        f"Permission granted via '{tier}' tier."
        if is_allowed
        else f"Permission '{permission_code}' is not granted to '{tier}' tier."
    )

    return AccessCheckResponse(
        permission_code=permission_code,
        is_allowed=is_allowed,
        effective_role=tier,
        reason=reason,
    )


def provision_staff_role(
    admin_id: uuid.UUID,
    payload: StaffProvisioningRequest,
    settings: Settings,
) -> StaffProvisioningResponse:
    """Assign or modify staff role (admin only)."""
    with open_rls_transaction(admin_id, settings=settings) as conn:
        caller_tier = resolve_actor_tier(conn, admin_id)
        if caller_tier != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only system administrators may provision staff roles.",
            )

        with conn.cursor() as cur:
            if payload.action == "REVOKE":
                cur.execute(
                    """
                    UPDATE app.staff_assignments
                    SET is_active = false
                    WHERE user_id = %s
                    """,
                    (payload.target_user_id,),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO app.staff_assignments (
                        user_id, role, department_id, is_active
                    ) VALUES (%s, %s, %s, true)
                    """,
                    (payload.target_user_id, payload.assigned_role, payload.department_id),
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
                        payload.reason,
                    ),
                )
                cur.execute("RELEASE SAVEPOINT p6_prov_sp;")
                audit_mode = "persisted"
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT p6_prov_sp;")
                audit_mode = "migration_pending"

    return StaffProvisioningResponse(
        provisioning_id=prov_id,
        target_user_id=payload.target_user_id,
        new_role="citizen" if payload.action == "REVOKE" else payload.assigned_role,
        action=payload.action,
        audit_storage_mode=audit_mode,  # type: ignore[arg-type]
    )
