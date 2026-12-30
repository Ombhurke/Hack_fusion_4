"""Offline Stage 7 integration tests for `app.features.voice_bridge` (zero hosted DB or live calls)."""

from __future__ import annotations

import hmac
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.voice_bridge import router as voice_router
from app.features.voice_bridge.adapters import (
    CoreCaseStateReader,
    CoreGrievanceSourceAdapter,
    CoreInboundIntakeAdapter,
    CoreInboundStatusAdapter,
    CoreWhatsAppHandoffAdapter,
    PostgresCoreCaseReader,
)
from app.features.voice_bridge.contracts import (
    VoiceCallSuggestionRequest,
    VoiceClarificationResultInput,
    VoiceVerificationResultInput,
)
from app.features.voice_bridge.router import (
    _build_default_service_cached,
    get_officer_department_scope,
    get_voice_integration_service,
    require_voice_admin,
)
from app.features.voice_bridge.service import VoiceIntegrationService
from app.features.voice_bridge.store import DEFAULT_VOICE_BRIDGE_DB, SqliteVoiceBridgeStore
from app.features.whatsapp.service import WhatsAppBudgetState
from app.schemas.citizen import CreateGrievanceRequest


class _FakeReviewSink:
    def __init__(self) -> None:
        self.packets: list[dict] = []

    def enqueue_review_entry(
        self,
        *,
        packet_id: str,
        case_ref: str,
        grievance_id: str | None,
        epoch: int,
        kind: str,
        payload: dict,
    ) -> dict:
        self.packets.append(
            {
                "packet_id": packet_id,
                "case_ref": case_ref,
                "grievance_id": grievance_id,
                "epoch": epoch,
                "kind": kind,
                "payload": payload,
            }
        )
        return {"persisted": True, "packet_id": packet_id, "reason": "enqueued_v4_review"}


class _FakeCaseReader:
    def __init__(self, cases: dict[str, dict]) -> None:
        self._cases = cases

    def get_case_snapshot(self, case_ref: str) -> dict | None:
        return self._cases.get(case_ref)


class _FakeIntakeDeps:
    def __init__(self) -> None:
        self.categories = {
            "C006": {"category_id": "C006", "department_id": "D003", "sensitive": False, "identity_hiding": False},
        }
        self.submissions: list[tuple[str, str]] = []

    def load_category(self, _settings: Settings, category_id: str) -> dict | None:
        return self.categories.get(category_id)

    def resolve_taluka_jurisdiction_id(self, _settings: Settings, taluka_name: str) -> uuid.UUID | None:
        if taluka_name.lower() == "nanded":
            return uuid.UUID("11111111-1111-4111-8111-111111111111")
        return None

    def assert_eligible(self, _settings: Settings, _citizen: AuthenticatedCitizen) -> None:
        return None

    def submit_manual(
        self,
        _settings: Settings,
        _citizen: AuthenticatedCitizen,
        payload: CreateGrievanceRequest,
        idempotency_key: str,
    ) -> dict:
        self.submissions.append((idempotency_key, payload.title))
        return {"reference_code": "LS-2026-VOICE001"}


class _FakeStatusReader:
    def get_detail(self, _settings: Settings, _citizen: AuthenticatedCitizen, grievance_id: uuid.UUID) -> dict:
        return {
            "grievance_id": str(grievance_id),
            "reference_code": "LS-2026-STATUS01",
            "status_label": "In progress",
            "updated_at": "2026-12-29T10:00:00+00:00",
        }


def _sign_body(secret: str, body: bytes, *, ts: int | None = None) -> str:
    stamp = str(int(time.time()) if ts is None else ts)
    digest = hmac.digest(secret.encode("utf-8"), stamp.encode("utf-8") + b"." + body, "sha256").hex()
    return f"t={stamp},v0={digest}"


