"""Manager Agent rules, ledger, metrics and stages. No database is needed."""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.features.department_ai.phase4_approval_repository import _Phase4ApprovalRepoMixin
from app.features.operations_intelligence import ledger as lg
from app.features.operations_intelligence.detection import Snapshot, detect
from app.features.operations_intelligence.metrics import compute_metrics
from app.features.operations_intelligence.schemas import OperationsEvent
from app.features.operations_intelligence.service import (
    build_briefing,
    channel_health,
    decode_cursor,
    merge_incidents,
    next_permitted_action,
)
from app.features.operations_intelligence.stages import build_stages
from app.main import create_app

NOW = datetime(2026, 12, 30, 12, tzinfo=UTC)
CASE, DEPT = str(uuid.uuid4()), str(uuid.uuid4())


def ago(hours: float) -> datetime:
    return NOW - timedelta(hours=hours)


def grievance(**over: Any) -> dict[str, Any]:
    return {
        "id": CASE,
        "grievance_id": CASE,
        "tracking_ref": "LS-SYNTH-1",
        "department_id": DEPT,
        "department_name": "Synthetic",
        "department_code": "SYN",
        "category_id": "SYN-1",
        "status": "IN_PROGRESS",
        "priority": "HIGH",
        "sla_due_at": NOW + timedelta(hours=100),
        "resolved_at": None,
        "created_at": ago(48),
        "activity_at": ago(1),
    } | over


def agent(**over: Any) -> dict[str, Any]:
    return {
        "id": "agent",
        "department_id": DEPT,
        "status": "active",
        "published": True,
        "last_success_at": ago(1),
    } | over


def job(**over: Any) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),
        "job_type": "department_employee_work",
        "grievance_id": CASE,
        "department_id": DEPT,
        "workflow_run_id": None,
        "status": "PENDING",
        "attempt_count": 0,
        "lease_until": None,
        "next_retry_at": NOW,
        "last_error_code": None,
        "heartbeat_at": None,
        "created_at": ago(1),
        "activity_at": ago(1),
    } | over


def assignment(**over: Any) -> dict[str, Any]:
    return {
        "id": "assignment",
        "grievance_id": CASE,
        "department_id": DEPT,
        "contractor_contact_id": "c1",
        "assignment_status": "PENDING_CONFIRMATION",
        "confirmation_deadline": NOW + timedelta(hours=1),
        "confirmed_at": None,
        "created_at": ago(5),
        "activity_at": ago(5),
        "work_order_id": "wo",
    } | over


def work_order(**over: Any) -> dict[str, Any]:
    return {
        "id": "wo",
        "work_order_number": "WO-1",
        "grievance_id": CASE,
        "department_id": DEPT,
        "department_name": "Synthetic",
        "status": "AWAITING_CONFIRMATION",
        "priority": "HIGH",
        "contractor_contact_id": "c1",
        "contractor_assignment_id": "assignment",
        "resolution_deadline": NOW + timedelta(hours=9),
        "created_at": ago(5),
        "completed_at": None,
        "activity_at": ago(2),
    } | over


def message(**over: Any) -> dict[str, Any]:
    return {
        "id": "m1",
        "grievance_id": CASE,
        "department_id": DEPT,
        "channel": "EMAIL",
        "status": "DELIVERED",
        "error_code": None,
        "activity_at": ago(1),
        "direction": "out",
        "source_table": "app.contractor_communication_logs",
    } | over


def healthy(**over: Any) -> Snapshot:
    return Snapshot(**({"grievances": [grievance()], "agents": [agent()]} | over))


def categories(snapshot: Snapshot) -> set[str]:
    return {f.category for f in detect(snapshot, NOW)}


def test_healthy_records_raise_no_incident() -> None:
    snapshot = healthy(
        jobs=[job(status="COMPLETED")],
        assignments=[assignment()],
        work_orders=[work_order()],
        communications=[message()],
    )
    assert detect(snapshot, NOW) == []


