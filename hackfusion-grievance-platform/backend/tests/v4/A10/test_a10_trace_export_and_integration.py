"""Ticket A10 tests: Unified trace correlation, redaction, offline retry, budgets, manifest."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from pathlib import Path

from app.features.department_ai.execution_explorer import (
    ExecutionApprovalSummary,
    ExecutionDetailResponse,
    ExecutionListItem,
    ExecutionReportSummary,
    ExecutionTimelineEvent,
    build_unified_v4_trace_view,
)
from app.features.v4_runtime import (
    C1RuntimeAdapters,
    CapacityLimits,
    DurableWorkflowRunner,
    InMemoryV4RuntimeStore,
    StepOutcome,
)
from app.features.v4_telemetry import (
    StubLangSmithTraceExporter,
    TelemetryAttemptSample,
    TelemetryBudgetConfig,
    TraceCorrelationChain,
    UnifiedExecutionTraceRecord,
    V4TraceExportAndTelemetryService,
    redact_trace_for_role,
)
from contracts.v4.common import PILOT_FREEZE_INSTANT, VirtualClock

_T0 = PILOT_FREEZE_INSTANT
_REPO_ROOT = Path(__file__).resolve().parents[4]


def test_g18_redaction_role_views_and_offline_retry_without_blocking() -> None:
    clock = VirtualClock(_T0)
    stub = StubLangSmithTraceExporter(offline=True)
    svc = V4TraceExportAndTelemetryService(exporter=stub, clock=clock)

    # 1. Private non-synthetic trace MUST be blocked from external export & public viewer
    private_trace = UnifiedExecutionTraceRecord(
        correlation=TraceCorrelationChain(
            case_id="case-priv-1",
            incident_id="inc-priv-1",
            epoch=1,
            workflow_id="wf-intake",
            run_id="run-priv-1",
            event_ids=["ev-1"],
            action_ids=["act-1"],
        ),
        is_synthetic=False,
        approved_for_external_export=False,
        decision_rule_id="R01",
        tool_receipts=[
            {
                "tool": "intake",
                "raw_prompt": "secret user text",
                "citizen_email": "alice@example.com",
                "internal_actor_id": "staff-internal-9",
            }
        ],
        private_summary_redacted=(
            "Complaint from alice@example.com +919876543210 at 19.160612, 77.314954 "
            "using sk-secretkey12345678"
        ),
        recorded_at=_T0,
    )
    svc.register_unified_trace(private_trace)
    citizen_view = svc.get_unified_trace("case-priv-1", role_scope="citizen_owner")
    assert "raw_prompt" not in citizen_view.tool_receipts[0]
    assert "internal_actor_id" not in citizen_view.tool_receipts[0]
    assert "alice@example.com" not in citizen_view.private_summary_redacted
    assert "9876543210" not in citizen_view.private_summary_redacted
    assert "19.160612" not in citizen_view.private_summary_redacted
    assert "sk-secretkey12345678" not in citizen_view.private_summary_redacted

    blocked = svc.export_external_trace("case-priv-1")
    assert blocked.exported is False
    assert blocked.contest_proof_status == "BLOCKED_NON_SYNTHETIC"
    assert len(stub.exported_traces) == 0

    try:
        redact_trace_for_role(private_trace, role_scope="public_synthetic_sanitized")
        raise AssertionError("Expected ValueError for non-synthetic public trace view")
    except ValueError as exc:
        assert "EXTERNAL_EXPORT_BLOCKED" in str(exc)

    # 2. Synthetic approved trace during offline exporter outage queues cleanly without failing
    synth_trace = UnifiedExecutionTraceRecord(
        correlation=TraceCorrelationChain(
            case_id="case-synth-100",
            incident_id="inc-synth-100",
            epoch=2,
            workflow_id="wf-decision",
            run_id="run-synth-100",
            event_ids=["ev-10", "ev-11"],
            action_ids=["act-10"],
        ),
        is_synthetic=True,
        approved_for_external_export=True,
        decision_rule_id="R09",
        decision_sequence=["R03:pass", "R07:pass", "R09:resolved"],
        skipped_steps=["sms_notify:na"],
        recovery_events=["lease_reclaimed"],
        active_duration_ms=145,
        waiting_duration_ms=3600,
        evidence_coverage_ratio=1.0,
        executed_tools=["decision_preview", "decision_commit"],
        private_summary_redacted="Synthetic water zone repair approved for public verification.",
        recorded_at=_T0,
    )
    svc.register_unified_trace(synth_trace)
    offline_res = svc.export_external_trace("case-synth-100", trace_id="tr-synth-100")
    assert offline_res.exported is False
    assert offline_res.queued_for_retry is True
    assert offline_res.contest_proof_status == "PENDING_CONTEST_PROOF"
    assert len(svc.retry_queue) == 1

    # Come back online and drain queue cleanly
    stub.offline = False
    drained = svc.drain_retry_queue()
    assert len(drained) == 1
    assert drained[0].exported is True
    assert drained[0].contest_proof_status == "VERIFIED"
    assert drained[0].external_trace_id == "ext_tr-synth-100"
    assert len(svc.retry_queue) == 0


def test_g20_measured_telemetry_percentiles_and_budget_manual_fallback() -> None:
    clock = VirtualClock(_T0)
    svc = V4TraceExportAndTelemetryService(
        budgets=TelemetryBudgetConfig(
            max_attempts_per_case=2,
            max_token_budget=1000,
            max_cost_budget_usd=0.05,
        ),
        clock=clock,
    )

    # Empty state never fabricates illustrative timings
    empty = svc.compute_metrics_summary()
    assert empty.p50_action_ms is None
    assert empty.p95_action_ms is None
    assert empty.total_attempts == 0

    samples = [100, 200, 300, 400, 1000]
    for idx, dur in enumerate(samples, start=1):
        ok, reason = svc.record_attempt_and_check_budget(
            TelemetryAttemptSample(
                case_id=f"case-m-{idx}",
                provider="gemini-flash",
                attempt_number=1,
                prompt_tokens=150,
                completion_tokens=50,
                cost_usd=0.01,
                duration_ms=dur,
                queue_age_seconds=12.5 * idx,
                is_retry=(idx == 5),
                localized_failure=(idx == 4),
                lease_healthy=(idx != 3),
                recorded_at=_T0 + timedelta(seconds=idx),
            )
        )
        assert ok is True
        assert reason is None

    summary = svc.compute_metrics_summary()
    assert summary.total_attempts == 5
    assert summary.total_retries == 1
    assert summary.p50_action_ms == 300.0
    assert summary.p95_action_ms == 1000.0
    assert summary.healthy_lease_count == 4
    assert summary.stale_lease_count == 1
    assert summary.localized_failures_count == 1

    # Exceeding attempt/token budget triggers graceful manual fallback instead of stranding
    ok2, reason2 = svc.record_attempt_and_check_budget(
        TelemetryAttemptSample(
            case_id="case-m-1",
            provider="gemini-flash",
            attempt_number=2,
            prompt_tokens=900,
            completion_tokens=100,
            cost_usd=0.01,
            duration_ms=250,
            recorded_at=_T0 + timedelta(seconds=10),
        )
    )
    assert ok2 is False
    assert reason2 == "TOKEN_BUDGET_EXCEEDED_MANUAL_FALLBACK"
    assert "case-m-1" in svc.compute_metrics_summary().budget_exhausted_manual_fallback_cases


def test_execution_explorer_unified_v4_trace_builder() -> None:
    detail = ExecutionDetailResponse(
        run=ExecutionListItem(
            run_id="run-exp-1",
            run_source="department_ai_run",
            execution_type="grievance",
            workflow_name="wf_v4_repair",
            run_kind="department_ai",
            status="COMPLETED",
            outcome="resolved",
            grievance_id=str(uuid.uuid4()),
            tracking_ref="LS-2026-SYNTH-01",
            is_synthetic=True,
            duration_ms=1500,
            created_at=_T0,
            completed_at=_T0 + timedelta(seconds=2),
        ),
        timeline=[
            ExecutionTimelineEvent(
                seq_id=1,
                event_id="ev-exp-1",
                event_type="wait_consultation_timer",
                actor_kind="system",
                actor_id="worker-1",
                correlation_id="corr-1",
                occurred_at=_T0,
                duration_ms=1000,
                status="completed",
            ),
            ExecutionTimelineEvent(
                seq_id=2,
                event_id="ev-exp-2",
                event_type="recover_and_commit",
                actor_kind="system",
                actor_id="worker-1",
                correlation_id="corr-1",
                occurred_at=_T0 + timedelta(seconds=2),
                duration_ms=500,
                status="completed",
                is_retry=True,
            ),
        ],
        approvals=[
            ExecutionApprovalSummary(
                approval_id="apr-exp-1",
                action_type="commit_physical",
                tool_name="canonical_decision",
                status="approved",
                created_at=_T0,
            )
        ],
        report=ExecutionReportSummary(
            objective="Verify synthetic trace unification",
            evidence_refs=["ev-proof-1"],
            executed_actions=["decision_commit"],
            result="Resolved synthetic case cleanly (contact: test@example.com)",
            limitations=["Simulated channel delivery only"],
        ),
        share_eligible=True,
    )

    view = build_unified_v4_trace_view(
        detail,
        case_id="case-exp-001",
        incident_id="inc-exp-001",
        epoch=3,
        decision_rule_id="R09",
        role_scope="public_synthetic_sanitized",
    )
    assert view["correlation"]["case_id"] == "case-exp-001"
    assert view["correlation"]["incident_id"] == "inc-exp-001"
    assert view["correlation"]["epoch"] == 3
    assert view["correlation"]["event_ids"] == ["ev-exp-1", "ev-exp-2"]
    assert view["correlation"]["action_ids"] == ["apr-exp-1"]
    assert view["waiting_duration_ms"] == 1000
    assert view["active_duration_ms"] == 500
    assert view["recovery_events"] == ["recover_and_commit"]
    assert "test@example.com" not in view["private_summary_redacted"]


def test_g13_g19_migration_manifest_and_100_job_telemetry_integration() -> None:
    manifest_path = _REPO_ROOT / "docs" / "v4" / "migration_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    migrations = manifest["migrations"]
    assert [m["version"] for m in migrations] == [
        "20261226000100",
        "20261226000200",
        "20261226000300",
        "20261226000400",
        "20261226000500",
        "20261226000600",
        "20261226000700",
        "20261226000800",
        "20261226000900",
        "20261226001000",
        "20261226001100",
        "20261226001200",
        "20261226001300",
        "20261226001400",
        "20261226001500",
    ]
    for entry in migrations:
        sql_path = _REPO_ROOT / entry["file"]
        assert sql_path.is_file(), f"Missing migration file {sql_path}"
        sql_text = sql_path.read_text(encoding="utf-8")
        assert "FORCE ROW LEVEL SECURITY" in sql_text

    # 100-job integration check combining A02 runner + A10 telemetry metering
    clock = VirtualClock(_T0)
    store = InMemoryV4RuntimeStore(clock=clock)
    adapters = C1RuntimeAdapters(store)
    telemetry = V4TraceExportAndTelemetryService(
        budgets=TelemetryBudgetConfig(max_attempts_per_case=5),
        clock=clock,
    )

    def _handler(ctx):
        telemetry.record_attempt_and_check_budget(
            TelemetryAttemptSample(
                case_id=ctx.job.case_id,
                provider="deterministic_v4_worker",
                attempt_number=1,
                duration_ms=42,
                lease_healthy=True,
                recorded_at=clock.now(),
            )
        )
        return StepOutcome(outcome_kind="COMPLETED")

    runner = DurableWorkflowRunner(
        store,
        adapters=adapters,
        local_handlers={"v4-a10-smoke": _handler},
    )
    for i in range(100):
        cid = f"case-a10-batch-{i:03d}"
        adapters.enqueue(
            case_id=cid,
            pinned_graph_revision="v4-a10-smoke",
            idempotency_key=f"a10-batch-{i:03d}",
            department_code="WTR",
            provider_name="deterministic_v4_worker",
        )
    runner.run_multi_worker_drain(
        worker_ids=("a10-w1", "a10-w2", "a10-w3", "a10-w4"),
        limits=CapacityLimits(
            max_concurrency=4,
            per_department_concurrency=4,
            per_provider_concurrency=4,
        ),
    )
    assert telemetry.compute_metrics_summary().total_attempts == 100
    assert telemetry.compute_metrics_summary().p95_action_ms == 42.0