def _build_client(
    tmp_path: Path,
    *,
    enabled: bool = True,
    live_calls: bool = False,
    officer_depts: set[str] | None = None,
    citizen: AuthenticatedCitizen | None = None,
    cases: dict[str, dict] | None = None,
    signed_url_minter=None,
    review_sink=None,
) -> tuple[TestClient, VoiceIntegrationService, _FakeIntakeDeps, Settings, Path]:
    db_file = tmp_path / "calls.sqlite3"
    settings = Settings(
        voice_integration_enabled=enabled,
        voice_live_calls_enabled=live_calls,
        voice_webhook_secret="whsec_test_secret_123",
        voice_elevenlabs_api_key="el_test_key" if live_calls else None,
        voice_elevenlabs_agent_id="agent_test_123" if live_calls else None,
        voice_bridge_db_path=str(db_file),
        voice_daily_call_cap=3,
        voice_cooldown_seconds=60,
    )
    actor = citizen or AuthenticatedCitizen(user_id=uuid.uuid4(), email="citizen@example.com")
    intake_deps = _FakeIntakeDeps()
    svc = VoiceIntegrationService(
        case_reader=_FakeCaseReader(cases or {}),
        intake_adapter=CoreInboundIntakeAdapter(deps=intake_deps),
        status_adapter=CoreInboundStatusAdapter(reader=_FakeStatusReader()),
        wa_adapter=CoreWhatsAppHandoffAdapter(),
        review_sink=review_sink,
        store=SqliteVoiceBridgeStore(db_file),
        signed_url_minter=signed_url_minter,
    )
    app = FastAPI()
    app.include_router(voice_router, prefix="/api/v1")
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_current_citizen] = lambda: actor
    app.dependency_overrides[get_voice_integration_service] = lambda: svc
    app.dependency_overrides[get_officer_department_scope] = lambda: (actor, officer_depts or {"D003"})
    app.dependency_overrides[require_voice_admin] = lambda: actor
    return TestClient(app), svc, intake_deps, settings, db_file


def test_default_router_wiring_uses_real_case_reader_and_durable_store() -> None:
    _build_default_service_cached.cache_clear()
    svc = _build_default_service_cached("sqlite", "")
    assert isinstance(svc.case_reader, PostgresCoreCaseReader)
    assert isinstance(svc.store, SqliteVoiceBridgeStore)
    assert svc.case_state_reader is not None
    assert svc.source_adapter is not None


def test_fail_closed_when_voice_integration_disabled(tmp_path: Path) -> None:
    client, _svc, _deps, _settings, _db = _build_client(tmp_path, enabled=False)
    r = client.get("/api/v1/voice/readiness")
    assert r.status_code == 200
    assert r.json()["integration_enabled"] is False
    assert r.json()["live_calls_enabled"] is False
    assert r.json()["store_backend"] == "sqlite"

    sess = client.post(
        "/api/v1/voice/citizen/session",
        json={"mode": "status_enquiry", "case_ref": "LS-2026-TEST01", "consent_confirmed": True},
    )
    assert sess.status_code == 503


def test_durable_sqlite_restart_recovery_and_concurrent_reservation_race(tmp_path: Path) -> None:
    db_file = tmp_path / "restart.db"
    store1 = SqliteVoiceBridgeStore(db_file)
    sug, created = store1.upsert_suggestion(
        {
            "suggestion_id": "vsug_persist1",
            "case_ref": "LS-2026-PERSIST1",
            "case_version": 2,
            "department_id": "D003",
            "objective_type": "clarification",
            "cycle_id": None,
            "reason_code": "MISSING_LANDMARK",
            "reason_summary": "Need exact landmark",
            "questions": ["Which gate is closest?"],
            "missing_fields": ["landmark"],
            "status": "pending_officer_review",
        }
    )
    assert created is True
    # Duplicate AI Employee suggestion is strictly idempotent
    sug_dup, created_dup = store1.upsert_suggestion(
        {
            "suggestion_id": "vsug_persist2",
            "case_ref": "LS-2026-PERSIST1",
            "case_version": 2,
            "department_id": "D003",
            "objective_type": "clarification",
            "cycle_id": None,
            "reason_code": "MISSING_LANDMARK",
            "reason_summary": "Duplicate suggestion",
            "status": "pending_officer_review",
        }
    )
    assert created_dup is False
    assert sug_dup["suggestion_id"] == sug["suggestion_id"]

    # Reopen store simulating process restart
    store2 = SqliteVoiceBridgeStore(db_file)
    loaded = store2.get_suggestion("vsug_persist1")
    assert loaded is not None
    assert loaded["questions"] == ["Which gate is closest?"]

    # Concurrent reservation race across phone & browser: exactly ONE wins!
    def _try_reserve(idx: int) -> int:
        try:
            store2.reserve_slot(
                reservation_id=f"res_{idx}",
                actor_key="citizen:race",
                case_ref="LS-2026-PERSIST1",
                transport="browser_voice" if idx % 2 == 0 else "pstn_phone",
                daily_cap=3,
                cooldown_seconds=60,
            )
            return 200
        except Exception as exc:
            return getattr(exc, "status_code", 500)

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(_try_reserve, range(4)))
    assert codes.count(200) == 1
    assert all(c in (200, 409) for c in codes)


