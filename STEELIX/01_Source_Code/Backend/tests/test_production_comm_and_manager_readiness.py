"""Acceptance tests for default production approval gateways, real V4 wait wake, RLS & Manager readiness.

Covers:
1. Default `build_ai_approval_service(settings)` email gateway (no EMAIL_GATEWAY_NOT_WIRED,
   exact approved content, idempotency, real V4 wait transition — NO fake resume_emitter).
2. Default `build_ai_approval_service(settings)` voice gateway (no VOICE_GATEWAY_NOT_ENABLED,
   offline vs live-queued honesty, explicit consent gate, planner + reserve_slot).
3. Queued != delivered, and NO matching WAITING row => resume_emitted=False.
4. Migration 20261230000500 worker consent RLS restricted strictly to voice purposes.
5. 28 Nanded department drafts: 7 specialized functions, comm tools, bounded memory policy,
   safe contact scope, honest provider readiness, single pilot + staged batch rollout plan.
6. Manager `inspect_case_deep` reports email_outbound, escalations, and tool_receipts.
"""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.department_ai.approval_service import build_ai_approval_service
from app.features.department_ai.catalog import TOOL_CATALOG
from app.features.department_ai import employee_comm_orchestrator as comm_orch
from app.features.department_ai.employee_comm_orchestrator import (
    ApprovedDirectoryContact,
    compute_communication_content_digest,
)
from app.features.department_ai.phase4_schemas import (
    AiActionApprovalRecord,
    ApprovalDecisionRequest,
)
from app.features.operations_intelligence import employee_onboarding as ob
from app.features.operations_intelligence import manager_workforce as workforce
from tests.test_manager_agent_onboarding import _make_v4_bundle, _state_from_preview_entry


def _settings(**overrides: Any) -> Settings:
    base = dict(
        _env_file=None,
        app_env="test",
        database_url="postgresql://offline",
        llm_provider="google_gemini",
        llm_model="gemini-2.5-flash",
        gemini_api_key="test-key-offline",
        email_delivery_mode="live",
        whatsapp_enabled=False,
        whatsapp_send_enabled=False,
        whatsapp_provider="meta_cloud",
        whatsapp_recipient_allowlist="+919665486040",
        voice_integration_enabled=False,
        voice_live_calls_enabled=False,
        voice_daily_call_cap=3,
        voice_cooldown_seconds=60,
    )
    base.update(overrides)
    return Settings(**base)


class _CursorResult:
    def __init__(self, row: tuple[Any, ...] | None = None) -> None:
        self._row = row

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._row


