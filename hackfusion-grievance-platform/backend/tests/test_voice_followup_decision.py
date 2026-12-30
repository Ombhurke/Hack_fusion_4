"""Offline tests for V4 AI Employee voice follow-up decisions, officer commands, browser/PSTN split, and V4 resume."""

from __future__ import annotations

import hmac
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.voice_bridge import router as voice_router
from app.features.voice_bridge.follow_up_decision import (
    assess_voice_result_for_v4_resume,
    evaluate_voice_follow_up_need,
    resolve_officer_voice_command,
)
from app.features.voice_bridge.router import (
    get_officer_department_scope,
    get_voice_integration_service,
    require_voice_admin,
)
from app.features.voice_bridge.service import VoiceIntegrationService
from app.features.voice_bridge.store import SqliteVoiceBridgeStore


class _FakeCaseReader:
    def __init__(self, cases: dict[str, dict]) -> None:
        self._cases = cases

    def get_case_snapshot(self, case_ref: str) -> dict | None:
        return self._cases.get(case_ref)


def _sign(secret: str, body: bytes) -> str:
    stamp = str(int(time.time()))
    dig = hmac.digest(secret.encode("utf-8"), stamp.encode("utf-8") + b"." + body, "sha256").hex()
    return f"t={stamp},v0={dig}"


def test_autonomous_decision_skips_when_information_exists_and_neutral_on_contradictions() -> None:
    # Already has landmark, locality, and photo -> DO NOT call!
    skip = evaluate_voice_follow_up_need(
        case_ref="LS-2026-COMPLETE1",
        case_version=2,
        department_id="D002",
        summary="Broken water pipe near market.",
        landmark="Shivaji Chowk gate",
        broad_locality="Nanded Urban",
        attachments_count=2,
        policy_required_fields=["landmark", "exact_location"],
        policy_evidence_required=True,
    )
    assert skip.should_call is False
    assert skip.blocked_reason == "REQUIRED_INFORMATION_ALREADY_PRESENT"

    # Prior confirmed answer also suppresses duplicate calls!
    skip_prior = evaluate_voice_follow_up_need(
        case_ref="LS-2026-PRIOR001",
        case_version=2,
        department_id="D002",
        summary="Water leak.",
        prior_answers={"landmark": "Bus stand east gate"},
        policy_required_fields=["landmark"],
    )
    assert skip_prior.should_call is False
    assert skip_prior.blocked_reason == "REQUIRED_INFORMATION_ALREADY_PRESENT"

    # Contradiction framed neutrally — never declares report false!
    contra = evaluate_voice_follow_up_need(
        case_ref="LS-2026-CONTRA01",
        case_version=3,
        department_id="D002",
        summary="Dry road vs waterlogging mentioned.",
        contradictions=["Waterlogging stated in title while dry road noted in body."],
        location_mismatch=True,
        sensitive_or_identity_hiding=False,
        language="mr",
    )
    assert contra.should_call is True
    assert contra.objective is not None
    assert contra.objective.objective_type == "clarification"
    assert contra.objective.auto_close_allowed is False
    assert "false" not in contra.objective.reason_summary.lower()
    assert "lie" not in contra.objective.reason_summary.lower()
    assert len(contra.objective.questions) >= 2

    # Opt-out, prior decline, and unanswered previous call block autonomous redials!
    assert evaluate_voice_follow_up_need(case_ref="LS-2026-OPT01", case_version=1, voice_opted_out=True, policy_required_fields=["landmark"]).blocked_reason == "CITIZEN_OPTED_OUT"
    assert evaluate_voice_follow_up_need(case_ref="LS-2026-DEC01", case_version=1, declined_before=True, policy_required_fields=["landmark"]).blocked_reason == "CITIZEN_PREVIOUSLY_DECLINED"
    assert evaluate_voice_follow_up_need(case_ref="LS-2026-NA01", case_version=1, last_call_outcome="no_answer", policy_required_fields=["landmark"]).blocked_reason == "PRIOR_CALL_ATTEMPT_REQUIRES_OFFICER_REVIEW"


