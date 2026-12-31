"""Deterministic regression tests for Sahayak cross-draft isolation & location verification."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from app.features.ai_support.app_navigator_agent import NavigationSubAgent
from app.features.ai_support.catalog_grounding import CatalogCategoryEntry, CatalogSnapshot
from app.features.ai_support.config import AiSupportSettings
from app.features.ai_support.langgraph_agent import (
    SupportTurnLangGraphRunner,
    recompute_draft_missing_fields,
    resolve_draft_target,
    verify_per_draft_location_evidence,
)
from app.features.ai_support.memory import BoundedMemoryManager
from app.features.ai_support.provider import (
    DraftFieldPatch,
    SupportLLMRequest,
    SupportLLMResponse,
)
from app.features.ai_support.schemas import (
    ClientSupportContext,
    CreateSupportSessionRequest,
    GrievanceDraftProgressState,
    PrefilledGrievanceDraft,
    SendSupportMessageRequest,
    SupportMessageRecord,
    SupportMessageResponse,
    SupportSessionRecord,
)
from app.features.ai_support.session_manager import (
    InMemorySupportSessionRepository,
    SupportSessionManager,
)
from app.features.ai_support.telemetry import InMemoryTelemetryEmitter
from app.features.ai_support.tool_registry import SupportToolRegistry


def _sample_catalog() -> CatalogSnapshot:
    return CatalogSnapshot(
        categories=[
            CatalogCategoryEntry(
                category_id="CAT-ELEC-01",
                category_name="Street Lighting and Electricity",
                subcategory="Streetlight not working",
                department_code="D005",
                department_name="Electricity Distribution Department",
                default_priority="MEDIUM",
                sla_days=3,
            ),
            CatalogCategoryEntry(
                category_id="CAT-SAN-01",
                category_name="Solid Waste Management",
                subcategory="Garbage not collected",
                department_code="D002",
                department_name="Sanitation Department",
                default_priority="MEDIUM",
                sla_days=2,
            ),
            CatalogCategoryEntry(
                category_id="CAT-WATER-01",
                category_name="Water Supply",
                subcategory="No water supply",
                department_code="D001",
                department_name="Water Supply Department",
                default_priority="HIGH",
                sla_days=2,
            ),
        ]
    )


class _ScriptedProvider:
    """Deterministic fake provider capturing requests and returning scripted responses."""

    def __init__(self, responses: list[SupportLLMResponse]) -> None:
        self._responses = list(responses)
        self.requests: list[SupportLLMRequest] = []

    async def generate_support_turn(self, request: SupportLLMRequest) -> SupportLLMResponse:
        self.requests.append(request)
        if not self._responses:
            raise AssertionError("Unexpected extra LLM call in scripted test.")
        return self._responses.pop(0)

    async def generate_raw_json(self, request: SupportLLMRequest) -> dict[str, Any]:
        self.requests.append(request)
        return {
            "is_coherent": True,
            "verdict": "valid",
            "issues": [],
            "follow_up_question": None,
            "problematic_fields": [],
            "recommended_category_id": None,
        }


def _make_runner(
    responses: list[SupportLLMResponse],
    *,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[
    SupportTurnLangGraphRunner,
    _ScriptedProvider,
    SupportSessionManager,
    InMemorySupportSessionRepository,
]:
    import app.features.ai_support.langgraph_agent as lg_mod

    monkeypatch.setattr(lg_mod, "load_catalog_snapshot", lambda **_kw: _sample_catalog())
    settings = AiSupportSettings(provider="gemini", model="gemini-test", api_key="synthetic")
    provider = _ScriptedProvider(responses)
    repo = InMemorySupportSessionRepository()
    sessions = SupportSessionManager(repo, settings)
    memory = BoundedMemoryManager()
    tools = SupportToolRegistry()
    telemetry = InMemoryTelemetryEmitter()
    nav_agent = NavigationSubAgent(provider=provider)
    runner = SupportTurnLangGraphRunner(
        settings=settings,
        session_manager=sessions,
        memory_manager=memory,
        provider=provider,
        tool_registry=tools,
        telemetry=telemetry,
        navigator_agent=nav_agent,
        compose_reply_fn=lambda llm, _ts, _to, _loc: llm.reply,
    )
    return runner, provider, sessions, repo


def _now() -> datetime:
    return datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)


async def _exec_turn(
    runner: SupportTurnLangGraphRunner,
    repo: InMemorySupportSessionRepository,
    session_id: uuid.UUID,
    payload: SendSupportMessageRequest,
) -> tuple[SupportMessageResponse, SupportSessionRecord]:
    session = repo.get_session(session_id)
    assert session is not None
    now = _now()
    user_msg = SupportMessageRecord(
        message_id=uuid.uuid4(),
        session_id=session.session_id,
        turn_index=len(session.messages),
        role="citizen",
        content=payload.content,
        language="en",
        created_at=now,
    )
    resp = await runner.run_turn(
        session=session,
        citizen=None,
        payload=payload,
        locale="en",
        auth_state="anonymous",
        trace_id=str(uuid.uuid4()),
        now=now,
        user_msg_record=user_msg,
    )
    updated = repo.get_session(session_id)
    assert updated is not None
    return resp, updated


def test_draft_patches_validator_coerces_safely_and_caps_at_three() -> None:
    resp = SupportLLMResponse.model_validate(
        {
            "intent": "support.submission_guidance",
            "reply": "Updated and created drafts.",
            "draft_patches": [
                {
                    "action": "update_existing",
                    "target_draft_id": "drf_1",
                    "expected_version": 2,
                    "known_facts": {"days": 3, "no_photo": True, "skip": None},
                },
                "not-a-dict-drop-me",
                {"action": "bogus_action", "label": "Second Draft"},
                {"action": "create_new", "label": "Third Draft"},
                {"action": "create_new", "label": "Dropped Fourth Draft"},
            ],
        }
    )
    assert len(resp.draft_patches) == 3
    assert resp.draft_patches[0].known_facts == {"days": "3", "no_photo": "true"}
    assert resp.draft_patches[1].action == "update_existing"
    assert resp.draft_patches[1].label == "Second Draft"
    assert resp.draft_patches[2].action == "create_new"


def test_recompute_missing_fields_drops_stale_contradictions() -> None:
    draft = GrievanceDraftProgressState(
        draft_id="drf_a",
        version=2,
        category_id="CAT-ELEC-01",
        category_name="Street Lighting and Electricity",
        department_name="Electricity Distribution Department",
        taluka_name="Nagpur Urban",
        locality="Near Dharampeth library",
        location_confirmed=True,
        location_source="current_turn_text",
        incident_duration="days_1_7",
        desired_outcome="Inspect and repair streetlights",
    )
    missing = recompute_draft_missing_fields(
        draft,
        llm_missing_fields=[
            "taluka_name",
            "locality",
            "location_confirmation",
            "desired_outcome",
            "pole_number",
        ],
    )
    assert missing == ["pole_number"]


def test_location_rejects_model_self_asserted_and_unconfirmed_suggestion() -> None:
    empty_draft = GrievanceDraftProgressState(draft_id="drf_1", version=1)
    ctx = ClientSupportContext(
        saved_taluka_name="Amravati",
        saved_locality="Rajapeth",
        location_suggestion_source="saved_profile_suggestion",
        location_suggestion_confirmed=False,
        gps_available=False,
    )
    # Model self-claims Amravati / Rajapeth with NO mention in current turn.
    confirmed, source, tal, loc, _jur = verify_per_draft_location_evidence(
        target_draft=empty_draft,
        candidate_taluka="Amravati",
        candidate_locality="Rajapeth",
        candidate_jurisdiction_id="jur-amravati",
        location_evidence_text="Amravati, Rajapeth",
        current_turn_text="There is a broken streetlight for three nights.",
        client_context=ctx,
    )
    assert confirmed is False
    assert source == "unset"
    assert tal == ""
    assert loc == ""


def test_location_explicit_gps_refusal_overrides_cached_gps() -> None:
    empty_draft = GrievanceDraftProgressState(draft_id="drf_1", version=1)
    ctx = ClientSupportContext(
        gps_available=True,
        gps_latitude=21.1458,
        gps_longitude=79.0882,
        gps_accuracy_metres=10.0,
        gps_address="Wrong Cached Spot, Amravati",
    )
    confirmed, source, tal, loc, _jur = verify_per_draft_location_evidence(
        target_draft=empty_draft,
        candidate_taluka="Nagpur Urban",
        candidate_locality="Near Dharampeth library",
        candidate_jurisdiction_id="",
        location_evidence_text="Nagpur Urban, near Dharampeth library",
        current_turn_text=(
            "Do not use GPS or my saved address. Location is Nagpur Urban, near Dharampeth library."
        ),
        client_context=ctx,
    )
    assert confirmed is True
    assert source == "current_turn_text"
    assert tal == "Nagpur Urban"
    assert loc == "Near Dharampeth library"


def test_legacy_flat_new_draft_updates_source_before_suspending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exact repro when model emits flat grievance_draft alongside task_transition='new_draft'."""
    asyncio.run(_run_legacy_flat_new_draft_updates_source_before_suspending(monkeypatch))