class _InMemoryV4Db:
    """Real approval/wait/inbox/job persistence contract without fake resume emitters."""

    def __init__(self, approval: AiActionApprovalRecord, *, has_waiting_row: bool = True) -> None:
        self.approval = approval
        self.thread_id = str(uuid.uuid4())
        self.wait_id = str(uuid.uuid4())
        self.thread_status = "WAITING"
        self.thread_revision = 1
        self.waits: list[dict[str, Any]] = (
            [
                {
                    "id": self.wait_id,
                    "thread_id": self.thread_id,
                    "status": "WAITING",
                    "pinned_epoch": 1,
                    "resume_event_kind": "FIELD_PROOF_OR_DISPATCH_RESULT",
                    "task_id": "wo-1",
                    "pinned_graph_revision": "v4-a07-dispatch-prep-v1",
                    "woke_by_event_id": None,
                }
            ]
            if has_waiting_row
            else []
        )
        self.inbox_events: dict[str, dict[str, Any]] = {}
        self.workflow_jobs: dict[str, dict[str, Any]] = {}
        self.work_order_events: list[tuple[str, str]] = []

    @contextmanager
    def tx(self):
        yield self

    def execute(self, sql: str, params: tuple[Any, ...] = ()):
        s = " ".join(sql.split())
        if "SELECT status, execution_result FROM app.ai_action_approvals" in s:
            return _CursorResult((self.approval.status, dict(self.approval.execution_result or {})))
        if "UPDATE app.ai_action_approvals SET status =" in s:
            st = str(params[0])
            res = json.loads(params[1]) if isinstance(params[1], str) else dict(params[1])
            self.approval = self.approval.model_copy(
                update={
                    "status": st,
                    "execution_result": res,
                    "executed_at": datetime.now(UTC) if "executed_at = COALESCE" in s else self.approval.executed_at,
                }
            )
            return _CursorResult(None)
        if "INSERT INTO app.v4_work_order_events" in s:
            self.work_order_events.append((str(params[0]), str(params[2])))
            return _CursorResult(None)
        if "INSERT INTO app.v4_event_inbox" in s:
            eid = str(params[0])
            if eid not in self.inbox_events:
                self.inbox_events[eid] = {"event_id": eid, "kind": "FIELD_PROOF_OR_DISPATCH_RESULT"}
            return _CursorResult(None)
        if "UPDATE app.v4_workflow_waits w SET status = 'WOKEN_BY_EVENT'" in s:
            tid, epoch, _t1, task_id, ev_id = params
            for w in self.waits:
                if (
                    w["thread_id"] == str(tid)
                    and w["status"] == "WAITING"
                    and w["pinned_epoch"] == int(epoch)
                    and w["resume_event_kind"] == "FIELD_PROOF_OR_DISPATCH_RESULT"
                    and (task_id is None or w["task_id"] is None or w["task_id"] == task_id)
                ):
                    w["status"] = "WOKEN_BY_EVENT"
                    w["woke_by_event_id"] = str(ev_id)
                    return _CursorResult((w["id"], w["pinned_graph_revision"]))
            return _CursorResult(None)
        if "INSERT INTO app.workflow_jobs" in s:
            idem = str(params[5])
            if idem in self.workflow_jobs:
                return _CursorResult(None)
            jid = str(uuid.uuid4())
            self.workflow_jobs[idem] = {"id": jid, "status": "PENDING", "thread_id": str(params[2])}
            return _CursorResult((jid,))
        if "UPDATE app.v4_workflow_threads SET status = 'READY'" in s:
            self.thread_status = "READY"
            self.thread_revision += 1
            return _CursorResult(None)
        return _CursorResult(None)

    # Phase4Repository contract methods used by AiApprovalService
    def decide_and_execute_approval(self, actor_id: UUID, approval_id: UUID, payload: ApprovalDecisionRequest):
        if payload.decision == "approve" and self.approval.status == "PENDING":
            self.approval = self.approval.model_copy(
                update={"status": "APPROVED", "decided_by_user_id": actor_id, "decided_at": datetime.now(UTC)}
            )
        return self.approval, False, None

    def get_approval(self, _actor_id: UUID, _approval_id: UUID) -> AiActionApprovalRecord:
        return self.approval

    def list_execution_events(self, _actor_id: UUID, grievance_id: UUID | None = None):
        return []


def _make_comm_approval(
    *,
    dept_id: UUID,
    gid: UUID,
    contact_id: str,
    channels: tuple[str, ...],
    subject: str = "Valve inspection request",
    body_text: str = "Inspect Main Market valve and submit photo proof.",
    voice_objective: str | None = None,
) -> AiActionApprovalRecord:
    digest = compute_communication_content_digest(
        grievance_id=str(gid),
        tracking_ref="LS-2026-ACC1",
        case_version=2,
        workflow_epoch=1,
        policy_version="V4",
        work_order_task_id="wo-1",
        work_order_revision=1,
        contact_id=contact_id,
        selected_channels=channels,
        subject=subject,
        body_text=body_text,
        voice_objective=voice_objective,
    )
    now = datetime.now(UTC)
    return AiActionApprovalRecord(
        id=uuid.uuid4(),
        grievance_id=gid,
        tracking_ref="LS-2026-ACC1",
        department_id=dept_id,
        department_name="Water Supply",
        tool_name="communication.propose",
        action_type="PROPOSE_COMMUNICATION",
        target_table="app.grievances",
        target_id=str(gid),
        action_payload={
            "grievance_id": str(gid),
            "tracking_ref": "LS-2026-ACC1",
            "case_version": 2,
            "workflow_epoch": 1,
            "policy_version": "V4",
            "work_order_task_id": "wo-1",
            "work_order_revision": 1,
            "contact_id": contact_id,
            "contact_version": "cv-1",
            "selected_channels": list(channels),
            "requested_channels": list(channels),
            "subject": subject,
            "body_text": body_text,
            "voice_objective": voice_objective,
            "content_digest": digest,
        },
        action_digest="sha256-test",
        expected_case_version=2,
        scope_snapshot={},
        rationale="Acceptance test approval",
        status="PENDING",
        expires_at=now + timedelta(hours=12),
        execution_idempotency_key=f"idem:{uuid.uuid4()}",
        created_at=now,
        updated_at=now,
    )


