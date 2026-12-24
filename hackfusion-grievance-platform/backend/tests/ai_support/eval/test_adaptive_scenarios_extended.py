"""Extended adaptive behavioral coverage for scenario families H–AI (offline CI)."""

from __future__ import annotations

import asyncio

from app.features.ai_support.catalog_grounding import evaluate_location_decision
from app.features.ai_support.errors import SupportErrorCode, SupportRuntimeError
from app.features.ai_support.provider import FakeSupportProvider, SupportLLMResponse
from app.features.ai_support.schemas import (
    CreateSupportSessionRequest,
    PrefilledGrievanceDraft,
    SendSupportMessageRequest,
)
from tests.ai_support.eval.framework import (
    ScenarioDefinition,
    build_eval_harness,
    run_adaptive_scenario,
)


def test_h_i_j_correction_multi_dept_and_independent_complaints() -> None:
    def _responder(req):
        msg = req.user_message.lower()
        if "i meant electricity" in msg:
            return SupportLLMResponse(
                intent="support.submission_guidance",
                reply="Updated the active draft to Electricity Distribution.",
                draft_stage="gathering_info",
                task_transition="correct_active",
                grievance_draft=PrefilledGrievanceDraft(
                    title="Electricity outage",
                    description="Frequent power cuts on Main Road.",
                    category_name="Street Lighting and Electricity",
                    department_name="Electricity Distribution Department",
                    taluka_name="Nagpur",
                    locality="Main Road",
                    location_source="current_turn_text",
                    location_confirmed=True,
                ),
            )
        if "burst pipeline" in msg and "damaged the road" in msg:
            return SupportLLMResponse(
                intent="support.submission_guidance",
                reply=(
                    "Logged one multi-department incident covering Water Supply "
                    "and Public Works."
                ),
                draft_stage="gathering_info",
                task_transition="new_draft",
                new_draft_label="Burst pipe & road damage",
            )
        return SupportLLMResponse(
            intent="support.submission_guidance",
            reply="Created a water complaint draft and noted your separate garbage complaint.",
            draft_stage="gathering_info",
            task_transition="new_draft",
            new_draft_label="Water shortage",
        )

    provider = FakeSupportProvider(_responder)
    orchestrator, sessions, _tel, citizen = build_eval_harness(provider)
    sess = sessions.create_session(
        CreateSupportSessionRequest(preferred_language="en"), citizen=citizen
    )

    r_init = asyncio.run(
        orchestrator.handle_message(
            sess.session_id,
            SendSupportMessageRequest(content="Water shortage and garbage piling up on Main Road."),
            citizen=citizen,
            anon_token=None,
        )
    )
    r_corr = asyncio.run(
        orchestrator.handle_message(
            sess.session_id,
            SendSupportMessageRequest(content="I meant electricity, not water."),
            citizen=citizen,
            anon_token=None,
        )
    )
    # H: Correction revises active draft in place rather than creating an orphan duplicate.
    assert r_corr.active_draft_id == r_init.active_draft_id

    # I: Burst pipeline damaging road creates a single unified draft.
    r_multi = asyncio.run(
        orchestrator.handle_message(
            sess.session_id,
            SendSupportMessageRequest(
                content="A burst pipeline near the school has damaged the road badly."
            ),
            citizen=citizen,
            anon_token=None,
        )
    )
    assert r_multi.active_draft_id != r_init.active_draft_id
    assert len(r_multi.draft_summaries) == 2


def test_n_o_offline_coords_and_missing_location_never_invents_address() -> None:
    # N: Timeout / no coords -> unset
    dec_timeout = evaluate_location_decision(
        explicit_text="",
        gps_available=False,
        gps_address="",
    )
    assert dec_timeout.confirmed is False
    assert dec_timeout.locality == ""

    # O: Offline coords without reverse-geocoded address -> preserved, needs confirmation
    dec_offline = evaluate_location_decision(
        explicit_text="",
        gps_available=True,
        gps_latitude=19.9975,
        gps_longitude=73.7898,
        gps_accuracy_metres=20.0,
        gps_address="",
    )
    assert dec_offline.source == "live_gps_confirmed"
    assert dec_offline.latitude == 19.9975
    assert dec_offline.longitude == 73.7898
    assert dec_offline.locality == ""
    assert dec_offline.needs_confirmation is True