def failed_run(minutes: int, **over: Any) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),
        "department_id": DEPT,
        "department_agent_id": "agent",
        "workflow_run_id": None,
        "status": "failed",
        "model_provider": "google_gemini",
        "error_code": "MALFORMED_MODEL_RESPONSE",
        "source_table": "app.department_ai_runs",
        "grievance_id": CASE,
        "activity_at": NOW - timedelta(minutes=minutes),
    } | over


@pytest.mark.parametrize(
    ("expected", "rows"),
    [
        ("STALLED_WORKFLOW", {"jobs": [job(status="LEASED", lease_until=ago(1))]}),
        ("STALLED_WORKFLOW", {"jobs": [job(next_retry_at=ago(1))]}),
        ("STALLED_WORKFLOW", {"grievances": [grievance(activity_at=ago(80))]}),
        ("EMPLOYEE_UNAVAILABLE", {"agents": [agent(status="paused")]}),
        ("EMPLOYEE_UNAVAILABLE", {"agents": []}),
        ("REPEATED_EXECUTION_FAILURE", {"jobs": [job(status="DEAD_LETTER")]}),
        ("REPEATED_EXECUTION_FAILURE", {"runs": [failed_run(m) for m in (1, 2, 3)]}),
        ("PROVIDER_UNAVAILABLE", {"communications": [message(status="PROVIDER_NOT_CONFIGURED")]}),
        ("PROVIDER_UNAVAILABLE", {"runs": [failed_run(1, error_code="PROVIDER_TIMEOUT")]}),
        (
            "CONTRACTOR_RESPONSE_TIMEOUT",
            {"assignments": [assignment(confirmation_deadline=ago(1))]},
        ),
        ("WORK_ORDER_OVERDUE", {"work_orders": [work_order(resolution_deadline=ago(1))]}),
        ("EVIDENCE_MISSING", {"work_orders": [work_order(status="COMPLETION_SUBMITTED")]}),
        (
            "VERIFICATION_DELAYED",
            {
                "evidence": [
                    {
                        "id": "e",
                        "assignment_id": "assignment",
                        "grievance_id": CASE,
                        "department_id": DEPT,
                        "verification_status": "PENDING_REVIEW",
                        "submitted_at": ago(37),
                        "activity_at": ago(37),
                    }
                ]
            },
        ),
        (
            "APPROVAL_OVERDUE",
            {
                "approvals": [
                    {
                        "id": "a",
                        "grievance_id": CASE,
                        "department_id": DEPT,
                        "action_type": "VERIFY_RESOLUTION",
                        "status": "PENDING",
                        "created_at": ago(37),
                        "expires_at": NOW + timedelta(hours=1),
                        "activity_at": ago(37),
                    }
                ]
            },
        ),
        (
            "REPEATED_ASSIGNMENT_FAILURE",
            {
                "assignments": [
                    assignment(id="1", assignment_status="REJECTED", work_order_id=None),
                    assignment(id="2", assignment_status="EXPIRED", work_order_id=None),
                ]
            },
        ),
        ("EVENT_SYNC_FAILURE", {"assignments": [assignment(assignment_status="ACCEPTED")]}),
        ("EVENT_SYNC_FAILURE", {"communications": [message(status="UNKNOWN")]}),
        (
            "INCONSISTENT_PROJECTION",
            {
                "grievances": [grievance(status="CLOSED")],
                "work_orders": [work_order(status="IN_PROGRESS")],
            },
        ),
        (
            "INCONSISTENT_PROJECTION",
            {
                "assignments": [assignment()],
                "work_orders": [work_order(contractor_contact_id="other")],
            },
        ),
    ],
)
def test_each_fault_is_detected_with_evidence(expected: str, rows: dict[str, Any]) -> None:
    found = [f for f in detect(healthy(**rows), NOW) if f.category == expected]
    assert len(found) == 1
    assert found[0].evidence and found[0].source_record_id and found[0].recommended_action