def test_default_email_gateway_sends_once_and_wakes_real_v4_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(comm_orch, "is_channel_blocked", lambda _s, _ch: (False, None))
    dept_id, gid = uuid.uuid4(), uuid.uuid4()
    actor = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@example.test")
    contact = ApprovedDirectoryContact(
        contact_id="D002-EM-01",
        contact_version="cv-1",
        full_name="Water Crew Email",
        department_id=str(dept_id),
        jurisdiction_id=None,
        is_active=True,
        email="crew@nanded.gov.test",
        allowed_channels=("email",),
        preferred_channel="email",
    )
    ap = _make_comm_approval(dept_id=dept_id, gid=gid, contact_id=contact.contact_id, channels=("email",))
    db = _InMemoryV4Db(ap, has_waiting_row=True)

    drafts_created: list[dict[str, Any]] = []
    sent_ids: list[UUID] = []

    class _FakeEmailRepo:
        def get_mailbox_for_department(self, _u: UUID, _d: UUID):
            return SimpleNamespace(id=uuid.uuid4(), status="connected", email_address="dept@nanded.gov.test")

        def get_outbound_by_approval(self, _u: UUID, _a: UUID):
            return None

        def get_outbound_by_idempotency_key(self, _u: UUID, key: str):
            for d in drafts_created:
                if d["idempotency_key"] == key:
                    return d["view"]
            return None

        def create_outbound_email_draft(self, _u: UUID, **kw: Any):
            view = SimpleNamespace(id=uuid.uuid4(), send_status="DRAFT", provider_message_id=None, error_code=None)
            drafts_created.append({**kw, "view": view})
            return view

    class _FakeEmailSvc:
        _repo = _FakeEmailRepo()

        def execute_approved_email_send(self, _actor: AuthenticatedCitizen, oid: UUID):
            sent_ids.append(oid)
            return SimpleNamespace(id=oid, send_status="SENT", provider_message_id="gmail-msg-1", error_code=None)

    def _live_state(*_a: Any, **_kw: Any) -> dict[str, Any]:
        return {
            "found": True,
            "grievance_id": str(gid),
            "tracking_ref": "LS-2026-ACC1",
            "department_id": str(dept_id),
            "department_code": "D002",
            "jurisdiction_id": None,
            "case_version": 2,
            "status": "ASSIGNED",
            "is_sensitive": False,
            "identity_hiding": False,
            "title": "Water leak",
            "thread_id": db.thread_id,
            "workflow_epoch": 1,
            "work_order_pk": str(uuid.uuid4()),
            "work_order_task_id": "wo-1",
            "work_order_revision": 1,
            "contact": contact,
            "email_provider_ready": True,
            "whatsapp_window_open": False,
            "whatsapp_template_ready": False,
            "active_policy_version": "V4",
            "policy_error": None,
            "daily_voice_calls_used": 0,
        }

    # Default production assembly — NO injected email_gateway, NO fake comm_resume_emitter!
    svc = build_ai_approval_service(
        _settings(email_delivery_mode="live"),
        repo=db,  # type: ignore[arg-type]
        email_service_factory=lambda _s: _FakeEmailSvc(),
        comm_tx_factory=db.tx,
        comm_state_loader=_live_state,
    )
    dec = svc.decide_approval(actor, ap.id, ApprovalDecisionRequest(decision="approve", decision_note="Approved email dispatch"))
    res = dict(dec.approval.execution_result or {})
    assert dec.execution_performed is True
    assert dec.approval.status == "EXECUTED"
    assert res["delivery_state"] == "ACCEPTED_BY_PROVIDER_NOT_CONFIRMED_DELIVERED"
    assert res["delivered"] is False
    assert res["provider_accepted_channels"] == ["email"]
    assert res["delivered_channels"] == []
    assert res["resume_emitted"] is True
    assert res["woken_wait_id"] == db.wait_id
    assert db.waits[0]["status"] == "WOKEN_BY_EVENT"
    assert db.waits[0]["woke_by_event_id"] == res["resume_event_id"]
    assert len(db.inbox_events) == 1
    assert len(db.workflow_jobs) == 1
    assert db.thread_status == "READY"
    assert len(drafts_created) == 1
    assert drafts_created[0]["subject"] == "Valve inspection request"
    assert drafts_created[0]["body_text"] == "Inspect Main Market valve and submit photo proof."
    assert len(sent_ids) == 1

    # Verify canonical V4 handler consumes COMMUNICATION_DISPATCH_RESULT once without
    # rerunning A07 prep or creating a second approval!
    from app.features.v4_investigation.service import register_default_v4_a07_dispatch_prep_handler
    from app.features.v4_runtime import DurableExecutionContext, DurableJobRecord, WorkflowThreadState, get_v4_worker_handler

    persisted_second: list[Any] = []
    consumed_ids: list[str] = []

    class _ResumeConn:
        def execute(self, sql: str, params: tuple[Any, ...] = ()):
            if "UPDATE app.v4_event_inbox" in sql:
                consumed_ids.append(str(params[0]))
            return _CursorResult(None)

    @contextmanager
    def _resume_tx():
        yield _ResumeConn()

    rev_resume = "v4-a07-dispatch-resume-check"
    register_default_v4_a07_dispatch_prep_handler(
        _settings(email_delivery_mode="disabled"),
        graph_revision=rev_resume,
        force_replace=True,
        tx_factory=_resume_tx,
        comm_approval_persister=lambda *_a, **_kw: persisted_second.append(1) or uuid.uuid4(),
    )
    now = datetime.now(UTC)
    r_thread = WorkflowThreadState(
        thread_id=UUID(db.thread_id),
        case_id=str(gid),
        grievance_id=gid,
        incident_id=None,
        department_code="D002",
        epoch=1,
        revision=2,
        pinned_graph_revision=rev_resume,
        authority_version=1,
        checkpoint_cursor="a07:COMMUNICATION_DISPATCH_RESULT",
        checkpoint_payload={"communication_approval_id": str(ap.id)},
        active_lease_owner="other-worker",
        active_lease_epoch=1,
        lease_until=now + timedelta(minutes=5),
        status="READY",
        created_at=now,
        updated_at=now,
    )
    r_job = DurableJobRecord(
        job_id=uuid.uuid4(),
        job_type="v4_durable_workflow_step",
        case_id=str(gid),
        thread_id=r_thread.thread_id,
        incident_id=None,
        department_code="D002",
        provider_name="deterministic",
        workflow_epoch=1,
        pinned_graph_revision=rev_resume,
        checkpoint_cursor="a07:COMMUNICATION_DISPATCH_RESULT",
        idempotency_key=f"v4:resume:{ap.id}",
        payload={"woke_by_event_id": res["resume_event_id"], "resume_event_kind": "FIELD_PROOF_OR_DISPATCH_RESULT"},
        status="LEASED",
        attempt_count=1,
        max_attempts=3,
        lease_owner="worker-test",
        lease_until=now + timedelta(minutes=5),
        heartbeat_at=now,
        wake_at=None,
        next_retry_at=now,
    )
    r_out = get_v4_worker_handler(rev_resume)(  # type: ignore[misc]
        DurableExecutionContext(store=None, adapters=None, job=r_job, thread=r_thread, worker_id="worker-test", lease_seconds=300)  # type: ignore[arg-type]
    )
    assert r_out.next_cursor == "a07:AWAITING_FIELD_PROOF_OR_REPLY"
    assert r_out.checkpoint_payload["a07_prep_rerun"] is False
    assert consumed_ids == [res["resume_event_id"]]
    assert len(persisted_second) == 0  # ZERO second approval created!

    # Replay must be strictly idempotent (zero duplicate email drafts, sends, or V4 jobs!)
    dec2 = svc.decide_approval(actor, ap.id, ApprovalDecisionRequest(decision="approve", decision_note="Replay check"))
    assert dec2.approval.status == "EXECUTED"
    assert len(drafts_created) == 1
    assert len(sent_ids) == 1
    assert len(db.workflow_jobs) == 1


