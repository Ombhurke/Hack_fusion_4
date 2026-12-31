"""Regression tests for location provenance and backend intake completeness gate."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from uuid import uuid4

from app.features.ai_support.catalog_grounding import CatalogSnapshot
from app.features.ai_support.config import AiSupportSettings
from app.features.ai_support.langgraph_agent import SupportTurnLangGraphRunner
from app.features.ai_support.provider import SupportLLMResponse
from app.features.ai_support.schemas import (
    ClientSupportContext,
    ConversationState,
    PrefilledGrievanceDraft,
    SendSupportMessageRequest,
    SupportMessageRecord,
    SupportSessionRecord,
)


def _make_runner() -> SupportTurnLangGraphRunner:
    return SupportTurnLangGraphRunner(
        settings=AiSupportSettings(),
        session_manager=MagicMock(),
        memory_manager=MagicMock(),
        provider=MagicMock(),
        tool_registry=MagicMock(),
        telemetry=MagicMock(),
        navigator_agent=MagicMock(),
        compose_reply_fn=lambda resp, _s, _o, _l: resp.reply,
    )


def _make_state(
    *,
    llm_response: SupportLLMResponse,
    payload: SendSupportMessageRequest,
) -> dict[str, object]:
    now = datetime.now(UTC)
    session = SupportSessionRecord(
        session_id=uuid4(),
        owner_type="anonymous",
        preferred_language="en",
        conversation_state=ConversationState(),
        messages=[],
        last_activity_at=now,
        created_at=now,
        updated_at=now,
        expires_at=now + timedelta(hours=1),
    )
    user_msg = SupportMessageRecord(
        message_id=uuid4(),
        session_id=session.session_id,
        turn_index=0,
        role="citizen",
        content=payload.content,
        language="en",
        created_at=now,
    )
    return {
        "session": session,
        "citizen": None,
        "payload": payload,
        "locale": "en",
        "auth_state": "anonymous",
        "trace_id": "tr_loc_test",
        "now": now,
        "user_msg_record": user_msg,
        "llm_response": llm_response,
        "intent_id": llm_response.intent,
        "tool_summaries": [],
        "citations": [],
        "tool_outputs": [],
        "outbound_context": [],
        "catalog_snapshot": CatalogSnapshot(),
        "turn_attachments": [],
        "merged_attachments": [],
        "redact_cloud": False,
    }


def test_unconfirmed_saved_location_blocks_ready_to_prefill_and_is_not_copied() -> None:
    runner = _make_runner()
    llm_resp = SupportLLMResponse(
        intent="support.submission_guidance",
        confidence_band="high",
        clarification_needed=False,
        reply="I have prepared your transport grievance.",
        draft_stage="ready_to_prefill",
        client_action="prefill_grievance_form",
        grievance_draft=PrefilledGrievanceDraft(
            title="No transport from village to city",
            description="No bus connectivity between our village and the city.",
            category_id="C021",
            category_name="Transport",
            subcategory="Bus stop / public transport facility issue",
            department_name="Transport Department",
            taluka_name="Man",
            locality="National Highway 47",
            ready_to_prefill=True,
        ),
    )
    payload = SendSupportMessageRequest(
        content="I live in Delhi. There is no transport from my village to the city.",
        client_context=ClientSupportContext(
            saved_taluka_name="Man",
            saved_locality="National Highway 47",
            location_suggestion_source="prior_draft_suggestion",
            location_suggestion_confirmed=False,
        ),
    )
    out = asyncio.run(
        runner._node_compose_and_guide(_make_state(llm_response=llm_resp, payload=payload))
    )  # type: ignore[arg-type]
    assert out["grievance_draft"] is None
    assert out["client_action"] == "none"
    draft_state = out["next_draft_state"]
    assert draft_state.stage == "gathering_info"
    assert draft_state.location_confirmed is False
    assert draft_state.locality == ""
    assert draft_state.taluka_name == ""
    assert "location_confirmation" in draft_state.missing_fields
    assert "National Highway 47" in out["final_reply"]
    assert "live GPS" in out["final_reply"]


def test_user_confirmed_suggestion_allows_ready_to_prefill_with_provenance() -> None:
    runner = _make_runner()
    llm_resp = SupportLLMResponse(
        intent="support.submission_guidance",
        confidence_band="high",
        clarification_needed=False,
        reply="I have prepared your grievance.",
        draft_stage="ready_to_prefill",
        client_action="prefill_grievance_form",
        grievance_draft=PrefilledGrievanceDraft(
            title="No transport from village to city",
            description="No bus connectivity between our village and the city.",
            category_id="C021",
            category_name="Transport",
            subcategory="Bus stop / public transport facility issue",
            department_name="Transport Department",
            taluka_name="Nanded",
            locality="Vazirabad Chowk",
            ready_to_prefill=True,
        ),
    )
    payload = SendSupportMessageRequest(
        content="Yes, please use my saved location.",
        client_context=ClientSupportContext(
            saved_taluka_name="Nanded",
            saved_locality="Vazirabad Chowk",
            location_suggestion_source="saved_profile_suggestion",
            location_suggestion_confirmed=True,
        ),
    )
    out = asyncio.run(
        runner._node_compose_and_guide(_make_state(llm_response=llm_resp, payload=payload))
    )  # type: ignore[arg-type]
    draft = out["grievance_draft"]
    assert draft is not None
    assert draft.location_confirmed is True
    assert draft.location_source == "user_confirmed_suggestion"
    assert out["next_draft_state"].stage == "ready_to_prefill"


def test_known_facts_locality_is_grounded_and_false_prefill_claim_is_replaced() -> None:
    runner = _make_runner()
    # Turn 1: citizen gives locality with space before comma, without naming taluka.
    llm_turn1 = SupportLLMResponse(
        intent="support.submission_guidance",
        confidence_band="high",
        clarification_needed=True,
        reply="Would you like to add a photo before I prefill?",
        draft_stage="gathering_info",
        client_action="none",
        known_facts={
            "category_id": "C004",
            "category_name": "Water Supply",
            "locality": "Vishnupuri, near SGGS College",
            "taluka_name": "Nanded",
        },
    )
    payload1 = SendSupportMessageRequest(
        content="Vishnupuri , near SGGS college",
        client_context=ClientSupportContext(
            saved_taluka_name="Nanded",
            saved_locality="vishnu puri",
            location_suggestion_source="saved_profile_suggestion",
            location_suggestion_confirmed=False,
        ),
    )
    state1 = _make_state(llm_response=llm_turn1, payload=payload1)
    out1 = asyncio.run(runner._node_compose_and_guide(state1))  # type: ignore[arg-type]
    ds1 = out1["next_draft_state"]
    assert ds1.locality == "Vishnupuri, near SGGS College"
    assert ds1.location_confirmed is True
    assert ds1.taluka_name == ""
    assert "taluka_name" not in ds1.known_facts

    # Turn 2: LLM prematurely claims "has been pre-filled" without confirmed taluka.
    llm_turn2 = SupportLLMResponse(
        intent="support.submission_guidance",
        confidence_band="high",
        clarification_needed=False,
        reply=(
            "Your grievance form is ready and has been pre-filled with all the details. "
            "Please review the form and click submit to send it officially."
        ),
        draft_stage="ready_to_prefill",
        client_action="prefill_grievance_form",
        grievance_draft=PrefilledGrievanceDraft(
            title="Low water supply in Vishnupuri",
            description="Irregular low water supply near SGGS college for two days.",
            category_id="C004",
            category_name="Water Supply",
            subcategory="Irregular water supply",
            department_name="Water Supply Department",
            locality="Vishnupuri, near SGGS College",
            taluka_name="",
            ready_to_prefill=True,
        ),
    )
    payload2 = SendSupportMessageRequest(
        content="Go ahead and fill the form and submit it too",
        client_context=ClientSupportContext(
            saved_taluka_name="Nanded",
            saved_locality="vishnu puri",
            location_suggestion_source="saved_profile_suggestion",
            location_suggestion_confirmed=False,
        ),
    )
    state2 = _make_state(llm_response=llm_turn2, payload=payload2)
    session2 = state2["session"]
    session2.conversation_state.draft_state = ds1  # type: ignore[union-attr]
    session2.conversation_state.drafts = {ds1.draft_id: ds1}  # type: ignore[union-attr]
    session2.conversation_state.active_draft_id = ds1.draft_id  # type: ignore[union-attr]
    out2 = asyncio.run(runner._node_compose_and_guide(state2))  # type: ignore[arg-type]
    assert out2["grievance_draft"] is None
    assert out2["client_action"] == "none"
    assert "has been pre-filled" not in out2["final_reply"].lower()
    assert "Vishnupuri, near SGGS College" in out2["final_reply"]
    assert "taluka" in out2["final_reply"].lower()
    assert out2["next_draft_state"].locality == "Vishnupuri, near SGGS College"
