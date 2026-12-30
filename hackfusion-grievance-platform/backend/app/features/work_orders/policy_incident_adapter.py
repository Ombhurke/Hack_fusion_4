"""Canonical A+B adapter connecting Dev A policy/incident authority to Dev B execution.

Dev A (`app.features.versioned_policy`, `app.features.v4_incidents.grouping_a3`) is the
sole authoritative source for versioned policy decisions and incident link classifications.
Dev B (`app.features.work_orders`, `app.features.contractor_automation`, `app.features.whatsapp`,
`app.features.v4_workspace`) owns physical work orders, dispatch fences, communication
receipts, clocks, frozen verification rosters, and 3-role escalation.

Rules enforced here:
- Zero duplicate policy engine or incident matcher.
- Explicit lossless enum adaptation (NEVER assume silent enum equivalence).
- Dev A policy `decision_status == "RESOLVED"` means policy evaluation succeeded —
  it NEVER means the grievance is resolved or closed.
- Server-controlled lab mode across enqueue and worker boundaries using actual
  `mock_webhook_id` from Dev A's policy snapshot / department directory.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from psycopg import errors

from app.core.config import Settings
from app.features.v4_incidents.grouping_a3 import (
    decide_incident_join_action,
    evaluate_policy_change_on_group,
)
from app.features.v4_workspace.lifecycle_clocks_and_roster import (
    CaseClockSnapshot,
    CitizenCycleResponse,
    EscalationEvent,
    FrozenVerificationRoster,
    ProofGateInput,
    ProofGateResult,
    RosterEvaluationResult,
    SanitizedEventEnvelope,
    build_sanitized_event_envelope,
    evaluate_clock_alerts,
    evaluate_incident_verification_cycle,
    evaluate_proof_gate,
)
from app.features.versioned_policy.contracts import (
    EffectivePolicyDecision as DevAPolicyDecision,
)
from app.features.versioned_policy.contracts import (
    IncidentLinkDecision as DevAIncidentLinkDecision,
)
from app.features.versioned_policy.contracts import (
    IncidentSnapshot as DevAIncidentSnapshot,
)
from app.features.versioned_policy.contracts import (
    PolicyDecisionStatus,
    PolicySnapshotDescriptor,
)
from app.features.versioned_policy.registry import load_active_db_policy_pointer
from app.features.work_orders.incident_execution import (
    EligibleFanoutMember,
    ExistingInterventionRef,
    GroupFanoutEntry,
    PolicyReevaluationInput,
    PolicyReevaluationResult,
    SharedInterventionPlan,
    bind_or_reuse_shared_intervention,
    plan_safe_group_fanout,
    reevaluate_open_case_for_policy,
)
from app.features.work_orders.unified_binding import (
    EffectivePolicyDecision as DevBPolicyDecision,
)
from app.features.work_orders.unified_binding import (
    IncidentMatchDecision as DevBIncidentMatchDecision,
)
from app.features.work_orders.unified_binding import (
    IncidentSnapshot as DevBIncidentSnapshot,
)

# Explicit, lossless mapping from Dev A authoritative incident decisions to Dev B runtime enums.
_INCIDENT_DECISION_MAP: dict[DevAIncidentLinkDecision, DevBIncidentMatchDecision] = {
    "CONFIRMED_SHARED": "CONFIRMED_SHARED_DEFECT",
    "REVIEW_AMBIGUOUS": "AMBIGUOUS_REVIEW",
    "DEPENDENCY": "DEPENDENCY_LINK",
    "SEPARATE": "SEPARATE",
}

# Explicit mapping from Dev A policy evaluation outcome to Dev B authorization outcome.
# CRITICAL: Dev A "RESOLVED" == policy evaluation succeeded, NOT grievance closure!
_POLICY_OUTCOME_MAP: dict[
    PolicyDecisionStatus,
    Literal["AUTHORIZED", "NEEDS_CLARIFICATION", "OUT_OF_SCOPE_REFERRAL", "DENIED"],
] = {
    "RESOLVED": "AUTHORIZED",
    "NEEDS_CLARIFICATION": "NEEDS_CLARIFICATION",
    "OUT_OF_SCOPE": "OUT_OF_SCOPE_REFERRAL",
    "INVALID_CATEGORY": "DENIED",
}


def adapt_dev_a_incident_decision(
    decision: DevAIncidentLinkDecision | str,
) -> DevBIncidentMatchDecision:
    """Explicitly adapt Dev A's authoritative incident link decision to Dev B's enum."""
    mapped = _INCIDENT_DECISION_MAP.get(decision)  # type: ignore[arg-type]
    if mapped is None:
        raise ValueError(
            f"Unsupported Dev A incident decision {decision!r}; refusing implicit fallback."
        )
    return mapped


def adapt_dev_a_incident_snapshot(
    snapshot: DevAIncidentSnapshot,
    *,
    incident_version: int = 1,
    active_work_order_id: uuid.UUID | None = None,
    root_case_ref: str | None = None,
) -> DevBIncidentSnapshot:
    """Convert Dev A's frozen `IncidentSnapshot` to Dev B's operational snapshot explicitly."""
    root_ref = (
        root_case_ref
        or (snapshot.member_case_refs[0] if snapshot.member_case_refs else snapshot.incident_id)
    )
    return DevBIncidentSnapshot(
        incident_id=snapshot.incident_id,
        incident_version=max(1, int(incident_version)),
        root_case_ref=root_ref,
        department_code=snapshot.department_id,
        category_id=snapshot.category_id,
        match_decision=adapt_dev_a_incident_decision(snapshot.decision),
        member_case_refs=snapshot.member_case_refs,
        active_work_order_id=active_work_order_id,
        policy_version=snapshot.policy_version,
        sensitive_redacted=snapshot.is_sensitive_redacted,
    )


def adapt_dev_a_policy_decision(
    decision: DevAPolicyDecision,
    *,
    department_uuid: uuid.UUID,
) -> DevBPolicyDecision:
    """Adapt Dev A's authoritative `EffectivePolicyDecision` to Dev B's execution contract.

    Never treats Dev A's `decision_status="RESOLVED"` as grievance closure.
    Forces human review for sensitive, identity-hiding, or local `require_review=True` rules.
    """
    outcome = _POLICY_OUTCOME_MAP.get(decision.decision_status)
    if outcome is None:
        raise ValueError(
            f"Unsupported Dev A policy decision_status {decision.decision_status!r}."
        )
    protected = (
        decision.sensitive
        or decision.identity_hiding
        or decision.local_rule_require_review
    )
    auto_ok = bool(decision.auto_resolution_allowed) and not protected
    req_review = protected or decision.requires_human_review or not auto_ok
    evidence_mode = decision.evidence_mode or ("officer_note" if protected else "before_after")
    return DevBPolicyDecision(
        policy_snapshot_id=decision.snapshot_id,
        policy_version=decision.policy_version,
        category_id=decision.category_id,
        department_id=department_uuid,
        department_code=decision.responsible_department_id or "",
        taluka_code=decision.taluka_name or "",
        effective_sla_days=int(decision.sla_days or 0),
        evidence_mode=evidence_mode,
        is_sensitive=decision.sensitive,
        identity_hiding=decision.identity_hiding,
        auto_resolution_allowed=auto_ok,
        requires_human_review=req_review,
        outcome=outcome,
        mock_webhook_id=decision.mock_webhook_id,
        reason_code=",".join(decision.reason_codes),
    )


def resolve_server_lab_mock_mode(settings: Settings) -> bool:
    """Single server-controlled strict lab-mode gate shared across all channels.

    HackFusion strict lab mode ALWAYS blocks real external delivery across Email,
    WhatsApp, and Voice, regardless of contradictory send-enabled flags.
    """
    return bool(settings.hackfusion_strict_profile)


def load_active_policy_pointer_safely(
    conn: Any,
) -> tuple[PolicySnapshotDescriptor | None, str | None]:
    """Read fresh active policy pointer from `app.policy_snapshots` without aborting caller tx.

    Returns `(descriptor, error_code)`:
    - `(descriptor, None)` when an active snapshot row is found.
    - `(None, "ACTIVE_POLICY_SNAPSHOT_MISSING")` when table exists but no row is active.
    - `(None, "POLICY_SNAPSHOT_TABLE_UNAVAILABLE")` if table/column/privilege is missing.
    """
    use_savepoint = hasattr(conn, "pgconn")
    try:
        if use_savepoint:
            conn.execute("SAVEPOINT ab_active_policy_ptr")
        ptr = load_active_db_policy_pointer(conn)
        if use_savepoint:
            conn.execute("RELEASE SAVEPOINT ab_active_policy_ptr")
    except (errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege):
        if use_savepoint:
            conn.execute("ROLLBACK TO SAVEPOINT ab_active_policy_ptr")
        return None, "POLICY_SNAPSHOT_TABLE_UNAVAILABLE"

    if ptr is None:
        return None, "ACTIVE_POLICY_SNAPSHOT_MISSING"
    return ptr, None


def verify_policy_version_against_active_pointer(
    conn: Any,
    *,
    expected_policy_version: str | None,
) -> tuple[str | None, str | None]:
    """Compare a supplied/queued policy version against the FRESH DB active snapshot pointer.

    NEVER compares a caller-supplied version string against itself.
    Returns `(authoritative_version, error_code)`.
    """
    clean_expected = (expected_policy_version or "").strip()
    if clean_expected.lower() == "unresolved":
        return None, "MISSING_POLICY_VERSION"

    ptr, err = load_active_policy_pointer_safely(conn)
    if err is not None or ptr is None:
        return None, err or "ACTIVE_POLICY_SNAPSHOT_MISSING"

    live_ver = ptr.version_tag.strip()
    if clean_expected and clean_expected.upper() != live_ver.upper():
        return None, "STALE_POLICY_VERSION"
    return live_ver, None


@dataclass(frozen=True)
class UnifiedIncidentBindingResult:
    a3_join_action: str
    intervention_plan: SharedInterventionPlan
    fanout_entries: tuple[GroupFanoutEntry, ...]
    envelope: SanitizedEventEnvelope


def plan_incident_execution_from_dev_a(
    *,
    grievance_id: uuid.UUID,
    case_ref: str,
    case_version: int,
    workflow_epoch: int,
    department_uuid: uuid.UUID,
    dev_a_policy: DevAPolicyDecision,
    dev_a_incident: DevAIncidentSnapshot | None,
    existing_root_order: ExistingInterventionRef | None,
    incident_state: str,
    incident_event_id: str,
    sanitized_status_text: str,
    members: list[EligibleFanoutMember],
    already_sent_keys: set[str] | None = None,
    has_contradictory_evidence: bool = False,
    correlation_id: str = "",
) -> UnifiedIncidentBindingResult:
    """Connect Dev A policy + A3 incident snapshot into Dev B order, fanout & event envelope."""
    b_policy = adapt_dev_a_policy_decision(dev_a_policy, department_uuid=department_uuid)
    b_inc = (
        adapt_dev_a_incident_snapshot(
            dev_a_incident,
            active_work_order_id=(
                existing_root_order.work_order_id if existing_root_order else None
            ),
        )
        if dev_a_incident is not None
        else None
    )
    a3_action = (
        decide_incident_join_action(
            incident_state=incident_state,
            match_decision=dev_a_incident.decision,
            same_policy_version=(
                existing_root_order is None
                or existing_root_order.policy_version.upper() == b_policy.policy_version.upper()
            ),
            has_contradictory_evidence=has_contradictory_evidence,
        )
        if dev_a_incident is not None
        else "KEEP_SEPARATE"
    )
    plan = bind_or_reuse_shared_intervention(
        grievance_id=grievance_id,
        case_department_code=b_policy.department_code,
        case_category_id=b_policy.category_id,
        policy=b_policy,
        incident=b_inc,
        existing_root_order=existing_root_order,
        has_new_contradictory_evidence=has_contradictory_evidence,
    )
    fanout = (
        plan_safe_group_fanout(
            incident=b_inc,
            incident_event_id=incident_event_id,
            sanitized_status_text=sanitized_status_text,
            members=members,
            already_sent_keys=already_sent_keys,
        )
        if b_inc is not None and b_inc.match_decision == "CONFIRMED_SHARED_DEFECT"
        else []
    )
    env = build_sanitized_event_envelope(
        event_id=f"evt_{incident_event_id}_{case_ref}",
        event_type="IncidentInterventionPlanned",
        aggregate_id=b_inc.incident_id if b_inc else str(grievance_id),
        case_ref=case_ref,
        incident_id=b_inc.incident_id if b_inc else None,
        case_version=case_version,
        workflow_epoch=workflow_epoch,
        policy_version=b_policy.policy_version,
        department_id=b_policy.department_code,
        correlation_id=correlation_id or f"corr_{incident_event_id}",
        idempotency_key=f"inc_plan:{incident_event_id}:{case_ref}:{b_policy.policy_version}",
        source="work_orders.policy_incident_adapter",
        actor_scope="system",
        sanitized_outcome=plan.action,
        reason_code=plan.reason_code,
    )
    return UnifiedIncidentBindingResult(
        a3_join_action=a3_action,
        intervention_plan=plan,
        fanout_entries=tuple(fanout),
        envelope=env,
    )


def evaluate_policy_activation_impact(
    *,
    cases: list[PolicyReevaluationInput],
    new_dev_a_policy: DevAPolicyDecision,
    department_uuid: uuid.UUID,
    expected_policy_version: str,
    member_departments_before: dict[str, str],
    member_departments_after: dict[str, str],
) -> tuple[list[PolicyReevaluationResult], dict[str, list[str]]]:
    """Combine Dev A's group split audit with Dev B's safe open-case policy re-evaluation."""
    b_policy = adapt_dev_a_policy_decision(new_dev_a_policy, department_uuid=department_uuid)
    split_audit = evaluate_policy_change_on_group(
        member_departments_before=member_departments_before,
        member_departments_after=member_departments_after,
    )
    results = [
        reevaluate_open_case_for_policy(
            c,
            b_policy,
            expected_policy_version=expected_policy_version,
        )
        for c in cases
    ]
    return results, split_audit


def evaluate_lifecycle_feedback_and_proof(
    *,
    dev_a_policy: DevAPolicyDecision,
    department_uuid: uuid.UUID,
    clock: CaseClockSnapshot,
    roster: FrozenVerificationRoster,
    responses: list[CitizenCycleResponse],
    transport_accepted: bool,
    claimed_completion: bool,
    file_valid: bool,
    evidence_relevant: bool,
    evidence_adequate: bool,
    independently_verified: bool,
    evidence_is_stale_or_edited: bool,
    is_physical_repair: bool,
    new_material_report_joined: bool = False,
    now: datetime | None = None,
    existing_alert_keys: set[str] | None = None,
) -> tuple[list[EscalationEvent], RosterEvaluationResult, ProofGateResult]:
    """Evaluate separated clocks, frozen roster, and strict proof gate under Dev A policy."""
    b_policy = adapt_dev_a_policy_decision(dev_a_policy, department_uuid=department_uuid)
    alerts = evaluate_clock_alerts(clock, now=now, existing_keys=existing_alert_keys)
    roster_eval = evaluate_incident_verification_cycle(
        roster,
        responses,
        new_material_report_joined=new_material_report_joined,
    )
    proof = evaluate_proof_gate(
        ProofGateInput(
            transport_accepted=transport_accepted,
            claimed_completion=claimed_completion,
            file_valid=file_valid,
            evidence_relevant=evidence_relevant,
            evidence_adequate=evidence_adequate,
            independently_verified=independently_verified,
            evidence_is_stale_or_edited=evidence_is_stale_or_edited,
            is_sensitive_or_identity_hiding=(b_policy.is_sensitive or b_policy.identity_hiding),
            is_physical_repair=is_physical_repair,
            policy_auto_resolution_allowed=b_policy.auto_resolution_allowed,
            citizen_recommendation=roster_eval.recommendation,
        )
    )
    return alerts, roster_eval, proof
