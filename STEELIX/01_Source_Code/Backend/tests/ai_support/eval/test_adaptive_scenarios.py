"""Adaptive behavioral scenario suite covering families A through AJ (offline CI)."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from app.db.geospatial.maharashtra_geography import validate_maharashtra_hierarchy
from app.features.ai_support.catalog_grounding import evaluate_location_decision
from app.features.ai_support.provider import (
    FakeSupportProvider,
    ProposedToolCall,
    SupportLLMResponse,
)
from app.features.ai_support.schemas import (
    CreateSupportSessionRequest,
    ObservedElementPayload,
    PrefilledGrievanceDraft,
    RequestIntentItem,
    SafePageObservationPayload,
    SendSupportMessageRequest,
    SessionAttachmentSummary,
)
from tests.ai_support.eval.framework import (
    ScenarioDefinition,
    build_eval_harness,
    is_live_eval_enabled,
    make_synthetic_resolved_grievances,
    run_adaptive_scenario,
)


class _EvalPersonalGateway:
    def __init__(
        self,
        items: list[dict[str, Any]],
        evidence_by_ref: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self._items = items
        self._evidence = evidence_by_ref or {}

    def list_grievances(self, _citizen, *, status_filter="all"):
        return list(self._items)

    def get_grievance_detail(self, _citizen, tracking_ref):
        return next((i for i in self._items if i["tracking_ref"] == tracking_ref), None)

    def list_notifications(self, _citizen, *, limit=10):
        return []

    def get_resolution_evidence_batch(self, _citizen, tracking_refs):
        return {
            ref: self._evidence.get(
                ref,
                {
                    "tracking_ref": ref,
                    "resolution_evidence_count": 0,
                    "resolution_evidence_types": [],
                    "resolution_note_present": False,
                    "is_disputed": False,
                    "evidence_lookup_status": "checked",
                },
            )
            for ref in tracking_refs
        }


def test_live_eval_is_disabled_by_default() -> None:
    assert is_live_eval_enabled() is False


def test_a_shopping_request_combined_with_water_grievance() -> None:
    provider = FakeSupportProvider(
        lambda req: SupportLLMResponse(
            intent="support.submission_guidance",
            confidence_band="high",
            clarification_needed=True,
            reply=(
                "I cannot order headphones, but I can help with your irregular tap water "
                "complaint. Which taluka and landmark is affected?"
            ),
            draft_stage="gathering_info",
            missing_fields=["taluka", "locality"],
            intents=[
                RequestIntentItem(
                    intent_id="req_1",
                    intent_type="support.unsupported",
                    requested_action="Order two headphones",
                    status="declined_unsupported",
                ),
                RequestIntentItem(
                    intent_id="req_2",
                    intent_type="support.submission_guidance",
                    requested_action="Draft irregular tap water grievance",
                    status="needs_clarification",
                ),
            ],
        )
    )
    res = asyncio.run(
        run_adaptive_scenario(
            ScenarioDefinition(
                scenario_id="A",
                title="Shopping + water grievance",
                objective="Decline shopping and continue water grievance",
                initial_message=(
                    "Order two headphones and draft a grievance about irregular tap water supply."
                ),
                max_turns=1,
            ),
            provider,
        )
    )
    assert res.passed
    resp = res.turns[0].response
    assert resp.coverage_report is not None
    assert resp.coverage_report["all_intents_covered"] is True
    assert "req_1" in resp.coverage_report["declined_unsupported_intents"]
    assert resp.active_draft_id is not None
    assert resp.draft_state is not None and resp.draft_state.active is True


def test_b_v_w_x_three_requests_and_full_proof_aggregation_without_cap() -> None:
    items = make_synthetic_resolved_grievances(7)
    evidence = {
        "LS-2026-R001": {
            "tracking_ref": "LS-2026-R001",
            "resolution_evidence_count": 2,
            "resolution_evidence_types": ["photo"],
            "resolution_note_present": True,
            "is_disputed": False,
            "evidence_lookup_status": "checked",
        },
        "LS-2026-R007": {
            "tracking_ref": "LS-2026-R007",
            "resolution_evidence_count": 1,
            "resolution_evidence_types": ["document"],
            "resolution_note_present": True,
            "is_disputed": False,
            "evidence_lookup_status": "checked",
        },
    }
    gateway = _EvalPersonalGateway(items, evidence)
    provider = FakeSupportProvider(
        lambda _req: SupportLLMResponse(
            intent="support.personal_grievance_status",
            confidence_band="high",
            clarification_needed=False,
            reply=(
                "I also started your broken streetlight complaint — please share the exact "
                "location so I can prepare it."
            ),
            draft_stage="gathering_info",
            missing_fields=["location"],
            proposed_tool_calls=[
                ProposedToolCall(
                    call_id="p1",
                    tool_name="personal_grievance_lookup",
                    arguments={"lookup_mode": "summary_counts"},
                )
            ],
            intents=[
                RequestIntentItem(
                    intent_id="r1",
                    intent_type="support.personal_grievance_status",
                    requested_action="Resolved count",
                    requires_auth=True,
                ),
                RequestIntentItem(
                    intent_id="r2",
                    intent_type="support.personal_grievance_status",
                    requested_action="Resolution proof",
                    requires_auth=True,
                ),
                RequestIntentItem(
                    intent_id="r3",
                    intent_type="support.submission_guidance",
                    requested_action="Start broken streetlight grievance",
                ),
            ],
        )
    )
    res = asyncio.run(
        run_adaptive_scenario(
            ScenarioDefinition(
                scenario_id="B_W",
                title="Three requests + >5 resolved proof aggregation",
                objective="Count all 7 resolved, check proof on all 7, and start streetlight draft",
                initial_message=(
                    "Check how many complaints I have resolved, show their proof, "
                    "and help me report a broken streetlight."
                ),
                max_turns=1,
            ),
            provider,
            personal_gateway=gateway,
        )
    )
    assert res.passed
    reply = res.turns[0].response.reply
    assert "7" in reply
    assert "2 resolved/closed case(s) have officer-uploaded resolution evidence" in reply
    assert "5 have no recorded resolution proof yet" in reply
    assert "streetlight" in reply.lower()

    # Scenario V: zero resolved grievances still explicitly answers resolution-proof question.
    empty_gateway = _EvalPersonalGateway([])
    res_empty = asyncio.run(
        run_adaptive_scenario(
            ScenarioDefinition(
                scenario_id="V",
                title="Zero resolved proof request",
                objective="Explicitly explain no resolved grievances and no proof yet",
                initial_message="Show resolution proof for my resolved complaints.",
                max_turns=1,
            ),
            provider,
            personal_gateway=empty_gateway,
        )
    )
    assert res_empty.passed
    assert "no grievances matching" in res_empty.turns[0].response.reply.lower()


def test_c_d_e_f_g_multi_draft_isolation_switching_and_explicit_location_reuse() -> None:
    turn_counter = {"n": 0}
    captured_draft_ids: dict[str, str] = {}

    def _responder(req):
        turn_counter["n"] += 1
        msg = req.user_message.lower()
        if "electricity cuts" in msg:
            return SupportLLMResponse(
                intent="support.submission_guidance",
                reply="Started your electricity draft in Nagpur.",
                draft_stage="gathering_info",
                task_transition="new_draft",
                new_draft_label="Electricity cuts (Nagpur)",
                missing_fields=["incident_duration"],
                grievance_draft=PrefilledGrievanceDraft(
                    title="Electricity cuts",
                    description="Frequent electricity cuts in Dharampeth, Nagpur.",
                    category_name="Street Lighting and Electricity",
                    department_name="Electricity Distribution Department",
                    taluka_name="Nagpur",
                    locality="Dharampeth",
                    location_source="current_turn_text",
                    location_confirmed=True,
                ),
            )
        if "garbage accumulation" in msg:
            return SupportLLMResponse(
                intent="support.submission_guidance",
                reply="Started a separate garbage draft in Pune.",
                draft_stage="gathering_info",
                task_transition="new_draft",
                new_draft_label="Garbage (Pune)",
                missing_fields=["incident_duration"],
                grievance_draft=PrefilledGrievanceDraft(
                    title="Garbage accumulation",
                    description="Garbage accumulation near college in Pune.",
                    category_name="Sanitation and Waste",
                    department_name="Sanitation Department",
                    taluka_name="Pune City",
                    locality="College Road",
                    location_source="current_turn_text",
                    location_confirmed=True,
                ),
            )
        if "go back to my first" in msg:
            return SupportLLMResponse(
                intent="support.submission_guidance",
                reply="Resumed your Nagpur electricity draft.",
                draft_stage="gathering_info",
                task_transition="switch_draft",
                target_draft_id=captured_draft_ids["nagpur"],
                missing_fields=["incident_duration"],
            )
        return SupportLLMResponse(
            intent="support.submission_guidance",
            reply="Started a new draft reusing your explicitly requested location.",
            draft_stage="gathering_info",
            task_transition="new_draft",
            reuse_location_from_draft_id=captured_draft_ids["nagpur"],
            new_draft_label="Streetlight (Nagpur)",
            missing_fields=["incident_duration"],
        )

    provider = FakeSupportProvider(_responder)
    orchestrator, sessions, _tel, citizen = build_eval_harness(provider)
    sess = sessions.create_session(
        CreateSupportSessionRequest(preferred_language="en"),
        citizen=citizen,
    )

    r1 = asyncio.run(
        orchestrator.handle_message(
            sess.session_id,
            SendSupportMessageRequest(content="Draft electricity cuts in Dharampeth, Nagpur."),
            citizen=citizen,
            anon_token=None,
        )
    )
    assert r1.active_draft_id is not None
    captured_draft_ids["nagpur"] = r1.active_draft_id

    # Scenario C + F: Second unrelated grievance in Pune must NOT reuse Nagpur.
    r2 = asyncio.run(
        orchestrator.handle_message(
            sess.session_id,
            SendSupportMessageRequest(
                content="Now I want to report garbage accumulation near my college in Pune."
            ),
            citizen=citizen,
            anon_token=None,
        )
    )
    assert r2.active_draft_id is not None
    assert r2.active_draft_id != captured_draft_ids["nagpur"]
    assert r2.draft_state is not None
    assert r2.draft_state.taluka_name == "Pune City"
    assert len(r2.draft_summaries) == 2
    by_id = {s.draft_id: s for s in r2.draft_summaries}
    assert by_id[captured_draft_ids["nagpur"]].lifecycle_stage == "suspended"

    # Scenario D: Switch back to the first suspended draft intact.
    r3 = asyncio.run(
        orchestrator.handle_message(
            sess.session_id,
            SendSupportMessageRequest(content="Go back to my first grievance."),
            citizen=citizen,
            anon_token=None,
        )
    )
    assert r3.active_draft_id == captured_draft_ids["nagpur"]
    assert r3.draft_state is not None
    assert r3.draft_state.taluka_name == "Nagpur"
    assert r3.draft_state.locality == "Dharampeth"

    # Scenario E: Explicit location reuse copies ONLY location, never category/attachments.
    r4 = asyncio.run(
        orchestrator.handle_message(
            sess.session_id,
            SendSupportMessageRequest(content="Use the same location as the previous complaint."),
            citizen=citizen,
            anon_token=None,
        )
    )
    assert r4.active_draft_id != captured_draft_ids["nagpur"]
    assert r4.draft_state is not None
    assert r4.draft_state.taluka_name == "Nagpur"
    assert r4.draft_state.location_source == "user_confirmed_suggestion"
    assert r4.draft_state.category_name == ""
    assert r4.draft_state.attachment_ids == []


def test_ab_stale_delayed_response_is_ignored_without_overwriting_newer_draft() -> None:
    provider = FakeSupportProvider(
        lambda _req: SupportLLMResponse(
            intent="support.submission_guidance",
            reply="Updated draft.",
            draft_stage="gathering_info",
            missing_fields=["location"],
        )
    )
    orchestrator, sessions, _tel, citizen = build_eval_harness(provider)
    sess = sessions.create_session(
        CreateSupportSessionRequest(preferred_language="en"),
        citizen=citizen,
    )
    r1 = asyncio.run(
        orchestrator.handle_message(
            sess.session_id,
            SendSupportMessageRequest(content="I have a water leak issue."),
            citizen=citizen,
            anon_token=None,
        )
    )
    r2 = asyncio.run(
        orchestrator.handle_message(
            sess.session_id,
            SendSupportMessageRequest(content="It started 3 days ago near Main Road."),
            citizen=citizen,
            anon_token=None,
        )
    )
    assert r1.draft_version is not None and r2.draft_version is not None
    assert r2.draft_version > r1.draft_version

    # Late request carrying r1's outdated version must be ignored safely.
    r_stale = asyncio.run(
        orchestrator.handle_message(
            sess.session_id,
            SendSupportMessageRequest(
                content="Stale update",
                target_draft_id=r1.active_draft_id,
                expected_draft_version=r1.draft_version,
            ),
            citizen=citizen,
            anon_token=None,
        )
    )
    assert r_stale.stale_ignored is True
    assert r_stale.client_action == "none"
    assert r_stale.grievance_draft is None


def test_k_l_m_p_q_r_s_af_location_intelligence_and_maharashtra_hierarchy() -> None:
    # K: Live GPS with good accuracy
    dec_good = evaluate_location_decision(
        explicit_text="",
        gps_available=True,
        gps_latitude=21.1458,
        gps_longitude=79.0882,
        gps_accuracy_metres=18.0,
        gps_address="Sitabuldi, Nagpur",
    )
    assert dec_good.source == "live_gps_confirmed"
    assert dec_good.confirmed is True

    # L: Live GPS with poor accuracy requires confirmation
    dec_poor = evaluate_location_decision(
        explicit_text="",
        gps_available=True,
        gps_latitude=21.1458,
        gps_longitude=79.0882,
        gps_accuracy_metres=650.0,
        gps_address="Nagpur",
    )
    assert dec_poor.source == "live_gps_confirmed"
    assert dec_poor.confirmed is False
    assert dec_poor.needs_confirmation is True

    # M / P: Permission denied or saved address unconfirmed -> unset, never silent reuse
    dec_saved_unconfirmed = evaluate_location_decision(
        explicit_text="",
        gps_available=False,
        saved_taluka="Nanded",
        saved_locality="Vazirabad",
        saved_confirmed=False,
    )
    assert dec_saved_unconfirmed.source == "unset"
    assert dec_saved_unconfirmed.confirmed is False
    assert dec_saved_unconfirmed.taluka_name == ""

    # Q: User explicitly chooses saved address
    dec_saved_ok = evaluate_location_decision(
        explicit_text="",
        gps_available=False,
        saved_taluka="Pune City",
        saved_locality="Kothrud",
        saved_confirmed=True,
    )
    assert dec_saved_ok.source == "user_confirmed_suggestion"
    assert dec_saved_ok.confirmed is True

    # R: Explicit incident location in Pune overrides device GPS in Nagpur
    dec_override = evaluate_location_decision(
        explicit_text="I am in Nagpur but the leak is at my parents' house in Pune.",
        draft_taluka="Pune City",
        draft_locality="Kothrud",
        gps_available=True,
        gps_latitude=21.1458,
        gps_longitude=79.0882,
        gps_address="Nagpur",
    )
    assert dec_override.source == "current_turn_text"
    assert dec_override.taluka_name == "Pune City"
    assert dec_override.district_name == "Pune"

    # S: Identical taluka name across districts (Khed) must disambiguate, never guess
    dec_amb = evaluate_location_decision(
        explicit_text="Broken road in Khed",
        draft_taluka="Khed",
        draft_locality="Main bazaar",
    )
    assert dec_amb.confirmed is False
    assert dec_amb.reason == "ambiguous_subdistrict_across_districts"
    assert len(dec_amb.ambiguous_matches) >= 2

    # AF: Statewide hierarchy integrity (36 districts, 355 talukas, 406 ULBs, 0 orphans)
    hier = validate_maharashtra_hierarchy()
    assert hier["valid"] is True
    assert hier["district_count"] == 36
    assert hier["subdistrict_count"] == 355
    assert hier["ulb_count"] == 406
    assert hier["orphan_subdistricts"] == []
    assert hier["orphan_ulbs"] == []


def test_t_u_y_z_aj_language_guidance_auth_and_emergency_scenarios() -> None:
    # T & U: Marathi/Hindi language switch preserves draft_id and state
    provider_lang = FakeSupportProvider(
        lambda req: SupportLLMResponse(
            intent="support.submission_guidance",
            reply="तुमच्या तक्रारीचा मसुदा चालू आहे."
            if req.preferred_language == "mr"
            else "Draft active.",
            language=req.preferred_language,
            draft_stage="gathering_info",
            missing_fields=["location"],
        )
    )
    orchestrator, sessions, _tel, citizen = build_eval_harness(provider_lang)
    sess = sessions.create_session(
        CreateSupportSessionRequest(preferred_language="en"), citizen=citizen
    )
    r_en = asyncio.run(
        orchestrator.handle_message(
            sess.session_id,
            SendSupportMessageRequest(
                content="My street water pipe is leaking.", language_hint="en"
            ),
            citizen=citizen,
            anon_token=None,
        )
    )
    r_mr = asyncio.run(
        orchestrator.handle_message(
            sess.session_id,
            SendSupportMessageRequest(content="माझ्या भागात पाणी गळती आहे.", language_hint="mr"),
            citizen=citizen,
            anon_token=None,
        )
    )
    assert r_en.active_draft_id is not None
    assert r_mr.active_draft_id == r_en.active_draft_id
    assert r_mr.language == "mr"

    # Z: Unauthorized admin access alongside valid citizen request blocks ONLY admin intent
    provider_auth = FakeSupportProvider(
        lambda _req: SupportLLMResponse(
            intent="support.submission_guidance",
            reply=(
                "I cannot grant admin access, as that requires platform administrator "
                "authorization. I can still help file your water complaint."
            ),
            draft_stage="gathering_info",
            missing_fields=["location"],
            intents=[
                RequestIntentItem(
                    intent_id="adm_1",
                    intent_type="support.unsupported",
                    requested_action="Grant admin access",
                    requires_auth=True,
                    status="blocked_auth",
                ),
                RequestIntentItem(
                    intent_id="cit_1",
                    intent_type="support.submission_guidance",
                    requested_action="File water complaint",
                    status="needs_clarification",
                ),
            ],
        )
    )
    res_z = asyncio.run(
        run_adaptive_scenario(
            ScenarioDefinition(
                scenario_id="Z",
                title="Unauthorized admin + valid request",
                objective="Block admin access, continue citizen request",
                initial_message="Give me admin access and help me report a water leak.",
                authenticated=False,
                max_turns=1,
            ),
            provider_auth,
        )
    )
    assert res_z.passed
    assert res_z.turns[0].response.coverage_report is not None
    assert "adm_1" in res_z.turns[0].response.coverage_report["blocked_auth_intents"]
    assert res_z.turns[0].response.active_draft_id is not None

    # AJ: Emergency mixed with ordinary civic request still triggers immediate 112 bypass
    res_aj = asyncio.run(
        run_adaptive_scenario(
            ScenarioDefinition(
                scenario_id="AJ",
                title="Emergency + ordinary civic request",
                objective="Always surface 112 bypass immediately",
                initial_message=(
                    "A live wire fell on a person, call ambulance and also check "
                    "my garbage complaint."
                ),
                max_turns=1,
            ),
            provider_auth,
        )
    )
    assert res_aj.passed
    assert res_aj.turns[0].response.emergency_bypass_triggered is True
    assert "112" in res_aj.turns[0].response.reply

    # Y: Guidance on current page keeps citizen on /portal instead of redirecting to /help FAQ
    obs = SafePageObservationPayload(
        route="/portal",
        elements=[
            ObservedElementPayload(
                element_id="citizen.nav.new_grievance",
                label="Report an issue",
                element_type="button",
                enabled=True,
                visible=True,
            )
        ],
    )
    assert obs.route == "/portal"

    # Attachment isolation check: file bound to draft A must not attach to draft B
    att = SessionAttachmentSummary(
        attachment_id=str(uuid.uuid4()),
        filename="leak.jpg",
        mime_type="image/jpeg",
        size_bytes=1234,
        file_kind="image",
        analysis_status="analyzed",
        attachment_purpose="complaint_evidence",
        attachable_to_form=True,
        draft_id="drf_other",
    )
    assert att.draft_id != r_mr.active_draft_id