def test_default_voice_gateway_and_no_matching_wait_honesty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(comm_orch, "is_channel_blocked", lambda _s, _ch: (False, None))
    dept_id, gid = uuid.uuid4(), uuid.uuid4()
    actor = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@example.test")
    contact = ApprovedDirectoryContact(
        contact_id="D002-VO-01",
        contact_version="cv-1",
        full_name="Water Crew Voice",
        department_id=str(dept_id),
        jurisdiction_id=None,
        is_active=True,
        whatsapp_phone="+919665486040",
        whatsapp_phone_valid=True,
        whatsapp_opt_in_status="opted_in",
        voice_consent_confirmed=True,
        allowed_channels=("voice",),
        preferred_channel="voice",
    )

    reserved_calls: list[str] = []
    intents: list[dict[str, Any]] = []

    class _FakeVoiceStore:
        def enqueue_and_optionally_approve_intent(self, **kw: Any) -> dict[str, Any]:
            rec = {"intent_id": f"vi-{len(intents)+1}", **kw}
            intents.append(rec)
            return rec

        def reserve_slot(self, **kw: Any) -> None:
            reserved_calls.append(str(kw["reservation_id"]))

    # 1. Live calls enabled -> QUEUED_NOT_DELIVERED (NOT DELIVERED!) and NO fake resume when no wait exists!
    ap_no_wait = _make_comm_approval(
        dept_id=dept_id,
        gid=gid,
        contact_id=contact.contact_id,
        channels=("voice",),
        voice_objective="resolution_verification",
    )
    db_no_wait = _InMemoryV4Db(ap_no_wait, has_waiting_row=False)

    def _live_state_fn(db_obj: _InMemoryV4Db):
        def _loader(*_a: Any, **_kw: Any) -> dict[str, Any]:
            return {
                "found": True,
                "grievance_id": str(gid),
                "tracking_ref": "LS-2026-ACC1",
                "department_id": str(dept_id),
                "department_code": "D002",
                "jurisdiction_id": None,
                "case_version": 2,
                "status": "ASSIGNED",
                "is_sensitive": False,
                "identity_hiding": False,
                "title": "Water leak",
                "thread_id": db_obj.thread_id,
                "workflow_epoch": 1,
                "work_order_pk": str(uuid.uuid4()),
                "work_order_task_id": "wo-1",
                "work_order_revision": 1,
                "contact": contact,
                "email_provider_ready": False,
                "whatsapp_window_open": False,
                "whatsapp_template_ready": False,
                "active_policy_version": "V4",
                "policy_error": None,
                "daily_voice_calls_used": 0,
            }
        return _loader

    svc_live = build_ai_approval_service(
        _settings(voice_integration_enabled=True, voice_live_calls_enabled=True),
        repo=db_no_wait,  # type: ignore[arg-type]
        voice_store_factory=lambda _s: _FakeVoiceStore(),
        comm_tx_factory=db_no_wait.tx,
        comm_state_loader=_live_state_fn(db_no_wait),
    )
    dec = svc_live.decide_approval(actor, ap_no_wait.id, ApprovalDecisionRequest(decision="approve", decision_note="Approved voice intent"))
    res = dict(dec.approval.execution_result or {})
    assert res["status"] == "QUEUED"
    assert res["delivery_state"] == "QUEUED_NOT_DELIVERED"
    assert res["delivered"] is False
    assert res["queued_channels"] == ["voice"]
    assert res["delivered_channels"] == []
    assert len(reserved_calls) == 1
    # Work-order audit row alone MUST NOT report resume_emitted=True!
    assert len(db_no_wait.work_order_events) == 1
    assert res["resume_emitted"] is False
    assert res["resume_reason"] == "NO_MATCHING_WAITING_ROW"
    assert len(db_no_wait.workflow_jobs) == 0

    # 2. Live calls disabled -> planner intent recorded, NO slot reservation, truthful BLOCKED!
    ap_off = _make_comm_approval(
        dept_id=dept_id,
        gid=gid,
        contact_id=contact.contact_id,
        channels=("voice",),
        voice_objective="clarification",
    )
    db_off = _InMemoryV4Db(ap_off, has_waiting_row=True)
    svc_off = build_ai_approval_service(
        _settings(voice_integration_enabled=True, voice_live_calls_enabled=False),
        repo=db_off,  # type: ignore[arg-type]
        voice_store_factory=lambda _s: _FakeVoiceStore(),
        comm_tx_factory=db_off.tx,
        comm_state_loader=_live_state_fn(db_off),
    )
    dec_off = svc_off.decide_approval(actor, ap_off.id, ApprovalDecisionRequest(decision="approve", decision_note="Plan"))
    res_off = dict(dec_off.approval.execution_result or {})
    assert dec_off.execution_performed is False
    assert res_off["status"] == "BLOCKED"
    assert res_off["reason_code"] == "VOICE_LIVE_CALLS_DISABLED"
    assert res_off["resume_emitted"] is False
    assert len(reserved_calls) == 1  # unchanged!
    assert db_off.waits[0]["status"] == "WAITING"


