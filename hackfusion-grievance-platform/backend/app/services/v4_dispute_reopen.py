"""LokSuno A09 Canonical Dispute, Reopen, Policy Profile & Recurrence-Link Service."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.features.reassignment.v4_policy import (
    ReassignmentSelectionResult,
    RosterOfficerCandidate,
    select_reassignment_target,
)
from app.features.v4_runtime import CanonicalLockManager
from contracts.v4.c6_recurrence_and_reopen import C6RecurrenceOrDisputeEvent, ReopenOutcomeKind
from contracts.v4.c7_notices_and_traces import C7NotificationReceipt
from contracts.v4.common import VirtualClock

DisputePolicyProfile = Literal["municipality", "contest"]
DisputeActionKind = Literal[
    "REOPENED",
    "ROUTED_TO_REASSESSMENT",
    "ROUTED_TO_SUPERVISOR_REVIEW",
    "CORRECTION_REQUESTED",
    "ESCALATED_UNSTAFFED_QUEUE",
    "REJECTED_STALE_OR_DUPLICATE",
]


class DisputeOwnershipError(PermissionError):
    """Raised when an unauthenticated or non-owning citizen attempts to dispute a case."""


class B09AssignmentQueueExport(BaseModel):
    """Scoped assignment queue item exported by A09 for B09 Supervisor/Officer portals."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    epoch: int
    assigned_owner_id: str | None
    escalated_supervisor_queue: str | None
    prior_owner_excluded: bool
    requires_independent_review: bool
    policy_profile: DisputePolicyProfile
    rationale: str