def test_ac_ad_ae_ag_ah_ai_recovery_complete_draft_and_human_dept() -> None:
    # AC: Session refresh preserves active draft and summaries
    provider_ok = FakeSupportProvider(
        lambda _req: SupportLLMResponse(
            intent="support.submission_guidance",
            reply="Please share the exact landmark.",
            draft_stage="gathering_info",
            missing_fields=["locality"],
        )
    )
    orchestrator, sessions, _tel, citizen = build_eval_harness(provider_ok)
    sess = sessions.create_session(
        CreateSupportSessionRequest(preferred_language="en"), citizen=citizen
    )
    r1 = asyncio.run(
        orchestrator.handle_message(
            sess.session_id,
            SendSupportMessageRequest(content="Streetlight out in Nashik."),
            citizen=citizen,
            anon_token=None,
        )
    )
    reloaded = sessions.load_owned_session(sess.session_id, citizen=citizen, anon_token=None)
    assert reloaded.conversation_state.active_draft_id == r1.active_draft_id
    assert r1.active_draft_id in reloaded.conversation_state.drafts

    # AD: Provider failure during drafting returns honest retryable error without fake draft
    provider_fail = FakeSupportProvider(
        raise_error=SupportRuntimeError(SupportErrorCode.PROVIDER_UNAVAILABLE, retryable=True)
    )
    res_fail = asyncio.run(
        run_adaptive_scenario(
            ScenarioDefinition(
                scenario_id="AD",
                title="Provider outage during drafting",
                objective="Return honest error envelope with no fabricated draft",
                initial_message="Report a pothole in Pune.",
                max_turns=1,
            ),
            provider_fail,
        )
    )
    assert res_fail.turns[0].response.error is not None
    assert res_fail.turns[0].response.grievance_draft is None

    # AH: Complete complaint in one turn proceeds immediately to ready_to_prefill
    provider_complete = FakeSupportProvider(
        lambda _req: SupportLLMResponse(
            intent="support.submission_guidance",
            reply="I have prepared your complaint for review.",
            draft_stage="ready_to_prefill",
            client_action="prefill_grievance_form",
            grievance_draft=PrefilledGrievanceDraft(
                title="Non-receipt of entitled ration food grains",
                description=(
                    "Entitled ration food grains have not been provided at the fair price "
                    "shop near Kothrud Bus Stand in Pune City for the past 10 days."
                ),
                category_id="C025",
                category_name="Food and Civil Supplies",
                subcategory="Ration shop service grievance",
                department_name="Food and Civil Supplies Department",
                taluka_name="Pune City",
                locality="Kothrud Bus Stand",
                location_source="current_turn_text",
                location_confirmed=True,
                incident_duration="days_1_7",
                desired_outcome="Resume entitled ration distribution.",
                ready_to_prefill=True,
            ),
        )
    )
    res_ah = asyncio.run(
        run_adaptive_scenario(
            ScenarioDefinition(
                scenario_id="AH_AE",
                title="Complete complaint routed to human-operated dept (C025)",
                objective="Proceed in 1 turn with no redundant Q&A",
                initial_message=(
                    "I have not received ration grains for 10 days at Kothrud Bus Stand, "
                    "Pune City. Please restore distribution."
                ),
                max_turns=3,
            ),
            provider_complete,
        )
    )
    assert res_ah.passed
    assert len(res_ah.turns) == 1
    assert res_ah.turns[0].response.grievance_draft is not None
    assert res_ah.turns[0].response.grievance_draft.category_id == "C025"


def test_ai_adaptive_simulator_responds_to_actual_missing_fields() -> None:
    def _adaptive_provider(req):
        if "kothrud" in req.user_message.lower() or "pune" in req.user_message.lower():
            return SupportLLMResponse(
                intent="support.submission_guidance",
                reply="Prepared your draft for review.",
                draft_stage="ready_to_prefill",
                client_action="prefill_grievance_form",
                grievance_draft=PrefilledGrievanceDraft(
                    title="Blocked storm drain near Kothrud Depot",
                    description="Blocked storm drain overflowing near Kothrud Depot, Pune.",
                    category_name="Drainage and Flooding",
                    department_name="Sanitation Department",
                    taluka_name="Pune City",
                    locality="Kothrud Depot",
                    location_source="current_turn_text",
                    location_confirmed=True,
                    ready_to_prefill=True,
                ),
            )
        return SupportLLMResponse(
            intent="support.submission_guidance",
            clarification_needed=True,
            reply="Which locality and taluka is the blocked drain located in?",
            draft_stage="gathering_info",
            missing_fields=["taluka", "locality"],
        )

    res = asyncio.run(
        run_adaptive_scenario(
            ScenarioDefinition(
                scenario_id="SIM",
                title="Adaptive multi-turn clarification",
                objective="Reveal hidden location only when asked",
                initial_message="There is a blocked storm drain overflowing.",
                hidden_facts={"taluka": "Pune City", "locality": "Near Kothrud Depot"},
                max_turns=4,
            ),
            FakeSupportProvider(_adaptive_provider),
        )
    )
    assert res.passed
    assert len(res.turns) == 2
    assert res.turns[-1].response.grievance_draft is not None