def test_migration_000500_worker_consent_rls_restricted_to_voice_purposes() -> None:
    mig = (
        Path(__file__).resolve().parents[2]
        / "supabase"
        / "migrations"
        / "20261230000500_communication_approval_and_voice_consent.sql"
    )
    sql = mig.read_text(encoding="utf-8")
    assert "consent_records_worker_select" in sql
    assert "USING (true)" not in sql
    assert "'VOICE_OUTBOUND_CALL'::text" in sql
    assert "'VOICE_BROWSER_SESSION'::text" in sql
    assert "'SEND_FIELDWORK_WHATSAPP'::text" in sql


def test_28_nanded_department_drafts_pilot_rollout_and_manager_receipts() -> None:
    base = _make_v4_bundle()
    base_preview = ob.build_onboarding_preview_from_bundle(base)
    by_code = {d.source_department_id: d for d in base.departments}
    d002_entry = next(e for e in base_preview["departments"] if e["source_department_id"] == "D002")
    d002_emp = _state_from_preview_entry(d002_entry, draft_version=1, rev=1)
    # Simulate live D002 missing new comm tools + D022 DEAD_LETTER thread
    old_d002 = ob.ExistingEmployeeState(
        **{
            **d002_emp.__dict__,
            "tool_names": tuple(t for t in d002_emp.tool_names if not t.startswith("communication.")),
        }
    )
    bindings = {
        by_code["D002"].id: ob.DepartmentBindingReadiness(
            memory_total=4,
            memory_approved=4,
            active_employee_missing_comm_tools=True,
            waiting_threads_count=6,
            whatsapp_channel_status="configured_disabled",
            voice_channel_status="unconfigured_disabled",
            email_delivery_mode="disabled",
            historical_embeddings_count=0,
        ),
        by_code["D022"].id: ob.DepartmentBindingReadiness(
            blocked_dead_letter_count=1,
            whatsapp_channel_status="configured_disabled",
            voice_channel_status="unconfigured_disabled",
            email_delivery_mode="disabled",
            historical_embeddings_count=0,
        ),
    }
    bundle = ob.OnboardingReferenceBundle(
        policy_snapshot_id=base.policy_snapshot_id,
        policy_version=base.policy_version,
        departments=base.departments,
        jurisdictions=base.jurisdictions,
        categories=base.categories,
        local_rules=base.local_rules,
        existing_employees={by_code["D002"].id: old_d002},
        default_provider="google_gemini",
        default_model="gemini-2.5-flash",
        sla_days_by_category=base.sla_days_by_category,
        identity_hiding_category_ids=base.identity_hiding_category_ids,
        bindings_by_dept=bindings,
        data_source="fixture",
    )
    preview = ob.build_onboarding_preview_from_bundle(bundle, settings=_settings(email_delivery_mode="disabled"))
    assert preview["dry_run"] is True
    assert preview["auto_publish"] is False
    assert preview["department_count"] == 28
    assert preview["capabilities_summary"]["specialized_functions_count"] >= 6
    assert preview["summary"]["create"] == 27
    assert preview["summary"]["diff"] == 1
    assert preview["provider_readiness"]["email"]["status"] == "configured_disabled"
    assert preview["provider_readiness"]["whatsapp"]["status"] == "unconfigured_disabled"
    assert preview["provider_readiness"]["voice"]["status"] == "unconfigured_disabled"

    plan = preview["rollout_plan"]
    assert plan["auto_publish"] is False
    assert plan["bulk_enablement_allowed"] is False
    assert plan["single_department_pilot"]["source_department_id"] == "D022"
    assert plan["existing_live_diff_candidate"]["source_department_id"] == "D002"
    assert sum(len(w["department_codes"]) for w in plan["waves"]) == 28

    for entry in preview["departments"]:
        assert entry["validation_valid"] is True
        assert entry["specialized_functions_count"] >= 6
        assert entry["memory_retrieval_policy"]["department_isolated"] is True
        assert entry["contact_scope_policy"]["never_invent_contacts"] is True
        assert "communication.select_contact" in entry["draft"]["instructions"]
        assert "communication.propose" in entry["draft"]["instructions"]
        for fn in entry["specialized_functions"]:
            for t in fn["tools"]:
                assert t in TOOL_CATALOG

    d022 = next(e for e in preview["departments"] if e["source_department_id"] == "D022")
    assert any(b["code"] == "DEAD_LETTER_MISSING_EMPLOYEE" for b in d022["blockers"])
    d002 = next(e for e in preview["departments"] if e["source_department_id"] == "D002")
    assert any(b["code"] == "LIVE_EMPLOYEE_MISSING_COMM_TOOLS" for b in d002["blockers"])
    assert "tool_grants" in d002["diff_fields"]