def test_limits_are_not_crossed_early() -> None:
    assert categories(healthy(jobs=[job(next_retry_at=ago(0.4))])) == set()
    assert categories(healthy(jobs=[job(status="LEASED", lease_until=ago(0.05))])) == set()
    assert categories(healthy(runs=[failed_run(1), failed_run(2)])) == set()
    assert categories(healthy(grievances=[grievance(activity_at=ago(71))])) == set()


def test_evidence_and_approvals_get_thirty_six_hours() -> None:
    def waiting(hours: float) -> set[str]:
        evidence = {
            "id": "e",
            "assignment_id": "assignment",
            "grievance_id": CASE,
            "department_id": DEPT,
            "verification_status": "PENDING_REVIEW",
            "submitted_at": ago(hours),
            "activity_at": ago(hours),
        }
        approval = {
            "id": "a",
            "grievance_id": CASE,
            "department_id": DEPT,
            "action_type": "VERIFY_RESOLUTION",
            "status": "PENDING",
            "created_at": ago(hours),
            "expires_at": None,
            "activity_at": ago(hours),
        }
        return categories(healthy(evidence=[evidence], approvals=[approval]))

    assert waiting(35.9) == set()
    assert waiting(36.1) == {"VERIFICATION_DELAYED", "APPROVAL_OVERDUE"}


def test_new_approval_requests_stay_open_for_thirty_six_hours() -> None:
    written: list[Any] = []

    class Stop(Exception):
        pass

    class Connection:
        def execute(self, sql: str, params: Any) -> Any:
            if "INSERT INTO app.ai_action_approvals" in sql:
                written.extend(p for p in params if isinstance(p, datetime))
                raise Stop
            return self

        def fetchone(self) -> None:
            return None

    class Repository(_Phase4ApprovalRepoMixin):
        def _open_tx(self, *_: Any) -> Any:
            return nullcontext(Connection())

    before = datetime.now(UTC)
    with pytest.raises(Stop):
        Repository().request_action_approval(
            uuid.uuid4(),
            assignment_id=None,
            work_item_id=None,
            run_id=None,
            grievance_id=uuid.uuid4(),
            department_id=uuid.uuid4(),
            jurisdiction_id=None,
            requesting_agent_id=None,
            requesting_revision_id=None,
            tool_name="propose_status_transition",
            action_type="PROPOSE_STATUS_TRANSITION",
            target_id="x",
            action_payload={"to_status": "IN_PROGRESS"},
            expected_case_version=1,
            scope_snapshot={},
            rationale="Synthetic",
            execution_idempotency_key="k",
        )
    assert len(written) == 1
    assert timedelta(0) <= written[0] - before - timedelta(hours=36) < timedelta(minutes=1)


def test_waiting_for_the_citizen_is_not_a_stall() -> None:
    waiting = grievance(status="NEEDS_CLARIFICATION", activity_at=ago(200))
    assert categories(healthy(grievances=[waiting])) == set()


def test_provider_recovers_after_a_later_success() -> None:
    rows = [message(id="1", status="FAILED", error_code="SMTP_TRANSPORT", activity_at=ago(3))]
    assert categories(healthy(communications=rows)) == {"PROVIDER_UNAVAILABLE"}
    assert categories(healthy(communications=[*rows, message(id="2")])) == set()


def test_uncertain_tool_result_blocks_automatic_retry() -> None:
    tool = {
        "run_id": "r",
        "call_id": "c",
        "tool_name": "send",
        "grievance_id": CASE,
        "department_id": DEPT,
        "workflow_run_id": None,
        "activity_at": ago(1),
    }
    stalled = job(status="LEASED", lease_until=ago(3))
    plain = detect(healthy(jobs=[stalled]), NOW)[0]
    assert plain.recovery_operation == "RETRY_JOB"
    guarded = [
        f
        for f in detect(healthy(jobs=[stalled], uncertain_tools=[tool]), NOW)
        if f.category == "STALLED_WORKFLOW"
    ]
    assert guarded[0].recovery_operation is None and guarded[0].authority_level == 3


