"""Checkpoint 4C: Separated clocks, frozen verification roster, proof gates, and 3-role escalation.

Enforces the strict 3-role platform architecture (`citizen`, `officer`, `admin` — NO `supervisor` role).
Emits sanitized event envelopes ready for Dev C's Manager & 3D city projections with zero PII.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

EscalationTier = Literal["TIER_1_ASSIGNED_OFFICER", "TIER_2_ADMIN_REVIEWER"]
EscalationTrigger = Literal[
    "SLA_RISK",
    "SLA_BREACH",
    "CONTRACTOR_ACK_TIMEOUT",
    "MISSED_ETA",
    "VERIFICATION_TIMEOUT",
    "DISAGREEMENT",
    "POLICY_CONFLICT",
    "UNKNOWN_TRANSPORT",
]


@dataclass(frozen=True)
class CaseClockSnapshot:
    """Six strictly distinct clocks — waiting/replying never resets `official_sla_due_at`."""

    case_ref: str
    workflow_epoch: int
    case_version: int
    policy_version: str
    original_submitted_at: datetime
    official_sla_due_at: datetime
    consultation_due_at: datetime | None = None
    contractor_ack_due_at: datetime | None = None
    repair_eta_at: datetime | None = None
    verification_due_at: datetime | None = None
    escalation_due_at: datetime | None = None
    sla_risk_lead_hours: int = 12
    assigned_officer_available: bool = True
    admin_reviewer_available: bool = True
    prior_breach_recorded: bool = False


@dataclass(frozen=True)
class EscalationEvent:
    escalation_id: str
    case_ref: str
    workflow_epoch: int
    case_version: int
    policy_version: str
    tier: EscalationTier
    trigger: EscalationTrigger
    prior_deadline_at: datetime
    next_due_at: datetime | None
    original_case_age_hours: float
    unstaffed_review_queue: bool
    alert_admin: bool
    idempotency_key: str
    reason_code: str


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def evaluate_clock_alerts(
    clock: CaseClockSnapshot,
    *,
    now: datetime | None = None,
    existing_keys: set[str] | None = None,
) -> list[EscalationEvent]:
    """Emit idempotent `EscalationEvent` records without altering any original SLA clock."""
    now_utc = _utc(now or datetime.now(UTC))
    seen = set(existing_keys or ())
    age_h = round(max(0.0, (now_utc - _utc(clock.original_submitted_at)).total_seconds() / 3600.0), 2)
    out: list[EscalationEvent] = []

    def _emit(tier: EscalationTier, trigger: EscalationTrigger, prior_due: datetime, reason: str) -> None:
        key = f"esc:{clock.case_ref}:e{clock.workflow_epoch}:{tier}:{trigger}"
        if key in seen:
            return
        seen.add(key)
        reviewer_ok = (
            clock.assigned_officer_available
            if tier == "TIER_1_ASSIGNED_OFFICER"
            else clock.admin_reviewer_available
        )
        out.append(
            EscalationEvent(
                escalation_id=f"esc_{clock.case_ref}_e{clock.workflow_epoch}_{trigger.lower()}",
                case_ref=clock.case_ref,
                workflow_epoch=clock.workflow_epoch,
                case_version=clock.case_version,
                policy_version=clock.policy_version,
                tier=tier,
                trigger=trigger,
                prior_deadline_at=_utc(prior_due),
                next_due_at=now_utc + timedelta(hours=6),
                original_case_age_hours=age_h,
                unstaffed_review_queue=not reviewer_ok,
                alert_admin=(not reviewer_ok) or (tier == "TIER_2_ADMIN_REVIEWER"),
                idempotency_key=key,
                reason_code=reason,
            )
        )

    sla_due = _utc(clock.official_sla_due_at)
    if now_utc >= sla_due:
        _emit("TIER_2_ADMIN_REVIEWER", "SLA_BREACH", sla_due, "OFFICIAL_SLA_BREACHED")
    elif (sla_due - now_utc) <= timedelta(hours=max(1, clock.sla_risk_lead_hours)):
        _emit("TIER_1_ASSIGNED_OFFICER", "SLA_RISK", sla_due, "OFFICIAL_SLA_RISK_WINDOW")

    if clock.contractor_ack_due_at and now_utc >= _utc(clock.contractor_ack_due_at):
        _emit("TIER_1_ASSIGNED_OFFICER", "CONTRACTOR_ACK_TIMEOUT", clock.contractor_ack_due_at, "CONTRACTOR_ACK_MISSED")

    if clock.repair_eta_at and now_utc >= _utc(clock.repair_eta_at):
        _emit("TIER_1_ASSIGNED_OFFICER", "MISSED_ETA", clock.repair_eta_at, "REPAIR_ETA_MISSED")

    if clock.verification_due_at and now_utc >= _utc(clock.verification_due_at):
        _emit("TIER_2_ADMIN_REVIEWER", "VERIFICATION_TIMEOUT", clock.verification_due_at, "VERIFICATION_CYCLE_EXPIRED")

    return out


# ---- Frozen Verification Roster & Conservative Pilot Recommendation ----


@dataclass(frozen=True)
class CitizenCycleResponse:
    voter_user_id: uuid.UUID
    cycle_id: str
    channel: Literal["email", "whatsapp", "browser_voice", "pstn_phone", "portal"]
    outcome: Literal["YES", "NO", "UNSURE", "AMBIGUOUS"]
    recorded_at: datetime
    explicitly_confirmed: bool = True
    identity_verified: bool = True


@dataclass(frozen=True)
class FrozenVerificationRoster:
    cycle_id: str
    eligible_voter_ids: frozenset[uuid.UUID]
    deadline_at: datetime
    is_protected_or_physical: bool = True


@dataclass(frozen=True)
class RosterEvaluationResult:
    recommendation: Literal[
        "ALL_YES_RECOMMEND_REVIEW",
        "DISAGREEMENT_REVIEW",
        "NO_RESPONSE_ESCALATE",
        "ZERO_ELIGIBLE_REVIEW",
        "INVALIDATED_NEW_REPORT",
        "SENSITIVE_HUMAN_ONLY",
    ]
    effective_votes: dict[uuid.UUID, str]
    late_responses: tuple[CitizenCycleResponse, ...]
    ignored_responses: tuple[CitizenCycleResponse, ...]
    auto_closure_allowed: Literal[False] = False
    requires_human_review: Literal[True] = True


def evaluate_incident_verification_cycle(
    roster: FrozenVerificationRoster,
    responses: list[CitizenCycleResponse],
    *,
    new_material_report_joined: bool = False,
) -> RosterEvaluationResult:
    """Evaluate a frozen cycle roster conservatively (silence/NO/UNSURE/tie NEVER prove resolution)."""
    if new_material_report_joined:
        return RosterEvaluationResult(
            recommendation="INVALIDATED_NEW_REPORT",
            effective_votes={},
            late_responses=(),
            ignored_responses=(),
        )

    due = _utc(roster.deadline_at)
    latest_by_voter: dict[uuid.UUID, CitizenCycleResponse] = {}
    late: list[CitizenCycleResponse] = []
    ignored: list[CitizenCycleResponse] = []

    for r in responses:
        if (
            r.cycle_id != roster.cycle_id
            or not r.identity_verified
            or not r.explicitly_confirmed
            or r.outcome == "AMBIGUOUS"
            or r.voter_user_id not in roster.eligible_voter_ids
        ):
            ignored.append(r)
            continue
        ts = _utc(r.recorded_at)
        if ts > due:
            late.append(r)
            continue
        prev = latest_by_voter.get(r.voter_user_id)
        if prev is None or ts >= _utc(prev.recorded_at):
            latest_by_voter[r.voter_user_id] = r

    effective = {uid: resp.outcome for uid, resp in latest_by_voter.items()}
    if not roster.eligible_voter_ids:
        rec = "ZERO_ELIGIBLE_REVIEW"
    elif any(v in {"NO", "UNSURE"} for v in effective.values()):
        rec = "DISAGREEMENT_REVIEW"
    elif len(effective) < len(roster.eligible_voter_ids):
        rec = "NO_RESPONSE_ESCALATE"
    elif roster.is_protected_or_physical:
        rec = "SENSITIVE_HUMAN_ONLY"
    else:
        rec = "ALL_YES_RECOMMEND_REVIEW"

    return RosterEvaluationResult(
        recommendation=rec,  # type: ignore[arg-type]
        effective_votes=effective,
        late_responses=tuple(late),
        ignored_responses=tuple(ignored),
    )


# ---- Strict Proof & Closure Gate ----


@dataclass(frozen=True)
class ProofGateInput:
    transport_accepted: bool
    claimed_completion: bool
    file_valid: bool
    evidence_relevant: bool
    evidence_adequate: bool
    independently_verified: bool
    evidence_is_stale_or_edited: bool
    is_sensitive_or_identity_hiding: bool
    is_physical_repair: bool
    policy_auto_resolution_allowed: bool
    citizen_recommendation: str


@dataclass(frozen=True)
class ProofGateResult:
    can_auto_close_routine_digital: bool
    requires_human_officer_decision: bool
    reason_code: str


def evaluate_proof_gate(inp: ProofGateInput) -> ProofGateResult:
    """Distinguish transport/claim/validity/relevance/adequacy/verification/citizen feedback."""
    if inp.is_sensitive_or_identity_hiding or inp.is_physical_repair:
        return ProofGateResult(False, True, "PROTECTED_OR_PHYSICAL_MANDATORY_HUMAN_REVIEW")
    if inp.evidence_is_stale_or_edited:
        return ProofGateResult(False, True, "STALE_OR_EDITED_EVIDENCE_REJECTED")
    if not inp.file_valid or not inp.evidence_relevant or not inp.evidence_adequate:
        return ProofGateResult(False, True, "EVIDENCE_INSUFFICIENT_OR_IRRELEVANT")
    if not inp.independently_verified:
        return ProofGateResult(False, True, "CLAIM_OR_FILE_NOT_VERIFIED")
    if not inp.policy_auto_resolution_allowed:
        return ProofGateResult(False, True, "POLICY_REQUIRES_OFFICER_DECISION")
    if inp.citizen_recommendation != "ALL_YES_RECOMMEND_REVIEW":
        return ProofGateResult(False, True, "CITIZEN_VERIFICATION_INCOMPLETE_OR_DISPUTED")
    return ProofGateResult(True, False, "ROUTINE_DIGITAL_GATES_PASSED")


# ---- Sanitized Typed Event Envelope for Dev C (Manager / 3D City) ----


@dataclass(frozen=True)
class SanitizedEventEnvelope:
    event_id: str
    event_type: str
    schema_version: str
    aggregate_id: str
    case_ref: str | None
    incident_id: str | None
    case_version: int | None
    workflow_epoch: int | None
    policy_version: str | None
    department_id: str | None
    occurred_at: str
    correlation_id: str
    idempotency_key: str
    source: str
    actor_scope: Literal["citizen", "officer", "admin", "agent", "system", "webhook"]
    sanitized_outcome: str
    reason_code: str | None = None
    attachment_refs: tuple[str, ...] = field(default_factory=tuple)


def build_sanitized_event_envelope(
    *,
    event_id: str,
    event_type: str,
    aggregate_id: str,
    case_ref: str | None,
    incident_id: str | None,
    case_version: int | None,
    workflow_epoch: int | None,
    policy_version: str | None,
    department_id: str | None,
    correlation_id: str,
    idempotency_key: str,
    source: str,
    actor_scope: Literal["citizen", "officer", "admin", "agent", "system", "webhook"],
    sanitized_outcome: str,
    reason_code: str | None = None,
    attachment_refs: tuple[str, ...] = (),
) -> SanitizedEventEnvelope:
    return SanitizedEventEnvelope(
        event_id=event_id,
        event_type=event_type,
        schema_version="1.0",
        aggregate_id=aggregate_id,
        case_ref=case_ref,
        incident_id=incident_id,
        case_version=case_version,
        workflow_epoch=workflow_epoch,
        policy_version=policy_version,
        department_id=department_id,
        occurred_at=datetime.now(UTC).isoformat(),
        correlation_id=correlation_id,
        idempotency_key=idempotency_key,
        source=source,
        actor_scope=actor_scope,
        sanitized_outcome=sanitized_outcome[:200],
        reason_code=reason_code,
        attachment_refs=attachment_refs,
    )
