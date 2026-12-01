"""Tests for A08 Dynamic Application Intelligence, general tools, and held-out unseen tasks."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features.ai_support.config import AiSupportSettings
from app.features.ai_support.dependencies import (
    get_optional_citizen,
    get_support_orchestrator,
    get_support_provider,
    get_support_session_manager,
    get_support_session_repository,
    get_support_telemetry,
    get_support_tool_registry,
)
from app.features.ai_support.guidance_planner import score_and_find_elements
from app.features.ai_support.memory import BoundedMemoryManager
from app.features.ai_support.orchestrator import CitizenSupportOrchestrator, SupportRateLimiter
from app.features.ai_support.provider import (
    FakeSupportProvider,
    ProposedToolCall,
    SupportLLMResponse,
)
from app.features.ai_support.router import router as ai_support_router
from app.features.ai_support.schemas import (
    ObservedElementPayload,
    ObservedElementRect,
    SafePageObservationPayload,
    SafeViewportPayload,
)
from app.features.ai_support.session_manager import (
    InMemorySupportSessionRepository,
    SupportSessionManager,
)
from app.features.ai_support.telemetry import InMemoryTelemetryEmitter
from app.features.ai_support.tool_registry import SupportToolRegistry
from app.features.ai_support.tool_validation import ToolExecutionContext


def _sample_observation(
    *, route: str = "/", changed_label: bool = False
) -> SafePageObservationPayload:
    return SafePageObservationPayload(
        revision=2,
        route=route,
        page_title="LokSuno Citizen Portal",
        viewport=SafeViewportPayload(width=1280, height=800, is_mobile=False),
        workflow_stage="grievance_submission_form"
        if "new_grievance" in route
        else "citizen_dashboard",
        elements=[
            ObservedElementPayload(
                element_id="citizen.emergency_112",
                label="Call 112",
                element_type="link",
                enabled=True,
                position_region="top-right",
                rect=ObservedElementRect(x=1140, y=16, width=100, height=36),
                tone_hint="red",
                purpose="Dial national emergency services 112 directly.",
            ),
            ObservedElementPayload(
                element_id="citizen.language_selector",
                label="Portal Language" if changed_label else "Language",
                element_type="select",
                enabled=True,
                position_region="top-right",
                rect=ObservedElementRect(x=980, y=16, width=140, height=36),
                tone_hint="neutral",
                purpose="Switch English, Hindi, or Marathi.",
            ),
            ObservedElementPayload(
                element_id="citizen.submit_grievance",
                label="Submit Grievance",
                element_type="button",
                enabled=False,
                position_region="center",
                rect=ObservedElementRect(x=420, y=620, width=160, height=40),
                tone_hint="green",
                nearby_heading="New Grievance",
                purpose="Submit completed grievance form.",
            ),
            ObservedElementPayload(
                element_id="citizen.custom_new_feature",
                label="Export Ward Summary",
                element_type="button",
                enabled=True,
                position_region="bottom-left",
                rect=ObservedElementRect(x=300, y=680, width=180, height=36),
                tone_hint="neutral",
                nearby_heading="My Grievance",
                purpose="Newly registered feature control.",
            ),
        ],
    )


def test_dynamic_element_discovery_positional_tone_state_and_ambiguity() -> None:
    obs = _sample_observation()

    # Positional + colour reference ("red button in the top-right corner")
    red_top_right = score_and_find_elements(obs, "the red button in the top-right corner")
    assert red_top_right.matches[0].element_id == "citizen.emergency_112"

    # Disabled state reference ("that disabled submit button")
    disabled_btn = score_and_find_elements(obs, "that disabled submit button")
    assert disabled_btn.matches[0].element_id == "citizen.submit_grievance"

    # Ambiguous reference clarifies rather than picking randomly
    amb_obs = SafePageObservationPayload(
        route="/",
        elements=[
            ObservedElementPayload(
                element_id="btn.a",
                label="Details",
                element_type="button",
                position_region="center",
            ),
            ObservedElementPayload(
                element_id="btn.b",
                label="Details",
                element_type="button",
                position_region="center",
            ),
        ],
    )
    amb_res = score_and_find_elements(amb_obs, "Details")
    assert amb_res.ambiguous is True
    assert len(amb_res.matches) == 2


@pytest.mark.anyio
async def test_held_out_unseen_feature_and_changed_labels_work_with_generic_tools() -> None:
    """Held-out evaluation: unseen feature + changed label works without predefined tour IDs."""
    obs = _sample_observation(changed_label=True)
    registry = SupportToolRegistry()
    ctx = ToolExecutionContext(
        session_id=uuid.uuid4(),
        citizen=None,
        preferred_language="en",
        trace_id="tr_heldout",
        page_observation=obs,
    )

    # 1. Newly registered element discovered dynamically
    found_new = await registry.execute_tool("find_element", {"query": "Export Ward Summary"}, ctx)
    assert found_new.summary.status == "succeeded"
    assert found_new.data["matches"][0]["element_id"] == "citizen.custom_new_feature"

    # 2. Changed label ("Portal Language" instead of "Language") still discovered & highlighted
    found_lang = await registry.execute_tool("find_element", {"query": "language selector"}, ctx)
    assert found_lang.data["matches"][0]["element_id"] == "citizen.language_selector"

    hl = await registry.execute_tool(
        "highlight_element",
        {
            "element_id": "citizen.custom_new_feature",
            "explanation": "Click Export Ward Summary to download the summary.",
            "expected_outcome": "Summary file downloads.",
            "locale": "en",
        },
        ctx,
    )
    assert hl.summary.status == "succeeded"
    assert hl.data["highlighted"] is True
    assert hl.data["dynamic_guide_action"]["target_id"] == "citizen.custom_new_feature"

    # 3. Missing target recovery
    hl_missing = await registry.execute_tool(
        "highlight_element",
        {"element_id": "nonexistent.control", "explanation": "Missing"},
        ctx,
    )
    assert hl_missing.data["highlighted"] is False


def test_stateful_guidance_loop_observe_pause_resume_and_replan() -> None:
    app = FastAPI()
    app.include_router(ai_support_router, prefix="/api/v1")
    settings = AiSupportSettings(_env_file=None, provider="fake", model="fake-a08")
    repo = InMemorySupportSessionRepository()
    sessions = SupportSessionManager(repo, settings)
    telemetry = InMemoryTelemetryEmitter()
    tools = SupportToolRegistry()

    def _dynamic_agent(req):
        return SupportLLMResponse(
            intent="support.app_navigation",
            confidence_band="high",
            reply="Use the highlighted control.",
            language=req.preferred_language,
            proposed_tool_calls=[
                ProposedToolCall(
                    call_id="c1",
                    tool_name="highlight_element",
                    arguments={
                        "element_id": "citizen.language_selector",
                        "explanation": "Select English, Hindi, or Marathi here.",
                        "expected_outcome": "Route /?view=my_grievances opens.",
                        "locale": req.preferred_language,
                    },
                )
            ],
        )

    provider = FakeSupportProvider(_dynamic_agent)
    orch = CitizenSupportOrchestrator(
        settings=settings,
        session_manager=sessions,
        memory_manager=BoundedMemoryManager(),
        provider=provider,
        tool_registry=tools,
        telemetry=telemetry,
        rate_limiter=SupportRateLimiter(max_requests=30, window_seconds=60),
    )

    app.dependency_overrides[get_optional_citizen] = lambda: None
    app.dependency_overrides[get_support_session_repository] = lambda: repo
    app.dependency_overrides[get_support_session_manager] = lambda: sessions
    app.dependency_overrides[get_support_telemetry] = lambda: telemetry
    app.dependency_overrides[get_support_tool_registry] = lambda: tools
    app.dependency_overrides[get_support_provider] = lambda: provider
    app.dependency_overrides[get_support_orchestrator] = lambda: orch

    client = TestClient(app)
    sess = client.post("/api/v1/ai/support/sessions", json={}).json()
    sid = sess["session_id"]
    hdrs = {"X-Support-Session-Token": sess["anonymous_session_token"]}

    obs1 = _sample_observation(route="/").model_dump(mode="json")
    msg = client.post(
        f"/api/v1/ai/support/sessions/{sid}/messages",
        json={"content": "Show me the language selector", "page_observation": obs1},
        headers=hdrs,
    )
    assert msg.status_code == 200
    body = msg.json()
    assert body["dynamic_guide_action"]["target_id"] == "citizen.language_selector"
    assert body["guidance_state"]["status"] == "GUIDING"

    # Pause & Resume
    p_res = client.post(
        f"/api/v1/ai/support/sessions/{sid}/guidance/control",
        json={"action": "pause"},
        headers=hdrs,
    )
    assert p_res.json()["status"] == "PAUSED"
    r_res = client.post(
        f"/api/v1/ai/support/sessions/{sid}/guidance/control",
        json={"action": "resume"},
        headers=hdrs,
    )
    assert r_res.json()["status"] == "GUIDING"

    # Unexpected route change triggers VERIFYING / replan_needed
    obs2 = _sample_observation(route="/?view=my_grievances").model_dump(mode="json")
    ob_res = client.post(
        f"/api/v1/ai/support/sessions/{sid}/guidance/observe",
        json={"page_observation": obs2, "user_action_hint": "navigated"},
        headers=hdrs,
    )
    assert ob_res.status_code == 200
    assert ob_res.json()["replan_needed"] is True
    assert ob_res.json()["guidance_state"]["status"] == "VERIFYING"
