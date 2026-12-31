"""Comprehensive tests for LokSuno Nyaya — Module 4: Confidential Referral, Tracking & Escalation."""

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
from app.features.nyaya.module2_schemas import AssignmentRequest, NyayaOfficerProfileConfig
from app.features.nyaya.module3_schemas import (
    NyayaRecommendationRequest,
    OfficerRecommendationDecisionRequest,
)
from app.features.nyaya.module4_router import get_referral_service
from app.features.nyaya.module4_router import router as module4_router
from app.features.nyaya.module4_schemas import (
    CreateConfidentialReferralRequest,
    ReferralDeadlineCreate,
    SignedCallbackPayload,
)
from app.features.nyaya.referrals import NyayaReferralService, sign_callback_payload
from app.features.nyaya.schemas import ProtectedIntakeRequest
from app.features.nyaya.service import NyayaProtectedCaseService


def _setup_pipeline():
    cases = NyayaProtectedCaseService()
    coord = NyayaCoordinationUnitService(cases)
    directory = NyayaReferralDirectoryService(seed_synthetic=True)
    assistant = NyayaLegalAssistantService(cases, coord, directory)
    referrals = NyayaReferralService(cases, coord, directory, assistant, callback_secret="test-secret-123")

    citizen_id = uuid.uuid4()
    other_citizen_id = uuid.uuid4()
    officer_id = uuid.uuid4()
    other_officer_id = uuid.uuid4()

    for uid, name in ((officer_id, "Spec 1"), (other_officer_id, "Spec 2")):
        coord.upsert_officer_profile(
            NyayaOfficerProfileConfig(
                officer_user_id=uid,
                display_name=name,
                can_handle_sensitive_cases=True,
                specializations=["domestic_abuse", "sexual_harassment"],
            )
        )

    case = cases.submit_protected_intake(
        citizen_user_id=citizen_id,
        payload=ProtectedIntakeRequest(complaint_text="Domestic abuse and sexual harassment reported."),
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
        payload=OfficerRecommendationDecisionRequest(
            decision="APPROVE",
            decision_note="Approved for simulated demo dispatch.",
        ),
    )
    return {
        "cases": cases,
        "coord": coord,
        "dir": directory,
        "assistant": assistant,
        "referrals": referrals,
        "case": case,
        "rec": rec,
        "citizen_id": citizen_id,
        "other_citizen_id": other_citizen_id,
        "officer_id": officer_id,
        "other_officer_id": other_officer_id,
    }


def _client(svc: NyayaReferralService, actor_id: uuid.UUID, enabled: bool = True) -> TestClient:
    app = FastAPI()
    settings = Settings(nyaya_module4_enabled=enabled)
    app.include_router(module4_router, prefix="/api/v1")
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(
        user_id=actor_id, email="user@example.com"
    )
    app.dependency_overrides[get_referral_service] = lambda: svc
    return TestClient(app)


def test_stale_approval_changed_draft_and_revoked_assignment_rejected() -> None:
    env = _setup_pipeline()
    rec = env["rec"]
    partner = rec.recommended_partners[0]
    svc: NyayaReferralService = env["referrals"]

    # Changed draft text rejected
    with pytest.raises(ValueError, match="STALE_APPROVAL"):
        svc.create_referral(
            officer_user_id=env["officer_id"],
            req=CreateConfidentialReferralRequest(
                protected_case_id=env["case"].case_id,
                recommendation_id=rec.recommendation_id,
                partner_code=partner.partner_code,
                approved_channel="official_portal",
                draft_text="Tampered draft text that was never approved!",
                consent_confirmed=True,
                idempotency_key="ref-tampered-0001",
            ),
        )

    # Create valid referral
    ref = svc.create_referral(
        officer_user_id=env["officer_id"],
        req=CreateConfidentialReferralRequest(
            protected_case_id=env["case"].case_id,
            recommendation_id=rec.recommendation_id,
            partner_code=partner.partner_code,
            approved_channel="formal_written" if partner.partner_class == "SUPPORT_PARTNER" else "official_portal",
            draft_text=rec.draft_referral_text,
            consent_confirmed=True,
            idempotency_key="ref-valid-0001",
        ),
    )
    assert ref.referral_state == "APPROVED_QUEUED"
    assert ref.is_simulated is True

    # Reassign case to another officer -> stale assignment blocked from dispatching
    env["coord"].assign_case(
        AssignmentRequest(
            protected_case_id=env["case"].case_id,
            preferred_officer_user_id=env["other_officer_id"],
            reason_code="REASSIGN",
        )
    )
    with pytest.raises(ValueError, match="STALE_APPROVAL"):
        svc.dispatch_simulated(referral_id=ref.referral_id, officer_user_id=env["other_officer_id"])


