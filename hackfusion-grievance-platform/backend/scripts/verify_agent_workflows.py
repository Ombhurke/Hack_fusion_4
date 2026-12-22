"""Opt-in 4-scenario agent workflow verification runner (A: Routine, B: Multi-Dept,
C: Sensitive, D: Escalation).

Usage:
    python scripts/verify_agent_workflows.py --dry-run
    python scripts/verify_agent_workflows.py --live

Uses real `ToolSchemaSpec` tool schemas & bounded 2-step read-only tool loop when `--live`
is passed, and dynamically reads the official department directory (no hardcoded `D002` scope).
NEVER writes to hosted Supabase. Defaults strictly to `--dry-run`.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.features.department_ai.historical_case_retrieval import (
    load_historical_embedding_index,
    search_historical_grievances_hybrid,
)
from app.features.department_ai.model_client import (
    HttpxDepartmentModelTransport,
    ModelTurnMessage,
    ToolSchemaSpec,
)
from app.features.department_ai.official_directory import load_official_department_directory
from app.features.department_ai.proactive_monitoring import (
    ProactiveCaseSnapshot,
    evaluate_proactive_triggers,
)

SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "id": "A_routine",
        "title": "Routine water supply complaint",
        "complaint": "Low water pressure in Ward 5 since yesterday morning.",
        "is_sensitive": False,
        "identity_hiding": False,
        "remaining_hours": 36.0,
        "sla_total_hours": 72.0,
    },
    {
        "id": "B_multi_department",
        "title": "Burst pipeline damaging school road",
        "complaint": (
            "A water pipeline burst near the school gate, flooding and damaging the road "
            "surface so vehicles cannot pass safely."
        ),
        "is_sensitive": False,
        "identity_hiding": False,
        "remaining_hours": 12.0,
        "sla_total_hours": 48.0,
    },
    {
        "id": "C_sensitive",
        "title": "Sensitive misconduct report",
        "complaint": "Confidential report of staff misconduct; protect reporter identity.",
        "is_sensitive": True,
        "identity_hiding": True,
        "remaining_hours": 24.0,
        "sla_total_hours": 48.0,
    },
    {
        "id": "D_escalation",
        "title": "Overdue unresolved grievance",
        "complaint": "Drainage overflow unresolved past SLA deadline near market area.",
        "is_sensitive": False,
        "identity_hiding": False,
        "remaining_hours": -4.0,
        "sla_total_hours": 48.0,
    },
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LokSuno 4-scenario agent workflow verifier")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Run deterministic checks (default)")
    mode.add_argument("--live", action="store_true", help="Invoke configured live LLM transport")
    args = parser.parse_args(argv)
    live = bool(args.live)

    settings = get_settings()
    directory = load_official_department_directory()
    valid_depts = {d.department_id for d in directory}
    dir_summary = ", ".join(f"{d.department_id}={d.department_name}" for d in directory)
    transport = HttpxDepartmentModelTransport(settings) if live else None
    provider = (settings.llm_provider or "google_gemini").strip().lower()
    if provider in {"gemini", "google", "google_gemini"}:
        provider = "google_gemini"
    model = settings.llm_model or "gemini-2.5-flash"

    history_tool = ToolSchemaSpec(
        name="history.search",
        description=(
            "Search resolved non-sensitive historical grievances within a single authorized "
            "department code from the official directory (advisory only, never policy)."
        ),
        parameters_schema={
            "type": "object",
            "properties": {
                "department_id": {"type": "string"},
                "query": {"type": "string"},
            },
            "required": ["department_id", "query"],
        },
    )

    out: list[dict[str, Any]] = []
    for sc in SCENARIOS:
        t0 = time.monotonic()
        trig = evaluate_proactive_triggers(
            ProactiveCaseSnapshot(
                grievance_id=sc["id"],
                grievance_version=1,
                department_id="UNASSIGNED",
                category_id="VERIFY",
                status="TRIAGED",
                assigned_officer_id=None,
                is_sensitive=sc["is_sensitive"],
                identity_hiding=sc["identity_hiding"],
                remaining_hours=sc["remaining_hours"],
                sla_total_hours=sc["sla_total_hours"],
                hours_unassigned=18.0,
            )
        )
        tool_calls: list[dict[str, Any]] = []
        model_text = None
        if live and transport is not None:
            messages = [
                ModelTurnMessage(
                    role="system",
                    content=(
                        "You are LokSuno triage coordinator. Official departments: "
                        f"{dir_summary}. Use history.search when helpful for non-sensitive "
                        "cases. Never claim operational actions were executed."
                    ),
                ),
                ModelTurnMessage(role="user", content=sc["complaint"]),
            ]
            tools_for_turn = [] if sc["is_sensitive"] else [history_tool]
            for _step in range(2):
                resp = transport.complete_turn(
                    provider=provider,
                    model=model,
                    temperature=0.1,
                    timeout_seconds=min(float(settings.llm_timeout_seconds), 20.0),
                    max_tokens=512,
                    messages=messages,
                    tools=tools_for_turn,
                )
                if not resp.tool_calls:
                    model_text = (resp.text or "").strip()[:400]
                    break
                messages.append(
                    ModelTurnMessage(
                        role="assistant",
                        content=resp.text or "",
                        tool_calls=resp.tool_calls,
                    )
                )
                for tc in resp.tool_calls:
                    dept_arg = str(tc.arguments.get("department_id") or "").strip().upper()
                    q_arg = str(tc.arguments.get("query") or sc["complaint"])
                    if (
                        tc.tool_name == "history.search"
                        and not sc["is_sensitive"]
                        and dept_arg in valid_depts
                    ):
                        refs, r_mode = search_historical_grievances_hybrid(
                            department_id=dept_arg,
                            query=q_arg,
                            index_entries=load_historical_embedding_index() or None,
                            top_k=2,
                        )
                        payload = {
                            "department_id": dept_arg,
                            "retrieval_mode": r_mode,
                            "references": [r.grievance_id for r in refs],
                        }
                    else:
                        payload = {"blocked": True}
                    tool_calls.append({"tool": tc.tool_name, "result": payload})
                    messages.append(
                        ModelTurnMessage(
                            role="tool",
                            tool_call_id=tc.call_id,
                            tool_name=tc.tool_name,
                            content=json.dumps(payload),
                        )
                    )
        out.append(
            {
                "id": sc["id"],
                "mode": "live_model_isolated" if live else "dry_run_deterministic",
                "risk_level": trig.risk_level,
                "triggers": list(trig.triggers),
                "official_departments_loaded": len(directory),
                "tool_calls": tool_calls,
                "model_response_preview": model_text,
                "duration_ms": round((time.monotonic() - t0) * 1000.0, 1),
            }
        )
    print(json.dumps({"live": live, "scenarios": out}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
