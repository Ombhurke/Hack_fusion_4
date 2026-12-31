"""Offline regression tests for Manager workforce monitoring, scoping, voice readiness & safe recovery."""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.operations_intelligence import manager_chat
from app.features.operations_intelligence import manager_ui_blocks as ui_blocks
from app.features.operations_intelligence import manager_workforce as workforce
from app.features.operations_intelligence import repository as repo
from app.features.operations_intelligence.detection import Finding, Snapshot
from tests.test_manager_agent_onboarding import _make_v4_bundle


class _Result:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def fetchone(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


def _make_ids():
    from app.features.operations_intelligence import employee_onboarding as onboarding
    from tests.test_manager_agent_onboarding import _state_from_preview_entry

    base_bundle = _make_v4_bundle()
    base_preview = onboarding.build_onboarding_preview_from_bundle(base_bundle)
    d002_entry = next(e for e in base_preview["departments"] if e["source_department_id"] == "D002")
    d002_state = _state_from_preview_entry(d002_entry, draft_version=1, rev=1)
    bundle = onboarding.OnboardingReferenceBundle(
        policy_snapshot_id=base_bundle.policy_snapshot_id,
        policy_version=base_bundle.policy_version,
        departments=base_bundle.departments,
        jurisdictions=base_bundle.jurisdictions,
        categories=base_bundle.categories,
        local_rules=base_bundle.local_rules,
        existing_employees={d002_state.department_id: d002_state},
        default_provider="google_gemini",
        default_model="gemini-2.5-flash",
        sla_days_by_category=base_bundle.sla_days_by_category,
        identity_hiding_category_ids=base_bundle.identity_hiding_category_ids,
        data_source="fixture",
    )
    by_code = {d.source_department_id: d for d in bundle.departments}
    return bundle, by_code["D002"], by_code["D022"]


def _make_settings(voice_db: Path | None = None) -> Settings:
    return Settings(
        database_url="postgresql://offline",
        llm_provider="google_gemini",
        llm_model="gemini-2.5-flash",
        gemini_api_key="test-key-offline",
        whatsapp_enabled=False,
        whatsapp_send_enabled=False,
        phone_otp_enabled=False,
        phone_otp_send_enabled=False,
        email_delivery_mode="disabled",
        hackfusion_strict_profile=True,
    )


def _setup_common(monkeypatch: pytest.MonkeyPatch, *, is_platform_admin: bool = True):
    admin_id = uuid.uuid4()
    admin = AuthenticatedCitizen(user_id=admin_id, email="admin@example.test")
    settings = _make_settings()
    bundle, d002, d022 = _make_ids()
    events: list[dict[str, Any]] = []
    seq = 0

    def _scope(_actor: AuthenticatedCitizen, _s: Settings) -> repo.Scope:
        return repo.Scope(
            is_platform_admin=is_platform_admin,
            is_department_admin=not is_platform_admin,
            department_ids=(str(d002.id),),
            grievance_ids=(),
            truncated=False,
        )

    def _append(
        _conn: Any,
        event_type: str,
        correlation_id: uuid.UUID,
        payload: dict[str, Any],
        *,
        actor_kind: str,
        actor_id: str,
    ):
        nonlocal seq
        seq += 1
        now = datetime.now(UTC)
        events.append(
            {
                "seq_id": seq,
                "event_type": event_type,
                "correlation_id": str(correlation_id),
                "actor_kind": actor_kind,
                "actor_id": actor_id,
                "safe_payload": dict(payload),
                "occurred_at": now,
            }
        )
        return now

    def _load(_conn: Any, prefix: str, *, correlation_id: uuid.UUID | None = None):
        full = f"manager.{prefix}."
        return [
            e
            for e in events
            if e["event_type"].startswith(full)
            and (correlation_id is None or e["correlation_id"] == str(correlation_id))
        ]

    monkeypatch.setattr(repo, "resolve_scope", _scope)
    monkeypatch.setattr(repo, "lock_ledger", lambda _c: None)
    monkeypatch.setattr(repo, "append_manager_event", _append)
    monkeypatch.setattr(repo, "load_manager_events", _load)
    return admin, settings, bundle, d002, d022, events


def test_list_workforce_workload_flags_d022_dead_letter_d002_open_cases_and_missing_heartbeat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _admin, _settings, bundle, d002, d022, _events = _setup_common(monkeypatch)
    stale_hb = datetime.now(UTC) - timedelta(hours=3)

    def _fake_safe_query(_conn: Any, sql: str, _params: tuple[Any, ...] = ()):
        if "FROM app.department_agents" in sql:
            return (
                [
                    {
                        "department_id": str(d002.id),
                        "source_department_id": "D002",
                        "department_name": d002.department_name,
                        "employee_id": str(uuid.uuid4()),
                        "employee_status": "active",
                        "active_published_revision_id": str(uuid.uuid4()),
                        "published_revision": 1,
                    },
                    {
                        "department_id": str(d022.id),
                        "source_department_id": "D022",
                        "department_name": d022.department_name,
                        "employee_id": None,
                        "employee_status": None,
                        "active_published_revision_id": None,
                        "published_revision": None,
                    },
                ],
                None,
            )
        if "count(*) FILTER (WHERE status = 'LEASED'" in sql and "GROUP BY" not in sql:
            return ([{"active_leases": 0, "latest_heartbeat_at": stale_hb}], None)
        if "FROM app.grievances" in sql:
            return (
                [
                    {
                        "dept_id": str(d002.id),
                        "total_grievances": 6,
                        "open_grievances": 6,
                        "resolved_or_closed": 0,
                        "triage_pending": 5,
                        "assigned": 1,
                        "in_progress": 0,
                    },
                    {
                        "dept_id": str(d022.id),
                        "total_grievances": 1,
                        "open_grievances": 1,
                        "resolved_or_closed": 0,
                        "triage_pending": 1,
                        "assigned": 0,
                        "in_progress": 0,
                    },
                ],
                None,
            )
        if "FROM app.workflow_jobs j" in sql:
            return (
                [
                    {
                        "dept_id": str(d002.id),
                        "pending_jobs": 0,
                        "leased_jobs": 0,
                        "active_leases": 0,
                        "completed_jobs": 16,
                        "failed_jobs": 0,
                        "dead_letter_jobs": 0,
                        "latest_heartbeat_at": None,
                        "error_codes": [],
                    },
                    {
                        "dept_id": str(d022.id),
                        "pending_jobs": 0,
                        "leased_jobs": 0,
                        "active_leases": 0,
                        "completed_jobs": 1,
                        "failed_jobs": 0,
                        "dead_letter_jobs": 1,
                        "latest_heartbeat_at": None,
                        "error_codes": ["V4_EMPLOYEE_NOT_PUBLISHED"],
                    },
                ],
                None,
            )
        if "FROM app.v4_workflow_threads" in sql:
            return (
                [
                    {
                        "dept_id": str(d002.id),
                        "waiting_threads": 6,
                        "dead_letter_threads": 0,
                        "running_threads": 0,
                        "completed_threads": 0,
                    },
                    {
                        "dept_id": str(d022.id),
                        "waiting_threads": 0,
                        "dead_letter_threads": 1,
                        "running_threads": 0,
                        "completed_threads": 0,
                    },
                ],
                None,
            )
        return ([], None)

    monkeypatch.setattr(workforce, "_safe_query", _fake_safe_query)
    out = workforce.list_workforce_workload(object(), bundle)

    assert out["worker_liveness"]["active_leases"] == 0
    assert out["worker_liveness"]["heartbeat_status"] == "stale"

    by_code = {r["source_department_id"]: r for r in out["departments"]}
    # D002: 16 COMPLETED jobs != 0 open cases! 6 waiting threads.
    assert by_code["D002"]["completed_jobs"] == 16
    assert by_code["D002"]["open_grievances"] == 6
    assert by_code["D002"]["waiting_threads"] == 6
    assert by_code["D002"]["completed_jobs_with_open_cases"] is True
    assert by_code["D002"]["workforce_state"] == "waiting"

    # D022: DEAD_LETTER V4_EMPLOYEE_NOT_PUBLISHED beats unconfigured.
    assert by_code["D022"]["dead_letter_jobs"] == 1
    assert "V4_EMPLOYEE_NOT_PUBLISHED" in by_code["D022"]["error_codes"]
    assert by_code["D022"]["workforce_state"] == "failed"

    blocks = ui_blocks.build_ui_blocks_for_tool(
        tool_name="workforce.list_workload",
        outcome="SUCCEEDED",
        result_payload=out,
        duration_ms=12,
        source_refs=["app.workflow_jobs"],
    )
    wf_block = next(b for b in blocks if b["type"] == "workforce_table")
    assert wf_block["active_leases"] == 0
    assert wf_block["heartbeat_status"] == "stale"
    assert any(r["source_department_id"] == "D002" and r["completed_jobs_with_open_cases"] for r in wf_block["rows"])


def test_overview_and_department_metrics_enforce_strict_department_scope_and_cost_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin, settings, bundle, d002, d022, _events = _setup_common(monkeypatch)
    now = datetime.now(UTC)

    @contextmanager
    def _fake_tx(_s: Any, actor_user_id: Any = None):
        yield object()

    monkeypatch.setattr(manager_chat, "open_backend_service_transaction", _fake_tx)
    monkeypatch.setattr(
        repo,
        "load_snapshot",
        lambda _c, _s: (
            Snapshot(
                grievances=[
                    {"id": "g-d002", "department_id": str(d002.id), "status": "TRIAGE_PENDING", "priority": "MEDIUM"},
                    {"id": "g-d022", "department_id": str(d022.id), "status": "TRIAGE_PENDING", "priority": "HIGH"},
                ],
                jobs=[
                    {
                        "id": "j-1",
                        "job_type": "v4_durable_workflow_step",
                        "attempt_count": 1,
                        "department_id": str(d002.id),
                        "grievance_id": "g-d002",
                        "status": "COMPLETED",
                        "heartbeat_at": None,
                    },
                    {
                        "id": "j-2",
                        "job_type": "v4_durable_workflow_step",
                        "attempt_count": 3,
                        "department_id": str(d022.id),
                        "grievance_id": "g-d022",
                        "status": "DEAD_LETTER",
                        "last_error_code": "V4_EMPLOYEE_NOT_PUBLISHED",
                    },
                ],
            ),
            repo.Loaded(rows={"workflows": []}, unavailable=[]),
        ),
    )

    class _Inc:
        def __init__(self, dept_id: str) -> None:
            self.status = "ESCALATED"
            self.finding = {"department_id": dept_id}
            self.resolved_at = None

    monkeypatch.setattr(
        repo,
        "load_ledger",
        lambda _c, _s: {"i1": _Inc(str(d002.id)), "i2": _Inc(str(d022.id))},
    )
    monkeypatch.setattr(
        repo,
        "load_costs",
        lambda _c, _start: repo.Loaded(rows={"costs": []}, unavailable=[]),
    )

    ctx = manager_chat._ToolContext(
        actor=admin,
        settings=settings,
        session_id=uuid.uuid4(),
        turn_id=uuid.uuid4(),
        selected_department_id=None,
        referenced_proposal_ids=[],
        pending_recovery_proposals=[],
        bundle_cache=bundle,
    )

    ov_tool = manager_chat._TOOLS_BY_NAME["operations.overview"]
    ov_status, ov_res, _ = manager_chat._execute_tool(
        ov_tool, {"department": "D002"}, ctx
    )
    assert ov_status == "SUCCEEDED"
    assert ov_res["escalated_incidents_count"] == 1
    assert ov_res["dead_letter_count"] == 0
    assert ov_res["completed_jobs_count"] == 1
    assert ov_res["open_grievances_count"] == 1
    assert ov_res["worker_liveness"]["heartbeat_status"] == "missing"

    # Naive timestamp in lease_until must NOT raise TypeError.
    monkeypatch.setattr(
        repo,
        "load_snapshot",
        lambda _c, _s: (
            Snapshot(
                jobs=[
                    {
                        "id": "j-naive",
                        "job_type": "v4_durable_workflow_step",
                        "attempt_count": 1,
                        "workflow_run_id": None,
                        "created_at": now,
                        "department_id": str(d002.id),
                        "status": "LEASED",
                        "lease_until": (now + timedelta(minutes=5)).replace(tzinfo=None),
                    }
                ]
            ),
            repo.Loaded(rows={"workflows": []}, unavailable=[]),
        ),
    )
    ov_status2, ov_res2, _ = manager_chat._execute_tool(
        ov_tool, {"department": "D002"}, ctx
    )
    assert ov_status2 == "SUCCEEDED"
    assert ov_res2["worker_liveness"]["active_leases"] == 1

    # Department metrics must scope to D002 and mark cost_scope honestly as global_unattributed.
    m_tool = manager_chat._TOOLS_BY_NAME["operations.department_metrics"]
    m_status, m_res, _ = manager_chat._execute_tool(
        m_tool, {"department": "D002", "period_days": 30}, ctx
    )
    assert m_status == "SUCCEEDED"
    assert m_res["department_filter"] == "D002"
    assert m_res["cost_scope"] == "global_unattributed"


def test_voice_bridge_readiness_handles_missing_db_and_redacts_pii(
    tmp_path: Path,
) -> None:
    settings = _make_settings()
    missing = workforce.read_voice_bridge_readiness(settings, db_path=tmp_path / "missing.sqlite3")
    assert missing["db_available"] is False
    assert missing["unavailable_reason"] is not None
    assert missing["call_counts_by_state"] is None

    db_file = tmp_path / "calls.sqlite3"
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        """
        CREATE TABLE calls (
            id TEXT PRIMARY KEY,
            state TEXT,
            error_code TEXT,
            to_number TEXT,
            created_at TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO calls (id, state, error_code, to_number, created_at) VALUES (?, ?, ?, ?, ?)",
        ("call-1", "failed", "TWILIO_BUSY", "+919999999999", "2026-12-30T00:00:00Z"),
    )
    conn.execute(
        "INSERT INTO calls (id, state, error_code, to_number, created_at) VALUES (?, ?, ?, ?, ?)",
        ("call-2", "completed", None, "+918888888888", "2026-12-30T00:05:00Z"),
    )
    conn.commit()
    conn.close()

    ok = workforce.read_voice_bridge_readiness(settings, db_path=db_file)
    assert ok["db_available"] is True
    assert ok["call_counts_by_state"]["failed"] == 1
    assert ok["recent_error_codes"]["TWILIO_BUSY"] == 1
    assert "+919999999999" not in str(ok)

    # Reserved URI characters (#, %, spaces) in Windows/POSIX paths MUST still open read-only!
    special_dir = tmp_path / "voice #1 100% ready"
    special_dir.mkdir()
    special_db = special_dir / "calls #1 %20.sqlite3"
    special_db.write_bytes(db_file.read_bytes())
    special_ok = workforce.read_voice_bridge_readiness(settings, db_path=special_db)
    assert special_ok["db_available"] is True
    assert special_ok["unavailable_reason"] is None
    assert special_ok["call_counts_by_state"]["failed"] == 1
    assert special_ok["recent_error_codes"]["TWILIO_BUSY"] == 1


def test_recovery_proposal_blocks_unpublished_employee_and_rejects_stale_hash_and_non_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin, settings, _bundle, _d002, d022, _events = _setup_common(monkeypatch, is_platform_admin=True)
    job_id = str(uuid.uuid4())
    live_job = {
        "id": job_id,
        "status": "DEAD_LETTER",
        "last_error_code": "V4_EMPLOYEE_NOT_PUBLISHED",
        "attempt_count": 3,
        "grievance_id": str(uuid.uuid4()),
        "tracking_ref": "LS-2026-5683925B",
        "case_version": 2,
        "department_id": str(d022.id),
        "source_department_id": "D022",
        "emp_published": False,
    }

    @contextmanager
    def _fake_tx(_s: Any, actor_user_id: Any = None):
        yield object()

    monkeypatch.setattr(workforce, "open_backend_service_transaction", _fake_tx)
    monkeypatch.setattr(workforce, "_safe_query", lambda _c, _sql, _p=(): ([live_job], None))

    blocked = workforce.create_recovery_proposal(
        admin,
        settings,
        operation="RETRY_JOB",
        target_id=job_id,
        reason="Retry D022 dead letter",
    )
    assert blocked["permissible"] is False
    assert blocked["status"] == "BLOCKED"
    assert blocked["blocked_reason"] == "EMPLOYEE_STILL_UNPUBLISHED"
    assert blocked["executed"] is False
    assert blocked["worker_started"] is False

    # Even attempting approve with correct SHA must return 409 because proposal is BLOCKED.
    with pytest.raises(HTTPException) as exc_blocked:
        workforce.decide_recovery_proposal(
            admin,
            settings,
            uuid.UUID(blocked["proposal_id"]),
            decision="approve",
            reason="Force retry",
            expected_content_sha256=blocked["content_sha256"],
        )
    assert exc_blocked.value.status_code == 409

    # Permissible job -> stale hash rejected with 409!
    live_job_ok = {**live_job, "emp_published": True, "last_error_code": "TRANSIENT_TIMEOUT"}
    monkeypatch.setattr(workforce, "_safe_query", lambda _c, _sql, _p=(): ([live_job_ok], None))
    pending = workforce.create_recovery_proposal(
        admin,
        settings,
        operation="RETRY_JOB",
        target_id=job_id,
        reason="Retry transient failure",
    )
    assert pending["permissible"] is True
    assert pending["status"] == "PENDING"
    with pytest.raises(HTTPException) as exc_sha:
        workforce.decide_recovery_proposal(
            admin,
            settings,
            uuid.UUID(pending["proposal_id"]),
            decision="approve",
            reason="Stale hash",
            expected_content_sha256="wrong-sha-value",
        )
    assert exc_sha.value.status_code == 409
    assert "RECOVERY_CONTENT_CHANGED" in str(exc_sha.value.detail)

    # Live case_version drift after proposal creation must return 409 STALE_TARGET (never false success!).
    drifted = {**live_job_ok, "case_version": 3}
    monkeypatch.setattr(workforce, "_safe_query", lambda _c, _sql, _p=(): ([drifted], None))
    with pytest.raises(HTTPException) as exc_drift:
        workforce.decide_recovery_proposal(
            admin,
            settings,
            uuid.UUID(pending["proposal_id"]),
            decision="approve",
            reason="Approve after drift",
            expected_content_sha256=pending["content_sha256"],
        )
    assert exc_drift.value.status_code == 409
    assert "STALE_TARGET" in str(exc_drift.value.detail)

    # Non-platform-admin strictly denied 403!
    non_admin, s2, *_ = _setup_common(monkeypatch, is_platform_admin=False)
    with pytest.raises(HTTPException) as exc_403:
        workforce.list_recovery_proposals(non_admin, s2)
    assert exc_403.value.status_code == 403


def test_recovery_atomic_claim_concurrent_race_dismiss_blocked_crash_unknown_and_batch_fence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading
    import time

    admin, settings, _bundle, _d002, d022, _events = _setup_common(monkeypatch, is_platform_admin=True)
    job_1 = str(uuid.uuid4())
    job_2 = str(uuid.uuid4())
    job_new = str(uuid.uuid4())
    griev_1 = str(uuid.uuid4())
    griev_2 = str(uuid.uuid4())
    lock = threading.Lock()

    @contextmanager
    def _locked_tx(_s: Any, actor_user_id: Any = None):
        yield object()

    def _threadsafe_lock(_c: Any) -> None:
        return None

    # Serialize ledger append/load under a real mutex to simulate Postgres advisory lock across threads.
    orig_append = repo.append_manager_event
    orig_load = repo.load_manager_events

    def _ts_append(conn: Any, et: str, cid: uuid.UUID, payload: dict[str, Any], **kw: Any):
        with lock:
            return orig_append(conn, et, cid, payload, **kw)

    def _ts_load(conn: Any, prefix: str, *, correlation_id: uuid.UUID | None = None):
        with lock:
            return orig_load(conn, prefix, correlation_id=correlation_id)

    monkeypatch.setattr(workforce, "open_backend_service_transaction", _locked_tx)
    monkeypatch.setattr(repo, "lock_ledger", _threadsafe_lock)
    monkeypatch.setattr(repo, "append_manager_event", _ts_append)
    monkeypatch.setattr(repo, "load_manager_events", _ts_load)

    # 1. BLOCKED proposal cannot execute (409) BUT can be safely dismissed via reject!
    blocked_job = {
        "id": job_1,
        "status": "DEAD_LETTER",
        "last_error_code": "V4_EMPLOYEE_NOT_PUBLISHED",
        "attempt_count": 3,
        "workflow_epoch": 1,
        "grievance_id": griev_1,
        "tracking_ref": "LS-2026-BLOCKED",
        "case_version": 2,
        "department_id": str(d022.id),
        "source_department_id": "D022",
        "emp_published": False,
    }
    monkeypatch.setattr(workforce, "_safe_query", lambda _c, _sql, _p=(): ([blocked_job], None))
    blk = workforce.create_recovery_proposal(
        admin, settings, operation="RETRY_JOB", target_id=job_1, reason="Dismiss test"
    )
    assert blk["status"] == "BLOCKED"
    dismissed = workforce.decide_recovery_proposal(
        admin,
        settings,
        uuid.UUID(blk["proposal_id"]),
        decision="reject",
        reason="Dismissing blocked proposal until D022 published",
        expected_content_sha256=blk["content_sha256"],
    )
    assert dismissed["status"] == "REJECTED"
    assert dismissed["executed"] is False
    assert dismissed["worker_started"] is False

    # 2. Epoch drift blocks stale approval!
    ok_job = {**blocked_job, "emp_published": True, "last_error_code": "TRANSIENT_TIMEOUT", "workflow_epoch": 1}
    monkeypatch.setattr(workforce, "_safe_query", lambda _c, _sql, _p=(): ([ok_job], None))
    ep_prop = workforce.create_recovery_proposal(
        admin, settings, operation="RETRY_JOB", target_id=job_1, reason="Epoch check"
    )
    drifted_epoch = {**ok_job, "workflow_epoch": 2}
    monkeypatch.setattr(workforce, "_safe_query", lambda _c, _sql, _p=(): ([drifted_epoch], None))
    with pytest.raises(HTTPException) as exc_ep:
        workforce.decide_recovery_proposal(
            admin,
            settings,
            uuid.UUID(ep_prop["proposal_id"]),
            decision="approve",
            reason="Should fail epoch fence",
            expected_content_sha256=ep_prop["content_sha256"],
        )
    assert exc_ep.value.status_code == 409
    assert "epoch" in str(exc_ep.value.detail).lower()

    # 3. Concurrent approve/approve + approve/reject: ONLY ONE claims & executes!
    monkeypatch.setattr(workforce, "_safe_query", lambda _c, _sql, _p=(): ([ok_job], None))
    race_prop = workforce.create_recovery_proposal(
        admin, settings, operation="RETRY_JOB", target_id=job_1, reason="Race test"
    )
    pid_race = uuid.UUID(race_prop["proposal_id"])
    exec_calls: list[str] = []

    class _SlowOps:
        def retry_job(self, _actor: Any, jid: uuid.UUID, _req: Any) -> None:
            exec_calls.append(str(jid))
            time.sleep(0.08)

    outcomes: list[tuple[str, Any]] = []

    def _run_approve() -> None:
        try:
            r = workforce.decide_recovery_proposal(
                admin,
                settings,
                pid_race,
                decision="approve",
                reason="Concurrent approve",
                expected_content_sha256=race_prop["content_sha256"],
                operations=_SlowOps(),
            )
            outcomes.append(("ok", r))
        except HTTPException as exc:
            outcomes.append(("err", exc.status_code))

    def _run_reject() -> None:
        time.sleep(0.02)
        try:
            r = workforce.decide_recovery_proposal(
                admin,
                settings,
                pid_race,
                decision="reject",
                reason="Concurrent reject",
                expected_content_sha256=race_prop["content_sha256"],
            )
            outcomes.append(("reject_ok", r))
        except HTTPException as exc:
            outcomes.append(("reject_err", exc.status_code))

    t1 = threading.Thread(target=_run_approve)
    t2 = threading.Thread(target=_run_approve)
    t3 = threading.Thread(target=_run_reject)
    t1.start()
    t2.start()
    t3.start()
    t1.join()
    t2.join()
    t3.join()

    # Exact single execution, second approve & reject blocked with 409 while CLAIMING!
    assert exec_calls == [job_1]
    assert sum(1 for k, _ in outcomes if k == "ok") == 1
    assert any(k == "err" and v == 409 for k, v in outcomes)
    assert any(k == "reject_err" and v == 409 for k, v in outcomes)

    # Later replay on already-APPROVED returns replayed=True with ZERO extra executions!
    replay = workforce.decide_recovery_proposal(
        admin,
        settings,
        pid_race,
        decision="approve",
        reason="Idempotent replay",
        expected_content_sha256=race_prop["content_sha256"],
        operations=_SlowOps(),
    )
    assert replay["replayed"] is True
    assert replay["executed"] is True
    assert replay["worker_started"] is False
    assert exec_calls == [job_1]

    # 4. Crash/unexpected exception marks UNKNOWN and blocks automatic duplicate recovery!
    crash_prop = workforce.create_recovery_proposal(
        admin, settings, operation="RETRY_JOB", target_id=job_1, reason="Crash test"
    )
    pid_crash = uuid.UUID(crash_prop["proposal_id"])
    crash_calls = 0

    class _CrashingOps:
        def retry_job(self, _actor: Any, _jid: uuid.UUID, _req: Any) -> None:
            nonlocal crash_calls
            crash_calls += 1
            raise RuntimeError("simulated connection drop mid-dispatch")

    with pytest.raises(HTTPException) as exc_crash:
        workforce.decide_recovery_proposal(
            admin,
            settings,
            pid_crash,
            decision="approve",
            reason="Trigger crash",
            expected_content_sha256=crash_prop["content_sha256"],
            operations=_CrashingOps(),
        )
    assert exc_crash.value.status_code == 500
    assert "RECOVERY_OUTCOME_UNKNOWN" in str(exc_crash.value.detail)

    with pytest.raises(HTTPException) as exc_retry_unknown:
        workforce.decide_recovery_proposal(
            admin,
            settings,
            pid_crash,
            decision="approve",
            reason="Attempt auto-retry after unknown",
            expected_content_sha256=crash_prop["content_sha256"],
            operations=_CrashingOps(),
        )
    assert exc_retry_unknown.value.status_code == 409
    assert "RECOVERY_OUTCOME_UNKNOWN" in str(exc_retry_unknown.value.detail)
    assert crash_calls == 1

    # 5. Batch RECOVER_BLOCKED_CASES binds exact reviewed jobs; newly arrived job is NEVER executed silently!
    reviewed_snapshot_rows = [
        {
            "job_id": job_1,
            "grievance_id": griev_1,
            "tracking_ref": "LS-2026-R1",
            "case_version": 2,
            "workflow_epoch": 1,
            "job_status": "DEAD_LETTER",
            "last_error_code": "V4_EMPLOYEE_NOT_PUBLISHED",
        },
        {
            "job_id": job_2,
            "grievance_id": griev_2,
            "tracking_ref": "LS-2026-R2",
            "case_version": 1,
            "workflow_epoch": 1,
            "job_status": "DEAD_LETTER",
            "last_error_code": "V4_EMPLOYEE_NOT_PUBLISHED",
        },
    ]

    def _batch_query(_c: Any, sql: str, _p: tuple[Any, ...] = ()):
        if "FROM app.departments d" in sql:
            return ([{"dept_id": str(d022.id), "source_department_id": "D022", "emp_published": True}], None)
        if "FROM app.department_agents" in sql:
            return ([{"status": "active", "emp_published": True}], None)
        if "SELECT j.id::text AS job_id, j.grievance_id::text" in sql:
            return (reviewed_snapshot_rows, None)
        if "WHERE j.id = ANY(" in sql:
            return (reviewed_snapshot_rows, None)
        if "SELECT j.id::text AS job_id" in sql and "extra" not in sql and "safe_payload" not in sql:
            return ([{"job_id": job_1}, {"job_id": job_2}, {"job_id": job_new}], None)
        return ([], None)

    monkeypatch.setattr(workforce, "_safe_query", _batch_query)
    batch_prop = workforce.create_recovery_proposal(
        admin, settings, operation="RECOVER_BLOCKED_CASES", target_id="D022", reason="Recover reviewed 2"
    )
    assert batch_prop["status"] == "PENDING"
    assert len(batch_prop["target_snapshot"]["reviewed_jobs"]) == 2

    batch_executed: list[str] = []

    class _BatchOps:
        def retry_job(self, _actor: Any, jid: uuid.UUID, _req: Any) -> None:
            batch_executed.append(str(jid))

    batch_res = workforce.decide_recovery_proposal(
        admin,
        settings,
        uuid.UUID(batch_prop["proposal_id"]),
        decision="approve",
        reason="Approve exact 2",
        expected_content_sha256=batch_prop["content_sha256"],
        operations=_BatchOps(),
    )
    assert batch_res["status"] == "APPROVED"
    assert set(batch_executed) == {job_1, job_2}
    assert job_new not in batch_executed
    assert batch_res["unreviewed_new_jobs_skipped"] == 1
    assert batch_res["worker_started"] is False


def test_historical_policy_card_labeled_unverified_without_mutating_history_and_olostep_readiness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin, settings, bundle, d002, _d022, _events = _setup_common(monkeypatch)
    old_card = {
        "type": "policy_comparison",
        "title": "Effective policy: C001 (Mudkhed)",
        "left_label": "Master policy",
        "right_label": "Effective (Mudkhed)",
        "rows": [
            {"attribute": "Department", "left_value": "D001", "right_value": "D001", "changed": True},
            {"attribute": "SLA days", "left_value": "2", "right_value": "2", "changed": True},
            {"attribute": "Requires human review", "left_value": "inherited", "right_value": "Yes", "changed": True},
        ],
    }
    new_card = {
        "type": "policy_comparison",
        "title": "Effective policy: C001 (Degloor)",
        "left_label": "Master policy",
        "right_label": "Effective (Degloor)",
        "rows": [
            {"attribute": "Department", "left_value": "D021", "right_value": "D001", "changed": True},
            {"attribute": "SLA days", "left_value": "3", "right_value": "2", "changed": True},
            {"attribute": "Requires human review", "left_value": "No", "right_value": "No", "changed": False},
        ],
    }
    msgs = [{"role": "assistant", "ui_blocks": [old_card, new_card]}]
    projected = ui_blocks.reconcile_session_config_diff_cards(msgs, {})
    p_old, p_new = projected[0]["ui_blocks"]
    # Original history dict untouched!
    assert old_card["rows"][0]["left_value"] == "D001"
    # Projected old card clearly labeled historical/unverified with unavailable master values.
    assert p_old["historical_unverified"] is True
    assert p_old["rows"][0]["left_value"] == "unavailable (historical)"
    assert p_old["rows"][1]["left_value"] == "unavailable (historical)"
    assert p_old["rows"][2]["left_value"] == "unavailable (historical)"
    # New verified card untouched!
    assert not p_new.get("historical_unverified")
    assert p_new["rows"][0]["left_value"] == "D021"
    assert p_new["rows"][1]["left_value"] == "3"

    # Metrics UI block explicitly exposes D002 scope & global unattributed cost.
    m_blocks = ui_blocks.build_ui_blocks_for_tool(
        tool_name="operations.department_metrics",
        outcome="SUCCEEDED",
        result_payload={
            "period_days": 30,
            "department_filter": "D002",
            "cost_scope": "global_unattributed",
            "metrics": [],
        },
        duration_ms=5,
        source_refs=["app.grievances"],
    )
    kpi = next(b for b in m_blocks if b["type"] == "kpi_row")
    assert any(i["value"] == "D002" for i in kpi["items"])
    assert any(i["value"] == "Global (unattributed)" for i in kpi["items"])

    # Olostep readiness distinguishes tool configured vs enabled vs live access verified.
    @contextmanager
    def _fake_tx(_s: Any, actor_user_id: Any = None):
        yield object()

    monkeypatch.setattr(manager_chat, "open_backend_service_transaction", _fake_tx)
    ctx = manager_chat._ToolContext(
        actor=admin,
        settings=settings,
        session_id=uuid.uuid4(),
        turn_id=uuid.uuid4(),
        selected_department_id=str(d002.id),
        referenced_proposal_ids=[],
        pending_recovery_proposals=[],
        bundle_cache=bundle,
    )
    r_tool = manager_chat._TOOLS_BY_NAME["policy.research_source"]
    r_status, r_res, _ = manager_chat._execute_tool(
        r_tool, {"policy_source_id": "maha-gov", "explicit_confirm": False}, ctx
    )
    assert r_status == "BLOCKED"
    assert r_res["tool_configured"] is True
    assert r_res["live_access_verified"] is False
    assert r_res["readiness_status"] in {
        "disabled_unconfigured",
        "configured_disabled",
        "enabled_unverified",
        "enabled_missing_credentials",
    }
