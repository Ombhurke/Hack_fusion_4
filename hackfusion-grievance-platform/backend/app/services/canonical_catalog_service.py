"""Single authoritative database-backed catalog access layer for LokSuno.

Reads exclusively from normalized PostgreSQL tables imported from the official CSVs:
- `app.category_master` (30 canonical policy rows)
- `app.departments` (20 canonical department directory rows)
- `app.jurisdictions` / `app.department_jurisdictions` (exact 16 Nanded talukas in strict profile)
- `app.department_ai_employees` (dynamic employee discovery — ZERO hardcoded dept IDs)
- `app.historical_grievances` (strictly isolated from active `app.grievances`)

Never silently defaults missing SLAs or categories. In `hackfusion_strict_profile=True`,
admin `department_routing_overrides` are ignored so `app.category_master` remains unalterable.
The standalone CSV loader (`app.features.specialists.canonical_data`) is strictly for
import, validation, and duration-stats verification — NOT a competing runtime policy authority.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status

# Canonical set of 16 Nanded talukas supplied by the official HackFusion 4.0 CSV pack.
# Used strictly for parity/scope validation (actual records still come from `app.jurisdictions`).
CANONICAL_NANDED_16_TALUKAS: frozenset[str] = frozenset(
    {
        "Ardhapur",
        "Bhokar",
        "Biloli",
        "Degloor",
        "Dharmabad",
        "Hadgaon",
        "Himayatnagar",
        "Kandhar",
        "Kinwat",
        "Loha",
        "Mahur",
        "Mudkhed",
        "Mukhed",
        "Naigaon",
        "Nanded",
        "Umri",
    }
)
CANONICAL_NANDED_16_NORMALIZED: frozenset[str] = frozenset(
    t.lower() for t in CANONICAL_NANDED_16_TALUKAS
)


def is_canonical_nanded_taluka(name: str | None) -> bool:
    """Return True iff `name` matches one of the 16 supplied Nanded talukas (case-insensitive)."""
    cleaned = " ".join((name or "").strip().split()).lower()
    return bool(cleaned) and cleaned in CANONICAL_NANDED_16_NORMALIZED


def require_canonical_nanded_taluka(name: str | None, *, strict: bool) -> str | None:
    """Reject out-of-Nanded talukas with HTTP 422 when strict HackFusion profile is active."""
    cleaned = " ".join((name or "").strip().split()) or None
    if not strict:
        return cleaned
    if not cleaned or not is_canonical_nanded_taluka(cleaned):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Taluka '{cleaned or 'MISSING'}' is outside the 16 canonical Nanded talukas "
                "allowed in HackFusion compliance mode."
            ),
        )
    return cleaned


@dataclass(frozen=True)
class AuthoritativeCategoryPolicy:
    """Strict non-defaulted category policy row loaded from `app.category_master`."""

    category_id: str
    category_name: str
    subcategory: str
    responsible_department_id: UUID
    source_department_id: str
    department_name: str
    is_exempt_24x7: bool
    sla_days: int
    sensitive: bool
    identity_hiding: bool
    default_priority: str
    auto_resolution_allowed: bool
    policy_note: str
    override_applied: bool = False
    required_fields: tuple[str, ...] = ()
    evidence_mode: str | None = None
    escalation_supervisor_hours: int = 24
    escalation_senior_hours: int = 12
    require_review: bool = False
    local_rule_applied: bool = False
    policy_version: str = "V1"


def _load_v4_policy_extensions(
    conn: Any,
    *,
    category_id: str,
    jurisdiction_id: UUID | None,
    taluka_name: str | None,
    strict_hackfusion_profile: bool = False,
) -> tuple[
    tuple[str, ...],
    str | None,
    int,
    int,
    str,
    tuple[UUID, str, str, bool, int, bool] | None,
]:
    """Safely read V2-V4 category columns and optional local taluka rule if present."""
    req_fields: tuple[str, ...] = ()
    ev_mode: str | None = None
    sup_h = 24
    sen_h = 12
    p_ver = "V1"
    local_rule: tuple[UUID, str, str, bool, int, bool] | None = None
    try:
        conn.execute("SAVEPOINT sp_v4_policy_ext")
        ext_row = conn.execute(
            """
            SELECT
                required_fields,
                evidence_mode,
                escalation_supervisor_hours,
                escalation_senior_hours,
                policy_version
            FROM app.category_master
            WHERE category_id = %s;
            """,
            (category_id,),
        ).fetchone()
        if ext_row and len(ext_row) >= 5:
            req_fields = tuple(str(x) for x in (ext_row[0] or []) if str(x).strip())
            ev_mode = str(ext_row[1]) if ext_row[1] else None
            sup_h = int(ext_row[2]) if ext_row[2] else 24
            sen_h = int(ext_row[3]) if ext_row[3] else 12
            p_ver = str(ext_row[4] or "V1")

        if jurisdiction_id is not None or (taluka_name and taluka_name.strip()):
            lr_row = conn.execute(
                """
                SELECT
                    plr.department_id,
                    d.source_department_id,
                    d.department_name,
                    d.is_exempt_24x7,
                    plr.sla_days,
                    plr.require_review
                FROM app.policy_local_rules plr
                JOIN app.departments d ON d.id = plr.department_id
                WHERE plr.category_id = %s
                  AND (
                      (%s::uuid IS NOT NULL AND plr.jurisdiction_id = %s::uuid)
                      OR (%s::text IS NOT NULL AND LOWER(plr.taluka_name) = LOWER(%s::text))
                  )
                ORDER BY (plr.jurisdiction_id IS NOT NULL) DESC
                LIMIT 1;
                """,
                (
                    category_id,
                    str(jurisdiction_id) if jurisdiction_id else None,
                    str(jurisdiction_id) if jurisdiction_id else None,
                    taluka_name.strip() if taluka_name else None,
                    taluka_name.strip() if taluka_name else None,
                ),
            ).fetchone()
            if lr_row and len(lr_row) >= 6:
                local_rule = (
                    lr_row[0],
                    str(lr_row[1]),
                    str(lr_row[2]),
                    bool(lr_row[3]),
                    int(lr_row[4]),
                    bool(lr_row[5]),
                )
        conn.execute("RELEASE SAVEPOINT sp_v4_policy_ext")
    except Exception as exc:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT sp_v4_policy_ext")
        except Exception:
            pass
        if strict_hackfusion_profile:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    f"Active policy extensions/local rules could not be read for {category_id} "
                    f"({type(exc).__name__}); refusing silent V1 fallback."
                ),
            ) from exc
    return req_fields, ev_mode, sup_h, sen_h, p_ver, local_rule


@dataclass(frozen=True)
class ConfiguredDepartmentEmployee:
    """Dynamically discovered active AI employee binding from PostgreSQL."""

    department_uuid: UUID
    source_department_id: str
    department_name: str
    employee_id: UUID
    employee_status: str
    published_revision_id: UUID | None


def load_authoritative_category_policy(
    conn: Any,
    *,
    category_id: str,
    subcategory: str | None = None,
    jurisdiction_id: UUID | None = None,
    taluka_name: str | None = None,
    strict_hackfusion_profile: bool = False,
) -> AuthoritativeCategoryPolicy:
    """Load exact policy from `app.category_master` without silent SLA/category defaults.

    When `strict_hackfusion_profile=True`, `app.department_routing_overrides` are ignored
    so admin overrides cannot mutate canonical CSV routing.
    """
    cid = (category_id or "").strip().upper()
    if not cid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="category_id is required and cannot be defaulted.",
        )

    if strict_hackfusion_profile:
        row = conn.execute(
            """
            SELECT
                cm.category_id,
                cm.category_name,
                cm.subcategory,
                cm.responsible_department_id,
                d.source_department_id,
                d.department_name,
                d.is_exempt_24x7,
                cm.sla_days,
                cm.sensitive,
                cm.identity_hiding,
                cm.default_priority,
                cm.auto_resolution_allowed,
                cm.policy_note,
                false AS override_applied
            FROM app.category_master cm
            JOIN app.departments d ON d.id = cm.responsible_department_id
            WHERE cm.category_id = %s;
            """,
            (cid,),
        ).fetchone()
    else:
        jur_str = str(jurisdiction_id) if jurisdiction_id else None
        row = conn.execute(
            """
            SELECT
                cm.category_id,
                cm.category_name,
                cm.subcategory,
                COALESCE(ov.target_department_id, cm.responsible_department_id) AS eff_dept_id,
                d.source_department_id,
                d.department_name,
                d.is_exempt_24x7,
                cm.sla_days,
                cm.sensitive,
                cm.identity_hiding,
                cm.default_priority,
                cm.auto_resolution_allowed,
                cm.policy_note,
                (ov.target_department_id IS NOT NULL) AS override_applied
            FROM app.category_master cm
            LEFT JOIN LATERAL (
                SELECT o.target_department_id
                FROM app.department_routing_overrides o
                WHERE o.category_id = cm.category_id
                  AND o.is_active = true
                  AND o.effective_from <= now()
                  AND (
                      o.jurisdiction_id IS NULL
                      OR (%s::uuid IS NOT NULL AND o.jurisdiction_id = %s::uuid)
                  )
                ORDER BY (o.jurisdiction_id IS NOT NULL) DESC, o.effective_from DESC
                LIMIT 1
            ) ov ON true
            JOIN app.departments d ON d.id = COALESCE(ov.target_department_id, cm.responsible_department_id)
            WHERE cm.category_id = %s;
            """,
            (jur_str, jur_str, cid),
        ).fetchone()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Category '{cid}' is not present in authoritative app.category_master.",
        )
    if subcategory is not None and str(row[2]) != subcategory:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Subcategory '{subcategory}' does not match authoritative "
                f"app.category_master subcategory '{row[2]}' for category '{cid}'."
            ),
        )

    if row[7] is None or int(row[7]) <= 0:
        raise ValueError(
            f"Authoritative category '{cid}' has missing or non-positive sla_days in DB."
        )

    sensitive = bool(row[8])
    identity_hiding = bool(row[9])
    auto_allowed = bool(row[11])
    if (sensitive or identity_hiding) and auto_allowed:
        raise ValueError(
            f"Policy integrity violation: category '{cid}' marks sensitive/identity_hiding "
            "together with auto_resolution_allowed=true."
        )

    req_fields, ev_mode, sup_h, sen_h, p_ver, local_rule = _load_v4_policy_extensions(
        conn,
        category_id=cid,
        jurisdiction_id=jurisdiction_id,
        taluka_name=taluka_name,
        strict_hackfusion_profile=strict_hackfusion_profile,
    )
    eff_dept_id = row[3]
    eff_dept_code = str(row[4])
    eff_dept_name = str(row[5])
    eff_exempt = bool(row[6])
    eff_sla_days = int(row[7])
    eff_auto_allowed = auto_allowed
    eff_require_review = not eff_auto_allowed
    local_applied = False
    if local_rule is not None:
        lr_dept_id, lr_dept_code, lr_dept_name, lr_exempt, lr_sla_days, lr_req_rev = local_rule
        eff_dept_id = lr_dept_id
        eff_dept_code = lr_dept_code
        eff_dept_name = lr_dept_name
        eff_exempt = lr_exempt
        eff_sla_days = lr_sla_days
        # Local rule require_review=True enforces review; False never weakens master protections.
        eff_auto_allowed = auto_allowed and not lr_req_rev
        eff_require_review = not eff_auto_allowed
        local_applied = True

    return AuthoritativeCategoryPolicy(
        category_id=str(row[0]),
        category_name=str(row[1]),
        subcategory=str(row[2]),
        responsible_department_id=eff_dept_id,
        source_department_id=eff_dept_code,
        department_name=eff_dept_name,
        is_exempt_24x7=eff_exempt,
        sla_days=eff_sla_days,
        sensitive=sensitive,
        identity_hiding=identity_hiding,
        default_priority=str(row[10]),
        auto_resolution_allowed=eff_auto_allowed,
        policy_note=str(row[12] or ""),
        override_applied=bool(row[13]) or local_applied,
        required_fields=req_fields,
        evidence_mode=ev_mode,
        escalation_supervisor_hours=sup_h,
        escalation_senior_hours=sen_h,
        require_review=eff_require_review,
        local_rule_applied=local_applied,
        policy_version=p_ver,
    )


def discover_configured_employees(conn: Any) -> list[ConfiguredDepartmentEmployee]:
    """Discover active departmental AI employees dynamically from `app.department_agents`.

    Matches exact schema in `20261203000100_department_ai_employees.sql`:
    - table: `app.department_agents`
    - status: `'active'` (CHECK IN ('draft', 'active', 'paused'))
    - published revision column: `active_published_revision_id`
    """
    rows = conn.execute(
        """
        SELECT
            d.id,
            d.source_department_id,
            d.department_name,
            a.id,
            a.status,
            a.active_published_revision_id
        FROM app.department_agents a
        JOIN app.departments d ON d.id = a.department_id
        WHERE a.status = 'active'
          AND a.active_published_revision_id IS NOT NULL
        ORDER BY d.source_department_id ASC;
        """
    ).fetchall()
    return [
        ConfiguredDepartmentEmployee(
            department_uuid=r[0],
            source_department_id=str(r[1]),
            department_name=str(r[2]),
            employee_id=r[3],
            employee_status=str(r[4]),
            published_revision_id=r[5],
        )
        for r in rows
    ]


def verify_history_isolated_from_active(conn: Any) -> dict[str, int]:
    """Confirm zero synthetic historical IDs (`app.historical_grievances.grievance_id`) leaked into active `app.grievances`."""
    hist_total = int(conn.execute("SELECT COUNT(*) FROM app.historical_grievances").fetchone()[0])
    active_overlap = int(
        conn.execute(
            """
            SELECT COUNT(*)
            FROM app.grievances g
            JOIN app.historical_grievances h ON h.grievance_id = g.tracking_ref
            """
        ).fetchone()[0]
    )
    return {"historical_total": hist_total, "active_overlap_count": active_overlap}


def get_profile_activation_status(settings: Any) -> dict[str, Any]:
    """Return explicit HackFusion strict-profile activation status for diagnostics/health."""
    strict = bool(getattr(settings, "hackfusion_strict_profile", False))
    return {
        "hackfusion_strict_profile": strict,
        "taluka_restriction": "nanded_16_only" if strict else "unrestricted_db_jurisdictions",
        "admin_routing_overrides_allowed": not strict,
        "allowed_taluka_count": len(CANONICAL_NANDED_16_TALUKAS) if strict else None,
    }