async def _run_legacy_flat_new_draft_updates_source_before_suspending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    t1 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="I cannot order headphones, but I can draft your streetlight complaint.",
        draft_stage="gathering_info",
        grievance_draft=PrefilledGrievanceDraft(
            title="Streetlights not working near Dharampeth",
            description="Streetlights have not been working near Dharampeth for three nights.",
            category_id="CAT-ELEC-01",
            category_name="Street Lighting and Electricity",
            subcategory="Streetlight not working",
            department_name="Electricity Distribution Department",
            locality="near Dharampeth",
            incident_duration="days_1_7",
            ready_to_prefill=False,
        ),
        new_draft_label="Streetlight Issue - Dharampeth",
        missing_fields=["taluka", "desired_outcome"],
    )
    # Turn 2 simulates the exact buggy LLM output shape:
    # task_transition="new_draft", new_draft_label="Garbage Collection Issue - Laxmi Nagar",
    # BUT flat grievance_draft contains the STREETLIGHT fields!
    t2 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="I saved your streetlight draft and started a separate garbage grievance.",
        draft_stage="gathering_info",
        task_transition="new_draft",
        new_draft_label="Garbage Collection Issue - Laxmi Nagar",
        grievance_draft=PrefilledGrievanceDraft(
            title="Streetlight Issue - Dharampeth",
            description="Inspect and repair streetlights near Dharampeth library, Nagpur Urban.",
            category_id="CAT-ELEC-01",
            category_name="Street Lighting and Electricity",
            subcategory="Streetlight not working",
            department_name="Electricity Distribution Department",
            taluka_name="Nagpur Urban",
            locality="Near Dharampeth library",
            location_source="current_turn_text",
            location_confirmed=True,
            incident_duration="days_1_7",
            desired_outcome="Inspect and repair the streetlights to restore illumination.",
            ready_to_prefill=False,
        ),
        known_facts={"photo_status": "no photo available"},
        missing_fields=["taluka_name", "locality"],
        client_action="prefill_grievance_form",
    )

    runner, _provider, sessions, repo = _make_runner([t1, t2], monkeypatch=monkeypatch)
    created = sessions.create_session(
        CreateSupportSessionRequest(preferred_language="en"), citizen=None
    )

    r1, _s1 = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content=(
                "Order two headphones for me. Also draft a grievance about the streetlights "
                "not working near Dharampeth for the last three nights. Do not submit anything yet."
            )
        ),
    )
    d1_id = r1.active_draft_id
    assert d1_id is not None

    r2, session = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content=(
                "Inspect and repair the streetlights to restore illumination. "
                "The location is near Dharampeth library, Nagpur Urban. No photo is available. "
                "Keep this as a draft, then start the separate garbage grievance."
            ),
            target_draft_id=d1_id,
            expected_draft_version=r1.draft_version,
        ),
    )
    d2_id = r2.active_draft_id
    assert d2_id is not None and d2_id != d1_id
    # Source draft preview must NOT leak onto the freshly created garbage draft!
    assert r2.grievance_draft is None
    assert r2.client_action == "none"

    saved_d1 = session.conversation_state.drafts[d1_id]
    saved_d2 = session.conversation_state.drafts[d2_id]

    # Source draft kept ALL its grounded fields before being suspended.
    assert saved_d1.lifecycle_stage == "suspended"
    assert saved_d1.category_id == "CAT-ELEC-01"
    assert saved_d1.department_name == "Electricity Distribution Department"
    assert saved_d1.taluka_name == "Nagpur Urban"
    assert saved_d1.locality == "Near Dharampeth library"
    assert saved_d1.location_confirmed is True
    assert saved_d1.desired_outcome == (
        "Inspect and repair the streetlights to restore illumination."
    )
    assert saved_d1.missing_fields == []
    assert saved_d1.submission_ref is None

    # New garbage draft is COMPLETELY CLEAN — zero cross-draft contamination!
    assert saved_d2.label == "Garbage Collection Issue - Laxmi Nagar"
    assert saved_d2.category_id == ""
    assert saved_d2.category_name == ""
    assert saved_d2.department_name == ""
    assert saved_d2.taluka_name == ""
    assert saved_d2.locality == ""
    assert saved_d2.location_confirmed is False
    assert saved_d2.location_source == "unset"
    assert saved_d2.desired_outcome == ""
    assert saved_d2.submission_ref is None
    assert "category" in saved_d2.missing_fields
    assert "taluka" in saved_d2.missing_fields
    assert "locality" in saved_d2.missing_fields
    assert "location_confirmation" in saved_d2.missing_fields
    assert "desired_outcome" in saved_d2.missing_fields


