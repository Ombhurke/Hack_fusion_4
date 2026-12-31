"""C4 Consultation Cycle & Coverage Snapshot Contract (B04-B06 -> A08)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from contracts.v4.common import V4_CONTRACT_VERSION, ForwardCompatibleV4Model, StrictV4Model

CitizenConsultationOutcome = Literal[
    "confirm",
    "partial",
    "unresolved",
    "unsure",
    "timed_out",
    "unreachable",
]


class C4ParticipantResponse(StrictV4Model):
    """One counted latest eligible citizen response in a consultation cycle."""

    case_id: str = Field(min_length=4, max_length=128)
    cycle_id: str = Field(min_length=4, max_length=128)
    epoch: int = Field(ge=1)
    outcome: CitizenConsultationOutcome
    responded_at: datetime | None = None
    counter_evidence_package_id: str | None = Field(default=None, max_length=128)
    segment_hint: str | None = Field(default=None, max_length=120)


class C4ConsultationCoverageSnapshot(StrictV4Model):
    """Frozen immutable snapshot consumed by A08; counters never mutate case status."""

    contract_version: str = Field(default=V4_CONTRACT_VERSION)
    snapshot_id: str = Field(min_length=4, max_length=128)
    cycle_id: str = Field(min_length=4, max_length=128)
    evidence_version: int = Field(ge=1)
    due_at: datetime
    frozen_at: datetime
    eligible_cohort_count: int = Field(ge=0)
    contacted_count: int = Field(ge=0)
    delivered_count: int = Field(ge=0)
    responded_count: int = Field(ge=0)
    confirmed_count: int = Field(ge=0)
    partial_count: int = Field(ge=0)
    denied_count: int = Field(ge=0)
    unsure_count: int = Field(ge=0)
    invalid_count: int = Field(ge=0)
    timed_out_count: int = Field(ge=0)
    unreachable_count: int = Field(ge=0)
    coverage_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    latest_responses: list[C4ParticipantResponse] = Field(default_factory=list)
    unresolved_segments: list[str] = Field(default_factory=list)
    read_only_counters: Literal[True] = True


class C4CoverageConsumerCompat(ForwardCompatibleV4Model):
    """Old consumer adapter accepting additive C4 fields while preserving frozen denominator."""

    snapshot_id: str
    cycle_id: str
    evidence_version: int = Field(ge=1)
    due_at: datetime
    eligible_cohort_count: int = Field(ge=0)
    responded_count: int = Field(ge=0)
    denied_count: int = Field(ge=0)
    read_only_counters: Literal[True] = True
