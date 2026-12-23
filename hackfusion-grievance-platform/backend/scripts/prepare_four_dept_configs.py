"""Idempotent dry-run configuration preparation utility for the 4 AI-enabled departments.

Scope: D001 (Public Works), D002 (Water Supply), D005 (Electricity Distribution),
D007 (Rural Development). Remaining 16 official departments stay human-operated.

Usage (read-only / dry-run by default — never mutates hosted Supabase):
    python scripts/prepare_four_dept_configs.py
    python scripts/prepare_four_dept_configs.py --read-live
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.features.department_ai.catalog import TOOL_CATALOG  # noqa: E402
from app.features.department_ai.official_directory import official_department_map  # noqa: E402

TARGET_AI_DEPARTMENTS: tuple[str, ...] = ("D001", "D002", "D005", "D007")

_READ_ALLOW_TOOLS: tuple[str, ...] = (
    "case.get",
    "case.search",
    "copilot_retrieve_sop",
    "copilot_summarise_case",
    "knowledge.retrieve",
    "history.search",
    "analyse_evidence",
    "detect_related_incidents",
    "evaluate_sla_followup",
    "recommend_triage",
)

_APPROVAL_GATED_TOOLS: tuple[str, ...] = (
    "assignment.propose",
    "status.propose",
    "copilot_draft_reply",
    "verify_resolution",
    "incident.propose_link",
)

_ESCALATION_TOOLS: tuple[str, ...] = ("supervisor.delegate",)


def _build_validated_grants() -> list[dict[str, Any]]:
    grants: list[dict[str, Any]] = []
    for name in _READ_ALLOW_TOOLS:
        entry = TOOL_CATALOG[name]
        grants.append(
            {
                "tool_name": entry.tool_name,
                "permission_mode": "allow",
                "requires_human_approval": False,
                "risk_tier": entry.risk_tier,
            }
        )
    for name in _APPROVAL_GATED_TOOLS:
        entry = TOOL_CATALOG[name]
        grants.append(
            {
                "tool_name": entry.tool_name,
                "permission_mode": "require_approval",
                "requires_human_approval": True,
                "risk_tier": entry.risk_tier,
            }
        )
    for name in _ESCALATION_TOOLS:
        entry = TOOL_CATALOG[name]
        grants.append(
            {
                "tool_name": entry.tool_name,
                "permission_mode": "allow",
                "requires_human_approval": False,
                "risk_tier": entry.risk_tier,
            }
        )
    return grants


def build_four_dept_proposals(
    current_state: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build validated, dry-run revision proposals grounded in official_department_map()."""
    official = official_department_map()
    grants = _build_validated_grants()
    proposals: list[dict[str, Any]] = []

    for code in TARGET_AI_DEPARTMENTS:
        rec = official.get(code)
        if rec is None:
            raise ValueError(f"Official directory missing required department code {code}.")
        existing = (current_state or {}).get(code, {})
        existing_name = existing.get("employee_name") or f"{rec.department_name} AI Coordinator"
        existing_scope = existing.get("scope_mode") or "department_all"
        # Never automatically broaden a restricted jurisdiction scope.
        advisories: list[str] = []
        if existing_scope == "selected_jurisdictions":
            advisories.append(
                "Current scope_mode is 'selected_jurisdictions'; review explicitly in "
                "Admin AI Studio before broadening to department_all."
            )
        if code == "D002" and existing.get("employee_name") == "Mr. Patrick Jr.":
            advisories.append(
                "Persona name is currently 'Mr. Patrick Jr.'; optionally rename to "
                f"'{rec.department_name} AI Coordinator'."
            )
        if int(existing.get("active_sops") or 0) == 0:
            advisories.append(
                f"No indexed department knowledge sources found for {code}; upload approved "
                "procedures before relying on SOP RAG citations."
            )

        instructions = (
            f"You are the authorized AI coordinator for {rec.department_name} ({code}). "
            f"Official service scope: {rec.service_scope}. "
            "Investigate grievances strictly within authorized department and jurisdiction scope. "
            "Retrieve case details, policy/SOP references, historical cases (advisory only), "
            "evidence metadata, and SLA timelines before recommending next actions. "
            "Never fabricate evidence, policies, or outcomes. Never reject or auto-close "
            "grievances. Route all consequential mutations (assignment, status change, "
            "citizen reply, resolution verification, incident links) through human approval. "
            "Escalate cross-department or ambiguous issues for supervisor review. "
            "Preserve English, Hindi, and Marathi citizen communication clarity."
        )
        existing_tools = set(existing.get("tool_names") or ())
        proposed_tools = {g["tool_name"] for g in grants}
        proposals.append(
            {
                "department_code": code,
                "department_name": rec.department_name,
                "service_scope": rec.service_scope,
                "preserved_employee_name": existing_name,
                "preserved_scope_mode": existing_scope,
                "current_revision": existing.get("revision_number"),
                "current_tool_count": len(existing_tools),
                "proposed_tool_count": len(proposed_tools),
                "tools_to_add": sorted(proposed_tools - existing_tools),
                "tools_retained_extra": sorted(existing_tools - proposed_tools),
                "proposed_tool_grants": grants,
                "proposed_instructions": instructions,
                "dry_run": True,
                "advisories": advisories,
                "missing_dependencies": [
                    "Apply pending migrations 20261221000100 and 20261222000100 "
                    "for memory/feedback",
                ]
                + (
                    [f"Upload and index official {code} knowledge documents in Admin AI Studio"]
                    if int(existing.get("active_sops") or 0) == 0
                    else []
                ),
            }
        )
    return proposals