def test_explicit_draft_patches_isolate_two_drafts_and_block_location_theft(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Explicit draft_patches update source first, create clean second draft, block theft."""
    asyncio.run(_run_explicit_draft_patches_isolate_two_drafts(monkeypatch))


async def _run_explicit_draft_patches_isolate_two_drafts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    t1 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="I cannot order headphones. What is the Taluka and desired resolution?",
        draft_stage="gathering_info",
        new_draft_label="Streetlight Issue - Dharampeth",
        grievance_draft=PrefilledGrievanceDraft(
            title="Streetlights not working near Dharampeth",
            description="Streetlights off near Dharampeth for 3 nights.",
            category_id="CAT-ELEC-01",
            category_name="Street Lighting and Electricity",
            subcategory="Streetlight not working",
            department_name="Electricity Distribution Department",
            locality="near Dharampeth",
            incident_duration="days_1_7",
            ready_to_prefill=False,
        ),
    )

    runner, _provider, sessions, repo = _make_runner([t1], monkeypatch=monkeypatch)
    created = sessions.create_session(
        CreateSupportSessionRequest(preferred_language="en"), citizen=None
    )

    r1, _s1 = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content=(
                "Order two headphones for me. Also draft a grievance about the streetlights "
                "not working near Dharampeth for the last three nights."
            )
        ),
    )
    d1_id = r1.active_draft_id
    d1_ver = r1.draft_version
    assert d1_id is not None and d1_ver is not None

    # Turn 2: updates Draft 1 with Nagpur Urban + Dharampeth library + desired outcome,
    # AND creates Draft 2 (garbage) trying to sneak in Draft 1's Dharampeth location!
    t2 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Saved streetlight draft and started garbage draft.",
        draft_stage="gathering_info",
        task_transition="new_draft",
        draft_patches=[
            DraftFieldPatch(
                action="update_existing",
                target_draft_id=d1_id,
                expected_version=d1_ver,
                category_id="CAT-ELEC-01",
                taluka_name="Nagpur Urban",
                locality="Near Dharampeth library",
                location_evidence_text="Nagpur Urban, near Dharampeth library",
                desired_outcome="Repair streetlights to restore illumination.",
            ),
            DraftFieldPatch(
                action="create_new",
                label="Garbage Collection Issue - Laxmi Nagar",
                category_id="CAT-SAN-01",
                # Deliberately try to steal Draft 1's location (must be rejected!)
                taluka_name="Nagpur Urban",
                locality="Near Dharampeth library",
                incident_duration="days_1_7",
            ),
        ],
    )
    _provider._responses.append(t2)

    r2, session = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content=(
                "Do not use GPS or my saved address. Location is Nagpur Urban, "
                "near Dharampeth library. Please request repair of the streetlights. "
                "Also start a separate grievance for garbage "
                "not collected for five days near Laxmi Nagar square."
            ),
            target_draft_id=d1_id,
            expected_draft_version=d1_ver,
        ),
    )
    d2_id = r2.active_draft_id
    assert d2_id is not None and d2_id != d1_id

    saved_d1 = session.conversation_state.drafts[d1_id]
    saved_d2 = session.conversation_state.drafts[d2_id]

    assert saved_d1.lifecycle_stage == "suspended"
    assert saved_d1.department_name == "Electricity Distribution Department"
    assert saved_d1.taluka_name == "Nagpur Urban"
    assert saved_d1.locality == "Near Dharampeth library"
    assert saved_d1.location_confirmed is True
    assert saved_d1.missing_fields == []

    assert saved_d2.category_id == "CAT-SAN-01"
    assert saved_d2.department_name == "Sanitation Department"
    assert saved_d2.incident_duration == "days_1_7"
    # Stolen Draft 1 location MUST be rejected!
    assert saved_d2.taluka_name == ""
    assert saved_d2.locality == ""
    assert saved_d2.location_confirmed is False
    assert saved_d2.stage == "gathering_info"
    assert "taluka" in saved_d2.missing_fields
    assert "locality" in saved_d2.missing_fields
    assert "desired_outcome" in saved_d2.missing_fields

    # Turn 3: repeating create_new with identical label+category must reuse d2 (no duplicate!)
    # Flat known_facts meant for Draft 1 MUST NOT leak into Draft 2 when draft_patches is present.
    t3_dup = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Continuing your garbage draft.",
        draft_stage="ready_to_prefill",
        task_transition="new_draft",
        known_facts={
            "taluka": "Nagpur Urban",
            "locality": "Near Dharampeth library",
            "desired_outcome": "Repair streetlights to restore illumination.",
        },
        missing_fields=["taluka", "locality", "title"],
        draft_patches=[
            DraftFieldPatch(
                action="create_new",
                label="Garbage Collection Issue - Laxmi Nagar",
                category_id="CAT-SAN-01",
                locality="Laxmi Nagar square",
                location_evidence_text="Laxmi Nagar square",
            )
        ],
    )
    _provider._responses.append(t3_dup)
    r3, session3 = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content="Please continue the garbage issue near Laxmi Nagar square."
        ),
    )
    assert r3.active_draft_id == d2_id
    assert len(session3.conversation_state.drafts) == 2
    reused_d2 = session3.conversation_state.drafts[d2_id]
    assert reused_d2.locality == "Laxmi Nagar square"
    assert reused_d2.taluka_name == ""
    assert reused_d2.known_facts == {}
    assert "locality" not in reused_d2.missing_fields
    # Without verified taluka, stage must stay gathering_info (never ready_to_prefill!).
    assert reused_d2.stage == "gathering_info"


def test_switch_back_and_correct_first_draft_preserves_second_and_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Switching back to Draft 1 & revising it must not overwrite label or pollute Draft 2."""
    asyncio.run(_run_switch_back_and_correct_first_draft(monkeypatch))


async def _run_switch_back_and_correct_first_draft(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    t1 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Started water draft.",
        draft_stage="gathering_info",
        new_draft_label="Water Supply - Wardha",
        grievance_draft=PrefilledGrievanceDraft(
            title="No water supply",
            description="No water supply in Wardha.",
            category_id="CAT-WATER-01",
            category_name="Water Supply",
            subcategory="No water supply",
            department_name="Water Supply Department",
            taluka_name="Wardha",
            locality="Station Road",
            ready_to_prefill=False,
        ),
    )
    t2 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Started sanitation draft.",
        draft_stage="gathering_info",
        task_transition="new_draft",
        draft_patches=[
            DraftFieldPatch(
                action="create_new",
                label="Garbage - Hinganghat",
                category_id="CAT-SAN-01",
                taluka_name="Hinganghat",
                locality="Main Square",
                location_evidence_text="Hinganghat Main Square",
                incident_duration="days_1_7",
            )
        ],
    )
    runner, provider, sessions, repo = _make_runner([t1, t2], monkeypatch=monkeypatch)
    created = sessions.create_session(
        CreateSupportSessionRequest(preferred_language="en"), citizen=None
    )

    r1, _s1 = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(content="No water supply in Wardha Station Road."),
    )
    d1_id = r1.active_draft_id
    assert d1_id is not None

    r2, _s2 = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content="Start a separate garbage complaint at Hinganghat Main Square for 3 days."
        ),
    )
    d2_id = r2.active_draft_id
    assert d2_id is not None and d2_id != d1_id

    # Switch back to d1 and send a stray new_draft_label (must NOT rename d1!).
    # Also try to inject "Amravati" from thin air (must be rejected!).
    t3 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=False,
        reply="Updated water draft.",
        draft_stage="ready_to_prefill",
        task_transition="switch_draft",
        target_draft_id=d1_id,
        new_draft_label="STRAY WRONG LABEL",
        client_action="prefill_grievance_form",
        grievance_draft=PrefilledGrievanceDraft(
            title="No water supply in Wardha",
            description="No water supply at Station Road, Wardha for two days.",
            category_id="CAT-WATER-01",
            category_name="Water Supply",
            subcategory="No water supply",
            department_name="Water Supply Department",
            taluka_name="Wardha",
            locality="Station Road",
            incident_duration="days_1_7",
            desired_outcome="Restore daily water supply.",
            ready_to_prefill=True,
        ),
    )
    provider._responses.append(t3)

    r3, session = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content="Please restore daily water supply. It started two days ago.",
            task_transition="switch_draft",
            target_draft_id=d1_id,
        ),
    )
    assert r3.active_draft_id == d1_id
    saved_d1 = session.conversation_state.drafts[d1_id]
    saved_d2 = session.conversation_state.drafts[d2_id]

    assert saved_d1.label == "Water Supply - Wardha"
    assert saved_d1.taluka_name == "Wardha"
    assert saved_d1.locality == "Station Road"
    assert saved_d1.desired_outcome == "Restore daily water supply."
    assert saved_d1.missing_fields == []

    # Draft 2 untouched!
    assert saved_d2.label == "Garbage - Hinganghat"
    assert saved_d2.department_name == "Sanitation Department"
    assert saved_d2.taluka_name == "Hinganghat"
    assert saved_d2.locality == "Main Square"

    # Verify coherence evaluator received ONLY draft-scoped evidence (NOT "Hinganghat" from d2).
    assert len(provider.requests) == 4  # 3 turns + 1 coherence check
    coherence_req = provider.requests[-1]
    assert "Hinganghat" not in coherence_req.user_message