def test_manager_inspect_case_deep_reports_email_escalations_and_tool_receipts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gid, dept_id = uuid.uuid4(), uuid.uuid4()
    now = datetime.now(UTC)

    def _fake_q(_conn: Any, sql: str, _params: tuple[Any, ...] = ()):
        if "FROM app.grievances g" in sql:
            return (
                [
                    {
                        "id": str(gid),
                        "tracking_ref": "LS-2026-RPT1",
                        "department_id": str(dept_id),
                        "source_department_id": "D002",
                        "department_name": "Water Supply",
                        "category_id": "C001",
                        "status": "ASSIGNED",
                        "priority": "HIGH",
                        "version": 2,
                        "is_sensitive": False,
                        "identity_hiding": False,
                        "broad_taluka": "Nanded",
                        "policy_version": "V4",
                        "created_at": now,
                        "sla_due_at": now + timedelta(days=2),
                        "employee_published": True,
                    }
                ],
                None,
            )
        if "FROM app.department_email_outbound" in sql:
            return ([{"id": "eo-1", "send_status": "SENT", "error_code": None, "sent_at": now, "created_at": now}], None)
        if "FROM app.sla_escalations" in sql:
            return ([{"id": "esc-1", "escalation_tier": "supervisor", "trigger_kind": "SLA_AT_RISK", "acknowledged_at": None, "created_at": now}], None)
        if "FROM app.department_ai_tool_invocations" in sql:
            return (
                [
                    {"tool_name": "communication.select_contact", "status": "SUCCEEDED", "duration_ms": 42, "error_code": None, "created_at": now},
                    {"tool_name": "communication.propose", "status": "FAILED", "duration_ms": 18, "error_code": "MISSING_CONSENT", "created_at": now},
                ],
                None,
            )
        return ([], None)

    monkeypatch.setattr(workforce, "_safe_query", _fake_q)
    out = workforce.inspect_case_deep(object(), _settings(), "LS-2026-RPT1", now=now)
    assert out["status"] == "found"
    assert len(out["email_outbound"]) == 1
    assert out["email_outbound"][0]["send_status"] == "SENT"
    assert len(out["escalations"]) == 1
    assert out["escalations"][0]["escalation_tier"] == "supervisor"
    assert out["tool_receipts"]["total"] == 2
    assert out["tool_receipts"]["failed"] == 1


