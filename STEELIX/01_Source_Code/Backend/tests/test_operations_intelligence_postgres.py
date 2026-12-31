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
from app.features.department_ai.dependencies import get_department_ai_service
from app.features.department_ai.phase4_repository import PostgresPhase4Repository
from app.features.department_ai.phase4_schemas import ApprovalDecisionRequest
from app.features.department_ai.repository import PostgresDepartmentAiRepository
from app.features.department_ai.service import DepartmentAiService
from app.features.operations_intelligence import controls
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
    app.dependency_overrides[get_department_ai_service] = lambda: DepartmentAiService(
        PostgresDepartmentAiRepository(settings)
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


def act(world: dict[str, Any], who: str, incident_id: str, **body: Any) -> Any:
    return client(world, who).post(
        f"{BASE}/incidents/{incident_id}/actions", json={"reason": "Synthetic reason"} | body
    )


def test_plan_acceptance_three_channel_faults_one_pause_and_one_packet(
    world: dict[str, Any],
) -> None:
    """Dev C acceptance: failed media, a lost mailbox and an uncertain call stay three faults."""
    media, mailbox, call, event = (uuid.uuid4() for _ in range(4))
    with psycopg.connect(DSN) as conn:
        agent = conn.execute(
            "INSERT INTO app.department_agents(department_id, employee_name, purpose, "
            "instructions, model_provider, model_name, temperature, scope_mode) VALUES "
            "(%s, 'Assistant', 'Test', 'Help.', 'google_gemini', 'gemini-2.5-flash', 0.2, "
            "'department_all') ON CONFLICT (department_id) DO UPDATE SET purpose = 'Test' "
            "RETURNING id",
            (world["d1"],),
        ).fetchone()
        assert agent
        conn.execute(
            "INSERT INTO app.department_mailbox_connections(id, department_id, provider, "
            "secret_ref, status, last_sync_error) VALUES "
            "(%s, %s, 'gmail_oauth', 'synthetic-ref', 'error', 'SECRET refresh token expired')",
            (mailbox, world["d1"]),
        )
        conn.execute(
            "INSERT INTO app.twilio_webhook_events(id, event_kind, account_sid, message_sid, "
            "event_fingerprint) VALUES (%s, 'inbound_message', 'AC0', %s, %s)",
            (event, f"SM{event.hex}", event.hex),
        )
        conn.execute(
            "INSERT INTO app.whatsapp_inbound_attachments(id, webhook_event_id, grievance_id, "
            "filename, size_bytes, validation_status, rejection_reason) VALUES "
            "(%s, %s, %s, 'photo.jpg', 0, 'FAILED_FETCH', 'SECRET url')",
            (media, event, world["g1"]),
        )
        conn.execute(
            "INSERT INTO app.contractor_communication_logs(id, grievance_id, audience, channel, "
            "event_stage, recipient_masked, body_preview, delivery_status, idempotency_key, "
            "attempted_at) VALUES (%s, %s, 'CONTRACTOR', 'PHONE_CALL', 'PHONE_FALLBACK', '***', "
            "'x', 'SENT', %s, now() - interval '1 hour')",
            (call, world["g1"], call.hex),
        )

    wanted = {
        str(media): "MEDIA_PROCESSING_FAILED",
        str(mailbox): "MAILBOX_UNAVAILABLE",
        str(call): "CALL_OUTCOME_UNCERTAIN",
    }

    def found(who: str) -> dict[str, dict[str, Any]]:
        listing = client(world, who).get(f"{BASE}/incidents")
        assert "SECRET" not in listing.text
        return {
            i["source_record_id"]: i
            for i in listing.json()["items"]
            if i["source_record_id"] in wanted
        }

    incidents = found("officer")
    assert {k: i["category"] for k, i in incidents.items()} == wanted
    assert len({i["incident_id"] for i in incidents.values()}) == 3
    assert all(i["department_id"] == str(world["d1"]) for i in incidents.values())

    head = client(world, "head")
    head.post(f"{BASE}/incidents/reconcile")
    again = head.post(f"{BASE}/incidents/reconcile").json()
    assert (again["detected"], again["updated"]) == (0, 0)

    # Pausing calls: refused to department staff, bounded, audited, and it really stops them.
    uncertain = incidents[str(call)]["incident_id"]
    assert act(world, "head", uncertain, operation="PAUSE_CHANNEL").status_code == 403
    assert act(world, "admin", uncertain, operation="PAUSE_CHANNEL", minutes=999).status_code == 422
    paused = act(world, "admin", uncertain, operation="PAUSE_CHANNEL", minutes=30)
    assert paused.status_code == 200, paused.text
    settings = Settings(_env_file=None, database_url=DSN)
    active = controls.active_controls(settings)["VOICE"]
    assert timedelta(minutes=29) < active.expires_at - datetime.now(UTC) <= timedelta(minutes=30)
    assert controls.channel_paused(settings, "VOICE")
    assert not controls.channel_paused(settings, "EMAIL")
    assert act(world, "admin", uncertain, operation="RETRY_JOB").status_code == 409
    lifted = client(world, "admin").post(
        f"{BASE}/controls", json={"operation": "LIFT", "target": "VOICE", "reason": "Fixed now"}
    )
    assert lifted.status_code == 200 and not controls.channel_paused(settings, "VOICE")

    # One complete packet, for one independent reviewer, linked once.
    failed = incidents[str(media)]["incident_id"]
    escalated = act(world, "officer", failed, operation="ESCALATE")
    assert escalated.status_code == 200, escalated.text
    packet = escalated.json()["escalation_packet"]
    assert packet["policy_version"] == "V1" and packet["level"] == 1
    assert packet["assigned_reviewer"] == {"user_id": str(world["head"]), "role": "admin"}
    assert packet["next_permitted_action"] and packet["blockers"]
    assert {"job_attempts", "contractor_assignments", "messages"} == set(packet["attempts"])
    assert "SECRET" not in escalated.text
    assert act(world, "officer", failed, operation="ESCALATE").status_code == 409
    current = found("officer")[str(media)]
    assert (current["escalation_level"], current["assigned_reviewer_role"]) == (1, "admin")
    assert current["human_intervention_required"] is False


def test_a_missed_review_moves_one_level_and_then_needs_a_person(world: dict[str, Any]) -> None:
    incident = next(
        i
        for i in client(world, "head").get(f"{BASE}/incidents").json()["items"]
        if i["category"] == "MEDIA_PROCESSING_FAILED" and i["status"] == "ESCALATED"
    )

    def expire() -> None:
        with psycopg.connect(DSN) as conn:
            conn.execute(
                "INSERT INTO app.execution_events(event_type, schema_version, actor_kind, "
                "actor_id, correlation_id, safe_payload) SELECT event_type, 1, 'system', 'test', "
                "correlation_id, jsonb_set(safe_payload, '{packet,review_due_at}', "
                "to_jsonb((now() - interval '1 hour')::text)) FROM app.execution_events "
                "WHERE correlation_id = %s AND event_type = 'manager.incident.escalated' "
                "ORDER BY seq_id DESC LIMIT 1",
                (incident["incident_id"],),
            )

    expire()
    second = act(world, "officer", incident["incident_id"], operation="ESCALATE")
    assert second.status_code == 200, second.text
    assert second.json()["escalation_packet"]["level"] == 2
    expire()
    assert act(world, "officer", incident["incident_id"], operation="ESCALATE").status_code == 409
    after = next(
        i
        for i in client(world, "officer").get(f"{BASE}/incidents").json()["items"]
        if i["incident_id"] == incident["incident_id"]
    )
    assert after["human_intervention_required"] is True


def test_paused_whatsapp_keeps_messages_and_lower_concurrency_reaches_the_worker(
    world: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.features.whatsapp import repository as whatsapp
    from app.jobs.workflow_worker import PostgresWorkflowWorker

    settings = Settings(
        _env_file=None, database_url=DSN, whatsapp_enabled=True, whatsapp_send_enabled=True
    )
    drained: list[int] = []
    monkeypatch.setattr(
        whatsapp, "dispatch_queued_whatsapp_outbox", lambda *_, **__: drained.append(1) or 1
    )
    worker = PostgresWorkflowWorker(settings)
    api = client(world, "admin")
    pause = {"operation": "PAUSE_CHANNEL", "target": "WHATSAPP", "reason": "Token refused"}
    assert api.post(f"{BASE}/controls", json=pause).status_code == 200
    assert worker.run_whatsapp_outbox_cycle() == 0 and drained == []
    assert api.post(f"{BASE}/controls", json=pause | {"operation": "LIFT"}).status_code == 200
    assert worker.run_whatsapp_outbox_cycle() == 1 and drained == [1]

    slower = {"operation": "LOWER_CONCURRENCY", "target": "AI_JOBS", "reason": "Provider is slow"}
    assert api.post(f"{BASE}/controls", json=slower | {"concurrency_limit": 4}).status_code == 422
    assert api.post(f"{BASE}/controls", json=slower | {"concurrency_limit": 2}).status_code == 200
    assert controls.job_concurrency(settings, worker.max_concurrency) == 2
    listing = client(world, "officer").get(f"{BASE}/controls").json()
    assert listing["may_change"] is False
    assert [c["target"] for c in listing["items"]] == ["AI_JOBS"]
    denied = client(world, "head").post(f"{BASE}/controls", json=slower | {"operation": "LIFT"})
    assert denied.status_code == 403
    assert api.post(f"{BASE}/controls", json=slower | {"operation": "LIFT"}).status_code == 200
    assert api.post(f"{BASE}/controls", json=slower | {"operation": "LIFT"}).status_code == 409


def test_config_proposal_is_decided_by_a_platform_admin_and_can_be_rolled_back(
    world: dict[str, Any],
) -> None:
    head, admin = client(world, "head"), client(world, "admin")
    path = f"{BASE}/config-proposals"
    department = str(world["d1"])
    body = {
        "department_id": department,
        "changes": {"limits": {"max_daily_runs": 50}},
        "reason": "Daily limit is too high for this team",
    }
    assert client(world, "officer").post(path, json=body).status_code == 403
    other = head.post(path, json=body | {"department_id": str(world["d2"])})
    assert other.status_code == 404

    def limit() -> tuple[int, int | None]:
        view = admin.get(path).json()
        mine = next(e for e in view["employees"] if e["department_id"] == department)
        return mine["limits"].get("max_daily_runs", 200), mine["published_revision"]

    # A department without an employee has nothing to change.
    nobody = admin.post(path, json=body | {"department_id": str(world["d2"])})
    assert nobody.status_code == 409
    assert head.post(path, json=body | {"changes": {}}).status_code == 422
    assert head.post(path, json=body | {"changes": {"auto_close": True}}).status_code == 422
    # A first published version, so there is something to return to.
    first = head.post(path, json=body | {"changes": {"limits": {"max_daily_runs": 150}}})
    assert first.status_code == 201, first.text
    decide = f"{path}/{first.json()['proposal_id']}/decision"
    yes = {"decision": "approve", "reason": "Agreed"}
    assert head.post(decide, json=yes).status_code == 403
    approved = admin.post(decide, json=yes)
    assert approved.status_code == 200, approved.text
    assert limit() == (150, 1)
    assert admin.post(decide, json=yes).status_code == 409

    second = head.post(path, json=body).json()
    stale = head.post(path, json=body | {"changes": {"limits": {"timeout_seconds": 60}}}).json()
    assert second["differences"] == [{"field": "max_daily_runs", "before": "150", "after": "50"}]
    assert admin.post(f"{path}/{second['proposal_id']}/decision", json=yes).status_code == 200
    assert limit() == (50, 2)
    # Written against an older version, so it may not overwrite the newer one.
    assert admin.post(f"{path}/{stale['proposal_id']}/decision", json=yes).status_code == 409

    back = {"decision": "rollback", "reason": "Too low in practice"}
    returned = admin.post(f"{path}/{second['proposal_id']}/decision", json=back)
    assert returned.status_code == 200, returned.text
    assert returned.json()["status"] == "ROLLED_BACK"
    assert limit() == (150, 3)
    assert {p["department_id"] for p in head.get(path).json()["items"]} == {department}


def test_costs_show_recorded_usage_to_platform_admins_only(world: dict[str, Any]) -> None:
    provider = f"synthetic-{uuid.uuid4().hex[:8]}"  # a reused database keeps older rows
    with psycopg.connect(DSN) as conn:
        conn.execute(
            "INSERT INTO app.provider_budget_windows(provider_name, window_kind, window_start, "
            "requests_used, tokens_used, budget_blocked_count) VALUES (%s, 'day', "
            "date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC', 7, 900, 0) "
            "ON CONFLICT DO NOTHING",
            (provider,),
        )
    assert client(world, "head").get(f"{BASE}/costs").status_code == 403
    view = client(world, "admin").get(f"{BASE}/costs").json()
    lines = {i["key"]: i for i in view["items"]}
    assert (
        lines[f"{provider}:requests"]["value"] == 7 and lines[f"{provider}:tokens"]["value"] == 900
    )
    assert lines["whatsapp:usd"]["value"] is None
    assert view["unavailable_sources"] == []


def test_exact_place_is_sent_only_when_confirmed_and_not_protected(world: dict[str, Any]) -> None:
    def place() -> tuple[Any, str]:
        cases = client(world, "officer").get(f"{BASE}/city").json()["grievances"]
        mine = next((c for c in cases if c["grievance_id"] == str(world["g1"])), None)
        # A sensitive case may be hidden from this officer altogether.
        return (mine["position"], mine["location_basis"]) if mine else (None, "hidden")

    def change(sql: str) -> None:
        with psycopg.connect(DSN) as conn:
            conn.execute(sql, (world["g1"],))

    change(
        "INSERT INTO app.grievance_locations(grievance_id, exact_point, location_source, "
        "accuracy_metres) VALUES (%s, extensions.ST_SetSRID(extensions.ST_MakePoint("
        "77.29307, 19.11157), 4326)::extensions.geography, 'UNKNOWN', 12)"
    )
    assert place()[0] is None  # nobody confirmed this point
    change(
        "UPDATE app.grievance_locations SET location_source = 'BROWSER_GPS_CONFIRMED', "
        "consent_granted_at = now(), confirmed_by_citizen_at = now() WHERE grievance_id = %s"
    )
    position, basis = place()
    assert basis == "confirmed_point"
    assert position == {
        "latitude": pytest.approx(19.11157),
        "longitude": pytest.approx(77.29307),
        "accuracy_metres": 12,
    }
    other = client(world, "head").get(f"{BASE}/city").json()["grievances"]
    assert str(world["g2"]) not in {c["grievance_id"] for c in other}
    for column in ("identity_hiding", "is_sensitive"):
        change(f"UPDATE app.grievances SET {column} = true WHERE id = %s")  # noqa: S608
        assert place()[0] is None
        change(f"UPDATE app.grievances SET {column} = false WHERE id = %s")  # noqa: S608
