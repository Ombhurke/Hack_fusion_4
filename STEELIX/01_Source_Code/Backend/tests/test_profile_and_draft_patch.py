"""Targeted tests for citizen profile completion, OTP fail-closed behavior,
scoped draft patching, migration rollback safety, and observability redaction.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import psycopg
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.core.arize_tracing import _resolve_arize_config
from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings, get_settings
from app.core.langfuse_tracing import _resolve_config as _resolve_langfuse_config
from app.core.langfuse_tracing import redact_for_langfuse, redact_text
from app.core.langsmith_tracing import _resolve_langsmith_config
from app.features.ai_support.config import AiSupportSettings
from app.features.ai_support.router import patch_support_session_draft
from app.features.ai_support.schemas import (
    ConversationState,
    CreateSupportSessionRequest,
    DraftEditableFieldsPatch,
    DraftFieldPatchRequest,
    GrievanceDraftProgressState,
)
from app.features.ai_support.session_manager import (
    InMemorySupportSessionRepository,
    SupportSessionManager,
)
from app.schemas.citizen import (
    RequestContactVerificationPayload,
    UpdateCitizenProfileRequest,
)
from app.services.citizen_service import (
    assert_citizen_submission_eligible,
    evaluate_profile_completion,
    is_phone_verification_required_for_user,
)
from app.services.contact_verification_service import (
    get_phone_otp_availability,
    request_contact_verification,
)


def test_evaluate_profile_completion_separates_email_and_phone() -> None:
    jur_id = uuid.uuid4()
    dist_id = uuid.uuid4()
    fields_ok, profile_complete, eligible_opt, missing = evaluate_profile_completion(
        display_name="Aarav Deshmukh",
        email_verified=True,
        phone_verified=False,
        verified_phone_e164=None,
        contact_phone="+919876543210",
        country_code="IN",
        home_state_name="Maharashtra",
        home_district_name="Pune",
        home_district_jurisdiction_id=dist_id,
        home_jurisdiction_id=jur_id,
        home_locality="Kothrud",
        home_postal_code="411038",
        require_phone_verification=False,
    )
    assert fields_ok is True
    assert profile_complete is True
    assert eligible_opt is True
    assert missing == ["phone_verification"]

    fields_ok_req, profile_complete_req, eligible_req, missing_req = evaluate_profile_completion(
        display_name="Aarav Deshmukh",
        email_verified=True,
        phone_verified=False,
        verified_phone_e164=None,
        contact_phone="+919876543210",
        country_code="IN",
        home_state_name="Maharashtra",
        home_district_name="Pune",
        home_district_jurisdiction_id=dist_id,
        home_jurisdiction_id=jur_id,
        home_locality="Kothrud",
        home_postal_code="411038",
        require_phone_verification=True,
    )
    assert fields_ok_req is True
    assert profile_complete_req is True
    assert eligible_req is False
    assert missing_req == ["phone_verification"]

    fields_ok2, profile_complete2, eligible2, missing2 = evaluate_profile_completion(
        display_name="Aarav Deshmukh",
        email_verified=True,
        phone_verified=True,
        verified_phone_e164="+919876543210",
        contact_phone="+919876543210",
        country_code="IN",
        home_state_name="Maharashtra",
        home_district_name="Pune",
        home_district_jurisdiction_id=dist_id,
        home_jurisdiction_id=jur_id,
        home_locality="Kothrud",
        home_postal_code="411038",
        require_phone_verification=True,
    )
    assert fields_ok2 is True
    assert profile_complete2 is True
    assert eligible2 is True
    assert missing2 == []


def test_staged_enrollment_rollout_policy() -> None:
    from datetime import UTC, datetime

    existing_user_at = datetime(2026, 12, 1, tzinfo=UTC)
    new_user_at = datetime(2026, 12, 29, tzinfo=UTC)

    opt_cfg = Settings(citizen_phone_verification_policy="optional", _env_file=None)
    assert is_phone_verification_required_for_user(opt_cfg, profile_created_at=existing_user_at) is False
    assert is_phone_verification_required_for_user(opt_cfg, profile_created_at=new_user_at) is False

    staged_cfg = Settings(
        citizen_phone_verification_policy="new_users_only",
        citizen_enrollment_cutoff_at="2026-12-28T00:00:00Z",
        _env_file=None,
    )
    assert is_phone_verification_required_for_user(staged_cfg, profile_created_at=existing_user_at) is False
    assert is_phone_verification_required_for_user(staged_cfg, profile_created_at=new_user_at) is True

    strict_cfg = Settings(citizen_phone_verification_policy="required", _env_file=None)
    assert is_phone_verification_required_for_user(strict_cfg, profile_created_at=existing_user_at) is True
    assert is_phone_verification_required_for_user(strict_cfg, profile_created_at=new_user_at) is True


def test_twilio_verify_fails_closed_without_spending_credits() -> None:
    missing_cfg = Settings(
        phone_otp_enabled=True,
        phone_otp_send_enabled=True,
        phone_otp_provider="twilio_verify",
        _env_file=None,
    )
    avail_missing = get_phone_otp_availability(missing_cfg)
    assert avail_missing.available is False
    assert "TWILIO_ACCOUNT_SID" in (avail_missing.reason or "")

    latch_off_cfg = Settings(
        phone_otp_enabled=True,
        phone_otp_send_enabled=False,
        phone_otp_provider="twilio_verify",
        twilio_account_sid="AC_test_dummy",
        twilio_auth_token="tok_test_dummy",
        twilio_verify_service_sid="VA_test_dummy",
        _env_file=None,
    )
    avail_latched = get_phone_otp_availability(latch_off_cfg)
    assert avail_latched.available is False
    assert "PHONE_OTP_SEND_ENABLED=false" in (avail_latched.reason or "")


def test_update_profile_request_forbids_spoofed_verification_flags() -> None:
    for forbidden_key in (
        "email_verified",
        "phone_verified",
        "verified_phone_e164",
        "identity_verification_level",
        "profile_complete",
    ):
        with pytest.raises(ValidationError):
            UpdateCitizenProfileRequest.model_validate(
                {
                    "display_name": "Meera Kulkarni",
                    "preferred_language": "mr",
                    forbidden_key: True,
                }
            )


def test_phone_otp_fails_closed_when_provider_unconfigured() -> None:
    cfg = Settings(phone_otp_enabled=False, phone_otp_provider="unavailable", _env_file=None)
    avail = get_phone_otp_availability(cfg)
    assert avail.available is False
    assert avail.provider == "unavailable"

    citizen = AuthenticatedCitizen(user_id=uuid.uuid4(), email="citizen@example.test")
    with pytest.raises(HTTPException) as exc_info:
        request_contact_verification(
            citizen,
            RequestContactVerificationPayload(channel="phone", target_value="+919876543210"),
            cfg,
        )
    assert exc_info.value.status_code == 503
    assert exc_info.value.detail["code"] == "OTP_PROVIDER_UNAVAILABLE"


def test_scoped_draft_patch_preserves_siblings_and_enforces_version_and_confirmation() -> None:
    repo = InMemorySupportSessionRepository()
    mgr = SupportSessionManager(repo, AiSupportSettings(_env_file=None))
    citizen = AuthenticatedCitizen(user_id=uuid.uuid4(), email="owner@example.test")
    created = mgr.create_session(CreateSupportSessionRequest(preferred_language="en"), citizen=citizen)
    rec = mgr.load_owned_session(created.session_id, citizen=citizen, anon_token=None)

    draft_a = GrievanceDraftProgressState(
        draft_id="drf_water",
        version=2,
        label="Low water pressure",
        active=True,
        stage="ready_to_prefill",
        lifecycle_stage="ready_to_review",
        category_id="C001",
        category_name="Water Supply",
        jurisdiction_id="jur_1",
        taluka_name="Haveli",
        locality="Kothrud",
        location_source="live_gps_confirmed",
        location_confirmed=True,
        latitude=18.5074,
        longitude=73.8077,
        attachment_ids=["att_1"],
        known_facts={"title": "Low water pressure", "description": "No water pressure since two days."},
    )
    draft_b = GrievanceDraftProgressState(
        draft_id="drf_road",
        version=1,
        label="Pothole near station",
        active=False,
        stage="gathering_info",
        lifecycle_stage="suspended",
        category_id="C005",
        category_name="Roads",
        locality="Shivajinagar",
    )
    state = ConversationState(
        active_task="grievance_drafting",
        active_draft_id="drf_water",
        draft_state=draft_a,
        drafts={"drf_water": draft_a, "drf_road": draft_b},
        draft_order=["drf_water", "drf_road"],
    )
    mgr.append_turn_messages(rec, new_messages=[], updated_state=state, preferred_language="en")

    # 1. Stale version rejected with 409
    with pytest.raises(HTTPException) as conflict_exc:
        patch_support_session_draft(
            session_id=created.session_id,
            draft_id="drf_water",
            payload=DraftFieldPatchRequest(
                expected_version=1,
                source="sahayak_instruction",
                fields=DraftEditableFieldsPatch(title="Updated title"),
            ),
            citizen=citizen,
            x_support_session_token=None,
            sessions=mgr,
        )
    assert conflict_exc.value.status_code == 409
    assert conflict_exc.value.detail["code"] == "DRAFT_VERSION_CONFLICT"

    # 2. Selective title-only patch preserves locality, GPS, attachments, and sibling draft
    res_title = patch_support_session_draft(
        session_id=created.session_id,
        draft_id="drf_water",
        payload=DraftFieldPatchRequest(
            expected_version=2,
            source="sahayak_instruction",
            fields=DraftEditableFieldsPatch(title="Morning water pressure drop"),
        ),
        citizen=citizen,
        x_support_session_token=None,
        sessions=mgr,
    )
    assert res_title.applied is True
    assert res_title.draft_version == 3
    assert res_title.changed_fields == ["title"]
    assert res_title.draft_state.locality == "Kothrud"
    assert res_title.draft_state.latitude == 18.5074
    assert res_title.draft_state.attachment_ids == ["att_1"]

    reloaded = mgr.load_owned_session(created.session_id, citizen=citizen, anon_token=None)
    assert reloaded.conversation_state.drafts["drf_road"].locality == "Shivajinagar"

    # 3. Locality change without confirmation asks for confirmation without mutating
    res_confirm = patch_support_session_draft(
        session_id=created.session_id,
        draft_id="drf_water",
        payload=DraftFieldPatchRequest(
            expected_version=3,
            source="sahayak_instruction",
            fields=DraftEditableFieldsPatch(locality="Warje"),
            confirm_sensitive_change=False,
        ),
        citizen=citizen,
        x_support_session_token=None,
        sessions=mgr,
    )
    assert res_confirm.applied is False
    assert res_confirm.requires_confirmation is True
    assert res_confirm.draft_state.locality == "Kothrud"

    # 4. Confirmed locality change invalidates old GPS pin from prior locality
    res_loc = patch_support_session_draft(
        session_id=created.session_id,
        draft_id="drf_water",
        payload=DraftFieldPatchRequest(
            expected_version=3,
            source="sahayak_instruction",
            fields=DraftEditableFieldsPatch(locality="Warje"),
            confirm_sensitive_change=True,
        ),
        citizen=citizen,
        x_support_session_token=None,
        sessions=mgr,
    )
    assert res_loc.applied is True
    assert res_loc.draft_version == 4
    assert res_loc.draft_state.locality == "Warje"
    assert res_loc.draft_state.location_confirmed is False
    assert res_loc.draft_state.latitude is None

    # 5. Submitted draft is strictly immutable
    submitted = res_loc.draft_state.model_copy(
        update={"lifecycle_stage": "submitted", "submission_ref": "LS-2026-ABCDEF12"}
    )
    mgr.append_turn_messages(
        reloaded,
        new_messages=[],
        updated_state=reloaded.conversation_state.model_copy(
            update={"drafts": {**reloaded.conversation_state.drafts, "drf_water": submitted}}
        ),
        preferred_language="en",
    )
    with pytest.raises(HTTPException) as immut_exc:
        patch_support_session_draft(
            session_id=created.session_id,
            draft_id="drf_water",
            payload=DraftFieldPatchRequest(
                expected_version=4,
                source="manual_form",
                fields=DraftEditableFieldsPatch(title="Should fail"),
            ),
            citizen=citizen,
            x_support_session_token=None,
            sessions=mgr,
        )
    assert immut_exc.value.status_code == 409
    assert immut_exc.value.detail["code"] == "DRAFT_IMMUTABLE_SUBMITTED"


def test_observability_is_opt_in_and_redacts_pii_and_secrets() -> None:
    test_cfg = Settings(app_env="test", _env_file=None)
    assert _resolve_langfuse_config(test_cfg)[0] is False
    assert _resolve_arize_config(test_cfg)[0] is False
    assert _resolve_langsmith_config(test_cfg)[0] is False

    sample = (
        "Contact citizen@example.com or +919876543210 at 18.52040, 73.85670 "
        "with Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    )
    scrubbed = redact_text(sample)
    assert "citizen@example.com" not in scrubbed
    assert "9876543210" not in scrubbed
    assert "18.52040" not in scrubbed
    assert "eyJhbGciOi" not in scrubbed

    nested = redact_for_langfuse(
        {"email": "a@b.com", "access_token": "secret", "latitude": 18.5, "safe": "ok"}
    )
    assert nested["email"] == "[redacted-field]"
    assert nested["access_token"] == "[redacted-field]"
    assert nested["latitude"] == "[redacted-field]"
    assert nested["safe"] == "ok"


def test_profile_migration_rehearsal_and_tamper_protection() -> None:
    settings = get_settings()
    db_url = settings.supabase_migration_database_url or settings.database_url
    if not db_url:
        pytest.skip("No database URL configured for migration rehearsal.")

    mig_dir = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
    pending_files = [
        "20261227000500_durable_agent_memory_and_provider_budgets.sql",
        "20261228000400_v4_atomic_ownership_prevent_duplicate_legacy_dispatch.sql",
        "20261228000500_citizen_profile_onboarding_and_verification.sql",
    ]

    with psycopg.connect(db_url, autocommit=False) as conn:
        try:
            conn.execute("SET LOCAL lock_timeout = '5s'")
            for fname in pending_files:
                raw = (mig_dir / fname).read_text(encoding="utf-8")
                body = raw.replace("BEGIN;", "", 1)
                if body.rstrip().endswith("COMMIT;"):
                    body = body.rstrip()[: -len("COMMIT;")]
                conn.execute(body)

            summary = conn.execute(
                """
                SELECT count(*),
                       count(*) FILTER (WHERE phone_verified),
                       count(*) FILTER (WHERE profile_complete),
                       count(*) FILTER (WHERE profile_fields_complete)
                FROM app.user_profiles
                """
            ).fetchone()
            assert summary is not None
            # No phone number is verified in auth.users, so zero rows may be auto-verified.
            assert summary[1] == 0

            sample_user = conn.execute("SELECT id FROM app.user_profiles LIMIT 1").fetchone()
            assert sample_user is not None
            uid = sample_user[0]

            # Strict policy gate rejects incomplete profile
            strict_cfg = Settings(citizen_phone_verification_policy="required", _env_file=None)
            with pytest.raises(HTTPException) as elig_exc:
                assert_citizen_submission_eligible(conn, uid, strict_cfg)
            assert elig_exc.value.status_code == 403
            assert elig_exc.value.detail["code"] in {
                "PROFILE_INCOMPLETE",
                "PHONE_VERIFICATION_REQUIRED",
            }
        finally:
            conn.rollback()
