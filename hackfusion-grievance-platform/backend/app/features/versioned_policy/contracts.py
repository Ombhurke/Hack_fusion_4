"""Immutable typed contracts for Dev A policy authority, simulator, and incident boundary.

Shared contract layer consumed by Dev B (execution/comms) and Dev C (manager/city).
Strictly deterministic: AI proposes category/place, this contract carries authoritative
policy decisions, provenance, hashes, version fences, and sanitized event envelopes.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

POLICY_SCHEMA_VERSION = "1.0.0"

PolicyDecisionStatus = Literal[
    "RESOLVED",
    "NEEDS_CLARIFICATION",
    "INVALID_CATEGORY",
    "OUT_OF_SCOPE",
]

EvidenceMode = Literal["before_after", "officer_note"]
PriorityLevel = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
IncidentLinkDecision = Literal["CONFIRMED_SHARED", "REVIEW_AMBIGUOUS", "SEPARATE", "DEPENDENCY"]


def compute_snapshot_id(version_tag: str, manifest_sha256: str) -> str:
    """Return a deterministic immutable snapshot identifier from version + manifest hash."""
    clean_tag = "".join(ch for ch in version_tag.strip().upper() if ch.isalnum() or ch in "-_")
    digest_prefix = manifest_sha256.strip().lower()[:12]
    if not clean_tag or len(digest_prefix) < 12:
        raise ValueError("version_tag and at least 12 hex chars of manifest_sha256 are required.")
    return f"pol_{clean_tag}_{digest_prefix}"


class PolicyProvenance(BaseModel):
    """Source lineage for an immutable policy snapshot."""

    model_config = ConfigDict(frozen=True)

    source_dir: str
    manifest_sha256: str = Field(..., min_length=12)
    file_sha256s: dict[str, str] = Field(default_factory=dict)
    source_kind: Literal["baseline_v1_csv", "policy_update_snapshot"] = "policy_update_snapshot"
    recorded_at: datetime | None = None


class PolicySnapshotDescriptor(BaseModel):
    """Immutable descriptor of a validated V1-V4 policy snapshot."""

    model_config = ConfigDict(frozen=True)

    snapshot_id: str
    version_tag: str
    manifest_sha256: str
    department_count: int = Field(..., ge=1)
    category_count: int = Field(..., ge=1)
    field_count: int = Field(default=0, ge=0)
    local_rule_count: int = Field(default=0, ge=0)
    historical_count: int = Field(default=0, ge=0)
    is_active: bool = False
    schema_version: str = POLICY_SCHEMA_VERSION
    provenance: PolicyProvenance


class EffectivePolicyDecision(BaseModel):
    """Typed deterministic policy evaluation result consumed by Dev B and Dev C."""

    model_config = ConfigDict(frozen=True)

    snapshot_id: str
    policy_version: str
    decision_status: PolicyDecisionStatus
    category_id: str
    category_name: str | None = None
    subcategory: str | None = None
    responsible_department_id: str | None = None
    department_name: str | None = None
    mock_webhook_id: str | None = None
    taluka_name: str | None = None
    submitted_date: date | None = None
    sla_days: int | None = Field(default=None, ge=1)
    due_date: date | None = None
    default_priority: PriorityLevel | None = None
    local_rule_applied: bool = False
    local_rule_require_review: bool = False
    sensitive: bool = False
    identity_hiding: bool = False
    auto_resolution_allowed: bool = False
    requires_human_review: bool = True
    required_fields: tuple[str, ...] = ()
    missing_or_invalid_fields: tuple[str, ...] = ()
    evidence_mode: EvidenceMode | None = None
    escalation_supervisor_hours: int = Field(default=24, ge=1)
    escalation_senior_hours: int = Field(default=12, ge=1)
    reason_codes: tuple[str, ...] = ()
    explanation: str = ""

    @model_validator(mode="after")
    def _enforce_protection_invariants(self) -> EffectivePolicyDecision:
        if (self.sensitive or self.identity_hiding) and self.auto_resolution_allowed:
            raise ValueError(
                "Policy invariant violated: sensitive or identity_hiding categories "
                "cannot permit auto_resolution_allowed=True."
            )
        if (self.sensitive or self.identity_hiding) and not self.requires_human_review:
            raise ValueError(
                "Policy invariant violated: protected categories must require human review."
            )
        if self.local_rule_require_review and self.auto_resolution_allowed:
            raise ValueError(
                "Policy invariant violated: local require_review=True cannot allow auto resolution."
            )
        return self


class PolicyDiffEntry(BaseModel):
    """Single category or category-taluka rule difference between two policy snapshots."""

    model_config = ConfigDict(frozen=True)

    category_id: str
    taluka_name: str | None = None
    change_type: Literal["ADDED", "REMOVED", "MODIFIED"]
    changed_fields: tuple[str, ...] = ()
    before: dict[str, Any] = Field(default_factory=dict)
    after: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""


class PolicyImpactSimulationResult(BaseModel):
    """Read-only deterministic dry-run impact simulation result (zero DB/provider side effects)."""

    model_config = ConfigDict(frozen=True)

    from_snapshot_id: str
    from_version: str
    to_snapshot_id: str
    to_version: str
    dry_run: bool = True
    diff_entries: tuple[PolicyDiffEntry, ...] = ()
    cases_evaluated: int = Field(default=0, ge=0)
    routes_changed: int = Field(default=0, ge=0)
    deadlines_changed: int = Field(default=0, ge=0)
    review_requirements_changed: int = Field(default=0, ge=0)
    required_fields_changed: int = Field(default=0, ge=0)
    overdue_after_change: int = Field(default=0, ge=0)
    sample_impacts: tuple[dict[str, Any], ...] = ()
    warnings: tuple[str, ...] = ()


class PolicyActivatedEvent(BaseModel):
    """Minimum event envelope (PDF p. 11) emitted when an approved policy snapshot activates."""

    model_config = ConfigDict(frozen=True)

    event_id: str
    event_type: Literal["PolicyActivated"] = "PolicyActivated"
    schema_version: str = POLICY_SCHEMA_VERSION
    aggregate_id: str
    snapshot_id: str
    policy_version: str
    previous_policy_version: str | None = None
    occurred_at: datetime
    recorded_at: datetime
    correlation_key: str
    source_scope: str = "dev_a.versioned_policy"
    sanitized_outcome: dict[str, Any] = Field(default_factory=dict)
    permitted_next_action: str = "reevaluate_open_cases"


class IncidentSnapshot(BaseModel):
    """Frozen sanitized incident membership read contract for Dev B and Dev C."""

    model_config = ConfigDict(frozen=True)

    incident_id: str
    decision: IncidentLinkDecision
    category_id: str
    department_id: str
    taluka_name: str
    member_case_refs: tuple[str, ...] = ()
    member_count: int = Field(default=0, ge=0)
    policy_version: str
    is_sensitive_redacted: bool = False
    reason_codes: tuple[str, ...] = ()
    updated_at: datetime