def test_simulated_dispatch_multiple_partners_and_redacted_citizen_view() -> None:
    env = _setup_pipeline()
    rec = env["rec"]
    svc: NyayaReferralService = env["referrals"]

    statutory = next(p for p in rec.recommended_partners if p.partner_class == "STATUTORY_AUTHORITY")
    support = next(p for p in rec.recommended_partners if p.partner_class == "SUPPORT_PARTNER")
    all_partners = {p.partner_code: p for p in env["dir"].search_partners(only_active=True)}
    stat_ch = all_partners[statutory.partner_code].authorized_referral_channels[0]
    sup_ch = all_partners[support.partner_code].authorized_referral_channels[0]

    r1 = svc.create_referral(
        officer_user_id=env["officer_id"],
        req=CreateConfidentialReferralRequest(
            protected_case_id=env["case"].case_id,
            recommendation_id=rec.recommendation_id,
            partner_code=statutory.partner_code,
            approved_channel=stat_ch,
            draft_text=rec.draft_referral_text,
            consent_confirmed=True,
            idempotency_key="multi-stat-0001",
        ),
    )
    r2 = svc.create_referral(
        officer_user_id=env["officer_id"],
        req=CreateConfidentialReferralRequest(
            protected_case_id=env["case"].case_id,
            recommendation_id=rec.recommendation_id,
            partner_code=support.partner_code,
            approved_channel=sup_ch,
            draft_text=rec.draft_referral_text,
            consent_confirmed=True,
            idempotency_key="multi-sup-0001",
        ),
    )
    d1 = svc.dispatch_simulated(referral_id=r1.referral_id, officer_user_id=env["officer_id"])
    assert d1.referral_state == "SIMULATED_DISPATCHED"
    assert d1.is_simulated is True
    assert d1.outbox is not None and d1.outbox.outbox_status == "SIMULATED"
    # Second partner remains independent
    assert svc.list_case_referrals(protected_case_id=env["case"].case_id, officer_user_id=env["officer_id"])[1].referral_id == r2.referral_id

    # Citizen private redacted status view works; other citizen gets 403
    citizen_client = _client(svc, env["citizen_id"])
    other_client = _client(svc, env["other_citizen_id"])
    resp = citizen_client.get(f"/api/v1/nyaya/referrals/my-status/{env['case'].tracking_ref}")
    assert resp.status_code == 200
    assert len(resp.json()) == 2
    assert other_client.get(f"/api/v1/nyaya/referrals/my-status/{env['case'].tracking_ref}").status_code == 403


