"""Behavioural regression tests for Manual Testing Bug Fix Batch 01 (B01–B09)."""

from __future__ import annotations

import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.core.auth import AuthenticatedCitizen
from app.db.geospatial.maharashtra_geography import (
    detect_outside_maharashtra_mention,
    get_maharashtra_coverage_status,
    is_coordinates_in_maharashtra_envelope,
    load_maharashtra_districts,
    load_maharashtra_subdistricts,
    load_maharashtra_ulbs,
    resolve_maharashtra_districts,
    resolve_maharashtra_subdistricts,
    resolve_maharashtra_ulbs,
)
from app.features.ai_support.app_navigator_agent import APP_PAGE_DIRECTORY
from app.features.ai_support.catalog_drafting import detect_district_hint, detect_taluka_hint
from app.features.ai_support.knowledge_ingestion import load_approved_loksuno_knowledge
from app.features.ai_support.personal_tools import (
    execute_personal_grievance_query,
    format_personal_grievance_card,
)
from app.features.ai_support.response_validation import (
    assess_evidence_policy,
    build_draft_evidence_prompt,
    validate_and_reconcile_turn_response,
)
from app.features.ai_support.schemas import (
    DynamicGuideAction,
    ObservedElementPayload,
    PrefilledGrievanceDraft,
    SafePageObservationPayload,
)
from app.features.ai_support.tool_validation import PersonalGrievanceLookupInput
from app.features.department_ai.validators import derive_staff_runtime_health

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))


def _make_citizen() -> AuthenticatedCitizen:
    return AuthenticatedCitizen(
        user_id=uuid.uuid4(),
        email="citizen@example.com",
    )


class _FakeGrievanceGateway:
    def __init__(
        self, items: list[dict], proof_map: dict[str, dict] | None = None, fail_proof: bool = False
    ):
        self._items = items
        self._proof_map = proof_map or {}
        self._fail_proof = fail_proof

    def list_grievances(
        self, citizen: AuthenticatedCitizen, *, status_filter: str = "all"
    ) -> list[dict]:
        return list(self._items)

    def get_grievance_detail(self, citizen: AuthenticatedCitizen, tracking_ref: str) -> dict | None:
        return next((i for i in self._items if i.get("tracking_ref") == tracking_ref), None)

    def list_notifications(self, citizen: AuthenticatedCitizen, *, limit: int = 10) -> list[dict]:
        return []

    def get_resolution_evidence_summary(
        self, citizen: AuthenticatedCitizen, tracking_ref: str
    ) -> dict:
        if self._fail_proof:
            raise RuntimeError("Storage unavailable")
        return self._proof_map.get(
            tracking_ref,
            {
                "tracking_ref": tracking_ref,
                "resolution_evidence_count": 0,
                "resolution_evidence_types": [],
                "resolution_note_present": False,
                "is_disputed": False,
                "evidence_lookup_status": "checked",
            },
        )


# ---------------------------------------------------------------------------
# B01 — Dynamic evidence policy & non-contradictory draft/evidence replies
# ---------------------------------------------------------------------------


def test_b01_evidence_policy_distinguishes_non_visual_vs_visual() -> None:
    assert (
        assess_evidence_policy(
            category_name="Electricity",
            title="Frequent power interruptions for 2 days",
            description="Request advance notification before power cuts.",
        )
        == "optional_not_typical"
    )
    assert (
        assess_evidence_policy(
            category_name="Transport",
            title="No bus service between village and city",
            description="There has never been scheduled transport connectivity.",
        )
        == "optional_not_typical"
    )
    assert (
        assess_evidence_policy(
            category_name="Roads",
            title="Deep pothole on station road",
            description="Damaged road surface causing accidents.",
        )
        == "optional_helpful"
    )