def test_browser_voice_session_signed_url_bind_end_and_shared_tools(tmp_path: Path) -> None:
    owner = AuthenticatedCitizen(user_id=uuid.uuid4(), email="owner@example.com")
    cases = {
        "LS-2026-BRW01": {
            "case_ref": "LS-2026-BRW01",
            "grievance_id": "22222222-2222-4222-8222-222222222222",
            "owner_user_id": str(owner.user_id),
            "version": 1,
            "status": "NEEDS_CLARIFICATION",
            "department_id": "D003",
            "summary": "Broken drain near station road",
            "missing_fields": ["landmark"],
            "cycle_id": "cyc-brw-1",
            "voice_opted_out": False,
        }
    }
    calls: list[str] = []
    review_sink = _FakeReviewSink()

    def _fake_minter(*, api_key: str, agent_id: str) -> str:
        calls.append(f"{api_key}:{agent_id}")
        return "wss://api.elevenlabs.io/v1/convai/conversation?token=test_signed"

    client, svc, _deps, settings, _db = _build_client(
        tmp_path,
        enabled=True,
        live_calls=True,
        citizen=owner,
        cases=cases,
        signed_url_minter=_fake_minter,
        review_sink=review_sink,
    )
    sess_resp = client.post(
        "/api/v1/voice/citizen/session",
        json={
            "mode": "resolution_verification",
            "case_ref": "LS-2026-BRW01",
            "cycle_id": "cyc-brw-1",
            "language": "mr",
            "consent_confirmed": True,
        },
    )
    assert sess_resp.status_code == 200
    body = sess_resp.json()
    assert body["live_call_dispatched"] is True
    assert body["signed_url"].startswith("wss://")
    assert body["dynamic_variables"]["language"] == "mr"
    assert body["dynamic_variables"]["auto_close_allowed"] == "false"
    raw_cap = body["dynamic_variables"]["secret__voice_tool_cap"]
    assert raw_cap and raw_cap not in body["scoped_capability_hint"]
    assert len(calls) == 1

    # Authenticated provider tool calls succeed with secret__voice_tool_cap!
    ctx_r = client.post("/api/v1/voice/tools/context", headers={"X-Voice-Objective-Cap": raw_cap})
    assert ctx_r.status_code == 200
    assert ctx_r.json()["objective"]["case_ref"] == "LS-2026-BRW01"

    ver_r = client.post(
        "/api/v1/voice/tools/verification",
        headers={"X-Voice-Inbound-Cap": raw_cap},
        json={
            "submission_id": "ver-tool-1",
            "case_ref": "LS-2026-BRW01",
            "case_version": 1,
            "cycle_id": "cyc-brw-1",
            "conversation_id": "conv_live_01",
            "outcome": "not_resolved",
            "explicitly_confirmed": True,
            "recorded_at": datetime.now(tz=UTC).isoformat(),
        },
    )
    assert ver_r.status_code == 200
    assert ver_r.json()["review_entry_persisted"] is True
    assert len(review_sink.packets) == 1
    assert ver_r.json()["auto_closed"] is False

    # Cross-case & wrong-capability tool calls are denied
    assert client.post("/api/v1/voice/tools/context", headers={"X-Voice-Objective-Cap": "wrong"}).status_code == 401
    cross_r = client.post(
        "/api/v1/voice/tools/verification",
        headers={"X-Voice-Objective-Cap": raw_cap},
        json={
            "submission_id": "ver-tool-cross",
            "case_ref": "LS-2026-OTHER99",
            "case_version": 1,
            "cycle_id": "cyc-brw-1",
            "conversation_id": "conv_live_01",
            "outcome": "resolved",
            "explicitly_confirmed": True,
            "recorded_at": datetime.now(tz=UTC).isoformat(),
        },
    )
    assert cross_r.status_code == 403

    # Raw secret never leaked into audit events
    assert all(raw_cap not in ev["detail"] for ev in svc.list_admin_events())

    sid = body["session_id"]
    bind_r = client.post(f"/api/v1/voice/sessions/{sid}/bind", json={"conversation_id": "conv_live_01"})
    assert bind_r.status_code == 200

    # Callback correlates automatically to bound session's case_ref & department_id
    cb_payload = {
        "type": "post_call_transcription",
        "data": {"conversation_id": "conv_live_01", "metadata": {"call_duration_secs": 4}, "analysis": {"transcript_summary": "Caller hung up early."}},
    }
    raw = json.dumps(cb_payload).encode("utf-8")
    hdr = _sign_body(settings.voice_webhook_secret or "", raw)
    cb_r = client.post("/api/v1/voice/webhooks/callback", content=raw, headers={"elevenlabs-signature": hdr})
    assert cb_r.status_code == 200
    assert cb_r.json()["call_outcome"] == "early_hangup"
    assert cb_r.json()["case_ref"] == "LS-2026-BRW01"

    # Admin Operations reflects real persisted event & budget count
    ops = client.get("/api/v1/voice/admin/operations?department_id=D003")
    assert ops.status_code == 200
    assert ops.json()["readiness"]["budget_used_today"] == 1
    assert any(c["call_outcome"] == "early_hangup" for c in ops.json()["callbacks"])

    # Revoked session rejects subsequent tool calls
    assert client.post("/api/v1/voice/tools/context", headers={"X-Voice-Objective-Cap": raw_cap}).status_code == 403
    assert client.post("/api/v1/voice/tools/context").status_code == 401
    assert svc.store.get_session_by_id(sid)["revoked"] is True


