"""Regression tests proving QA release blockers #1-#4 are closed."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.core.config import Settings
from app.features.v4_runtime.runner import (
    clear_v4_worker_handlers,
    register_v4_worker_handler,
)
from app.features.v4_runtime.schemas import (
    DurableJobRecord,
    StepOutcome,
    V4RuntimeError,
    WorkflowThreadState,
)
from app.features.v4_studio.service import EmployeePolicyDraft
from app.features.v4_workspace.live_integration import (
    DepartmentAiEmployeeRevisionBackend,
    PostgresWorkspaceDataProvider,
    _resolve_actor_scope_from_db,
)
from app.jobs.workflow_worker import (
    ClaimedWorkflowJob,
    PostgresWorkflowWorker,
    WorkflowJobExecutionError,
)

_MIGRATIONS_DIR = Path(__file__).resolve().parents[4] / "supabase" / "migrations"
_NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def _make_claimed_job(
    *,
    job_type: str = "v4_durable_workflow_step",
    attempt_count: int = 1,
) -> ClaimedWorkflowJob:
    return ClaimedWorkflowJob(
        id=uuid4(),
        job_type=job_type,
        grievance_id=uuid4(),
        workflow_run_id=None,
        idempotency_key=f"test:{uuid4().hex[:8]}",
        attempt_count=attempt_count,
        lease_owner="w-test",
        lease_until=_NOW + timedelta(seconds=60),
    )


def _make_loaded_tuple(
    job: ClaimedWorkflowJob,
    *,
    pinned_rev: str = "v4-qa-rev-1",
    thread_epoch: int = 1,
    job_epoch: int = 1,
    thread_status: str = "READY",
):
    tid = uuid4()
    dur_job = DurableJobRecord(
        job_id=job.id,
        job_type=job.job_type,  # type: ignore[arg-type]
        case_id="case-qa-1",
        thread_id=tid,
        incident_id=None,
        department_code="D001",
        provider_name="gemini",
        workflow_epoch=job_epoch,
        pinned_graph_revision=pinned_rev,
        checkpoint_cursor="start",
        idempotency_key=job.idempotency_key,
        payload={},
        status="LEASED",
        attempt_count=job.attempt_count,
        max_attempts=5,
        lease_owner=job.lease_owner,
        lease_until=job.lease_until,
        heartbeat_at=None,
        wake_at=None,
        next_retry_at=_NOW,
    )
    thread = WorkflowThreadState(
        thread_id=tid,
        case_id="case-qa-1",
        grievance_id=job.grievance_id,
        incident_id=None,
        department_code="D001",
        epoch=thread_epoch,
        revision=1,
        pinned_graph_revision=pinned_rev,
        authority_version=1,
        checkpoint_cursor="start",
        checkpoint_payload={},
        active_lease_owner=job.lease_owner,
        active_lease_epoch=thread_epoch,
        lease_until=job.lease_until,
        status=thread_status,  # type: ignore[arg-type]
        created_at=_NOW,
        updated_at=_NOW,
    )
    return dur_job, thread, {"event_id": "evt-qa-1", "payload": {"kind": "reply"}}


class _FakePgV4Store:
    def __init__(self, loaded, *, wake_cursor: str | None = None) -> None:
        self.loaded = loaded
        self.wake_cursor = wake_cursor
        self.waits_persisted: list[dict[str, object]] = []
        self.completed: list[dict[str, object]] = []
        self.failed: list[dict[str, object]] = []

    def load_thread_and_job(self, job_id: UUID):
        _ = job_id
        return self.loaded

    def persist_wait_and_release_lease(self, **kwargs) -> None:
        self.waits_persisted.append(kwargs)

    def complete_thread_step(self, **kwargs) -> None:
        self.completed.append(kwargs)

    def fail_thread_step(self, **kwargs) -> None:
        self.failed.append(kwargs)

    def record_verified_timer_wake(self, **kwargs) -> str | None:
        _ = kwargs
        return self.wake_cursor


def test_blocker1_worker_executes_registered_handler_and_persists_outcome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_v4_worker_handlers()
    executed: list[str] = []

    def _handler(ctx):
        executed.append(ctx.thread.case_id)
        return StepOutcome(
            outcome_kind="WAIT",
            wait_kind="EVENT_OR_TIMER",
            resume_event_kind="CITIZEN_REPLY",
            wake_at=_NOW + timedelta(days=7),
            cycle_id="cyc-qa-1",
            next_cursor="awaiting_citizen_reply",
            checkpoint_payload={"step": "waiting"},
        )

    register_v4_worker_handler("v4-qa-rev-1", _handler)
    job = _make_claimed_job()
    fake_store = _FakePgV4Store(_make_loaded_tuple(job))
    monkeypatch.setattr(
        "app.features.v4_runtime.store.PostgresV4RuntimeStore",
        lambda _settings: fake_store,
    )

    worker = PostgresWorkflowWorker(settings=Settings(database_url="postgresql://unused"))
    worker._run_v4_runtime_job(job)

    assert executed == ["case-qa-1"]
    assert len(fake_store.waits_persisted) == 1
    assert fake_store.waits_persisted[0]["checkpoint_cursor"] == "awaiting_citizen_reply"
    assert fake_store.waits_persisted[0]["consumed_event_id"] == "evt-qa-1"
    clear_v4_worker_handlers()


def test_blocker1_unregistered_scheduled_wake_fails_without_woken_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_v4_worker_handlers()
    job = _make_claimed_job(job_type="v4_scheduled_wake")
    fake_store = _FakePgV4Store(_make_loaded_tuple(job, pinned_rev="unregistered-rev"))
    monkeypatch.setattr(
        "app.features.v4_runtime.store.PostgresV4RuntimeStore",
        lambda _settings: fake_store,
    )

    worker = PostgresWorkflowWorker(settings=Settings(database_url="postgresql://unused"))
    with pytest.raises(WorkflowJobExecutionError, match="no registered handler") as exc_info:
        worker._run_v4_runtime_job(job)
    assert exc_info.value.retryable is False
    assert fake_store.failed and fake_store.failed[0]["dead_letter"] is True


def test_blocker1_handler_non_retryable_runtime_error_dead_letters_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_v4_worker_handlers()
    register_v4_worker_handler(
        "v4-qa-rev-err",
        lambda _ctx: (_ for _ in ()).throw(
            V4RuntimeError("AUTHORITY_REVOKED", "Revoked mid-step", retryable=False)
        ),
    )
    job = _make_claimed_job()
    fake_store = _FakePgV4Store(_make_loaded_tuple(job, pinned_rev="v4-qa-rev-err"))
    monkeypatch.setattr(
        "app.features.v4_runtime.store.PostgresV4RuntimeStore",
        lambda _settings: fake_store,
    )

    worker = PostgresWorkflowWorker(settings=Settings(database_url="postgresql://unused"))
    with pytest.raises(WorkflowJobExecutionError) as exc_info:
        worker._run_v4_runtime_job(job)
    assert exc_info.value.error_code == "AUTHORITY_REVOKED"
    assert exc_info.value.retryable is False
    assert fake_store.failed[0]["dead_letter"] is True
    clear_v4_worker_handlers()


class _Cursor:
    def __init__(self, one=None, many=None) -> None:
        self._one = one
        self._many = many if many is not None else ([] if one is None else [one])

    def fetchone(self):
        return self._one

    def fetchall(self):
        return self._many


class _FakeStudioDbConn:
    """In-process relational stub preserving inserted revisions across backend instances."""

    def __init__(self) -> None:
        self.queries: list[str] = []
        self.dept_id = uuid4()
        self.agent_id = uuid4()
        self.active_rev_id: str | None = None
        self.draft_version = 1
        self.revisions: list[dict[str, object]] = []

    def execute(self, sql: str, params=None) -> _Cursor:
        self.queries.append(sql)
        low = " ".join(sql.lower().split())
        if "from app.department_agents da" in low and "for update" in low:
            if params and params[0] != "D001":
                return _Cursor(None)
            if "employee_name" in low:
                return _Cursor(
                    (
                        self.agent_id,
                        self.dept_id,
                        self.draft_version,
                        "PWD Coordinator",
                        "Handle roads",
                        "Verify repair proof",
                        "google_gemini",
                        "gemini-2.5-flash",
                        "department_all",
                        [],
                        0.2,
                        [],
                        {},
                        {},
                    )
                )
            return _Cursor((self.agent_id, self.dept_id))
        if "select coalesce(max(revision_number), 0) + 1" in low:
            return _Cursor((len(self.revisions) + 1,))
        if "insert into app.department_agent_revisions" in low:
            rev_id = str(uuid4())
            rec = {
                "id": rev_id,
                "department_id": str(params[1]),
                "revision_number": int(params[2]),
                "config_snapshot": params[4],
                "published_by_email": params[8],
                "published_by": str(params[7]),
                "published_at": _NOW,
            }
            self.revisions.append(rec)
            return _Cursor(
                (
                    rec["id"],
                    rec["revision_number"],
                    rec["config_snapshot"],
                    rec["published_by_email"],
                    rec["published_by"],
                    rec["published_at"],
                )
            )
        if "update app.department_agents" in low:
            self.active_rev_id = str(params[0])
            self.draft_version += 1
            return _Cursor(None)
        if "from app.department_agent_revisions dar" in low:
            rows = [
                (
                    r["id"],
                    r["revision_number"],
                    r["config_snapshot"],
                    r["published_by_email"],
                    r["published_by"],
                    r["published_at"],
                    self.active_rev_id,
                )
                for r in reversed(self.revisions)
            ]
            return _Cursor(many=rows)
        if "from app.department_agent_revisions" in low and "where id = %s" in low:
            target = next((r for r in self.revisions if r["id"] == str(params[0])), None)
            if target is None:
                return _Cursor(None)
            return _Cursor(
                (
                    target["id"],
                    target["revision_number"],
                    target["config_snapshot"],
                    target["published_by_email"],
                    target["published_by"],
                    target["published_at"],
                )
            )
        return _Cursor(None)


def test_blocker2_studio_publish_list_and_rollback_persist_real_snapshots() -> None:
    conn = _FakeStudioDbConn()
    admin_uid = uuid4()
    backend_a = DepartmentAiEmployeeRevisionBackend(
        conn, actor_user_id=admin_uid, actor_email="admin@loksuno.test"
    )
    d1 = EmployeePolicyDraft(
        department_code="D001",
        employee_name="PWD Custom One",
        model_name="gemini-2.5-flash",
        rubric_version="roads-custom-v2",
        photo_required=True,
        consultation_days=10,
        max_tool_calls=5,
        allowed_sources=["department_sop"],
        allowed_tools=["case.get"],
    )
    pub1 = backend_a.publish_revision(d1, actor_id=str(admin_uid), actor_role="platform_admin")

    d2 = d1.model_copy(update={"employee_name": "PWD Custom Two", "consultation_days": 14})
    pub2 = backend_a.publish_revision(d2, actor_id=str(admin_uid), actor_role="platform_admin")

    # Simulate process restart with a brand-new backend instance reading ONLY from DB rows.
    backend_restarted = DepartmentAiEmployeeRevisionBackend(conn, actor_user_id=admin_uid)
    revs = backend_restarted.list_revisions("D001")
    assert len(revs) == 2
    assert revs[0].revision_id == pub2.revision_id
    assert revs[0].status == "ACTIVE"
    assert revs[0].policy.employee_name == "PWD Custom Two"
    assert revs[0].policy.consultation_days == 14
    assert revs[1].policy.employee_name == "PWD Custom One"
    assert revs[1].status == "SUPERSEDED"

    # Rollback persists active pointer change and survives another restart read-back.
    rb = backend_restarted.rollback_revision(
        department_code="D001",
        target_revision_id=pub1.revision_id,
        actor_role="platform_admin",
    )
    assert rb.revision_id == pub1.revision_id
    after = DepartmentAiEmployeeRevisionBackend(conn, actor_user_id=admin_uid).list_revisions(
        "D001"
    )
    active = [r for r in after if r.status == "ACTIVE"]
    assert len(active) == 1 and active[0].revision_id == pub1.revision_id
    assert active[0].policy.employee_name == "PWD Custom One"
    assert all("d.code" not in q for q in conn.queries)
    assert all("prompt_template_version" not in q for q in conn.queries)


def test_blocker3_live_integration_queries_match_migration_columns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_sql: list[str] = []

    class _AuditConn:
        def execute(self, sql: str, params=None) -> _Cursor:
            _ = params
            seen_sql.append(sql)
            low = " ".join(sql.lower().split())
            if "from app.staff_assignments sa" in low:
                return _Cursor(many=[("admin", uuid4(), "D001")])
            if "from app.grievances" in low and "select id::text, tracking_ref" in low:
                return _Cursor(("g-1", "LS-1", "IN_PROGRESS", 2, _NOW, None))
            if "from app.grievances" in low:
                return _Cursor(many=[("g-1", "cit-1")])
            if "from app.v4_decision_packets" in low:
                return _Cursor(("R01", json.dumps(["SENSITIVE_HOLD"])))
            return _Cursor(None)

    class _Ctx:
        def __enter__(self):
            return _AuditConn()

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(
        "app.features.v4_workspace.live_integration.open_rls_transaction",
        lambda *_a, **_kw: _Ctx(),
    )
    citizen = SimpleNamespace(user_id=uuid4())
    role, cases, _, depts = _resolve_actor_scope_from_db(
        citizen,  # type: ignore[arg-type]
        Settings(database_url="postgresql://unused"),
    )
    assert role == "admin" and "g-1" in cases and "D001" in depts

    ws = PostgresWorkspaceDataProvider(_AuditConn()).load_case_workspace(
        case_id="g-1", role="admin", actor_id="adm-1"
    )
    assert ws is not None
    assert ws.blockerSummary == "R01: SENSITIVE_HOLD"
    assert ws.capabilities.canUploadProof is False

    joined = "\n".join(seen_sql)
    assert "d.source_department_id" in joined
    assert "d.code" not in joined
    assert "controlling_rule_id" in joined and "all_blockers" in joined
    assert "packet_version" not in joined and "blocker_codes" not in joined


def test_blocker4_migrations_enforce_column_grants_worker_parity_and_scoped_rls() -> None:
    files = sorted(_MIGRATIONS_DIR.glob("20261226*.sql"))
    assert len(files) == 15

    for f in files:
        text = f.read_text(encoding="utf-8")
        assert "auth.uid()" not in text, f"{f.name} still references auth.uid()"
        assert "ENABLE ROW LEVEL SECURITY" in text
        assert "FORCE ROW LEVEL SECURITY" in text

    b02_sql = (_MIGRATIONS_DIR / "20261226001000_v4_b02_proof_packages.sql").read_text(
        encoding="utf-8"
    )
    assert "REVOKE SELECT ON TABLE app.v4_proof_evidence FROM authenticated;" in b02_sql
    assert "REVOKE SELECT ON TABLE app.v4_proof_derivatives FROM authenticated;" in b02_sql
    col_grant = re.search(
        r"GRANT SELECT \((.*?)\) ON TABLE app\.v4_proof_evidence TO authenticated;",
        b02_sql,
        re.S,
    )
    assert col_grant is not None
    granted_cols = {c.strip() for c in col_grant.group(1).split(",")}
    assert "storage_key" not in granted_cols
    assert "actor_id" not in granted_cols
    assert "scoped_idempotency_key" not in granted_cols
    assert "payload_fingerprint" not in granted_cols

    for b_name in (
        "20261226001000_v4_b02_proof_packages.sql",
        "20261226001100_v4_b04_milestone_notices.sql",
        "20261226001200_v4_b05_citizen_consultation.sql",
        "20261226001300_v4_b06_coverage_snapshots.sql",
        "20261226001400_v4_b07_independent_review.sql",
        "20261226001500_v4_b08_recurrence_watch.sql",
    ):
        sql = (_MIGRATIONS_DIR / b_name).read_text(encoding="utf-8")
        assert "loksuno_service_worker" in sql, f"{b_name} missing loksuno_service_worker grant"
        assert "sa.department_id = g.department_id" in sql
        assert "sa.jurisdiction_id = g.jurisdiction_id" in sql