def test_officer_nl_commands_resolve_case_detect_ambiguity_and_enforce_scope() -> None:
    # Missing case reference -> asks clarification
    ambig_none = resolve_officer_voice_command("Call the citizen for the exact landmark")
    assert ambig_none.matched_voice_command is True
    assert ambig_none.ambiguous is True
    assert ambig_none.clarification_question is not None

    # Multiple refs -> asks clarification
    ambig_two = resolve_officer_voice_command("Call about LS-2026-AAAA1111 and LS-2026-BBBB2222")
    assert ambig_two.ambiguous is True

    # Unauthorized case -> denied
    denied = resolve_officer_voice_command(
        "Call the citizen for LS-2026-OTHER99",
        authorized_case_refs={"LS-2026-MINE01"},
    )
    assert denied.authorized is False

    # Landmark clarification command
    clar = resolve_officer_voice_command(
        "Call the citizen for the exact landmark",
        attached_case_ref="LS-2026-MINE01",
        authorized_case_refs={"LS-2026-MINE01"},
        case_loader=lambda ref: {
            "case_ref": ref,
            "case_version": 2,
            "department_id": "D002",
            "summary": "Low water pressure near main road.",
            "preferred_language": "en",
        },
    )
    assert clar.ambiguous is False
    assert clar.decision is not None and clar.decision.should_call is True
    assert clar.decision.objective is not None
    assert clar.decision.objective.objective_type == "clarification"
    assert "landmark" in clar.decision.objective.missing_or_conflicting_fields

    # Water supply verification command requires active cycle
    no_cyc = resolve_officer_voice_command(
        "Confirm whether the water supply was restored",
        attached_case_ref="LS-2026-MINE02",
        case_loader=lambda ref: {"case_ref": ref, "case_version": 2, "department_id": "D002", "summary": "No water supply."},
    )
    assert no_cyc.decision is not None and no_cyc.decision.should_call is False
    assert no_cyc.decision.blocked_reason == "NO_ACTIVE_VERIFICATION_CYCLE"

    with_cyc = resolve_officer_voice_command(
        "Confirm whether the water supply was restored",
        attached_case_ref="LS-2026-MINE02",
        case_loader=lambda ref: {
            "case_ref": ref,
            "case_version": 3,
            "department_id": "D002",
            "summary": "No water supply.",
            "cycle_id": "cyc_water_1",
        },
    )
    assert with_cyc.decision is not None and with_cyc.decision.should_call is True
    assert with_cyc.decision.objective is not None
    assert with_cyc.decision.objective.objective_type == "resolution_verification"
    assert with_cyc.decision.objective.cycle_id == "cyc_water_1"


def test_v4_resume_invariants_on_all_outcomes() -> None:
    cases = [
        dict(kind="clarification", explicitly_confirmed=True, unresolved_fields=["landmark"], expected="AWAITING_CITIZEN_CLARIFICATION"),
        dict(kind="clarification", explicitly_confirmed=True, unresolved_fields=[], expected="OFFICER_REVIEW_REQUIRED"),
        dict(kind="clarification", explicitly_confirmed=False, expected="AWAITING_CITIZEN_CLARIFICATION"),
        dict(kind="resolution_verification", outcome="resolved", explicitly_confirmed=True, expected="CLOSURE_REVIEW_CANDIDATE"),
        dict(kind="resolution_verification", outcome="not_resolved", explicitly_confirmed=True, expected="REOPEN_INVESTIGATION_REVIEW"),
        dict(kind="resolution_verification", outcome="unsure", explicitly_confirmed=True, expected="OFFICER_REVIEW_REQUIRED"),
        dict(kind="resolution_verification", outcome="declined", explicitly_confirmed=True, expected="OFFICER_REVIEW_REQUIRED"),
        dict(kind="no_answer", outcome="no_answer", expected="AWAITING_CITIZEN_CLARIFICATION"),
        dict(kind="resolution_verification", outcome="resolved", explicitly_confirmed=True, is_late=True, expected="OFFICER_REVIEW_REQUIRED"),
        dict(kind="resolution_verification", outcome="resolved", explicitly_confirmed=True, disagreement_detected=True, expected="OFFICER_REVIEW_REQUIRED"),
        dict(kind="resolution_verification", outcome="resolved", explicitly_confirmed=True, duplicate=True, expected="DUPLICATE_IGNORED"),
        dict(kind="resolution_verification", outcome="resolved", explicitly_confirmed=True, sensitive=True, expected="OFFICER_REVIEW_REQUIRED"),
    ]
    for cfg in cases:
        expected = cfg.pop("expected")
        res = assess_voice_result_for_v4_resume(case_ref="LS-2026-V4RES", case_version=2, **cfg)
        assert res.next_v4_state == expected, (cfg, res)
        assert res.evidence_overwritten is False
        assert res.category_changed is False
        assert res.location_changed is False
        assert res.auto_closed is False
        assert res.auto_redial_scheduled is False