def test_explicit_user_authorized_location_reuse_only_with_consent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asyncio.run(_run_explicit_user_authorized_location_reuse(monkeypatch))


async def _run_explicit_user_authorized_location_reuse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    t1 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Water draft created.",
        draft_stage="gathering_info",
        new_draft_label="Water Supply - Wardha",
        grievance_draft=PrefilledGrievanceDraft(
            title="No water supply",
            description="No water supply in Wardha.",
            category_id="CAT-WATER-01",
            category_name="Water Supply",
            subcategory="No water supply",
            department_name="Water Supply Department",
            taluka_name="Wardha",
            locality="Civil Lines",
            ready_to_prefill=False,
        ),
    )
    runner, provider, sessions, repo = _make_runner([t1], monkeypatch=monkeypatch)
    created = sessions.create_session(
        CreateSupportSessionRequest(preferred_language="en"), citizen=None
    )

    r1, _s1 = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(content="No water supply in Wardha Civil Lines."),
    )
    d1_id = r1.active_draft_id
    assert d1_id is not None

    # First try reuse WITHOUT explicit user phrase -> must NOT copy location.
    t2_no_consent = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Started garbage draft.",
        draft_stage="gathering_info",
        task_transition="new_draft",
        reuse_location_from_draft_id=d1_id,
        new_draft_label="Garbage - Unconfirmed",
    )
    provider._responses.append(t2_no_consent)
    r2, s2 = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content="Also start a separate garbage complaint."
        ),
    )
    d2_id = r2.active_draft_id
    assert d2_id is not None
    assert s2.conversation_state.drafts[d2_id].location_confirmed is False
    assert s2.conversation_state.drafts[d2_id].taluka_name == ""

    # Now WITH explicit user phrase "same location" -> allowed!
    t3_with_consent = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Started streetlight draft at same location.",
        draft_stage="gathering_info",
        task_transition="new_draft",
        reuse_location_from_draft_id=d1_id,
        new_draft_label="Streetlight - Same Spot",
    )
    provider._responses.append(t3_with_consent)
    r3, session = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content="Start another complaint for streetlights at the same location."
        ),
    )
    d3_id = r3.active_draft_id
    assert d3_id is not None
    saved_d3 = session.conversation_state.drafts[d3_id]
    assert saved_d3.location_confirmed is True
    assert saved_d3.location_source == "user_confirmed_suggestion"
    assert saved_d3.taluka_name == "Wardha"
    assert saved_d3.locality == "Civil Lines"


