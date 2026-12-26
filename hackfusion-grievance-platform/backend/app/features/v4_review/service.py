"""B07 Independent Review Desk (G09, X24)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field

from contracts.v4 import (
    C5DecisionPacket,
    C5ReviewDecisionReceipt,
    ContractRejectionError,
    ReviewDecisionKind,
    verify_c5_review_against_packet,
)

if TYPE_CHECKING:
    from app.features.v4_review.repository import ReviewDeskRepositoryPort


class ReviewQueueEntry(BaseModel):
    """Independent review ticket holding conflicted/repeat/sensitive escalations."""

    model_config = ConfigDict(extra="forbid")

    packet: C5DecisionPacket
    prior_owner_ids: set[str] = Field(default_factory=set)
    eligible_reviewer_ids: set[str] = Field(default_factory=set)
    prior_failed_repairs: int = Field(default=0, ge=0)
    status: Literal["PENDING", "HOLD_NO_REVIEWER", "DECIDED", "FORMAL_ADJUDICATION", "STALE"] = (
        "PENDING"
    )
    due_supervisor_action: bool = False
    formal_adjudication_required: bool = False
    latest_receipt: C5ReviewDecisionReceipt | None = None
    # A valid independent review alone never closes a physical grievance.
    can_close_physical_alone: Literal[False] = False


class IndependentReviewDeskService:
    """Manages independent review receipts bound strictly to C5 packet digests."""

    def __init__(
        self,
        *,
        repository: ReviewDeskRepositoryPort | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        from app.features.v4_review.repository import InMemoryReviewDeskRepository

        self._repo: ReviewDeskRepositoryPort = repository or InMemoryReviewDeskRepository()
        self._clock = clock or (lambda: datetime.now(UTC))

    def enqueue_packet(
        self,
        packet: C5DecisionPacket,
        *,
        prior_owner_ids: set[str],
        eligible_reviewer_ids: set[str],
        prior_failed_repairs: int = 0,
    ) -> ReviewQueueEntry:
        non_conflicted = eligible_reviewer_ids - prior_owner_ids
        no_reviewer = len(non_conflicted) == 0
        formal_adj = prior_failed_repairs >= 2
        entry = ReviewQueueEntry(
            packet=packet,
            prior_owner_ids=set(prior_owner_ids),
            eligible_reviewer_ids=set(non_conflicted),
            prior_failed_repairs=prior_failed_repairs,
            status=(
                "FORMAL_ADJUDICATION"
                if formal_adj
                else ("HOLD_NO_REVIEWER" if no_reviewer else "PENDING")
            ),
            due_supervisor_action=(no_reviewer or formal_adj),
            formal_adjudication_required=formal_adj,
            can_close_physical_alone=False,
        )
        self._repo.save_entry(entry)
        return entry

    def submit_decision(
        self,
        *,
        packet_id: str,
        reviewer_id: str,
        reviewer_role: Literal["supervisor", "independent_reviewer", "platform_admin"],
        decision: ReviewDecisionKind,
        rationale: str,
        matching_digest: str,
        packet_version: int,
        ttl_hours: int = 24,
        blocker_codes: list[str] | None = None,
    ) -> C5ReviewDecisionReceipt:
        entry = self._repo.get_entry(packet_id)
        if entry is None:
            raise ContractRejectionError("SCOPE_MISMATCH", f"Unknown review packet {packet_id}.")
        if reviewer_id in entry.prior_owner_ids and entry.packet.requires_independent_review:
            raise ContractRejectionError(
                "POLICY_RESTRICTED",
                "Conflicted owner or original approver cannot issue independent review.",
            )
        if reviewer_id not in entry.eligible_reviewer_ids:
            raise ContractRejectionError(
                "POLICY_RESTRICTED",
                f"Reviewer {reviewer_id} is not authorized for packet {packet_id}.",
            )
        now = self._clock()
        receipt = C5ReviewDecisionReceipt(
            packet_id=entry.packet.packet_id,
            version=packet_version,
            reviewer_id=reviewer_id,
            reviewer_role=reviewer_role,
            decision=decision,
            decided_at=now,
            expires_at=now + timedelta(hours=max(1, ttl_hours)),
            matching_digest=matching_digest,
            rationale=rationale,
            blocker_codes=list(blocker_codes or []),
        )
        verify_c5_review_against_packet(
            entry.packet,
            receipt,
            now=now,
            prior_owner_ids=entry.prior_owner_ids,
        )
        next_status: Literal["DECIDED", "FORMAL_ADJUDICATION"] = (
            "FORMAL_ADJUDICATION"
            if entry.formal_adjudication_required and decision != "accept"
            else "DECIDED"
        )
        self._repo.save_entry(
            entry.model_copy(
                update={
                    "status": next_status,
                    "latest_receipt": receipt,
                    "due_supervisor_action": next_status == "FORMAL_ADJUDICATION",
                }
            )
        )
        return receipt

    def mark_stale_on_material_change(self, packet_id: str) -> ReviewQueueEntry:
        """Invalidate prior decision when late counter-evidence or material change arrives."""
        entry = self.get_entry(packet_id)
        updated = entry.model_copy(
            update={
                "status": "STALE",
                "latest_receipt": None,
                "due_supervisor_action": True,
            }
        )
        self._repo.save_entry(updated)
        return updated

    def get_entry(self, packet_id: str) -> ReviewQueueEntry:
        entry = self._repo.get_entry(packet_id)
        if entry is None:
            raise ContractRejectionError("SCOPE_MISMATCH", f"Unknown review packet {packet_id}.")
        return entry

    def list_entries_for_case(self, case_id: str) -> list[ReviewQueueEntry]:
        return self._repo.list_entries_for_case(case_id)

    def list_queue_entries(self, *, status: str | None = None) -> list[ReviewQueueEntry]:
        return self._repo.list_queue_entries(status=status)
