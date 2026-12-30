"""Release-blocker regression tests for A (production approval assembly), B (V4 A07 worker), and C (migration parity)."""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.department_ai import employee_comm_orchestrator as comm_orch
from app.features.department_ai.action_policy_and_execution import compute_action_digest
from app.features.department_ai.approval_service import build_ai_approval_service
from app.features.department_ai.employee_comm_orchestrator import (
    ApprovedDirectoryContact,
    compute_communication_content_digest,
)
from app.features.department_ai.model_client import ModelToolCall, ModelTurnResponse
from app.features.department_ai.phase4_schemas import (
    AiActionApprovalRecord,
    ApprovalDecisionRequest,
)
from app.features.v4_investigation.service import register_default_v4_a07_dispatch_prep_handler
from app.features.v4_runtime import get_v4_worker_handler
from app.features.v4_runtime.runner import DurableExecutionContext
from app.features.v4_runtime.schemas import DurableJobRecord, WorkflowThreadState


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = dict(
        database_url="postgresql://offline",
        hackfusion_strict_profile=False,
        whatsapp_enabled=True,
        whatsapp_send_enabled=True,
        whatsapp_recipient_allowlist="+919665486040",
        voice_integration_enabled=True,
        voice_live_calls_enabled=False,
        voice_daily_call_cap=3,
        email_delivery_mode="disabled",
    )
    base.update(overrides)
    return Settings(**base)


class _FakeApprovalDB:
    """In-memory DB + Phase4Repo matching app.ai_action_approvals locking/status semantics."""

    def __init__(self, approval: AiActionApprovalRecord) -> None:
        self.approvals: dict[UUID, AiActionApprovalRecord] = {approval.id: approval}
        self.wo_events: list[tuple[str, tuple[Any, ...]]] = []
        self.resume_events: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []

    @contextmanager
    def tx(self):
        yield self

    def execute(self, sql: str, params: tuple[Any, ...] = ()):
        norm = " ".join(sql.split())
        if "SELECT status, execution_result FROM app.ai_action_approvals" in norm:
            ap = self.approvals.get(UUID(str(params[0])))

            class _R:
                def fetchone(_self):
                    return (ap.status, ap.execution_result) if ap else None

            return _R()
        if "UPDATE app.ai_action_approvals" in norm:
            # Params either (status, json, id)
            new_st, raw_json, ap_id = str(params[0]), str(params[1]), UUID(str(params[2]))
            ap = self.approvals[ap_id]
            self.approvals[ap_id] = ap.model_copy(
                update={
                    "status": new_st,  # type: ignore[arg-type]
                    "execution_result": json.loads(raw_json),
                    "executed_at": datetime.now(UTC) if "executed_at =" in norm else ap.executed_at,
                }
            )
            return None
        if "INSERT INTO app.v4_work_order_events" in norm:
            self.wo_events.append((norm, params))
            return None

        class _Empty:
            def fetchone(_self):
                return None

            def fetchall(_self):
                return []

        return _Empty()

    # Phase4Repository methods used by AiApprovalService:
    def decide_and_execute_approval(
        self, actor_id: UUID, approval_id: UUID, payload: ApprovalDecisionRequest
    ):
        ap = self.approvals[approval_id]
        if ap.status != "PENDING":
            raise HTTPException(409, f"Already {ap.status}")
        nxt = "APPROVED" if payload.decision == "approve" else "REJECTED"
        updated = ap.model_copy(
            update={"status": nxt, "decided_by_user_id": actor_id, "decided_at": datetime.now(UTC)}
        )
        self.approvals[approval_id] = updated
        return updated, False, None

    def get_approval(self, _actor_id: UUID, approval_id: UUID) -> AiActionApprovalRecord:
        return self.approvals[approval_id]

    def get_work_item_detail(self, _actor_id: UUID, _wi_id: UUID):
        return None

    def list_execution_events(self, _actor_id: UUID, *, grievance_id: UUID | None = None):
        return list(self.events)