def test_cross_citizen_rejection_and_officer_not_citizen_consent(tmp_path: Path) -> None:
    owner_id = uuid.uuid4()
    intruder = AuthenticatedCitizen(user_id=uuid.uuid4(), email="intruder@example.com")
    officer = AuthenticatedCitizen(user_id=uuid.uuid4(), email="officer@example.com")
    cases = {
        "LS-2026-PRIV01": {
            "case_ref": "LS-2026-PRIV01",
            "owner_user_id": str(owner_id),
            "version": 3,
            "status": "RESOLUTION_PENDING_REVIEW",
            "department_id": "D003",
            "summary": "PRIVATE citizen medical complaint",
            "cycle_id": "cyc-active-3",
            "voice_consent_active": False,
            "voice_opted_out": False,
        }
    }
    minted: list[str] = []

    def _fake_minter(*, api_key: str, agent_id: str) -> str:
        minted.append(agent_id)
        return "wss://api.elevenlabs.io/v1/convai/conversation?token=should_not_mint"

    client, svc, _deps, settings, _db = _build_client(
        tmp_path,
        enabled=True,
        live_calls=True,
        citizen=intruder,
        officer_depts={"D003"},
        cases=cases,
        signed_url_minter=_fake_minter,
    )
    # Cross-citizen attempt: 403, ZERO summary leaked, ZERO budget consumed, ZERO URL minted!
    denied = client.post(
        "/api/v1/voice/citizen/session",
        json={"mode": "status_enquiry", "case_ref": "LS-2026-PRIV01", "consent_confirmed": True},
    )
    assert denied.status_code == 403
    assert "PRIVATE" not in denied.text
    assert minted == []
    assert svc.store.get_budget_snapshot(daily_cap=3)["used_today"] == 0

    # Wrong version or wrong cycle for real owner -> 409, ZERO budget consumed
    owner = AuthenticatedCitizen(user_id=owner_id, email="owner@example.com")
    client.app.dependency_overrides[get_current_citizen] = lambda: owner  # type: ignore[attr-defined]
    stale = client.post(
        "/api/v1/voice/citizen/session",
        json={"mode": "status_enquiry", "case_ref": "LS-2026-PRIV01", "case_version": 2, "consent_confirmed": True},
    )
    assert stale.status_code == 409
    bad_cyc = client.post(
        "/api/v1/voice/citizen/session",
        json={"mode": "resolution_verification", "case_ref": "LS-2026-PRIV01", "cycle_id": "cyc-stale", "consent_confirmed": True},
    )
    assert bad_cyc.status_code == 409
    assert svc.store.get_budget_snapshot(daily_cap=3)["used_today"] == 0

    # Officer identity is NOT citizen consent
    client.app.dependency_overrides[get_officer_department_scope] = lambda: (officer, {"D003"})  # type: ignore[attr-defined]
    off_sess = client.post(
        "/api/v1/voice/officer/cases/LS-2026-PRIV01/session",
        json={"mode": "clarification", "case_version": 3, "consent_confirmed": True},
    )
    assert off_sess.status_code == 200
    assert off_sess.json()["dynamic_variables"]["consent_confirmed"] == "false"
    assert settings.voice_daily_call_cap == 3


