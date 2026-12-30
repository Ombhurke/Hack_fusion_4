"""Pydantic v2 schemas for Group 2 Public Safety Priority Intelligence."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.officer_queue import PriorityLevel

DecisionKind = Literal["APPROVED_RECOMMENDATION", "MANUAL_OVERRIDE"]
DecisionAction = Literal["approve_recommendation", "override"]


class PriorityFactorItem(BaseModel):
    """Single explainable contributing signal used in priority recommendation."""

    model_config = ConfigDict(extra="forbid")

    factor_key: str
    label: str
    signal_level: Literal["CRITICAL", "HIGH", "ELEVATED", "BASELINE", "UNAVAILABLE"]
    score_delta: int = 0
    observed_value: str
    verified_source: str
    available: bool = True


class VerifiedPublicAssetItem(BaseModel):
    """Verified public asset located near the grievance coordinates."""

    model_config = ConfigDict(extra="forbid")

    asset_id: uuid.UUID
    asset_name: str
    asset_type: str
    distance_metres: float
    address: str
    verified_source: str


class PriorityDataAvailability(BaseModel):
    """Honest disclosure of verified signals available vs missing."""

    model_config = ConfigDict(extra="forbid")

    coordinates_available: bool
    verified_public_assets_available: bool
    affected_people_available: bool
    recurrence_count_30d: int = 0
    unavailable_reasons: list[str] = Field(default_factory=list)


class PriorityDecisionRecord(BaseModel):
    """Immutable historical record of an officer priority approval or manual override."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    original_priority: str | None = None
    recommended_priority: PriorityLevel
    decided_priority: PriorityLevel
    decision_kind: DecisionKind
    explanation: str
    decided_by_user_id: uuid.UUID
    actor_role: str
    created_at: datetime


class PriorityIntelligenceResponse(BaseModel):
    """Explainable advisory priority recommendation and decision history."""

    model_config = ConfigDict(extra="forbid")

    grievance_id: uuid.UUID
    tracking_ref: str
    original_priority: PriorityLevel | None = None
    recommended_priority: PriorityLevel
    recommendation_reason: str
    is_elevation_recommended: bool
    total_score: int
    contributing_factors: list[PriorityFactorItem]
    nearby_verified_assets: list[VerifiedPublicAssetItem] = Field(default_factory=list)
    data_availability: PriorityDataAvailability
    decision_history: list[PriorityDecisionRecord] = Field(default_factory=list)
    advisory_disclaimer: str


class PriorityDecisionRequest(BaseModel):
    """Authorized human officer action approving or overriding recommended priority."""

    model_config = ConfigDict(extra="forbid")

    action: DecisionAction
    target_priority: PriorityLevel | None = None
    explanation: str = Field(..., min_length=5, max_length=1000)
    expected_version: int | None = Field(default=None, ge=1)


class PriorityDecisionResult(BaseModel):
    """Persisted priority decision response with updated case version & audit ID."""

    model_config = ConfigDict(extra="forbid")

    decision_id: uuid.UUID
    grievance_id: uuid.UUID
    tracking_ref: str
    previous_priority: PriorityLevel | None = None
    recommended_priority: PriorityLevel
    updated_priority: PriorityLevel
    decision_kind: DecisionKind
    explanation: str
    version: int
    audit_event_id: uuid.UUID | None = None
    decided_at: datetime