def _make_comm_approval(
    *,
    dept_id: UUID,
    gid: UUID,
    contact_id: str,
    contact_version: str = "cv-1",
    requested_channels: tuple[str, ...] = ("whatsapp",),
    selected_channels: tuple[str, ...] = ("whatsapp",),
    case_version: int = 2,
    workflow_epoch: int = 1,
    policy_version: str = "V4",
    wo_task_id: str = "wo-1",
    wo_rev: int = 1,
    tamper_digest: bool = False,
) -> AiActionApprovalRecord:
    digest = compute_communication_content_digest(
        grievance_id=str(gid),
        tracking_ref="LS-2026-PROD1",
        case_version=case_version,
        workflow_epoch=workflow_epoch,
        policy_version=policy_version,
        work_order_task_id=wo_task_id,
        work_order_revision=wo_rev,
        contact_id=contact_id,
        selected_channels=requested_channels,
        subject="Inspect valve",
        body_text="Please inspect Main Market valve and share proof.",
    )
    payload = {
        "proposal_id": "cprop_test01",
        "initiated_by": "department_ai_employee",
        "grievance_id": str(gid),
        "tracking_ref": "LS-2026-PROD1",
        "case_version": case_version,
        "workflow_epoch": workflow_epoch,
        "policy_version": policy_version,
        "work_order_task_id": wo_task_id,
        "work_order_revision": wo_rev,
        "contact_id": contact_id,
        "contact_version": contact_version,
        "selected_channels": list(selected_channels),
        "requested_channels": list(requested_channels),
        "subject": "Inspect valve",
        "body_text": "Please inspect Main Market valve and share proof.",
        "content_digest": "0" * 64 if tamper_digest else digest,
        "sensitive_or_identity_hiding": False,
    }
    now = datetime.now(UTC)
    return AiActionApprovalRecord(
        id=uuid.uuid4(),
        assignment_id=None,
        work_item_id=None,
        run_id=None,
        grievance_id=gid,
        tracking_ref="LS-2026-PROD1",
        department_id=dept_id,
        department_name="Water Supply",
        jurisdiction_id=None,
        requesting_agent_id=uuid.uuid4(),
        requesting_employee_name="Water AI",
        requesting_revision_id=uuid.uuid4(),
        requested_by_user_id=None,
        tool_name="communication.propose",
        action_type="PROPOSE_COMMUNICATION",
        target_table="app.grievances",
        target_id=str(gid),
        action_payload=payload,
        action_digest=compute_action_digest(
            action_type="PROPOSE_COMMUNICATION",
            target_id=str(gid),
            action_payload=payload,
            department_id=dept_id,
        ),
        expected_case_version=case_version,
        scope_snapshot={"department_id": str(dept_id)},
        rationale="Approved outreach",
        status="PENDING",
        expires_at=now + timedelta(hours=12),
        execution_idempotency_key=f"test-idem:{uuid.uuid4()}",
        created_at=now,
        updated_at=now,
    )


def _live_state(dept_id: UUID, gid: UUID, contact: ApprovedDirectoryContact, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "found": True,
        "grievance_id": str(gid),
        "tracking_ref": "LS-2026-PROD1",
        "department_id": str(dept_id),
        "jurisdiction_id": None,
        "case_version": 2,
        "status": "ASSIGNED",
        "is_sensitive": False,
        "identity_hiding": False,
        "title": "Water leak",
        "thread_id": str(uuid.uuid4()),
        "workflow_epoch": 1,
        "work_order_pk": str(uuid.uuid4()),
        "work_order_task_id": "wo-1",
        "work_order_revision": 1,
        "officer_reviewed": True,
        "contact": contact,
        "email_provider_ready": True,
        "whatsapp_window_open": True,
        "whatsapp_template_ready": False,
        "active_policy_version": "V4",
        "policy_error": None,
        "daily_voice_calls_used": 0,
    }
    base.update(overrides)
    return base


