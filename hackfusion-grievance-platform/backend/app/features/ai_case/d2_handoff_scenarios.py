"""D2 Day 4 Handoff: Sanitized demo inputs for D1 and repeatable dispute scenario for D3."""

from __future__ import annotations

from typing import Any

from app.features.ai_case.drafting_service import sanitize_intake_locality, sanitize_intake_text


def build_sanitized_d1_demo_inputs() -> list[dict[str, Any]]:
    """Return scrubbed EN/HI/MR intake & duplicate demo inputs for D1 trace verification."""
    raw_cases: list[dict[str, Any]] = [
        {
            "scenario_id": "d1-demo-mr-critical",
            "language_code": "mr",
            "citizen_message": (
                "आमच्या देगलूर रोड, नांदेड भागात मुख्य वीज खांब पडला आहे आणि "
                "जिवंत तार खाली लटकत आहे."
            ),
            "locality": "देगलूर रोड",
            "taluka_name": "Nanded",
            "expected_category_id": "C010",
            "expected_priority": "CRITICAL",
            "is_sensitive": True,
            "requires_explicit_confirmation": True,
        },
        {
            "scenario_id": "d1-demo-hi-water",
            "language_code": "hi",
            "citizen_message": (
                "हमारे शिवाजी नगर, अर्धापुर में पीने के पानी की पाइपलाइन फूट गई है "
                "और दो दिनों से पानी बह रहा है।"
            ),
            "locality": "शिवाजी नगर",
            "taluka_name": "Ardhapur",
            "expected_category_id": "C003",
            "expected_priority": "HIGH",
            "is_sensitive": False,
            "requires_explicit_confirmation": True,
        },
        {
            "scenario_id": "d1-demo-en-duplicate-pair",
            "language_code": "en",
            "citizen_message": (
                "Deep pothole on Station Road in Kinwat causing traffic risk since yesterday."
            ),
            "locality": "Station Road",
            "taluka_name": "Kinwat",
            "expected_category_id": "C001",
            "expected_priority": "HIGH",
            "is_sensitive": False,
            "requires_explicit_confirmation": True,
        },
        {
            "scenario_id": "d1-demo-negative-incomplete-no-ticket",
            "language_code": "en",
            "citizen_message": "Water pressure is very low please look into it, looks good",
            "locality": "",
            "taluka_name": "",
            "expected_category_id": "C004",
            "expected_priority": "MEDIUM",
            "is_sensitive": False,
            "requires_explicit_confirmation": True,
            "expected_submit_blocked_status": 422,
            "expected_tickets_created": 0,
        },
    ]
    sanitized: list[dict[str, Any]] = []
    for item in raw_cases:
        sanitized.append(
            {
                "pii_scrubbed": True,
                "handoff_version": "d2-g4-v1",
                **item,
                "citizen_message": sanitize_intake_text(item["citizen_message"], max_length=2000),
                "locality": sanitize_intake_locality(item["locality"]),
            }
        )
    return sanitized


def build_repeatable_d3_dispute_scenario() -> dict[str, Any]:
    """Return a deterministic citizen dispute scenario for D3 review & SLA checks."""
    return {
        "handoff_version": "d2-g4-v1",
        "scenario_id": "d3-repeatable-dispute-water-leak",
        "grievance_reference_template": "LS-2026-D3DISPUTE",
        "category_id": "C003",
        "taluka_name": "Nanded",
        "locality": "Shivaji Nagar",
        "verify_payload": {
            "grievance_id": "grv-d3-scenario-01",
            "original_title": "Water pipeline leakage on Shivaji Nagar main lane",
            "original_description": (
                "Drinking water pipeline leaking heavily near Ward 4 junction for 3 days."
            ),
            "officer_resolution_notes": "Visited Ward 4 junction and closed service note.",
            "resolution_evidence_attached": True,
            "original_evidence_ids": ["ev-orig-water-01"],
            "completion_evidence_ids": ["ev-comp-wrong-01"],
            "original_evidence_tags": ["pipeline_leak", "water_supply"],
            "completion_evidence_tags": ["wrong_photo", "selfie"],
            "citizen_feedback_note": "Pipe is still leaking; please reopen for independent review.",
        },
        "dispute_submission": {
            "dispute_reason": "Attached completion photo does not show the leaking main pipeline.",
            "supporting_explanation": (
                "Water leakage at Shivaji Nagar Ward 4 junction continues after RESOLVED update."
            ),
            "expected_review_status": "PENDING",
            "expected_official_status_changed": False,
            "expected_sla_preserved": True,
        },
        "denied_b5_negative_check": {
            "actor_role": "unassigned_officer_or_supervisor",
            "target_grievance_is_sensitive": True,
            "expected_http_status": 403,
        },
    }
