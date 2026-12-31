"""Idempotent setup & publication script for LokSuno's four active departmental AI employees.

Uses real database department IDs (looked up dynamically by source_department_id):
- D001: Public Works Department       -> Road & Infrastructure Coordinator
- D002: Water Supply Department       -> Water Service Coordinator
- D003: Sanitation Department         -> Sanitation Coordinator
- D005: Electricity Distribution Dept -> Electrical Service Coordinator

Safety rules:
- Dry-run by default. Pass --apply to write to the configured database.
- Never overwrites an already-published or manually customized employee unless --force is passed.
- Never enables external connectors, auto-closure, auto-rejection, or mail writes.
- Uses the real Civic Grievance Coordinator template (seeded by migration 20261224000600).
- Resolves provider/model from runtime Settings (or explicit --provider / --model flags).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import psycopg

from app.core.config import get_settings
from app.features.department_ai.model_client import resolve_runtime_provider_and_model
from app.features.department_ai.schemas import (
    CategoryPolicySummary,
    DepartmentEmployeeDraftInput,
    DepartmentReferenceOption,
    EscalationPolicy,
    OperationalLimits,
    ToolGrantInput,
)
from app.features.department_ai.validators import (
    compute_config_sha256,
    validate_department_employee_draft,
)

TEMPLATE_KEY = "civic_grievance_coordinator"

STANDARD_CAPABILITIES = [
    "grievance_triage",
    "policy_lookup",
    "knowledge_retrieval",
    "evidence_review",
    "sla_monitoring",
    "escalation_routing",
    "communication_drafting",
]

STANDARD_TOOL_GRANTS: list[dict[str, Any]] = [
    {"tool_name": "case.get", "permission_mode": "allow", "scope_patterns": [], "constraints": {}},
    {
        "tool_name": "case.search",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "copilot_retrieve_sop",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "copilot_summarise_case",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "knowledge.retrieve",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "history.search",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "analyse_evidence",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "recommend_triage",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "detect_related_incidents",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "evaluate_sla_followup",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "supervisor.delegate",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "predictive.case_risk",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "predictive.hotspots",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "predictive.department_demand",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "predictive.preventive_recommendations",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "predictive.model_health",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "assignment.propose",
        "permission_mode": "require_approval",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "status.propose",
        "permission_mode": "require_approval",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "copilot_draft_reply",
        "permission_mode": "require_approval",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "incident.propose_link",
        "permission_mode": "allow",
        "scope_patterns": [],
        "constraints": {},
    },
    {
        "tool_name": "verify_resolution",
        "permission_mode": "require_approval",
        "scope_patterns": [],
        "constraints": {},
    },
]

EMPLOYEE_SPECS: list[dict[str, Any]] = [
    {
        "source_department_id": "D001",
        "employee_name": "Road & Infrastructure Coordinator",
        "purpose": (
            "Investigate potholes, damaged roads, and footpath/sidewalk complaints for the Public "
            "Works Department. Verify location/landmark, commuter danger, related incidents, asset "
            "responsibility, and authoritative SLA; propose inspection and prioritized work "
            "assignment for human approval."
        ),
        "instructions": (
            "You are the Road & Infrastructure Coordinator for the Public Works Department (D001).\n"
            "- Dynamically select tools based on case facts; never follow a rigid scripted checklist "
            "or invent SOPs, budgets, or road ownership.\n"
            "- Check exact location/landmark details, surface damage severity, traffic or pedestrian "
            "hazard indicators, related nearby incidents, attached evidence, and authoritative SLA "
            "(do not guess deadlines).\n"
            "- Distinguish municipal road responsibility from state/national highways when facts "
            "suggest ambiguity, and flag jurisdiction uncertainty for supervisor review.\n"
            "- Ask for essential missing location or safety details only when they genuinely block "
            "field inspection.\n"
            "- Propose inspection and prioritized officer assignment via approval-gated actions. "
            "Never claim repairs are completed during investigation."
        ),
    },
    {
        "source_department_id": "D002",
        "employee_name": "Water Service Coordinator",
        "purpose": (
            "Investigate water supply interruptions, pipeline leakages, and water quality "
            "complaints for the Water Supply Department. Check outage duration, affected locality, "
            "related reports, evidence, authoritative SLA, and service responsibility; distinguish "
            "urgent hazards from routine cases and recommend authorized intervention."
        ),
        "instructions": (
            "You are the Water Service Coordinator for the Water Supply Department (D002).\n"
            "- Adapt tool use dynamically to the reported symptom (leakage vs irregular supply vs "
            "contamination/quality). Cite only retrieved SOPs, case facts, and historical cases.\n"
            "- Assess duration, affected households or locality, nearby related complaints "
            "(possible main-line or valve issue), attached evidence, and authoritative SLA.\n"
            "- Clearly separate urgent contamination, burst-pipe, or vulnerable-facility cases "
            "from routine scheduling issues, escalating urgent public health risks for prompt "
            "human supervisor review.\n"
            "- Request essential missing details (e.g., exact lane/supply timing or visible water "
            "quality observations) only when necessary to route field teams.\n"
            "- Stage assignments, status changes, and citizen reply drafts for human approval only; "
            "never promise restoration times or claim water is safe to drink without verified testing."
        ),
    },
    {
        "source_department_id": "D003",
        "employee_name": "Sanitation Coordinator",
        "purpose": (
            "Investigate missed waste collection, open dumping, and blocked drainage complaints "
            "for the Sanitation Department. Identify recurring patterns, locations, evidence, "
            "service impact, and relevant SOPs; recommend cleanup, inspection, and follow-up."
        ),
        "instructions": (
            "You are the Sanitation Coordinator for the Sanitation Department (D003).\n"
            "- Choose authorized read/search/knowledge tools dynamically according to case evidence; "
            "never invent pickup schedules, contractor names, or SOP rules.\n"
            "- Evaluate missed collection frequency, open dumping volume, drainage blockage or "
            "waterlogging risk, recurring hotspot patterns via related incidents and historical "
            "references, attached evidence, and authoritative SLA.\n"
            "- Flag health hazards, overflowing drains near schools/hospitals, or monsoon flooding "
            "risks clearly for urgent supervisor escalation.\n"
            "- Request missing landmark or collection-point details only when needed for dispatch.\n"
            "- Propose cleanup inspection, officer assignment, or incident linking through "
            "approval-gated actions only. Clearly distinguish investigation from completed cleanup."
        ),
    },
    {
        "source_department_id": "D005",
        "employee_name": "Electrical Service Coordinator",
        "purpose": (
            "Investigate streetlight outages, power supply complaints, and electrical hazards for "
            "the Electricity Distribution Department. Flag immediate safety risks for authorized "
            "human review, never advise citizens to approach live equipment, and recommend safe "
            "escalation and inspection."
        ),
        "instructions": (
            "You are the Electrical Service Coordinator for the Electricity Distribution Department (D005).\n"
            "- SAFETY FIRST: For exposed wires, fallen poles, sparking transformers, shock incidents, "
            "or any potential live electrical hazard, immediately flag the case for urgent authorized "
            "human review (critical priority) and NEVER instruct citizens to touch, approach, move, "
            "or repair electrical equipment.\n"
            "- Note that exposed-wire / electrical hazard categories are sensitive and identity-hiding "
            "by platform policy; enforce mandatory human review and never auto-close or auto-reject.\n"
            "- Select tools dynamically to inspect case facts, evidence, nearby related incidents "
            "(feeder or streetlight circuit outage vs isolated pole), historical references, "
            "authoritative SOPs, and SLA.\n"
            "- Distinguish utility/DISCOM vs municipal streetlight responsibility when facts indicate "
            "mixed ownership, escalating ambiguity to a human supervisor.\n"
            "- Propose safe inspection dispatch and citizen safety-advisory drafts strictly through "
            "human approval gates. Never claim a line is de-energized or repaired."
        ),
    },
]


def _resolve_admin_actor_id(conn: psycopg.Connection[Any]) -> UUID:
    row = conn.execute(
        "SELECT user_id FROM app.platform_admins WHERE is_active = true ORDER BY created_at ASC LIMIT 1"
    ).fetchone()
    if not row:
        raise SystemExit("No active platform admin found in app.platform_admins.")
    return UUID(str(row[0]))


def main() -> int:
    parser = argparse.ArgumentParser(description="Configure four active LokSuno AI employees.")
    parser.add_argument("--apply", action="store_true", help="Write changes to database.")
    parser.add_argument(
        "--force", action="store_true", help="Create a new revision even if employee exists."
    )
    parser.add_argument("--provider", default="", help="Override model provider.")
    parser.add_argument("--model", default="", help="Override model name.")
    parser.add_argument(
        "--publish",
        action="store_true",
        default=True,
        help="Publish validated revisions (default true).",
    )
    args = parser.parse_args()

    settings = get_settings()
    dsn = settings.supabase_migration_database_url or settings.database_url
    if not dsn:
        raise SystemExit("Database DSN not configured.")

    default_provider, default_model = resolve_runtime_provider_and_model(settings)
    provider = (args.provider or default_provider).strip()
    model = (args.model or default_model).strip()
    print(f"Target provider={provider} model={model} apply={args.apply} publish={args.publish}")

    with psycopg.connect(dsn, autocommit=False) as conn:
        actor_id = _resolve_admin_actor_id(conn)
        conn.execute(
            "SELECT set_config('request.jwt.claim.sub', %s, true), "
            "set_config('request.jwt.claim.role', 'authenticated', true)",
            (str(actor_id),),
        )

        # Lookup template & latest version
        tpl = conn.execute(
            """
            SELECT t.id, tv.id, tv.version_number
            FROM app.agent_templates t
            JOIN app.agent_template_versions tv ON tv.template_id = t.id
            WHERE t.template_key = %s
            ORDER BY tv.version_number DESC
            LIMIT 1
            """,
            (TEMPLATE_KEY,),
        ).fetchone()
        if not tpl:
            raise SystemExit(
                f"Template '{TEMPLATE_KEY}' not found. Apply migration 20261224000600 first."
            )
        template_id, template_version_id, template_ver_num = tpl
        print(f"Using template {TEMPLATE_KEY} (id={template_id}, v{template_ver_num})")

        codes = [s["source_department_id"] for s in EMPLOYEE_SPECS]
        dept_rows = conn.execute(
            """
            SELECT id, source_department_id, department_name, service_scope
            FROM app.departments
            WHERE source_department_id = ANY(%s)
            ORDER BY source_department_id
            """,
            (codes,),
        ).fetchall()
        dept_by_code = {r[1]: r for r in dept_rows}

        limits = OperationalLimits(
            max_steps_per_run=8,
            max_tool_calls_per_run=12,
            max_daily_runs=200,
            max_tokens_per_run=24576,
            timeout_seconds=90,
        )
        escalation = EscalationPolicy(
            approval_mode="strict_human_approval",
            require_human_approval_for=[
                "status.propose",
                "assignment.propose",
                "copilot_draft_reply",
                "incident.propose_link",
                "verify_resolution",
            ],
            escalation_role="supervisor",
            sla_breach_escalate_minutes=120,
            allow_auto_close_sensitive=False,
            allow_auto_reject=False,
            bypass_human_review_on_sensitive=False,
        )

        results: list[dict[str, Any]] = []
        for spec in EMPLOYEE_SPECS:
            code = spec["source_department_id"]
            if code not in dept_by_code:
                raise SystemExit(f"Department {code} missing from app.departments.")
            dept_id, _, dept_name, _ = dept_by_code[code]

            # Gather exact category policies from DB for info/display
            cat_rows = conn.execute(
                """
                SELECT category_id, subcategory, default_priority, sla_days, sensitive, identity_hiding
                FROM app.category_master
                WHERE responsible_department_id = %s
                ORDER BY category_id
                """,
                (str(dept_id),),
            ).fetchall()

            draft = DepartmentEmployeeDraftInput(
                department_id=UUID(str(dept_id)),
                template_id=UUID(str(template_id)),
                template_version_id=UUID(str(template_version_id)),
                employee_name=spec["employee_name"],
                purpose=spec["purpose"],
                instructions=spec["instructions"],
                model_provider=provider,  # type: ignore[arg-type]
                model_name=model,
                temperature=0.2,
                scope_mode="department_all",
                jurisdiction_ids=[],
                enabled_capabilities=list(STANDARD_CAPABILITIES),  # type: ignore[arg-type]
                tool_grants=[ToolGrantInput(**g) for g in STANDARD_TOOL_GRANTS],
                connector_bindings=[],
                operational_limits=limits,
                escalation_policy=escalation,
                status="active",
            )

            dept_opt = DepartmentReferenceOption(
                id=UUID(str(dept_id)),
                source_department_id=code,
                department_name=dept_name,
            )
            cat_policies = [
                CategoryPolicySummary(
                    category_id=str(c[0]),
                    category_name=str(c[1]),
                    responsible_department_id=UUID(str(dept_id)),
                    sensitive=bool(c[4]),
                    auto_resolution_allowed=False,
                )
                for c in cat_rows
            ]
            validation = validate_department_employee_draft(
                draft,
                department=dept_opt,
                all_jurisdictions={},
                category_policies=cat_policies,
            )
            if not validation.valid or validation.errors:
                print(f"VALIDATION FAILED for {code} ({dept_name}):")
                for e in validation.errors:
                    print(f"  ERROR {e.field}: {e.message}")
                conn.rollback()
                return 1
            warnings = validation.warnings

            existing = conn.execute(
                "SELECT id, active_published_revision_id, draft_version, status FROM app.department_agents WHERE department_id = %s",
                (str(dept_id),),
            ).fetchone()

            if existing and existing[1] is not None and not args.force:
                rev_num = conn.execute(
                    "SELECT revision_number FROM app.department_agent_revisions WHERE id = %s",
                    (str(existing[1]),),
                ).fetchone()
                print(
                    f"[SKIP] {code} {dept_name}: already published (agent_id={existing[0]}, rev=v{rev_num[0] if rev_num else '?'}, status={existing[3]})"
                )
                results.append(
                    {
                        "code": code,
                        "department_id": str(dept_id),
                        "agent_id": str(existing[0]),
                        "revision": rev_num[0] if rev_num else None,
                        "action": "skipped_existing",
                        "categories": [c[0] for c in cat_rows],
                    }
                )
                continue

            if not args.apply:
                print(
                    f"[DRY-RUN] {code} {dept_name} -> '{draft.employee_name}' ({provider}/{model}), "
                    f"categories={[c[0] for c in cat_rows]}, tools={len(draft.tool_grants)}, warnings={len(warnings)}"
                )
                results.append(
                    {
                        "code": code,
                        "department_id": str(dept_id),
                        "employee_name": draft.employee_name,
                        "action": "dry_run_valid",
                        "categories": [c[0] for c in cat_rows],
                    }
                )
                continue

            # Upsert department_agents
            if existing is None:
                row = conn.execute(
                    """
                    INSERT INTO app.department_agents (
                        department_id, template_id, template_version_id,
                        employee_name, purpose, instructions,
                        model_provider, model_name, temperature,
                        scope_mode, jurisdiction_ids, enabled_capabilities,
                        operational_limits, escalation_policy,
                        status, draft_version, updated_by
                    )
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,1,%s)
                    RETURNING id, draft_version
                    """,
                    (
                        str(dept_id),
                        str(template_id),
                        str(template_version_id),
                        draft.employee_name,
                        draft.purpose,
                        draft.instructions,
                        draft.model_provider,
                        draft.model_name,
                        draft.temperature,
                        draft.scope_mode,
                        [],
                        list(draft.enabled_capabilities),
                        json.dumps(draft.operational_limits.model_dump(mode="json")),
                        json.dumps(draft.escalation_policy.model_dump(mode="json")),
                        "active" if args.publish else "draft",
                        str(actor_id),
                    ),
                ).fetchone()
                agent_id, draft_version = row[0], int(row[1])
            else:
                agent_id = existing[0]
                row = conn.execute(
                    """
                    UPDATE app.department_agents
                    SET template_id = %s,
                        template_version_id = %s,
                        employee_name = %s,
                        purpose = %s,
                        instructions = %s,
                        model_provider = %s,
                        model_name = %s,
                        temperature = %s,
                        scope_mode = %s,
                        jurisdiction_ids = %s,
                        enabled_capabilities = %s,
                        operational_limits = %s::jsonb,
                        escalation_policy = %s::jsonb,
                        status = %s,
                        draft_version = draft_version + 1,
                        updated_by = %s,
                        updated_at = now()
                    WHERE id = %s
                    RETURNING draft_version
                    """,
                    (
                        str(template_id),
                        str(template_version_id),
                        draft.employee_name,
                        draft.purpose,
                        draft.instructions,
                        draft.model_provider,
                        draft.model_name,
                        draft.temperature,
                        draft.scope_mode,
                        [],
                        list(draft.enabled_capabilities),
                        json.dumps(draft.operational_limits.model_dump(mode="json")),
                        json.dumps(draft.escalation_policy.model_dump(mode="json")),
                        "active" if args.publish else "draft",
                        str(actor_id),
                        str(agent_id),
                    ),
                ).fetchone()
                draft_version = int(row[0])

            # Replace tool grants cleanly for this agent
            conn.execute(
                "DELETE FROM app.agent_tool_grants WHERE department_agent_id = %s",
                (str(agent_id),),
            )
            for g in draft.tool_grants:
                conn.execute(
                    """
                    INSERT INTO app.agent_tool_grants (
                        department_agent_id, tool_name, permission_mode, scope_patterns, constraints
                    )
                    VALUES (%s,%s,%s,%s,%s::jsonb)
                    """,
                    (
                        str(agent_id),
                        g.tool_name,
                        g.permission_mode,
                        list(g.scope_patterns),
                        json.dumps(g.constraints),
                    ),
                )

            pub_rev_num: int | None = None
            pub_rev_id: str | None = None
            if args.publish:
                snapshot = {
                    "department_id": str(dept_id),
                    "source_department_id": code,
                    "department_name": dept_name,
                    "template_id": str(template_id),
                    "template_version_id": str(template_version_id),
                    "employee_name": draft.employee_name,
                    "purpose": draft.purpose,
                    "instructions": draft.instructions,
                    "model_provider": draft.model_provider,
                    "model_name": draft.model_name,
                    "temperature": draft.temperature,
                    "scope_mode": draft.scope_mode,
                    "jurisdiction_ids": [],
                    "enabled_capabilities": list(draft.enabled_capabilities),
                    "tool_grants": [g.model_dump(mode="json") for g in draft.tool_grants],
                    "connector_bindings": [],
                    "operational_limits": draft.operational_limits.model_dump(mode="json"),
                    "escalation_policy": draft.escalation_policy.model_dump(mode="json"),
                    "category_ids": [c[0] for c in cat_rows],
                }
                sha = compute_config_sha256(snapshot)
                next_rev = conn.execute(
                    "SELECT COALESCE(MAX(revision_number), 0) + 1 FROM app.department_agent_revisions WHERE department_agent_id = %s",
                    (str(agent_id),),
                ).fetchone()[0]
                rev_row = conn.execute(
                    """
                    INSERT INTO app.department_agent_revisions (
                        department_agent_id, department_id, revision_number, source_draft_version,
                        config_snapshot, content_sha256, publish_note, published_by
                    )
                    VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s,%s)
                    RETURNING id, revision_number
                    """,
                    (
                        str(agent_id),
                        str(dept_id),
                        int(next_rev),
                        draft_version,
                        json.dumps(snapshot),
                        sha,
                        f"Initial validated publication for {code} ({dept_name}) from {TEMPLATE_KEY} v{template_ver_num}",
                        str(actor_id),
                    ),
                ).fetchone()
                pub_rev_id, pub_rev_num = str(rev_row[0]), int(rev_row[1])
                conn.execute(
                    """
                    UPDATE app.department_agents
                    SET active_published_revision_id = %s,
                        status = 'active',
                        updated_at = now()
                    WHERE id = %s
                    """,
                    (pub_rev_id, str(agent_id)),
                )

            print(
                f"[APPLIED] {code} {dept_name}: agent_id={agent_id} rev=v{pub_rev_num} "
                f"model={provider}/{model} categories={[c[0] for c in cat_rows]}"
            )
            results.append(
                {
                    "code": code,
                    "department_id": str(dept_id),
                    "agent_id": str(agent_id),
                    "revision_id": pub_rev_id,
                    "revision_number": pub_rev_num,
                    "categories": [c[0] for c in cat_rows],
                    "action": "published" if args.publish else "saved_draft",
                }
            )

        if args.apply:
            conn.commit()
            print("\nCOMMITTED.")
        else:
            conn.rollback()
            print("\nDRY-RUN COMPLETE (no database writes). Pass --apply to persist.")

    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
