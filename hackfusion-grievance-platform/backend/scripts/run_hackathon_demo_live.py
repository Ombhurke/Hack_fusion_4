"""Opt-in 4-scenario hackathon demonstration runner (A: Routine, B: Multi-Dept,
C: Sensitive, D: Escalation).

Usage:
    python scripts/run_hackathon_demo_live.py --dry-run
    python scripts/run_hackathon_demo_live.py --live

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
from app.features.department_ai.historical_case_retrieval import search_historical_grievances
from app.features.department_ai.model_client import (
    HttpxDepartmentModelTransport,
    ModelTurnMessage,
)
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
    parser = argparse.ArgumentParser(description="LokSuno 4-scenario hackathon demo runner")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Run deterministic checks (default)")
    mode.add_argument("--live", action="store_true", help="Invoke configured live LLM transport")
    args = parser.parse_args(argv)
    live = bool(args.live)

    settings = get_settings()
    transport = HttpxDepartmentModelTransport(settings) if live else None
    provider = (settings.llm_provider or "google_gemini").strip().lower()
    if provider in {"gemini", "google", "google_gemini"}:
        provider = "google_gemini"
    model = settings.llm_model or "gemini-2.5-flash"

    out: list[dict[str, Any]] = []
    for sc in SCENARIOS:
        t0 = time.monotonic()
        trig = evaluate_proactive_triggers(
            ProactiveCaseSnapshot(
                grievance_id=sc["id"],
                grievance_version=1,
                department_id="UNASSIGNED",
                category_id="DEMO",
                status="TRIAGED",
                assigned_officer_id=None,
                is_sensitive=sc["is_sensitive"],
                identity_hiding=sc["identity_hiding"],
                remaining_hours=sc["remaining_hours"],
                sla_total_hours=sc["sla_total_hours"],
                hours_unassigned=18.0,
            )
        )
        refs = (
            []
            if sc["is_sensitive"]
            else search_historical_grievances(department_id="D002", query=sc["complaint"], top_k=2)
        )
        model_text = None
        if live and transport is not None:
            resp = transport.complete_turn(
                provider=provider,
                model=model,
                temperature=0.1,
                timeout_seconds=min(float(settings.llm_timeout_seconds), 20.0),
                max_tokens=512,
                messages=[
                    ModelTurnMessage(
                        role="system",
                        content=(
                            "You are LokSuno triage assistant. Identify relevant civic "
                            "department(s), required human review, and safe next step. "
                            "Do NOT claim any operational action was executed."
                        ),
                    ),
                    ModelTurnMessage(role="user", content=sc["complaint"]),
                ],
                tools=[],
            )
            model_text = (resp.text or "").strip()[:400]
        out.append(
            {
                "id": sc["id"],
                "mode": "live_model_isolated" if live else "dry_run_deterministic",
                "risk_level": trig.risk_level,
                "triggers": list(trig.triggers),
                "historical_refs_found": len(refs),
                "model_response_preview": model_text,
                "duration_ms": round((time.monotonic() - t0) * 1000.0, 1),
            }
        )
    print(json.dumps({"live": live, "scenarios": out}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
