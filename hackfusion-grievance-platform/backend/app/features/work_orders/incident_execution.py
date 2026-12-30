"""Checkpoint 4B: Shared incident execution, safe group fanout, and policy re-evaluation.

Consumes Dev A's typed `IncidentSnapshot` and `EffectivePolicyDecision` interfaces via injection.
Zero competing CSV loader, zero competing incident matcher, zero direct provider calls.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from app.features.work_orders.unified_binding import (
    EffectivePolicyDecision,
    IncidentSnapshot,
    resolve_intervention_scope_key,
)


@dataclass(frozen=True)
class ExistingInterventionRef:
    work_order_id: uuid.UUID
    status: Literal["UNDER_REVIEW", "ACTIVE_REPAIR", "VERIFICATION", "CLOSED"]
    department_code: str
    category_id: str
    policy_version: str
    order_version: int
    approval_valid: bool = True


@dataclass(frozen=True)
class SharedInterventionPlan:
    scope_key: str
    action: Literal[
        "CREATE_NEW_ORDER",
        "JOIN_EXISTING_ORDER",
        "REFRESH_AND_INVALIDATE_APPROVAL",
        "CREATE_RECURRENCE_ORDER",
        "SEPARATE_ORDER_REQUIRED",
    ]
    reuse_work_order_id: uuid.UUID | None
    invalidate_prior_approval: bool
    duplicate_dispatch_prevented: bool
    reason_code: str


def bind_or_reuse_shared_intervention(
    *,
    grievance_id: uuid.UUID,
    case_department_code: str,
    case_category_id: str,
    policy: EffectivePolicyDecision,
    incident: IncidentSnapshot | None,
    existing_root_order: ExistingInterventionRef | None,
    has_new_contradictory_evidence: bool = False,
) -> SharedInterventionPlan:
    """Decide canonical single-active-order binding for an incoming or updated case."""
    scope_key = resolve_intervention_scope_key(grievance_id=grievance_id, incident=incident)
    if incident is None or incident.match_decision != "CONFIRMED_SHARED_DEFECT":
        return SharedInterventionPlan(
            scope_key=scope_key,
            action="SEPARATE_ORDER_REQUIRED",
            reuse_work_order_id=None,
            invalidate_prior_approval=False,
            duplicate_dispatch_prevented=False,
            reason_code="NOT_CONFIRMED_SHARED_DEFECT",
        )

    if existing_root_order is None:
        return SharedInterventionPlan(
            scope_key=scope_key,
            action="CREATE_NEW_ORDER",
            reuse_work_order_id=None,
            invalidate_prior_approval=False,
            duplicate_dispatch_prevented=False,
            reason_code="FIRST_ORDER_FOR_INCIDENT",
        )

    # Late report after closure is a recurrence — NEVER inherit resolved state!
    if existing_root_order.status == "CLOSED":
        return SharedInterventionPlan(
            scope_key=scope_key,
            action="CREATE_RECURRENCE_ORDER",
            reuse_work_order_id=None,
            invalidate_prior_approval=False,
            duplicate_dispatch_prevented=False,
            reason_code="RECURRENCE_AFTER_CLOSURE",
        )

    compatible = (
        existing_root_order.department_code == case_department_code
        and existing_root_order.category_id == case_category_id
        and existing_root_order.policy_version == policy.policy_version
    )
    if existing_root_order.status == "UNDER_REVIEW":
        return SharedInterventionPlan(
            scope_key=scope_key,
            action="REFRESH_AND_INVALIDATE_APPROVAL",
            reuse_work_order_id=existing_root_order.work_order_id,
            invalidate_prior_approval=True,
            duplicate_dispatch_prevented=True,
            reason_code="NEW_MEMBER_DURING_REVIEW_REASSESS",
        )

    if compatible and not has_new_contradictory_evidence:
        return SharedInterventionPlan(
            scope_key=scope_key,
            action="JOIN_EXISTING_ORDER",
            reuse_work_order_id=existing_root_order.work_order_id,
            invalidate_prior_approval=False,
            duplicate_dispatch_prevented=True,
            reason_code="JOINED_COMPATIBLE_ACTIVE_INTERVENTION",
        )

    return SharedInterventionPlan(
        scope_key=scope_key,
        action="REFRESH_AND_INVALIDATE_APPROVAL",
        reuse_work_order_id=existing_root_order.work_order_id,
        invalidate_prior_approval=True,
        duplicate_dispatch_prevented=True,
        reason_code="CONTRADICTORY_OR_POLICY_CHANGED_REASSESS",
    )


@dataclass(frozen=True)
class EligibleFanoutMember:
    case_ref: str
    recipient_user_id: uuid.UUID
    channel: Literal["in_app", "email", "whatsapp"]
    consent_active: bool
    case_is_open: bool
    is_late_joiner: bool = False


@dataclass(frozen=True)
class GroupFanoutEntry:
    idempotency_key: str
    incident_id: str
    incident_event_id: str
    case_ref: str
    recipient_user_id: uuid.UUID
    channel: Literal["in_app", "email", "whatsapp"]
    safe_message: str
    delivery_mode: Literal["event_update", "current_state_snapshot"]


def plan_safe_group_fanout(
    *,
    incident: IncidentSnapshot,
    incident_event_id: str,
    sanitized_status_text: str,
    members: list[EligibleFanoutMember],
    already_sent_keys: set[str] | None = None,
) -> list[GroupFanoutEntry]:
    """Produce deduplicated, privacy-safe group notification entries.

    Enforces:
    - Idempotency per `(incident_event_id, case_ref, recipient_user_id, channel)`.
    - ZERO reporter identities, private descriptions, or other-citizen evidence.
    - Respects per-member case open status & explicit channel consent.
    - Late joiners receive one current-state snapshot, not replay spam.
    """
    seen = set(already_sent_keys or ())
    out: list[GroupFanoutEntry] = []
    safe_body = " ".join(sanitized_status_text.split()).strip()[:280]
    for m in members:
        if not m.case_is_open:
            continue
        if m.channel in {"whatsapp"} and not m.consent_active:
            continue
        mode: Literal["event_update", "current_state_snapshot"] = (
            "current_state_snapshot" if m.is_late_joiner else "event_update"
        )
        idem = (
            f"inc_fanout:{incident.incident_id}:"
            f"{'snapshot' if m.is_late_joiner else incident_event_id}:"
            f"{m.case_ref}:{m.recipient_user_id}:{m.channel}"
        )
        if idem in seen:
            continue
        seen.add(idem)
        msg = (
            f"Update for {m.case_ref}: {safe_body}"
            if mode == "event_update"
            else f"Current progress for {m.case_ref}: {safe_body}"
        )
        out.append(
            GroupFanoutEntry(
                idempotency_key=idem,
                incident_id=incident.incident_id,
                incident_event_id=incident_event_id,
                case_ref=m.case_ref,
                recipient_user_id=m.recipient_user_id,
                channel=m.channel,
                safe_message=msg,
                delivery_mode=mode,
            )
        )
    return out


@dataclass(frozen=True)
class PolicyReevaluationInput:
    case_ref: str
    case_status: str
    case_version: int
    current_policy_version: str
    original_submitted_at: datetime
    prior_sla_due_at: datetime | None
    is_physical_repair: bool
    unsent_proposal_ids: tuple[str, ...] = ()
    in_flight_or_sent_receipt_ids: tuple[str, ...] = ()
    lawful_reopen: bool = False


@dataclass(frozen=True)
class PolicyReevaluationResult:
    applied: bool
    reason_code: str
    new_policy_version: str
    recomputed_sla_due_at: datetime | None
    preserved_prior_sla_due_at: datetime | None
    effective_evidence_mode: str
    auto_resolution_allowed: bool
    requires_human_review: bool
    cancelled_unsent_ids: tuple[str, ...] = field(default_factory=tuple)
    preserved_receipt_ids: tuple[str, ...] = field(default_factory=tuple)
    reconciliation_required: bool = False


def reevaluate_open_case_for_policy(
    case: PolicyReevaluationInput,
    new_policy: EffectivePolicyDecision,
    *,
    expected_policy_version: str,
) -> PolicyReevaluationResult:
    """Re-evaluate an open case against a newly activated `EffectivePolicyDecision`.

    - Completed cases remain untouched unless `lawful_reopen=True`.
    - Stale policy version fences reject cleanly.
    - Official SLA is recomputed strictly from `original_submitted_at + effective_sla_days`.
    - Sensitive / identity-hiding / physical / mandatory-review cases NEVER auto-close.
    - Unsent stale proposals are cancelled; sent/in-flight receipts are always preserved.
    """
    if case.current_policy_version != expected_policy_version:
        return PolicyReevaluationResult(
            applied=False,
            reason_code="STALE_POLICY_FENCE",
            new_policy_version=case.current_policy_version,
            recomputed_sla_due_at=case.prior_sla_due_at,
            preserved_prior_sla_due_at=case.prior_sla_due_at,
            effective_evidence_mode=new_policy.evidence_mode,
            auto_resolution_allowed=False,
            requires_human_review=True,
            preserved_receipt_ids=case.in_flight_or_sent_receipt_ids,
        )

    if case.case_status.upper() in {"RESOLVED", "CLOSED", "CANCELLED"} and not case.lawful_reopen:
        return PolicyReevaluationResult(
            applied=False,
            reason_code="COMPLETED_CASE_IMMUTABLE",
            new_policy_version=case.current_policy_version,
            recomputed_sla_due_at=case.prior_sla_due_at,
            preserved_prior_sla_due_at=case.prior_sla_due_at,
            effective_evidence_mode=new_policy.evidence_mode,
            auto_resolution_allowed=False,
            requires_human_review=True,
            preserved_receipt_ids=case.in_flight_or_sent_receipt_ids,
        )

    submitted_utc = (
        case.original_submitted_at
        if case.original_submitted_at.tzinfo is not None
        else case.original_submitted_at.replace(tzinfo=UTC)
    )
    recomputed_due = submitted_utc + timedelta(days=max(0, int(new_policy.effective_sla_days)))
    protected = (
        new_policy.is_sensitive
        or new_policy.identity_hiding
        or case.is_physical_repair
        or new_policy.requires_human_review
    )
    auto_ok = bool(new_policy.auto_resolution_allowed) and not protected
    return PolicyReevaluationResult(
        applied=True,
        reason_code="POLICY_REEVALUATED",
        new_policy_version=new_policy.policy_version,
        recomputed_sla_due_at=recomputed_due,
        preserved_prior_sla_due_at=case.prior_sla_due_at,
        effective_evidence_mode=new_policy.evidence_mode,
        auto_resolution_allowed=auto_ok,
        requires_human_review=protected or not auto_ok,
        cancelled_unsent_ids=case.unsent_proposal_ids,
        preserved_receipt_ids=case.in_flight_or_sent_receipt_ids,
        reconciliation_required=bool(case.in_flight_or_sent_receipt_ids),
    )
