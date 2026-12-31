"""Tests for DB-driven dynamic recipient resolution, pull-based dispatch & Phase 1 migration."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.features.communications.postgres_repository import (
    _ACK_TO_LIVE_ASSIGNMENT_STATUS,
    _LIVE_ASSIGNMENT_TO_ACK,
)
from app.features.communications.recipient_resolver import (
    ContactSnapshot,
    ResolvedDispatchDecision,
    _check_contact_channel,
    _generic_sensitive_summary,
    check_notification_consent_status,
    mask_contact_value,
)
from app.features.communications.router import get_communication_service
from app.features.communications.service import CommunicationOrchestrationService
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "app_env": "test",
        "database_url": None,
        "communications_internal_token": "test-internal-token-123456",
        "communications_action_token_secret": "test-action-secret-1234567890",
        "worker_contact_tz": "Asia/Kolkata",
        "worker_contact_start_hour": 8,
        "worker_contact_end_hour": 20,
        "public_api_base_url": "https://api.loksuno.test",
    }
    base.update(overrides)
    return Settings(**base)


def _contact(**overrides: Any) -> ContactSnapshot:
    base: dict[str, Any] = {
        "user_id": uuid.uuid4(),
        "display_name": "Asha Citizen",
        "email": "asha@example.test",
        "email_verified": True,
        "phone_e164": "+919876543210",
        "phone_verified": True,
        "whatsapp_e164": "+919876543210",
        "whatsapp_verified": True,
        "whatsapp_opt_in": True,
        "whatsapp_opted_out_at": None,
        "preferred_language": "mr",
        "milestone_events_enabled": True,
        "verification_requests_enabled": True,
        "email_suppressed": False,
    }
    base.update(overrides)
    return ContactSnapshot(**base)


def test_mask_contact_value_redacts_pii() -> None:
    assert mask_contact_value("citizen.name@domain.gov.in") == "ci***@domain.gov.in"
    assert mask_contact_value("+919876543210") == "***3210"
    assert mask_contact_value(None) == "[none]"


def test_channel_verification_opt_in_suppression_and_voice_guards() -> None:
    s = _settings()
    ist_day = datetime(2026, 12, 29, 6, 0, tzinfo=UTC)  # 11:30 IST
    ist_night = datetime(2026, 12, 29, 18, 0, tzinfo=UTC)  # 23:30 IST

    # Citizen email: verified OK, unverified blocked for milestone, allowed for verification
    ok, reason, _, email, _ = _check_contact_channel(
        _contact(),
        audience="citizen",
        channel="email",
        event_kind="milestone",
        settings=s,
        at_time=ist_day,
    )
    assert ok and reason is None and email == "asha@example.test"

    ok, reason, _, _, _ = _check_contact_channel(
        _contact(email_verified=False),
        audience="citizen",
        channel="email",
        event_kind="milestone",
        settings=s,
        at_time=ist_day,
    )
    assert not ok and reason == "BLOCKED_UNVERIFIED_CONTACT"

    ok, reason, _, _, _ = _check_contact_channel(
        _contact(email_verified=False),
        audience="citizen",
        channel="email",
        event_kind="verification",
        settings=s,
        at_time=ist_day,
    )
    assert ok and reason is None

    ok, reason, _, _, _ = _check_contact_channel(
        _contact(email_suppressed=True),
        audience="citizen",
        channel="email",
        event_kind="milestone",
        settings=s,
        at_time=ist_day,
    )
    assert not ok and reason == "BLOCKED_SUPPRESSED"

    # Citizen WhatsApp: requires verified + opted in + not opted out + milestone enabled
    ok, reason, _, _, _ = _check_contact_channel(
        _contact(whatsapp_verified=False),
        audience="citizen",
        channel="whatsapp",
        event_kind="milestone",
        settings=s,
        at_time=ist_day,
    )
    assert not ok and reason == "BLOCKED_UNVERIFIED_CONTACT"

    ok, reason, _, _, _ = _check_contact_channel(
        _contact(whatsapp_opt_in=False),
        audience="citizen",
        channel="whatsapp",
        event_kind="milestone",
        settings=s,
        at_time=ist_day,
    )
    assert not ok and reason == "BLOCKED_OPT_OUT"

    ok, reason, _, _, _ = _check_contact_channel(
        _contact(whatsapp_opted_out_at=ist_day),
        audience="citizen",
        channel="whatsapp",
        event_kind="milestone",
        settings=s,
        at_time=ist_day,
    )
    assert not ok and reason == "BLOCKED_OPT_OUT"

    ok, reason, _, _, _ = _check_contact_channel(
        _contact(milestone_events_enabled=False),
        audience="citizen",
        channel="whatsapp",
        event_kind="milestone",
        settings=s,
        at_time=ist_day,
    )
    assert not ok and reason == "BLOCKED_OPT_OUT"

    # Citizen automated voice call is strictly forbidden even during daytime
    ok, reason, _, _, _ = _check_contact_channel(
        _contact(),
        audience="citizen",
        channel="voice_call",
        event_kind="milestone",
        settings=s,
        at_time=ist_day,
    )
    assert not ok and reason == "CITIZEN_VOICE_FORBIDDEN"

    # Contractor/officer voice call respects Asia/Kolkata calling hours
    ok, reason, _, _, phone = _check_contact_channel(
        _contact(),
        audience="contractor",
        channel="voice_call",
        event_kind="operational",
        settings=s,
        at_time=ist_day,
    )
    assert ok and reason is None and phone == "+919876543210"

    ok, reason, _, _, _ = _check_contact_channel(
        _contact(),
        audience="contractor",
        channel="voice_call",
        event_kind="operational",
        settings=s,
        at_time=ist_night,
    )
    assert not ok and reason == "OUTSIDE_CONTACT_HOURS"


def test_sensitive_summary_is_generic_trilingual() -> None:
    for lang in ("en", "hi", "mr"):
        msg = _generic_sensitive_summary("LS-2026-999", lang)  # type: ignore[arg-type]
        assert "LS-2026-999" in msg


def test_notification_consent_fail_closed_and_verification_bypass() -> None:
    assert check_notification_consent_status("GRANTED", event_kind="milestone") == (
        True,
        None,
        None,
    )
    ok, reason, _ = check_notification_consent_status("REVOKED", event_kind="milestone")
    assert not ok and reason == "BLOCKED_CONSENT_REVOKED"
    ok, reason, _ = check_notification_consent_status(None, event_kind="milestone")
    assert not ok and reason == "BLOCKED_CONSENT_MISSING"
    ok, reason, _ = check_notification_consent_status("PENDING", event_kind="operational")
    assert not ok and reason == "BLOCKED_CONSENT_MISSING"
    # Verification emails/challenges remain permitted regardless of optional milestone consent
    assert check_notification_consent_status("REVOKED", event_kind="verification") == (
        True,
        None,
        None,
    )
    assert check_notification_consent_status(None, event_kind="verification") == (
        True,
        None,
        None,
    )


def test_resolve_dispatch_endpoint_forbids_caller_contact_fields_and_fails_closed() -> None:
    s = _settings()
    app = create_app(settings=s)
    client = TestClient(app)
    hdr = {"Authorization": f"Bearer {s.communications_internal_token}"}

    # Unauthenticated rejected
    assert (
        client.post(
            "/internal/communications/resolve-dispatch",
            json={"audience": "citizen", "channel": "email", "grievance_id": str(uuid.uuid4())},
        ).status_code
        == 401
    )

    # Caller trying to inject recipient email/phone MUST be rejected (422 extra=forbid)
    spoof = client.post(
        "/internal/communications/resolve-dispatch",
        headers=hdr,
        json={
            "audience": "citizen",
            "channel": "email",
            "grievance_id": str(uuid.uuid4()),
            "email": "attacker@example.test",
        },
    )
    assert spoof.status_code == 422

    # Unconfigured DB fails closed (never invents fake recipient)
    closed = client.post(
        "/internal/communications/resolve-dispatch",
        headers=hdr,
        json={"audience": "citizen", "channel": "email", "grievance_id": str(uuid.uuid4())},
    )
    assert closed.status_code == 200
    assert closed.json()["allowed"] is False
    assert closed.json()["skip_reason"] == "BLOCKED_RESOLVER_UNCONFIGURED"

    # Authorized contractor resolution attaches signed expiring action links
    class _FakeResolver:
        def resolve_citizen(self, **_kw: Any) -> ResolvedDispatchDecision:
            raise AssertionError("not expected")

        def resolve_officer(self, **_kw: Any) -> ResolvedDispatchDecision:
            raise AssertionError("not expected")

        def resolve_field_delegate(self, **_kw: Any) -> ResolvedDispatchDecision:
            raise AssertionError("not expected")

        def resolve_contractor(self, **_kw: Any) -> ResolvedDispatchDecision:
            return ResolvedDispatchDecision(
                allowed=True,
                audience="contractor",
                channel="email",
                recipient_id="FC-101",
                recipient_name="Field Team A",
                recipient_email="team-a@gov.test",
                grievance_id="GRV-101",
                tracking_ref="LS-2026-101",
                assignment_id="CA-101",
                work_order_number="WO-101",
                safe_subject="New Work Assignment – Confirmation Required",
                safe_summary="Inspect water valve",
            )

    svc = CommunicationOrchestrationService(s, resolver=_FakeResolver())
    app.dependency_overrides[get_communication_service] = lambda: svc
    ok = client.post(
        "/internal/communications/resolve-dispatch",
        headers=hdr,
        json={
            "audience": "contractor",
            "channel": "email",
            "contractor_assignment_id": str(uuid.uuid4()),
        },
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["allowed"] is True
    assert set(body["action_links"].keys()) == {"accept", "decline", "clarify"}


def test_live_schema_status_mappings_complete() -> None:
    assert _ACK_TO_LIVE_ASSIGNMENT_STATUS["ACCEPTED"] == "ACCEPTED"
    assert _ACK_TO_LIVE_ASSIGNMENT_STATUS["DECLINED"] == "REJECTED"
    assert _ACK_TO_LIVE_ASSIGNMENT_STATUS["NO_RESPONSE"] == "EXPIRED"
    assert _LIVE_ASSIGNMENT_TO_ACK["PENDING_CONFIRMATION"] == "PENDING"
    assert _LIVE_ASSIGNMENT_TO_ACK["REJECTED"] == "DECLINED"


def test_hardened_migration_and_no_local_workflow_fallbacks() -> None:
    retired_dup = (
        REPO_ROOT / "supabase/migrations/20261228000100_n8n_communication_orchestration.sql"
    )
    colliding = (
        REPO_ROOT
        / "supabase/migrations/20261229000100_production_comms_rls_and_outbox_hardening.sql"
    )
    mig_1a = (
        REPO_ROOT
        / "supabase/migrations/20261229000200_production_comms_rls_and_outbox_hardening.sql"
    )
    mig_1b = REPO_ROOT / "supabase/migrations/20261229000300_force_rls_live_tables_hardening.sql"
    assert not retired_dup.exists(), "Duplicate migration 20261228000100 must stay retired"
    assert not colliding.exists(), "Colliding version 20261229000100 must not remain in migrations"
    sql_1a = mig_1a.read_text(encoding="utf-8")
    sql_1b = mig_1b.read_text(encoding="utf-8")
    assert "CREATE TABLE" not in sql_1a.upper()
    assert "CREATE TABLE" not in sql_1b.upper()
    assert "app.department_mailbox_secrets" in sql_1a
    assert "app.department_mailbox_oauth_states" in sql_1a
    assert "FORCE ROW LEVEL SECURITY" in sql_1a
    assert "app.resolve_notification_contact" in sql_1a
    assert "outbox_events_worker_access" in sql_1a
    assert "consent_records_worker_select" in sql_1a
    assert "app.contractor_assignments" in sql_1b
    assert "app.work_orders" in sql_1b
    assert "app.citizen_contact_verifications" in sql_1b

    for wf in (REPO_ROOT / "n8n" / "workflows").glob("*.json"):
        raw = wf.read_text(encoding="utf-8")
        assert "no-reply@loksuno.local" not in raw, f"Hardcoded .local sender left in {wf.name}"
        assert "ops-alerts@loksuno.local" not in raw, f"Hardcoded .local alert left in {wf.name}"
