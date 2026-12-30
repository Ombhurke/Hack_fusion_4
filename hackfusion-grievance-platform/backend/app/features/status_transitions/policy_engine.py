"""Centralized D3 operational policy engine implementing B3 eligibility and B4 execution.

Enforces deterministic category-master rules, sensitive and identity-hiding protections,
confidence thresholds, staff authority/expiry/jurisdiction checks, self-review prevention,
idempotent action receipts, digest verification, and canonical O3 status transitions.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import HTTPException, status
from psycopg import Connection, errors
from pydantic import BaseModel, ConfigDict, Field

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.audit.schemas import AuditEventInput
from app.features.audit.service import record_audit_event, staff_actor_kind
from app.features.status_transitions.schemas import (
    ALLOWED_TRANSITIONS,
    CanonicalStatus,
    TransitionRequest,
)
from app.features.status_transitions.service import (
    _check_transition_policy,
    _fetch_actor_assignments,
    _lookup_where,
    _select_role_for_case,
    _StaffAssignmentRow,
    apply_status_transition_in_tx,
)

POLICY_VERSION = "D3_OPS_POLICY_V1"
DEFAULT_CONFIDENCE_THRESHOLD = 0.70

DecisionOutcome = Literal[
    "ELIGIBLE",
    "DENIED",
    "OUT_OF_SCOPE",
    "UNCERTAIN_NEEDS_REVIEW",
]
PolicyQueue = Literal[
    "DEPARTMENT_QUEUE",
    "SENSITIVE_REVIEW_QUEUE",
    "SAFE_HUMAN_REVIEW_QUEUE",
    "UNASSIGNED_SAFE_QUEUE",
]
RequestedActionKind = Literal[
    "ROUTE",
    "ASSIGN",
    "REASSIGN",
    "STATUS_TRANSITION",
    "AUTO_RESOLVE",
    "APPROVE_RESOLUTION",
    "CLOSE_CASE",
    "ACCEPT_REOPEN",
    "REJECT_DISPUTE",
    "REJECT",
    "FIELD_DELEGATION",
]
PolicyActorKind = Literal["citizen", "officer", "admin", "agent", "system"]


@dataclass(frozen=True)
class CategoryPolicySnapshot:
    """Authoritative category policy values loaded from app.category_master."""

    category_id: str
    category_name: str
    responsible_department_id: uuid.UUID | None
    sla_days: int
    sensitive: bool
    identity_hiding: bool
    default_priority: str
    auto_resolution_allowed: bool
    policy_note: str | None = None
    is_active: bool = True
    local_rule_applied: bool = False
    local_rule_require_review: bool = False
    required_fields: tuple[str, ...] = ()
    evidence_mode: str | None = None


@dataclass(frozen=True)
class StaffAuthoritySnapshot:
    """Authoritative staff assignment snapshot for policy/authority evaluation."""

    user_id: uuid.UUID
    role: str
    department_id: uuid.UUID | None
    jurisdiction_id: uuid.UUID | None
    is_active: bool = True
    expires_at: datetime | None = None
    availability_status: str = "AVAILABLE"


@dataclass(frozen=True)
class OperationalEligibilityRequest:
    """Input for B3 operational eligibility evaluation (D3 -> D1 contract)."""

    grievance_id: uuid.UUID | None
    tracking_ref: str | None
    category_policy: CategoryPolicySnapshot | None
    department_id: uuid.UUID | None
    jurisdiction_id: uuid.UUID | None
    current_status: str
    requested_action: RequestedActionKind
    target_status: str | None
    actor_user_id: uuid.UUID | None
    actor_kind: PolicyActorKind
    actor_assignments: tuple[StaffAuthoritySnapshot, ...] = ()
    confidence: float | None = None
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD
    evidence_sufficient: bool | None = True
    is_sensitive_override: bool = False
    identity_hiding_override: bool = False
    in_scope: bool = True
    assigned_officer_id: uuid.UUID | None = None
    resolved_by_user_id: uuid.UUID | None = None
    now: datetime | None = None


class OperationalEligibilityDecision(BaseModel):
    """Structured B3 eligibility decision returned by D3 to D1 and officer UI."""

    model_config = ConfigDict(extra="forbid")

    eligible: bool
    outcome: DecisionOutcome
    allowed_action: str | None = None
    authority: str
    queue: PolicyQueue
    rule_code: str
    reason: str
    review_reason: str | None = None
    policy_version: str = POLICY_VERSION
    requires_human_review: bool = False
    sensitive_protected: bool = False
    identity_hiding_protected: bool = False
    auto_resolution_allowed: bool = False
    evidence_requirements_met: bool = True
    confidence_evaluated: float | None = None
    confidence_threshold: float = DEFAULT_CONFIDENCE_THRESHOLD


class ProposedOperationalActionRequest(BaseModel):
    """Input for B4 operational action execution (D1 -> D3 contract)."""

    model_config = ConfigDict(extra="forbid")

    operation_id: str = Field(..., min_length=4, max_length=128)
    trace_id: str | None = Field(default=None, max_length=128)
    action: Literal[
        "STATUS_TRANSITION",
        "AUTO_RESOLVE",
        "APPROVE_RESOLUTION",
        "CLOSE_CASE",
        "REJECT",
    ] = "STATUS_TRANSITION"
    target_status: CanonicalStatus | Literal["REJECTED"]
    expected_version: int = Field(..., ge=1)
    approval_id: uuid.UUID | None = None
    action_digest: str | None = Field(default=None, max_length=128)
    actor_kind: PolicyActorKind = "agent"
    reason_code: str | None = Field(default=None, max_length=64)
    safe_note: str | None = Field(default=None, max_length=500)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    confidence_threshold: float = Field(default=DEFAULT_CONFIDENCE_THRESHOLD, ge=0.0, le=1.0)
    evidence_sufficient: bool = True
    in_scope: bool = True
    resolution_attempt_id: uuid.UUID | None = None
    staged_evidence_ids: list[uuid.UUID] | None = None


class ProposedOperationalActionResult(BaseModel):
    """Durable B4 action execution result returned to D1 or callers."""

    model_config = ConfigDict(extra="forbid")

    operation_id: str
    trace_id: str | None = None
    executed: bool
    replayed: bool = False
    outcome: DecisionOutcome
    rule_code: str
    reason: str
    grievance_id: uuid.UUID | None = None
    tracking_ref: str | None = None
    from_status: str | None = None
    to_status: str | None = None
    version: int | None = None
    status_history_id: uuid.UUID | None = None
    approval_id: uuid.UUID | None = None
    action_digest: str | None = None
    queue: PolicyQueue
    sla_due_at_preserved: bool = True
    receipt_storage_mode: Literal["persisted", "migration_pending"] = "persisted"


class EligibilityEvaluationApiRequest(BaseModel):
    """HTTP payload for checking B3 operational eligibility on a grievance."""

    model_config = ConfigDict(extra="forbid")

    requested_action: RequestedActionKind = "STATUS_TRANSITION"
    target_status: str | None = Field(default=None, max_length=64)
    actor_kind: PolicyActorKind | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    confidence_threshold: float = Field(default=DEFAULT_CONFIDENCE_THRESHOLD, ge=0.0, le=1.0)
    evidence_sufficient: bool | None = True
    in_scope: bool = True


_ROLE_RANK: dict[str, int] = {"citizen": 0, "officer": 1, "admin": 2}
_REVIEW_DECISION_ACTIONS = frozenset(
    {"APPROVE_RESOLUTION", "CLOSE_CASE", "ACCEPT_REOPEN", "REJECT_DISPUTE"}
)


def is_assignment_expired(expires_at: datetime | None, reference_now: datetime) -> bool:
    """Return True when an optional role expiry timestamp is at or before reference_now."""
    if expires_at is None:
        return False
    ref = reference_now if reference_now.tzinfo else reference_now.replace(tzinfo=UTC)
    exp = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=UTC)
    return exp <= ref


def compute_operational_action_digest(
    *,
    grievance_id: uuid.UUID,
    action: str,
    target_status: str,
    expected_version: int,
    reason_code: str | None = None,
    safe_note: str | None = None,
) -> str:
    """Compute a deterministic SHA-256 digest binding the exact operational action."""
    canonical = json.dumps(
        {
            "grievance_id": str(grievance_id),
            "action": action.strip().upper(),
            "target_status": target_status.strip().upper(),
            "expected_version": expected_version,
            "reason_code": (reason_code or "").strip(),
            "safe_note": (safe_note or "").strip(),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _normalize_target_status(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip().upper()
    return cleaned or None


def evaluate_operational_eligibility(
    req: OperationalEligibilityRequest,
) -> OperationalEligibilityDecision:
    """Evaluate B3 policy, authority, sensitivity, identity hiding, scope, and transitions.

    Deterministic hard gates ALWAYS take precedence over model confidence scores.
    """
    now = req.now or datetime.now(UTC)
    target_status = _normalize_target_status(req.target_status)
    current_status = (req.current_status or "").strip().upper()
    cat = req.category_policy

    effective_sensitive = bool(req.is_sensitive_override or (cat.sensitive if cat else False))
    effective_identity_hiding = bool(
        req.identity_hiding_override or (cat.identity_hiding if cat else False)
    )
    auto_res_allowed = bool(
        cat is not None
        and cat.auto_resolution_allowed
        and not effective_sensitive
        and not effective_identity_hiding
    )
    ev_met = req.evidence_sufficient is not False
    is_automated_actor = req.actor_kind in {"agent", "system"}

    def _decision(
        *,
        eligible: bool,
        outcome: DecisionOutcome,
        authority: str,
        queue: PolicyQueue,
        rule_code: str,
        reason: str,
        allowed_action: str | None = None,
        review_reason: str | None = None,
        requires_human_review: bool = False,
    ) -> OperationalEligibilityDecision:
        return OperationalEligibilityDecision(
            eligible=eligible,
            outcome=outcome,
            allowed_action=allowed_action,
            authority=authority,
            queue=queue,
            rule_code=rule_code,
            reason=reason,
            review_reason=review_reason,
            policy_version=POLICY_VERSION,
            requires_human_review=requires_human_review,
            sensitive_protected=effective_sensitive,
            identity_hiding_protected=effective_identity_hiding,
            auto_resolution_allowed=auto_res_allowed,
            evidence_requirements_met=ev_met,
            confidence_evaluated=req.confidence,
            confidence_threshold=req.confidence_threshold,
        )

    # 1. Hard prohibition: never auto-reject or reject grievances via operational policy.
    if req.requested_action == "REJECT" or target_status == "REJECTED":
        return _decision(
            eligible=False,
            outcome="DENIED",
            authority="FORBIDDEN",
            queue="SAFE_HUMAN_REVIEW_QUEUE",
            rule_code="AUTO_REJECT_FORBIDDEN",
            reason=(
                "Mandatory policy prohibits rejecting grievances automatically or via AI action."
            ),
            review_reason="Human escalation required if complaint is invalid or duplicate.",
        )

    # 2. Out-of-scope / missing or inactive category policy.
    if not req.in_scope or cat is None or not cat.is_active:
        rule = "UNKNOWN_CATEGORY_OUT_OF_SCOPE" if cat is None else "CATEGORY_OUT_OF_SCOPE"
        reason = (
            "Category policy record is missing from category master; complaint is out of scope "
            "for autonomous action."
            if cat is None
            else "Complaint is flagged out of scope or category is inactive."
        )
        return _decision(
            eligible=False,
            outcome="OUT_OF_SCOPE",
            authority="HUMAN_TRIAGE_REQUIRED",
            queue="SAFE_HUMAN_REVIEW_QUEUE",
            rule_code=rule,
            reason=reason,
            review_reason="Route to human triage to verify department scope and policy category.",
            requires_human_review=True,
        )

    # 3. Department policy mismatch check (category master is source of truth).
    if (
        cat.responsible_department_id is not None
        and req.department_id is not None
        and cat.responsible_department_id != req.department_id
    ):
        return _decision(
            eligible=False,
            outcome="OUT_OF_SCOPE",
            authority="HUMAN_TRIAGE_REQUIRED",
            queue="SAFE_HUMAN_REVIEW_QUEUE",
            rule_code="DEPARTMENT_POLICY_MISMATCH",
            reason=(
                "Grievance department does not match authoritative category_master responsible "
                "department."
            ),
            review_reason="Verify department routing before executing operational actions.",
            requires_human_review=True,
        )

    # 4. Citizen cannot execute operational transitions or reviews.
    if req.actor_kind == "citizen":
        return _decision(
            eligible=False,
            outcome="DENIED",
            authority="CITIZEN_READ_OR_REQUEST_ONLY",
            queue="SAFE_HUMAN_REVIEW_QUEUE",
            rule_code="CITIZEN_MUTATION_FORBIDDEN",
            reason=(
                "Citizens may submit feedback or formal disputes, but cannot directly execute "
                "operational status changes, assignments, or reopenings."
            ),
        )

    # 5. Human staff authority, expiry, and jurisdiction verification.
    effective_authority = req.actor_kind
    if not is_automated_actor:
        if not req.actor_assignments:
            return _decision(
                eligible=False,
                outcome="DENIED",
                authority="NONE",
                queue="SAFE_HUMAN_REVIEW_QUEUE",
                rule_code="INSUFFICIENT_AUTHORITY",
                reason="No active staff assignment found for requesting actor.",
                requires_human_review=True,
            )

        active_rows = [a for a in req.actor_assignments if a.is_active]
        unexpired_rows = [a for a in active_rows if not is_assignment_expired(a.expires_at, now)]
        if active_rows and not unexpired_rows:
            return _decision(
                eligible=False,
                outcome="DENIED",
                authority="EXPIRED",
                queue="SAFE_HUMAN_REVIEW_QUEUE",
                rule_code="ROLE_EXPIRED",
                reason="Staff role assignment has expired and cannot authorize this action.",
                review_reason="Renew staff role or reassign case to an active officer.",
                requires_human_review=True,
            )
        if not unexpired_rows:
            return _decision(
                eligible=False,
                outcome="DENIED",
                authority="INACTIVE",
                queue="SAFE_HUMAN_REVIEW_QUEUE",
                rule_code="INSUFFICIENT_AUTHORITY",
                reason="Staff assignment is inactive or revoked.",
                requires_human_review=True,
            )

        # Verify department & jurisdiction coverage unless caller holds active platform admin role.
        admin_rows = [a for a in unexpired_rows if a.role.lower() == "admin"]
        if admin_rows:
            effective_authority = "admin"
        else:
            if req.department_id is not None:
                dept_matched = [
                    a
                    for a in unexpired_rows
                    if a.department_id is None or a.department_id == req.department_id
                ]
                if not dept_matched:
                    return _decision(
                        eligible=False,
                        outcome="DENIED",
                        authority="WRONG_DEPARTMENT",
                        queue="SAFE_HUMAN_REVIEW_QUEUE",
                        rule_code="WRONG_DEPARTMENT",
                        reason=(
                            "Staff assignment does not cover the grievance's responsible "
                            "department."
                        ),
                    )
            else:
                dept_matched = unexpired_rows

            if req.jurisdiction_id is None and req.requested_action in {
                "AUTO_RESOLVE",
                "APPROVE_RESOLUTION",
                "CLOSE_CASE",
            }:
                return _decision(
                    eligible=False,
                    outcome="UNCERTAIN_NEEDS_REVIEW",
                    authority="UNVERIFIED_JURISDICTION",
                    queue="SAFE_HUMAN_REVIEW_QUEUE",
                    rule_code="JURISDICTION_UNVERIFIED",
                    reason=(
                        "Grievance jurisdiction cannot be verified; human review is required "
                        "before resolution or closure."
                    ),
                    review_reason="Confirm jurisdiction before final operational action.",
                    requires_human_review=True,
                )

            if req.jurisdiction_id is not None:
                jur_matched = [
                    a
                    for a in dept_matched
                    if a.jurisdiction_id is None or a.jurisdiction_id == req.jurisdiction_id
                ]
                if not jur_matched:
                    return _decision(
                        eligible=False,
                        outcome="DENIED",
                        authority="WRONG_JURISDICTION",
                        queue="SAFE_HUMAN_REVIEW_QUEUE",
                        rule_code="WRONG_JURISDICTION",
                        reason="Staff assignment does not cover this grievance jurisdiction.",
                    )
            else:
                jur_matched = dept_matched

            effective_authority = max(
                (a.role.lower() for a in jur_matched),
                key=lambda r: _ROLE_RANK.get(r, 0),
            )

    # 6. Self-review prevention for independent review decisions.
    if (
        not is_automated_actor
        and req.actor_user_id is not None
        and req.requested_action in _REVIEW_DECISION_ACTIONS
        and (
            (req.assigned_officer_id is not None and req.actor_user_id == req.assigned_officer_id)
            or (
                req.resolved_by_user_id is not None and req.actor_user_id == req.resolved_by_user_id
            )
        )
    ):
        return _decision(
            eligible=False,
            outcome="DENIED",
            authority=effective_authority,
            queue="SAFE_HUMAN_REVIEW_QUEUE",
            rule_code="SELF_REVIEW_FORBIDDEN",
            reason=(
                "Independent review policy prohibits a staff member from approving or "
                "adjudicating their own assigned or submitted resolution."
            ),
            review_reason="Escalate to a different officer or platform administrator.",
            requires_human_review=True,
        )

    # 7. Sensitive & identity-hiding safeguards ALWAYS override model confidence!
    is_closing_action = req.requested_action in {"AUTO_RESOLVE", "CLOSE_CASE"} or (
        target_status in {"RESOLVED", "CLOSED"}
    )
    if effective_sensitive and is_closing_action and is_automated_actor:
        return _decision(
            eligible=False,
            outcome="UNCERTAIN_NEEDS_REVIEW",
            authority="POLICY_LOCKED_SENSITIVE",
            queue="SENSITIVE_REVIEW_QUEUE",
            rule_code="SENSITIVE_AUTO_CLOSE_FORBIDDEN",
            reason=(
                "Sensitive grievances must NEVER be automatically resolved or closed, "
                "regardless of model confidence."
            ),
            review_reason="Route to authorized human officer for confidential review.",
            requires_human_review=True,
        )

    if effective_identity_hiding and is_closing_action and is_automated_actor:
        return _decision(
            eligible=False,
            outcome="UNCERTAIN_NEEDS_REVIEW",
            authority="POLICY_LOCKED_IDENTITY_HIDING",
            queue="SENSITIVE_REVIEW_QUEUE",
            rule_code="IDENTITY_HIDING_AUTO_CLOSE_FORBIDDEN",
            reason=(
                "Identity-hiding grievances must remain under human review and cannot be "
                "automatically resolved or closed."
            ),
            review_reason="Preserve complainant anonymity and route to human officer.",
            requires_human_review=True,
        )

    # 8. Automated / AI action restrictions: confidence, evidence, jurisdiction, CLOSED guard.
    if is_automated_actor and req.jurisdiction_id is None and is_closing_action:
        return _decision(
            eligible=False,
            outcome="UNCERTAIN_NEEDS_REVIEW",
            authority="UNVERIFIED_JURISDICTION",
            queue="SAFE_HUMAN_REVIEW_QUEUE",
            rule_code="JURISDICTION_UNVERIFIED",
            reason="Cannot autonomously resolve when grievance jurisdiction is unverified.",
            review_reason="Human reviewer must confirm jurisdiction.",
            requires_human_review=True,
        )

    if is_automated_actor and target_status == "CLOSED":
        return _decision(
            eligible=False,
            outcome="UNCERTAIN_NEEDS_REVIEW",
            authority="AI_PROPOSE_ONLY",
            queue="SAFE_HUMAN_REVIEW_QUEUE",
            rule_code="AI_CLOSE_REQUIRES_CONFIRMATION",
            reason=(
                "Per DEC-024, CLOSED remains a separate citizen-confirmed or authorized human "
                "approval step."
            ),
            review_reason="Queue for explicit citizen confirmation or officer closure action.",
            requires_human_review=True,
        )

    if is_automated_actor and req.confidence is None:
        return _decision(
            eligible=False,
            outcome="UNCERTAIN_NEEDS_REVIEW",
            authority="AI_UNCERTAIN",
            queue="SAFE_HUMAN_REVIEW_QUEUE",
            rule_code="MISSING_CONFIDENCE_REVIEW_REQUIRED",
            reason="Model confidence score was not supplied; uncertain cases require human review.",
            review_reason="Route to human triage queue for manual verification.",
            requires_human_review=True,
        )

    if is_automated_actor and req.confidence is not None:
        if req.confidence < req.confidence_threshold:
            return _decision(
                eligible=False,
                outcome="UNCERTAIN_NEEDS_REVIEW",
                authority="AI_LOW_CONFIDENCE",
                queue="SAFE_HUMAN_REVIEW_QUEUE",
                rule_code="LOW_CONFIDENCE_REVIEW_REQUIRED",
                reason=(
                    f"Model confidence ({req.confidence:.2f}) is below policy threshold "
                    f"({req.confidence_threshold:.2f}); human review is required."
                ),
                review_reason="Verify classification and proposed action manually.",
                requires_human_review=True,
            )

    if is_closing_action and not ev_met:
        return _decision(
            eligible=False,
            outcome="UNCERTAIN_NEEDS_REVIEW",
            authority=effective_authority,
            queue="SAFE_HUMAN_REVIEW_QUEUE",
            rule_code="INSUFFICIENT_EVIDENCE_REVIEW_REQUIRED",
            reason=(
                "Evidence requirements are not satisfied for resolution or closure; "
                "human review is required."
            ),
            review_reason="Attach sufficient completion evidence or perform manual verification.",
            requires_human_review=True,
        )

    # 9. Canonical status transition graph check.
    if target_status is not None:
        allowed_next = ALLOWED_TRANSITIONS.get(current_status, ())
        is_dispute_reopen = (
            req.requested_action == "ACCEPT_REOPEN"
            and current_status == "CLOSED"
            and target_status == "REOPENED"
            and effective_authority in {"officer", "admin"}
        )
        if target_status not in allowed_next and not is_dispute_reopen:
            return _decision(
                eligible=False,
                outcome="DENIED",
                authority=effective_authority,
                queue="SAFE_HUMAN_REVIEW_QUEUE",
                rule_code="INVALID_STATUS_TRANSITION",
                reason=(
                    f"Status transition from '{current_status}' to '{target_status}' is not "
                    "permitted by canonical workflow graph."
                ),
            )

    # 10. Category auto_resolution_allowed check for automated actors.
    if is_closing_action and not auto_res_allowed and is_automated_actor:
        return _decision(
            eligible=False,
            outcome="UNCERTAIN_NEEDS_REVIEW",
            authority="AI_PROPOSE_ONLY",
            queue="SAFE_HUMAN_REVIEW_QUEUE",
            rule_code="AUTO_RESOLUTION_DISALLOWED",
            reason=(
                "Category policy marks auto_resolution_allowed=false; human officer "
                "action is required."
            ),
            review_reason="Route proposed resolution to department officer review queue.",
            requires_human_review=True,
        )

    # 11. Reuse canonical O3 transition policy for final human-role check.
    if target_status is not None and not is_automated_actor:
        allowed, deny_detail = _check_transition_policy(
            current_status=current_status,
            target_status=target_status,
            actor_role=effective_authority,
            auto_resolution_allowed=auto_res_allowed,
            is_sensitive=effective_sensitive,
            identity_hiding=effective_identity_hiding,
            actor_kind=req.actor_kind,
            confidence=req.confidence,
            confidence_threshold=req.confidence_threshold,
            evidence_sufficient=ev_met,
        )
        if not allowed:
            return _decision(
                eligible=False,
                outcome="DENIED",
                authority=effective_authority,
                queue="SENSITIVE_REVIEW_QUEUE"
                if (effective_sensitive or effective_identity_hiding)
                else "SAFE_HUMAN_REVIEW_QUEUE",
                rule_code="TRANSITION_POLICY_BLOCKED",
                reason=deny_detail or "Transition blocked by category policy.",
                review_reason=deny_detail,
                requires_human_review=True,
            )

    # 12. Eligible!
    allowed_label = (
        f"AUTO_RESOLVE_TO_{target_status}"
        if is_automated_actor and target_status == "RESOLVED"
        else (f"TRANSITION_TO_{target_status}" if target_status else req.requested_action)
    )
    target_queue: PolicyQueue = (
        "SENSITIVE_REVIEW_QUEUE"
        if (effective_sensitive or effective_identity_hiding)
        else "DEPARTMENT_QUEUE"
    )
    return _decision(
        eligible=True,
        outcome="ELIGIBLE",
        allowed_action=allowed_label,
        authority=effective_authority,
        queue=target_queue,
        rule_code=(
            "ELIGIBLE_ROUTINE_AUTO_RESOLVE"
            if is_automated_actor and target_status == "RESOLVED"
            else "ELIGIBLE_AUTHORIZED_ACTION"
        ),
        reason=(
            "Eligible routine non-sensitive case meeting category policy, confidence threshold, "
            "and evidence checks."
            if is_automated_actor and target_status == "RESOLVED"
            else "All policy, authority, jurisdiction, and transition invariants satisfied."
        ),
        requires_human_review=False,
    )


def _load_category_policy(
    conn: Connection[Any],
    category_id: str,
    *,
    jurisdiction_id: uuid.UUID | None = None,
    taluka_name: str | None = None,
) -> CategoryPolicySnapshot | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                category_id,
                category_name,
                responsible_department_id,
                sla_days,
                sensitive,
                identity_hiding,
                default_priority,
                auto_resolution_allowed,
                policy_note
            FROM app.category_master
            WHERE category_id = %s
            LIMIT 1
            """,
            (category_id,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    eff_dept_id = row[2] if isinstance(row[2], uuid.UUID) else None
    eff_sla_days = int(row[3] or 1)
    sensitive = bool(row[4])
    identity_hiding = bool(row[5])
    master_auto = bool(row[7])
    eff_auto = master_auto and not sensitive and not identity_hiding
    local_applied = False
    local_require_review = False
    req_fields: tuple[str, ...] = ()
    ev_mode: str | None = None

    if jurisdiction_id is not None or (taluka_name and taluka_name.strip()):
        try:
            conn.execute("SAVEPOINT sp_d3_local_policy")
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT required_fields, evidence_mode
                    FROM app.category_master
                    WHERE category_id = %s
                    LIMIT 1
                    """,
                    (category_id,),
                )
                ext_row = cur.fetchone()
                if ext_row and len(ext_row) >= 2:
                    req_fields = tuple(str(x) for x in (ext_row[0] or []) if str(x).strip())
                    ev_mode = str(ext_row[1]) if ext_row[1] else None
                cur.execute(
                    """
                    SELECT department_id, sla_days, require_review
                    FROM app.policy_local_rules
                    WHERE category_id = %s
                      AND (
                          (%s::uuid IS NOT NULL AND jurisdiction_id = %s::uuid)
                          OR (%s::text IS NOT NULL AND LOWER(taluka_name) = LOWER(%s::text))
                      )
                    ORDER BY (jurisdiction_id IS NOT NULL) DESC
                    LIMIT 1
                    """,
                    (
                        category_id,
                        str(jurisdiction_id) if jurisdiction_id else None,
                        str(jurisdiction_id) if jurisdiction_id else None,
                        taluka_name.strip() if taluka_name else None,
                        taluka_name.strip() if taluka_name else None,
                    ),
                )
                lr_row = cur.fetchone()
                if lr_row and len(lr_row) >= 3:
                    eff_dept_id = lr_row[0] if isinstance(lr_row[0], uuid.UUID) else eff_dept_id
                    eff_sla_days = int(lr_row[1] or eff_sla_days)
                    local_require_review = bool(lr_row[2])
                    # Local require_review=True adds review; False NEVER removes master protections.
                    eff_auto = eff_auto and not local_require_review
                    local_applied = True
            conn.execute("RELEASE SAVEPOINT sp_d3_local_policy")
        except Exception:
            try:
                conn.execute("ROLLBACK TO SAVEPOINT sp_d3_local_policy")
            except Exception:
                pass

    return CategoryPolicySnapshot(
        category_id=str(row[0]),
        category_name=str(row[1]),
        responsible_department_id=eff_dept_id,
        sla_days=eff_sla_days,
        sensitive=sensitive,
        identity_hiding=identity_hiding,
        default_priority=str(row[6] or "MEDIUM"),
        auto_resolution_allowed=eff_auto,
        policy_note=str(row[8]) if len(row) > 8 and row[8] is not None else None,
        is_active=True,
        local_rule_applied=local_applied,
        local_rule_require_review=local_require_review,
        required_fields=req_fields,
        evidence_mode=ev_mode,
    )


def _to_authority_snapshots(
    user_id: uuid.UUID,
    assignments: list[_StaffAssignmentRow],
) -> tuple[StaffAuthoritySnapshot, ...]:
    return tuple(
        StaffAuthoritySnapshot(
            user_id=user_id,
            role=a.role,
            department_id=a.department_id,
            jurisdiction_id=a.jurisdiction_id,
            is_active=True,
            expires_at=a.expires_at,
            availability_status=a.availability_status,
        )
        for a in assignments
    )


def _lookup_action_receipt(
    conn: Connection[Any],
    operation_id: str,
) -> tuple[dict[str, Any] | None, Literal["persisted", "migration_pending"]]:
    try:
        with conn.cursor() as cur:
            cur.execute("SAVEPOINT d3_receipt_lookup")
            cur.execute(
                """
                SELECT response_payload, action_digest
                FROM app.operational_action_receipts
                WHERE operation_id = %s
                LIMIT 1
                """,
                (operation_id,),
            )
            row = cur.fetchone()
            cur.execute("RELEASE SAVEPOINT d3_receipt_lookup")
        if row is None:
            return None, "persisted"
        payload = row[0] if isinstance(row[0], dict) else {}
        return {"payload": payload, "action_digest": row[1]}, "persisted"
    except errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege:
        with conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT d3_receipt_lookup")
        return None, "migration_pending"


def _store_action_receipt(
    conn: Connection[Any],
    *,
    operation_id: str,
    trace_id: str | None,
    action_type: str,
    grievance_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    expected_version: int,
    action_digest: str,
    outcome: DecisionOutcome,
    response_payload: dict[str, Any],
) -> Literal["persisted", "migration_pending"]:
    try:
        with conn.cursor() as cur:
            cur.execute("SAVEPOINT d3_receipt_insert")
            cur.execute(
                """
                INSERT INTO app.operational_action_receipts (
                    operation_id,
                    trace_id,
                    action_type,
                    grievance_id,
                    actor_user_id,
                    expected_version,
                    action_digest,
                    outcome,
                    response_payload
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (operation_id) DO NOTHING
                """,
                (
                    operation_id,
                    trace_id,
                    action_type,
                    grievance_id,
                    actor_user_id,
                    expected_version,
                    action_digest,
                    outcome,
                    json.dumps(response_payload, default=str),
                ),
            )
            cur.execute("RELEASE SAVEPOINT d3_receipt_insert")
        return "persisted"
    except errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege:
        with conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT d3_receipt_insert")
        return "migration_pending"


def _record_policy_decision_log(
    conn: Connection[Any],
    *,
    grievance_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    trace_id: str | None,
    decision: OperationalEligibilityDecision,
) -> None:
    try:
        with conn.cursor() as cur:
            cur.execute("SAVEPOINT d3_policy_dec_log")
            cur.execute(
                """
                INSERT INTO app.operational_policy_decisions (
                    grievance_id,
                    actor_user_id,
                    trace_id,
                    outcome,
                    rule_code,
                    allowed_action,
                    queue_name,
                    policy_version,
                    confidence,
                    reason
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    grievance_id,
                    actor_user_id,
                    trace_id,
                    decision.outcome,
                    decision.rule_code,
                    decision.allowed_action,
                    decision.queue,
                    decision.policy_version,
                    decision.confidence_evaluated,
                    decision.reason[:500],
                ),
            )
            cur.execute("RELEASE SAVEPOINT d3_policy_dec_log")
    except errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege:
        with conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT d3_policy_dec_log")


def evaluate_eligibility_for_grievance(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    payload: EligibilityEvaluationApiRequest,
    settings: Settings,
) -> OperationalEligibilityDecision:
    """Evaluate B3 operational eligibility against live DB grievance & category_master."""
    where_clause, lookup_val = _lookup_where(ref_or_id)
    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        assignments = _fetch_actor_assignments(conn, actor.user_id)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT
                    g.id,
                    g.tracking_ref,
                    g.category_id,
                    g.department_id,
                    g.jurisdiction_id,
                    g.status,
                    g.is_sensitive,
                    g.identity_hiding,
                    g.assigned_officer_id
                FROM app.grievances g
                WHERE {where_clause}
                """,
                (lookup_val,),
            )
            row = cur.fetchone()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found or outside your operational scope.",
            )
        case_dept = row[3] if isinstance(row[3], uuid.UUID) else None
        case_jur = row[4] if isinstance(row[4], uuid.UUID) else None
        cat_policy = _load_category_policy(conn, str(row[2]), jurisdiction_id=case_jur)
        effective_actor_kind: PolicyActorKind = payload.actor_kind or (
            _select_role_for_case(assignments, department_id=case_dept, jurisdiction_id=case_jur)  # type: ignore[assignment]
        )
        decision = evaluate_operational_eligibility(
            OperationalEligibilityRequest(
                grievance_id=row[0],
                tracking_ref=str(row[1]),
                category_policy=cat_policy,
                department_id=case_dept,
                jurisdiction_id=case_jur,
                current_status=str(row[5]),
                requested_action=payload.requested_action,
                target_status=payload.target_status,
                actor_user_id=actor.user_id,
                actor_kind=effective_actor_kind,
                actor_assignments=_to_authority_snapshots(actor.user_id, assignments),
                confidence=payload.confidence,
                confidence_threshold=payload.confidence_threshold,
                evidence_sufficient=payload.evidence_sufficient,
                is_sensitive_override=bool(row[6]),
                identity_hiding_override=bool(row[7]),
                in_scope=payload.in_scope,
                assigned_officer_id=row[8]
                if len(row) > 8 and isinstance(row[8], uuid.UUID)
                else None,
            )
        )
        _record_policy_decision_log(
            conn,
            grievance_id=row[0],
            actor_user_id=actor.user_id,
            trace_id=None,
            decision=decision,
        )
        return decision


def _verify_approval_for_action(
    conn: Connection[Any],
    *,
    approval_id: uuid.UUID,
    expected_digest: str,
    grievance_id: uuid.UUID,
    now: datetime,
) -> tuple[bool, str | None]:
    """Validate an independent human staff approval record for B4 gated execution."""
    try:
        with conn.cursor() as cur:
            cur.execute("SAVEPOINT d3_verify_approval")
            cur.execute(
                """
                SELECT
                    status,
                    action_digest,
                    decided_by_user_id,
                    expires_at,
                    target_grievance_id
                FROM app.ai_action_approvals
                WHERE id = %s
                LIMIT 1
                """,
                (approval_id,),
            )
            row = cur.fetchone()
            cur.execute("RELEASE SAVEPOINT d3_verify_approval")
    except errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege:
        with conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT d3_verify_approval")
        return False, "APPROVAL_STORE_UNAVAILABLE"

    if row is None:
        return False, "APPROVAL_NOT_FOUND"
    approval_status = str(row[0] or "").upper()
    stored_digest = str(row[1] or "")
    expires_at = row[3]
    target_gid = row[4] if len(row) > 4 else None
    if approval_status != "APPROVED":
        return False, f"APPROVAL_STATUS_{approval_status or 'INVALID'}"
    if expires_at is not None and is_assignment_expired(expires_at, now):
        return False, "APPROVAL_EXPIRED"
    if stored_digest and stored_digest != expected_digest:
        return False, "APPROVAL_DIGEST_MISMATCH"
    if target_gid is not None and target_gid != grievance_id:
        return False, "APPROVAL_TARGET_MISMATCH"
    return True, None


def execute_proposed_operational_action(
    actor: AuthenticatedCitizen,
    ref_or_id: str,
    payload: ProposedOperationalActionRequest,
    settings: Settings,
) -> ProposedOperationalActionResult:
    """Execute a B4 proposed operational action safely through D3 policy + O3 transitions.

    Guarantees:
    - Idempotent replay by `operation_id` returns the original result without duplicate writes.
    - Expected version check rejects stale proposals with HTTP 409.
    - Action digest validation rejects tampered payloads with HTTP 409.
    - Sensitive, identity-hiding, uncertain, or disallowed auto-close requests are never executed
      autonomously.
    - Every status mutation flows strictly through `apply_status_transition_in_tx`.
    """
    where_clause, lookup_val = _lookup_where(ref_or_id)
    now = datetime.now(UTC)

    with open_rls_transaction(actor.user_id, settings=settings) as conn:
        # 1. Authenticate active, unexpired staff authority BEFORE any receipt replay.
        assignments = _fetch_actor_assignments(conn, actor.user_id)

        # 2. Check durable operation receipt for idempotent replay (scoped to target grievance).
        existing_receipt, receipt_mode = _lookup_action_receipt(conn, payload.operation_id)
        if existing_receipt is not None:
            stored_payload = dict(existing_receipt["payload"])
            stored_digest = existing_receipt.get("action_digest")
            cleaned_ref = ref_or_id.strip().lower()
            stored_gid = str(stored_payload.get("grievance_id") or "").lower()
            stored_tref = str(stored_payload.get("tracking_ref") or "").lower()
            if cleaned_ref and cleaned_ref not in {stored_gid, stored_tref}:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Operation ID already recorded for a different grievance.",
                )
            if payload.action_digest and stored_digest and payload.action_digest != stored_digest:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Operation ID already recorded with a different action digest.",
                )
            stored_payload["replayed"] = True
            stored_payload["receipt_storage_mode"] = receipt_mode
            return ProposedOperationalActionResult.model_validate(stored_payload)

        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT
                    g.id,
                    g.tracking_ref,
                    g.category_id,
                    g.department_id,
                    g.jurisdiction_id,
                    g.status,
                    g.version,
                    g.is_sensitive,
                    g.identity_hiding,
                    g.assigned_officer_id
                FROM app.grievances g
                WHERE {where_clause}
                FOR UPDATE
                """,
                (lookup_val,),
            )
            row = cur.fetchone()

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Grievance not found or outside your operational scope.",
            )

        grievance_id = row[0]
        tracking_ref = str(row[1])
        category_id = str(row[2])
        case_dept = row[3] if isinstance(row[3], uuid.UUID) else None
        case_jur = row[4] if isinstance(row[4], uuid.UUID) else None
        from_status = str(row[5])
        current_version = int(row[6])
        is_sensitive = bool(row[7])
        identity_hiding = bool(row[8]) if len(row) > 8 else False
        assigned_officer_id = row[9] if len(row) > 9 and isinstance(row[9], uuid.UUID) else None

        # 2. Reject stale versions before any mutation or decision.
        if payload.expected_version != current_version:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Version conflict: expected {payload.expected_version}, "
                    f"current is {current_version}."
                ),
            )

        # 3. Compute and verify tamper-evident action digest.
        computed_digest = compute_operational_action_digest(
            grievance_id=grievance_id,
            action=payload.action,
            target_status=str(payload.target_status),
            expected_version=payload.expected_version,
            reason_code=payload.reason_code,
            safe_note=payload.safe_note,
        )
        if payload.action_digest and payload.action_digest != computed_digest:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Action digest mismatch: proposed payload does not match signed digest.",
            )

        cat_policy = _load_category_policy(conn, category_id, jurisdiction_id=case_jur)
        decision = evaluate_operational_eligibility(
            OperationalEligibilityRequest(
                grievance_id=grievance_id,
                tracking_ref=tracking_ref,
                category_policy=cat_policy,
                department_id=case_dept,
                jurisdiction_id=case_jur,
                current_status=from_status,
                requested_action=payload.action,
                target_status=str(payload.target_status),
                actor_user_id=actor.user_id,
                actor_kind=payload.actor_kind,
                actor_assignments=_to_authority_snapshots(actor.user_id, assignments),
                confidence=payload.confidence,
                confidence_threshold=payload.confidence_threshold,
                evidence_sufficient=payload.evidence_sufficient,
                is_sensitive_override=is_sensitive,
                identity_hiding_override=identity_hiding,
                in_scope=payload.in_scope,
                assigned_officer_id=assigned_officer_id,
                now=now,
            )
        )
        _record_policy_decision_log(
            conn,
            grievance_id=grievance_id,
            actor_user_id=actor.user_id,
            trace_id=payload.trace_id,
            decision=decision,
        )

        # 4. If blocked outright (AUTO_REJECT, sensitive/identity-hiding AI close, etc.),
        # persist safe receipt + audit without mutating grievance status.
        if not decision.eligible:
            # Allow explicitly approved non-sensitive, non-identity-hiding non-reject actions
            # ONLY when a valid, unexpired, digest-matched human approval exists.
            can_use_approval = (
                payload.approval_id is not None
                and decision.rule_code
                in {
                    "AUTO_RESOLUTION_DISALLOWED",
                    "AI_CLOSE_REQUIRES_CONFIRMATION",
                    "LOW_CONFIDENCE_REVIEW_REQUIRED",
                    "MISSING_CONFIDENCE_REVIEW_REQUIRED",
                }
                and not decision.sensitive_protected
                and not decision.identity_hiding_protected
                and str(payload.target_status) != "REJECTED"
            )
            approval_ok = False
            approval_err: str | None = None
            if can_use_approval and payload.approval_id is not None:
                approval_ok, approval_err = _verify_approval_for_action(
                    conn,
                    approval_id=payload.approval_id,
                    expected_digest=computed_digest,
                    grievance_id=grievance_id,
                    now=now,
                )

            if not approval_ok:
                denied_rule = approval_err or decision.rule_code
                denied_reason = (
                    f"{decision.reason} (Approval verification failed: {approval_err})."
                    if approval_err
                    else decision.reason
                )
                blocked_result = ProposedOperationalActionResult(
                    operation_id=payload.operation_id,
                    trace_id=payload.trace_id,
                    executed=False,
                    replayed=False,
                    outcome=decision.outcome,
                    rule_code=denied_rule,
                    reason=denied_reason,
                    grievance_id=grievance_id,
                    tracking_ref=tracking_ref,
                    from_status=from_status,
                    to_status=None,
                    version=current_version,
                    approval_id=payload.approval_id,
                    action_digest=computed_digest,
                    queue=decision.queue,
                    sla_due_at_preserved=True,
                    receipt_storage_mode=receipt_mode,
                )
                receipt_mode = _store_action_receipt(
                    conn,
                    operation_id=payload.operation_id,
                    trace_id=payload.trace_id,
                    action_type=payload.action,
                    grievance_id=grievance_id,
                    actor_user_id=actor.user_id,
                    expected_version=payload.expected_version,
                    action_digest=computed_digest,
                    outcome=blocked_result.outcome,
                    response_payload=blocked_result.model_dump(mode="json"),
                )
                blocked_result.receipt_storage_mode = receipt_mode
                record_audit_event(
                    conn,
                    AuditEventInput(
                        grievance_id=grievance_id,
                        actor_user_id=actor.user_id,
                        actor_kind=(
                            "agent"
                            if payload.actor_kind == "agent"
                            else staff_actor_kind(payload.actor_kind)
                        ),
                        action="operations.proposed_action_blocked",
                        target_table="app.grievances",
                        target_id=str(grievance_id),
                        policy_version=POLICY_VERSION,
                        outcome="DENIED",
                        safe_metadata={
                            "operation_id": payload.operation_id,
                            "trace_id": payload.trace_id,
                            "rule_code": denied_rule,
                            "queue": decision.queue,
                            "action_digest": computed_digest,
                        },
                    ),
                    allow_unprovisioned_fallback=True,
                )
                return blocked_result

        # 5. Execute through the single canonical O3 status transition gateway.
        transition_res = apply_status_transition_in_tx(
            conn,
            grievance_lookup_sql="g.id = %s",
            grievance_lookup_val=grievance_id,
            actor_user_id=actor.user_id,
            actor_role="officer" if payload.approval_id else None,
            actor_kind=(
                "agent" if payload.actor_kind == "agent" and not payload.approval_id else None
            ),
            actor_assignments=None if payload.approval_id else assignments,
            confidence=payload.confidence,
            confidence_threshold=payload.confidence_threshold,
            evidence_sufficient=payload.evidence_sufficient,
            payload=TransitionRequest(
                to_status=payload.target_status,  # type: ignore[arg-type]
                reason_code=payload.reason_code or decision.rule_code,
                safe_note=payload.safe_note or decision.reason[:500],
                expected_version=payload.expected_version,
                resolution_attempt_id=payload.resolution_attempt_id,
                staged_evidence_ids=payload.staged_evidence_ids,
            ),
        )

        success_result = ProposedOperationalActionResult(
            operation_id=payload.operation_id,
            trace_id=payload.trace_id,
            executed=True,
            replayed=False,
            outcome="ELIGIBLE",
            rule_code=(
                "EXECUTED_WITH_HUMAN_APPROVAL"
                if payload.approval_id and not decision.eligible
                else decision.rule_code
            ),
            reason=decision.reason,
            grievance_id=transition_res.grievance_id,
            tracking_ref=transition_res.tracking_ref,
            from_status=transition_res.from_status,
            to_status=transition_res.to_status,
            version=transition_res.version,
            status_history_id=transition_res.status_history_id,
            approval_id=payload.approval_id,
            action_digest=computed_digest,
            queue=decision.queue,
            sla_due_at_preserved=True,
            receipt_storage_mode=receipt_mode,
        )
        receipt_mode = _store_action_receipt(
            conn,
            operation_id=payload.operation_id,
            trace_id=payload.trace_id,
            action_type=payload.action,
            grievance_id=grievance_id,
            actor_user_id=actor.user_id,
            expected_version=payload.expected_version,
            action_digest=computed_digest,
            outcome="ELIGIBLE",
            response_payload=success_result.model_dump(mode="json"),
        )
        success_result.receipt_storage_mode = receipt_mode
        return success_result