def _load_live_read_only_state() -> dict[str, dict[str, Any]]:
    from app.core.config import get_settings
    from app.core.database import open_backend_service_transaction

    state: dict[str, dict[str, Any]] = {}
    with open_backend_service_transaction(get_settings()) as conn:
        rows = conn.execute(
            """
            SELECT UPPER(d.source_department_id), da.employee_name, da.scope_mode,
                   rev.revision_number,
                   CASE WHEN jsonb_typeof(rev.config_snapshot->'tool_grants') = 'array'
                        THEN rev.config_snapshot->'tool_grants' ELSE '[]'::jsonb END,
                   (SELECT count(*)::int FROM app.department_knowledge_sources s
                    WHERE s.department_id = d.id AND s.is_active
                      AND s.deleted_at IS NULL AND s.revoked_at IS NULL)
            FROM app.departments d
            LEFT JOIN app.department_agents da ON da.department_id = d.id
            LEFT JOIN app.department_agent_revisions rev
              ON rev.id = da.active_published_revision_id
            WHERE UPPER(d.source_department_id) = ANY(%s)
            """,
            (list(TARGET_AI_DEPARTMENTS),),
        ).fetchall()
    for code, name, scope, rev_num, grants, sop_count in rows:
        tool_names = [
            g["tool_name"]
            for g in (grants or [])
            if isinstance(g, dict) and isinstance(g.get("tool_name"), str)
        ]
        state[str(code)] = {
            "employee_name": name,
            "scope_mode": scope,
            "revision_number": rev_num,
            "tool_names": tool_names,
            "active_sops": int(sop_count or 0),
        }
    return state


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Dry-run configuration proposals for D001, D002, D005, D007."
    )
    parser.add_argument(
        "--read-live",
        action="store_true",
        help="Read current published config from hosted DB (strictly read-only).",
    )
    args = parser.parse_args()
    current = _load_live_read_only_state() if args.read_live else {}
    proposals = build_four_dept_proposals(current)
    print(
        json.dumps(
            {
                "mode": "dry_run_only_no_writes",
                "read_live": bool(args.read_live),
                "target_departments": list(TARGET_AI_DEPARTMENTS),
                "proposals": proposals,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
