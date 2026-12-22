"""D1 Stage 2.5 tests: fail-closed visibility, adaptive planning, approvals & history RAG."""

from __future__ import annotations

import uuid

from app.features.department_ai.action_policy_and_execution import (
    compute_action_digest,
    evaluate_propose_action_policy,
)
from app.features.department_ai.historical_case_retrieval import search_historical_grievances
from app.features.department_ai.work_execution_service import (
    _classify_receipt_visibility,
    build_investigation_plan_snapshot,
    project_public_trace_event,
)


def test_receipt_visibility_fails_closed_for_unknown_and_case_tools() -> None:
    assert (
        _classify_receipt_visibility(
            "knowledge.retrieve", is_sensitive=False, identity_hiding=False, allowed=True
        )
        == "public"
    )
    assert (
        _classify_receipt_visibility(
            "copilot_retrieve_sop", is_sensitive=False, identity_hiding=False, allowed=True
        )
        == "public"
    )
    # Fail-closed for case/email/evidence/unknown/denied/sensitive/identity-hiding
    for tool in ("case.get", "case.search", "email.search", "analyse_evidence", "custom.new_tool"):
        assert (
            _classify_receipt_visibility(
                tool, is_sensitive=False, identity_hiding=False, allowed=True
            )
            == "staff_restricted"
        )
    assert (
        _classify_receipt_visibility(
            "knowledge.retrieve", is_sensitive=True, identity_hiding=False, allowed=True
        )
        == "staff_restricted"
    )
    assert (
        _classify_receipt_visibility(
            "knowledge.retrieve", is_sensitive=False, identity_hiding=True, allowed=True
        )
        == "staff_restricted"
    )
    assert (
        _classify_receipt_visibility(
            "knowledge.retrieve", is_sensitive=False, identity_hiding=False, allowed=False
        )
        == "staff_restricted"
    )


def test_public_trace_projection_uses_strict_allowlist_and_drops_restricted_fields() -> None:
    raw_receipt = {
        "call_id": "c1",
        "tool_name": "knowledge.retrieve",
        "step": 2,
        "duration_ms": 42,
        "allowed": True,
        "policy_outcome": "ALLOWED",
        "visibility": "public",
        "summary": "Retrieved SOP citations; phone 9876543210 redacted.",
        "output_preview": {"raw_storage_path": "bucket/private/file.pdf", "citizen": "secret"},
        "approval_id": "appr-should-not-leak",
        "unrelated_tracking_ref": "LS-2026-OTHER",
    }
    projected = project_public_trace_event(
        raw_receipt,
        run_id="run-1",
        correlation_id="corr-1",
        is_sensitive=False,
        identity_hiding=False,
    )
    assert projected is not None
    assert "output_preview" not in projected
    assert "approval_id" not in projected
    assert "unrelated_tracking_ref" not in projected
    assert "9876543210" not in projected["summary"]
    assert projected["visibility"] == "public"

    # Sensitive, identity-hiding, or restricted tool receipts return None
    assert (
        project_public_trace_event(
            raw_receipt, run_id="run-1", is_sensitive=True, identity_hiding=False
        )
        is None
    )
    assert (
        project_public_trace_event(
            {**raw_receipt, "tool_name": "case.get", "visibility": "staff_restricted"},
            run_id="run-1",
        )
        is None
    )


def test_adaptive_investigation_plan_revises_on_triggers_and_stays_restricted() -> None:
    plan = build_investigation_plan_snapshot(
        tracking_ref="LS-2026-ADAPT",
        grievance_status="TRIAGED",
        department_code="WATER",
        is_sensitive=False,
        identity_hiding=False,
        auto_resolution_allowed=True,
        tool_receipts=[
            {
                "tool_name": "case.get",
                "allowed": True,
                "visibility": "staff_restricted",
                "policy_outcome": "ALLOWED",
                "output_preview": {
                    "status": "TRIAGED",
                    "priority": "HIGH",
                    "missing_info": ["valve_photo"],
                },
            },
            {
                "tool_name": "knowledge.retrieve",
                "allowed": True,
                "visibility": "public",
                "policy_outcome": "ALLOWED",
                "output_preview": {
                    "reliable": False,
                    "notice": "No indexed SOP.",
                    "citations": [],
                },
            },
            {
                "tool_name": "detect_related_incidents",
                "allowed": True,
                "visibility": "staff_restricted",
                "policy_outcome": "ALLOWED",
                "output_preview": {"candidates": [{"tracking_ref": "LS-2026-DUP99"}]},
            },
            {
                "tool_name": "status.propose",
                "allowed": False,
                "visibility": "staff_restricted",
                "policy_outcome": "DENIED",
                "output_preview": {"error_code": "INVALID_STATUS_TRANSITION"},
            },
        ],
        summary_text="Adapted after missing info, empty SOP, duplicate, and denied transition.",
        run_status="completed",
        investigation_objective="Investigate water leak",
        prior_plan_revision=1,
        approval_outcome="REJECTED",
    )
    assert plan["plan_revision"] == 2
    assert "missing_citizen_information" in plan["revision_reasons"]
    assert "knowledge_empty_or_unreliable" in plan["revision_reasons"]
    assert "related_incident_discovered" in plan["revision_reasons"]
    assert "action_denied:status.propose" in plan["revision_reasons"]
    assert "approval_rejected_by_supervisor" in plan["revision_reasons"]
    assert plan["blocked_actions"] == ["status.propose"]
    assert plan["missing_information"] == ["valve_photo"]
    assert plan["known_facts"] == ["status=TRIAGED", "priority=HIGH"]
    assert plan["visibility"] == "staff_restricted"
    assert "rejected by supervisor" in plan["current_next_step"].lower()


def test_approval_digest_mismatch_and_policy_denial_guards() -> None:
    dept_id = uuid.uuid4()
    orig = compute_action_digest(
        action_type="PROPOSE_STATUS_TRANSITION",
        target_id="g-1",
        action_payload={"to_status": "IN_PROGRESS", "rationale": "dispatch"},
        department_id=dept_id,
    )
    tampered = compute_action_digest(
        action_type="PROPOSE_STATUS_TRANSITION",
        target_id="g-1",
        action_payload={"to_status": "CLOSED", "rationale": "dispatch"},
        department_id=dept_id,
    )
    assert orig != tampered

    reject_decision = evaluate_propose_action_policy(
        tool_name="status.propose",
        tool_grant_mode="require_approval",
        args={"ref_or_id": "g-1", "to_status": "REJECTED", "rationale": "spam"},
        grievance_status="TRIAGED",
        is_sensitive=False,
        identity_hiding=False,
        auto_resolution_allowed=True,
        escalation_policy={},
    )
    assert reject_decision.permitted is False
    assert reject_decision.error_code == "AUTO_REJECT_FORBIDDEN"


def test_historical_grievance_retrieval_uses_real_dataset_with_department_isolation() -> None:
    hits = search_historical_grievances(
        department_id="D003",
        query="water road supply complaint issue",
        top_k=3,
    )
    assert hits
    for hit in hits:
        assert hit.department_id == "D003"
        assert hit.status in {"Resolved", "Closed"}
        assert hit.is_authoritative_policy is False
        assert hit.retrieval_mode == "multilingual_lexical_historical_reference"
        assert hit.grievance_id

    # Cross-department isolation: asking a nonexistent dept returns empty list
    assert (
        search_historical_grievances(
            department_id="DEPT-DOES-NOT-EXIST",
            query="water supply pipeline",
            top_k=3,
        )
        == []
    )
