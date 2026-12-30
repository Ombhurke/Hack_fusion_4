"""Explainable Public Safety Priority Intelligence & human override service.

Architecture invariant: Intelligence is not Authority.
This engine computes transparent, verifiable recommendations from database facts only
(never fabricating nearby hospitals/schools or affected headcounts), and only an
authorized human officer/admin can persist a priority change with mandatory explanation.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from psycopg import Connection, errors

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import (
    AuditPersistenceError,
    record_audit_event,
    staff_actor_kind,
)
from app.features.officer_dashboard.service import (
    _lookup_grievance_filter,
    pick_primary_role,
    resolve_staff_scopes,
)
from app.features.priority_intelligence.schemas import (
    PriorityDataAvailability,
    PriorityDecisionRecord,
    PriorityDecisionRequest,
    PriorityDecisionResult,
    PriorityFactorItem,
    PriorityIntelligenceResponse,
    VerifiedPublicAssetItem,
)
from app.schemas.officer_queue import PriorityLevel

_PRIORITY_BASE_SCORE: dict[str, int] = {
    "LOW": 10,
    "MEDIUM": 30,
    "HIGH": 55,
    "CRITICAL": 85,
}
_VALID_PRIORITIES: frozenset[str] = frozenset({"CRITICAL", "HIGH", "MEDIUM", "LOW"})

_LIFE_SAFETY_RE = re.compile(
    r"\b("
    r"live\s+wire|electrocution|electrocut|collapse|collapsed|sinkhole|gas\s+leak|"
    r"fire|explosion|flooding|submerged|emergency|ambulance|sewage\s+overflow|"
    r"open\s+manhole|contaminated\s+water|toxic"
    r")\b",
    re.IGNORECASE,
)
_INFRA_DISRUPTION_RE = re.compile(
    r"\b("
    r"blocked|outage|blackout|waterlogging|water\s+cut|no\s+water|main\s+road|"
    r"burst\s+pipe|broken\s+pipeline|overflowing|drainage|transformer|street\s*light"
    r")\b",
    re.IGNORECASE,
)


def _map_score_to_priority(score: int) -> PriorityLevel:
    if score >= 80:
        return "CRITICAL"
    if score >= 55:
        return "HIGH"
    if score >= 30:
        return "MEDIUM"
    return "LOW"


def _authorize_scope_for_grievance(
    scopes: list[Any],
    *,
    dept_id: uuid.UUID | None,
    jur_id: uuid.UUID | None,
) -> str:
    """Verify actor holds active department & jurisdiction authority for the grievance."""
    matching = [
        s
        for s in scopes
        if s.department_id == dept_id
        and (s.jurisdiction_id is None or s.jurisdiction_id == jur_id or s.role == "admin")
    ]
    if not matching:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Grievance lies outside your authorized department or jurisdiction scope.",
        )
    return pick_primary_role(matching)


def _compute_priority_intelligence_in_tx(
    conn: Connection[Any],
    ref_or_id: str,
    *,
    now_utc: datetime | None = None,
) -> tuple[uuid.UUID, uuid.UUID | None, uuid.UUID | None, int, PriorityIntelligenceResponse]:
    now = now_utc or datetime.now(UTC)
    where_clause, lookup_val = _lookup_grievance_filter(ref_or_id)
    row = conn.execute(
        f"""
        SELECT
            g.id,
            g.tracking_ref,
            g.title,
            g.public_summary,
            g.status,
            g.priority,
            g.version,
            g.category_id,
            cm.category_name,
            cm.default_priority,
            cm.sensitive,
            g.department_id,
            g.jurisdiction_id,
            g.sla_due_at,
            g.critical_ack_due_at
        FROM app.grievances g
        LEFT JOIN app.category_master cm ON cm.category_id = g.category_id
        WHERE {where_clause};
        """,
        (lookup_val,),
    ).fetchone()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Grievance not found or outside your operational scope.",
        )

    (
        g_id,
        tracking_ref,
        title,
        summary,
        canonical_status,
        raw_priority,
        version,
        category_id,
        category_name,
        cat_default_prio,
        cat_sensitive,
        dept_id,
        jur_id,
        sla_due_at,
        critical_ack_due_at,
    ) = row

    original_priority: PriorityLevel | None = (
        raw_priority if raw_priority in _VALID_PRIORITIES else None
    )
    baseline_tier = (
        cat_default_prio
        if cat_default_prio in _VALID_PRIORITIES
        else (original_priority or "MEDIUM")
    )
    score = _PRIORITY_BASE_SCORE.get(str(baseline_tier), 30)
    factors: list[PriorityFactorItem] = [
        PriorityFactorItem(
            factor_key="category_policy",
            label="Category Policy & Sensitivity",
            signal_level="HIGH" if cat_sensitive else "BASELINE",
            score_delta=10 if cat_sensitive else 0,
            observed_value=(
                f"{category_name or category_id} (default {baseline_tier}"
                + (", sensitive policy" if cat_sensitive else "")
                + ")"
            ),
            verified_source="app.category_master",
            available=True,
        )
    ]
    if cat_sensitive:
        score += 10

    combined_text = f"{title or ''} {summary or ''}".strip()
    safety_matches = sorted({m.group(0).lower() for m in _LIFE_SAFETY_RE.finditer(combined_text)})
    if safety_matches:
        score += 25
        factors.append(
            PriorityFactorItem(
                factor_key="public_safety_hazard",
                label="Public Safety Hazard Cues",
                signal_level="CRITICAL",
                score_delta=25,
                observed_value=f"Detected safety keywords: {', '.join(safety_matches[:4])}",
                verified_source="app.grievances.title / public_summary",
                available=True,
            )
        )
    else:
        factors.append(
            PriorityFactorItem(
                factor_key="public_safety_hazard",
                label="Public Safety Hazard Cues",
                signal_level="BASELINE",
                score_delta=0,
                observed_value="No acute life-safety keywords identified in complaint text",
                verified_source="app.grievances.title / public_summary",
                available=True,
            )
        )

    disruption_matches = sorted(
        {m.group(0).lower() for m in _INFRA_DISRUPTION_RE.finditer(combined_text)}
    )
    if disruption_matches:
        score += 15
        factors.append(
            PriorityFactorItem(
                factor_key="service_disruption",
                label="Infrastructure / Service Disruption",
                signal_level="ELEVATED",
                score_delta=15,
                observed_value=f"Disruption indicators: {', '.join(disruption_matches[:4])}",
                verified_source="app.grievances.title / public_summary",
                available=True,
            )
        )

    # Verified spatial & public-safety assets lookup (never invent landmarks)
    coordinates_available = False
    assets_registry_available = False
    nearby_assets: list[VerifiedPublicAssetItem] = []
    unavailable_reasons: list[str] = []

    if isinstance(conn, Connection):
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT g2_prio_loc")
                cur.execute(
                    """
                    SELECT exact_point IS NOT NULL
                    FROM app.grievance_locations
                    WHERE grievance_id = %s
                    """,
                    (g_id,),
                )
                loc_row = cur.fetchone()
                cur.execute("RELEASE SAVEPOINT g2_prio_loc")
            coordinates_available = bool(loc_row and loc_row[0])
        except (errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege):
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT g2_prio_loc")

        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT g2_prio_assets_cnt")
                cur.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM app.public_safety_assets WHERE is_active = true
                    )
                    """
                )
                cnt_row = cur.fetchone()
                cur.execute("RELEASE SAVEPOINT g2_prio_assets_cnt")
            assets_registry_available = bool(cnt_row and cnt_row[0])
        except (errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege):
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT g2_prio_assets_cnt")

        if coordinates_available and assets_registry_available:
            try:
                with conn.cursor() as cur:
                    cur.execute("SAVEPOINT g2_prio_nearby")
                    cur.execute(
                        """
                        SELECT
                            a.id,
                            a.asset_name,
                            a.asset_type,
                            extensions.ST_Distance(gl.exact_point, a.location) AS dist_m,
                            a.address,
                            a.verified_source
                        FROM app.grievance_locations gl
                        JOIN app.public_safety_assets a
                          ON a.is_active = true AND a.location IS NOT NULL
                        WHERE gl.grievance_id = %s
                          AND gl.exact_point IS NOT NULL
                          AND extensions.ST_DWithin(gl.exact_point, a.location, 500.0)
                        ORDER BY dist_m ASC
                        LIMIT 5;
                        """,
                        (g_id,),
                    )
                    asset_rows = cur.fetchall()
                    cur.execute("RELEASE SAVEPOINT g2_prio_nearby")
                for ar in asset_rows:
                    nearby_assets.append(
                        VerifiedPublicAssetItem(
                            asset_id=ar[0],
                            asset_name=str(ar[1]),
                            asset_type=str(ar[2]),
                            distance_metres=round(float(ar[3]), 1),
                            address=str(ar[4] or ""),
                            verified_source=str(ar[5]),
                        )
                    )
            except (
                errors.UndefinedTable,
                errors.UndefinedColumn,
                errors.UndefinedFunction,
                errors.InsufficientPrivilege,
            ):
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK TO SAVEPOINT g2_prio_nearby")

    if not coordinates_available:
        unavailable_reasons.append("Exact grievance GPS coordinates are unavailable.")
    if not assets_registry_available:
        unavailable_reasons.append(
            "Verified public-safety asset registry (hospitals/schools/anganwadis) "
            "has no seeded entries."
        )

    if nearby_assets:
        score += 20
        names_preview = ", ".join(
            f"{a.asset_name} ({a.asset_type}, {int(a.distance_metres)}m)"
            for a in nearby_assets[:3]
        )
        factors.append(
            PriorityFactorItem(
                factor_key="verified_public_asset_proximity",
                label="Verified Public Asset Proximity (<=500m)",
                signal_level="CRITICAL",
                score_delta=20,
                observed_value=names_preview,
                verified_source="app.public_safety_assets + app.grievance_locations",
                available=True,
            )
        )
    else:
        factors.append(
            PriorityFactorItem(
                factor_key="verified_public_asset_proximity",
                label="Verified Public Asset Proximity",
                signal_level="UNAVAILABLE"
                if (not coordinates_available or not assets_registry_available)
                else "BASELINE",
                score_delta=0,
                observed_value=(
                    "Unavailable: " + " ".join(unavailable_reasons)
                    if unavailable_reasons
                    else "No verified hospitals, schools, or anganwadis within 500m."
                ),
                verified_source="app.public_safety_assets",
                available=coordinates_available and assets_registry_available,
            )
        )

    # Recurrence check over last 30 days in same category + jurisdiction
    recurrence_count = 0
    if isinstance(conn, Connection):
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT g2_prio_recurrence")
                cur.execute(
                    """
                    SELECT COUNT(*)::int
                    FROM app.grievances
                    WHERE category_id = %s
                      AND (%s::uuid IS NULL OR jurisdiction_id = %s::uuid)
                      AND id <> %s
                      AND created_at >= now() - interval '30 days';
                    """,
                    (category_id, jur_id, jur_id, g_id),
                )
                rec_row = cur.fetchone()
                cur.execute("RELEASE SAVEPOINT g2_prio_recurrence")
            recurrence_count = int(rec_row[0]) if rec_row else 0
        except (errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege):
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT g2_prio_recurrence")

    if recurrence_count >= 2:
        score += 15
        factors.append(
            PriorityFactorItem(
                factor_key="recurrence",
                label="Area Recurrence (30 Days)",
                signal_level="HIGH",
                score_delta=15,
                observed_value=(
                    f"{recurrence_count} similar complaints in same category/jurisdiction"
                ),
                verified_source="app.grievances (30d cohort)",
                available=True,
            )
        )
    else:
        factors.append(
            PriorityFactorItem(
                factor_key="recurrence",
                label="Area Recurrence (30 Days)",
                signal_level="BASELINE",
                score_delta=0,
                observed_value=f"{recurrence_count} related same-area complaints in last 30 days",
                verified_source="app.grievances (30d cohort)",
                available=True,
            )
        )

    # Affected people (no structured headcount column exists in grievance schema; report honestly)
    unavailable_reasons.append(
        "Structured affected-citizen headcount is not captured on grievance intake."
    )
    factors.append(
        PriorityFactorItem(
            factor_key="affected_people",
            label="Estimated Affected Population",
            signal_level="UNAVAILABLE",
            score_delta=0,
            observed_value="Unavailable (not recorded in structured grievance fields)",
            verified_source="app.grievances",
            available=False,
        )
    )

    # SLA urgency check
    if canonical_status not in ("RESOLVED", "CLOSED") and sla_due_at is not None:
        aware_due = sla_due_at if sla_due_at.tzinfo else sla_due_at.replace(tzinfo=UTC)
        rem_hours = (aware_due - now).total_seconds() / 3600.0
        if rem_hours < 0:
            score += 20
            factors.append(
                PriorityFactorItem(
                    factor_key="sla_urgency",
                    label="SLA Urgency",
                    signal_level="CRITICAL",
                    score_delta=20,
                    observed_value=f"SLA overdue by {abs(rem_hours):.1f}h",
                    verified_source="app.grievances.sla_due_at",
                    available=True,
                )
            )
        elif rem_hours <= 24:
            score += 10
            factors.append(
                PriorityFactorItem(
                    factor_key="sla_urgency",
                    label="SLA Urgency",
                    signal_level="ELEVATED",
                    score_delta=10,
                    observed_value=f"SLA deadline within {rem_hours:.1f}h",
                    verified_source="app.grievances.sla_due_at",
                    available=True,
                )
            )

    recommended_priority = _map_score_to_priority(score)
    priority_rank = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
    orig_rank = priority_rank.get(original_priority or "MEDIUM", 2)
    is_elevation = priority_rank[recommended_priority] > orig_rank

    active_reasons = [f.label for f in factors if f.score_delta > 0]
    if active_reasons:
        reason_text = (
            f"Recommended {recommended_priority} (score {score}) driven by: "
            + ", ".join(active_reasons)
            + "."
        )
    else:
        reason_text = (
            f"Recommended {recommended_priority} aligned with verified category baseline "
            f"({baseline_tier})."
        )

    decision_history: list[PriorityDecisionRecord] = []
    if isinstance(conn, Connection):
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT g2_prio_hist")
                cur.execute(
                    """
                    SELECT
                        id,
                        original_priority,
                        recommended_priority,
                        decided_priority,
                        decision_kind,
                        explanation,
                        decided_by_user_id,
                        actor_role,
                        created_at
                    FROM app.grievance_priority_decisions
                    WHERE grievance_id = %s
                    ORDER BY created_at DESC;
                    """,
                    (g_id,),
                )
                h_rows = cur.fetchall()
                cur.execute("RELEASE SAVEPOINT g2_prio_hist")
            for hr in h_rows:
                decision_history.append(
                    PriorityDecisionRecord(
                        id=hr[0],
                        original_priority=hr[1],
                        recommended_priority=hr[2],
                        decided_priority=hr[3],
                        decision_kind=hr[4],
                        explanation=hr[5],
                        decided_by_user_id=hr[6],
                        actor_role=hr[7],
                        created_at=hr[8],
                    )
                )
        except (errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege):
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT g2_prio_hist")

    resp = PriorityIntelligenceResponse(
        grievance_id=g_id,
        tracking_ref=str(tracking_ref),
        original_priority=original_priority,
        recommended_priority=recommended_priority,
        recommendation_reason=reason_text,
        is_elevation_recommended=is_elevation,
        total_score=score,
        contributing_factors=factors,
        nearby_verified_assets=nearby_assets,
        data_availability=PriorityDataAvailability(
            coordinates_available=coordinates_available,
            verified_public_assets_available=assets_registry_available,
            affected_people_available=False,
            recurrence_count_30d=recurrence_count,
            unavailable_reasons=unavailable_reasons,
        ),
        decision_history=decision_history,
        advisory_disclaimer=(
            "Intelligence is not Authority: AI/heuristic scoring is strictly advisory. "
            "Authorized officers control final priority decisions."
        ),
    )
    return g_id, dept_id, jur_id, int(version), resp


