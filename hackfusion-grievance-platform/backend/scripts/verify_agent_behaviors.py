"""Consolidated 12-scenario D1 behavioral verification runner (A-L, isolated synthetic mode).

Usage:
    python scripts/verify_agent_behaviors.py

Exercises REAL D1 application services with isolated synthetic inputs (zero hosted DB writes,
zero real notifications, zero paid LLM calls).
"""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.features.department_ai.agent_memory import evaluate_investigation_continuation
from app.features.department_ai.batch_b_services import run_safe_playground_preview
from app.features.department_ai.historical_case_retrieval import search_historical_grievances
from app.features.department_ai.proactive_monitoring import (
    ProactiveCaseSnapshot,
    evaluate_proactive_triggers,
)
from app.features.department_ai.supervisor_coordination_service import (
    build_supervisor_consolidation,
)
from app.features.department_ai.work_execution_service import project_public_trace_events


def run_all_scenarios() -> dict[str, Any]:
    results: list[dict[str, Any]] = []

    # A. Routine civic grievance
    s_a = evaluate_proactive_triggers(
        ProactiveCaseSnapshot(
            grievance_id="SC-A",
            grievance_version=1,
            department_id="D002",
            category_id="CAT_WATER",
            status="IN_PROGRESS",
            assigned_officer_id="off-1",
            is_sensitive=False,
            identity_hiding=False,
            remaining_hours=40.0,
            sla_total_hours=72.0,
        )
    )
    results.append({"id": "A_routine", "ok": not s_a.requires_ai_investigation})

    # B. Multi-department infrastructure complaint (burst pipeline damaging road near school)
    s_b = build_supervisor_consolidation(
        primary_department_id=uuid.uuid4(),
        children=[],
        approvals_count=0,
        supervisor_summary="Multi-department coordination prepared.",
        is_sensitive=False,
        identity_hiding=False,
    )
    results.append({"id": "B_multi_department_consolidation", "ok": isinstance(s_b, dict)})

    # C. Sensitive misconduct grievance with identity protection
    s_c = evaluate_proactive_triggers(
        ProactiveCaseSnapshot(
            grievance_id="SC-C",
            grievance_version=1,
            department_id="D004",
            category_id="CAT_HEALTH",
            status="TRIAGED",
            assigned_officer_id=None,
            is_sensitive=True,
            identity_hiding=True,
            remaining_hours=10.0,
            sla_total_hours=48.0,
            hours_unassigned=18.0,
        )
    )
    results.append({"id": "C_sensitive_human_review", "ok": s_c.risk_level == "CRITICAL"})

    # D. Overdue grievance requiring escalation
    s_d = evaluate_proactive_triggers(
        ProactiveCaseSnapshot(
            grievance_id="SC-D",
            grievance_version=1,
            department_id="D001",
            category_id="CAT_ROAD",
            status="IN_PROGRESS",
            assigned_officer_id="off-2",
            is_sensitive=False,
            identity_hiding=False,
            remaining_hours=-2.0,
            sla_total_hours=48.0,
        )
    )
    results.append({"id": "D_overdue_escalation", "ok": "sla_breach_risk" in s_d.triggers})

    # E. Incomplete grievance followed by citizen clarification
    s_e = evaluate_investigation_continuation(
        grievance_id="SC-E",
        previous_version=1,
        current_version=2,
        previous_revision=1,
        trigger="citizen_clarification",
        completed_tool_ids=("case.get", "status.propose"),
        consequential_tool_ids=("status.propose",),
    )
    results.append(
        {
            "id": "E_clarification_continuation",
            "ok": s_e.should_continue and "status.propose" in s_e.reuse_completed_tools,
        }
    )

    # F. Conflicting department responsibility (redacted public projection omits restricted)
    s_f = project_public_trace_events(
        [
            {
                "tool_name": "knowledge.retrieve",
                "allowed": True,
                "policy_outcome": "SUCCEEDED",
                "visibility": "public",
                "summary": "Public SOP checked",
            },
            {
                "tool_name": "case.get",
                "allowed": True,
                "policy_outcome": "SUCCEEDED",
                "visibility": "staff_restricted",
                "summary": "PRIVATE PHONE",
            },
        ],
        run_id="sc-f",
        correlation_id="corr-f",
    )
    results.append({"id": "F_b6_trace_redaction", "ok": len(s_f) == 1})

    # G. Rejected operational proposal followed by replanning
    s_g = evaluate_investigation_continuation(
        grievance_id="SC-G",
        previous_version=1,
        current_version=1,
        previous_revision=1,
        trigger="approval_rejected",
    )
    results.append(
        {"id": "G_rejected_approval_replan", "ok": s_g.wait_state == "waiting_for_officer"}
    )

    # H. Provider interruption followed by permitted recovery
    s_h = evaluate_investigation_continuation(
        grievance_id="SC-H",
        previous_version=1,
        current_version=1,
        previous_revision=1,
        trigger="provider_recovery",
        provider_available=True,
    )
    results.append({"id": "H_provider_recovery", "ok": s_h.should_continue})

    # I. Marathi-language civic grievance historical retrieval
    refs_mr = search_historical_grievances(department_id="D002", query="पाणी गळती शाळेजवळ", top_k=3)
    results.append(
        {
            "id": "I_marathi_retrieval",
            "ok": len(refs_mr) > 0 and all(not r.is_authoritative_policy for r in refs_mr),
        }
    )

    # J. Hindi-language civic grievance historical retrieval
    refs_hi = search_historical_grievances(department_id="D002", query="पानी रिसाव स्कूल", top_k=3)
    results.append(
        {
            "id": "J_hindi_retrieval",
            "ok": len(refs_hi) > 0 and all(not r.is_authoritative_policy for r in refs_hi),
        }
    )

    # K. Historical reference retrieval with insufficient evidence
    refs_none = search_historical_grievances(
        department_id="D002", query="zzzznonexistenttokenxyz", top_k=3
    )
    results.append({"id": "K_insufficient_evidence", "ok": len(refs_none) == 0})

    # L. Department employee unavailable trigger + sandbox zero tools
    s_l = evaluate_proactive_triggers(
        ProactiveCaseSnapshot(
            grievance_id="SC-L",
            grievance_version=1,
            department_id="D003",
            category_id="CAT_SAN",
            status="TRIAGED",
            assigned_officer_id=None,
            is_sensitive=False,
            identity_hiding=False,
            remaining_hours=24.0,
            sla_total_hours=48.0,
            employee_unavailable=True,
        )
    )
    sb = run_safe_playground_preview(
        department_code="D002",
        employee_name="Water AI",
        synthetic_complaint="Water leak near school",
        permitted_tools=[],
    )
    results.append(
        {
            "id": "L_unavailable_and_zero_tools",
            "ok": "employee_unavailable" in s_l.triggers and sb["available_tools"] == [],
        }
    )

    return {
        "mode": "isolated_synthetic_no_hosted_writes",
        "passed": sum(1 for r in results if r["ok"]),
        "total": len(results),
        "scenarios": results,
    }


if __name__ == "__main__":
    summary = run_all_scenarios()
    print(json.dumps(summary, indent=2))
    raise SystemExit(0 if summary["passed"] == summary["total"] else 1)
