"""Telemetry aggregation, budget manual-fallback enforcement, and external trace exporter."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime
from typing import Protocol

from contracts.v4.c7_notices_and_traces import C7ExternalSanitizedTrace
from contracts.v4.common import VirtualClock

from .redaction import build_c7_sanitized_trace, redact_trace_for_role
from .schemas import (
    RoleRedactionView,
    TelemetryAttemptSample,
    TelemetryBudgetConfig,
    TelemetryMetricsSummary,
    TraceExportResult,
    UnifiedExecutionTraceRecord,
)


class ExternalTraceExporter(Protocol):
    """Port for external trace platforms (e.g., LangSmith/Langfuse) accepting C7 traces."""

    backend_name: str

    def export_sanitized_trace(self, trace: C7ExternalSanitizedTrace) -> str: ...


class StubLangSmithTraceExporter:
    """Deterministic test/sandbox trace exporter supporting offline outage simulation."""

    def __init__(self, *, offline: bool = False) -> None:
        self.backend_name = "langsmith_stub"
        self.offline = offline
        self.exported_traces: list[C7ExternalSanitizedTrace] = []

    def export_sanitized_trace(self, trace: C7ExternalSanitizedTrace) -> str:
        if self.offline:
            raise ConnectionError("External trace endpoint unreachable (offline simulation).")
        self.exported_traces.append(trace.model_copy(deep=True))
        return f"ext_{trace.trace_id}"


class LangfuseTraceExporter:
    """Real Langfuse external exporter accepting strictly sanitized C7 synthetic traces."""

    def __init__(self) -> None:
        self.backend_name = "langfuse"

    def export_sanitized_trace(self, trace: C7ExternalSanitizedTrace) -> str:
        from app.core.langfuse_tracing import (
            flush_langfuse,
            get_langfuse_client,
            observe_operation,
            propagate_trace_attributes,
        )

        client = get_langfuse_client()
        if client is None:
            raise ConnectionError("Langfuse client is unconfigured or disabled.")

        with observe_operation(
            name="export-v4-sanitized-trace",
            as_type="chain",
            input={
                "action_id": trace.action_id,
                "trace_id": trace.trace_id,
                "decision_rule_id": trace.decision_rule_id,
            },
            output={
                "redacted_summary": trace.redacted_summary,
                "executed_tools": list(trace.executed_tools),
                "visibility": trace.visibility,
            },
            metadata={
                "epoch": trace.epoch,
                "no_private_payload": trace.no_private_payload,
                "occurred_at": trace.occurred_at.isoformat(),
            },
        ) as obs:
            with propagate_trace_attributes(
                trace_name="export-v4-sanitized-trace",
                tags=["v4-telemetry", "c7-sanitized"],
                metadata={"action_id": trace.action_id, "decision_rule_id": trace.decision_rule_id},
            ):
                ext_trace_id = getattr(obs, "trace_id", None) or trace.trace_id
        flush_langfuse()
        return f"lf_{ext_trace_id}"


class LangSmithTraceExporter:
    """Real LangSmith external exporter accepting strictly sanitized C7 synthetic traces."""

    def __init__(self) -> None:
        self.backend_name = "langsmith"

    def export_sanitized_trace(self, trace: C7ExternalSanitizedTrace) -> str:
        from app.core.langsmith_tracing import (
            flush_langsmith,
            get_langsmith_client,
            start_langsmith_run,
        )

        if get_langsmith_client() is None:
            raise ConnectionError("LangSmith client is unconfigured or disabled.")

        handle = start_langsmith_run(
            name="export-v4-sanitized-trace",
            as_type="chain",
            safe_input={
                "action_id": trace.action_id,
                "trace_id": trace.trace_id,
                "decision_rule_id": trace.decision_rule_id,
            },
            safe_output={
                "redacted_summary": trace.redacted_summary,
                "executed_tools": list(trace.executed_tools),
                "visibility": trace.visibility,
            },
            safe_metadata={
                "epoch": trace.epoch,
                "no_private_payload": trace.no_private_payload,
                "occurred_at": trace.occurred_at.isoformat(),
            },
        )
        if handle is None:
            raise ConnectionError("LangSmith run creation failed.")
        ext_id = handle.run_id or trace.trace_id
        handle.finish()
        flush_langsmith()
        return f"ls_{ext_id}"


def _nearest_rank_percentile(sorted_values: list[int], percentile: float) -> float | None:
    if not sorted_values:
        return None
    rank = max(1, math.ceil((percentile / 100.0) * len(sorted_values)))
    return float(sorted_values[rank - 1])


class V4TraceExportAndTelemetryService:
    """Unified A10 Explorer trace registry, sanitized export gate, and telemetry ledger."""

    def __init__(
        self,
        *,
        exporter: ExternalTraceExporter | None = None,
        budgets: TelemetryBudgetConfig | None = None,
        clock: VirtualClock | None = None,
    ) -> None:
        self._exporter: ExternalTraceExporter = exporter or StubLangSmithTraceExporter()
        self._budgets = budgets or TelemetryBudgetConfig()
        self._clock = clock
        self._traces: dict[str, UnifiedExecutionTraceRecord] = {}
        self._samples: list[TelemetryAttemptSample] = []
        self._export_receipts: dict[str, TraceExportResult] = {}
        self._retry_queue: list[C7ExternalSanitizedTrace] = []
        self._audit_log: list[dict[str, str]] = []
        self._manual_fallback_cases: set[str] = set()

    def _now(self) -> datetime:
        return self._clock.now() if self._clock is not None else datetime.now(UTC)

    @property
    def retry_queue(self) -> list[C7ExternalSanitizedTrace]:
        return list(self._retry_queue)

    @property
    def audit_log(self) -> list[dict[str, str]]:
        return list(self._audit_log)

    def register_unified_trace(self, record: UnifiedExecutionTraceRecord) -> None:
        self._traces[record.correlation.case_id] = record.model_copy(deep=True)

    def get_unified_trace(
        self,
        case_id: str,
        *,
        role_scope: RoleRedactionView = "staff_scoped",
    ) -> UnifiedExecutionTraceRecord:
        if case_id not in self._traces:
            raise KeyError(f"Unknown case trace '{case_id}'.")
        return redact_trace_for_role(self._traces[case_id], role_scope=role_scope)

    def export_external_trace(
        self, case_id: str, *, trace_id: str | None = None
    ) -> TraceExportResult:
        """Export only synthetic approved traces; queue retry cleanly without blocking workflows."""
        record = self._traces[case_id]
        now = self._now()
        tid = trace_id or f"tr_{case_id}_e{record.correlation.epoch}"
        action_id = (
            record.correlation.action_ids[-1]
            if record.correlation.action_ids
            else f"act_trace_{uuid.uuid4().hex[:10]}"
        )

        if not record.is_synthetic or not record.approved_for_external_export:
            self._audit_log.append(
                {
                    "event": "EXTERNAL_TRACE_EXPORT_BLOCKED",
                    "case_id": case_id,
                    "trace_id": tid,
                    "status": "BLOCKED_NON_SYNTHETIC",
                    "recorded_at": now.isoformat(),
                }
            )
            res = TraceExportResult(
                action_id=action_id,
                trace_id=tid,
                exporter_backend=self._exporter.backend_name,
                exported=False,
                queued_for_retry=False,
                contest_proof_status="BLOCKED_NON_SYNTHETIC",
                sanitized_payload=None,
                error_detail="External trace export requires synthetic=True and explicit approval.",
                recorded_at=now,
            )
            self._export_receipts[tid] = res
            return res

        sanitized = build_c7_sanitized_trace(
            record, action_id=action_id, trace_id=tid, occurred_at=now
        )
        try:
            ext_id = self._exporter.export_sanitized_trace(sanitized)
            res = TraceExportResult(
                action_id=action_id,
                trace_id=tid,
                external_trace_id=ext_id,
                exporter_backend=self._exporter.backend_name,
                exported=True,
                queued_for_retry=False,
                contest_proof_status="VERIFIED",
                sanitized_payload=sanitized,
                recorded_at=now,
            )
            self._audit_log.append(
                {
                    "event": "EXTERNAL_TRACE_EXPORTED",
                    "case_id": case_id,
                    "trace_id": tid,
                    "external_trace_id": ext_id,
                    "status": "VERIFIED",
                    "recorded_at": now.isoformat(),
                }
            )
        except Exception as exc:
            self._retry_queue.append(sanitized)
            res = TraceExportResult(
                action_id=action_id,
                trace_id=tid,
                exporter_backend=self._exporter.backend_name,
                exported=False,
                queued_for_retry=True,
                contest_proof_status="PENDING_CONTEST_PROOF",
                sanitized_payload=sanitized,
                error_detail=str(exc)[:200],
                recorded_at=now,
            )
            self._audit_log.append(
                {
                    "event": "EXTERNAL_TRACE_OFFLINE_QUEUED",
                    "case_id": case_id,
                    "trace_id": tid,
                    "status": "PENDING_CONTEST_PROOF",
                    "recorded_at": now.isoformat(),
                }
            )

        self._export_receipts[tid] = res
        return res

    def drain_retry_queue(self) -> list[TraceExportResult]:
        """Retry queued offline sanitized exports without touching primary case workflows."""
        remaining: list[C7ExternalSanitizedTrace] = []
        results: list[TraceExportResult] = []
        now = self._now()
        for item in self._retry_queue:
            try:
                ext_id = self._exporter.export_sanitized_trace(item)
                res = TraceExportResult(
                    action_id=item.action_id,
                    trace_id=item.trace_id,
                    external_trace_id=ext_id,
                    exporter_backend=self._exporter.backend_name,
                    exported=True,
                    queued_for_retry=False,
                    contest_proof_status="VERIFIED",
                    sanitized_payload=item,
                    recorded_at=now,
                )
                self._export_receipts[item.trace_id] = res
                results.append(res)
            except Exception as exc:
                remaining.append(item)
                results.append(
                    TraceExportResult(
                        action_id=item.action_id,
                        trace_id=item.trace_id,
                        exporter_backend=self._exporter.backend_name,
                        exported=False,
                        queued_for_retry=True,
                        contest_proof_status="PENDING_CONTEST_PROOF",
                        sanitized_payload=item,
                        error_detail=str(exc)[:200],
                        recorded_at=now,
                    )
                )
        self._retry_queue = remaining
        return results

    def record_attempt_and_check_budget(
        self, sample: TelemetryAttemptSample
    ) -> tuple[bool, str | None]:
        """Persist measured sample and return (within_budget, manual_fallback_reason)."""
        self._samples.append(sample.model_copy(deep=True))
        case_samples = [s for s in self._samples if s.case_id == sample.case_id]
        case_tokens = sum(s.prompt_tokens + s.completion_tokens for s in case_samples)
        case_cost = sum(s.cost_usd for s in case_samples)

        if len(case_samples) > self._budgets.max_attempts_per_case:
            self._manual_fallback_cases.add(sample.case_id)
            return False, "ATTEMPT_BUDGET_EXCEEDED_MANUAL_FALLBACK"
        if case_tokens > self._budgets.max_token_budget:
            self._manual_fallback_cases.add(sample.case_id)
            return False, "TOKEN_BUDGET_EXCEEDED_MANUAL_FALLBACK"
        if case_cost > self._budgets.max_cost_budget_usd:
            self._manual_fallback_cases.add(sample.case_id)
            return False, "COST_BUDGET_EXCEEDED_MANUAL_FALLBACK"
        return True, None

    def compute_metrics_summary(self) -> TelemetryMetricsSummary:
        """Compute exact measured telemetry counts and p50/p95 latencies."""
        durations = sorted(s.duration_ms for s in self._samples)
        return TelemetryMetricsSummary(
            total_attempts=len(self._samples),
            total_retries=sum(1 for s in self._samples if s.is_retry),
            total_prompt_tokens=sum(s.prompt_tokens for s in self._samples),
            total_completion_tokens=sum(s.completion_tokens for s in self._samples),
            total_cost_usd=round(sum(s.cost_usd for s in self._samples), 6),
            queue_max_age_seconds=(
                max(s.queue_age_seconds for s in self._samples) if self._samples else None
            ),
            healthy_lease_count=sum(1 for s in self._samples if s.lease_healthy),
            stale_lease_count=sum(1 for s in self._samples if not s.lease_healthy),
            p50_action_ms=_nearest_rank_percentile(durations, 50.0),
            p95_action_ms=_nearest_rank_percentile(durations, 95.0),
            disputed_outcomes_count=sum(1 for s in self._samples if s.disputed_outcome),
            localized_failures_count=sum(1 for s in self._samples if s.localized_failure),
            budget_exhausted_manual_fallback_cases=sorted(self._manual_fallback_cases),
            measured_only=True,
        )
