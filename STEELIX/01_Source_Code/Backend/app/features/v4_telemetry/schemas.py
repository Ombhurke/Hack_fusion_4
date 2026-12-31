"""Schemas for A10 Unified Trace Correlation, Redacted Export & Measured Telemetry."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from contracts.v4.c7_notices_and_traces import C7ExternalSanitizedTrace
from contracts.v4.common import DecisionRuleId

RoleRedactionView = Literal[
    "citizen_owner",
    "staff_scoped",
    "public_synthetic_sanitized",
]

ContestProofStatus = Literal[
    "PENDING_CONTEST_PROOF",
    "VERIFIED",
    "BLOCKED_NON_SYNTHETIC",
]


class TraceCorrelationChain(BaseModel):
    """Unified 7-hop trace reference chain required by A10."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=4, max_length=128)
    incident_id: str | None = Field(default=None, max_length=128)
    epoch: int = Field(ge=1)
    workflow_id: str = Field(min_length=3, max_length=128)
    run_id: str = Field(min_length=3, max_length=128)
    event_ids: list[str] = Field(default_factory=list)
    action_ids: list[str] = Field(default_factory=list)


class UnifiedExecutionTraceRecord(BaseModel):
    """Explorer trace record unifying execution timing, waits, skipped steps, and coverage."""

    model_config = ConfigDict(extra="forbid")

    correlation: TraceCorrelationChain
    is_synthetic: bool = False
    approved_for_external_export: bool = False
    decision_rule_id: DecisionRuleId | None = None
    decision_sequence: list[str] = Field(default_factory=list)
    tool_receipts: list[dict[str, str]] = Field(default_factory=list)
    skipped_steps: list[str] = Field(default_factory=list)
    recovery_events: list[str] = Field(default_factory=list)
    active_duration_ms: int = Field(default=0, ge=0)
    waiting_duration_ms: int = Field(default=0, ge=0)
    source_limitations: list[str] = Field(default_factory=list)
    evidence_coverage_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    private_summary_redacted: str = Field(default="Synthetic operational workflow step.")
    executed_tools: list[str] = Field(default_factory=list)
    private_payload_stripped: Literal[True] = True
    recorded_at: datetime


class TelemetryAttemptSample(BaseModel):
    """Single observed provider/worker attempt recorded for exact telemetry aggregation."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=4, max_length=128)
    provider: str = Field(min_length=2, max_length=64)
    attempt_number: int = Field(ge=1)
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0.0)
    duration_ms: int = Field(ge=0)
    queue_age_seconds: float = Field(default=0.0, ge=0.0)
    succeeded: bool = True
    is_retry: bool = False
    disputed_outcome: bool = False
    localized_failure: bool = False
    lease_healthy: bool = True
    recorded_at: datetime


class TelemetryBudgetConfig(BaseModel):
    """Guardrail budgets enforcing manual fallback before runaway loops or outages."""

    model_config = ConfigDict(extra="forbid")

    max_attempts_per_case: int = Field(default=5, ge=1)
    max_token_budget: int = Field(default=50000, ge=100)
    max_cost_budget_usd: float = Field(default=2.0, ge=0.01)
    enable_manual_fallback: bool = True


class TelemetryMetricsSummary(BaseModel):
    """Strictly measured operational metrics (never fabricated illustrative values)."""

    model_config = ConfigDict(extra="forbid")

    total_attempts: int
    total_retries: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_cost_usd: float
    queue_max_age_seconds: float | None
    healthy_lease_count: int
    stale_lease_count: int
    p50_action_ms: float | None
    p95_action_ms: float | None
    disputed_outcomes_count: int
    localized_failures_count: int
    budget_exhausted_manual_fallback_cases: list[str] = Field(default_factory=list)
    measured_only: Literal[True] = True


class TraceExportResult(BaseModel):
    """Audit receipt from attempting external sanitized trace export."""

    model_config = ConfigDict(extra="forbid")

    action_id: str
    trace_id: str
    external_trace_id: str | None = None
    exporter_backend: str
    exported: bool
    queued_for_retry: bool
    contest_proof_status: ContestProofStatus
    sanitized_payload: C7ExternalSanitizedTrace | None = None
    error_detail: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    recorded_at: datetime