class DisputeCaseSnapshot(BaseModel):
    """Authoritative v4 case state operated on by A09 under canonical case locking."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=4, max_length=128)
    citizen_owner_id: str = Field(min_length=2, max_length=128)
    department_id: str
    area_id: str
    status: str = "RESOLVED"
    current_epoch: int = Field(default=1, ge=1)
    current_resolution_id: str | None = None
    original_created_at: datetime
    owner_id: str | None = None
    prior_owner_ids: list[str] = Field(default_factory=list)
    attempt_count: int = Field(default=1, ge=0)
    confirmed_dispute_count: int = Field(default=0, ge=0)
    max_repair_loops: int = Field(default=1, ge=1)
    disputed_resolution_ids: list[str] = Field(default_factory=list)
    active_timer_ids: list[str] = Field(default_factory=list)
    active_approval_ids: list[str] = Field(default_factory=list)
    active_work_order_ids: list[str] = Field(default_factory=list)
    recurrence_links: list[str] = Field(default_factory=list)
    reassessment_queue_refs: list[str] = Field(default_factory=list)
    correction_requests: list[str] = Field(default_factory=list)


class DisputeSubmissionCommand(BaseModel):
    """Input command evaluated uniformly under contest or municipality policy profile."""

    model_config = ConfigDict(extra="forbid")

    dispute_id: str = Field(min_length=4, max_length=128)
    idempotency_key: str = Field(min_length=4, max_length=160)
    actor_citizen_id: str = Field(min_length=2, max_length=128)
    case_id: str = Field(min_length=4, max_length=128)
    claimed_resolution_id: str = Field(min_length=4, max_length=128)
    claimed_epoch: int = Field(ge=1)
    policy_profile: DisputePolicyProfile = "contest"
    reason: str = Field(min_length=3, max_length=500)
    supporting_explanation: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    requires_evidence_attachment: bool = False
    verified_failed_repair: bool = True
    escalation_supervisor_queue: str | None = None


class DisputeReopenResult(BaseModel):
    """Complete atomic A09 output preserving age, attempts, cancellations, and C6/C7."""

    model_config = ConfigDict(extra="forbid")

    receipt_id: str
    dispute_id: str
    idempotency_key: str
    case_id: str
    policy_profile: DisputePolicyProfile
    action_taken: DisputeActionKind
    resulting_case_status: str
    prior_epoch: int
    new_epoch: int
    reopen_applied: bool
    fresh_consultation_possible: bool
    requires_independent_review: bool
    preserved_created_at: datetime
    preserved_attempt_count: int
    cancelled_timer_ids: list[str] = Field(default_factory=list)
    cancelled_approval_ids: list[str] = Field(default_factory=list)
    cancelled_work_order_ids: list[str] = Field(default_factory=list)
    continuation_event_id: str | None = None
    reassignment_selection: ReassignmentSelectionResult | None = None
    c6_event: C6RecurrenceOrDisputeEvent | None = None
    c7_notices: list[C7NotificationReceipt] = Field(default_factory=list)
    b09_queue_export: B09AssignmentQueueExport | None = None
    replayed_from_original: bool = False
    recorded_at: datetime


class V4DisputeAndReopenService:
    """Unified A09 service handling contest & municipality profiles, X24/X29, and C6 links."""

    def __init__(
        self,
        *,
        lock_manager: CanonicalLockManager | None = None,
        clock: VirtualClock | None = None,
    ) -> None:
        self._locks = lock_manager or CanonicalLockManager()
        self._clock = clock
        self._cases: dict[str, DisputeCaseSnapshot] = {}
        self._rosters: dict[str, list[RosterOfficerCandidate]] = {}
        self._receipts_by_key: dict[str, DisputeReopenResult] = {}
        self._audit_log: list[dict[str, Any]] = []
        self._outbox_notices: list[C7NotificationReceipt] = []

    def _now(self) -> datetime:
        return self._clock.now() if self._clock is not None else datetime.now(UTC)

    def register_case(
        self,
        snapshot: DisputeCaseSnapshot,
        roster: list[RosterOfficerCandidate] | None = None,
    ) -> None:
        self._cases[snapshot.case_id] = snapshot.model_copy(deep=True)
        if roster is not None:
            self._rosters[snapshot.case_id] = [c.model_copy(deep=True) for c in roster]

    def get_case(self, case_id: str) -> DisputeCaseSnapshot:
        if case_id not in self._cases:
            raise KeyError(f"Unknown case '{case_id}'.")
        return self._cases[case_id].model_copy(deep=True)

    @property
    def audit_log(self) -> list[dict[str, Any]]:
        return list(self._audit_log)

    @property
    def outbox_notices(self) -> list[C7NotificationReceipt]:
        return list(self._outbox_notices)

    def submit_or_replay_dispute(
        self,
        cmd: DisputeSubmissionCommand,
        *,
        roster_override: list[RosterOfficerCandidate] | None = None,
    ) -> DisputeReopenResult:
        """Execute replay-safe A09 dispute flow under case -> outbox canonical locking."""
        targets = CanonicalLockManager.canonicalize_targets(
            case_id=cmd.case_id,
            outbox_key=cmd.idempotency_key,
        )
        with self._locks.acquire_many(targets):
            existing = self._receipts_by_key.get(cmd.idempotency_key)
            if existing is not None:
                return existing.model_copy(update={"replayed_from_original": True})

            now = self._now()
            case = self._cases[cmd.case_id]
            if cmd.actor_citizen_id != case.citizen_owner_id:
                raise DisputeOwnershipError(
                    f"Citizen '{cmd.actor_citizen_id}' does not own case '{cmd.case_id}'."
                )

            # 1. Stale epoch or already-disputed resolution ID always fails closed first
            epoch_or_prior_stale = (
                cmd.claimed_epoch != case.current_epoch
                or cmd.claimed_resolution_id in case.disputed_resolution_ids
            )
            post_res_mismatch = case.status in {"RESOLVED", "CLOSED"} and (
                case.current_resolution_id is None
                or cmd.claimed_resolution_id != case.current_resolution_id
            )
            if epoch_or_prior_stale or post_res_mismatch:
                c6_stale = C6RecurrenceOrDisputeEvent(
                    dispute_or_recurrence_id=cmd.dispute_id,
                    kind="citizen_dispute",
                    case_id=case.case_id,
                    prior_resolution_id=cmd.claimed_resolution_id,
                    prior_epoch=cmd.claimed_epoch,
                    current_epoch=case.current_epoch,
                    eligible_owner_id=case.owner_id,
                    prior_owner_excluded=False,
                    outcome="REJECTED_STALE_OR_DUPLICATE",
                    cancelled_work_order_ids=[],
                    recorded_at=now,
                )
                res = DisputeReopenResult(
                    receipt_id=f"reop_{uuid.uuid4().hex[:14]}",
                    dispute_id=cmd.dispute_id,
                    idempotency_key=cmd.idempotency_key,
                    case_id=case.case_id,
                    policy_profile=cmd.policy_profile,
                    action_taken="REJECTED_STALE_OR_DUPLICATE",
                    resulting_case_status=case.status,
                    prior_epoch=case.current_epoch,
                    new_epoch=case.current_epoch,
                    reopen_applied=False,
                    fresh_consultation_possible=False,
                    requires_independent_review=False,
                    preserved_created_at=case.original_created_at,
                    preserved_attempt_count=case.attempt_count,
                    c6_event=c6_stale,
                    recorded_at=now,
                )
                self._receipts_by_key[cmd.idempotency_key] = res
                self._audit_log.append(
                    {
                        "event": "STALE_OR_DUPLICATE_DISPUTE_REJECTED",
                        "case_id": case.case_id,
                        "claimed_resolution_id": cmd.claimed_resolution_id,
                        "actual_resolution_id": case.current_resolution_id,
                        "claimed_epoch": cmd.claimed_epoch,
                        "actual_epoch": case.current_epoch,
                        "recorded_at": now.isoformat(),
                    }
                )
                return res

            # 2. Pre-resolution citizen denial -> route cleanly to reassessment (no fake reopen)
            if case.status not in {"RESOLVED", "CLOSED"}:
                ref_id = f"reassess_{uuid.uuid4().hex[:12]}"
                case.reassessment_queue_refs.append(ref_id)
                res = DisputeReopenResult(
                    receipt_id=f"reop_{uuid.uuid4().hex[:14]}",
                    dispute_id=cmd.dispute_id,
                    idempotency_key=cmd.idempotency_key,
                    case_id=case.case_id,
                    policy_profile=cmd.policy_profile,
                    action_taken="ROUTED_TO_REASSESSMENT",
                    resulting_case_status=case.status,
                    prior_epoch=case.current_epoch,
                    new_epoch=case.current_epoch,
                    reopen_applied=False,
                    fresh_consultation_possible=False,
                    requires_independent_review=False,
                    preserved_created_at=case.original_created_at,
                    preserved_attempt_count=case.attempt_count,
                    recorded_at=now,
                )
                self._receipts_by_key[cmd.idempotency_key] = res
                self._audit_log.append(
                    {
                        "event": "PRE_RESOLUTION_DENIAL_TO_REASSESSMENT",
                        "case_id": case.case_id,
                        "reassessment_ref": ref_id,
                        "epoch": case.current_epoch,
                        "recorded_at": now.isoformat(),
                    }
                )
                return res

            # 3. Missing required attachment -> request correction without changing epoch/age
            if cmd.requires_evidence_attachment and not cmd.evidence_ids:
                corr_id = f"corr_{uuid.uuid4().hex[:12]}"
                case.correction_requests.append(corr_id)
                res = DisputeReopenResult(
                    receipt_id=f"reop_{uuid.uuid4().hex[:14]}",
                    dispute_id=cmd.dispute_id,
                    idempotency_key=cmd.idempotency_key,
                    case_id=case.case_id,
                    policy_profile=cmd.policy_profile,
                    action_taken="CORRECTION_REQUESTED",
                    resulting_case_status=case.status,
                    prior_epoch=case.current_epoch,
                    new_epoch=case.current_epoch,
                    reopen_applied=False,
                    fresh_consultation_possible=False,
                    requires_independent_review=False,
                    preserved_created_at=case.original_created_at,
                    preserved_attempt_count=case.attempt_count,
                    recorded_at=now,
                )
                self._receipts_by_key[cmd.idempotency_key] = res
                self._audit_log.append(
                    {
                        "event": "DISPUTE_CORRECTION_REQUESTED",
                        "case_id": case.case_id,
                        "correction_id": corr_id,
                        "recorded_at": now.isoformat(),
                    }
                )
                return res

            # 4. Municipality policy OR X24 repeated confirmed failure -> independent review queue
            repeat_failure = case.confirmed_dispute_count >= case.max_repair_loops
            if cmd.policy_profile == "municipality" or repeat_failure:
                case.status = "RESOLUTION_PENDING_REVIEW"
                case.disputed_resolution_ids.append(cmd.claimed_resolution_id)
                case.confirmed_dispute_count += 1
                receipt_id = f"reop_{uuid.uuid4().hex[:14]}"
                queue_name = (
                    cmd.escalation_supervisor_queue
                    or f"supervisor-queue:{case.department_id}:{case.area_id}"
                )
                c6_review = C6RecurrenceOrDisputeEvent(
                    dispute_or_recurrence_id=cmd.dispute_id,
                    kind="citizen_dispute",
                    case_id=case.case_id,
                    prior_resolution_id=cmd.claimed_resolution_id,
                    prior_epoch=case.current_epoch,
                    current_epoch=case.current_epoch,
                    eligible_owner_id=case.owner_id,
                    prior_owner_excluded=False,
                    outcome="ROUTED_TO_SUPERVISOR_REVIEW",
                    cancelled_work_order_ids=[],
                    recorded_at=now,
                )
                notices = self._build_notices(
                    receipt_id=receipt_id,
                    case_id=case.case_id,
                    outcome="ROUTED_TO_SUPERVISOR_REVIEW",
                    new_epoch=case.current_epoch,
                    owner_id=case.owner_id,
                    queue_name=queue_name,
                    now=now,
                )
                res = DisputeReopenResult(
                    receipt_id=receipt_id,
                    dispute_id=cmd.dispute_id,
                    idempotency_key=cmd.idempotency_key,
                    case_id=case.case_id,
                    policy_profile=cmd.policy_profile,
                    action_taken="ROUTED_TO_SUPERVISOR_REVIEW",
                    resulting_case_status=case.status,
                    prior_epoch=case.current_epoch,
                    new_epoch=case.current_epoch,
                    reopen_applied=False,
                    fresh_consultation_possible=False,
                    requires_independent_review=True,
                    preserved_created_at=case.original_created_at,
                    preserved_attempt_count=case.attempt_count,
                    c6_event=c6_review,
                    c7_notices=notices,
                    b09_queue_export=B09AssignmentQueueExport(
                        case_id=case.case_id,
                        epoch=case.current_epoch,
                        assigned_owner_id=case.owner_id,
                        escalated_supervisor_queue=queue_name,
                        prior_owner_excluded=False,
                        requires_independent_review=True,
                        policy_profile=cmd.policy_profile,
                        rationale=(
                            "X24 repeated confirmed failure requires independent review."
                            if repeat_failure
                            else "Municipality policy queues dispute for supervisor review."
                        ),
                    ),
                    recorded_at=now,
                )
                self._receipts_by_key[cmd.idempotency_key] = res
                self._outbox_notices.extend(notices)
                self._audit_log.append(
                    {
                        "event": "DISPUTE_ROUTED_TO_SUPERVISOR_REVIEW",
                        "case_id": case.case_id,
                        "policy_profile": cmd.policy_profile,
                        "repeat_failure_x24": repeat_failure,
                        "queue": queue_name,
                        "recorded_at": now.isoformat(),
                    }
                )
                return res

            # 5. Authorized contest reopen: bump epoch, cancel stale timers/approvals/WOs, reassign
            roster = (
                roster_override
                if roster_override is not None
                else self._rosters.get(case.case_id, [])
            )
            selection = select_reassignment_target(
                prior_owner_id=case.owner_id,
                department_id=case.department_id,
                area_id=case.area_id,
                roster=roster,
                is_verified_failed_repair=cmd.verified_failed_repair,
                escalated_supervisor_queue=cmd.escalation_supervisor_queue,
            )

            prior_epoch = case.current_epoch
            new_epoch = prior_epoch + 1
            cancelled_timers = list(case.active_timer_ids)
            cancelled_approvals = list(case.active_approval_ids)
            cancelled_wos = list(case.active_work_order_ids)

            if case.owner_id and case.owner_id not in case.prior_owner_ids:
                case.prior_owner_ids.append(case.owner_id)
            case.owner_id = selection.selected_owner_id
            case.current_epoch = new_epoch
            case.status = "REOPENED"
            case.disputed_resolution_ids.append(cmd.claimed_resolution_id)
            case.confirmed_dispute_count += 1
            case.active_timer_ids.clear()
            case.active_approval_ids.clear()
            case.active_work_order_ids.clear()

            c6_outcome: ReopenOutcomeKind = (
                "ESCALATED_UNSTAFFED_QUEUE"
                if selection.escalated_to_supervisor_queue
                else "REOPENED_NEW_EPOCH"
            )
            action_taken: DisputeActionKind = (
                "ESCALATED_UNSTAFFED_QUEUE"
                if selection.escalated_to_supervisor_queue
                else "REOPENED"
            )
            receipt_id = f"reop_{uuid.uuid4().hex[:14]}"
            continuation_id = f"cont_reopen_{case.case_id}_e{new_epoch}"

            c6_event = C6RecurrenceOrDisputeEvent(
                dispute_or_recurrence_id=cmd.dispute_id,
                kind="citizen_dispute",
                case_id=case.case_id,
                prior_resolution_id=cmd.claimed_resolution_id,
                prior_epoch=prior_epoch,
                current_epoch=new_epoch,
                eligible_owner_id=selection.selected_owner_id,
                prior_owner_excluded=selection.prior_owner_excluded,
                outcome=c6_outcome,
                cancelled_work_order_ids=cancelled_wos,
                recorded_at=now,
            )
            notices = self._build_notices(
                receipt_id=receipt_id,
                case_id=case.case_id,
                outcome=c6_outcome,
                new_epoch=new_epoch,
                owner_id=selection.selected_owner_id,
                queue_name=selection.escalated_supervisor_queue,
                now=now,
            )
            res = DisputeReopenResult(
                receipt_id=receipt_id,
                dispute_id=cmd.dispute_id,
                idempotency_key=cmd.idempotency_key,
                case_id=case.case_id,
                policy_profile=cmd.policy_profile,
                action_taken=action_taken,
                resulting_case_status="REOPENED",
                prior_epoch=prior_epoch,
                new_epoch=new_epoch,
                reopen_applied=True,
                fresh_consultation_possible=True,
                requires_independent_review=False,
                preserved_created_at=case.original_created_at,
                preserved_attempt_count=case.attempt_count,
                cancelled_timer_ids=cancelled_timers,
                cancelled_approval_ids=cancelled_approvals,
                cancelled_work_order_ids=cancelled_wos,
                continuation_event_id=continuation_id,
                reassignment_selection=selection,
                c6_event=c6_event,
                c7_notices=notices,
                b09_queue_export=B09AssignmentQueueExport(
                    case_id=case.case_id,
                    epoch=new_epoch,
                    assigned_owner_id=selection.selected_owner_id,
                    escalated_supervisor_queue=selection.escalated_supervisor_queue,
                    prior_owner_excluded=selection.prior_owner_excluded,
                    requires_independent_review=False,
                    policy_profile=cmd.policy_profile,
                    rationale=selection.rationale,
                ),
                recorded_at=now,
            )
            self._receipts_by_key[cmd.idempotency_key] = res
            self._outbox_notices.extend(notices)
            self._audit_log.append(
                {
                    "event": "CONTEST_DISPUTE_REOPENED",
                    "case_id": case.case_id,
                    "prior_epoch": prior_epoch,
                    "new_epoch": new_epoch,
                    "selected_owner_id": selection.selected_owner_id,
                    "prior_owner_excluded": selection.prior_owner_excluded,
                    "escalated_supervisor_queue": selection.escalated_supervisor_queue,
                    "cancelled_timers": cancelled_timers,
                    "cancelled_approvals": cancelled_approvals,
                    "cancelled_work_orders": cancelled_wos,
                    "continuation_event_id": continuation_id,
                    "recorded_at": now.isoformat(),
                }
            )
            return res

    def link_recurrence_without_fanout(
        self,
        *,
        candidate: C6RecurrenceOrDisputeEvent,
        sibling_case_ids: list[str],
    ) -> dict[str, Any]:
        """Link a C6 recurrence candidate onto target case without mutating sibling cases."""
        with self._locks.acquire_many([("case", candidate.case_id)]):
            target = self._cases[candidate.case_id]
            if candidate.dispute_or_recurrence_id not in target.recurrence_links:
                target.recurrence_links.append(candidate.dispute_or_recurrence_id)
            untouched: list[dict[str, Any]] = []
            for sib_id in sibling_case_ids:
                if sib_id == candidate.case_id or sib_id not in self._cases:
                    continue
                sib = self._cases[sib_id]
                untouched.append(
                    {
                        "case_id": sib.case_id,
                        "status": sib.status,
                        "epoch": sib.current_epoch,
                        "owner_id": sib.owner_id,
                    }
                )
            self._audit_log.append(
                {
                    "event": "RECURRENCE_LINKED_NO_FANOUT",
                    "case_id": candidate.case_id,
                    "candidate_id": candidate.dispute_or_recurrence_id,
                    "untouched_sibling_count": len(untouched),
                    "recorded_at": self._now().isoformat(),
                }
            )
            return {
                "linked_case_id": candidate.case_id,
                "recurrence_links": list(target.recurrence_links),
                "untouched_siblings": untouched,
            }

    def _build_notices(
        self,
        *,
        receipt_id: str,
        case_id: str,
        outcome: ReopenOutcomeKind,
        new_epoch: int,
        owner_id: str | None,
        queue_name: str | None,
        now: datetime,
    ) -> list[C7NotificationReceipt]:
        citizen_notice = C7NotificationReceipt(
            action_id=f"act_reop_cit_{receipt_id}",
            logical_notice_id=f"notice_reop_cit_{case_id}_{receipt_id}",
            channel="in_app",
            audience_key=f"citizen_case:{case_id}",
            visibility="citizen_owner",
            redacted_facts={
                "case_id": case_id,
                "outcome": outcome,
                "epoch": str(new_epoch),
            },
            receipt_status="queued",
            recorded_at=now,
            delivered_at=None,
            template_revision="v4-a09-r1",
        )
        ops_audience = (
            f"officer:{owner_id}"
            if owner_id
            else (f"queue:{queue_name}" if queue_name else f"supervisor_case:{case_id}")
        )
        ops_notice = C7NotificationReceipt(
            action_id=f"act_reop_ops_{receipt_id}",
            logical_notice_id=f"notice_reop_ops_{case_id}_{receipt_id}",
            channel="in_app",
            audience_key=ops_audience,
            visibility="staff_scoped",
            redacted_facts={
                "case_id": case_id,
                "outcome": outcome,
                "epoch": str(new_epoch),
                "assigned_owner": owner_id or (queue_name or "supervisor_queue"),
            },
            receipt_status="queued",
            recorded_at=now,
            delivered_at=None,
            template_revision="v4-a09-r1",
        )
        return [citizen_notice, ops_notice]