def test_single_shared_ledger_and_approval_plugs_into_planner(tmp_path: Path) -> None:
    assert DEFAULT_VOICE_BRIDGE_DB.name == "calls.sqlite3"
    assert DEFAULT_VOICE_BRIDGE_DB.parent.name == "LokSunoVoice"

    cases = {
        "LS-2026-PLAN01": {
            "case_ref": "LS-2026-PLAN01",
            "version": 1,
            "status": "NEEDS_CLARIFICATION",
            "department_id": "D003",
            "summary": "Need landmark",
            "voice_consent_active": True,
            "voice_opted_out": False,
        }
    }
    client, svc, _deps, settings, db_file = _build_client(tmp_path, enabled=True, officer_depts={"D003"}, cases=cases)

    # Reserve through standalone planner on the SAME calls.sqlite3 -> blocks portal!
    standalone = svc.store.planner
    res = standalone.reserve_voice_slot(source="outbound_pstn", session_ref="pstn-1", case_ref="LS-2026-PLAN01")
    assert svc.store.get_budget_snapshot(daily_cap=3)["used_today"] == 1
    try:
        svc.store.reserve_slot(
            reservation_id="brw-blocked",
            actor_key="citizen:1",
            case_ref="LS-2026-PLAN01",
            transport="browser_voice",
            daily_cap=3,
            cooldown_seconds=60,
        )
        raise AssertionError("Expected 409 from shared ledger")
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 409
    standalone.finish_reservation(reservation_id=res["reservation_id"], status="completed")

    # Approving an officer suggestion actually enqueues & schedules inside CallPlannerStore!
    sug = svc.suggest_call(
        settings,
        case_ref="LS-2026-PLAN01",
        officer_department_id="D003",
        allowed_department_ids={"D003"},
        req=VoiceCallSuggestionRequest(
            objective_type="clarification",
            reason_code="MISSING_LANDMARK",
            reason_summary="Landmark required",
            missing_fields=["landmark"],
            authorized_contact_hint="+919999900001",
        ),
    )
    dec = client.post(
        f"/api/v1/voice/officer/suggestions/{sug['suggestion_id']}/decision",
        json={"decision": "approve", "note": "Approved for planner"},
    )
    assert dec.status_code == 200
    assert dec.json()["planner_intent_id"].startswith("pln_")
    assert dec.json()["schedule_state"] == "scheduled"
    assert db_file.exists()


