"""Scope, audit and ledger behaviour against a disposable local PostgreSQL database.

Set OPS_TEST_DATABASE_URL to a local database holding the repository migrations. The tests skip
otherwise, and refuse any host that is not local. They write inside that database only.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import psycopg
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.department_ai.phase4_repository import PostgresPhase4Repository
from app.features.department_ai.phase4_schemas import ApprovalDecisionRequest
from app.features.operations_intelligence.service import run_system_check
from app.main import create_app

DSN = os.environ.get("OPS_TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not DSN, reason="OPS_TEST_DATABASE_URL is not set")
BASE = "/api/v1/officer/operations"


@pytest.fixture(scope="module")
def world() -> Iterator[dict[str, Any]]:
    assert urlsplit(DSN).hostname in {"127.0.0.1", "localhost"}, "Only a local database is allowed."
    tag = uuid.uuid4().hex[:8].upper()
    ids = {
        name: uuid.uuid4()
        for name in ("admin", "head", "officer", "citizen", "d1", "d2", "g1", "g2", "jur", "job")
    }
    now = datetime.now(UTC)
    with psycopg.connect(DSN) as conn:
        for name in ("admin", "head", "officer", "citizen"):
            conn.execute("INSERT INTO auth.users(id) VALUES (%s)", (ids[name],))
            conn.execute(
                "INSERT INTO app.user_profiles(id) VALUES (%s) ON CONFLICT DO NOTHING", (ids[name],)
            )
        conn.execute("INSERT INTO app.platform_admins(user_id) VALUES (%s)", (ids["admin"],))
        conn.execute(
            "INSERT INTO app.jurisdictions(id, jurisdiction_code, name, jurisdiction_level) "
            "VALUES (%s, %s, 'Nanded', 'TALUKA')",
            (ids["jur"], f"T-{tag}"),
        )
        for dept, case in (("d1", "g1"), ("d2", "g2")):
            code = f"{dept}{tag}"
            conn.execute(
                "INSERT INTO app.departments(id, source_department_id, department_name, "
                "service_scope, jurisdiction_type) VALUES (%s, %s, %s, 'Test', 'TALUKA')",
                (ids[dept], code, code),
            )
            conn.execute(
                "INSERT INTO app.category_master(category_id, category_name, subcategory, "
                "responsible_department_id, source_department_id, default_assignee_label, "
                "sla_days, sensitive, identity_hiding, default_priority, "
                "auto_resolution_allowed, policy_note) VALUES (%s, 'Test', 'Test', %s, %s, 'x', "
                "7, false, false, 'HIGH', false, 'x')",
                (code, ids[dept], code),
            )
            conn.execute(
                "INSERT INTO app.grievances(id, tracking_ref, citizen_user_id, category_id, "
                "department_id, jurisdiction_id, status, priority, is_sensitive, "
                "identity_hiding, auto_resolution_allowed, title, public_summary) VALUES "
                "(%s, %s, %s, %s, %s, %s, 'IN_PROGRESS', 'HIGH', false, false, false, 'T', 'T')",
                (ids[case], f"LS-TEST-{code}", ids["citizen"], code, ids[dept], ids["jur"]),
            )
        conn.execute(
            "INSERT INTO app.staff_assignments(user_id, department_id, role) "
            "VALUES (%s, %s, 'admin')",
            (ids["head"], ids["d1"]),
        )
        conn.execute(
            "INSERT INTO app.staff_assignments(user_id, department_id, jurisdiction_id, role) "
            "VALUES (%s, %s, %s, 'officer')",
            (ids["officer"], ids["d1"], ids["jur"]),
        )
        conn.execute(
            "INSERT INTO app.workflow_jobs(id, job_type, grievance_id, department_id, "
            "idempotency_key, status, attempt_count, lease_until, heartbeat_at) VALUES "
            "(%s, 'department_employee_work', %s, %s, %s, 'LEASED', 1, %s, %s)",
            (
                ids["job"],
                ids["g1"],
                ids["d1"],
                tag,
                now - timedelta(hours=1),
                now - timedelta(hours=2),
            ),
        )
    yield {**ids, "ref1": f"LS-TEST-d1{tag}", "ref2": f"LS-TEST-d2{tag}"}


def client(world: dict[str, Any], who: str) -> TestClient:
    settings = Settings(_env_file=None, database_url=DSN)
    app = create_app(settings=settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
        user_id=world[who], email="synthetic@example.invalid"
    )
    return TestClient(app)


def stalled(world: dict[str, Any], who: str) -> dict[str, Any]:
    items = client(world, who).get(f"{BASE}/incidents").json()["items"]
    return next(i for i in items if i["source_record_id"] == str(world["job"]))


def audits(world: dict[str, Any], action: str) -> list[tuple[str, dict[str, Any]]]:
    with psycopg.connect(DSN) as conn:
        return conn.execute(
            "SELECT outcome, safe_metadata FROM app.audit_events "
            "WHERE action = %s AND target_id = %s ORDER BY occurred_at",
            (action, str(world["job"])),
        ).fetchall()


def test_scope_is_enforced_on_the_server(world: dict[str, Any]) -> None:
    officer = client(world, "officer")
    cases = {g["tracking_ref"] for g in officer.get(f"{BASE}/city").json()["grievances"]}
    assert cases == {world["ref1"]}
    assert officer.get(f"{BASE}/grievances/{world['ref1']}/execution").status_code == 200
    assert officer.get(f"{BASE}/grievances/{world['ref2']}/execution").status_code == 404
    assert officer.get(f"{BASE}/timeline", params={"grievance": world["ref2"]}).status_code == 404
    assert client(world, "citizen").get(f"{BASE}/incidents").status_code == 403


def test_reconcile_is_idempotent_and_hidden_from_the_citizen(world: dict[str, Any]) -> None:
    head = client(world, "head")
    first = head.post(f"{BASE}/incidents/reconcile").json()
    assert first["detected"] >= 1
    again = head.post(f"{BASE}/incidents/reconcile").json()
    assert (again["detected"], again["updated"], again["resolved"]) == (0, 0, 0)
    assert stalled(world, "head")["recorded"] is True
    with psycopg.connect(DSN) as conn:
        conn.execute("SET LOCAL ROLE authenticated")
        conn.execute(
            "SELECT set_config('request.jwt.claim.sub', %s, true)", (str(world["citizen"]),)
        )
        visible = conn.execute(
            "SELECT count(*) FROM app.execution_events WHERE event_type LIKE 'manager.%'"
        ).fetchone()
    assert visible == (0,)


def test_worker_check_records_many_incidents_and_is_repeatable(world: dict[str, Any]) -> None:
    settings = Settings(_env_file=None, database_url=DSN)
    with psycopg.connect(DSN) as conn:
        for _ in range(8):
            conn.execute(
                "INSERT INTO app.workflow_jobs(job_type, grievance_id, department_id, "
                "idempotency_key, status, attempt_count, lease_until, heartbeat_at) VALUES "
                "('department_employee_work', %s, %s, %s, 'LEASED', 1, now() - interval '1 hour', "
                "now() - interval '2 hours')",
                (world["g2"], world["d2"], uuid.uuid4().hex),
                prepare=False,
            )
    first = run_system_check(settings)
    assert first.detected >= 8
    second = run_system_check(settings)
    assert (second.detected, second.updated, second.reopened, second.resolved) == (0, 0, 0, 0)


def test_officer_recovery_is_refused_and_audited(world: dict[str, Any]) -> None:
    incident = stalled(world, "officer")
    response = client(world, "officer").post(
        f"{BASE}/incidents/{incident['incident_id']}/actions",
        json={"operation": "RETRY_JOB", "reason": "Try again"},
    )
    assert response.status_code == 403
    outcome, metadata = audits(world, "manager_incident.retry_job")[-1]
    assert outcome == "DENIED" and metadata["access_result"] == "DENIED"


def test_active_fault_cannot_be_resolved(world: dict[str, Any]) -> None:
    incident = stalled(world, "head")
    response = client(world, "head").post(
        f"{BASE}/incidents/{incident['incident_id']}/actions",
        json={"operation": "RESOLVE", "reason": "Looks fine"},
    )
    assert response.status_code == 409


def test_escalation_keeps_the_evidence_and_changes_nothing_else(world: dict[str, Any]) -> None:
    incident = stalled(world, "officer")
    response = client(world, "officer").post(
        f"{BASE}/incidents/{incident['incident_id']}/actions",
        json={"operation": "ESCALATE", "reason": "Needs a decision"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["next_step_path"] and body["audit_reference"]
    assert body["escalation_packet"]["evidence"] == incident["evidence"]
    assert body["escalation_packet"]["tracking_ref"] == world["ref1"]
    assert stalled(world, "officer")["status"] == "ESCALATED"
    with psycopg.connect(DSN) as conn:
        job = conn.execute(
            "SELECT status, attempt_count FROM app.workflow_jobs WHERE id = %s", (world["job"],)
        ).fetchone()
        stored = conn.execute(
            "SELECT safe_payload->'packet'->>'category' FROM app.execution_events "
            "WHERE correlation_id = %s AND event_type = 'manager.incident.escalated'",
            (incident["incident_id"],),
        ).fetchone()
    assert job == ("LEASED", 1)
    assert stored == ("STALLED_WORKFLOW",)


def test_department_admin_retry_uses_the_existing_service(world: dict[str, Any]) -> None:
    incident = stalled(world, "head")
    head = client(world, "head")
    body = {"operation": "RETRY_JOB", "reason": "Worker restarted, call 9876543210"}
    response = head.post(f"{BASE}/incidents/{incident['incident_id']}/actions", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["audit_reference"]
    results = [m["result"] for _, m in audits(world, "manager_incident.retry_job")]
    assert results[-2:] == ["REQUESTED", "SUCCEEDED"]
    with psycopg.connect(DSN) as conn:
        row = conn.execute(
            "SELECT status FROM app.workflow_jobs WHERE id = %s", (world["job"],)
        ).fetchone()
        notes = conn.execute(
            "SELECT string_agg(safe_payload::text, ' ') FROM app.execution_events "
            "WHERE correlation_id = %s",
            (incident["incident_id"],),
        ).fetchone()
    assert row == ("PENDING",)
    assert notes and "9876543210" not in notes[0]
    after = head.post(f"{BASE}/incidents/reconcile").json()
    assert after["resolved"] >= 1
    assert stalled(world, "head")["status"] == "RESOLVED"
    # The same request again finds no active fault.
    assert (
        head.post(f"{BASE}/incidents/{incident['incident_id']}/actions", json=body).status_code
        == 409
    )


def test_timeline_pages_have_no_gap_or_duplicate(world: dict[str, Any]) -> None:
    head = client(world, "head")
    everything = head.get(f"{BASE}/timeline", params={"limit": 200}).json()["events"]
    assert {e["category"] for e in everything} >= {"grievance", "incident"}
    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 2} | ({"before": cursor} if cursor else {})
        page = head.get(f"{BASE}/timeline", params=params).json()
        seen += [e["event_id"] for e in page["events"]]
        cursor = page["next_cursor"]
        if not page["has_more"]:
            break
    assert seen == [e["event_id"] for e in everything]
    oldest = everything[-1]
    newer = head.get(
        f"{BASE}/timeline",
        params={"after": f"{oldest['occurred_at']}|{oldest['event_id']}", "limit": 200},
    ).json()
    assert newer["order"] == "oldest_first"
    assert [e["event_id"] for e in newer["events"]] == seen[-2::-1]


def test_timeline_filters_and_validation(world: dict[str, Any]) -> None:
    head = client(world, "head")
    only = head.get(f"{BASE}/timeline", params={"category": "incident"}).json()["events"]
    assert only and all(e["category"] == "incident" for e in only)
    assert head.get(f"{BASE}/timeline", params={"category": "nope"}).status_code == 422
    assert head.get(f"{BASE}/timeline", params={"limit": 1000}).status_code == 422
    assert (
        head.get(f"{BASE}/timeline", params={"date_from": "2026-01-01T00:00:00"}).status_code == 422
    )


def propose_change(world: dict[str, Any]) -> tuple[PostgresPhase4Repository, Any]:
    repo = PostgresPhase4Repository(Settings(_env_file=None, database_url=DSN))
    with psycopg.connect(DSN) as conn:
        version = conn.execute(
            "SELECT version FROM app.grievances WHERE id = %s", (world["g1"],)
        ).fetchone()
    assert version
    request = repo.request_action_approval(
        world["head"],
        assignment_id=None,
        work_item_id=None,
        run_id=None,
        grievance_id=world["g1"],
        department_id=world["d1"],
        jurisdiction_id=world["jur"],
        requesting_agent_id=None,
        requesting_revision_id=None,
        tool_name="propose_status_transition",
        action_type="PROPOSE_STATUS_TRANSITION",
        target_id=str(world["g1"]),
        action_payload={"to_status": "NEEDS_CLARIFICATION"},
        expected_case_version=version[0],
        scope_snapshot={},
        rationale="Synthetic",
        execution_idempotency_key=uuid.uuid4().hex,
        is_system_worker=True,
    )
    return repo, request


@pytest.mark.parametrize("change", ["case changed", "new evidence", "expired"])
def test_waiting_approval_cannot_run_on_outdated_information(
    world: dict[str, Any], change: str
) -> None:
    """Requests stay open for 36 hours, so each of these must stop one from being approved."""
    repo, request = propose_change(world)
    left = request.expires_at - datetime.now(UTC)
    assert timedelta(hours=35, minutes=59) < left <= timedelta(hours=36)
    with psycopg.connect(DSN) as conn:
        if change == "case changed":
            conn.execute(
                "UPDATE app.grievances SET version = version + 1 WHERE id = %s", (world["g1"],)
            )
        elif change == "new evidence":
            conn.execute(
                "INSERT INTO app.audit_events(grievance_id, actor_kind, action, target_table, "
                "target_id, outcome, occurred_at) VALUES (%s, 'system', "
                "'approval.evidence_updated_while_pending', 'app.grievances', %s, 'SUCCEEDED', "
                "clock_timestamp())",
                (world["g1"], str(world["g1"])),
            )
        else:
            conn.execute(
                "UPDATE app.ai_action_approvals SET expires_at = now() - interval '1 minute' "
                "WHERE id = %s",
                (request.id,),
            )
    with pytest.raises(HTTPException) as refused:
        repo.decide_and_execute_approval(
            world["head"],
            request.id,
            ApprovalDecisionRequest(decision="approve", decision_note="Synthetic approval"),
        )
    assert refused.value.status_code == 409
    with psycopg.connect(DSN) as conn:
        row = conn.execute(
            "SELECT a.status, g.status FROM app.ai_action_approvals a "
            "JOIN app.grievances g ON g.id = a.grievance_id WHERE a.id = %s",
            (request.id,),
        ).fetchone()
    assert row == ("EXPIRED" if change == "expired" else "FAILED", "IN_PROGRESS")


def test_valid_approval_runs_and_its_content_stays_read_only(world: dict[str, Any]) -> None:
    repo, request = propose_change(world)
    _, executed, _ = repo.decide_and_execute_approval(
        world["head"],
        request.id,
        ApprovalDecisionRequest(decision="approve", decision_note="Synthetic approval"),
    )
    assert executed
    with psycopg.connect(DSN) as conn:
        row = conn.execute(
            "SELECT a.status, g.status FROM app.ai_action_approvals a "
            "JOIN app.grievances g ON g.id = a.grievance_id WHERE a.id = %s",
            (request.id,),
        ).fetchone()
        writable = {
            column
            for (column,) in conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'app' AND table_name = 'ai_action_approvals' "
                "AND has_column_privilege('authenticated', 'app.ai_action_approvals', "
                "column_name, 'UPDATE')"
            )
        }
    assert row == ("EXECUTED", "NEEDS_CLARIFICATION")
    assert writable == {"status", "decision_note", "updated_at", "executed_at", "execution_result"}
