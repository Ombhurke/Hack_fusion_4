"""Focused offline tests for predefined citizen outbound call + signed webhook round-trip."""

from __future__ import annotations

import hmac
import json
import time
import uuid
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException

from app.core.config import Settings
from app.features.voice_bridge.service import VoiceIntegrationService
from app.features.voice_bridge.store import SqliteVoiceBridgeStore


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "database_url": "postgresql://u:p@localhost:5432/test",
        "voice_integration_enabled": True,
        "voice_browser_enabled": True,
        "voice_live_calls_enabled": True,
        "voice_elevenlabs_api_key": "el_test_key_never_expose",
        "voice_elevenlabs_agent_id": "agent_test_123",
        "voice_elevenlabs_phone_number_id": "phnum_test_456",
        "voice_predefined_call_number": "+918806275531",
        "voice_webhook_secret": "whsec_test_secret_value_123456",
        "voice_daily_call_cap": 5,
        "voice_cooldown_seconds": 0,
    }
    base.update(overrides)
    return Settings(**base)


def _svc(tmp_path: Path) -> VoiceIntegrationService:
    store = SqliteVoiceBridgeStore(tmp_path / "voice_test.db", daily_cap=5, cooldown_seconds=0)
    return VoiceIntegrationService(store=store)


def test_predefined_call_gates_and_signed_webhook_roundtrip(tmp_path: Path) -> None:
    svc = _svc(tmp_path)
    uid = uuid.uuid4()
    s = _settings()

    # 1. Readiness reports masked predefined number (never full digits).
    rd = svc.get_readiness(s)
    assert rd["predefined_call_configured"] is True
    assert rd["predefined_call_number_masked"] == "+91 ••••••5531"
    assert "880627" not in str(rd)

    # 2. Requires explicit consent.
    with pytest.raises(HTTPException) as exc1:
        svc.place_predefined_citizen_call(s, actor_user_id=uid, consent_confirmed=False)
    assert exc1.value.status_code == 400

    # 3. Blocked when live calls disabled.
    with pytest.raises(HTTPException) as exc2:
        svc.place_predefined_citizen_call(
            _settings(voice_live_calls_enabled=False),
            actor_user_id=uid,
            consent_confirmed=True,
        )
    assert exc2.value.status_code == 403

    # 4. Successful call binds conversation_id & never leaks secret__voice_tool_cap.
    captured: dict[str, object] = {}

    def _handler(req: httpx.Request) -> httpx.Response:
        captured["url"] = str(req.url)
        captured["body"] = json.loads(req.content)
        return httpx.Response(200, json={"conversation_id": "conv_abc123", "callSid": "CA999"})

    res = svc.place_predefined_citizen_call(
        s,
        actor_user_id=uid,
        consent_confirmed=True,
        language="en",
        http_transport=httpx.MockTransport(_handler),
    )
    assert res["status"] == "initiated"
    assert res["conversation_id"] == "conv_abc123"
    assert res["call_sid"] == "CA999"
    assert res["destination_masked"] == "+91 ••••••5531"
    assert "vcap_" not in json.dumps(res)
    assert "el_test_key" not in json.dumps(res)

    body = captured["body"]
    assert isinstance(body, dict)
    assert body["to_number"] == "+918806275531"
    assert body["agent_phone_number_id"] == "phnum_test_456"
    dyn = body["conversation_initiation_client_data"]["dynamic_variables"]
    assert dyn["secret__voice_tool_cap"].startswith("vcap_")
    assert dyn["consent_confirmed"] == "true"

    # 5. Signed post-call webhook correlates session, completes reservation, deduplicates retry.
    cb_payload = {
        "type": "post_call_transcription",
        "data": {
            "conversation_id": "conv_abc123",
            "metadata": {"call_duration_secs": 35},
            "analysis": {"transcript_summary": "Citizen confirmed call worked."},
        },
    }
    raw = json.dumps(cb_payload).encode("utf-8")
    ts = str(int(time.time()))
    sig = hmac.digest(s.voice_webhook_secret.encode("utf-8"), ts.encode("utf-8") + b"." + raw, "sha256").hex()  # type: ignore[union-attr]

    out = svc.handle_provider_callback(s, signature_header=f"t={ts},v0={sig}", raw_body=raw, payload=cb_payload)
    assert out["received"] is True
    assert out["duplicate"] is False
    assert out["call_outcome"] == "completed_transcription"
    sess = svc.store.get_session_by_id(res["session_id"])
    assert sess is not None and sess["ended_at"] is not None

    dup = svc.handle_provider_callback(s, signature_header=f"t={ts},v0={sig}", raw_body=raw, payload=cb_payload)
    assert dup == {"received": True, "duplicate": True}


def test_predefined_call_releases_budget_on_provider_reject(tmp_path: Path) -> None:
    svc = _svc(tmp_path)
    uid = uuid.uuid4()
    s = _settings()

    def _reject(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": {"message": "Invalid destination"}})

    with pytest.raises(HTTPException) as exc:
        svc.place_predefined_citizen_call(
            s,
            actor_user_id=uid,
            consent_confirmed=True,
            http_transport=httpx.MockTransport(_reject),
        )
    assert exc.value.status_code == 502
    assert svc.get_readiness(s)["budget_used_today"] == 0
