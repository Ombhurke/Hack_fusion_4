"""Strict Pydantic schemas for nearby grievances & weighted support groups (zero PII)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TrustTier = Literal["photo_verified_report", "nearby_gps", "nearby_locality", "unverified"]


class SupportCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_supporters: int = 0
    photo_verified_count: int = 0
    nearby_count: int = 0
    unverified_count: int = 0
    weighted_score: float = 0.0
    suspicious_surge_flag: bool = False


class NearbyGrievanceItem(BaseModel):
    """Privacy-safe public summary of a nearby non-sensitive grievance (no PII)."""

    model_config = ConfigDict(extra="forbid")

    grievance_id: str
    tracking_ref: str
    title: str
    public_summary: str
    category_name: str | None = None
    department_name: str | None = None
    broad_locality: str | None = None
    broad_taluka: str | None = None
    distance_band: str
    distance_meters: int | None = None
    status: str
    priority: str | None = None
    sla_due_at: datetime | None = None
    created_at: datetime
    supports: SupportCounts
    has_supported: bool = False
    is_own_report: bool = False
    recommended_target_hours: int | None = None


class NearbyGrievancesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    radius_meters: int
    location_basis: Literal["gps", "locality", "none"]
    items: list[NearbyGrievanceItem] = Field(default_factory=list)
    total: int = 0
    privacy_note: str = (
        "Only nearby, non-sensitive grievances are shown. Complainant identities, "
        "contact details, and exact home addresses are always hidden."
    )


class SupportGrievanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    latitude: float | None = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)
    locality: str | None = Field(default=None, max_length=120)
    taluka: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=280)


class SupportGrievanceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grievance_id: str
    tracking_ref: str
    trust_tier: TrustTier
    weight: float
    distance_meters: int | None = None
    supports: SupportCounts
    recommended_priority: str
    recommended_target_hours: int
    message: str


class RemoveSupportResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grievance_id: str
    tracking_ref: str
    removed: bool
    supports: SupportCounts


class OfficerSupportGroupSummary(BaseModel):
    """Officer-facing support group breakdown & contractor target recommendation."""

    model_config = ConfigDict(extra="forbid")

    grievance_id: str
    tracking_ref: str
    base_priority: str
    recommended_priority: str
    base_sla_hours: int
    recommended_target_hours: int
    acceleration_reason: str
    supports: SupportCounts
    contractor_briefing_text: str
    requires_officer_approval: Literal[True] = True