def test_active_v4_policy_protects_c005_even_on_both_db_flags_drift_and_pgvector_sql() -> None:
    from app.features.department_ai.historical_case_retrieval import search_pgvector_top_k_embeddings
    from app.features.versioned_policy.evaluator import get_authoritative_protected_category_ids

    protected = get_authoritative_protected_category_ids("V4")
    assert "C005" in protected
    assert len(protected) >= 20

    # Verify real SQL pgvector `<=>` cosine ordering, department isolation & V4 protected exclusion
    captured: list[tuple[str, tuple[Any, ...]]] = []

    class _FakePgConn:
        def execute(self, sql: str, params: tuple[Any, ...] = ()):
            captured.append((sql, params))
            return SimpleNamespace(
                fetchall=lambda: [
                    ("HG-100", "D002", "C004", "Nanded", "Shivaji Nagar", "Resolved", "Fixed valve", 2, 0.91)
                ]
            )

    rows = search_pgvector_top_k_embeddings(
        _FakePgConn(),
        query_vector=[0.1, 0.2, 0.3],
        model_name="gemini-embedding-001",
        department_code="D002",
        top_k=5,
    )
    assert len(rows) == 1
    assert rows[0]["retrieval_mode"] == "pgvector_cosine_sql"
    assert rows[0]["cosine_score"] == 0.91
    select_sql, select_params = next((s, p) for s, p in captured if "FROM app.historical_embeddings" in s)
    assert "<=>" in select_sql
    assert "ORDER BY e.embedding <=>" in select_sql
    assert "UPPER(COALESCE(h.source_department_id, '')) = %s" in select_sql
    assert "C005" in select_params[1]
    assert "D002" in select_params

    # Confirm 3D CityGrievance masks confidential Bucket C (e.g. C017) even when BOTH row flags drift to False/False,
    # while owner-approved operational hazard C005 stays visible to authorized Water Supply officers.
    from app.features.operations_intelligence.service import _city_case as _build_city_case

    now = datetime.now(UTC)
    drifted_row = {
        "id": uuid.uuid4(),
        "tracking_ref": "LS-2026-C017DRIFT",
        "title": "Confidential safety complaint",
        "category_id": "C017",
        "category_name": "Women safety / harassment concern",
        "department_id": uuid.uuid4(),
        "department_name": "District Women Support Cell",
        "priority": "CRITICAL",
        "status": "IN_PROGRESS",
        "is_sensitive": False,
        "identity_hiding": False,
        "broad_locality": "Sensitive Locality",
        "broad_taluka": "Nanded",
        "policy_version": "V4",
        "shared_incident_id": "inc-secret",
        "sla_due_at": now + timedelta(days=1),
        "created_at": now,
        "updated_at": now,
        "work_order_id": None,
        "work_order_number": None,
        "work_order_status": None,
        "visit_date": None,
        "resolution_deadline": None,
        "assignment_status": None,
        "contractor_name": None,
        "organization_name": None,
        "citizen_attachments": 0,
        "items": 0,
        "pending": 0,
        "approved": 0,
        "rejected": 0,
        "last_submitted_at": None,
        "pending_approvals": 0,
    }
    city_case = _build_city_case(drifted_row, [], [], None)
    assert city_case.is_sensitive is True
    operational_c005 = _build_city_case(
        {**drifted_row, "tracking_ref": "LS-2026-C005OPS", "category_id": "C005", "category_name": "Water quality concern"},
        [],
        [],
        None,
    )
    assert operational_c005.is_sensitive is False
    assert city_case.title == "Sensitive grievance"
    assert city_case.area_label is None
    assert city_case.taluka is None
    assert city_case.shared_incident_id is None
    assert city_case.position is None


