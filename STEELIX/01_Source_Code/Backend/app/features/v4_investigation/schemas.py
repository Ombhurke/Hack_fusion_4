"""Typed schemas for v4 Investigation and Ownership (Ticket A03)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ._contracts_bridge import (
    C1EventEnvelope,
    C2CaseTaskPacket,
    C3ProofAssessmentPacket,
    RiskLevel,
)

IntakeRoutingDecision = Literal[
    "IMMEDIATE_HUMAN_QUEUE",
    "NEEDS_CLARIFICATION",
    "INVESTIGATED_READY",
]
FanoutBranchName = Literal[
    "evidence",
    "historical_outcomes",
    "sops",
    "local_advisories",
    "related_incidents",
    "ownership",
]
BranchReadStatus = Literal[
    "SUCCEEDED",
    "UNAVAILABLE",
    "TIMED_OUT",
    "STALE",
    "CONFLICT",
    "REDACTED_SKIPPED",
    "MISSING_INPUT",
]
LocationStatus = Literal["RESOLVED", "COARSE_ONLY", "MISSING", "CONTRADICTORY"]


class ServiceZoneRecord(BaseModel):
    """Approved service-zone / asset ownership record used by A03 location & owner resolver."""

    model_config = ConfigDict(extra="forbid")

    zone_id: str = Field(min_length=2, max_length=64)
    jurisdiction_code: str = Field(min_length=2, max_length=64)
    ward_or_locality: str = Field(min_length=2, max_length=120)
    department_code: str = Field(min_length=2, max_length=64)
    owner_id: str = Field(min_length=2, max_length=128)
    asset_ids: list[str] = Field(default_factory=list)
    landmarks: list[str] = Field(default_factory=list)
    min_lat: float | None = None
    max_lat: float | None = None
    min_lon: float | None = None
    max_lon: float | None = None
    max_accuracy_meters: float = 150.0


class ContradictionRecord(BaseModel):
    """Explicit contradiction surfaced during investigation (never silently swallowed)."""

    model_config = ConfigDict(extra="forbid")

    code: str
    field: str
    summary: str
    sources: list[str] = Field(default_factory=list)
    blocking: bool = True


class UnknownRecord(BaseModel):
    """Explicit missing fact, stale source, or unavailable retrieval item."""

    model_config = ConfigDict(extra="forbid")

    code: str
    field: str
    summary: str
    question: str | None = None
    blocking: bool = False


class BranchReadResult(BaseModel):
    """Explicit outcome from one bounded read fan-out branch."""

    model_config = ConfigDict(extra="forbid")

    branch: FanoutBranchName
    status: BranchReadStatus
    facts: dict[str, Any] = Field(default_factory=dict)
    source_references: list[str] = Field(default_factory=list)
    conflicts: list[ContradictionRecord] = Field(default_factory=list)
    missing_proof: list[str] = Field(default_factory=list)
    latency_ms: float = Field(default=0.0, ge=0.0)
    cost_units: float = Field(default=0.0, ge=0.0)
    stale_detected: bool = False
    error_code: str | None = None


class PermittedGeoResolution(BaseModel):
    """Permitted coordinate, landmark, asset, and jurisdiction resolution without guessing GPS."""

    model_config = ConfigDict(extra="forbid")

    status: LocationStatus
    jurisdiction_code: str | None = None
    taluka: str | None = None
    locality: str | None = None
    ward_or_zone: str | None = None
    landmark: str | None = None
    asset_id: str | None = None
    gps_permitted: bool = False
    gps_lat: float | None = None
    gps_lon: float | None = None
    gps_accuracy_meters: float | None = None
    assumed_gps_avoided: bool = True
    matched_owner_ids: list[str] = Field(default_factory=list)
    missing_context_prompt: str | None = None


class CivicImpactCandidate(BaseModel):
    """Non-binding candidate evaluation for civic_impact branch logic (never auto-promoted)."""

    model_config = ConfigDict(extra="forbid")

    evaluated_as_candidate_only: Literal[True] = True
    promoted: Literal[False] = False
    candidate_score: float = Field(ge=0.0, le=1.0)
    candidate_band: Literal["LOW", "MODERATE", "ELEVATED", "SEVERE"]
    severity_signals: list[str] = Field(default_factory=list)
    impact_basis: str


class DelayRiskAssessment(BaseModel):
    """Delay forecast using verified priority + category SLA + historical duration evidence."""

    model_config = ConfigDict(extra="forbid")

    verified_priority: RiskLevel
    sla_days: int = Field(ge=1)
    sla_due_at: datetime
    historical_avg_days: float | None = None
    historical_sample_count: int = 0
    potential_delay_flagged: bool = False
    delay_reason: str | None = None
    schedule_only_restoration_inferred: Literal[False] = False


class InvestigationIntakeInput(BaseModel):
    """Canonical post-intake input accepted by A03 InvestigationOrchestrator."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=4, max_length=128)
    tracking_ref: str = Field(min_length=4, max_length=64)
    epoch: int = Field(default=1, ge=1)
    idempotency_key: str = Field(min_length=4, max_length=200)
    title: str = Field(min_length=2, max_length=300)
    description: str = Field(min_length=2, max_length=4000)
    category_id: str = Field(min_length=2, max_length=64)
    department_code: str = Field(min_length=2, max_length=64)
    sla_days: int = Field(default=5, ge=1, le=90)
    canonical_sla_due_at: datetime | None = None
    category_priority: RiskLevel = "MEDIUM"
    auto_resolution_allowed: bool = False
    is_urgent: bool = False
    is_sensitive: bool = False
    identity_hiding: bool = False
    preferred_language: Literal["en", "hi", "mr"] = "en"
    jurisdiction_code: str | None = None
    taluka: str | None = None
    locality: str | None = None
    landmark: str | None = None
    asset_id: str | None = None
    permitted_lat: float | None = None
    permitted_lon: float | None = None
    gps_accuracy_meters: float | None = None
    gps_consent: bool = False
    has_photo: bool = False
    c3_proof: C3ProofAssessmentPacket | None = None
    c1_event: C1EventEnvelope | None = None
    reported_complaint_count: int = Field(default=1, ge=1)
    supply_schedule_active: bool = False
    incident_id: str | None = None


class InvestigationResult(BaseModel):
    """Complete A03 investigation outcome, emitted C2 packet, and typed blockers."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    epoch: int
    idempotency_key: str
    intake_routing: IntakeRoutingDecision
    human_queue_reason: str | None = None
    next_permitted_action: str
    recommended_due_at: datetime
    risk_level: RiskLevel
    risk_basis: str
    geo_resolution: PermittedGeoResolution
    civic_impact_candidate: CivicImpactCandidate
    delay_risk: DelayRiskAssessment
    fanout_results: list[BranchReadResult] = Field(default_factory=list)
    contradictions: list[ContradictionRecord] = Field(default_factory=list)
    unknowns: list[UnknownRecord] = Field(default_factory=list)
    missing_context_prompt: str | None = None
    sanitized_external_queries: list[str] = Field(default_factory=list)
    c2_packet: C2CaseTaskPacket
    idempotent_reused: bool = False