def _apply(rows: list[dict[str, Any]], writes: list[lg.LedgerWrite], at: datetime) -> None:
    for w in writes:
        rows.append(
            {
                "seq_id": len(rows) + 1,
                "event_type": w.event_type,
                "correlation_id": w.incident_id,
                "actor_kind": "system",
                "safe_payload": w.payload,
                "occurred_at": at,
            }
        )


def test_ledger_detects_once_then_resolves_and_reopens() -> None:
    rows: list[dict[str, Any]] = []
    late = detect(healthy(work_orders=[work_order(resolution_deadline=ago(1))]), NOW)
    _apply(rows, lg.plan_reconcile(late, lg.fold(rows), may_resolve=True), NOW)
    assert [r["event_type"] for r in rows] == [lg.DETECTED]

    # Two hours later only the overdue counter differs, so nothing new is written.
    later = detect(
        healthy(work_orders=[work_order(resolution_deadline=ago(1))]), NOW + timedelta(hours=2)
    )
    assert later[0].evidence != late[0].evidence
    assert lg.plan_reconcile(later, lg.fold(rows), may_resolve=True) == []

    # An unreadable source must not be mistaken for a repaired fault.
    assert lg.plan_reconcile([], lg.fold(rows), may_resolve=False) == []
    _apply(rows, lg.plan_reconcile([], lg.fold(rows), may_resolve=True), ago(-1))
    _apply(rows, lg.plan_reconcile(late, lg.fold(rows), may_resolve=True), ago(-2))
    state = lg.fold(rows)
    assert len(state) == 1
    incident = next(iter(state.values()))
    assert incident.status == "OPEN" and incident.detected_at == ago(-2)
    assert [h["event_type"] for h in incident.history] == [lg.DETECTED, lg.RESOLVED, lg.REOPENED]


def test_severity_change_updates_the_same_incident() -> None:
    first = detect(healthy(work_orders=[work_order(resolution_deadline=ago(1))]), NOW)
    rows: list[dict[str, Any]] = []
    _apply(rows, lg.plan_reconcile(first, {}, may_resolve=True), NOW)
    worse = detect(
        healthy(work_orders=[work_order(resolution_deadline=ago(1), priority="CRITICAL")]), NOW
    )
    writes = lg.plan_reconcile(worse, lg.fold(rows), may_resolve=True)
    assert [w.event_type for w in writes] == [lg.UPDATED]
    assert writes[0].incident_id == str(first[0].incident_id)


def test_briefing_ranks_by_evidence_and_ignores_cleared_faults() -> None:
    snapshot = healthy(
        grievances=[grievance(priority="CRITICAL", sla_due_at=ago(1))],
        work_orders=[work_order(resolution_deadline=ago(1), priority="CRITICAL")],
        communications=[message(status="PROVIDER_NOT_CONFIGURED")],
    )
    incidents = merge_incidents(
        detect(snapshot, NOW), {}, now=NOW, refs={CASE: "LS-SYNTH-1"}, departments={DEPT: "Syn"}
    )
    briefing = build_briefing(incidents, snapshot, NOW, [])
    assert briefing.recommendations[0].title.startswith("Work order passed")
    assert "SLA at risk (+20)" in briefing.recommendations[0].score_factors
    assert briefing.sla_risks[0].risk == "CRITICAL"
    cleared = [i.model_copy(update={"condition_active": False}) for i in incidents]
    assert build_briefing(cleared, snapshot, NOW, []).recommendations == []


def _metrics(**over: Any) -> dict[str, dict[str, Any]]:
    base: dict[str, Any] = dict.fromkeys(
        (
            "workflows",
            "jobs",
            "grievances",
            "assignments",
            "work_orders",
            "communications",
            "evidence",
            "incidents",
        ),
        [],
    )
    result = compute_metrics(**(base | over), start=ago(24 * 30), end=NOW)
    return {m["key"]: m for m in result}


def test_metrics_report_no_value_without_a_denominator() -> None:
    empty = _metrics()
    assert len(empty) == 12
    rates = [m for m in empty.values() if m["key"] != "department_workload"]
    assert all(m["value"] is None and m["denominator"] == 0 for m in rates)


