"""Offline tests for policy-authorized autonomous V4 execution, channel preference, and strict closure."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.config import Settings
from app.features.department_ai.email_outbound_service import _EmailOutboundMixin
from app.features.v4_investigation.autonomous_execution import (
    build_autonomous_inspection_email,
    evaluate_autonomous_closure_decision,
    evaluate_autonomous_execution_eligibility,
    select_autonomous_dispatch_channel,
)
from app.features.v4_workspace.reply_lifecycle import _next_states_for_category


def test_eligibility_allows_routine_coordination_and_blocks_protected_cases() -> None:
    # Routine C004 with verified coordination contact (no contract authority table rows!)
    ok = evaluate_autonomous_execution_eligibility(
        priority="MEDIUM",
        category_priority="MEDIUM",
        is_sensitive=False,
        category_sensitive=False,
        identity_hiding=False,
        category_identity_hiding=False,
        local_require_review=False,
        active_policy_version="V4",
        jurisdiction_id=str(uuid.uuid4()),
        eligible_officer_id=str(uuid.uuid4()),
        has_verified_coordination_contact=True,
        has_verified_contract_authority=False,
        auto_resolution_allowed=True,
        evidence_mode="officer_note",
    )
    assert ok.eligible is True
    assert ok.authority_kind == "INSPECTION_COORDINATION"
    assert ok.contract_authority_verified is False
    assert ok.blockers == []

    # Every protected condition must keep the case in human review!
    blocked_cases = [
        dict(priority="CRITICAL"),
        dict(category_priority="CRITICAL"),
        dict(is_sensitive=True),
        dict(category_sensitive=True),
        dict(identity_hiding=True),
        dict(category_identity_hiding=True),
        dict(local_require_review=True),
        dict(active_policy_version=None),
        dict(jurisdiction_id=None),
        dict(eligible_officer_id=None),
        dict(has_verified_coordination_contact=False, has_verified_contract_authority=False),
    ]
    base = dict(
        priority="MEDIUM",
        category_priority="MEDIUM",
        is_sensitive=False,
        category_sensitive=False,
        identity_hiding=False,
        category_identity_hiding=False,
        local_require_review=False,
        active_policy_version="V4",
        jurisdiction_id="jur-1",
        eligible_officer_id="off-1",
        has_verified_coordination_contact=True,
        has_verified_contract_authority=False,
    )
    for override in blocked_cases:
        res = evaluate_autonomous_execution_eligibility(**{**base, **override})
        assert res.eligible is False, override
        assert len(res.blockers) >= 1, override


def test_channel_selection_prefers_whatsapp_when_permitted_else_gmail() -> None:
    # WhatsApp disabled / opt-in unknown -> falls back cleanly to Gmail OAuth (does NOT block workflow!)
    settings_gmail = Settings(
        whatsapp_enabled=False,
        whatsapp_send_enabled=False,
        email_delivery_mode="live",
    )
    ch_gmail = select_autonomous_dispatch_channel(
        settings_gmail,
        allowed_channels=["email"],
        email="contractor@example.com",
        email_valid=True,
        mailbox_connected=True,
        whatsapp_phone="+919876543210",
        whatsapp_phone_valid=True,
        whatsapp_opt_in_status="unknown",
    )
    assert ch_gmail.channel == "email"
    assert ch_gmail.send_mode == "GMAIL_OAUTH"
    assert "whatsapp" in ch_gmail.fallback_skipped

    # WhatsApp fully authorized -> prefers WhatsApp!
    settings_wa = Settings(
        whatsapp_provider="meta_cloud",
        whatsapp_enabled=True,
        whatsapp_send_enabled=True,
        meta_whatsapp_access_token="tok_valid_123",
        whatsapp_recipient_allowlist="+919876543210",
        email_delivery_mode="live",
    )
    ch_wa = select_autonomous_dispatch_channel(
        settings_wa,
        allowed_channels=["whatsapp", "email"],
        email="contractor@example.com",
        email_valid=True,
        mailbox_connected=True,
        whatsapp_phone="+919876543210",
        whatsapp_phone_valid=True,
        whatsapp_opt_in_status="opted_in",
        whatsapp_window_open=True,
    )
    assert ch_wa.channel == "whatsapp"
    assert ch_wa.send_mode == "TWILIO_WHATSAPP"

    # Neither available -> explicit MANUAL_COPY with clear reasons
    settings_none = Settings(whatsapp_enabled=False, whatsapp_send_enabled=False, email_delivery_mode="disabled")
    ch_none = select_autonomous_dispatch_channel(
        settings_none,
        allowed_channels=["email"],
        email="contractor@example.com",
        email_valid=True,
        mailbox_connected=False,
        whatsapp_phone=None,
        whatsapp_phone_valid=False,
        whatsapp_opt_in_status="unknown",
    )
    assert ch_none.channel == "none"
    assert ch_none.send_mode == "MANUAL_COPY"


def test_inspection_email_distinguishes_coordination_from_contract_award() -> None:
    subj, body = build_autonomous_inspection_email(
        tracking_ref="LS-2026-2048C605",
        department_code="D002",
        department_name="Water Supply",
        category_id="C004",
        title="Extremely low water pressure in Waghala morning hours",
        locality="Waghala, near the main market gate",
        sla_due_at=datetime.now(tz=UTC) + timedelta(days=2),
        evidence_guidance="Pressure check note and restoration timestamp.",
        policy_version="V4",
        contract_authority_verified=False,
    )
    assert "LS-2026-2048C605" in subj
    assert "NOT a legal contract award" in body
    assert "AI_SYSTEM (V4)" in body


def test_reply_analysis_and_strict_auto_resolution_evidence_gates() -> None:
    # Unrelated / rubbish / suspicious / ambiguous replies never advance workflow!
    for eff in ("hold_no_advance",):
        fwt, wo, cur, _nxt, mode = _next_states_for_category("unrelated", has_completion_proof=False, effect_mode=eff)
        assert fwt is None and wo is None and cur is None and mode == "hold_no_advance"

    # C004 allows auto_resolution with officer_note, BUT silence / unverified claim NEVER closes!
    ok_claim_only, reason = evaluate_autonomous_closure_decision(
        priority="MEDIUM",
        is_sensitive=False,
        identity_hiding=False,
        policy_auto_resolution_allowed=True,
        evidence_mode="officer_note",
        transport_accepted=True,
        claimed_completion=True,
        file_valid=False,
        officer_note_verified=False,
        evidence_relevant=False,
        evidence_adequate=False,
        independently_verified=False,
        evidence_is_stale_or_edited=False,
        citizen_recommendation="SILENCE_NO_REPLY",
    )
    assert ok_claim_only is False
    assert reason == "EVIDENCE_INSUFFICIENT_OR_IRRELEVANT"

    # Verified note + relevant/adequate evidence + silence -> STILL blocked!
    ok_silence, reason_sil = evaluate_autonomous_closure_decision(
        priority="MEDIUM",
        is_sensitive=False,
        identity_hiding=False,
        policy_auto_resolution_allowed=True,
        evidence_mode="officer_note",
        transport_accepted=True,
        claimed_completion=True,
        file_valid=False,
        officer_note_verified=True,
        evidence_relevant=True,
        evidence_adequate=True,
        independently_verified=True,
        evidence_is_stale_or_edited=False,
        citizen_recommendation="SILENCE_NO_REPLY",
    )
    assert ok_silence is False
    assert reason_sil == "CITIZEN_VERIFICATION_INCOMPLETE_OR_DISPUTED"

    # All gates passed on C004 -> permits routine auto-resolution!
    ok_full, reason_full = evaluate_autonomous_closure_decision(
        priority="MEDIUM",
        is_sensitive=False,
        identity_hiding=False,
        policy_auto_resolution_allowed=True,
        evidence_mode="officer_note",
        transport_accepted=True,
        claimed_completion=True,
        file_valid=False,
        officer_note_verified=True,
        evidence_relevant=True,
        evidence_adequate=True,
        independently_verified=True,
        evidence_is_stale_or_edited=False,
        citizen_recommendation="ALL_YES_RECOMMEND_REVIEW",
    )
    assert ok_full is True
    assert reason_full == "ROUTINE_DIGITAL_GATES_PASSED"

    # Critical or physical repair or sensitive or local require_review -> ALWAYS human review!
    for overrides in [
        dict(priority="CRITICAL"),
        dict(is_sensitive=True),
        dict(identity_hiding=True),
        dict(local_require_review=True),
        dict(evidence_mode="photo_required", file_valid=True, officer_note_verified=False),
    ]:
        base = dict(
            priority="MEDIUM",
            is_sensitive=False,
            identity_hiding=False,
            local_require_review=False,
            policy_auto_resolution_allowed=True,
            evidence_mode="officer_note",
            transport_accepted=True,
            claimed_completion=True,
            file_valid=False,
            officer_note_verified=True,
            evidence_relevant=True,
            evidence_adequate=True,
            independently_verified=True,
            evidence_is_stale_or_edited=False,
            citizen_recommendation="ALL_YES_RECOMMEND_REVIEW",
        )
        can_close, _ = evaluate_autonomous_closure_decision(**{**base, **overrides})
        assert can_close is False, overrides


def test_policy_authorized_email_send_refuses_officer_gated_or_missing_policy() -> None:
    class _DummySvc(_EmailOutboundMixin):
        def __init__(self) -> None:
            self._settings = Settings()
            self._repo = SimpleNamespace(
                get_outbound_email_system=lambda oid: SimpleNamespace(
                    id=oid, approval_id=uuid.uuid4(), send_status="APPROVED"
                )
            )

    svc = _DummySvc()
    with pytest.raises(HTTPException) as exc1:
        svc.execute_policy_authorized_email_send(uuid.uuid4(), policy_version="")
    assert exc1.value.status_code == 409

    with pytest.raises(HTTPException) as exc2:
        svc.execute_policy_authorized_email_send(uuid.uuid4(), policy_version="V4")
    assert exc2.value.status_code == 409
    assert "Officer-gated" in str(exc2.value.detail)
