"""Strict Pydantic v2 schemas for Officer Predictive Intelligence APIs & Agent tools."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SourceKind = Literal["SYNTHETIC_DEMO", "LIVE_OPERATIONAL"]
RiskBand = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL", "UNAVAILABLE"]
DemandStatus = Literal["INSUFFICIENT_DATA", "DESCRIPTIVE_ONLY", "FORECAST_AVAILABLE"]


class PolicyGateSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    is_sensitive: bool = False
    identity_hiding: bool = False
    auto_resolution_allowed: bool = True
    human_review_required: bool = True
    auto_close_allowed: Literal[False] = False
    policy_gate_reasons: list[str] = Field(default_factory=list)


class PredictionRecord(BaseModel):
    """Contract matching Section 8 of the Predictive Intelligence implementation brief."""

    model_config = ConfigDict(frozen=True)

    subject_ref: str
    prediction_type: str = "sla_breach_probability"
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    risk_band: RiskBand = "UNAVAILABLE"
    source_kind: SourceKind = "SYNTHETIC_DEMO"
    model_name: str = "sla_breach_classifier"
    model_version: str = "unavailable"
    label_version: str = "calendar_days_approx_v1"
    policy_version: str | None = None
    feature_schema_version: str = "1"
    generated_at: str
    as_of: str
    sample_size: int = 0
    is_calibrated: bool = False
    enabled_for_production: Literal[False] = False
    explanation_factors: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    human_review_required: bool = True
    policy_gate_reasons: list[str] = Field(default_factory=list)
    recommendation: str = "Review case facts and current blocker with an authorized officer."
    caveat: str = (
        "Experimental SYNTHETIC_DEMO probability estimate only; not a live SLA clock, "
        "not proof of breach, and not authorized for operational auto-actions."
    )


class CaseRiskResponse(BaseModel):
    """Combined read-only view separating official SLA state from experimental ML risk."""

    model_config = ConfigDict(frozen=True)

    grievance_ref: str
    grievance_id: str | None = None
    department_code: str | None = None
    category_id: str | None = None
    canonical_status: str | None = None
    as_of: str
    advisory_only: Literal[True] = True
    deterministic_sla: dict[str, Any] = Field(default_factory=dict)
    ml_prediction: PredictionRecord | None = None
    ml_status: str = "UNAVAILABLE"
    policy_gate: PolicyGateSummary


class HotspotItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_kind: SourceKind
    department_code: str
    category_id: str
    taluka: str
    locality: str
    window_days: int
    reported_count: int = Field(ge=0)
    distinct_incident_count: int = Field(ge=0)
    overdue_count: int = Field(ge=0)
    recurrence_type: Literal[
        "repeat_pattern_candidate",
        "multi_report_same_window",
        "insufficient_asset_key",
    ] = "insufficient_asset_key"
    evidence_case_refs: list[str] = Field(default_factory=list)
    suppression_state: Literal["visible", "suppressed_small_group"] = "visible"
    confidence_note: str
    advisory_only: Literal[True] = True


class HotspotsResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_kind: SourceKind
    department_code: str | None = None
    category_id: str | None = None
    geography_scope: str = "authorized_scope"
    window_days: int
    min_cell_threshold: int
    suppressed_bucket_count: int = 0
    total_records_considered: int = 0
    sensitive_records_excluded: int = 0
    as_of: str
    hotspots: list[HotspotItem] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class WeeklyVolumePoint(BaseModel):
    model_config = ConfigDict(frozen=True)

    week_start: str
    count: int = Field(ge=0)


class DepartmentDemandResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_kind: SourceKind
    department_code: str
    geography_scope: str = "department_all"
    horizon_days: int = Field(ge=1, le=90)
    status: DemandStatus = "INSUFFICIENT_DATA"
    forecast_supported: bool = False
    observed_record_count: int = 0
    complete_weeks_observed: int = 0
    min_weeks_required: int = 12
    min_records_required: int = 100
    weekly_history: list[WeeklyVolumePoint] = Field(default_factory=list)
    live_open_backlog_count: int | None = None
    model_version: str = "demand-rule-insufficient-data-v1"
    as_of: str
    explanation: str
    limitations: list[str] = Field(default_factory=list)


class PreventiveRecommendationItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    recommendation_id: str
    source_kind: SourceKind
    department_code: str
    category_id: str
    taluka: str
    locality: str
    recommendation_type: Literal[
        "preventive_inspection_candidate",
        "recurrence_root_cause_check",
        "sla_backlog_review",
    ]
    confidence_level: Literal["LOW", "MODERATE"] = "LOW"
    evidence_case_refs: list[str] = Field(default_factory=list)
    reported_count: int = 0
    distinct_incident_count: int = 0
    overdue_count: int = 0
    rationale: str
    uncertainty_note: str
    human_review_required: Literal[True] = True
    auto_action_executed: Literal[False] = False


class PreventiveRecommendationsResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_kind: SourceKind
    department_code: str | None = None
    geography_scope: str = "authorized_scope"
    as_of: str
    recommendations: list[PreventiveRecommendationItem] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class ModelHealthItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    model_name: str
    model_version: str
    model_type: str
    source_kind: SourceKind
    status: Literal[
        "ENABLED_DEMO_ONLY",
        "DISABLED_INVALID_ARTIFACT",
        "DISABLED_NOT_TRAINED",
        "ACTIVE_DETERMINISTIC",
        "DEFERRED_INSUFFICIENT_DATA",
    ]
    checksum_verified: bool = False
    is_ml_model: bool = False
    is_calibrated: bool = False
    enabled_in_demo: bool = False
    enabled_for_production: bool = False
    trained_at: str | None = None
    label_version: str | None = None
    sample_size_train: int = 0
    sample_size_validation: int = 0
    sample_size_test: int = 0
    sample_size_completed_total: int = 0
    sample_size_open_excluded: int = 0
    metrics_summary: dict[str, Any] = Field(default_factory=dict)
    baselines_summary: dict[str, Any] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)


class ModelsHealthResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    as_of: str
    active_release_gate: str = "DEMO_ONLY_PRODUCTION_DISABLED"
    models: list[ModelHealthItem] = Field(default_factory=list)
    supported_predictions: list[str] = Field(default_factory=list)
    deferred_predictions: list[str] = Field(default_factory=list)