def get_priority_intelligence(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    settings: Settings,
) -> PriorityIntelligenceResponse:
    """Evaluate and explain priority signals for an authorized grievance."""
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        _, dept_id, jur_id, _, intel = _compute_priority_intelligence_in_tx(conn, ref_or_id)
        _authorize_scope_for_grievance(scopes, dept_id=dept_id, jur_id=jur_id)
        return intel


def apply_priority_decision(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    payload: PriorityDecisionRequest,
    settings: Settings,
) -> PriorityDecisionResult:
    """Persist officer approval or manual priority override with mandatory audit trail."""
    explanation = payload.explanation.strip()
    if len(explanation) < 5:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Priority decision explanation of at least 5 characters is required.",
        )

    if payload.action == "override" and payload.target_priority is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="target_priority is required for manual priority overrides.",
        )

    now = datetime.now(UTC)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        scopes = resolve_staff_scopes(conn, actor.user_id)
        g_id, dept_id, jur_id, current_ver, intel = _compute_priority_intelligence_in_tx(
            conn, ref_or_id, now_utc=now
        )
        actor_role = _authorize_scope_for_grievance(scopes, dept_id=dept_id, jur_id=jur_id)

        if payload.expected_version is not None and payload.expected_version != current_ver:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Case version conflict: expected {payload.expected_version}, "
                    f"found {current_ver}."
                ),
            )

        decided_priority: PriorityLevel = (
            intel.recommended_priority
            if payload.action == "approve_recommendation"
            else payload.target_priority  # type: ignore[assignment]
        )
        decision_kind = (
            "APPROVED_RECOMMENDATION"
            if payload.action == "approve_recommendation"
            else "MANUAL_OVERRIDE"
        )

        upd_row = conn.execute(
            """
            UPDATE app.grievances
            SET priority = %s,
                updated_at = now()
            WHERE id = %s
            RETURNING version, updated_at;
            """,
            (decided_priority, g_id),
        ).fetchone()
        new_version = int(upd_row[0]) if upd_row else current_ver + 1
        decided_at = upd_row[1] if upd_row else now

        dec_row = conn.execute(
            """
            INSERT INTO app.grievance_priority_decisions (
                grievance_id,
                original_priority,
                recommended_priority,
                decided_priority,
                decision_kind,
                explanation,
                recommendation_reason,
                factors_json,
                data_availability_json,
                decided_by_user_id,
                actor_role
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s)
            RETURNING id, created_at;
            """,
            (
                g_id,
                intel.original_priority,
                intel.recommended_priority,
                decided_priority,
                decision_kind,
                explanation,
                intel.recommendation_reason,
                json.dumps([f.model_dump(mode="json") for f in intel.contributing_factors]),
                json.dumps(intel.data_availability.model_dump(mode="json")),
                actor.user_id,
                actor_role,
            ),
        ).fetchone()
        decision_id = dec_row[0] if dec_row else uuid.uuid4()

        action_name = (
            "priority.recommendation_approved"
            if decision_kind == "APPROVED_RECOMMENDATION"
            else "priority.manual_override"
        )
        try:
            audit_id = record_audit_event(
                conn,
                AuditEventInput(
                    grievance_id=g_id,
                    actor_user_id=actor.user_id,
                    actor_kind=staff_actor_kind(actor_role),
                    action=action_name,
                    target_table="app.grievances",
                    target_id=str(g_id),
                    safe_metadata={
                        "previous_priority": intel.original_priority,
                        "recommended_priority": intel.recommended_priority,
                        "updated_priority": decided_priority,
                        "decision_kind": decision_kind,
                        "explanation": explanation,
                    },
                ),
            )
        except AuditPersistenceError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            ) from exc

    return PriorityDecisionResult(
        decision_id=decision_id,
        grievance_id=g_id,
        tracking_ref=intel.tracking_ref,
        previous_priority=intel.original_priority,
        recommended_priority=intel.recommended_priority,
        updated_priority=decided_priority,
        decision_kind=decision_kind,  # type: ignore[arg-type]
        explanation=explanation,
        version=new_version,
        audit_event_id=audit_id,
        decided_at=decided_at,
    )
