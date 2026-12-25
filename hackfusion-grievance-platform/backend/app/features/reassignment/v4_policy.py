"""Accountable officer selection policy for A09 disputes and verified failed repairs."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ReassignmentOutcomeCode = Literal[
    "REASSIGNED_ALTERNATIVE_OFFICER",
    "RETAINED_SINGLE_ELIGIBLE_PRIOR_OFFICER",
    "ESCALATED_UNSTAFFED_QUEUE",
]


class RosterOfficerCandidate(BaseModel):
    """Scoped officer roster candidate checked for expiry, conflict, and workload."""

    model_config = ConfigDict(extra="forbid")

    officer_id: str = Field(min_length=2, max_length=128)
    department_id: str = Field(min_length=2, max_length=128)
    area_id: str = Field(min_length=2, max_length=128)
    role: str = Field(default="officer", min_length=2, max_length=64)
    is_active: bool = True
    expired: bool = False
    conflicted: bool = False
    conflict_reason: str | None = None
    open_workload: int = Field(default=0, ge=0)


class ReassignmentSelectionResult(BaseModel):
    """Deterministic accountable ownership outcome or named supervisor escalation."""

    model_config = ConfigDict(extra="forbid")

    selected_owner_id: str | None = None
    prior_owner_id: str | None = None
    prior_owner_excluded: bool = False
    retained_prior_owner: bool = False
    escalated_to_supervisor_queue: bool = False
    escalated_supervisor_queue: str | None = None
    outcome_code: ReassignmentOutcomeCode
    excluded_reasons: dict[str, str] = Field(default_factory=dict)
    rationale: str


def _evaluate_candidate_ineligibility(
    cand: RosterOfficerCandidate,
    *,
    department_id: str,
    area_id: str,
) -> str | None:
    if not cand.is_active:
        return "INACTIVE"
    if cand.expired:
        return "EXPIRED_TARGET"
    if cand.role not in {"officer", "supervisor", "admin"}:
        return "INELIGIBLE_ROLE"
    if cand.department_id != department_id or cand.area_id != area_id:
        return "OUT_OF_SCOPE"
    if cand.conflicted:
        return cand.conflict_reason or "CONFLICTED_OWNER"
    return None


def select_reassignment_target(
    *,
    prior_owner_id: str | None,
    department_id: str,
    area_id: str,
    roster: list[RosterOfficerCandidate],
    is_verified_failed_repair: bool = True,
    escalated_supervisor_queue: str | None = None,
) -> ReassignmentSelectionResult:
    """Prefer clean in-scope officer on failed repair, retain sole clean prior, else escalate."""
    excluded_reasons: dict[str, str] = {}
    eligible_alternatives: list[RosterOfficerCandidate] = []
    eligible_prior: RosterOfficerCandidate | None = None

    for cand in roster:
        rejection = _evaluate_candidate_ineligibility(
            cand, department_id=department_id, area_id=area_id
        )
        if rejection is not None:
            excluded_reasons[cand.officer_id] = rejection
            continue
        if prior_owner_id is not None and cand.officer_id == prior_owner_id:
            eligible_prior = cand
        else:
            eligible_alternatives.append(cand)

    if eligible_alternatives and (is_verified_failed_repair or eligible_prior is None):
        eligible_alternatives.sort(key=lambda c: (c.open_workload, c.officer_id))
        chosen = eligible_alternatives[0]
        if prior_owner_id is not None and prior_owner_id not in excluded_reasons:
            excluded_reasons[prior_owner_id] = "PREFERRED_ALTERNATIVE_ON_FAILED_REPAIR"
        return ReassignmentSelectionResult(
            selected_owner_id=chosen.officer_id,
            prior_owner_id=prior_owner_id,
            prior_owner_excluded=prior_owner_id is not None,
            retained_prior_owner=False,
            escalated_to_supervisor_queue=False,
            escalated_supervisor_queue=None,
            outcome_code="REASSIGNED_ALTERNATIVE_OFFICER",
            excluded_reasons=excluded_reasons,
            rationale=(
                f"Assigned active in-scope alternative officer {chosen.officer_id} "
                f"(workload={chosen.open_workload})."
            ),
        )

    # X29: No valid alternative; retain prior officer only if active, unexpired, unconflicted
    if eligible_prior is not None:
        return ReassignmentSelectionResult(
            selected_owner_id=eligible_prior.officer_id,
            prior_owner_id=prior_owner_id,
            prior_owner_excluded=False,
            retained_prior_owner=True,
            escalated_to_supervisor_queue=False,
            escalated_supervisor_queue=None,
            outcome_code="RETAINED_SINGLE_ELIGIBLE_PRIOR_OFFICER",
            excluded_reasons=excluded_reasons,
            rationale=(
                f"No non-conflicted alternative in {department_id}/{area_id}; "
                f"retained eligible prior officer {eligible_prior.officer_id} "
                "with full accountability history."
            ),
        )

    queue_name = escalated_supervisor_queue or f"supervisor-queue:{department_id}:{area_id}"
    return ReassignmentSelectionResult(
        selected_owner_id=None,
        prior_owner_id=prior_owner_id,
        prior_owner_excluded=prior_owner_id is not None,
        retained_prior_owner=False,
        escalated_to_supervisor_queue=True,
        escalated_supervisor_queue=queue_name,
        outcome_code="ESCALATED_UNSTAFFED_QUEUE",
        excluded_reasons=excluded_reasons,
        rationale=(
            "No active unconflicted officer available in scope; escalated to named "
            f"supervisor queue '{queue_name}'."
        ),
    )