def test_metrics_separate_accepted_uncertain_and_delivered_messages() -> None:
    rows = [
        message(status=s) for s in ("DELIVERED", "SENT", "FAILED", "UNKNOWN", "QUEUED", "DELIVERED")
    ]
    rows.append(message(status="RECEIVED", direction="in"))
    metric = _metrics(communications=rows)["communication_delivery_rate"]
    assert (metric["value"], metric["denominator"]) == (50.0, 4)
    assert "2 uncertain or queued excluded" in metric["note"]


def test_metrics_ignore_records_outside_the_period() -> None:
    inside = {
        "id": "1",
        "status": "SUCCEEDED",
        "started_at": ago(2),
        "completed_at": ago(1),
    }
    outside = inside | {"id": "2", "status": "FAILED", "completed_at": ago(24 * 40)}
    running = inside | {"id": "3", "status": "RUNNING", "completed_at": None}
    result = _metrics(workflows=[inside, outside, running])
    assert result["workflow_success_rate"]["value"] == 100.0
    assert result["workflow_success_rate"]["denominator"] == 1
    assert result["workflow_duration"]["value"] == 60.0


def event(kind: str, category: str, status: str | None = "recorded", **over: Any) -> Any:
    fields: dict[str, Any] = {
        "event_id": str(uuid.uuid4()),
        "event_type": kind,
        "category": category,
        "status": status,
        "occurred_at": NOW,
        "correlation_id": CASE,
        "grievance_id": CASE,
        "source_group": "core_grievance",
        "source_table": "test",
    }
    return OperationsEvent(**(fields | over))


def test_stages_need_events_and_message_acceptance_is_not_completion() -> None:
    stages = {
        s["key"]: s["state"] for s in build_stages([event("grievance.received", "grievance")])
    }
    assert len(stages) == 18
    assert stages.pop("received") == "recorded"
    assert set(stages.values()) == {"no_record"}

    sent = build_stages(
        [
            event("ASSIGNMENT_DISPATCH", "communication", "SENT", delivery_status="SENT"),
            event("contractor.acknowledgement.requested", "contractor", "SENT"),
        ]
    )
    states = {s["key"]: s["state"] for s in sent}
    assert states["communications"] == "in_progress"
    assert states["contractor_response"] == "no_record"


def test_channel_is_never_live_without_a_recent_delivery() -> None:
    ok = [message(activity_at=ago(1))]
    assert channel_health("Email", False, "Not configured", ok, NOW).status == "unavailable"
    assert channel_health("Email", True, "", [], NOW).status == "unavailable"
    assert channel_health("Email", True, "", ok, NOW).status == "live"
    assert channel_health("Email", True, "", [message(activity_at=ago(30))], NOW).status == "stale"
    failed = [*ok, message(status="FAILED", activity_at=ago(0.5))]
    assert channel_health("Email", True, "", failed, NOW).status == "failed"
    assert channel_health("Email", True, "", [message(status="UNKNOWN")], NOW).uncertain_count == 1


def test_next_action_follows_recorded_state() -> None:
    base = {
        "status": "IN_PROGRESS",
        "pending_approvals": 0,
        "pending": 0,
        "assignment_status": None,
    }
    assert next_permitted_action(base).startswith("Assign")
    assert next_permitted_action(base | {"pending": 1}).startswith("Review")
    assert next_permitted_action(base | {"status": "CLOSED"}).startswith("No operational")


@pytest.mark.parametrize("raw", ["x", "2026-01-01|a", "2026-01-01T00:00:00+00:00|", "|a"])
def test_bad_cursor_is_rejected(raw: str) -> None:
    with pytest.raises(HTTPException) as error:
        decode_cursor(raw)
    assert error.value.status_code == 422


@pytest.mark.parametrize(
    "path", ["overview", "incidents", "briefing", "metrics", "timeline", "city"]
)
def test_routes_require_sign_in(path: str) -> None:
    client = TestClient(create_app(settings=Settings(_env_file=None, database_url=None)))
    assert client.get(f"/api/v1/officer/operations/{path}").status_code in {401, 403, 503}
