"""Comprehensive Tier 1/2/3, V4 fields, escalation & post-reply closure matrix tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.features.v4_investigation.policy_decision import (
    classify_automation_tier,
    compute_post_trigger_escalation,
    evaluate_post_reply_closure_step,
    validate_v4_intake_answers,
)

V4_FIELD_DEFS = {
    "landmark": {"type": "text", "constraint": ""},
    "affected_sites": {"type": "integer", "constraint": "1..100"},
    "recurring": {"type": "boolean", "constraint": ""},
    "impact": {"type": "enum", "constraint": "single|street|area|district"},
    "time_band": {"type": "enum", "constraint": "morning|afternoon|night"},
    "access_blocked": {"type": "boolean", "constraint": ""},
    "days_seen": {"type": "integer", "constraint": "1..365"},
    "channel": {"type": "enum", "constraint": "portal|sms|email"},
}


def test_tier_classification_never_leaks_protected_or_review_cases() -> None:
    # Routine Tier 1 case
    t1 = classify_automation_tier(priority="MEDIUM", auto_resolution_allowed=True)
    assert t1.tier == "TIER_1_AUTONOMOUS"
    assert t1.auto_dispatch_allowed is True
    assert t1.auto_close_allowed is True

    # Local taluka require_review=True demotes Tier 1 -> Tier 2
    t2_local = classify_automation_tier(
        priority="HIGH", auto_resolution_allowed=True, local_require_review=True
    )
    assert t2_local.tier == "TIER_2_ASSISTED"
    assert t2_local.auto_dispatch_allowed is False
    assert t2_local.auto_close_allowed is False

    # auto_resolution_allowed=False -> Tier 2 even when local require_review=False
    t2_policy = classify_automation_tier(
        priority="MEDIUM", auto_resolution_allowed=False, local_require_review=False
    )
    assert t2_policy.tier == "TIER_2_ASSISTED"
    assert t2_policy.route_cursor == "a06:AWAITING_OFFICER_APPROVAL"

    # Protected master flags always force Tier 3 regardless of local_require_review=False
    for kwargs in (
        {"is_sensitive": True, "auto_resolution_allowed": True},
        {"category_sensitive": True, "auto_resolution_allowed": True},
        {"identity_hiding": True, "auto_resolution_allowed": True},
        {"category_identity_hiding": True, "auto_resolution_allowed": True},
        {"priority": "CRITICAL", "auto_resolution_allowed": True},
        {"category_priority": "CRITICAL", "auto_resolution_allowed": True},
    ):
        t3 = classify_automation_tier(local_require_review=False, **kwargs)  # type: ignore[arg-type]
        assert t3.tier == "TIER_3_PROTECTED"
        assert t3.auto_dispatch_allowed is False
        assert t3.auto_close_allowed is False
        assert t3.route_cursor == "a03:IMMEDIATE_HUMAN_QUEUE"


def test_v4_intake_fields_validation() -> None:
    ok = validate_v4_intake_answers(
        required_fields="landmark|affected_sites|recurring|impact|time_band|access_blocked|days_seen|channel",
        field_defs=V4_FIELD_DEFS,
        answers_json={
            "landmark": "  Near Main Gate  ",
            "affected_sites": 12,
            "recurring": True,
            "impact": "street",
            "time_band": "morning",
            "access_blocked": False,
            "days_seen": 5,
            "channel": "portal",
        },
    )
    assert ok.valid is True
    assert ok.normalized_answers["landmark"] == "Near Main Gate"

    bad = validate_v4_intake_answers(
        required_fields="landmark|affected_sites|recurring|impact|days_seen",
        field_defs=V4_FIELD_DEFS,
        answers_json={
            "landmark": "   ",
            "affected_sites": 101,  # V4 narrowed upper bound is 100!
            "recurring": "yes",  # must be JSON boolean!
            "impact": "state",  # invalid enum!
            # days_seen missing!
        },
    )
    assert bad.valid is False
    assert bad.missing_fields == ("days_seen",)
    assert bad.invalid_fields["landmark"] == "EMPTY_OR_NON_TEXT"
    assert bad.invalid_fields["affected_sites"] == "OUT_OF_RANGE_1_TO_100"
    assert bad.invalid_fields["recurring"] == "MUST_BE_BOOLEAN"
    assert "INVALID_CHOICE" in bad.invalid_fields["impact"]


def test_post_trigger_escalation_clocks() -> None:
    now = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
    s1 = compute_post_trigger_escalation(triggered_at=now, current_level=0, supervisor_hours=12, senior_hours=6)
    assert s1.level == "SUPERVISOR" and s1.escalated_due_at == now + timedelta(hours=12)

    s2 = compute_post_trigger_escalation(triggered_at=now, current_level=1, supervisor_hours=12, senior_hours=6)
    assert s2.level == "SENIOR" and s2.escalated_due_at == now + timedelta(hours=6)

    s3 = compute_post_trigger_escalation(triggered_at=now, current_level=2, supervisor_hours=12, senior_hours=6)
    assert s3.level == "HUMAN_INTERVENTION"

    # Default V2/V3 fallback 24|12
    d1 = compute_post_trigger_escalation(triggered_at=now, current_level=0)
    assert d1.hours_allowed == 24
    d2 = compute_post_trigger_escalation(triggered_at=now, current_level=1)
    assert d2.hours_allowed == 12


def test_post_reply_closure_matrix() -> None:
    t1 = classify_automation_tier(priority="MEDIUM", auto_resolution_allowed=True)
    t2 = classify_automation_tier(priority="HIGH", auto_resolution_allowed=False)
    t3 = classify_automation_tier(priority="CRITICAL", is_sensitive=True, auto_resolution_allowed=False)

    # ETA / acknowledgement retains wait
    assert evaluate_post_reply_closure_step(reply_kind="eta_update", tier=t1, claimed_completion=False).next_action == "KEEP_WAITING"
    # Contradiction / prompt injection forces officer review
    assert evaluate_post_reply_closure_step(reply_kind="completion_claim", tier=t1, claimed_completion=True, contradiction_or_injection=True).next_action == "OFFICER_REVIEW_REQUIRED"
    # Tier 2 / Tier 3 never auto-close
    assert evaluate_post_reply_closure_step(reply_kind="completion_claim", tier=t2, claimed_completion=True, officer_note_verified=True, evidence_mode="officer_note", citizen_recommendation="yes").next_action == "OFFICER_REVIEW_REQUIRED"
    assert evaluate_post_reply_closure_step(reply_kind="completion_claim", tier=t3, claimed_completion=True, officer_note_verified=True, evidence_mode="officer_note", citizen_recommendation="yes").next_action == "OFFICER_REVIEW_REQUIRED"
    # Tier 1 + unverified proof -> officer review
    assert evaluate_post_reply_closure_step(reply_kind="completion_claim", tier=t1, claimed_completion=True, file_valid=True, evidence_relevant=True, evidence_adequate=True, independently_verified=False, citizen_recommendation="yes").next_action == "OFFICER_REVIEW_REQUIRED"
    # Tier 1 + verified proof + silence -> asks citizen confirmation (never closes on silence!)
    assert evaluate_post_reply_closure_step(reply_kind="completion_claim", tier=t1, claimed_completion=True, file_valid=True, evidence_relevant=True, evidence_adequate=True, independently_verified=True, citizen_recommendation="none").next_action == "REQUEST_CITIZEN_CONFIRMATION"
    # Tier 1 + verified proof + citizen NO -> officer review
    assert evaluate_post_reply_closure_step(reply_kind="completion_claim", tier=t1, claimed_completion=True, file_valid=True, evidence_relevant=True, evidence_adequate=True, independently_verified=True, citizen_recommendation="not_resolved").next_action == "OFFICER_REVIEW_REQUIRED"
    # Tier 1 + physical repair (before_after) -> mandatory final officer review even on YES!
    phys = evaluate_post_reply_closure_step(
        reply_kind="completion_claim",
        tier=t1,
        evidence_mode="before_after",
        claimed_completion=True,
        file_valid=True,
        evidence_relevant=True,
        evidence_adequate=True,
        independently_verified=True,
        citizen_recommendation="resolved",
    )
    assert phys.next_action == "OFFICER_REVIEW_REQUIRED" and phys.can_auto_close is False
    # Ambiguous "ok" never counts as explicit confirmation
    ambig = evaluate_post_reply_closure_step(
        reply_kind="completion_claim",
        tier=t1,
        evidence_mode="officer_note",
        claimed_completion=True,
        officer_note_verified=True,
        evidence_relevant=True,
        evidence_adequate=True,
        independently_verified=True,
        citizen_recommendation="ok",
    )
    assert ambig.next_action == "OFFICER_REVIEW_REQUIRED" and ambig.can_auto_close is False
    # Tier 1 + routine officer_note + verified proof + explicit citizen YES -> eligible to auto-close!
    ok = evaluate_post_reply_closure_step(
        reply_kind="completion_claim",
        tier=t1,
        evidence_mode="officer_note",
        claimed_completion=True,
        officer_note_verified=True,
        evidence_relevant=True,
        evidence_adequate=True,
        independently_verified=True,
        citizen_recommendation="resolved",
    )
    assert ok.next_action == "AUTO_CLOSE_ELIGIBLE" and ok.can_auto_close is True
