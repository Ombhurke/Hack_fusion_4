"""Focused regressions for Sahayak GPS-refusal suppression and VoiceTurnResponse draft metadata."""

from __future__ import annotations

import asyncio
from uuid import uuid4

from app.features.ai_support.langgraph_agent import SupportTurnLangGraphRunner
from app.features.ai_support.provider import SupportLLMResponse
from app.features.ai_support.schemas import (
    ClientSupportContext,
    SendSupportMessageRequest,
    SupportMessageResponse,
    SupportSessionRecord,
)
from app.features.ai_support.speech import VoiceTurnResponse


class _StubProvider:
    def __init__(self, resp: SupportLLMResponse):
        self._resp = resp

    async def generate_support_turn(self, _req):
        return self._resp


class _EmptyTools:
    def describe_available_tools(self):
        return []

    def available_tool_names(self):
        return []


def test_gps_unavailable_suppresses_request_live_location_reprompt() -> None:
    resp_model = SupportLLMResponse(
        intent="support.submission_guidance",
        confidence_band="high",
        clarification_needed=True,
        reply="Please tell me the landmark manually.",
        language="en",
        draft_stage="gathering_info",
        client_action="request_live_location",
        missing_fields=["location"],
    )
    runner = SupportTurnLangGraphRunner.__new__(SupportTurnLangGraphRunner)
    runner._provider = _StubProvider(resp_model)  # type: ignore[attr-defined]
    runner._tools = _EmptyTools()  # type: ignore[attr-defined]
    runner._compose_reply = lambda llm, _ts, _to, _loc: llm.reply  # type: ignore[attr-defined]

    class _NoopTelemetry:
        def emit(self, *_a, **_kw):
            pass

    runner._telemetry = _NoopTelemetry()  # type: ignore[attr-defined]
    runner._navigator_agent = None  # type: ignore[attr-defined]
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    sid = uuid4()
    session = SupportSessionRecord(
        session_id=sid,
        owner_type="citizen",
        preferred_language="en",
        last_activity_at=now,
        expires_at=now + timedelta(hours=1),
        created_at=now,
        updated_at=now,
    )
    payload = SendSupportMessageRequest(
        content="Do not use GPS. Location is Nagpur Urban near Dharampeth library.",
        client_context=ClientSupportContext(gps_available=False),
    )

    state = {
        "payload": payload,
        "session": session,
        "locale": "en",
        "trace_id": "tr-test",
        "auth_state": {"authenticated": True},
        "llm_response": resp_model,
        "intent_id": resp_model.intent,
        "tool_summaries": [],
        "tool_outputs": [{"location_status": "awaiting_user_permission"}],
        "outbound_context": [],
        "outbound_user_message": payload.content,
        "turn_attachments": [],
        "merged_attachments": [],
    }
    out = asyncio.run(runner._node_compose_and_guide(state))  # type: ignore[arg-type]
    assert out["client_action"] == "none"


def test_voice_turn_response_schema_preserves_draft_reconciliation_fields() -> None:
    msg = SupportMessageResponse(
        message_id=uuid4(),
        session_id=uuid4(),
        intent="support.submission_guidance",
        confidence_band="high",
        clarification_needed=False,
        reply="Updated draft.",
        language="en",
        active_draft_id="drf_v1",
        draft_version=3,
        stale_ignored=True,
        request_id="vreq-1",
        trace_id="tr-test-1",
    )
    vt = VoiceTurnResponse(
        transcript="hello",
        detected_language=msg.language,
        needs_confirmation=False,
        assistant_reply=msg.reply,
        intent=msg.intent,
        tts_status="skipped_privacy",
        active_draft_id=msg.active_draft_id,
        draft_version=msg.draft_version,
        draft_summaries=msg.draft_summaries,
        intents=msg.intents,
        request_id=msg.request_id,
        stale_ignored=msg.stale_ignored,
    )
    assert vt.active_draft_id == "drf_v1"
    assert vt.draft_version == 3
    assert vt.stale_ignored is True
    assert vt.request_id == "vreq-1"