def test_b01_and_b09_prompt_evidence_reply_never_claims_prefill_below() -> None:
    draft = PrefilledGrievanceDraft(
        title="Broken water pipe",
        description="Pipe leaking continuously near main market.",
        category_name="Water Supply",
        department_name="Water Supply Department",
        ready_to_prefill=True,
    )
    msg = build_draft_evidence_prompt(draft, "en")
    assert "photo" in msg.lower()
    assert "pre-filled" not in msg.lower()

    res = validate_and_reconcile_turn_response(
        reply=(
            "All details collected. The form has been pre-filled — "
            "please review the details below and click Submit Grievance."
        ),
        locale="en",
        client_action="prompt_evidence_upload",
        grievance_draft=draft,
        has_draft_preview_visible=True,
        location_confirmed=True,
        dynamic_guide_action=None,
        page_observation=None,
        is_drafting_turn=True,
    )
    assert "reconciled_evidence_choice_reply" in res.corrections_applied
    assert "pre-filled" not in res.reply.lower()
    assert "photo" in res.reply.lower()


# ---------------------------------------------------------------------------
# B03 — Multi-intent grievance answering & authoritative resolution evidence
# ---------------------------------------------------------------------------


def test_b03_zero_resolved_and_proof_question_humanizes_status_and_answers_both() -> None:
    items = [
        {
            "tracking_ref": "LS-1",
            "canonical_status": "SUBMITTED",
            "created_at": "2026-12-01T10:00:00+00:00",
        },
        {
            "tracking_ref": "LS-2",
            "canonical_status": "SUBMITTED",
            "created_at": "2026-12-02T10:00:00+00:00",
        },
        {
            "tracking_ref": "LS-3",
            "canonical_status": "SUBMITTED",
            "created_at": "2026-12-03T10:00:00+00:00",
        },
        {
            "tracking_ref": "LS-4",
            "canonical_status": "TRIAGE_PENDING",
            "created_at": "2026-12-04T10:00:00+00:00",
        },
    ]
    gw = _FakeGrievanceGateway(items)
    data = execute_personal_grievance_query(
        gw,
        _make_citizen(),
        PersonalGrievanceLookupInput(lookup_mode="summary_counts", status_filter="all"),
        locale="en",
    )
    reply = format_personal_grievance_card(
        data,
        locale="en",
        user_query=(
            "About my submitted grievances, how many have been resolved "
            "and are there proofs of the grievances being resolved?"
        ),
    )
    assert "0 of your 4 grievance(s) are currently resolved" in reply
    assert "no resolution proof" in reply.lower()
    assert "TRIAGE_PENDING" not in reply
    assert "Pending initial review" in reply


def test_b03_resolved_with_and_without_proof_and_reopened() -> None:
    now = datetime.now(UTC)
    items = [
        {
            "tracking_ref": "LS-R1",
            "canonical_status": "RESOLVED",
            "created_at": now.isoformat(),
        },
        {
            "tracking_ref": "LS-R2",
            "canonical_status": "RESOLVED",
            "created_at": (now - timedelta(days=2)).isoformat(),
        },
        {
            "tracking_ref": "LS-O1",
            "canonical_status": "REOPENED",
            "created_at": (now - timedelta(days=5)).isoformat(),
        },
    ]
    gw = _FakeGrievanceGateway(
        items,
        proof_map={
            "LS-R1": {
                "tracking_ref": "LS-R1",
                "resolution_evidence_count": 2,
                "resolution_evidence_types": ["photo", "document"],
                "resolution_note_present": True,
                "is_disputed": False,
                "evidence_lookup_status": "checked",
            }
        },
    )
    data = execute_personal_grievance_query(
        gw,
        _make_citizen(),
        PersonalGrievanceLookupInput(lookup_mode="summary_counts", status_filter="all"),
        locale="en",
    )
    reply = format_personal_grievance_card(
        data,
        locale="en",
        user_query="How many were resolved, which have proof, and which were reopened?",
    )
    assert "2 of your 3" in reply
    assert "1 resolved/closed case(s) have officer-uploaded resolution evidence" in reply
    assert "LS-R1: 2 resolution file(s) (photo, document), with officer note" in reply
    assert "LS-R2: no resolution files attached" in reply
    assert "1 grievance(s) have been reopened" in reply


