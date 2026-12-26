"""B06 Response Coverage & Localized Failure Detection (G08, X25)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from contracts.v4 import C4ConsultationCoverageSnapshot, C4ParticipantResponse


class CoverageEvaluationResult(BaseModel):
    """Immutable read-only coverage summary + localized failure proposal for A04/A08."""

    model_config = ConfigDict(extra="forbid")

    snapshot: C4ConsultationCoverageSnapshot
    localized_followup_proposals: list[str] = Field(default_factory=list)
    requires_targeted_review: bool = False
    dissent_retained: bool = False
    silence_counted_as_agreement: bool = False
    no_location_review_required: bool = False
    denominator_label: str


def compute_coverage_snapshot(
    *,
    cycle_id: str,
    evidence_version: int,
    due_at: datetime,
    frozen_at: datetime,
    eligible_case_ids: list[str],
    contacted_case_ids: list[str],
    delivered_case_ids: list[str],
    raw_responses: list[C4ParticipantResponse],
    invalid_response_count: int = 0,
    cases_missing_reliable_location: set[str] | None = None,
) -> CoverageEvaluationResult:
    """Compute immutable C4 snapshot using distinct eligible cases as denominator.

    Never counts silence as agreement; never lets a majority override dissent.
    """
    eligible = list(dict.fromkeys(eligible_case_ids))
    eligible_set = set(eligible)
    missing_loc = cases_missing_reliable_location or set()

    # Deduplicate repeated submissions per distinct eligible case_id (latest wins).
    latest_by_case: dict[str, C4ParticipantResponse] = {}
    for resp in raw_responses:
        if resp.case_id not in eligible_set:
            continue
        prev = latest_by_case.get(resp.case_id)
        if prev is None or (
            resp.responded_at is not None
            and (prev.responded_at is None or resp.responded_at >= prev.responded_at)
        ):
            latest_by_case[resp.case_id] = resp

    confirmed = 0
    partial = 0
    denied = 0
    unsure = 0
    timed_out = 0
    unreachable = 0
    unresolved_segments: set[str] = set()
    no_loc_review = False

    for cid in eligible:
        r = latest_by_case.get(cid)
        if r is None:
            continue
        if r.outcome == "confirm":
            confirmed += 1
        elif r.outcome == "partial":
            partial += 1
            if r.segment_hint:
                unresolved_segments.add(r.segment_hint)
            if cid in missing_loc:
                no_loc_review = True
        elif r.outcome == "unresolved":
            denied += 1
            if r.segment_hint:
                unresolved_segments.add(r.segment_hint)
            else:
                no_loc_review = True
            if cid in missing_loc:
                no_loc_review = True
        elif r.outcome == "unsure":
            unsure += 1
        elif r.outcome == "timed_out":
            timed_out += 1
        elif r.outcome == "unreachable":
            unreachable += 1

    responded = confirmed + partial + denied + unsure
    eligible_count = len(eligible)
    coverage_ratio = (responded / eligible_count) if eligible_count > 0 else None

    proposals: list[str] = []
    if unresolved_segments:
        for seg in sorted(unresolved_segments):
            proposals.append(
                f"Targeted follow-up inspection recommended for segment '{seg}' "
                "(do not duplicate the original shared repair or close dissenting case)."
            )
    if no_loc_review:
        proposals.append(
            "Unresolved report lacks reliable location — route to targeted human review "
            "(never dismiss automatically)."
        )

    snapshot = C4ConsultationCoverageSnapshot(
        snapshot_id=f"cov_{uuid.uuid4().hex[:12]}",
        cycle_id=cycle_id,
        evidence_version=evidence_version,
        due_at=due_at,
        frozen_at=frozen_at,
        eligible_cohort_count=eligible_count,
        contacted_count=len(set(contacted_case_ids) & eligible_set),
        delivered_count=len(set(delivered_case_ids) & eligible_set),
        responded_count=responded,
        confirmed_count=confirmed,
        partial_count=partial,
        denied_count=denied,
        unsure_count=unsure,
        invalid_count=invalid_response_count,
        timed_out_count=timed_out,
        unreachable_count=unreachable,
        coverage_ratio=coverage_ratio,
        latest_responses=list(latest_by_case.values()),
        unresolved_segments=sorted(unresolved_segments),
        read_only_counters=True,
    )
    return CoverageEvaluationResult(
        snapshot=snapshot,
        localized_followup_proposals=proposals,
        requires_targeted_review=(denied > 0 or partial > 0 or no_loc_review),
        dissent_retained=(denied > 0 or partial > 0),
        silence_counted_as_agreement=False,
        no_location_review_required=no_loc_review,
        denominator_label=(
            f"{responded}/{eligible_count}" if eligible_count > 0 else "unavailable (empty cohort)"
        ),
    )