def test_cross_draft_user_corpus_does_not_confirm_other_draft(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """City mentioned in Draft A must never confirm Draft B via whole-conversation history."""
    asyncio.run(_run_cross_draft_user_corpus_does_not_confirm_other_draft(monkeypatch))


async def _run_cross_draft_user_corpus_does_not_confirm_other_draft(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    t1 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Started draft A.",
        draft_stage="gathering_info",
        new_draft_label="Draft A",
        grievance_draft=PrefilledGrievanceDraft(
            title="Water leak in Amravati",
            description="Water leak in Amravati.",
            category_id="CAT-WATER-01",
            category_name="Water Supply",
            subcategory="No water supply",
            department_name="Water Supply Department",
            taluka_name="Amravati",
            locality="Rajkamal Square",
            ready_to_prefill=False,
        ),
    )
    t2 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=False,
        reply="Ready to prefill draft B.",
        draft_stage="ready_to_prefill",
        task_transition="new_draft",
        client_action="prefill_grievance_form",
        new_draft_label="Draft B - Garbage",
        grievance_draft=PrefilledGrievanceDraft(
            title="Garbage dump",
            description="Garbage dump causing odor.",
            category_id="CAT-SAN-01",
            category_name="Solid Waste Management",
            subcategory="Garbage not collected",
            department_name="Sanitation Department",
            # Model sneaks Amravati from Turn 1 into Draft B with location_confirmed=True!
            taluka_name="Amravati",
            locality="Rajkamal Square",
            location_source="current_turn_text",
            location_confirmed=True,
            desired_outcome="Clear the garbage.",
            ready_to_prefill=True,
        ),
    )
    runner, _provider, sessions, repo = _make_runner([t1, t2], monkeypatch=monkeypatch)
    created = sessions.create_session(
        CreateSupportSessionRequest(preferred_language="en"), citizen=None
    )

    await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(content="Water leak at Rajkamal Square, Amravati."),
    )
    r2, session = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content="Start a separate garbage complaint and clear the garbage."
        ),
    )
    d2_id = r2.active_draft_id
    assert d2_id is not None
    saved_d2 = session.conversation_state.drafts[d2_id]
    assert saved_d2.location_confirmed is False
    assert saved_d2.taluka_name == ""
    assert saved_d2.locality == ""
    assert r2.grievance_draft is None
    assert r2.client_action == "none"