def test_b03_failed_evidence_lookup_is_honest() -> None:
    items = [
        {
            "tracking_ref": "LS-R1",
            "canonical_status": "RESOLVED",
            "created_at": "2026-12-01T10:00:00+00:00",
        },
    ]
    gw = _FakeGrievanceGateway(items, fail_proof=True)
    data = execute_personal_grievance_query(
        gw,
        _make_citizen(),
        PersonalGrievanceLookupInput(lookup_mode="summary_counts", status_filter="all"),
        locale="en",
    )
    reply = format_personal_grievance_card(
        data,
        locale="en",
        user_query="Are there proofs of my resolved grievance?",
    )
    assert data["resolution_proof_summary"]["evidence_lookup_status"] == "failed"
    assert "temporary lookup failure" in reply.lower()
    assert "does not mean no work or proof exists" in reply.lower()


def test_b03_localized_labels_hide_raw_enums_in_hindi_and_marathi() -> None:
    items = [
        {
            "tracking_ref": "LS-1",
            "canonical_status": "TRIAGE_PENDING",
            "created_at": "2026-12-01T10:00:00+00:00",
        },
    ]
    gw = _FakeGrievanceGateway(items)
    for loc in ("hi", "mr"):
        data = execute_personal_grievance_query(
            gw,
            _make_citizen(),
            PersonalGrievanceLookupInput(lookup_mode="summary_counts", status_filter="all"),
            locale=loc,
        )
        reply = format_personal_grievance_card(data, locale=loc, user_query="कितनी शिकायतें हैं?")
        assert "TRIAGE_PENDING" not in reply


# ---------------------------------------------------------------------------
# B04 — Supervised correction request workflow documented in Sahayak knowledge
# ---------------------------------------------------------------------------


def test_b04_knowledge_covers_supervised_corrections_and_disputes() -> None:
    docs = load_approved_loksuno_knowledge()
    corr_doc = next((d for d in docs if d.doc_id == "guide-corrections-disputes-lifecycle"), None)
    assert corr_doc is not None
    assert "Correction Request" in corr_doc.content
    assert "CLOSED" in corr_doc.content
    assert "dispute" in corr_doc.content.lower()


# ---------------------------------------------------------------------------
# B05 & B09 — On-page AI guidance & target validation & false submission guard
# ---------------------------------------------------------------------------


def test_b05_navigator_directory_includes_assistant_pages() -> None:
    routes = {p["route"] for p in APP_PAGE_DIRECTORY}
    assert "/assistant" in routes
    assert "/assistant/voice" in routes


def test_b09_blocks_disabled_guide_target_and_guards_false_submission_claim() -> None:
    obs = SafePageObservationPayload(
        route="/portal",
        elements=[
            ObservedElementPayload(
                element_id="citizen.submit_btn",
                label="Submit Grievance",
                element_type="button",
                enabled=False,
                visible=True,
            )
        ],
    )
    guide = DynamicGuideAction(
        action="highlight_element",
        target_id="citizen.submit_btn",
        explanation="Click submit.",
    )
    res = validate_and_reconcile_turn_response(
        reply="Your grievance has been submitted successfully. Status is TRIAGE_PENDING.",
        locale="en",
        client_action="none",
        grievance_draft=None,
        has_draft_preview_visible=False,
        location_confirmed=True,
        dynamic_guide_action=guide,
        page_observation=obs,
        is_drafting_turn=False,
    )
    assert "TRIAGE_PENDING" not in res.reply
    assert "guarded_false_submission_claim" in res.corrections_applied
    assert "blocked_disabled_or_hidden_guide_target" in res.corrections_applied
    assert res.dynamic_guide_action is not None
    assert res.dynamic_guide_action.action == "clarify"


# ---------------------------------------------------------------------------
# B02 — Statewide Maharashtra 36-district LGD reference & dry-run importer
# ---------------------------------------------------------------------------


