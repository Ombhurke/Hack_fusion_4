"""End-to-end integration tests for LokSuno Nyaya — Module 5 (Outcomes, Appeals & Full Flow).

Covers all 8 required end-to-end scenarios across Modules 1–5.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.nyaya.assignment import NyayaCoordinationUnitService
from app.features.nyaya.assistant import NyayaLegalAssistantService
from app.features.nyaya.directory import NyayaReferralDirectoryService
from app.features.nyaya.module2_schemas import (
    AssignmentRequest,
    ConflictDeclarationRequest,
    NyayaOfficerProfileConfig,
)
from app.features.nyaya.module3_schemas import (
    NyayaRecommendationRequest,
    OfficerRecommendationDecisionRequest,
)
from app.features.nyaya.module4_schemas import (
    CreateConfidentialReferralRequest,
    ReferralDeadlineCreate,
    SignedCallbackPayload,
)
from app.features.nyaya.module5_router import get_outcome_service
from app.features.nyaya.module5_router import router as module5_router
from app.features.nyaya.module5_schemas import (
    AdminClosureRequest,
    CitizenResponseRequest,
    RecordOutcomeRequest,
    VerifyOutcomeRequest,
)
from app.features.nyaya.outcomes import NyayaOutcomeAndAppealService
from app.features.nyaya.referrals import NyayaReferralService, sign_callback_payload
from app.features.nyaya.routing import evaluate_nyaya_routing
from app.features.nyaya.schemas import ProtectedIntakeRequest
from app.features.nyaya.service import NyayaProtectedCaseService


def _build_full_stack(complaint_text: str, specializations: list[str]):
    cases = NyayaProtectedCaseService()
    coord = NyayaCoordinationUnitService(cases)
    directory = NyayaReferralDirectoryService(seed_synthetic=True)
    assistant = NyayaLegalAssistantService(cases, coord, directory)
    referrals = NyayaReferralService(cases, coord, directory, assistant, callback_secret="m5-secret")
    outcomes = NyayaOutcomeAndAppealService(cases, coord, referrals)

    citizen_id = uuid.uuid4()
    other_citizen = uuid.uuid4()
    officer_id = uuid.uuid4()
    backup_officer = uuid.uuid4()

    coord.upsert_officer_profile(
        NyayaOfficerProfileConfig(
            officer_user_id=officer_id,
            display_name="Primary Specialist",
            can_handle_sensitive_cases=True,
            specializations=specializations,  # type: ignore[arg-type]
        )
    )
    coord.upsert_officer_profile(
        NyayaOfficerProfileConfig(
            officer_user_id=backup_officer,
            display_name="Independent Reviewer",
            can_handle_sensitive_cases=True,
            specializations=specializations,  # type: ignore[arg-type]
        )
    )
    case = cases.submit_protected_intake(
        citizen_user_id=citizen_id,
        payload=ProtectedIntakeRequest(complaint_text=complaint_text),
    )
    coord.assign_case(
        AssignmentRequest(protected_case_id=case.case_id, preferred_officer_user_id=officer_id)
    )
    rec = assistant.generate_recommendation(
        protected_case_id=case.case_id,
        officer_user_id=officer_id,
        req=NyayaRecommendationRequest(jurisdiction="Nanded District", include_synthetic_partners=True),
    )
    assistant.decide_recommendation(
        recommendation_id=rec.recommendation_id,
        officer_user_id=officer_id,
        payload=OfficerRecommendationDecisionRequest(decision="APPROVE", decision_note="Approved"),
    )
    partners = {p.partner_code: p for p in directory.search_partners(only_active=True)}
    statutory = next(p for p in rec.recommended_partners if p.partner_class == "STATUTORY_AUTHORITY")
    support = next((p for p in rec.recommended_partners if p.partner_class == "SUPPORT_PARTNER"), None)

    stat_ref = referrals.create_referral(
        officer_user_id=officer_id,
        req=CreateConfidentialReferralRequest(
            protected_case_id=case.case_id,
            recommendation_id=rec.recommendation_id,
            partner_code=statutory.partner_code,
            approved_channel=partners[statutory.partner_code].authorized_referral_channels[0],
            draft_text=rec.draft_referral_text,
            consent_confirmed=True,
            idempotency_key=f"m5-stat-{uuid.uuid4().hex[:8]}",
        ),
    )
    referrals.dispatch_simulated(referral_id=stat_ref.referral_id, officer_user_id=officer_id)

    sup_ref = None
    if support is not None:
        sup_ref = referrals.create_referral(
            officer_user_id=officer_id,
            req=CreateConfidentialReferralRequest(
                protected_case_id=case.case_id,
                recommendation_id=rec.recommendation_id,
                partner_code=support.partner_code,
                approved_channel=partners[support.partner_code].authorized_referral_channels[0],
                draft_text=rec.draft_referral_text,
                consent_confirmed=True,
                idempotency_key=f"m5-sup-{uuid.uuid4().hex[:8]}",
            ),
        )
        referrals.dispatch_simulated(referral_id=sup_ref.referral_id, officer_user_id=officer_id)

    return {
        "cases": cases,
        "coord": coord,
        "dir": directory,
        "assistant": assistant,
        "referrals": referrals,
        "outcomes": outcomes,
        "case": case,
        "stat_ref": stat_ref,
        "sup_ref": sup_ref,
        "citizen_id": citizen_id,
        "other_citizen": other_citizen,
        "officer_id": officer_id,
        "backup_officer": backup_officer,
    }


def _client(outcomes: NyayaOutcomeAndAppealService, actor_id: uuid.UUID, all_enabled: bool = True) -> TestClient:
    app = FastAPI()
    settings = Settings(
        nyaya_module1_enabled=all_enabled,
        nyaya_module2_enabled=all_enabled,
        nyaya_module3_enabled=all_enabled,
        nyaya_module4_enabled=all_enabled,
        nyaya_module5_enabled=all_enabled,
    )
    app.include_router(module5_router, prefix="/api/v1")
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
        user_id=actor_id, email="user@example.com"
    )
    app.dependency_overrides[get_outcome_service] = lambda: outcomes
    return TestClient(app)


# Scenario 1: Sensitive workplace harassment -> verified outcome -> acknowledgement -> admin closure
def test_scenario_1_workplace_harassment_full_lifecycle() -> None:
    env = _build_full_stack(
        "Workplace sexual harassment by supervisor in municipal office.",
        ["sexual_harassment", "workplace_harassment"],
    )
    out: NyayaOutcomeAndAppealService = env["outcomes"]
    ref = env["stat_ref"]

    # Record AUTHORITY_REPORTED outcome (cannot close yet!)
    recorded = out.record_outcome(
        officer_user_id=env["officer_id"],
        req=RecordOutcomeRequest(
            protected_case_id=env["case"].case_id,
            referral_id=ref.referral_id,
            partner_code=ref.partner_code,
            external_reference="IC-2026-01",
            issuing_authority="Municipal Internal Committee",
            outcome_summary="Inquiry report completed; administrative measures recommended.",
        ),
    )
    assert recorded.outcome_status == "AUTHORITY_REPORTED"
    assert recorded.determines_guilt is False

    # Cannot close before verification
    with pytest.raises(ValueError, match="CLOSURE_BLOCKED"):
        out.authorize_admin_closure(
            protected_case_id=env["case"].case_id,
            officer_user_id=env["officer_id"],
            req=AdminClosureRequest(closure_basis="Attempting premature closure"),
        )

    # Human verifies outcome -> citizen sees it
    verified = out.verify_outcome(
        outcome_id=recorded.outcome_id,
        officer_user_id=env["officer_id"],
        req=VerifyOutcomeRequest(verified=True, verification_note="Matched signed committee receipt."),
    )
    assert verified.outcome_status == "HUMAN_VERIFIED_OFFICIAL"

    cit_views = out.list_citizen_outcomes(
        citizen_user_id=env["citizen_id"],
        tracking_ref=env["case"].tracking_ref,
    )
    assert len(cit_views) == 1
    assert cit_views[0].acknowledgement_is_not_agreement is True

    # Citizen acknowledges receipt (does NOT auto-close!)
    resp, appeal = out.submit_citizen_response(
        citizen_user_id=env["citizen_id"],
        tracking_ref=env["case"].tracking_ref,
        req=CitizenResponseRequest(
            outcome_id=verified.outcome_id,
            response_kind="ACKNOWLEDGED_RECEIPT",
            message="Received the update.",
        ),
    )
    assert resp.triggers_auto_close is False
    assert appeal is None
    assert out.get_case_admin_state(env["case"].case_id) == "ACKNOWLEDGEMENT_RECEIVED"

    # Authorized officer closes administratively
    closure = out.authorize_admin_closure(
        protected_case_id=env["case"].case_id,
        officer_user_id=env["officer_id"],
        req=AdminClosureRequest(closure_basis="Verified committee outcome documented and citizen notified."),
    )
    assert closure.admin_case_state == "ADMIN_CLOSURE_AUTHORIZED"
    assert closure.auto_closed is False


# Scenario 2: Multiple referrals — support partner CANNOT issue authoritative outcome
def test_scenario_2_support_partner_cannot_issue_authoritative_outcome() -> None:
    env = _build_full_stack(
        "Domestic abuse and sexual harassment reported.",
        ["domestic_abuse", "sexual_harassment"],
    )
    assert env["sup_ref"] is not None
    with pytest.raises(ValueError, match="SUPPORT_PARTNER_CANNOT_ISSUE_AUTHORITATIVE_OUTCOME"):
        env["outcomes"].record_outcome(
            officer_user_id=env["officer_id"],
            req=RecordOutcomeRequest(
                protected_case_id=env["case"].case_id,
                referral_id=env["sup_ref"].referral_id,
                partner_code=env["sup_ref"].partner_code,
                issuing_authority="Counselling Centre",
                outcome_summary="Support session completed.",
            ),
        )


# Scenario 3: Citizen dissatisfaction -> review/appeal assistance (human verification mandatory)
def test_scenario_3_citizen_appeal_assistance() -> None:
    env = _build_full_stack("Workplace harassment complaint.", ["workplace_harassment"])
    out: NyayaOutcomeAndAppealService = env["outcomes"]
    ref = env["stat_ref"]
    rec = out.record_outcome(
        officer_user_id=env["officer_id"],
        req=RecordOutcomeRequest(
            protected_case_id=env["case"].case_id,
            referral_id=ref.referral_id,
            partner_code=ref.partner_code,
            issuing_authority="Internal Committee",
            outcome_summary="Initial determination issued.",
        ),
    )
    ver = out.verify_outcome(
        outcome_id=rec.outcome_id,
        officer_user_id=env["officer_id"],
        req=VerifyOutcomeRequest(verified=True, verification_note="Verified"),
    )
    resp, appeal = out.submit_citizen_response(
        citizen_user_id=env["citizen_id"],
        tracking_ref=env["case"].tracking_ref,
        req=CitizenResponseRequest(
            outcome_id=ver.outcome_id,
            response_kind="REQUEST_APPEAL_ASSISTANCE",
            message="I disagree with the finding and want to appeal.",
        ),
    )
    assert resp.triggers_auto_close is False
    assert appeal is not None
    assert appeal.human_legal_verification_required is True
    assert len(appeal.citations) >= 1
    assert out.get_case_admin_state(env["case"].case_id) == "REVIEW_OR_APPEAL_REQUESTED"


# Scenario 4: Silence / no citizen response NEVER auto-closes
def test_scenario_4_silence_never_auto_closes() -> None:
    env = _build_full_stack("Threats and intimidation reported.", ["threats_intimidation"])
    assert env["outcomes"].attempt_silence_auto_close(env["case"].case_id, days_silent=30) is False


# Scenario 5: Conflicting partner / superseded outcome versioning
def test_scenario_5_conflicting_and_superseded_outcomes() -> None:
    env = _build_full_stack("Cyber harassment online.", ["cyber_harassment"])
    out: NyayaOutcomeAndAppealService = env["outcomes"]
    ref = env["stat_ref"]

    with pytest.raises(ValueError, match="CONFLICTING_PARTNER"):
        out.record_outcome(
            officer_user_id=env["officer_id"],
            req=RecordOutcomeRequest(
                protected_case_id=env["case"].case_id,
                referral_id=ref.referral_id,
                partner_code="WRONG-PARTNER-99",
                issuing_authority="Fake Body",
                outcome_summary="Fabricated decision.",
            ),
        )

    v1 = out.record_outcome(
        officer_user_id=env["officer_id"],
        req=RecordOutcomeRequest(
            protected_case_id=env["case"].case_id,
            referral_id=ref.referral_id,
            partner_code=ref.partner_code,
            issuing_authority="Cyber Crime Cell",
            outcome_summary="Preliminary report v1.",
        ),
    )
    v2 = out.record_outcome(
        officer_user_id=env["officer_id"],
        req=RecordOutcomeRequest(
            protected_case_id=env["case"].case_id,
            referral_id=ref.referral_id,
            partner_code=ref.partner_code,
            issuing_authority="Cyber Crime Cell",
            outcome_summary="Corrected final report v2.",
            supersedes_outcome_id=v1.outcome_id,
        ),
    )
    assert v2.version == 2
    assert out._outcomes[v1.outcome_id].outcome_status == "SUPERSEDED"
    assert out._outcomes[v1.outcome_id].superseded_by_outcome_id == v2.outcome_id


# Scenario 6: Deadline escalation & conflict-of-interest reassignment
def test_scenario_6_deadline_escalation_and_conflict_reassignment() -> None:
    env = _build_full_stack("Child protection concern.", ["child_protection"])
    env["referrals"].schedule_deadline(
        referral_id=env["stat_ref"].referral_id,
        officer_user_id=env["officer_id"],
        payload=ReferralDeadlineCreate(
            deadline_kind="URGENT_SAFETY_FOLLOWUP",
            due_at=datetime.now(UTC) - timedelta(hours=1),
            dedupe_key="s6-dl-1",
        ),
    )
    fired = env["referrals"].evaluate_due_deadlines()
    assert len(fired) == 1 and fired[0]["escalated"] is True

    env["coord"].declare_conflict(
        actor_user_id=env["officer_id"],
        payload=ConflictDeclarationRequest(
            protected_case_id=env["case"].case_id,
            officer_user_id=env["officer_id"],
            conflict_type="SELF_DECLARED",
            reason_redacted="Personal conflict",
        ),
    )
    reassigned = env["coord"].assign_case(
        AssignmentRequest(protected_case_id=env["case"].case_id, reason_code="CONFLICT_REASSIGN")
    )
    assert reassigned.assigned is True
    assert reassigned.assignment is not None
    assert reassigned.assignment.officer_user_id == env["backup_officer"]


# Scenario 7: Ordinary pothole & critical municipal hazard retain original workflows
def test_scenario_7_municipal_workflows_preserved() -> None:
    pothole = evaluate_nyaya_routing("Big pothole on station road.", auto_resolution_allowed=True)
    assert pothole.routing_track == "ORDINARY_MUNICIPAL"
    assert pothole.automation_tier == "TIER_1_AUTONOMOUS"
    assert pothole.enters_legal_workflow is False

    elec = evaluate_nyaya_routing(
        "Live electrical wire sparking on footpath.",
        category_priority="CRITICAL",
        auto_resolution_allowed=False,
    )
    assert elec.routing_track == "PROTECTED_MUNICIPAL"
    assert elec.automation_tier == "TIER_3_PROTECTED"
    assert elec.enters_legal_workflow is False


# Scenario 8: Unauthorized access, callback replay & feature-flag chain gating
def test_scenario_8_auth_replay_and_flag_chain_gating() -> None:
    env = _build_full_stack("Domestic abuse report.", ["domestic_abuse"])
    disabled_client = _client(env["outcomes"], env["officer_id"], all_enabled=False)
    assert disabled_client.get(f"/api/v1/nyaya/outcomes/my-outcomes/{env['case'].tracking_ref}").status_code == 503

    other_client = _client(env["outcomes"], env["other_citizen"], all_enabled=True)
    assert other_client.get(f"/api/v1/nyaya/outcomes/my-outcomes/{env['case'].tracking_ref}").status_code == 403

    # Callback replay blocked
    sig = sign_callback_payload(
        secret="m5-secret",
        event_id="s8-cb-1",
        referral_id=env["stat_ref"].referral_id,
        partner_code=env["stat_ref"].partner_code,
        external_reference="EXT-S8",
        update_kind="ACKNOWLEDGED",
    )
    cb = SignedCallbackPayload(
        event_id="s8-cb-1",
        referral_id=env["stat_ref"].referral_id,
        partner_code=env["stat_ref"].partner_code,
        external_reference="EXT-S8",
        update_kind="ACKNOWLEDGED",
        signature=sig,
    )
    env["referrals"].handle_signed_callback(cb)
    with pytest.raises(ValueError, match="REPLAY_DETECTED"):
        env["referrals"].handle_signed_callback(cb)
