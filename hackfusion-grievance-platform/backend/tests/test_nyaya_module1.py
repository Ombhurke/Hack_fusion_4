"""Comprehensive test suite for LokSuno Nyaya — Module 1: Protected Grievance Foundation."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.nyaya.classifier import HybridSensitiveClassifier
from app.features.nyaya.isolation import (
    assert_auto_close_allowed,
    assert_auto_duplicate_link_allowed,
    assert_citizen_voting_allowed,
    assert_contractor_dispatch_allowed,
    assert_external_comms_allowed,
    assert_public_feed_visible,
    assert_work_order_allowed,
    can_access_protected_case,
    redact_nyaya_payload,
)
from app.features.nyaya.router import router as nyaya_router
from app.features.nyaya.routing import evaluate_nyaya_routing
from app.features.nyaya.schemas import (
    ALL_SENSITIVE_CONCERN_LABELS,
    ProtectedIntakeRequest,
)
from app.features.nyaya.service import NyayaProtectedCaseService, get_nyaya_service


def _build_test_client(
    *,
    enabled: bool,
    actor: AuthenticatedCitizen,
    svc: NyayaProtectedCaseService | None = None,
) -> TestClient:
    app = FastAPI()
    settings = Settings(nyaya_module1_enabled=enabled)
    service = svc or NyayaProtectedCaseService()
    app.include_router(nyaya_router, prefix="/api/v1")
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_current_citizen] = lambda: actor
    app.dependency_overrides[get_nyaya_service] = lambda: service
    return TestClient(app)


# ---------------------------------------------------------------------------
# 1. Classification across all 10 sensitive categories & multiple languages
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("text", "expected_label", "lang"),
    [
        ("My manager keeps making unwanted touch and sexual harassment remarks.", "sexual_harassment", "en"),
        ("मेरे सहकर्मी ने कार्यस्थल पर यौन उत्पीड़न और अश्लील संदेश भेजे।", "sexual_harassment", "hi"),
        ("माझ्या बॉसने ऑफिसमध्ये लैंगिक छळ आणि अश्लील वर्तन केले.", "sexual_harassment", "mr"),
        ("My boss is bullying me and threatening workplace harassment after I complained.", "workplace_harassment", "en"),
        ("Denied water service because of caste discrimination and slurs.", "discrimination", "en"),
        ("Neighbor physically attacked me and beat me outside the office.", "physical_abuse", "en"),
        ("A school teacher is hurting a minor; urgent child protection needed.", "child_protection", "en"),
        ("Husband is drunk and violent, dowry harassment, afraid to go home.", "domestic_abuse", "en"),
        ("Unknown number sending morphed photo and online blackmail.", "cyber_harassment", "en"),
        ("He gave a death threat and warned not to complain.", "threats_intimidation", "en"),
        ("Clerk demanded bribe money under the table to sign the certificate.", "corruption_abuse_of_authority", "en"),
        ("लाच मागितली आणि अधिकाराचा गैरवापर केला.", "corruption_abuse_of_authority", "mr"),
        ("Police refused to file FIR for a human rights violation; need confidential legal help.", "other_sensitive_legal", "en"),
    ],
)
def test_all_sensitive_concern_classes_multilingual(
    text: str, expected_label: str, lang: str
) -> None:
    decision = evaluate_nyaya_routing(text, language=lang)
    assert expected_label in decision.classification.concern_labels
    assert decision.routing_track == "SENSITIVE_LEGAL"
    assert decision.automation_tier == "TIER_3_PROTECTED"
    assert decision.enters_legal_workflow is True
    assert decision.requires_confidential_review is True
    assert decision.classification.determines_guilt is False
    assert decision.classification.determines_legal_liability is False
    assert decision.classification.output_label == "REPORTED_CONCERN_IDENTIFICATION_ONLY"
    assert len(ALL_SENSITIVE_CONCERN_LABELS) == 10


def test_mixed_language_and_multi_label_detection() -> None:
    text = (
        "Office boss rishwat mang raha hai aur dhamki de raha hai; "
        "also workplace harassment and threatening messages from unknown number."
    )
    decision = evaluate_nyaya_routing(text, language="hi")
    labels = set(decision.classification.concern_labels)
    assert "corruption_abuse_of_authority" in labels
    assert "threats_intimidation" in labels
    assert "workplace_harassment" in labels
    assert "cyber_harassment" in labels
    assert decision.routing_track == "SENSITIVE_LEGAL"


# ---------------------------------------------------------------------------
# 2. Ordinary vs. Critical Municipal (must NOT enter legal workflow)
# ---------------------------------------------------------------------------

def test_ordinary_municipal_grievance_stays_ordinary() -> None:
    decision = evaluate_nyaya_routing(
        "The garbage collection truck did not come to our street today.",
        auto_resolution_allowed=True,
    )
    assert decision.routing_track == "ORDINARY_MUNICIPAL"
    assert decision.automation_tier == "TIER_1_AUTONOMOUS"
    assert decision.enters_legal_workflow is False
    assert decision.contractor_allowed is True
    assert decision.work_order_allowed is True
    assert decision.public_feed_visible is True
    assert decision.auto_close_allowed is True


def test_critical_municipal_electrical_fault_stays_municipal_tier3() -> None:
    decision = evaluate_nyaya_routing(
        "Dangerous live wire electrical fault sparking on the main road near school.",
        category_priority="CRITICAL",
        auto_resolution_allowed=False,
    )
    assert decision.automation_tier == "TIER_3_PROTECTED"
    assert decision.routing_track == "PROTECTED_MUNICIPAL"
    assert decision.enters_legal_workflow is False
    assert decision.requires_confidential_review is False
    assert decision.contractor_allowed is True
    assert decision.auto_close_allowed is False


# ---------------------------------------------------------------------------
# 3. Ambiguous complaints & AI provider failures / malformed outputs
# ---------------------------------------------------------------------------

def test_ambiguous_distress_routes_to_confidential_review() -> None:
    decision = evaluate_nyaya_routing(
        "I am afraid to explain openly and cannot say the name of someone powerful here.",
    )
    assert decision.routing_track == "UNCERTAIN_CONFIDENTIAL_REVIEW"
    assert decision.automation_tier == "TIER_3_PROTECTED"
    assert decision.enters_legal_workflow is True
    assert decision.auto_close_allowed is False
    assert decision.contractor_allowed is False


def test_ai_provider_failure_fails_closed_to_confidential_review() -> None:
    def broken_ai(_text: str, _lang: str) -> dict:
        raise TimeoutError("Provider timed out")

    clf = HybridSensitiveClassifier(ai_classifier=broken_ai, model_id="mock-timeout")
    decision = evaluate_nyaya_routing(
        "Something serious happened at my office yesterday.",
        classifier=clf,
    )
    assert decision.classification.ai_failed_or_malformed is True
    assert decision.classification.classifier_source == "fail_closed_fallback"
    assert decision.routing_track == "UNCERTAIN_CONFIDENTIAL_REVIEW"
    assert decision.enters_legal_workflow is True
    assert decision.auto_close_allowed is False


def test_ai_malformed_response_is_rejected_safely() -> None:
    def malformed_ai(_text: str, _lang: str) -> dict:
        return {"concern_labels": ["not_a_real_label"], "confidence": "very_high"}

    clf = HybridSensitiveClassifier(ai_classifier=malformed_ai, model_id="mock-bad")
    result = clf.classify("My manager demanded a bribe under the table.")
    assert result.ai_failed_or_malformed is True
    # Deterministic rule match MUST survive malformed AI output
    assert "corruption_abuse_of_authority" in result.concern_labels
    assert result.is_sensitive_legal is True


# ---------------------------------------------------------------------------
# 4. Security isolation, authorization, and redaction
# ---------------------------------------------------------------------------

def test_all_automation_and_isolation_restrictions() -> None:
    protected = {"nyaya_protected_case": True, "nyaya_routing_track": "SENSITIVE_LEGAL"}
    assert assert_contractor_dispatch_allowed(protected) is False
    assert assert_work_order_allowed(protected) is False
    assert assert_public_feed_visible(protected) is False
    assert assert_auto_duplicate_link_allowed(protected) is False
    assert assert_citizen_voting_allowed(protected) is False
    assert assert_auto_close_allowed(protected) is False
    assert assert_external_comms_allowed(protected, authorized_nyaya_actor=False) is False
    assert assert_external_comms_allowed(protected, authorized_nyaya_actor=True) is True


def test_ordinary_officer_and_admin_cannot_access_protected_case() -> None:
    owner = uuid.uuid4()
    other_citizen = uuid.uuid4()
    officer = uuid.uuid4()
    admin = uuid.uuid4()
    specialist = uuid.uuid4()

    assert can_access_protected_case(actor_user_id=owner, actor_role="citizen", case_owner_id=owner) is True
    assert can_access_protected_case(actor_user_id=other_citizen, actor_role="citizen", case_owner_id=owner) is False
    assert can_access_protected_case(actor_user_id=officer, actor_role="officer", case_owner_id=owner) is False
    assert can_access_protected_case(actor_user_id=admin, actor_role="admin", case_owner_id=owner) is False
    assert can_access_protected_case(
        actor_user_id=specialist,
        actor_role="officer",
        case_owner_id=owner,
        is_nyaya_specialist=True,
    ) is True


def test_redaction_strips_pii_raw_text_and_gps() -> None:
    sample = {
        "tracking_ref": "NY-2026-ABCD1234",
        "complaint_text": "Call me at 9876543210 or victim@example.com",
        "citizen_email": "victim@example.com",
        "latitude": 19.1383,
        "longitude": 77.3210,
        "nested": {"note": "Contact +919876543210"},
    }
    redacted = redact_nyaya_payload(sample)
    assert redacted["tracking_ref"] == "NY-2026-ABCD1234"
    assert redacted["complaint_text"] == "[REDACTED]"
    assert redacted["citizen_email"] == "[REDACTED]"
    assert redacted["latitude"] == "[REDACTED]"
    assert redacted["longitude"] == "[REDACTED]"
    assert "9876543210" not in redacted["nested"]["note"]


# ---------------------------------------------------------------------------
# 5. Durable intake, idempotency, concurrency, no photo/GPS, API auth & flag
# ---------------------------------------------------------------------------

def test_idempotent_and_concurrent_intake_no_photo_or_gps_required() -> None:
    svc = NyayaProtectedCaseService()
    owner = uuid.uuid4()
    req = ProtectedIntakeRequest(
        complaint_text="Domestic abuse and threat to hurt me right now, please help.",
        preferred_language="en",
        photo_provided=False,
        gps_provided=False,
        idempotency_key="idem-key-12345678",
    )

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: svc.submit_protected_intake(citizen_user_id=owner, payload=req), range(6)))

    unique_refs = {r.tracking_ref for r in results}
    assert len(unique_refs) == 1
    case = results[0]
    assert case.tracking_ref.startswith("NY-")
    assert case.photo_required is False
    assert case.gps_required is False
    assert case.auto_close_allowed is False
    assert case.urgent_escalation_required is True
    assert case.lifecycle_state == "URGENT_HUMAN_ESCALATION"
    assert len(case.status_history) == 3
    assert len(svc.list_queue_entries()) == 1
    assert len(svc.list_queue_handoff_events()) == 1


def test_feature_flag_disabled_fails_closed_with_503() -> None:
    actor = AuthenticatedCitizen(user_id=uuid.uuid4(), email="citizen@example.com")
    client = _build_test_client(enabled=False, actor=actor)
    health = client.get("/api/v1/nyaya/health")
    assert health.status_code == 200
    assert health.json()["intake_enabled"] is False

    resp = client.post(
        "/api/v1/nyaya/intake",
        json={"complaint_text": "Confidential threat report."},
    )
    assert resp.status_code == 503
    assert resp.json()["detail"]["error_code"] == "NYAYA_MODULE_DISABLED"


def test_api_blocks_unauthorized_read_by_other_user() -> None:
    owner = AuthenticatedCitizen(user_id=uuid.uuid4(), email="owner@example.com")
    intruder = AuthenticatedCitizen(user_id=uuid.uuid4(), email="other@example.com")
    svc = NyayaProtectedCaseService()

    owner_client = _build_test_client(enabled=True, actor=owner, svc=svc)
    created = owner_client.post(
        "/api/v1/nyaya/intake",
        json={"complaint_text": "Workplace harassment and threats from manager."},
    )
    assert created.status_code == 201
    ref = created.json()["tracking_ref"]

    # Owner can view their own protected case
    assert owner_client.get(f"/api/v1/nyaya/my-cases/{ref}").status_code == 200

    # Other citizen / ordinary staff gets 403
    intruder_client = _build_test_client(enabled=True, actor=intruder, svc=svc)
    assert intruder_client.get(f"/api/v1/nyaya/my-cases/{ref}").status_code == 403