def test_browser_voice_separated_from_pstn_and_tool_scope_and_callback_replay(tmp_path: Path) -> None:
    owner = AuthenticatedCitizen(user_id=uuid.uuid4(), email="cit@example.com")
    secret = "whsec_test_voice_abc"
    db_file = tmp_path / "voice.db"
    settings = Settings(
        voice_integration_enabled=True,
        voice_browser_enabled=True,
        voice_live_calls_enabled=False,  # PSTN MUST remain OFF!
        voice_webhook_secret=secret,
        voice_elevenlabs_api_key="el_test_key",
        voice_elevenlabs_agent_id="agent_test_01",
        voice_bridge_db_path=str(db_file),
        voice_daily_call_cap=1,
    )
    cases = {
        "LS-2026-OWN01": {
            "case_ref": "LS-2026-OWN01",
            "grievance_id": str(uuid.uuid4()),
            "owner_user_id": str(owner.user_id),
            "department_id": "D002",
            "department_uuid": str(uuid.uuid4()),
            "status": "NEEDS_CLARIFICATION",
            "summary": "Water pipe leak.",
            "version": 2,
            "cycle_id": "cyc_1",
            "sensitive": False,
            "identity_hiding": False,
            "voice_consent_active": True,
            "voice_opted_out": False,
            "missing_fields": ["landmark"],
        },
        "LS-2026-OTHER": {
            "case_ref": "LS-2026-OTHER",
            "grievance_id": str(uuid.uuid4()),
            "owner_user_id": str(uuid.uuid4()),
            "department_id": "D003",
            "department_uuid": str(uuid.uuid4()),
            "status": "SUBMITTED",
            "summary": "Different dept.",
            "version": 1,
            "sensitive": True,
            "identity_hiding": True,
        },
    }
    svc = VoiceIntegrationService(
        case_reader=_FakeCaseReader(cases),
        store=SqliteVoiceBridgeStore(db_file),
        signed_url_minter=lambda **_kw: "wss://api.elevenlabs.io/test-signed-session",
    )
    app = FastAPI()
    app.include_router(voice_router, prefix="/api/v1")
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_current_citizen] = lambda: owner
    app.dependency_overrides[get_voice_integration_service] = lambda: svc
    app.dependency_overrides[get_officer_department_scope] = lambda: (owner, {"D002"})
    app.dependency_overrides[require_voice_admin] = lambda: owner
    client = TestClient(app)

    # Readiness proves browser voice is ON while PSTN outbound stays OFF!
    rd = client.get("/api/v1/voice/readiness").json()
    assert rd["integration_enabled"] is True
    assert rd["browser_voice_enabled"] is True
    assert rd["pstn_calls_enabled"] is False
    assert rd["live_calls_enabled"] is False
    assert rd["provider_configured"] is True

    # Citizen starts browser session -> gets signed_url + secret__voice_tool_cap
    sess = client.post(
        "/api/v1/voice/citizen/session",
        json={"mode": "resolution_verification", "case_ref": "LS-2026-OWN01", "case_version": 2, "cycle_id": "cyc_1", "consent_confirmed": True},
    )
    assert sess.status_code == 200
    body = sess.json()
    assert body["signed_url"] == "wss://api.elevenlabs.io/test-signed-session"
    cap = body["dynamic_variables"]["secret__voice_tool_cap"]
    assert cap and len(cap) > 20

    # Bind conversation ID
    assert client.post(f"/api/v1/voice/sessions/{body['session_id']}/bind", json={"conversation_id": "conv_live_1"}).status_code == 200

    # Authenticated tool context succeeds; missing cap fails 401
    assert client.post("/api/v1/voice/tools/context", json={}).status_code == 401
    ctx = client.post("/api/v1/voice/tools/context", headers={"X-Voice-Objective-Cap": cap}, json={})
    assert ctx.status_code == 200
    assert ctx.json()["consent_confirmed"] is True

    # Cross-case & cross-cycle tool calls rejected 403!
    bad_case = client.post(
        "/api/v1/voice/tools/clarification",
        headers={"X-Voice-Objective-Cap": cap},
        json={
            "submission_id": "sub_1",
            "conversation_id": "conv_live_1",
            "case_ref": "LS-2026-OTHER",
            "case_version": 1,
            "explicitly_confirmed": True,
            "recorded_at": datetime.now(tz=UTC).isoformat(),
        },
    )
    assert bad_case.status_code == 403

    bad_cycle = client.post(
        "/api/v1/voice/tools/verification",
        headers={"X-Voice-Objective-Cap": cap},
        json={
            "submission_id": "sub_v1",
            "conversation_id": "conv_live_1",
            "case_ref": "LS-2026-OWN01",
            "case_version": 2,
            "cycle_id": "wrong_cyc",
            "outcome": "resolved",
            "explicitly_confirmed": True,
            "recorded_at": datetime.now(tz=UTC).isoformat(),
        },
    )
    assert bad_cycle.status_code == 403

    # Valid verification returns v4_resume without auto-close; replay is duplicate=True!
    good_ver = {
        "submission_id": "sub_v_ok",
        "conversation_id": "conv_live_1",
        "case_ref": "LS-2026-OWN01",
        "case_version": 2,
        "cycle_id": "cyc_1",
        "outcome": "resolved",
        "explicitly_confirmed": True,
        "recorded_at": datetime.now(tz=UTC).isoformat(),
    }
    v1 = client.post("/api/v1/voice/tools/verification", headers={"X-Voice-Objective-Cap": cap}, json=good_ver).json()
    assert v1["auto_closed"] is False
    assert v1["v4_resume"]["next_v4_state"] == "CLOSURE_REVIEW_CANDIDATE"
    v2 = client.post("/api/v1/voice/tools/verification", headers={"X-Voice-Objective-Cap": cap}, json=good_ver).json()
    assert v2["duplicate"] is True
    assert v2["v4_resume"]["next_v4_state"] == "DUPLICATE_IGNORED"

    # Officer NL command works for authorized case and blocks cross-dept!
    ok_cmd = client.post("/api/v1/voice/officer/command", json={"message": "Call the citizen for the exact landmark", "attached_case_ref": "LS-2026-OWN01"})
    assert ok_cmd.status_code == 200
    assert ok_cmd.json()["suggestion"] is not None
    assert ok_cmd.json()["live_call_dispatched"] is False

    xdept = client.post("/api/v1/voice/officer/command", json={"message": "Call about LS-2026-OTHER"})
    assert xdept.status_code == 403

    # Signed post-call callback accepted once, replay returns duplicate=True, bad sig returns 401!
    cb_raw = json.dumps({"type": "post_call_transcription", "data": {"conversation_id": "conv_live_1", "metadata": {"call_duration_secs": 35}}}).encode("utf-8")
    assert client.post("/api/v1/voice/webhooks/callback", content=cb_raw, headers={"Content-Type": "application/json", "ElevenLabs-Signature": "t=1,v0=bad"}).status_code == 401
    cb_sig = _sign(secret, cb_raw)
    cb1 = client.post("/api/v1/voice/webhooks/callback", content=cb_raw, headers={"Content-Type": "application/json", "ElevenLabs-Signature": cb_sig}).json()
    assert cb1["received"] is True and cb1["duplicate"] is False
    cb2 = client.post("/api/v1/voice/webhooks/callback", content=cb_raw, headers={"Content-Type": "application/json", "ElevenLabs-Signature": cb_sig}).json()
    assert cb2["received"] is True and cb2["duplicate"] is True