def test_b02_maharashtra_36_districts_aliases_and_coverage_honesty() -> None:
    districts = load_maharashtra_districts()
    assert len(districts) == 36
    assert len({d.code for d in districts}) == 36
    assert len({d.lgd_code for d in districts}) == 36

    assert detect_district_hint("Water leak in Pune") == "Pune"
    assert detect_district_hint("Road damage in Nagpur") == "Nagpur"
    assert detect_district_hint("Complaint from Nanded") == "Nanded"
    assert detect_district_hint("Issue in Ahmednagar") == "Ahilyanagar"
    assert detect_district_hint("Issue in Aurangabad") == "Chhatrapati Sambhajinagar"
    assert detect_district_hint("Issue in Osmanabad") == "Dharashiv"
    assert detect_district_hint("अहिल्यानगर मध्ये समस्या") == "Ahilyanagar"
    assert detect_district_hint("पुणे शहर") == "Pune"
    assert detect_district_hint("नागपूर") == "Nagpur"

    # Ambiguous Mumbai matches BOTH Mumbai City and Mumbai Suburban — never silently pick first!
    mumbai_hits = resolve_maharashtra_districts("Mumbai")
    assert {d.name for d in mumbai_hits} == {"Mumbai City", "Mumbai Suburban"}
    assert detect_district_hint("Mumbai") == ""

    assert detect_outside_maharashtra_mention("I live in Delhi") == "delhi"
    assert detect_outside_maharashtra_mention("Bengaluru issue") == "bengaluru"
    assert is_coordinates_in_maharashtra_envelope(18.5204, 73.8567) is True  # Pune
    assert is_coordinates_in_maharashtra_envelope(21.1458, 79.0882) is True  # Nagpur
    assert is_coordinates_in_maharashtra_envelope(28.6139, 77.2090) is False  # Delhi

    coverage = get_maharashtra_coverage_status()
    assert coverage["districts_count"] == 36
    assert coverage["loaded_subdistricts"] == 355
    assert coverage["loaded_ulbs"] == 406
    assert coverage["applied_to_hosted_db"] is False
    assert coverage["taluka_boundaries_verified_districts"] == ["Nanded"]

    # Real duplicate taluka names across districts must never silently pick the first one
    assert len(load_maharashtra_subdistricts()) == 355
    assert len(load_maharashtra_ulbs()) == 406
    khed_all = resolve_maharashtra_subdistricts("Khed")
    assert len(khed_all) == 2
    assert {s.parent_district_name for s in khed_all} == {"Pune", "Ratnagiri"}
    assert detect_taluka_hint("Water issue in Khed") == ""
    assert detect_taluka_hint("Water issue in Khed, Pune") == "Khed"
    assert resolve_maharashtra_ulbs("अचलपूर")


def test_b02_maharashtra_importer_dry_run_validates_cleanly() -> None:
    import import_maharashtra_jurisdictions as importer

    geo = _REPO_ROOT.parent / "data" / "geospatial"
    report = importer.validate_maharashtra_dataset(
        geo / "maharashtra_districts_lgd.json",
        subdistricts_path=geo / "maharashtra_subdistricts_lgd.json",
        ulbs_path=geo / "maharashtra_ulbs_lgd.json",
        dry_run=True,
    )
    assert report.valid is True
    assert report.state_count == 1
    assert report.district_count == 36
    assert report.subdistrict_count == 355
    assert report.ulb_count == 406
    assert report.duplicate_codes == []
    assert report.duplicate_lgd_codes == []
    assert report.missing_parent_refs == []
    assert "khed" in report.duplicate_taluka_names_across_districts


def test_b01_mixed_visual_and_non_visual_uses_model_hint_and_hazard_safety() -> None:
    # Model says non-visual + no hazard -> optional_not_typical
    assert (
        assess_evidence_policy(
            title="Power cut every evening",
            description="No electricity between 6pm and 9pm.",
            model_hint="optional_not_typical",
        )
        == "optional_not_typical"
    )
    # Mixed complaint: power interruption + fallen electric pole -> visual safety wins!
    assert (
        assess_evidence_policy(
            title="Power outage and fallen pole",
            description="Power cut started after a fallen pole blocked the street.",
            model_hint="optional_not_typical",
        )
        == "optional_helpful"
    )