def test_edb00826_reroutes_incompatible_active_target_and_keeps_two_drafts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exact edb00826 repro: update_existing targeting active garbage draft with streetlight data
    must reroute to streetlight draft and reuse garbage draft — NEVER create a 3rd draft!"""
    asyncio.run(_run_edb00826_regression(monkeypatch))


async def _run_edb00826_regression(monkeypatch: pytest.MonkeyPatch) -> None:
    t1 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Cannot process headphones. Share Taluka for streetlight issue near Dharampeth.",
        draft_stage="gathering_info",
        new_draft_label="Streetlight Issue - Dharampeth",
        grievance_draft=PrefilledGrievanceDraft(
            title="Streetlights not working near Dharampeth",
            description="Streetlights off for three nights near Dharampeth.",
            category_id="CAT-ELEC-01",
            category_name="Street Lighting and Electricity",
            subcategory="Streetlight not working",
            department_name="Electricity Distribution Department",
            locality="Near Dharampeth",
            incident_duration="days_1_7",
        ),
    )
    runner, provider, sessions, repo = _make_runner([t1], monkeypatch=monkeypatch)
    created = sessions.create_session(
        CreateSupportSessionRequest(preferred_language="en"), citizen=None
    )

    r1, _ = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content=(
                "Order two headphones for me. Also draft a grievance about the streetlights "
                "not working near Dharampeth for the last three nights. Do not submit anything yet."
            )
        ),
    )
    d_light = r1.active_draft_id
    assert d_light is not None

    # Turn 2: updates streetlight draft and creates garbage draft (empty category, just label)
    t2 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Saved streetlight draft and started garbage draft.",
        draft_stage="gathering_info",
        task_transition="new_draft",
        draft_patches=[
            DraftFieldPatch(
                action="update_existing",
                target_draft_id=d_light,
                expected_version=r1.draft_version,
                category_id="CAT-ELEC-01",
                taluka_name="Nagpur Urban",
                locality="Near Dharampeth library",
                location_evidence_text="Nagpur Urban, near Dharampeth library",
                desired_outcome="Request repair of the streetlights",
            ),
            DraftFieldPatch(
                action="create_new",
                label="Garbage Collection Issue - Laxmi Nagar",
                category_id="CAT-SAN-01",
                locality="Laxmi Nagar square",
                location_evidence_text="Laxmi Nagar square",
                incident_duration="days_1_7",
            ),
        ],
    )
    provider._responses.append(t2)
    r2, _ = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content=(
                "Do not use GPS or my saved address. Location is Nagpur Urban, "
                "near Dharampeth library. Please request repair of the streetlights. "
                "Also start a separate grievance for garbage not collected for five days "
                "near Laxmi Nagar square."
            ),
            target_draft_id=d_light,
            expected_draft_version=r1.draft_version,
            client_context=ClientSupportContext(gps_available=False),
        ),
    )
    d_garb = r2.active_draft_id
    assert d_garb is not None and d_garb != d_light

    # Turn 3: reproduces the exact edb00826 bad LLM output:
    # update_existing mistakenly targets active GARBAGE draft (d_garb) with streetlight C009 data!
    # create_new asks to start "Garbage Collection Issue - Laxmi Nagar" with C006!
    t3 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Updated streetlight draft and continuing garbage draft.",
        draft_stage="gathering_info",
        task_transition="new_draft",
        draft_patches=[
            DraftFieldPatch(
                action="update_existing",
                target_draft_id=d_garb,
                category_id="CAT-ELEC-01",
                taluka_name="Nagpur Urban",
                locality="Near Dharampeth library, Nagpur Urban",
                location_evidence_text="near Dharampeth library, Nagpur Urban",
                desired_outcome="Inspect and repair the streetlights to restore illumination",
            ),
            DraftFieldPatch(
                action="create_new",
                label="Garbage Collection Issue - Laxmi Nagar",
                category_id="CAT-SAN-01",
            ),
        ],
    )
    provider._responses.append(t3)
    r3, s3 = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content=(
                "Inspect and repair the streetlights to restore illumination. "
                "The location is near Dharampeth library, Nagpur Urban. No photo is available. "
                "Keep this as a draft, then start the separate garbage grievance."
            ),
            target_draft_id=d_garb,
            expected_draft_version=r2.draft_version,
            client_context=ClientSupportContext(gps_available=False),
        ),
    )
    assert len(s3.conversation_state.drafts) == 2
    assert r3.active_draft_id == d_garb
    light = s3.conversation_state.drafts[d_light]
    garb = s3.conversation_state.drafts[d_garb]

    assert light.category_id == "CAT-ELEC-01"
    assert light.taluka_name == "Nagpur Urban"
    assert "Dharampeth" in light.locality
    assert light.desired_outcome == "Inspect and repair the streetlights to restore illumination"
    assert light.missing_fields == []
    assert light.submission_ref is None

    assert garb.category_id == "CAT-SAN-01"
    assert garb.department_name == "Sanitation Department"
    assert garb.taluka_name == ""
    assert garb.locality == "Laxmi Nagar square"
    assert garb.desired_outcome == ""
    assert garb.submission_ref is None


def test_resolver_same_category_diff_location_and_same_location_diff_issue() -> None:
    cat = _sample_catalog()
    d_garb_dharampeth = GrievanceDraftProgressState(
        draft_id="drf_gd",
        version=1,
        label="Garbage - Dharampeth",
        category_id="CAT-SAN-01",
        category_name="Solid Waste Management",
        subcategory="Garbage not collected",
        department_name="Sanitation Department",
        taluka_name="Nagpur Urban",
        locality="Dharampeth",
        location_confirmed=True,
        location_source="current_turn_text",
        lifecycle_stage="gathering_info",
    )
    # 1. Same category, DIFFERENT location -> MUST create_new (do NOT merge!)
    r_diff_loc = resolve_draft_target(
        action="create_new",
        drafts={"drf_gd": d_garb_dharampeth},
        patch=DraftFieldPatch(
            action="create_new",
            label="Garbage - Laxmi Nagar",
            category_id="CAT-SAN-01",
            taluka_name="Nagpur Urban",
            locality="Laxmi Nagar",
        ),
        catalog_snapshot=cat,
        current_turn_text="Also garbage near Laxmi Nagar.",
        current_active_id="drf_gd",
    )
    assert r_diff_loc.outcome == "create_new"

    # 2. Same location, DIFFERENT issue -> MUST create_new (do NOT merge!)
    r_diff_issue = resolve_draft_target(
        action="create_new",
        drafts={"drf_gd": d_garb_dharampeth},
        patch=DraftFieldPatch(
            action="create_new",
            label="Streetlight - Dharampeth",
            category_id="CAT-ELEC-01",
            taluka_name="Nagpur Urban",
            locality="Dharampeth",
        ),
        catalog_snapshot=cat,
        current_turn_text="Also streetlight not working in Dharampeth.",
        current_active_id="drf_gd",
    )
    assert r_diff_issue.outcome == "create_new"

    # 3. Corrupted draft (label="Garbage Collection Issue - Laxmi Nagar", corrupted category=ELEC)
    #    should match new C006 patch with identical label instead of spawning a 3rd draft!
    d_corrupt = GrievanceDraftProgressState(
        draft_id="drf_corrupt",
        version=2,
        label="Garbage Collection Issue - Laxmi Nagar",
        category_id="CAT-ELEC-01",
        category_name="Street Lighting and Electricity",
        subcategory="Streetlight not working",
        department_name="Electricity Distribution Department",
        lifecycle_stage="suspended",
    )
    r_corrupt = resolve_draft_target(
        action="create_new",
        drafts={"drf_corrupt": d_corrupt},
        patch=DraftFieldPatch(
            action="create_new",
            label="Garbage Collection Issue - Laxmi Nagar",
            category_id="CAT-SAN-01",
        ),
        catalog_snapshot=cat,
        current_turn_text="Start the separate garbage grievance.",
        current_active_id="drf_corrupt",
    )
    assert r_corrupt.outcome == "matched_existing"
    assert r_corrupt.target_draft_id == "drf_corrupt"


def test_resolver_stale_version_incompatible_and_ambiguous_safety() -> None:
    cat = _sample_catalog()
    d_a = GrievanceDraftProgressState(
        draft_id="drf_a",
        version=3,
        label="Garbage - Dharampeth",
        category_id="CAT-SAN-01",
        category_name="Solid Waste Management",
        department_name="Sanitation Department",
        taluka_name="Nagpur Urban",
        locality="Dharampeth",
        location_confirmed=True,
        location_source="current_turn_text",
        lifecycle_stage="gathering_info",
    )
    # Stale expected_version rejected!
    r_stale = resolve_draft_target(
        action="update_existing",
        drafts={"drf_a": d_a},
        patch=DraftFieldPatch(
            action="update_existing",
            target_draft_id="drf_a",
            expected_version=2,
            category_id="CAT-SAN-01",
            desired_outcome="Clear garbage daily.",
        ),
        catalog_snapshot=cat,
        current_turn_text="Clear garbage daily.",
        current_active_id="drf_a",
    )
    assert r_stale.outcome == "reject_stale"

    # Incompatible category without explicit user correction rejected!
    r_incompat = resolve_draft_target(
        action="update_existing",
        drafts={"drf_a": d_a},
        patch=DraftFieldPatch(
            action="update_existing",
            target_draft_id="drf_a",
            expected_version=3,
            category_id="CAT-WATER-01",
            desired_outcome="Restore water pressure.",
        ),
        catalog_snapshot=cat,
        current_turn_text="Restore water pressure.",
        current_active_id="drf_a",
    )
    assert r_incompat.outcome == "reject_incompatible"

    # Explicit user correction IS allowed!
    r_corr = resolve_draft_target(
        action="update_existing",
        drafts={"drf_a": d_a},
        patch=DraftFieldPatch(
            action="update_existing",
            target_draft_id="drf_a",
            expected_version=3,
            category_id="CAT-WATER-01",
        ),
        catalog_snapshot=cat,
        current_turn_text="Actually, wrong category — change the category to Water Supply.",
        current_active_id="drf_a",
    )
    assert r_corr.outcome == "matched_existing"
    assert r_corr.target_draft_id == "drf_a"

    # Ambiguous two matching drafts -> refuses to guess!
    d_b = d_a.model_copy(update={"draft_id": "drf_b", "version": 1})
    r_ambig = resolve_draft_target(
        action="update_existing",
        drafts={"drf_a": d_a, "drf_b": d_b},
        patch=DraftFieldPatch(
            action="update_existing",
            category_id="CAT-SAN-01",
            taluka_name="Nagpur Urban",
            locality="Dharampeth",
            desired_outcome="Send truck twice daily.",
        ),
        catalog_snapshot=cat,
        current_turn_text="Send truck twice daily.",
    )
    assert r_ambig.outcome == "ambiguous"
    assert set(r_ambig.candidate_ids) == {"drf_a", "drf_b"}


def test_legacy_flat_new_draft_reuses_existing_open_draft_no_third_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When model omits draft_patches on a repeated 'start separate garbage grievance' turn,
    legacy flat new_draft MUST reuse the open garbage draft instead of spawning a 3rd ID."""
    asyncio.run(_run_legacy_flat_reuse(monkeypatch))


