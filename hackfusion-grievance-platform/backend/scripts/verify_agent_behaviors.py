"""Consolidated 8-scenario D1 demonstration runner (isolated synthetic mode).

Usage:
    python scripts/run_d1_demo_scenarios.py

Exercises REAL D1 application services with isolated synthetic inputs (zero hosted DB writes,
zero real notifications, zero paid LLM calls by default).
"""

from __future__ import annotations

import json
import sys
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
from app.features.department_ai.work_execution_service import project_public_trace_events


def run_all_scenarios() -> dict[str, Any]:
    results: list[dict[str, Any]] = []

    # 1. Routine automation
    s1 = evaluate_proactive_triggers(
        ProactiveCaseSnapshot(
            grievance_id="DEMO-01",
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
    results.append(
        {"id": "1_routine", "ok": not s1.requires_ai_investigation, "risk": s1.risk_level}
    )

    # 2. Sensitive human review
    s2 = evaluate_proactive_triggers(
        ProactiveCaseSnapshot(
            grievance_id="DEMO-02",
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
    results.append({"id": "2_sensitive_human_review", "ok": s2.risk_level == "CRITICAL"})

    # 3. SLA breach / escalation
    s3 = evaluate_proactive_triggers(
        ProactiveCaseSnapshot(
            grievance_id="DEMO-03",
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
    results.append(
        {
            "id": "3_sla_escalation",
            "ok": "sla_breach_risk" in s3.triggers and s3.risk_level == "CRITICAL",
        }
    )

    # 4. Historical multilingual retrieval
    refs = search_historical_grievances(
        department_id="D002", query="पाणी गळती शाळेजवळ water leak", top_k=3
    )
    results.append(
        {
            "id": "4_multilingual_history",
            "ok": len(refs) > 0 and all(not r.is_authoritative_policy for r in refs),
            "count": len(refs),
        }
    )

    # 5. Missing information & continuation
    cont = evaluate_investigation_continuation(
        grievance_id="DEMO-05",
        previous_version=1,
        current_version=2,
        previous_revision=1,
        trigger="citizen_clarification",
        completed_tool_ids=("case.get", "status.propose"),
        consequential_tool_ids=("status.propose",),
    )
    results.append(
        {
            "id": "5_missing_info_continuation",
            "ok": cont.should_continue and "status.propose" in cont.reuse_completed_tools,
        }
    )

    # 6. Provider failure recovery
    rec = evaluate_investigation_continuation(
        grievance_id="DEMO-06",
        previous_version=1,
        current_version=1,
        previous_revision=1,
        trigger="provider_recovery",
        provider_available=True,
    )
    results.append(
        {
            "id": "6_provider_recovery",
            "ok": rec.should_continue and rec.wait_state == "ready_to_continue",
        }
    )

    # 7. Sandbox strict permission isolation (empty list => zero tools)
    sb = run_safe_playground_preview(
        department_code="D002",
        employee_name="Water AI",
        synthetic_complaint="Water leak near school",
        permitted_tools=[],
    )
    results.append({"id": "7_sandbox_zero_tools", "ok": sb["available_tools"] == []})

    # 8. Redacted B6 trace projection (omits restricted PII)
    safe = project_public_trace_events(
        [
            {
                "tool_name": "knowledge.retrieve",
                "allowed": True,
                "policy_outcome": "SUCCEEDED",
                "visibility": "public",
                "summary": "SOP retrieved",
            },
            {
                "tool_name": "case.get",
                "allowed": True,
                "policy_outcome": "SUCCEEDED",
                "visibility": "staff_restricted",
                "summary": "PRIVATE PHONE",
            },
        ],
        run_id="demo-run",
        correlation_id="demo-corr",
    )
    results.append({"id": "8_b6_trace_redaction", "ok": len(safe) == 1})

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
