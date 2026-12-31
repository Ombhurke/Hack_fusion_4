"""Regression tests for whole-draft real-world plausibility & coherence verification."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

from app.features.ai_support.catalog_grounding import CatalogSnapshot
from app.features.ai_support.config import AiSupportSettings
from app.features.ai_support.draft_coherence import (
    extract_named_routes,
    gather_location_grounding_evidence,
    verify_draft_coherence,
)
from app.features.ai_support.langgraph_agent import SupportTurnLangGraphRunner
from app.features.ai_support.provider import SupportLLMRequest, SupportLLMResponse
from app.features.ai_support.schemas import (
    ConversationState,
    PrefilledGrievanceDraft,
    SendSupportMessageRequest,
    SupportMessageRecord,
    SupportSessionRecord,
)


class _CriticProvider:
    """Stub async provider exposing generate_raw_json for coherence review tests."""

    def __init__(self, verdict_payload: dict[str, Any]) -> None:
        self._verdict_payload = verdict_payload
        self.raw_requests: list[SupportLLMRequest] = []

    async def generate_raw_json(self, request: SupportLLMRequest) -> dict[str, Any]:
        self.raw_requests.append(request)
        return self._verdict_payload

    async def generate_support_turn(self, _request: SupportLLMRequest) -> SupportLLMResponse:
        raise AssertionError("Not used in compose_and_guide unit tests")


def _make_state(
    *,
    llm_response: SupportLLMResponse,
    payload: SendSupportMessageRequest,
    prior_user_messages: list[str] | None = None,
) -> dict[str, Any]:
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
        "trace_id": "tr_coherence_test",
        "now": now,
        "user_msg_record": user_msg,
        "llm_response": llm_response,
        "intent_id": llm_response.intent,
        "tool_summaries": [],
        "citations": [],
        "tool_outputs": [],
        "outbound_context": [
            {"role": "user", "content": msg} for msg in (prior_user_messages or [])
        ],
        "catalog_snapshot": CatalogSnapshot(),
        "turn_attachments": [],
        "merged_attachments": [],
        "redact_cloud": False,
    }


def _make_runner(provider: Any) -> SupportTurnLangGraphRunner:
    return SupportTurnLangGraphRunner(
        settings=AiSupportSettings(),
        session_manager=MagicMock(),
        memory_manager=MagicMock(),
        provider=provider,
        tool_registry=MagicMock(),
        telemetry=MagicMock(),
        navigator_agent=MagicMock(),
        compose_reply_fn=lambda resp, _s, _o, _l: resp.reply,
    )


def test_extract_named_routes_detects_highway_codes_without_hardcoded_lists() -> None:
    routes = extract_named_routes("Severe potholes on NH99 and NH-44 near SH 255 in Nagpur.")
    assert routes == ["NH99", "NH-44", "SH255"]


def test_gather_location_grounding_reports_non_matching_route() -> None:
    draft = PrefilledGrievanceDraft(
        title="Road damage on NH99 near Nagpur",
        description="Large potholes reported on NH99 near Nagpur bypass.",
        category_id="C001",
        category_name="Roads and Infrastructure",
        subcategory="Potholes / damaged roads",
        department_name="Public Works Department",
        taluka_name="Nagpur",
        locality="NH99",
        location_source="current_turn_text",
        location_confirmed=True,
        ready_to_prefill=True,
    )
    grounding = asyncio.run(
        gather_location_grounding_evidence(
            draft,
            locale="en",
            geocode_fn=lambda _q, _lang: {
                "results": [
                    {
                        "display_address": "NH44, Nagpur, Maharashtra",
                        "locality_hint": "NH44",
                        "place_type": "trunk",
                    }
                ]
            },
        )
    )
    assert grounding is not None
    item = grounding["claimed_routes"][0]
    assert item["claimed_route"] == "NH99"
    assert item["geocode_status"] == "ok"
    assert item["exact_route_match_in_results"] is False


def test_coherence_gate_blocks_implausible_nh99_nagpur_draft_and_clears_location() -> None:
    provider = _CriticProvider(
        {
            "is_coherent": False,
            "verdict": "implausible_location",
            "issues": ["NH99 does not pass through Nagpur, Maharashtra."],
            "follow_up_question": (
                "NH99 does not appear to pass through Nagpur. Could you share the actual "
                "highway number (such as NH44 or NH53) or nearest landmark?"
            ),
            "problematic_fields": ["locality", "location_confirmation"],
        }
    )
    runner = _make_runner(provider)
    llm_resp = SupportLLMResponse(
        intent="support.submission_guidance",
        confidence_band="high",
        clarification_needed=False,
        reply="Your road grievance draft is ready.",
        draft_stage="ready_to_prefill",
        client_action="prefill_grievance_form",
        grievance_draft=PrefilledGrievanceDraft(
            title="Potholes on NH99 in Nagpur",
            description="Large potholes on NH99 near Nagpur causing traffic danger for days.",
            category_id="C001",
            category_name="Roads and Infrastructure",
            subcategory="Potholes / damaged roads",
            department_name="Public Works Department",
            taluka_name="Nagpur",
            locality="NH99",
            ready_to_prefill=True,
        ),
    )
    payload = SendSupportMessageRequest(
        content="There are potholes on NH99 near Nagpur for 3 days. Please repair the road."
    )
    out = asyncio.run(
        runner._node_compose_and_guide(_make_state(llm_response=llm_resp, payload=payload))
    )  # type: ignore[arg-type]

    assert out["grievance_draft"] is None
    assert out["client_action"] == "none"
    assert "NH99" in out["final_reply"]
    draft_state = out["next_draft_state"]
    assert draft_state.stage == "gathering_info"
    assert draft_state.lifecycle_stage == "awaiting_location_confirmation"
    assert draft_state.location_confirmed is False
    assert draft_state.locality == ""
    assert "locality" in draft_state.missing_fields


def test_primary_model_non_civic_verdict_blocks_without_second_llm_call() -> None:
    provider = _CriticProvider({"is_coherent": True, "verdict": "valid"})
    runner = _make_runner(provider)
    llm_resp = SupportLLMResponse(
        intent="support.submission_guidance",
        confidence_band="high",
        clarification_needed=False,
        reply="Ordering headphones is not a civic grievance. Please share a real public issue.",
        draft_stage="ready_to_prefill",
        client_action="prefill_grievance_form",
        coherence_verdict="non_civic",
        coherence_issues=["Draft mixed a product order request into the complaint."],
        grievance_draft=PrefilledGrievanceDraft(
            title="Order me two headphones",
            description="Please order two headphones in Nagpur.",
            category_id="C025",
            category_name="Food and Civil Supplies",
            subcategory="Ration shop service grievance",
            department_name="Food and Civil Supplies Department",
            taluka_name="Nagpur",
            locality="Nagpur",
            ready_to_prefill=True,
        ),
    )
    payload = SendSupportMessageRequest(content="Order me two headphones in Nagpur")
    out = asyncio.run(
        runner._node_compose_and_guide(_make_state(llm_response=llm_resp, payload=payload))
    )  # type: ignore[arg-type]

    assert out["grievance_draft"] is None
    assert out["client_action"] == "none"
    assert len(provider.raw_requests) == 0
    assert "not a civic grievance" in out["final_reply"].lower()


def test_valid_real_world_draft_passes_coherence_gate() -> None:
    provider = _CriticProvider(
        {
            "is_coherent": True,
            "verdict": "valid",
            "issues": [],
            "follow_up_question": None,
            "problematic_fields": [],
        }
    )
    runner = _make_runner(provider)
    llm_resp = SupportLLMResponse(
        intent="support.submission_guidance",
        confidence_band="high",
        clarification_needed=False,
        reply="I have prepared your grievance draft for review.",
        draft_stage="ready_to_prefill",
        client_action="prefill_grievance_form",
        grievance_draft=PrefilledGrievanceDraft(
            title="Burst drinking water pipeline near Vazirabad Chowk",
            description=(
                "A drinking water pipeline near Vazirabad Chowk in Nanded has been leaking "
                "continuously for 3 days, causing severe wastage and low supply pressure."
            ),
            category_id="C003",
            category_name="Water Supply",
            subcategory="Pipeline leakage",
            department_name="Water Supply Department",
            taluka_name="Nanded",
            locality="Vazirabad Chowk",
            desired_outcome="Repair the leaking pipeline and restore normal pressure.",
            ready_to_prefill=True,
        ),
    )
    payload = SendSupportMessageRequest(
        content="Burst water pipe near Vazirabad Chowk in Nanded for 3 days, please repair it."
    )
    out = asyncio.run(
        runner._node_compose_and_guide(_make_state(llm_response=llm_resp, payload=payload))
    )  # type: ignore[arg-type]

    assert out["grievance_draft"] is not None
    assert out["grievance_draft"].ready_to_prefill is True
    assert out["client_action"] == "prefill_grievance_form"
    assert len(provider.raw_requests) == 1


def test_verify_draft_coherence_ignores_unrelated_stub_payload() -> None:
    provider = _CriticProvider({"attachment_purpose": "document", "visual_summary": ""})
    draft = PrefilledGrievanceDraft(
        title="Broken streetlight",
        description="Streetlight near Station Road has been off for a week.",
        taluka_name="Nanded",
        locality="Station Road",
        ready_to_prefill=True,
    )
    result = asyncio.run(
        verify_draft_coherence(
            provider,  # type: ignore[arg-type]
            draft=draft,
            citizen_messages=["Streetlight off on Station Road Nanded for a week"],
            locale="en",
        )
    )
    assert result is None


def test_live_gps_phrase_does_not_match_electrical_hazard() -> None:
    from app.features.ai_support.catalog_drafting import match_category_for_issue

    matched = match_category_for_issue(
        "Use my live GPS location: Nagpur Rural Taluka, Nagpur, Maharashtra, 441111, India."
    )
    assert matched is None or matched["category_id"] != "C010"


def test_compose_preserves_llm_draft_without_dumping_chat_history() -> None:
    provider = _CriticProvider(
        {
            "is_coherent": True,
            "verdict": "valid",
            "issues": [],
            "follow_up_question": None,
            "problematic_fields": [],
        }
    )
    runner = _make_runner(provider)
    llm_resp = SupportLLMResponse(
        intent="support.submission_guidance",
        confidence_band="high",
        clarification_needed=False,
        reply="I have prepared your ration grievance draft.",
        draft_stage="ready_to_prefill",
        client_action="prefill_grievance_form",
        grievance_draft=PrefilledGrievanceDraft(
            title="Non-receipt of entitled free ration food grains",
            description=(
                "The complainant has not received entitled free food grains under the "
                "public distribution scheme for the past 10 days."
            ),
            category_id="C025",
            category_name="Food and Civil Supplies",
            subcategory="Ration shop service grievance",
            department_name="Food and Civil Supplies Department",
            taluka_name="Nagpur Rural",
            locality="Nagpur Rural Taluka",
            ready_to_prefill=True,
        ),
    )
    payload = SendSupportMessageRequest(
        content="Use my live GPS location: Nagpur Rural Taluka, Nagpur, Maharashtra, 441111, India."
    )
    out = asyncio.run(
        runner._node_compose_and_guide(
            _make_state(
                llm_response=llm_resp,
                payload=payload,
                prior_user_messages=[
                    "Heey How Are you",
                    "I need two headphones",
                    (
                        "Now government said that it will provide Free food to everyone. "
                        "But I did not got any free food."
                    ),
                    "What do you mean you failed idiot",
                    "Try again now",
                ],
            )
        )
    )  # type: ignore[arg-type]

    draft = out["grievance_draft"]
    assert draft is not None
    assert draft.title == "Non-receipt of entitled free ration food grains"
    assert "headphones" not in draft.description.lower()
    assert "heey" not in draft.description.lower()
    assert "try again" not in draft.description.lower()
    assert "civic grievance reported" not in draft.description.lower()
    assert draft.category_id == "C025"


def test_evaluator_regrounds_wrong_category_using_live_catalog() -> None:
    from app.features.ai_support.catalog_grounding import CatalogCategoryEntry

    provider = _CriticProvider(
        {
            "is_coherent": True,
            "verdict": "valid",
            "issues": [],
            "follow_up_question": None,
            "problematic_fields": [],
            "recommended_category_id": "C025",
        }
    )
    runner = _make_runner(provider)
    llm_resp = SupportLLMResponse(
        intent="support.submission_guidance",
        confidence_band="high",
        clarification_needed=False,
        reply="I have prepared your draft.",
        draft_stage="ready_to_prefill",
        client_action="prefill_grievance_form",
        grievance_draft=PrefilledGrievanceDraft(
            title="Non-receipt of entitled free ration food grains",
            description="Complainant has not received entitled free food grains for 10 days.",
            category_id="C010",
            category_name="Street Lighting and Electricity",
            subcategory="Exposed wire / electrical hazard",
            department_name="Electricity Distribution Department",
            taluka_name="Nagpur Rural",
            locality="Nagpur Rural Taluka",
            ready_to_prefill=True,
        ),
    )
    state = _make_state(
        llm_response=llm_resp,
        payload=SendSupportMessageRequest(content="Nagpur Rural Taluka, not getting free food."),
    )
    state["catalog_snapshot"] = CatalogSnapshot(
        categories=(
            CatalogCategoryEntry(
                category_id="C010",
                category_name="Street Lighting and Electricity",
                subcategory="Exposed wire / electrical hazard",
                department_code="D005",
                department_name="Electricity Distribution Department",
                sla_days=1,
                default_priority="CRITICAL",
            ),
            CatalogCategoryEntry(
                category_id="C025",
                category_name="Food and Civil Supplies",
                subcategory="Ration shop service grievance",
                department_code="D012",
                department_name="Food and Civil Supplies Department",
                sla_days=7,
                default_priority="MEDIUM",
            ),
        )
    )
    out = asyncio.run(runner._node_compose_and_guide(state))  # type: ignore[arg-type]
    draft = out["grievance_draft"]
    assert draft is not None
    assert draft.category_id == "C025"
    assert draft.department_name == "Food and Civil Supplies Department"


def test_evaluator_auto_regrounds_category_only_inconsistent_verdict() -> None:
    from app.features.ai_support.catalog_grounding import CatalogCategoryEntry

    provider = _CriticProvider(
        {
            "is_coherent": False,
            "verdict": "inconsistent",
            "issues": ["Wrong department for ration food grains."],
            "follow_up_question": "Should this go to Food and Civil Supplies?",
            "problematic_fields": [
                "category_id",
                "category_name",
                "subcategory",
                "department_name",
            ],
            "recommended_category_id": "C025",
        }
    )
    runner = _make_runner(provider)
    llm_resp = SupportLLMResponse(
        intent="support.submission_guidance",
        confidence_band="high",
        clarification_needed=False,
        reply="I have prepared your draft.",
        draft_stage="ready_to_prefill",
        client_action="prefill_grievance_form",
        grievance_draft=PrefilledGrievanceDraft(
            title="Non-receipt of entitled free ration food grains",
            description="Complainant has not received entitled free food grains for 10 days.",
            category_id="C010",
            category_name="Street Lighting and Electricity",
            subcategory="Exposed wire / electrical hazard",
            department_name="Electricity Distribution Department",
            taluka_name="Nagpur Rural",
            locality="Nagpur Rural Taluka",
            ready_to_prefill=True,
        ),
    )
    state = _make_state(
        llm_response=llm_resp,
        payload=SendSupportMessageRequest(content="Nagpur Rural Taluka, not getting free food."),
    )
    state["catalog_snapshot"] = CatalogSnapshot(
        categories=(
            CatalogCategoryEntry(
                category_id="C010",
                category_name="Street Lighting and Electricity",
                subcategory="Exposed wire / electrical hazard",
                department_code="D005",
                department_name="Electricity Distribution Department",
                sla_days=1,
                default_priority="CRITICAL",
            ),
            CatalogCategoryEntry(
                category_id="C025",
                category_name="Food and Civil Supplies",
                subcategory="Ration shop service grievance",
                department_code="D012",
                department_name="Food and Civil Supplies Department",
                sla_days=7,
                default_priority="MEDIUM",
            ),
        )
    )
    out = asyncio.run(runner._node_compose_and_guide(state))  # type: ignore[arg-type]
    draft = out["grievance_draft"]
    assert draft is not None
    assert draft.category_id == "C025"
    assert draft.department_name == "Food and Civil Supplies Department"
    assert out["client_action"] == "prefill_grievance_form"