async def _run_legacy_flat_reuse(monkeypatch: pytest.MonkeyPatch) -> None:
    t1 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Started streetlight draft.",
        draft_stage="gathering_info",
        new_draft_label="Streetlight Issue - Dharampeth",
        grievance_draft=PrefilledGrievanceDraft(
            title="Streetlights not working",
            description="Streetlights off near Dharampeth.",
            category_id="CAT-ELEC-01",
            category_name="Street Lighting and Electricity",
            department_name="Electricity Distribution Department",
            locality="Dharampeth",
            incident_duration="days_1_7",
        ),
    )
    t2 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Started garbage draft.",
        draft_stage="gathering_info",
        task_transition="new_draft",
        new_draft_label="Garbage Collection Issue - Laxmi Nagar",
        grievance_draft=PrefilledGrievanceDraft(
            title="Garbage not collected",
            description="Garbage piled near Laxmi Nagar square.",
            category_id="CAT-SAN-01",
            category_name="Solid Waste Management",
            department_name="Sanitation Department",
            locality="Laxmi Nagar square",
            incident_duration="days_1_7",
        ),
    )
    t3_repeat = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Continuing garbage draft.",
        draft_stage="gathering_info",
        task_transition="new_draft",
        new_draft_label="Garbage Collection Issue - Laxmi Nagar",
    )
    runner, _provider, sessions, repo = _make_runner([t1, t2, t3_repeat], monkeypatch=monkeypatch)
    created = sessions.create_session(
        CreateSupportSessionRequest(preferred_language="en"), citizen=None
    )
    r1, _ = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(content="Streetlights off near Dharampeth."),
    )
    r2, _ = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(content="Also start garbage near Laxmi Nagar square."),
    )
    r3, s3 = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(content="Start the separate garbage grievance."),
    )
    assert r1.active_draft_id != r2.active_draft_id
    assert r3.active_draft_id == r2.active_draft_id
    assert len(s3.conversation_state.drafts) == 2


