"""Schemas and fail-closed errors for A04 Shared Incident Coordination."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

IncidentProjectionState = Literal[
    "INVESTIGATION",
    "ACTIVE_WORK",
    "RESTORATION_REPORTED",
    "VERIFYING",
    "PARTIAL",
    "VERIFIED",
    "FAILED",
    "UNCERTAIN",
    "RECURRENCE",
]
IncidentLinkStatus = Literal["PROPOSED_REVIEW", "LINKED", "UNLINKED", "SPLIT", "DISPUTED"]
CandidateLinkClassification = Literal[
    "EXACT_SHARED_MATCH",
    "AMBIGUOUS_REVIEW_REQUIRED",
    "NEAR_MATCH_SEPARATE",
    "UNRELATED",
]
TaskExecutionState = Literal[
    "PLANNED",
    "ACTIVE",
    "RESTORATION_REPORTED",
    "VERIFYING",
    "PARTIAL",
    "VERIFIED",
    "FAILED",
    "UNCERTAIN",
    "CANCELLED",
]
AudienceScope = Literal[
    "citizen_owner",
    "department_staff",
    "supervisor_metadata_only",
    "restricted",
]


class AggregateMutationBlockedError(RuntimeError):
    """Raised whenever an aggregate incident action tries to close or reopen individual cases."""


class CrossDepartmentVisibilityError(RuntimeError):
    """Raised if cross-department access attempts unapproved internal task fields."""


class IncidentReportCandidate(BaseModel):
    """Post-A03 case candidate evaluated for shared incident matching and coordination."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=4, max_length=128)
    tracking_ref: str = Field(min_length=4, max_length=64)
    department_code: str = Field(min_length=2, max_length=64)
    category_id: str = Field(min_length=2, max_length=64)
    jurisdiction_code: str | None = None
    locality: str | None = None
    asset_id: str | None = None
    segment_key: str | None = None
    service_topology_key: str | None = None
    work_code: str = "REPAIR_WORK"
    owner_id: str = "officer-default"
    title: str = Field(min_length=2, max_length=300)
    description: str = Field(min_length=2, max_length=4000)
    lat: float | None = None
    lon: float | None = None
    gps_accuracy_meters: float | None = None
    occurred_at: datetime
    case_due_at: datetime
    is_sensitive: bool = False
    identity_hiding: bool = False
    image_similarity: float | None = Field(default=None, ge=0.0, le=1.0)
    independent_status: str = "OPEN"


class CandidateMatchExplanation(BaseModel):
    """Structural-first candidate comparison with near-match explanation."""

    model_config = ConfigDict(extra="forbid")

    source_case_id: str
    target_case_id: str
    same_department: bool
    same_category: bool
    asset_match: bool
    segment_match: bool
    topology_match: bool
    time_window_hours: float
    distance_meters: float | None = None
    semantic_similarity: float
    image_similarity: float | None = None
    classification: CandidateLinkClassification
    requires_review: bool
    signals: list[str] = Field(default_factory=list)
    explanation: str


class LinkedCaseProjection(BaseModel):
    """Per-case link preserving independent references, audiences, proof access & deadlines."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    tracking_ref: str
    department_code: str
    audience_scope: AudienceScope
    proof_access_scope: str
    case_due_at: datetime
    link_status: IncidentLinkStatus
    link_reason: str
    match_signals: list[str] = Field(default_factory=list)
    independent_case_status: str
    dissent_recorded: bool = False
    failure_segment: str | None = None
    is_sensitive: bool = False
    identity_hiding: bool = False


class DepartmentalIncidentTask(BaseModel):
    """Separate department task avoiding premature shared locks across unrelated teams."""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    incident_id: str
    department_code: str
    owning_officer_id: str
    work_code: str
    task_status: TaskExecutionState = "PLANNED"
    affected_segment: str | None = None
    shared_metadata: dict[str, Any] = Field(default_factory=dict)
    supervisor_approved_metadata: bool = False


class IncidentRecordView(BaseModel):
    """Authoritative incident aggregate snapshot published by A04."""

    model_config = ConfigDict(extra="forbid")

    incident_id: str
    scope_revision: int = Field(ge=1)
    lead_department_code: str
    lead_owner_id: str
    authority_ref: str
    asset_id: str | None = None
    segment_key: str | None = None
    service_topology_key: str | None = None
    category_id: str
    jurisdiction_code: str | None = None
    projection_state: IncidentProjectionState
    review_required: bool = False
    merge_rationale: str
    affected_scope: dict[str, Any] = Field(default_factory=dict)
    linked_cases: list[LinkedCaseProjection] = Field(default_factory=list)
    tasks: list[DepartmentalIncidentTask] = Field(default_factory=list)
    authorized_cohort_refs: list[str] = Field(default_factory=list)
    failed_segments: list[str] = Field(default_factory=list)
    localized_dissent_count: int = 0
    lat: float | None = None
    lon: float | None = None


class IncidentMapFeature(BaseModel):
    """Accessible map marker item exported for UI/v4-incidents."""

    model_config = ConfigDict(extra="forbid")

    incident_id: str
    scope_revision: int
    title: str
    department_code: str
    lead_owner_id: str
    projection_state: IncidentProjectionState
    lat: float | None = None
    lon: float | None = None
    coordinates_visible: bool = False
    merge_rationale: str
    affected_scope_label: str
    linked_case_count: int
    failed_segments: list[str] = Field(default_factory=list)
    per_task_statuses: list[dict[str, Any]] = Field(default_factory=list)
    authorized_actions: list[str] = Field(default_factory=list)
    suppressed_from_public: bool = False


class MapAndListProjection(BaseModel):
    """Accessible combined map + equivalent list output with privacy cohort suppression."""

    model_config = ConfigDict(extra="forbid")

    viewer_role: str
    viewer_department_code: str | None = None
    map_features: list[IncidentMapFeature] = Field(default_factory=list)
    list_items: list[IncidentMapFeature] = Field(default_factory=list)
    suppressed_groups_count: int = 0
    suppression_notice: str | None = None
