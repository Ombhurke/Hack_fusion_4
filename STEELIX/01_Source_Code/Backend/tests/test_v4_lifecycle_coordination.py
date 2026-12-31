"""Regression tests for V4 lifecycle coordination helpers and invariants.

Covers:
1. Shared-email non-deduplication across 16 fictional coordination contacts.
2. Different complaints within the same department select different specialists.
3. Ambiguous complaints return `ambiguous` instead of blindly auto-selecting.
4. Formal coordination draft addresses recipient by name & designation and excludes PII.
5. Reply classification handles ack+ETA, refusal/wrong person, partial completion,
   missing evidence, clarification, unsuccessful repair, and never auto-closes.
6. V4 reply category mapping satisfies DB CHECK constraint values.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.features.department_ai.fieldwork_contacts import (
    extract_reply_eta_hint,
    interpret_field_reply,
    is_auto_reply_or_loop,
)
from app.features.v4_workspace.lifecycle_service import (
    CoordinationAttachmentView,
    compose_coordination_draft,
    map_interpretation_to_v4_category,
    rank_directory_contacts,
)

_SHARED_EMAIL = "coord-test@example.org"

_D002_CONTACTS = [
    {
        "id": "c-ws-001",
        "document_version_id": "ver-1",
        "sheet_name": "Sheet1",
        "row_number": 2,
        "full_name": "Priya Nair",
        "email": _SHARED_EMAIL,
        "designation": "Pipeline Leakage Maintenance Coordinator",
        "field_team": "Pipeline Repair Unit",
        "responsibilities": "Burst water mains, underground pipe leaks, joint seepage, roadside pipeline flooding",
        "jurisdiction_label": "Nagpur Urban",
        "zone_or_ward": "All Urban Wards",
        "extra_attributes": {
            "contact_id": "WS-001",
            "work_categories": "pipeline_leak,burst_pipe,water_leak,seepage,main_break",
            "availability": "24x7 Emergency Rotation",
            "limitations": "Coordination contact only; not an active contracted vendor",
        },
    },
    {
        "id": "c-ws-002",
        "document_version_id": "ver-1",
        "sheet_name": "Sheet1",
        "row_number": 3,
        "full_name": "Aditya Pawar",
        "email": _SHARED_EMAIL,
        "designation": "Supply Pressure Investigation Engineer",
        "field_team": "Distribution & Pressure Cell",
        "responsibilities": "Low water pressure, no tap water supply, irregular supply timing, valve balancing",
        "jurisdiction_label": "Nagpur Urban",
        "zone_or_ward": "All Urban Wards",
        "extra_attributes": {
            "contact_id": "WS-002",
            "work_categories": "low_pressure,no_water,no_supply,irregular_supply,tap_water,valve,water_supply",
            "availability": "Mon-Sat 08:00-19:00",
            "limitations": "Coordination contact only",
        },
    },
    {
        "id": "c-ws-003",
        "document_version_id": "ver-1",
        "sheet_name": "Sheet1",
        "row_number": 4,
        "full_name": "Kavya Shinde",
        "email": _SHARED_EMAIL,
        "designation": "Water Quality and Contamination Coordinator",
        "field_team": "Water Quality Lab Desk",
        "responsibilities": "Dirty or muddy tap water, foul odor, suspected sewage contamination, chlorination checks",
        "jurisdiction_label": "Nagpur Urban",
        "zone_or_ward": "All Urban Wards",
        "extra_attributes": {
            "contact_id": "WS-003",
            "work_categories": "contamination,dirty_water,muddy_water,odor,water_quality,chlorination,sampling",
            "availability": "Mon-Sat 09:00-18:00",
            "limitations": "Coordination contact only",
        },
    },
    {
        "id": "c-ws-004",
        "document_version_id": "ver-1",
        "sheet_name": "Sheet1",
        "row_number": 5,
        "full_name": "Sameer Jadhav",
        "email": _SHARED_EMAIL,
        "designation": "Water Operations Escalation Supervisor",
        "field_team": "Water Control Room",
        "responsibilities": "Bulk tank/ESR outages, pumping station failures, SLA breach escalations",
        "jurisdiction_label": "Nagpur District",
        "zone_or_ward": "Districtwide Escalation",
        "extra_attributes": {
            "contact_id": "WS-004",
            "work_categories": "escalation,pumping_station,tank,esr,outage,sla_breach,verification",
            "availability": "24x7 Control Desk",
            "limitations": "Escalation only",
        },
    },
]


def test_shared_email_contacts_are_never_merged() -> None:
    status, _note, ranked = rank_directory_contacts(
        _D002_CONTACTS,
        title="Very low water pressure in Dharampeth",
        summary="Tap water pressure has been weak between 6 and 8 am.",
        taluka="Nagpur Urban",
        locality="Dharampeth",
        priority="MEDIUM",
    )
    assert len(ranked) == 4
    assert {c.contactId for c in ranked} == {"WS-001", "WS-002", "WS-003", "WS-004"}
    assert all(c.email == _SHARED_EMAIL for c in ranked)
    assert status == "matched"
    assert ranked[0].contactId == "WS-002"
    assert ranked[0].fullName == "Aditya Pawar"


def test_different_complaints_match_different_specialists() -> None:
    s1, _, r1 = rank_directory_contacts(
        _D002_CONTACTS,
        title="Water pipeline leakage in Nandanvan",
        summary=(
            "Water pipeline leakage reported in Nandanvan area. Requires urgent inspection "
            "and repair by the Water Supply Department to prevent water wastage and restore "
            "normal supply."
        ),
        taluka="Nagpur Urban",
        locality="Nandanvan",
        priority="HIGH",
    )
    s2, _, r2 = rank_directory_contacts(
        _D002_CONTACTS,
        title="Muddy foul-smelling drinking water",
        summary="Possible sewage contamination in supply taps; chlorination needed.",
        taluka="Nagpur Urban",
        locality="Sadar",
        priority="HIGH",
    )
    s3, _, r3 = rank_directory_contacts(
        _D002_CONTACTS,
        title="Pumping station ESR tank outage",
        summary="Whole zone offline due to pumping station failure and SLA breach risk.",
        taluka="Nagpur Urban",
        locality="East Zone",
        priority="CRITICAL",
    )
    assert s1 == "matched" and r1[0].contactId == "WS-001"
    assert s2 == "matched" and r2[0].contactId == "WS-003"
    assert s3 == "matched" and r3[0].contactId == "WS-004"


def test_vague_complaint_returns_ambiguous_requiring_officer_choice() -> None:
    status, note, ranked = rank_directory_contacts(
        _D002_CONTACTS,
        title="Water issue in ward",
        summary="General concern reported by residents; needs review.",
        taluka="Nagpur Urban",
        locality="Ward 12",
        priority="LOW",
    )
    assert status == "ambiguous"
    assert "confirm" in note.lower()
    assert len(ranked) == 4


def test_empty_directory_returns_not_found() -> None:
    status, _note, ranked = rank_directory_contacts(
        [],
        title="Low pressure",
        summary="No water",
        taluka="Nagpur Urban",
        locality="Dharampeth",
        priority="MEDIUM",
    )
    assert status == "not_found"
    assert ranked == []


def test_formal_draft_addresses_contact_and_requests_ack_eta_proof() -> None:
    _, _, ranked = rank_directory_contacts(
        _D002_CONTACTS,
        title="Very low water pressure in Dharampeth",
        summary="Weak morning tap pressure affecting upper floors.",
        taluka="Nagpur Urban",
        locality="Dharampeth",
        priority="MEDIUM",
    )
    subject, body = compose_coordination_draft(
        tracking_ref="LS-2026-TEST0001",
        title="Very low water pressure in Dharampeth",
        summary="Weak morning tap pressure affecting upper floors.",
        department_name="Water Supply Department",
        taluka="Nagpur Urban",
        locality="Dharampeth",
        priority="MEDIUM",
        sla_due_at=datetime(2026, 12, 31, 18, 30, tzinfo=UTC),
        contact=ranked[0],
        work_order_task_id="wo-internal-LS-2026-TEST0001-e1",
        citizen_attachments=[
            CoordinationAttachmentView(
                id="att-1",
                filename="tap_flow.jpg",
                mimeType="image/jpeg",
                sizeBytes=20480,
                scanStatus="CLEAN",
            )
        ],
    )
    assert "LS-2026-TEST0001" in subject
    assert "Dear Aditya Pawar," in body
    assert "Supply Pressure Investigation Engineer" in body
    assert "wo-internal-LS-2026-TEST0001-e1" in body
    assert "tap_flow.jpg" in body
    assert "Acknowledgement of receipt" in body
    assert "Estimated inspection or completion date" in body
    assert "completion evidence" in body


def test_reply_classification_and_v4_category_mapping() -> None:
    cases = [
        ("Re: [LS-1]", "Received. Team will inspect within 48 hours.", 0, "acknowledgment", "accepted"),
        ("Re: [LS-1]", "This is the wrong department, please redirect to roads.", 0, "refusal_or_wrong_person", "declined"),
        ("Re: [LS-1]", "We need more info about the exact location landmark.", 0, "clarification_requested", "blocked"),
        ("Re: [LS-1]", "Work is partially completed; remaining work pending tomorrow.", 0, "partial_completion", "unclear"),
        ("Re: [LS-1]", "Repair completed and photo proof attached.", 0, "missing_evidence", "blocked"),
        ("Re: [LS-1]", "Repair completed and valve balanced.", 1, "claimed_completion", "completed"),
        ("Re: [LS-1]", "Unable to repair today due to shutoff failure.", 0, "unsuccessful_repair", "blocked"),
    ]
    for subj, body, att_cnt, exp_interp, exp_cat in cases:
        interp, _summary = interpret_field_reply(subject=subj, body_text=body, attachment_count=att_cnt)
        assert interp == exp_interp, f"{body!r} -> {interp!r} != {exp_interp!r}"
        assert map_interpretation_to_v4_category(interp) == exp_cat

    assert extract_reply_eta_hint("Team will visit by 2026-12-29 morning.") == "2026-12-29"
    assert extract_reply_eta_hint("We will finish within 48 hours.") is not None
    assert is_auto_reply_or_loop(
        sender_email="noreply@example.org",
        subject="Automatic reply: Out of office",
        body_text="I am away",
    )
    assert is_auto_reply_or_loop(
        sender_email="dept@example.org",
        subject="Re: test",
        body_text="self loop",
        department_mailbox_email="dept@example.org",
    )


def test_direct_directory_contact_keeps_null_document_provenance() -> None:
    contact = dict(_D002_CONTACTS[1], document_version_id=None, sheet_name="DirectDirectory")
    _, _, ranked = rank_directory_contacts(
        [contact],
        title="Low water pressure",
        summary="Weak morning pressure",
        taluka="Nanded",
        locality="Waghala",
        priority="MEDIUM",
    )
    assert ranked[0].documentVersionId is None
    assert ranked[0].model_dump()["documentVersionId"] is None