def test_intake_draft_human_confirmation_and_nanded_validation(tmp_path: Path) -> None:
    citizen_a = AuthenticatedCitizen(user_id=uuid.uuid4(), email="a@example.com")
    client, _svc, intake_deps, _settings, _db = _build_client(tmp_path, enabled=True, citizen=citizen_a)

    bad_geo = client.post(
        "/api/v1/voice/citizen/drafts",
        json={
            "conversation_id": "conv_1",
            "category_id": "C006",
            "title": "Garbage pile near bus stand",
            "description": "Garbage has not been collected for three days near the stand.",
            "taluka": "Nagpur",
            "locality": "Bus Stand",
            "explicitly_confirmed": True,
            "idempotency_key": "idem-geo-001",
        },
    )
    assert bad_geo.status_code == 400

    ok_draft = client.post(
        "/api/v1/voice/citizen/drafts",
        json={
            "conversation_id": "conv_2",
            "category_id": "C006",
            "title": "Garbage pile near Vazirabad market",
            "description": "Garbage has not been collected for three days near Vazirabad.",
            "taluka": "Nanded",
            "locality": "Vazirabad",
            "explicitly_confirmed": True,
            "idempotency_key": "idem-nanded-001",
        },
    )
    assert ok_draft.status_code == 200
    draft_id = ok_draft.json()["draft_id"]
    assert ok_draft.json()["status"] == "pending_citizen_review"
    assert ok_draft.json()["auto_submitted"] is False
    assert intake_deps.submissions == []

    sub1 = client.post(
        f"/api/v1/voice/citizen/drafts/{draft_id}/confirm-submit",
        json={"human_confirmed": True, "idempotency_key": "submit-key-001"},
    )
    assert sub1.status_code == 200
    assert sub1.json()["case_ref"] == "LS-2026-VOICE001"

    sub2 = client.post(
        f"/api/v1/voice/citizen/drafts/{draft_id}/confirm-submit",
        json={"human_confirmed": True, "idempotency_key": "submit-key-001"},
    )
    assert sub2.status_code == 200
    assert len(intake_deps.submissions) == 1

    other_citizen = AuthenticatedCitizen(user_id=uuid.uuid4(), email="b@example.com")
    client.app.dependency_overrides[get_current_citizen] = lambda: other_citizen  # type: ignore[attr-defined]
    denied = client.post(
        f"/api/v1/voice/citizen/drafts/{draft_id}/confirm-submit",
        json={"human_confirmed": True, "idempotency_key": "submit-key-002"},
    )
    assert denied.status_code == 403


def test_status_adapter_and_whatsapp_handoff_guards(tmp_path: Path) -> None:
    settings = Settings(whatsapp_enabled=False, whatsapp_send_enabled=False, whatsapp_recipient_allowlist="+919999900001")
    status_adapter = CoreInboundStatusAdapter(reader=_FakeStatusReader())

    try:
        status_adapter.get_citizen_safe_status(settings, citizen=None, grievance_id=uuid.uuid4())
        raise AssertionError("Expected 401")
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 401

    citizen = AuthenticatedCitizen(user_id=uuid.uuid4(), email="c@example.com")
    out = status_adapter.get_citizen_safe_status(settings, citizen=citizen, grievance_id=uuid.uuid4())
    assert out["reference_code"] == "LS-2026-STATUS01"

    wa = CoreWhatsAppHandoffAdapter()
    budget = WhatsAppBudgetState(
        messages_sent_today=0,
        case_messages_sent_today=0,
        spend_usd_to_date=0.0,
        total_messages_sent=0,
    )
    disabled_res = wa.evaluate_and_plan(
        settings,
        recipient_e164="+919999900001",
        contact_preferred_channel="whatsapp",
        has_valid_email=False,
        has_verified_consented_whatsapp=True,
        budget=budget,
    )
    assert disabled_res["allowed"] is False
    assert disabled_res["reason"] == "WHATSAPP_DISABLED"
    assert disabled_res["send_executed"] is False