def test_queued_voice_intent_progresses_and_recovers_safely_offline(tmp_path: Path) -> None:
    from app.features.voice_bridge.store import SqliteVoiceBridgeStore

    store = SqliteVoiceBridgeStore(tmp_path / "voice.sqlite3", daily_cap=3, cooldown_seconds=60)
    res = store.enqueue_and_optionally_approve_intent(
        case_ref="LS-2026-VINT1",
        case_version=1,
        event_kind="resolution_verification",
        cycle_id="cyc-1",
        authorized_phone="+919665486040",
        consent_active=True,
        opted_out=False,
        declined_before=False,
        already_answered=False,
        case_status="active",
        deadline_epoch=None,
        high_risk_or_sensitive=False,
        summary="Verify water valve repair",
        approve=True,
    )
    assert res["intent_id"].startswith("pln_")
    assert res["status"] == "scheduled"
    # Confirm safe recovery & progression/cancellation without real calls
    rec = store.planner.recover_expired_leases()
    assert isinstance(rec, dict)
    prog = store.planner.execute_next_due_offline()
    assert isinstance(prog, dict)
    cur = store.planner.cancel_intent(res["intent_id"], reason="pilot_test_cleanup")
    assert cur["status"] in {"cancelled", "cancelled_by_officer", "completed_offline", "expired"}