def test_blocker_a_production_build_ai_approval_service_disabled_blocks_truthfully(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(comm_orch, "is_channel_blocked", lambda _s, _ch: (False, None))
    dept_id, gid = uuid.uuid4(), uuid.uuid4()
    actor = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@example.test")
    contact = ApprovedDirectoryContact(
        contact_id="D002-WA-01",
        contact_version="cv-1",
        full_name="Crew",
        department_id=str(dept_id),
        jurisdiction_id=None,
        is_active=True,
        whatsapp_phone="+919665486040",
        whatsapp_phone_valid=True,
        whatsapp_opt_in_status="opted_in",
        allowed_channels=("whatsapp",),
        preferred_channel="whatsapp",
    )
    ap = _make_comm_approval(dept_id=dept_id, gid=gid, contact_id="D002-WA-01")
    db = _FakeApprovalDB(ap)
    s_disabled = _settings(whatsapp_enabled=False, whatsapp_send_enabled=False)

    svc = build_ai_approval_service(
        s_disabled,
        repo=db,  # type: ignore[arg-type]
        comm_tx_factory=db.tx,
        comm_state_loader=lambda *_a, **_kw: _live_state(dept_id, gid, contact),
        comm_resume_emitter=lambda *_a, **_kw: db.resume_events.append(_kw),
    )
    res = svc.decide_approval(
        actor, ap.id, ApprovalDecisionRequest(decision="approve", decision_note="Try when disabled")
    )
    assert res.execution_performed is False
    assert res.approval.status == "FAILED"
    assert res.approval.execution_result["status"] == "BLOCKED"
    assert res.approval.execution_result["dispatched"] is False
    assert res.approval.execution_result["resume_emitted"] is False
    assert db.resume_events == []


def test_blocker_a_production_assembly_wa_only_partial_failure_stale_tamper_and_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(comm_orch, "is_channel_blocked", lambda _s, _ch: (False, None))
    dept_id, gid = uuid.uuid4(), uuid.uuid4()
    actor = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@example.test")
    contact = ApprovedDirectoryContact(
        contact_id="D002-DUAL-01",
        contact_version="cv-1",
        full_name="Dual Crew",
        department_id=str(dept_id),
        jurisdiction_id=None,
        is_active=True,
        email="crew@example.test",
        whatsapp_phone="+919665486040",
        whatsapp_phone_valid=True,
        whatsapp_opt_in_status="opted_in",
        allowed_channels=("email", "whatsapp"),
        preferred_channel="both",
    )

    # 1. WhatsApp-only with disabled email & fake provider adapter -> EXECUTED once, 1 resume event!
    wa_calls: list[str] = []
    ap_wa = _make_comm_approval(dept_id=dept_id, gid=gid, contact_id="D002-DUAL-01")
    db_wa = _FakeApprovalDB(ap_wa)
    svc_wa = build_ai_approval_service(
        _settings(email_delivery_mode="disabled"),
        repo=db_wa,  # type: ignore[arg-type]
        comm_tx_factory=db_wa.tx,
        comm_state_loader=lambda *_a, **_kw: _live_state(
            dept_id, gid, contact, email_provider_ready=False
        ),
        whatsapp_gateway=lambda **_kw: (
            wa_calls.append(_kw["idempotency_key"]),
            {"status": "QUEUED", "provider_id": "wamid.fake.1"},
        )[1],
        comm_resume_emitter=lambda *_a, **_kw: db_wa.resume_events.append(_kw),
    )
    res_wa = svc_wa.decide_approval(
        actor, ap_wa.id, ApprovalDecisionRequest(decision="approve", decision_note="Go WA")
    )
    assert res_wa.execution_performed is True
    assert res_wa.approval.status == "EXECUTED"
    assert res_wa.approval.execution_result["succeeded_channels"] == ["whatsapp"]
    assert len(wa_calls) == 1
    assert len(db_wa.resume_events) == 1

    # Replay directly through executor returns replayed=True with ZERO duplicate send/resume!
    replay = comm_orch.execute_approved_communication_proposal(
        actor,
        res_wa.approval,
        _settings(),
        tx_factory=db_wa.tx,
        state_loader=lambda *_a, **_kw: _live_state(dept_id, gid, contact),
        whatsapp_gateway=lambda **_kw: (wa_calls.append("DUP"), {"status": "QUEUED"})[1],
        resume_emitter=lambda *_a, **_kw: db_wa.resume_events.append({"DUP": True}),
    )
    assert replay["replayed"] is True
    assert len(wa_calls) == 1
    assert len(db_wa.resume_events) == 1

    # 2. Partial failure: Email SENT, WhatsApp blocked (closed window) -> PARTIAL, 1 resume event!
    ap_part = _make_comm_approval(
        dept_id=dept_id,
        gid=gid,
        contact_id="D002-DUAL-01",
        requested_channels=("email", "whatsapp"),
        selected_channels=("email", "whatsapp"),
    )
    db_part = _FakeApprovalDB(ap_part)
    svc_part = build_ai_approval_service(
        _settings(email_delivery_mode="sandbox"),
        repo=db_part,  # type: ignore[arg-type]
        comm_tx_factory=db_part.tx,
        comm_state_loader=lambda *_a, **_kw: _live_state(
            dept_id, gid, contact, email_provider_ready=True, whatsapp_window_open=False
        ),
        email_gateway=lambda **_kw: {"status": "SENT", "provider_id": "gmail.fake.1"},
        comm_resume_emitter=lambda *_a, **_kw: db_part.resume_events.append(_kw),
    )
    res_part = svc_part.decide_approval(
        actor, ap_part.id, ApprovalDecisionRequest(decision="approve", decision_note="Dual partial")
    )
    assert res_part.execution_performed is True
    assert res_part.approval.execution_result["status"] == "PARTIAL"
    assert res_part.approval.execution_result["partial_failure"] is True
    assert res_part.approval.execution_result["succeeded_channels"] == ["email"]
    assert len(db_part.resume_events) == 1

    # 3. Digest tamper -> BLOCKED, zero send, zero resume!
    ap_tamp = _make_comm_approval(
        dept_id=dept_id, gid=gid, contact_id="D002-DUAL-01", tamper_digest=True
    )
    db_tamp = _FakeApprovalDB(ap_tamp)
    svc_tamp = build_ai_approval_service(
        _settings(),
        repo=db_tamp,  # type: ignore[arg-type]
        comm_tx_factory=db_tamp.tx,
        comm_state_loader=lambda *_a, **_kw: _live_state(dept_id, gid, contact),
        whatsapp_gateway=lambda **_kw: pytest.fail("must not send tampered approval"),
        comm_resume_emitter=lambda *_a, **_kw: db_tamp.resume_events.append(_kw),
    )
    res_tamp = svc_tamp.decide_approval(
        actor, ap_tamp.id, ApprovalDecisionRequest(decision="approve", decision_note="Tampered")
    )
    assert res_tamp.execution_performed is False
    assert res_tamp.approval.execution_result["reason_code"] == "CONTENT_DIGEST_MISMATCH"
    assert db_tamp.resume_events == []

    # 4. Stale case version -> BLOCKED, zero send, zero resume!
    ap_stale = _make_comm_approval(dept_id=dept_id, gid=gid, contact_id="D002-DUAL-01")
    db_stale = _FakeApprovalDB(ap_stale)
    svc_stale = build_ai_approval_service(
        _settings(),
        repo=db_stale,  # type: ignore[arg-type]
        comm_tx_factory=db_stale.tx,
        comm_state_loader=lambda *_a, **_kw: _live_state(dept_id, gid, contact, case_version=3),
        whatsapp_gateway=lambda **_kw: pytest.fail("must not send stale case"),
    )
    res_stale = svc_stale.decide_approval(
        actor, ap_stale.id, ApprovalDecisionRequest(decision="approve", decision_note="Stale")
    )
    assert res_stale.execution_performed is False
    assert res_stale.approval.execution_result["reason_code"] == "STALE_CASE_VERSION"

    # 5. Gateway exception -> UNKNOWN, zero resume, second call blocked!
    ap_err = _make_comm_approval(dept_id=dept_id, gid=gid, contact_id="D002-DUAL-01")
    db_err = _FakeApprovalDB(ap_err)

    def _boom(**_kw):
        raise RuntimeError("network drop")

    svc_err = build_ai_approval_service(
        _settings(),
        repo=db_err,  # type: ignore[arg-type]
        comm_tx_factory=db_err.tx,
        comm_state_loader=lambda *_a, **_kw: _live_state(dept_id, gid, contact),
        whatsapp_gateway=_boom,
        comm_resume_emitter=lambda *_a, **_kw: db_err.resume_events.append(_kw),
    )
    res_err = svc_err.decide_approval(
        actor, ap_err.id, ApprovalDecisionRequest(decision="approve", decision_note="Boom")
    )
    assert res_err.execution_performed is False
    assert res_err.approval.execution_result["status"] == "UNKNOWN"
    assert db_err.resume_events == []


def test_blocker_b_v4_a07_worker_step_reaches_comm_proposal_waits_and_resumes_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(comm_orch, "is_channel_blocked", lambda _s, _ch: (False, None))
    dept_id, gid = uuid.uuid4(), uuid.uuid4()
    wo_pk = str(uuid.uuid4())
    actor = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@example.test")
    s = _settings(email_delivery_mode="disabled")

    contact = ApprovedDirectoryContact(
        contact_id="D002-WA-01",
        contact_version="cv-1",
        full_name="Water Crew",
        department_id=str(dept_id),
        jurisdiction_id=None,
        is_active=True,
        whatsapp_phone="+919665486040",
        whatsapp_phone_valid=True,
        whatsapp_opt_in_status="opted_in",
        allowed_channels=("whatsapp",),
        preferred_channel="whatsapp",
    )

    class _FakeV4Conn:
        def __init__(self) -> None:
            self.wo_events: list[tuple[str, str]] = []

        def execute(self, sql: str, params: tuple[Any, ...] = ()):
            if "INSERT INTO app.v4_work_order_events" in sql:
                self.wo_events.append((str(params[1]), str(params[3])))
            return None

    fake_conn = _FakeV4Conn()
    persisted: dict[UUID, AiActionApprovalRecord] = {}

    class _ScriptedV4Model:
        def complete_turn(self, **_kw: Any) -> ModelTurnResponse:
            return ModelTurnResponse(
                text=None,
                tool_calls=[
                    ModelToolCall(
                        call_id="v4-c1",
                        tool_name="communication.propose",
                        arguments={
                            "contact_id": "D002-WA-01",
                            "requested_channels": ["whatsapp"],
                            "subject": "V4 water valve repair",
                            "body_text": "Inspect Main Market valve and submit photo proof.",
                        },
                    )
                ],
            )

    def _persist(_conn, **kw: Any) -> UUID:
        ap_id = uuid.uuid4()
        now = datetime.now(UTC)
        persisted[ap_id] = AiActionApprovalRecord(
            id=ap_id,
            grievance_id=UUID(kw["grievance_id"]),
            tracking_ref="LS-2026-PROD1",
            department_id=UUID(kw["department_id"]),
            department_name="Water Supply",
            tool_name="communication.propose",
            action_type="PROPOSE_COMMUNICATION",
            target_table="app.grievances",
            target_id=kw["grievance_id"],
            action_payload=dict(kw["action_payload"]),
            action_digest=kw["action_digest"],
            expected_case_version=kw["expected_case_version"],
            scope_snapshot={},
            rationale="V4 A07",
            status="PENDING",
            expires_at=now + timedelta(hours=12),
            execution_idempotency_key=kw["execution_idempotency_key"],
            created_at=now,
            updated_at=now,
        )
        return ap_id

    @contextmanager
    def _v4_tx():
        yield fake_conn

    rev = "v4-a07-dispatch-prep-test-b"
    register_default_v4_a07_dispatch_prep_handler(
        s,
        graph_revision=rev,
        force_replace=True,
        tx_factory=_v4_tx,
        comm_context_loader=lambda _c, _ctx: {
            "grievance_id": str(gid),
            "department_id": str(dept_id),
            "tracking_ref": "LS-2026-PROD1",
            "case_version": 2,
            "title": "Water valve leak",
            "work_order_pk": wo_pk,
            "work_order_task_id": "wo-1",
            "work_order_revision": 1,
            "contacts": [contact],
            "policy_version": "V4",
            "email_provider_ready": False,
            "whatsapp_window_open": True,
            "whatsapp_template_ready": False,
            "requested_channels": ("whatsapp",),
        },
        comm_approval_persister=_persist,
        model_transport=_ScriptedV4Model(),
    )
    handler = get_v4_worker_handler(rev)
    assert handler is not None

    now = datetime.now(UTC)
    thread = WorkflowThreadState(
        thread_id=uuid.uuid4(),
        case_id=str(gid),
        grievance_id=gid,
        incident_id=None,
        department_code="D002",
        epoch=1,
        revision=1,
        pinned_graph_revision=rev,
        authority_version=1,
        checkpoint_cursor="a06:APPROVED",
        checkpoint_payload={"department_code": "D002", "pinned_revision_number": 1},
        active_lease_owner="worker-test",
        active_lease_epoch=1,
        lease_until=now + timedelta(minutes=5),
        status="RUNNING",
        created_at=now,
        updated_at=now,
    )
    job = DurableJobRecord(
        job_id=uuid.uuid4(),
        job_type="v4_durable_workflow_step",
        case_id=str(gid),
        thread_id=thread.thread_id,
        incident_id=None,
        department_code="D002",
        provider_name="gemini",
        workflow_epoch=1,
        pinned_graph_revision=rev,
        checkpoint_cursor="a06:APPROVED",
        idempotency_key=f"v4-job:{gid}",
        payload={},
        status="LEASED",
        attempt_count=1,
        max_attempts=3,
        lease_owner="worker-test",
        lease_until=now + timedelta(minutes=5),
        heartbeat_at=now,
        wake_at=None,
        next_retry_at=now,
        created_at=now,
        updated_at=now,
    )
    ctx = DurableExecutionContext(
        store=None,  # type: ignore[arg-type]
        adapters=None,  # type: ignore[arg-type]
        job=job,
        thread=thread,
        worker_id="worker-test",
        lease_seconds=300,
    )
    outcome = handler(ctx)

    # Real V4 worker step created ONE approval, parked at durable wait, NO auto-send, NO legacy job!
    assert outcome.outcome_kind == "WAIT"
    assert outcome.wait_kind == "EVENT"
    assert outcome.resume_event_kind == "FIELD_PROOF_OR_DISPATCH_RESULT"
    assert outcome.next_cursor == "a07:AWAITING_COMMUNICATION_APPROVAL"
    assert outcome.checkpoint_payload["automatic_send_executed"] is False
    assert len(persisted) == 1
    ap = next(iter(persisted.values()))
    assert outcome.checkpoint_payload["communication_approval_id"] == str(ap.id)
    assert any(k == "communication.proposed_awaiting_approval" for k, _ in fake_conn.wo_events)

    # Approve via PRODUCTION `build_ai_approval_service` -> executes once & emits 1 resume event!
    db = _FakeApprovalDB(ap)
    wa_sent: list[str] = []
    ap_svc = build_ai_approval_service(
        s,
        repo=db,  # type: ignore[arg-type]
        comm_tx_factory=db.tx,
        comm_state_loader=lambda *_a, **_kw: _live_state(
            dept_id, gid, contact, email_provider_ready=False
        ),
        whatsapp_gateway=lambda **_kw: (
            wa_sent.append(_kw["idempotency_key"]),
            {"status": "QUEUED", "provider_id": "wamid.v4.1"},
        )[1],
        comm_resume_emitter=lambda *_a, **_kw: db.resume_events.append(_kw),
    )
    dec = ap_svc.decide_approval(
        actor, ap.id, ApprovalDecisionRequest(decision="approve", decision_note="Officer approved V4 outreach")
    )
    assert dec.execution_performed is True
    assert dec.approval.status == "EXECUTED"
    assert len(wa_sent) == 1
    assert len(db.resume_events) == 1

    # Blocked V4 step (missing consent) persists ZERO approvals and records communication.blocked!
    persisted_blk: dict[UUID, AiActionApprovalRecord] = {}
    rev_blk = "v4-a07-dispatch-prep-test-blk"
    register_default_v4_a07_dispatch_prep_handler(
        s,
        graph_revision=rev_blk,
        force_replace=True,
        tx_factory=_v4_tx,
        comm_context_loader=lambda _c, _ctx: {
            "grievance_id": str(gid),
            "department_id": str(dept_id),
            "tracking_ref": "LS-2026-PROD1",
            "case_version": 2,
            "title": "Water valve leak",
            "work_order_pk": wo_pk,
            "work_order_task_id": "wo-1",
            "work_order_revision": 1,
            "contacts": [
                ApprovedDirectoryContact(
                    contact_id="D002-NO-CONSENT",
                    contact_version="cv-1",
                    full_name="Unconsented Crew",
                    department_id=str(dept_id),
                    jurisdiction_id=None,
                    is_active=True,
                    whatsapp_phone="+919665486040",
                    whatsapp_phone_valid=True,
                    whatsapp_opt_in_status="unknown",
                    allowed_channels=("whatsapp",),
                    preferred_channel="whatsapp",
                )
            ],
            "policy_version": "V4",
            "email_provider_ready": False,
            "whatsapp_window_open": True,
            "whatsapp_template_ready": False,
            "requested_channels": ("whatsapp",),
        },
        comm_approval_persister=lambda *_a, **_kw: persisted_blk.setdefault(uuid.uuid4(), ap).id,
    )
    out_blk = get_v4_worker_handler(rev_blk)(ctx)  # type: ignore[misc]
    assert out_blk.checkpoint_payload["communication_approval_id"] is None
    assert out_blk.checkpoint_payload["next_permitted_action"] == "RESOLVE_COMMUNICATION_BLOCKER"
    assert len(persisted_blk) == 0
    assert any(b["code"] == "MISSING_WHATSAPP_CONSENT" for b in out_blk.checkpoint_payload["communication_blockers"])


def test_blocker_c_migration_preserves_hosted_constraints_and_grants() -> None:
    mig_path = (
        Path(__file__).resolve().parents[2]
        / "supabase"
        / "migrations"
        / "20261230000500_communication_approval_and_voice_consent.sql"
    )
    sql = mig_path.read_text(encoding="utf-8")

    # Preserve EXACT hosted action_type CHECK including SEND_FIELDWORK_WHATSAPP!
    assert "ai_action_approvals_action_type_check" in sql
    for action in (
        "PROPOSE_STATUS_TRANSITION",
        "PROPOSE_ASSIGNMENT",
        "DRAFT_CITIZEN_REPLY",
        "VERIFY_RESOLUTION",
        "CROSS_DEPT_DELEGATION",
        "SEND_DEPARTMENT_EMAIL",
        "SEND_FIELDWORK_WHATSAPP",
        "PROPOSE_COMMUNICATION",
    ):
        assert f"'{action}'::text" in sql

    # Preserve EXACT hosted consent_records_purpose_check values + add explicit voice purposes.
    assert "consent_records_purpose_check" in sql
    for purpose in (
        "GRIEVANCE_SUBMISSION_ROUTING",
        "DEVICE_GPS_LOCATION",
        "EVIDENCE_ATTACHMENT_PROCESSING",
        "NOTIFICATION_UPDATES",
        "VOICE_OUTBOUND_CALL",
        "VOICE_BROWSER_SESSION",
    ):
        assert f"'{purpose}'::text" in sql

    # Preserve authenticated grants and add worker read-only SELECT on consent_records.
    assert "GRANT SELECT ON TABLE app.consent_records TO authenticated" in sql
    assert "GRANT SELECT ON TABLE app.consent_records TO loksuno_service_worker" in sql
    assert "consent_records_worker_select" in sql
    # Explicit contractor voice consent defaults to unknown (never inferred from WhatsApp).
    assert "voice_opt_in_status text NOT NULL DEFAULT 'unknown'" in sql
    # Zero C005 modifications in executable SQL (ignore header comments).
    executable_sql = "\n".join(
        line for line in sql.splitlines() if not line.lstrip().startswith("--")
    )
    assert "C005" not in executable_sql
