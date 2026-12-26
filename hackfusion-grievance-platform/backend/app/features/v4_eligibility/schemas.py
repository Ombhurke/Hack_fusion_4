"""Schemas for A05 22-column import, directory review, eligibility & cutover."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ._contracts_bridge import (
    C2CaseTaskPacket,
    C2ContractorRecord,
    ContractorEligibilityOutcome,
    TeamAvailability,
)

EnvironmentScope = Literal["demo", "staging", "production"]


class DispatchBlockedError(RuntimeError):
    """Raised when pre-dispatch revalidation detects revoked, expired, or changed scope."""


class DirectoryImportErrorDetail(BaseModel):
    """Structured error pointing custodian to exact sheet, row, field, and correction."""

    model_config = ConfigDict(extra="forbid")

    sheet: str
    row: int
    field: str
    code: str
    correction: str


class DirectoryVersionDiff(BaseModel):
    """Admin review summary before atomically publishing a directory batch."""

    model_config = ConfigDict(extra="forbid")

    additions: list[str] = Field(default_factory=list)
    coverage_changes: list[str] = Field(default_factory=list)
    contact_changes: list[str] = Field(default_factory=list)
    missing_rows: list[str] = Field(default_factory=list)
    expiring_soon: list[str] = Field(default_factory=list)
    requires_missing_row_decision: bool = False


class StagedDirectoryBatch(BaseModel):
    """Staged 22-column batch awaiting second-reviewer verification."""

    model_config = ConfigDict(extra="forbid")

    batch_sha256: str
    department_scope: str
    environment_scope: EnvironmentScope
    directory_version: str
    status: Literal["STAGED", "REVIEWED", "PUBLISHED", "ROLLED_BACK", "REJECTED"]
    row_count: int
    valid_count: int
    error_count: int
    errors: list[DirectoryImportErrorDetail] = Field(default_factory=list)
    shared_email_warnings: list[str] = Field(default_factory=list)
    diff: DirectoryVersionDiff = Field(default_factory=DirectoryVersionDiff)
    records: list[C2ContractorRecord] = Field(default_factory=list)
    replayed_duplicate_batch: bool = False


class ExclusionReasonRecord(BaseModel):
    """Auditable exclusion reason with source version for every filtered contractor."""

    model_config = ConfigDict(extra="forbid")

    contractor_id: str
    contract_id: str
    contact_version: str
    source_ref: str
    directory_version: str
    reason_codes: list[str] = Field(default_factory=list)


class EligibleContractorCard(BaseModel):
    """UI/assistant-safe contractor eligibility card with masked email outside dispatch."""

    model_config = ConfigDict(extra="forbid")

    contractor_id: str
    contract_id: str
    full_name: str
    designation: str
    field_team: str
    equipment: str
    owner_id: str
    authority_ref: str
    contact_version: str
    source_ref: str
    directory_version: str
    valid_to: date
    availability: TeamAvailability
    max_jobs: int | None = None
    active_jobs: int | None = None
    spare_capacity: int | None = None
    workload_as_of: date
    masked_email: str
    is_internal_crew: bool = False
    ranking_tie_break_note: str


class ManualRoutingTaskSpec(BaseModel):
    """Created whenever zero eligible contractors exist or live directory is unavailable."""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    case_id: str
    department_id: str
    zone_or_ward: str
    work_code: str
    reason_code: str
    reason_detail: str
    created_at: datetime


class EligibilityLookupResult(BaseModel):
    """Complete A05 lookup result, snapshot, exclusions, and C2 emission."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    tracking_ref: str
    epoch: int
    environment_scope: EnvironmentScope
    directory_version: str
    snapshot_token: str
    municipality_code: str
    department_id: str
    zone_or_ward: str
    work_code: str
    expected_owner_id: str | None = None
    outcome: ContractorEligibilityOutcome
    eligible_cards: list[EligibleContractorCard] = Field(default_factory=list)
    eligible_records: list[C2ContractorRecord] = Field(default_factory=list)
    exclusions: list[ExclusionReasonRecord] = Field(default_factory=list)
    manual_routing_task: ManualRoutingTaskSpec | None = None
    selection_required_among_ties: bool = False
    c2_packet: C2CaseTaskPacket
    checked_as_of: date


class PreDispatchRevalidationResult(BaseModel):
    """Immediate pre-dispatch verification proving scope/recipient/authority still hold."""

    model_config = ConfigDict(extra="forbid")

    valid: bool
    blocked_reasons: list[str] = Field(default_factory=list)
    contractor_id: str
    directory_version: str
    contact_version: str
    must_reroute_manual: bool = False


class CutoverRehearsalReport(BaseModel):
    """Dry-run & activation reconciliation report required by Playbook page 35."""

    model_config = ConfigDict(extra="forbid")

    environment_scope: EnvironmentScope
    directory_version: str
    total_records: int
    valid_records: int
    rejected_count: int
    demo_contamination_blocked: int
    uncovered_wards: list[str] = Field(default_factory=list)
    audit_entries: list[dict[str, Any]] = Field(default_factory=list)
    rollback_tested_version: str | None = None