def test_patch_targeting_inactive_draft_never_pollutes_active_draft(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When draft_patches updates an inactive draft while flat grievance_draft holds that
    inactive draft's fields, the untouched active draft must remain 100% unchanged."""
    asyncio.run(_run_patch_inactive_only(monkeypatch))


async def _run_patch_inactive_only(monkeypatch: pytest.MonkeyPatch) -> None:
    t1 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Started streetlight draft.",
        draft_stage="gathering_info",
        new_draft_label="Streetlight Issue - Dharampeth",
        grievance_draft=PrefilledGrievanceDraft(
            title="Streetlights off",
            description="Streetlights off near Dharampeth library.",
            category_id="CAT-ELEC-01",
            category_name="Street Lighting and Electricity",
            department_name="Electricity Distribution Department",
            taluka_name="Nagpur Urban",
            locality="Near Dharampeth library",
            incident_duration="days_1_7",
        ),
    )
    runner, provider, sessions, repo = _make_runner([t1], monkeypatch=monkeypatch)
    created = sessions.create_session(
        CreateSupportSessionRequest(preferred_language="en"), citizen=None
    )
    r1, _ = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content="Streetlights off near Dharampeth library, Nagpur Urban for 3 nights."
        ),
    )
    d_light = r1.active_draft_id
    assert d_light is not None

    t2 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=True,
        reply="Started garbage draft.",
        draft_stage="gathering_info",
        task_transition="new_draft",
        draft_patches=[
            DraftFieldPatch(
                action="create_new",
                label="Garbage - Laxmi Nagar",
                category_id="CAT-SAN-01",
                locality="Laxmi Nagar square",
                location_evidence_text="Laxmi Nagar square",
                incident_duration="days_1_7",
            )
        ],
    )
    provider._responses.append(t2)
    r2, _ = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content="Also start garbage near Laxmi Nagar square for 5 days."
        ),
    )
    d_garb = r2.active_draft_id
    assert d_garb is not None and d_garb != d_light

    # Turn 3: patch updates INACTIVE streetlight draft, while flat grievance_draft holds
    # streetlight data (and active draft is still d_garb!).
    t3 = SupportLLMResponse(
        intent="support.submission_guidance",
        clarification_needed=False,
        reply="Updated your Dharampeth streetlight draft.",
        draft_stage="ready_to_prefill",
        client_action="prefill_grievance_form",
        draft_patches=[
            DraftFieldPatch(
                action="update_existing",
                target_draft_id=d_light,
                expected_version=r1.draft_version,
                category_id="CAT-ELEC-01",
                desired_outcome="Replace the faulty LED fixtures.",
            )
        ],
        grievance_draft=PrefilledGrievanceDraft(
            title="Streetlights off near Dharampeth",
            description="Replace faulty LED fixtures near Dharampeth library.",
            category_id="CAT-ELEC-01",
            category_name="Street Lighting and Electricity",
            department_name="Electricity Distribution Department",
            taluka_name="Nagpur Urban",
            locality="Near Dharampeth library",
            desired_outcome="Replace the faulty LED fixtures.",
            ready_to_prefill=True,
        ),
    )
    provider._responses.append(t3)
    r3, s3 = await _exec_turn(
        runner,
        repo,
        created.session_id,
        SendSupportMessageRequest(
            content="Go back to the streetlight draft and replace the faulty LED fixtures."
        ),
    )
    assert len(s3.conversation_state.drafts) == 2
    assert r3.grievance_draft is None
    assert r3.client_action == "none"

    light = s3.conversation_state.drafts[d_light]
    garb = s3.conversation_state.drafts[d_garb]
    assert light.category_id == "CAT-ELEC-01"
    assert light.desired_outcome == "Replace the faulty LED fixtures."
    assert light.taluka_name == "Nagpur Urban"
    assert garb.category_id == "CAT-SAN-01"
    assert garb.department_name == "Sanitation Department"
    assert garb.taluka_name == ""
    assert garb.locality == "Laxmi Nagar square"
    assert garb.desired_outcome == ""
    assert garb.version == 1
