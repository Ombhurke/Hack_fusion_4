"""Pydantic schemas for O10 Automatic SLA Escalation Rules."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

EscalationTier = Literal["L1_WARNING", "L2_OVERDUE", "L2_CRITICAL_ACK"]


class EscalationCandidateItem(BaseModel):
    """Open grievance meeting SLA warning or breach escalation criteria."""

    grievance_id: uuid.UUID
    tracking_ref: str
    title: str
    canonical_status: str
    priority: str
    department_id: uuid.UUID | None
    department_name: str | None
    assigned_officer_id: uuid.UUID | None
    sla_due_at: datetime | None
    critical_ack_due_at: datetime | None
    escalation_tier: EscalationTier
    trigger_kind: str
    hours_remaining: float
    already_notified: bool = False
    risk_level: str | None = None
    risk_basis: str | None = None
    risk_explanation: str | None = None
    historical_sample_size: int = 0
    median_resolution_hours: float | None = None


class EscalationListResponse(BaseModel):
    """List of active escalation candidates within staff scope."""

    evaluation_mode: Literal["persisted", "computed_migration_pending"]
    total: int
    items: list[EscalationCandidateItem]


class ManualEscalationRequest(BaseModel):
    """Authorized manual officer SLA escalation payload with mandatory reason."""

    tier: EscalationTier = "L2_OVERDUE"
    reason: str = Field(..., min_length=5, max_length=500)


class EscalationHistoryItem(BaseModel):
    """Combined persisted & audit record of SLA escalation on a grievance."""

    id: uuid.UUID
    escalation_tier: str
    trigger_kind: str
    escalation_reason: str | None = None
    escalated_by_role: str | None = None
    acknowledged_at: datetime | None = None
    created_at: datetime


class GrievanceEscalationHistoryResponse(BaseModel):
    """Chronological SLA escalation history for one grievance."""

    grievance_id: uuid.UUID
    tracking_ref: str
    current_escalation_level: str | None = None
    items: list[EscalationHistoryItem] = []


class EscalationEvaluateResponse(BaseModel):
    """Summary returned after evaluating and emitting SLA escalations."""

    evaluation_mode: Literal["persisted", "dry_run_migration_pending"]
    evaluated_count: int
    newly_escalated_count: int
    duplicate_skipped_count: int
    items: list[EscalationCandidateItem]