def test_b03_more_than_five_resolved_grievances_aggregates_all_and_partial_failure() -> None:
    now = datetime.now(UTC)
    items = [
        {
            "tracking_ref": f"LS-M{i}",
            "canonical_status": "RESOLVED",
            "created_at": (now - timedelta(days=i)).isoformat(),
        }
        for i in range(8)
    ]
    proof_map = {
        f"LS-M{i}": {
            "tracking_ref": f"LS-M{i}",
            "resolution_evidence_count": 1 if i < 5 else 0,
            "resolution_evidence_types": ["photo"] if i < 5 else [],
            "resolution_note_present": True,
            "is_disputed": False,
            "evidence_lookup_status": "checked",
        }
        for i in range(8)
    }
    gw = _FakeGrievanceGateway(items, proof_map=proof_map)
    data = execute_personal_grievance_query(
        gw,
        _make_citizen(),
        PersonalGrievanceLookupInput(lookup_mode="summary_counts", status_filter="all"),
        locale="en",
    )
    ps = data["resolution_proof_summary"]
    assert ps["total_resolved_or_closed"] == 8
    assert ps["verified_count"] == 8
    assert ps["with_resolution_evidence"] == 5
    assert ps["without_resolution_evidence"] == 3
    assert len(ps["per_case"]) == 5  # Display list capped; aggregate covers ALL 8!

    # Partial failure (1 unverifiable case out of 8)
    proof_map["LS-M7"]["evidence_lookup_status"] = "failed"
    data_partial = execute_personal_grievance_query(
        gw,
        _make_citizen(),
        PersonalGrievanceLookupInput(lookup_mode="summary_counts", status_filter="all"),
        locale="en",
    )
    ps_p = data_partial["resolution_proof_summary"]
    assert ps_p["evidence_lookup_status"] == "partial"
    assert ps_p["verified_count"] == 7
    assert ps_p["unverifiable_count"] == 1
    reply_p = format_personal_grievance_card(
        data_partial,
        locale="en",
        user_query="How many resolved and do they have proof?",
    )
    assert "7 of 8 case(s) verified" in reply_p


def test_b04_by_reference_returns_action_eligibility_and_proof() -> None:
    items = [
        {
            "tracking_ref": "LS-2026-0099",
            "canonical_status": "CLOSED",
            "created_at": "2026-12-01T10:00:00+00:00",
        }
    ]
    gw = _FakeGrievanceGateway(items)
    data = execute_personal_grievance_query(
        gw,
        _make_citizen(),
        PersonalGrievanceLookupInput(lookup_mode="by_reference", tracking_ref="LS-2026-0099"),
        locale="en",
    )
    elig = data["action_eligibility"]
    assert elig["can_request_correction"] is False
    assert elig["can_reopen_via_dispute"] is True
    assert data["resolution_proof_summary"]["total_resolved_or_closed"] == 1
    reply = format_personal_grievance_card(
        data,
        locale="en",
        user_query="Can I edit LS-2026-0099?",
    )
    assert "Closed" in reply


# ---------------------------------------------------------------------------
# B08 — Honest AI Companion runtime health (config != verified healthy!)
# ---------------------------------------------------------------------------


def test_b08_runtime_health_reports_unverified_without_persisted_check() -> None:
    unverified = derive_staff_runtime_health([], published=True, model_configured=True)
    assert unverified.status == "unverified"
    assert unverified.source == "unverified_configuration"
    missing_model = derive_staff_runtime_health([], published=True, model_configured=False)
    assert missing_model.status == "unavailable"
    unpub = derive_staff_runtime_health([], published=False, model_configured=True)
    assert unpub.status == "unavailable"