def test_clarification_verification_disagreement_stale_cycle_and_rbac(tmp_path: Path) -> None:
    cases = {
        "LS-2026-SENS01": {
            "case_ref": "LS-2026-SENS01",
            "version": 2,
            "status": "IN_PROGRESS",
            "department_id": "D003",
            "summary": "Complaint phone +919876543210 email test@example.com",
            "missing_fields": ["landmark"],
            "cycle_id": "cyc-1",
            "sensitive": True,
            "identity_hiding": True,
            "voice_opted_out": False,
        },
        "LS-2026-OPTOUT": {
            "case_ref": "LS-2026-OPTOUT",
            "version": 1,
            "status": "IN_PROGRESS",
            "department_id": "D003",
            "voice_opted_out": True,
        },
    }
    client, svc, _deps, settings, _db = _build_client(tmp_path, enabled=True, officer_depts={"D003"}, cases=cases)

    obj = CoreGrievanceSourceAdapter(_FakeCaseReader(cases)).load_objective("LS-2026-SENS01")
    assert obj is not None and obj["requires_officer_review"] is True
    assert "9876543210" not in obj["summary"] and "test@example.com" not in obj["summary"]

    state = CoreCaseStateReader(_FakeCaseReader(cases)).read_case_state("LS-2026-OPTOUT")
    assert state is not None and state["opted_out"] is True

    # Stale case version rejected
    try:
        svc.ingest_clarification_result(
            settings,
            VoiceClarificationResultInput(
                submission_id="clar-stale",
                case_ref="LS-2026-SENS01",
                case_version=1,
                conversation_id="conv_s1",
                explicitly_confirmed=True,
                confirmed_answers={"landmark": "Near school"},
                recorded_at=datetime.now(tz=UTC),
            ),
        )
        raise AssertionError("Expected 409")
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 409

    # Stale verification cycle rejected
    try:
        svc.ingest_verification_result(
            settings,
            VoiceVerificationResultInput(
                submission_id="ver-stale-cyc",
                case_ref="LS-2026-SENS01",
                case_version=2,
                cycle_id="cyc-old",
                conversation_id="conv_old",
                outcome="resolved",
                explicitly_confirmed=True,
                recorded_at=datetime.now(tz=UTC),
            ),
        )
        raise AssertionError("Expected 409")
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 409

    # Valid clarification sets sensitive mandatory human review
    c_ok = svc.ingest_clarification_result(
        settings,
        VoiceClarificationResultInput(
            submission_id="clar-ok-1",
            case_ref="LS-2026-SENS01",
            case_version=2,
            conversation_id="conv_s3",
            explicitly_confirmed=True,
            confirmed_answers={"landmark": "Near ZP school"},
            unresolved_fields=["preferred_visit_window"],
            recorded_at=datetime.now(tz=UTC),
        ),
    )
    assert c_ok["ai_employee_next_action"] == "mandatory_human_officer_review"
    assert c_ok["canonical_mutated"] is False

    # Disagreement with WhatsApp preserves BOTH channels & never auto-closes
    svc.record_external_channel_feedback("LS-2026-SENS01", channel="whatsapp", outcome="resolved")
    v_res = svc.ingest_verification_result(
        settings,
        VoiceVerificationResultInput(
            submission_id="ver-disagree-1",
            case_ref="LS-2026-SENS01",
            case_version=2,
            cycle_id="cyc-1",
            conversation_id="conv_v1",
            outcome="not_resolved",
            explicitly_confirmed=True,
            recorded_at=datetime.now(tz=UTC),
        ),
    )
    assert v_res["disagreement_detected"] is True
    assert v_res["review_status"] == "disagreement_pending_review"
    assert v_res["auto_closed"] is False

    ov = client.get("/api/v1/voice/officer/cases/LS-2026-SENS01")
    assert ov.status_code == 200
    assert {"whatsapp", "voice"} <= {p["channel"] for p in ov.json()["channel_provenance"]}
    assert ov.json()["auto_closure_allowed"] is False

    # Cross-department officer denied even WITHOUT department_id query param
    other_actor = AuthenticatedCitizen(user_id=uuid.uuid4(), email="other@example.com")
    client.app.dependency_overrides[get_officer_department_scope] = lambda: (other_actor, {"D001"})  # type: ignore[attr-defined]
    assert client.get("/api/v1/voice/officer/cases/LS-2026-SENS01").status_code == 403

    # Authorized officer suggestion decision persists schedule_state
    client.app.dependency_overrides[get_officer_department_scope] = lambda: (other_actor, {"D003"})  # type: ignore[attr-defined]
    sug = svc.suggest_call(
        settings,
        case_ref="LS-2026-SENS01",
        officer_department_id="D003",
        allowed_department_ids={"D003"},
        req=VoiceCallSuggestionRequest(
            objective_type="clarification",
            reason_code="MISSING_LANDMARK",
            reason_summary="Landmark missing for dispatch",
            questions=["Which road entrance is blocked?"],
            missing_fields=["landmark"],
        ),
    )
    dec = client.post(
        f"/api/v1/voice/officer/suggestions/{sug['suggestion_id']}/decision",
        json={"decision": "approve", "note": "Reviewed offline"},
    )
    assert dec.status_code == 200
    assert dec.json()["status"] == "approve_offline"
    # Without citizen voice consent + verified phone, real CallPlannerStore MUST suppress scheduling!
    assert dec.json()["schedule_state"] == "suppressed"
    assert dec.json()["live_call_dispatched"] is False
