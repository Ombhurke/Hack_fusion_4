"""B05 Seven-Day Citizen Consultation Rounds (G07, X21, X22)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from contracts.v4 import (
    C4ParticipantResponse,
    CitizenConsultationOutcome,
    ContractRejectionError,
)

CALENDAR_VERSION_IST = "ist-gregorian-v1"
DEFAULT_CONSULTATION_DAYS = 7
DEFAULT_REMINDER_DAYS = (2, 5, 6)


class ConsultationCycleRecord(BaseModel):
    """Durable consultation cycle with four strictly independent clocks."""

    model_config = ConfigDict(extra="forbid")

    cycle_id: str = Field(min_length=4, max_length=128)
    case_id: str = Field(min_length=4, max_length=128)
    attempt_number: int = Field(ge=1)
    epoch: int = Field(ge=1)
    evidence_version: int = Field(ge=1)
    prior_cycle_id: str | None = None
    eligible_case_ids: tuple[str, ...]
    calendar_version: str = CALENDAR_VERSION_IST
    notice_verified_at: datetime
    proof_accessible_at: datetime
    # Four independent clocks — refreshing proof/page never extends official_sla_due_at.
    official_sla_due_at: datetime
    acknowledgement_due_at: datetime
    committed_completion_at: datetime
    citizen_due_at: datetime
    reminder_due_at: tuple[datetime, ...]
    status: Literal["ACTIVE", "REPLACED", "EXPIRED", "CLOSED"] = "ACTIVE"
    created_at: datetime


class ConsultationReplyRecord(BaseModel):
    """Immutable audit record of one resident reply (history preserved, never overwritten)."""

    model_config = ConfigDict(extra="forbid")

    reply_id: str
    cycle_id: str
    case_id: str
    owner_user_id: str
    epoch: int
    outcome: CitizenConsultationOutcome
    server_received_at: datetime
    is_late: bool = False
    is_effective: bool = True
    counter_evidence_package_id: str | None = None
    segment_hint: str | None = None
    note: str | None = None


class ReplySubmissionOutcome(BaseModel):
    """Result returned on citizen reply submission."""

    model_config = ConfigDict(extra="forbid")

    reply: ConsultationReplyRecord
    immediate_work_required: bool = False
    triggers_stale_packet_recheck: bool = False
    cutoff_race_audit_note: str | None = None


class ConsultationCycleService:
    """Manages 7-day citizen verification rounds without silent SLA resets."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        consultation_days: int = DEFAULT_CONSULTATION_DAYS,
    ) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._consultation_days = max(1, consultation_days)
        self._cycles: dict[str, ConsultationCycleRecord] = {}
        self._active_cycle_by_attempt: dict[tuple[str, int], str] = {}
        self._replies_by_cycle: dict[str, list[ConsultationReplyRecord]] = {}
        self._finalized_timeouts: set[str] = set()

    def open_cycle(
        self,
        *,
        case_id: str,
        attempt_number: int,
        epoch: int,
        evidence_version: int,
        eligible_case_ids: list[str],
        notice_verified_at: datetime,
        proof_accessible_at: datetime,
        official_sla_due_at: datetime,
        acknowledgement_due_at: datetime,
        committed_completion_at: datetime,
        cycle_id: str | None = None,
        prior_cycle_id: str | None = None,
    ) -> ConsultationCycleRecord:
        key = (case_id, attempt_number)
        if key in self._active_cycle_by_attempt:
            raise ContractRejectionError(
                "DUPLICATE_EVENT",
                f"Active consultation cycle already exists for {case_id} attempt {attempt_number}.",
            )
        start_anchor = max(notice_verified_at, proof_accessible_at)
        citizen_due = start_anchor + timedelta(days=self._consultation_days)
        reminders = tuple(start_anchor + timedelta(days=d) for d in DEFAULT_REMINDER_DAYS)
        cid = cycle_id or f"cyc_{uuid.uuid4().hex[:12]}"
        rec = ConsultationCycleRecord(
            cycle_id=cid,
            case_id=case_id,
            attempt_number=attempt_number,
            epoch=epoch,
            evidence_version=evidence_version,
            prior_cycle_id=prior_cycle_id,
            eligible_case_ids=tuple(dict.fromkeys(eligible_case_ids)),
            notice_verified_at=notice_verified_at,
            proof_accessible_at=proof_accessible_at,
            official_sla_due_at=official_sla_due_at,
            acknowledgement_due_at=acknowledgement_due_at,
            committed_completion_at=committed_completion_at,
            citizen_due_at=citizen_due,
            reminder_due_at=reminders,
            status="ACTIVE",
            created_at=self._clock(),
        )
        self._cycles[cid] = rec
        self._active_cycle_by_attempt[key] = cid
        self._replies_by_cycle.setdefault(cid, [])
        return rec

    def replace_evidence_and_open_fresh_round(
        self,
        *,
        prior_cycle_id: str,
        new_evidence_version: int,
        new_notice_verified_at: datetime,
        new_proof_accessible_at: datetime,
    ) -> ConsultationCycleRecord:
        """X22: Substantive proof change creates a linked fresh round with NO silent SLA reset."""
        prior = self._cycles[prior_cycle_id]
        if new_evidence_version <= prior.evidence_version:
            raise ContractRejectionError(
                "STALE_REVISION",
                "Replacement evidence version must exceed prior cycle evidence version.",
            )
        self._cycles[prior_cycle_id] = prior.model_copy(update={"status": "REPLACED"})
        key = (prior.case_id, prior.attempt_number)
        if self._active_cycle_by_attempt.get(key) == prior_cycle_id:
            del self._active_cycle_by_attempt[key]

        # Strictly preserve official_sla_due_at, acknowledgement_due_at, committed_completion_at.
        return self.open_cycle(
            case_id=prior.case_id,
            attempt_number=prior.attempt_number,
            epoch=prior.epoch,
            evidence_version=new_evidence_version,
            eligible_case_ids=list(prior.eligible_case_ids),
            notice_verified_at=new_notice_verified_at,
            proof_accessible_at=new_proof_accessible_at,
            official_sla_due_at=prior.official_sla_due_at,
            acknowledgement_due_at=prior.acknowledgement_due_at,
            committed_completion_at=prior.committed_completion_at,
            prior_cycle_id=prior.cycle_id,
        )

    def submit_reply(
        self,
        *,
        cycle_id: str,
        case_id: str,
        owner_user_id: str,
        expected_case_owner_id: str,
        epoch: int,
        outcome: CitizenConsultationOutcome,
        counter_evidence_package_id: str | None = None,
        segment_hint: str | None = None,
        note: str | None = None,
        server_received_at: datetime | None = None,
    ) -> ReplySubmissionOutcome:
        if owner_user_id != expected_case_owner_id:
            raise ContractRejectionError(
                "SCOPE_MISMATCH",
                "Caller does not own this grievance case.",
            )
        cycle = self._cycles.get(cycle_id)
        if cycle is None:
            raise ContractRejectionError("SCOPE_MISMATCH", f"Unknown cycle {cycle_id}.")
        if cycle.status == "REPLACED":
            raise ContractRejectionError(
                "STALE_REVISION",
                "Consultation cycle was replaced by newer substantive evidence.",
            )
        if epoch != cycle.epoch:
            raise ContractRejectionError(
                "STALE_CASE_EPOCH",
                f"Reply epoch {epoch} does not match active cycle epoch {cycle.epoch}.",
            )
        if case_id not in cycle.eligible_case_ids:
            raise ContractRejectionError(
                "SCOPE_MISMATCH",
                f"Case {case_id} is not in eligible cohort for cycle {cycle_id}.",
            )

        receipt_ts = server_received_at or self._clock()
        # Authoritative UTC comparison at exact cutoff: <= due_at is on-time.
        is_late = receipt_ts > cycle.citizen_due_at
        history = self._replies_by_cycle.setdefault(cycle_id, [])

        # X21 deterministic single effective response: exact cutoff ties keep on-time receipt;
        # latest on-time reply replaces earlier on-time reply in effective view while keeping audit.
        audit_note: str | None = None
        if not is_late:
            for idx, prev in enumerate(history):
                if prev.case_id == case_id and prev.is_effective and not prev.is_late:
                    history[idx] = prev.model_copy(update={"is_effective": False})
        else:
            audit_note = (
                "Reply arrived after citizen deadline cutoff; preserved in audit history "
                "and triggers packet re-evaluation."
            )

        reply = ConsultationReplyRecord(
            reply_id=f"rep_{uuid.uuid4().hex[:12]}",
            cycle_id=cycle_id,
            case_id=case_id,
            owner_user_id=owner_user_id,
            epoch=epoch,
            outcome=outcome,
            server_received_at=receipt_ts,
            is_late=is_late,
            is_effective=(not is_late),
            counter_evidence_package_id=counter_evidence_package_id,
            segment_hint=segment_hint,
            note=note,
        )
        history.append(reply)

        immediate_work = outcome == "unresolved"
        triggers_recheck = is_late or bool(counter_evidence_package_id) or immediate_work
        return ReplySubmissionOutcome(
            reply=reply,
            immediate_work_required=immediate_work,
            triggers_stale_packet_recheck=triggers_recheck,
            cutoff_race_audit_note=audit_note,
        )

    def finalize_expired_cycle(self, cycle_id: str) -> list[C4ParticipantResponse]:
        """Reconcile already-received replies BEFORE recording timeouts (never clobber replies)."""
        cycle = self._cycles[cycle_id]
        now = self._clock()
        if now <= cycle.citizen_due_at:
            raise ContractRejectionError(
                "PREREQUISITE_NOT_MET",
                "Cannot finalize consultation expiry before citizen_due_at cutoff.",
            )
        if cycle.status != "REPLACED":
            self._cycles[cycle_id] = cycle.model_copy(update={"status": "EXPIRED"})
        self._finalized_timeouts.add(cycle_id)
        return self.build_latest_participant_responses(cycle_id)

    def build_latest_participant_responses(
        self,
        cycle_id: str,
        *,
        unreachable_case_ids: set[str] | None = None,
    ) -> list[C4ParticipantResponse]:
        cycle = self._cycles[cycle_id]
        history = self._replies_by_cycle.get(cycle_id, [])
        unreachable = unreachable_case_ids or set()
        effective_by_case: dict[str, ConsultationReplyRecord] = {}
        for r in history:
            if r.is_effective:
                effective_by_case[r.case_id] = r

        results: list[C4ParticipantResponse] = []
        for cid in cycle.eligible_case_ids:
            eff = effective_by_case.get(cid)
            if eff is not None:
                results.append(
                    C4ParticipantResponse(
                        case_id=cid,
                        cycle_id=cycle_id,
                        epoch=cycle.epoch,
                        outcome=eff.outcome,
                        responded_at=eff.server_received_at,
                        counter_evidence_package_id=eff.counter_evidence_package_id,
                        segment_hint=eff.segment_hint,
                    )
                )
            elif cid in unreachable:
                results.append(
                    C4ParticipantResponse(
                        case_id=cid,
                        cycle_id=cycle_id,
                        epoch=cycle.epoch,
                        outcome="unreachable",
                    )
                )
            elif cycle_id in self._finalized_timeouts:
                results.append(
                    C4ParticipantResponse(
                        case_id=cid,
                        cycle_id=cycle_id,
                        epoch=cycle.epoch,
                        outcome="timed_out",
                    )
                )
        return results

    def get_reply_history(self, cycle_id: str) -> list[ConsultationReplyRecord]:
        return list(self._replies_by_cycle.get(cycle_id, []))

    def get_cycle(self, cycle_id: str) -> ConsultationCycleRecord:
        return self._cycles[cycle_id]