def test_signed_callbacks_replay_spoof_mismatch_and_module5_contract() -> None:
    env = _setup_pipeline()
    rec = env["rec"]
    partner = next(p for p in rec.recommended_partners if p.partner_class == "STATUTORY_AUTHORITY")
    svc: NyayaReferralService = env["referrals"]

    ref = svc.create_referral(
        officer_user_id=env["officer_id"],
        req=CreateConfidentialReferralRequest(
            protected_case_id=env["case"].case_id,
            recommendation_id=rec.recommendation_id,
            partner_code=partner.partner_code,
            approved_channel="official_portal",
            draft_text=rec.draft_referral_text,
            consent_confirmed=True,
            idempotency_key="cb-ref-0001",
        ),
    )
    svc.dispatch_simulated(referral_id=ref.referral_id, officer_user_id=env["officer_id"])

    # Spoofed callback rejected
    with pytest.raises(PermissionError, match="Invalid callback signature"):
        svc.handle_signed_callback(
            SignedCallbackPayload(
                event_id="evt-spoof-1",
                referral_id=ref.referral_id,
                partner_code=partner.partner_code,
                external_reference="EXT-100",
                update_kind="ACKNOWLEDGED",
                signature="deadbeef" * 8,
            )
        )

    # Valid acknowledgment callback
    sig1 = sign_callback_payload(
        secret="test-secret-123",
        event_id="evt-ack-1",
        referral_id=ref.referral_id,
        partner_code=partner.partner_code,
        external_reference="EXT-100",
        update_kind="ACKNOWLEDGED",
    )
    ack = svc.handle_signed_callback(
        SignedCallbackPayload(
            event_id="evt-ack-1",
            referral_id=ref.referral_id,
            partner_code=partner.partner_code,
            external_reference="EXT-100",
            update_kind="ACKNOWLEDGED",
            signature=sig1,
        )
    )
    assert ack.referral_state == "ACKNOWLEDGED"

    # Replay rejected
    with pytest.raises(ValueError, match="REPLAY_DETECTED"):
        svc.handle_signed_callback(
            SignedCallbackPayload(
                event_id="evt-ack-1",
                referral_id=ref.referral_id,
                partner_code=partner.partner_code,
                external_reference="EXT-100",
                update_kind="ACKNOWLEDGED",
                signature=sig1,
            )
        )

    # Mismatched external reference -> UNCERTAIN human review
    sig_bad_ref = sign_callback_payload(
        secret="test-secret-123",
        event_id="evt-mismatch-1",
        referral_id=ref.referral_id,
        partner_code=partner.partner_code,
        external_reference="EXT-WRONG-999",
        update_kind="OFFICIAL_OUTCOME",
    )
    uncertain = svc.handle_signed_callback(
        SignedCallbackPayload(
            event_id="evt-mismatch-1",
            referral_id=ref.referral_id,
            partner_code=partner.partner_code,
            external_reference="EXT-WRONG-999",
            update_kind="OFFICIAL_OUTCOME",
            signature=sig_bad_ref,
        )
    )
    assert uncertain.referral_state == "UNCERTAIN"

    # Valid official outcome -> Module 5 contract ready (closure_automation_allowed=False)
    sig_out = sign_callback_payload(
        secret="test-secret-123",
        event_id="evt-outcome-1",
        referral_id=ref.referral_id,
        partner_code=partner.partner_code,
        external_reference="EXT-100",
        update_kind="OFFICIAL_OUTCOME",
    )
    done = svc.handle_signed_callback(
        SignedCallbackPayload(
            event_id="evt-outcome-1",
            referral_id=ref.referral_id,
            partner_code=partner.partner_code,
            external_reference="EXT-100",
            update_kind="OFFICIAL_OUTCOME",
            summary="Official acknowledgment and intake number issued.",
            signature=sig_out,
        )
    )
    assert done.referral_state == "OFFICIAL_OUTCOME_RECEIVED"

    m5 = svc.build_module5_contract(protected_case_id=env["case"].case_id, officer_user_id=env["officer_id"])
    assert m5.contract_version == "nyaya-m5-contract-v1"
    assert m5.closure_automation_allowed is False
    assert len(m5.verified_official_outcomes) == 1


def test_deadline_monitoring_dedupe_escalation_and_flag_disabled() -> None:
    env = _setup_pipeline()
    rec = env["rec"]
    partner = next(p for p in rec.recommended_partners if p.partner_class == "STATUTORY_AUTHORITY")
    svc: NyayaReferralService = env["referrals"]

    ref = svc.create_referral(
        officer_user_id=env["officer_id"],
        req=CreateConfidentialReferralRequest(
            protected_case_id=env["case"].case_id,
            recommendation_id=rec.recommendation_id,
            partner_code=partner.partner_code,
            approved_channel="official_portal",
            draft_text=rec.draft_referral_text,
            consent_confirmed=True,
            idempotency_key="dl-ref-0001",
        ),
    )
    past = datetime.now(UTC) - timedelta(hours=2)
    dl1 = svc.schedule_deadline(
        referral_id=ref.referral_id,
        officer_user_id=env["officer_id"],
        payload=ReferralDeadlineCreate(
            deadline_kind="PENDING_ACKNOWLEDGMENT",
            due_at=past,
            dedupe_key="dedupe-ack-1",
        ),
    )
    dl2 = svc.schedule_deadline(
        referral_id=ref.referral_id,
        officer_user_id=env["officer_id"],
        payload=ReferralDeadlineCreate(
            deadline_kind="PENDING_ACKNOWLEDGMENT",
            due_at=past,
            dedupe_key="dedupe-ack-1",
        ),
    )
    assert dl1.deadline_id == dl2.deadline_id

    fired = svc.evaluate_due_deadlines()
    assert len(fired) == 1
    assert fired[0]["escalated"] is True
    assert fired[0]["auto_closed"] is False

    # Flag disabled -> 503
    disabled_client = _client(svc, env["officer_id"], enabled=False)
    assert disabled_client.get(f"/api/v1/nyaya/referrals/cases/{env['case'].case_id}").status_code == 503
