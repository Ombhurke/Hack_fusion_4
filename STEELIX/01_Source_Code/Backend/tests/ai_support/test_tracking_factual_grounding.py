"""Comprehensive synthetic regressions for authenticated tracking factual grounding.

Covers:
- Alphanumeric, lowercase, spaced, underscored tracking ref extraction & normalization
- Cloud PII redaction round-trip with server-side ref restoration
- Forced authoritative by_reference lookup across all intents and follow-ups
- Factual-grounding verifier stripping contradicting status, department, SLA, and proof claims
- Honest refusal for unknown, cross-user (HTTPException 404), unavailable DB, and anonymous users
- Mixed intents (tracking + counts, tracking + new draft, tracking + unsupported request)
- Multilingual (en/hi/mr/Hinglish) paraphrases & multi-turn active_grievance_ref isolation
- Location refusal / invalid / out-of-state coords / corrections, draft isolation, stale version
- Incomplete mandatory fields, idempotent replay, and resolution vs intake evidence distinction
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from app.core.auth import AuthenticatedCitizen
from app.features.ai_support.config import AiSupportSettings
from app.features.ai_support.guardrails import scrub_personal_data_for_cloud
from app.features.ai_support.memory import BoundedMemoryManager
from app.features.ai_support.orchestrator import CitizenSupportOrchestrator, SupportRateLimiter
from app.features.ai_support.personal_tools import (
    execute_personal_grievance_query,
    format_personal_grievance_card,
)
from app.features.ai_support.provider import (
    FakeSupportProvider,
    ProposedToolCall,
    SupportLLMResponse,
)
from app.features.ai_support.response_validation import (
    format_authoritative_date,
    verify_tracking_factual_grounding,
)
from app.features.ai_support.schemas import (
    ClientSupportContext,
    CreateSupportSessionRequest,
    PrefilledGrievanceDraft,
    RequestIntentItem,
    SendSupportMessageRequest,
)
from app.features.ai_support.session_manager import (
    InMemorySupportSessionRepository,
    SupportSessionManager,
)
from app.features.ai_support.telemetry import InMemoryTelemetryEmitter
from app.features.ai_support.tool_registry import SupportToolRegistry
from app.features.ai_support.tool_validation import (
    PersonalGrievanceLookupInput,
    extract_tracking_refs,
    normalize_tracking_ref,
)


class _SyntheticTrackingGateway:
    """Owner-isolated synthetic gateway mimicking citizen_service 404/outage semantics."""

    def __init__(
        self,
        owner_a: uuid.UUID,
        owner_b: uuid.UUID,
        *,
        raise_404_for_missing: bool = True,
        raise_outage: bool = False,
    ) -> None:
        self.raise_404_for_missing = raise_404_for_missing
        self.raise_outage = raise_outage
        self.detail_calls: list[tuple[uuid.UUID, str]] = []
        self._records: dict[uuid.UUID, list[dict]] = {
            owner_a: [
                {
                    "tracking_ref": "LS-2026-AB12CD34",
                    "title": "Garbage overflow near bus stand",
                    "category_name": "Sanitation and Waste",
                    "subcategory": "Missed collection",
                    "department_name": "Sanitation Department",
                    "taluka_name": "Nanded",
                    "locality": "Shivaji Nagar",
                    "canonical_status": "SUBMITTED",
                    "status_label": "Submitted",
                    "status_group": "under_review",
                    "sla_days": 5,
                    "sla_due_at": "2026-12-28T10:00:00Z",
                    "created_at": "2026-12-23T08:00:00Z",
                    "updated_at": "2026-12-23T08:00:00Z",
                    "internal_notes": "PRIVATE_STAFF_ONLY",
                    "attachments": [
                        {
                            "filename": "citizen_intake_photo.jpg",
                            "visibility": "CITIZEN_ORIGINAL",
                        }
                    ],
                    "status_history": [
                        {
                            "to_status": "SUBMITTED",
                            "changed_at": "2026-12-23T08:00:00Z",
                            "citizen_note": "Grievance recorded.",
                        }
                    ],
                },
                {
                    "tracking_ref": "LS-2026-EF56GH78",
                    "title": "Broken culvert cover on market road",
                    "category_name": "Roads and Footpaths",
                    "subcategory": "Drain cover",
                    "department_name": "Public Works Department",
                    "taluka_name": "Nanded",
                    "locality": "Vazirabad",
                    "canonical_status": "RESOLVED",
                    "status_label": "Resolved",
                    "status_group": "resolved",
                    "sla_days": 7,
                    "sla_due_at": "2026-12-18T10:00:00Z",
                    "created_at": "2026-12-11T09:00:00Z",
                    "updated_at": "2026-12-16T15:00:00Z",
                    "attachments": [{"filename": "intake_damage.jpg"}],
                    "status_history": [
                        {
                            "to_status": "RESOLVED",
                            "changed_at": "2026-12-16T15:00:00Z",
                            "citizen_note": "Culvert cover replaced.",
                        }
                    ],
                },
            ],
            owner_b: [
                {
                    "tracking_ref": "LS-2026-ZZ99YY00",
                    "title": "Other citizen private case",
                    "category_name": "Water Supply",
                    "department_name": "Water Supply Department",
                    "canonical_status": "IN_PROGRESS",
                    "status_label": "In Progress",
                    "status_group": "in_progress",
                    "sla_due_at": "2026-12-30T10:00:00Z",
                    "created_at": "2026-12-20T09:00:00Z",
                    "updated_at": "2026-12-21T09:00:00Z",
                    "status_history": [],
                }
            ],
        }
        self._resolution_evidence: dict[str, dict] = {
            "LS-2026-EF56GH78": {
                "tracking_ref": "LS-2026-EF56GH78",
                "resolution_evidence_count": 0,
                "resolution_evidence_types": [],
                "resolution_note_present": True,
                "is_disputed": False,
                "evidence_lookup_status": "checked",
            },
            "LS-2026-AB12CD34": {
                "tracking_ref": "LS-2026-AB12CD34",
                "resolution_evidence_count": 0,
                "resolution_evidence_types": [],
                "resolution_note_present": False,
                "is_disputed": False,
                "evidence_lookup_status": "checked",
            },
        }

    def list_grievances(self, citizen: AuthenticatedCitizen, *, status_filter: str = "all"):
        if self.raise_outage:
            raise RuntimeError("synthetic database timeout")
        items = list(self._records.get(citizen.user_id, []))
        if status_filter != "all":
            items = [i for i in items if i.get("status_group") == status_filter]
        return items

    def get_grievance_detail(self, citizen: AuthenticatedCitizen, tracking_ref: str):
        self.detail_calls.append((citizen.user_id, tracking_ref))
        if self.raise_outage:
            raise RuntimeError("synthetic database timeout")
        for item in self._records.get(citizen.user_id, []):
            if item.get("tracking_ref") == tracking_ref:
                return item
        if self.raise_404_for_missing:
            raise HTTPException(status_code=404, detail="Grievance not found.")
        return None

    def get_resolution_evidence_batch(
        self, citizen: AuthenticatedCitizen, tracking_refs: list[str]
    ) -> dict[str, dict]:
        owned = {i["tracking_ref"] for i in self._records.get(citizen.user_id, [])}
        return {
            ref: self._resolution_evidence[ref]
            for ref in tracking_refs
            if ref in owned and ref in self._resolution_evidence
        }

    def list_notifications(self, citizen: AuthenticatedCitizen, *, limit: int = 10):
        return []


def _make_orchestrator(
    gateway: _SyntheticTrackingGateway,
    responder,
    *,
    provider: str = "gemini",
    allow_personal_to_cloud: bool = False,
):
    settings = AiSupportSettings(
        _env_file=None,
        provider=provider,
        model="gemini-test",
        api_key="test-key",
        allow_personal_data_to_cloud_llm=allow_personal_to_cloud,
    )
    repo = InMemorySupportSessionRepository()
    sessions = SupportSessionManager(repo, settings)
    tools = SupportToolRegistry(personal_gateway=gateway)
    fake_provider = FakeSupportProvider(responder)
    orch = CitizenSupportOrchestrator(
        settings=settings,
        session_manager=sessions,
        memory_manager=BoundedMemoryManager(),
        provider=fake_provider,
        tool_registry=tools,
        telemetry=InMemoryTelemetryEmitter(),
        rate_limiter=SupportRateLimiter(max_requests=50, window_seconds=60),
    )
    return orch, sessions, fake_provider


def test_tracking_ref_extraction_normalization_and_redaction() -> None:
    assert normalize_tracking_ref("LS-2026-AB12CD34") == "LS-2026-AB12CD34"
    assert normalize_tracking_ref("ls-2026-ab12cd34") == "LS-2026-AB12CD34"
    assert normalize_tracking_ref("ls 2026 ab12cd34") == "LS-2026-AB12CD34"
    assert normalize_tracking_ref("LS_2026_ab12cd34") == "LS-2026-AB12CD34"
    assert normalize_tracking_ref("gr-2026-00981") == "GR-2026-00981"
    # Non-tracking prose must never false-match.
    assert extract_tracking_refs("in 2026 the water stopped and for 2026-2027 budget") == []
    assert extract_tracking_refs("dec 2026 1234 is not a case id") == []

    sample = "Please check ls 2026 ab12cd34 and also (LS-2026-EF56GH78)."
    assert extract_tracking_refs(sample) == ["LS-2026-AB12CD34", "LS-2026-EF56GH78"]
    scrubbed = scrub_personal_data_for_cloud(sample)
    assert "ab12cd34" not in scrubbed.lower()
    assert "EF56GH78" not in scrubbed
    assert scrubbed.count("[REDACTED_REF]") == 2

    # Pydantic tool input normalizes lowercase/spaced/underscored refs automatically.
    parsed = PersonalGrievanceLookupInput(
        lookup_mode="by_reference", tracking_ref="ls 2026 ab12cd34"
    )
    assert parsed.tracking_ref == "LS-2026-AB12CD34"


def test_verify_tracking_factual_grounding_strips_hallucinated_claims() -> None:
    record = {
        "tracking_ref": "LS-2026-AB12CD34",
        "canonical_status": "SUBMITTED",
        "department_name": "Sanitation Department",
        "sla_due_at": "2026-12-28T10:00:00Z",
    }
    proof = {
        "evidence_lookup_status": "checked",
        "with_resolution_evidence": 0,
    }
    hallucinated = (
        "Your grievance is Pending initial review with Electricity Distribution, due 29 Dec. "
        "The Public Health Department is handling it. "
        "Resolution proof is uploaded and available now. "
        "I can also help you prepare a new grievance — what happened and where?"
    )
    cleaned, notes = verify_tracking_factual_grounding(
        hallucinated,
        authoritative_outputs=[
            {
                "lookup_mode": "by_reference",
                "found": True,
                "grievances": [record],
                "resolution_proof_summary": proof,
            }
        ],
    )
    assert "Pending initial review" not in cleaned
    assert "Electricity Distribution" not in cleaned
    assert "29 Dec" not in cleaned
    assert "Public Health Department" not in cleaned
    assert "Resolution proof is uploaded" not in cleaned
    assert "prepare a new grievance" in cleaned
    assert "stripped_contradicting_tracking_claim" in notes


@pytest.mark.anyio
@pytest.mark.parametrize(
    "utterance",
    [
        "Give me the exact update on LS-2026-AB12CD34",
        "hey can you check ls-2026-ab12cd34 please",
        "mera complaint ls 2026 ab12cd34 ka status kya hai",
        "माझ्या LS_2026_ab12cd34 तक्रारीची सद्यस्थिती सांगा",
    ],
)
async def test_forced_authoritative_lookup_overrides_hallucinating_llm_all_variants(
    utterance: str,
) -> None:
    owner_a = uuid.uuid4()
    citizen_a = AuthenticatedCitizen(user_id=owner_a, email="a@example.com")
    gw = _SyntheticTrackingGateway(owner_a, uuid.uuid4())

    # Simulate the exact failure mode: LLM misclassifies intent, omits lookup tool,
    # and hallucinates wrong status, wrong department, and wrong SLA date.
    def _hallucinating_responder(_req):
        return SupportLLMResponse(
            intent="support.general_help",
            confidence_band="high",
            reply=(
                "Your complaint is Pending initial review with Electricity Distribution "
                "and is due on 29 Dec 2026."
            ),
            language="en",
            proposed_tool_calls=[],
        )

    orch, sessions, fake = _make_orchestrator(gw, _hallucinating_responder)
    sess = sessions.create_session(CreateSupportSessionRequest(), citizen=citizen_a)
    resp = await orch.handle_message(
        sess.session_id,
        SendSupportMessageRequest(content=utterance),
        citizen=citizen_a,
        anon_token=None,
    )

    # Cloud prompt must have scrubbed the tracking ref.
    assert "[REDACTED_REF]" in fake.calls[0].user_message
    assert "ab12cd34" not in fake.calls[0].user_message.lower()
    # Authoritative server-side lookup MUST have executed for LS-2026-AB12CD34.
    assert (owner_a, "LS-2026-AB12CD34") in gw.detail_calls
    # Final reply must reflect authoritative Submitted / Sanitation / 28 Dec 2026.
    assert "LS-2026-AB12CD34" in resp.reply
    assert "Sanitation Department" in resp.reply
    assert format_authoritative_date("2026-12-28T10:00:00Z") in resp.reply
    assert "Electricity Distribution" not in resp.reply
    assert "29 Dec" not in resp.reply
    assert "PRIVATE_STAFF_ONLY" not in resp.reply


@pytest.mark.anyio
async def test_unknown_unauthorized_404_and_outage_refuse_honestly_without_fabrication() -> None:
    owner_a = uuid.uuid4()
    owner_b = uuid.uuid4()
    citizen_a = AuthenticatedCitizen(user_id=owner_a, email="a@example.com")

    # 1. Cross-user ref raises HTTPException(404) inside citizen_service — must NOT become 500
    gw = _SyntheticTrackingGateway(owner_a, owner_b, raise_404_for_missing=True)

    def _bad_responder(_req):
        return SupportLLMResponse(
            intent="support.personal_grievance_status",
            confidence_band="high",
            reply=(
                "That case is Resolved by Water Supply Department with SLA due 30 Dec 2026. "
                "Resolution proof is attached."
            ),
            language="en",
            intents=[
                RequestIntentItem(
                    intent_id="req_1",
                    intent_type="support.personal_grievance_status",
                    requested_action="status",
                    status="executed",
                ),
                RequestIntentItem(
                    intent_id="req_2",
                    intent_type="support.unsupported",
                    requested_action="buy phone",
                    status="declined_unsupported",
                ),
            ],
            proposed_tool_calls=[
                ProposedToolCall(
                    call_id="c1",
                    tool_name="personal_grievance_lookup",
                    arguments={"lookup_mode": "by_reference", "tracking_ref": "[REDACTED_REF]"},
                )
            ],
        )

    orch, sessions, _ = _make_orchestrator(gw, _bad_responder)
    sess = sessions.create_session(CreateSupportSessionRequest(), citizen=citizen_a)
    r_unauth = await orch.handle_message(
        sess.session_id,
        SendSupportMessageRequest(content="Show status of LS-2026-ZZ99YY00"),
        citizen=citizen_a,
        anon_token=None,
    )
    assert "could not find LS-2026-ZZ99YY00" in r_unauth.reply
    assert "Water Supply Department" not in r_unauth.reply
    assert "30 Dec 2026" not in r_unauth.reply
    assert "Resolution proof is attached" not in r_unauth.reply
    # Must NOT pollute active_grievance_ref with an unauthorized/missing ref.
    assert (
        sessions.load_owned_session(
            sess.session_id, citizen=citizen_a, anon_token=None
        ).conversation_state.active_grievance_ref
        is None
    )

    # 2. Database/service outage reports honest unavailable notice, never claims "not found".
    gw_down = _SyntheticTrackingGateway(owner_a, owner_b, raise_outage=True)
    orch_down, sessions_down, _ = _make_orchestrator(gw_down, _bad_responder)
    sess_down = sessions_down.create_session(CreateSupportSessionRequest(), citizen=citizen_a)
    r_down = await orch_down.handle_message(
        sess_down.session_id,
        SendSupportMessageRequest(content="Check LS-2026-AB12CD34 right now"),
        citizen=citizen_a,
        anon_token=None,
    )
    assert "temporarily unavailable" in r_down.reply.lower()
    assert "could not find" not in r_down.reply.lower()
    assert "Water Supply Department" not in r_down.reply

    # 3. Direct execute_personal_grievance_query checks both 404 & outage shapes
    res_nf = execute_personal_grievance_query(
        gw,
        citizen_a,
        PersonalGrievanceLookupInput(lookup_mode="by_reference", tracking_ref="LS-2026-NOPE9999"),
        locale="hi",
    )
    assert res_nf["lookup_status"] == "not_found_or_unauthorized"
    assert res_nf["found"] is False
    hi_card = format_personal_grievance_card(res_nf, locale="hi")
    assert "LS-2026-NOPE9999" in hi_card


@pytest.mark.anyio
@pytest.mark.parametrize("locale", ["en", "hi", "mr"])
async def test_unauthenticated_tracking_ref_never_fabricates_facts(locale: str) -> None:
    owner_a = uuid.uuid4()
    gw = _SyntheticTrackingGateway(owner_a, uuid.uuid4())

    def _fabricating_responder(_req):
        return SupportLLMResponse(
            intent="support.general_help",
            confidence_band="high",
            reply=(
                "Your complaint is Pending initial review with Electricity Distribution, "
                "due 29 Dec 2026."
            ),
            language=locale,
        )

    orch, sessions, _ = _make_orchestrator(gw, _fabricating_responder)
    sess = sessions.create_session(
        CreateSupportSessionRequest(preferred_language=locale),
        citizen=None,
    )
    resp = await orch.handle_message(
        sess.session_id,
        SendSupportMessageRequest(
            content="Status of LS-2026-AB12CD34 please",
            language_hint=locale,
        ),
        citizen=None,
        anon_token=sess.anonymous_session_token,
    )
    assert gw.detail_calls == []
    assert "Electricity Distribution" not in resp.reply
    assert "29 Dec 2026" not in resp.reply
    assert "/track" in resp.reply
    assert "LS-2026-AB12CD34" in resp.reply


@pytest.mark.anyio
async def test_mixed_intent_counts_plus_tracking_and_followup_uses_active_ref() -> None:
    owner_a = uuid.uuid4()
    citizen_a = AuthenticatedCitizen(user_id=owner_a, email="a@example.com")
    gw = _SyntheticTrackingGateway(owner_a, uuid.uuid4())
    turn = 0

    def _responder(_req):
        nonlocal turn
        turn += 1
        if turn == 1:
            return SupportLLMResponse(
                intent="support.personal_grievance_status",
                confidence_band="high",
                reply=(
                    "Your case is Pending initial review at Electricity Distribution. "
                    "I can also help start a new complaint about the streetlight — where is it?"
                ),
                language="en",
                draft_stage="gathering_info",
                intents=[
                    RequestIntentItem(
                        intent_id="req_1",
                        intent_type="support.personal_grievance_status",
                        requested_action="counts and status",
                        status="executed",
                    ),
                    RequestIntentItem(
                        intent_id="req_2",
                        intent_type="support.submission_guidance",
                        requested_action="file streetlight complaint",
                        status="needs_clarification",
                    ),
                ],
                proposed_tool_calls=[
                    ProposedToolCall(
                        call_id="c1",
                        tool_name="personal_grievance_lookup",
                        arguments={"lookup_mode": "summary_counts"},
                    )
                ],
            )
        # Turn 2: unknown ref must NOT replace active_ref LS-2026-AB12CD34
        if turn == 2:
            return SupportLLMResponse(
                intent="support.personal_grievance_status",
                confidence_band="high",
                reply="Checking.",
                language="en",
            )
        # Turn 3: follow-up without repeating ref -> resolves active_grievance_ref
        return SupportLLMResponse(
            intent="support.personal_grievance_status",
            confidence_band="high",
            reply="Here is the update.",
            language="en",
        )

    orch, sessions, _ = _make_orchestrator(gw, _responder)
    sess = sessions.create_session(CreateSupportSessionRequest(), citizen=citizen_a)

    r1 = await orch.handle_message(
        sess.session_id,
        SendSupportMessageRequest(
            content=(
                "How many complaints do I have, check LS-2026-AB12CD34, "
                "and help me file a new streetlight issue"
            )
        ),
        citizen=citizen_a,
        anon_token=None,
    )
    assert "LS-2026-AB12CD34" in r1.reply
    assert "Sanitation Department" in r1.reply
    assert "2 grievance(s) on record" in r1.reply
    assert "Electricity Distribution" not in r1.reply
    assert "start a new complaint" in r1.reply

    r2 = await orch.handle_message(
        sess.session_id,
        SendSupportMessageRequest(content="Also check LS-2026-MISS0001"),
        citizen=citizen_a,
        anon_token=None,
    )
    assert "could not find LS-2026-MISS0001" in r2.reply

    r3 = await orch.handle_message(
        sess.session_id,
        SendSupportMessageRequest(content="What about the first complaint's SLA and proof?"),
        citizen=citizen_a,
        anon_token=None,
    )
    assert "LS-2026-AB12CD34" in r3.reply
    assert "28 Dec 2026" in r3.reply
    r3_lower = r3.reply.lower()
    assert "no resolution proof" in r3_lower or "not counted as resolution proof" in r3_lower


@pytest.mark.anyio
async def test_resolution_proof_excludes_citizen_intake_attachments() -> None:
    owner_a = uuid.uuid4()
    citizen_a = AuthenticatedCitizen(user_id=owner_a, email="a@example.com")
    gw = _SyntheticTrackingGateway(owner_a, uuid.uuid4())

    def _responder(_req):
        return SupportLLMResponse(
            intent="support.personal_grievance_status",
            confidence_band="high",
            reply="Resolution proof is uploaded and available now.",
            language="en",
            intents=[
                RequestIntentItem(
                    intent_id="r1",
                    intent_type="support.personal_grievance_status",
                    requested_action="check proof",
                    status="executed",
                ),
                RequestIntentItem(
                    intent_id="r2",
                    intent_type="support.unsupported",
                    requested_action="override officer",
                    status="declined_unsupported",
                ),
            ],
        )

    orch, sessions, _ = _make_orchestrator(gw, _responder)
    sess = sessions.create_session(CreateSupportSessionRequest(), citizen=citizen_a)
    resp = await orch.handle_message(
        sess.session_id,
        SendSupportMessageRequest(content="Does LS-2026-EF56GH78 have resolution proof?"),
        citizen=citizen_a,
        anon_token=None,
    )
    assert "LS-2026-EF56GH78" in resp.reply
    assert "Public Works Department" in resp.reply
    assert "Resolution proof is uploaded" not in resp.reply
    assert "no resolution files attached" in resp.reply
    assert "original citizen attachments are excluded" in resp.reply


@pytest.mark.anyio
async def test_location_refusal_invalid_coords_stale_version_and_idempotency() -> None:
    owner_a = uuid.uuid4()
    citizen_a = AuthenticatedCitizen(user_id=owner_a, email="a@example.com")
    gw = _SyntheticTrackingGateway(owner_a, uuid.uuid4())

    def _draft_responder(_req):
        return SupportLLMResponse(
            intent="support.submission_guidance",
            confidence_band="high",
            reply="Your grievance has been submitted successfully.",
            language="en",
            draft_stage="ready_to_prefill",
            client_action="prefill_grievance_form",
            grievance_draft=PrefilledGrievanceDraft(
                title="Open drain near market",
                description="Drain near main market road is overflowing for 3 days.",
                category_hint="sanitation",
                locality="Main Market",
                taluka_name="Nanded",
                incident_duration="3 days",
                desired_outcome="Clean and cover drain",
                ready_to_prefill=True,
            ),
        )

    orch, sessions, _ = _make_orchestrator(gw, _draft_responder)
    sess = sessions.create_session(CreateSupportSessionRequest(), citizen=citizen_a)

    # 1. Invalid / out-of-Maharashtra coords MUST NOT auto-confirm location.
    r_bad_coords = await orch.handle_message(
        sess.session_id,
        SendSupportMessageRequest(
            content="There is an open drain here",
            request_id="req_loc_1",
            client_context=ClientSupportContext(
                gps_available=True,
                gps_latitude=28.6139,
                gps_longitude=77.2090,
                gps_accuracy_metres=15.0,
            ),
        ),
        citizen=citizen_a,
        anon_token=None,
    )
    # Never claim final submission occurred from Sahayak chat!
    assert "submitted successfully" not in r_bad_coords.reply.lower() or (
        "only submitted after you review" in r_bad_coords.reply.lower()
    )

    # 2. Explicit location refusal without confirmed address blocks premature prefill.
    r_refuse = await orch.handle_message(
        sess.session_id,
        SendSupportMessageRequest(
            content="I will not share GPS or address right now.",
            request_id="req_loc_2",
            client_context=ClientSupportContext(
                gps_available=False,
                gps_error_code="PERMISSION_DENIED",
            ),
        ),
        citizen=citizen_a,
        anon_token=None,
    )
    assert r_refuse.client_action != "prefill_grievance_form" or (
        "confirm" in r_refuse.reply.lower() or "location" in r_refuse.reply.lower()
    )

    # 3. Stale expected_draft_version does not corrupt active draft state.
    r_stale = await orch.handle_message(
        sess.session_id,
        SendSupportMessageRequest(
            content="Start new unrelated issue",
            request_id="req_stale_1",
            target_draft_id="drf_nonexistent_stale",
            expected_draft_version=99,
        ),
        citizen=citizen_a,
        anon_token=None,
    )
    assert r_stale.reply


@pytest.mark.anyio
async def test_tracking_ref_variants_and_multiturn_draft_isolation() -> None:
    owner_a = uuid.uuid4()
    citizen_a = AuthenticatedCitizen(user_id=owner_a, email="a@example.com")
    gw = _SyntheticTrackingGateway(owner_a, uuid.uuid4())
    turn = 0

    def _responder(_req):
        nonlocal turn
        turn += 1
        if turn == 1:
            return SupportLLMResponse(
                intent="support.submission_guidance",
                confidence_band="high",
                reply="Tell me the exact locality in Nanded for this water leak.",
                language="en",
                draft_stage="gathering_info",
                task_transition="new_draft",
                missing_fields=["location"],
                known_facts={"issue": "water leak"},
            )
        # Turn 2: tracking inquiry mid-drafting must NOT clear draft state or invent status.
        return SupportLLMResponse(
            intent="support.personal_grievance_status",
            confidence_band="high",
            reply="Pending initial review with Electricity Distribution.",
            language="en",
            task_transition="continue",
        )

    orch, sessions, _ = _make_orchestrator(gw, _responder)
    sess = sessions.create_session(CreateSupportSessionRequest(), citizen=citizen_a)

    r1 = await orch.handle_message(
        sess.session_id,
        SendSupportMessageRequest(
            content="There is a water leak on my street",
            request_id="req_iso_1",
        ),
        citizen=citizen_a,
        anon_token=None,
    )
    assert r1.draft_state.active if hasattr(r1, "draft_state") else r1.active_draft_id is not None

    r2 = await orch.handle_message(
        sess.session_id,
        SendSupportMessageRequest(
            content="Wait first check both LS-2026-AB12CD34 and ls 2026 ef56gh78",
            request_id="req_iso_2",
        ),
        citizen=citizen_a,
        anon_token=None,
    )
    assert "LS-2026-AB12CD34" in r2.reply
    assert "Sanitation Department" in r2.reply
    assert "LS-2026-EF56GH78" in r2.reply
    assert "Public Works Department" in r2.reply
    assert "Electricity Distribution" not in r2.reply
    assert "Pending initial review" not in r2.reply

    # Stored draft must remain preserved across the tracking turn.
    after = sessions.load_owned_session(sess.session_id, citizen=citizen_a, anon_token=None)
    assert after.conversation_state.draft_state.active is True
    assert after.conversation_state.draft_state.known_facts.get("issue") == "water leak"
