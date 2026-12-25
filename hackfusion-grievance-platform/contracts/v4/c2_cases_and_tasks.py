"""C2 Case Facts, Work Orders, Dependencies, and 22-Column Contractor Eligibility Contract."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import Field

from contracts.v4.common import (
    V4_CONTRACT_VERSION,
    ContractRejectionError,
    ForwardCompatibleV4Model,
    StrictV4Model,
)

RiskLevel = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
ContractRecordStatus = Literal["ACTIVE", "SUSPENDED", "INACTIVE"]
TeamAvailability = Literal["AVAILABLE", "UNAVAILABLE", "UNKNOWN"]
ContractorEligibilityOutcome = Literal["ELIGIBLE", "REJECTED", "NO_MATCH_MANUAL_TASK"]


class C2RequiredTaskSpec(StrictV4Model):
    """Directed acyclic task node owned by A06 with rubric and predecessor links."""

    task_id: str = Field(min_length=2, max_length=64)
    title: str = Field(min_length=2, max_length=200)
    work_code: str = Field(min_length=2, max_length=64)
    owning_officer_id: str = Field(min_length=2, max_length=128)
    responsible_party_id: str | None = Field(default=None, max_length=128)
    rubric_id: str = Field(min_length=2, max_length=64)
    due_at: datetime
    depends_on_task_ids: list[str] = Field(default_factory=list, max_length=12)
    mandatory: bool = True
    prerequisite_revisions: dict[str, int] = Field(default_factory=dict)


class C2ContractorRecord(StrictV4Model):
    """22-column contractor eligibility record (A-V, LokSuno_Contractors_Template)."""

    full_name: str = Field(min_length=1, max_length=160)
    email: str = Field(min_length=3, max_length=160)
    designation: str = Field(min_length=1, max_length=120)
    field_team: str = Field(min_length=1, max_length=120)
    responsibilities: str = Field(min_length=1, max_length=120)
    jurisdiction_label: str = Field(min_length=1, max_length=120)
    zone_or_ward: str = Field(min_length=1, max_length=64)
    contractor_id: str = Field(min_length=1, max_length=64)
    department_id: str = Field(min_length=1, max_length=64)
    contract_id: str = Field(min_length=1, max_length=64)
    valid_from: date
    valid_to: date
    status: ContractRecordStatus
    availability: TeamAvailability
    max_jobs: int | None = Field(default=None, ge=0)
    active_jobs: int | None = Field(default=None, ge=0)
    equipment: str = Field(min_length=1, max_length=120)
    owner_id: str = Field(min_length=1, max_length=64)
    authority_ref: str = Field(min_length=1, max_length=120)
    contact_version: str = Field(min_length=1, max_length=32)
    source_ref: str = Field(min_length=1, max_length=120)
    workload_as_of: date


class C2CaseTaskPacket(StrictV4Model):
    """Canonical C2 packet emitted by A03-A06 and verified by B02/B05/A07."""

    contract_version: str = Field(default=V4_CONTRACT_VERSION)
    packet_id: str = Field(min_length=4, max_length=128)
    case_id: str = Field(min_length=4, max_length=128)
    tracking_ref: str = Field(min_length=4, max_length=64)
    epoch: int = Field(ge=1)
    department_id: str = Field(min_length=2, max_length=64)
    asset_or_zone: str = Field(min_length=2, max_length=160)
    scope_jurisdiction: str = Field(min_length=2, max_length=120)
    risk_level: RiskLevel
    owner_id: str = Field(min_length=2, max_length=128)
    required_tasks: list[C2RequiredTaskSpec] = Field(default_factory=list)
    due_at: datetime
    proof_requirements: list[str] = Field(default_factory=list)
    exclusions: list[str] = Field(default_factory=list)
    is_sensitive: bool = False
    identity_hiding: bool = False
    eligible_contractors: list[C2ContractorRecord] = Field(default_factory=list)
    eligibility_outcome: ContractorEligibilityOutcome = "ELIGIBLE"
    rejection_reasons: list[str] = Field(default_factory=list)


class C2PacketConsumerCompat(ForwardCompatibleV4Model):
    """Forward-compatible consumer adapter for C2 payloads."""

    packet_id: str
    contract_version: str
    case_id: str
    department_id: str
    asset_or_zone: str
    scope_jurisdiction: str
    risk_level: RiskLevel
    owner_id: str
    due_at: datetime


def validate_c2_task_dag(tasks: list[C2RequiredTaskSpec]) -> None:
    """Reject cycles or missing dependency targets deterministically (A06)."""
    task_ids = {t.task_id for t in tasks}
    for t in tasks:
        for dep in t.depends_on_task_ids:
            if dep not in task_ids:
                raise ContractRejectionError(
                    "PREREQUISITE_NOT_MET",
                    f"Task '{t.task_id}' depends on missing prerequisite '{dep}'.",
                )
    visiting: set[str] = set()
    visited: set[str] = set()
    deps_map = {t.task_id: t.depends_on_task_ids for t in tasks}

    def dfs(node: str) -> None:
        if node in visited:
            return
        if node in visiting:
            raise ContractRejectionError(
                "DEPENDENCY_CYCLE_DETECTED",
                f"Cycle detected involving task '{node}'.",
            )
        visiting.add(node)
        for dep in deps_map.get(node, ()):
            dfs(dep)
        visiting.remove(node)
        visited.add(node)

    for tid in task_ids:
        dfs(tid)


def evaluate_contractor_eligibility(
    record: C2ContractorRecord,
    *,
    department_id: str,
    jurisdiction_label: str,
    zone_or_ward: str,
    work_code: str,
    as_of_date: date,
) -> tuple[bool, list[str]]:
    """Deterministic server eligibility check per Playbook pages 31-34."""
    reasons: list[str] = []
    if record.department_id != department_id:
        reasons.append("WRONG_DEPARTMENT")
    if record.jurisdiction_label != jurisdiction_label or record.zone_or_ward != zone_or_ward:
        reasons.append("WRONG_WARD_OR_JURISDICTION")
    if record.responsibilities != work_code:
        reasons.append("WRONG_WORK_CODE")
    if record.status != "ACTIVE":
        reasons.append(f"CONTRACT_{record.status}")
    if record.valid_from > as_of_date:
        reasons.append("CONTRACT_NOT_STARTED")
    if record.valid_to < as_of_date:
        reasons.append("CONTRACT_EXPIRED")
    if record.availability != "AVAILABLE":
        reasons.append(f"TEAM_{record.availability}")
    if record.max_jobs is None or record.active_jobs is None:
        reasons.append("CAPACITY_UNKNOWN")
    elif record.active_jobs >= record.max_jobs:
        reasons.append("NO_SPARE_CAPACITY")
    if not record.email or "@" not in record.email:
        reasons.append("MISSING_VALID_EMAIL")
    return (len(reasons) == 0), reasons
