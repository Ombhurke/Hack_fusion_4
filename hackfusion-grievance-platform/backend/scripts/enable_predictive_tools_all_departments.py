"""Idempotent script granting read-only predictive.* tools to Officer Portal department AI agents.

Usage (from repo root):
  # Dry-run report across all 28 departments (D001-D028):
  backend/.venv/Scripts/python.exe backend/scripts/enable_predictive_tools_all_departments.py

  # Apply grants and publish a new revision for all existing active department AI agents:
  backend/.venv/Scripts/python.exe backend/scripts/enable_predictive_tools_all_departments.py --apply

Safety:
- Read-only predictive.* tools ONLY (`permission_mode='allow'`).
- Never grants citizen-facing agents access; only touches `app.department_agents`.
- Never overwrites custom department instructions; only appends predictive intelligence
  guidance block if absent.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.core.database import open_backend_service_transaction  # noqa: E402

PREDICTIVE_TOOLS = (
    "predictive.case_risk",
    "predictive.hotspots",
    "predictive.department_demand",
    "predictive.preventive_recommendations",
    "predictive.model_health",
)

PREDICTIVE_INSTRUCTION_MARKER = "Predictive Intelligence Guidance:"
PREDICTIVE_INSTRUCTION_BLOCK = (
    "\n\nPredictive Intelligence Guidance:\n"
    "- Use read-only `predictive.*` tools for SLA-breach likelihood, hotspots, demand status, "
    "preventive inspection candidates, and ML model health.\n"
    "- Always state `source_kind` (`SYNTHETIC_DEMO` vs `LIVE_OPERATIONAL`), `model_version`, "
    "`sample_size`, `is_calibrated`, and limitations. Never present synthetic demo results "
    "as live Nanded predictions or fabricate forecasts when status is `INSUFFICIENT_DATA`.\n"
    "- Keep predictions strictly read-only and advisory; mandatory human review applies to all "
    "sensitive or policy-restricted grievances."
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--apply", action="store_true", help="Write tool grants & publish revisions"
    )
    args = parser.parse_args()

    settings = get_settings()
    with open_backend_service_transaction(settings) as conn:
        depts = conn.execute(
            """
            SELECT d.id, d.source_department_id, d.department_name, a.id AS agent_id,
                   a.status, a.draft_version, a.active_published_revision_id, a.instructions
            FROM app.departments d
            LEFT JOIN app.department_agents a ON a.department_id = d.id
            ORDER BY d.source_department_id
            """
        ).fetchall()

        print(f"Total departments found: {len(depts)}")
        existing_agents = [d for d in depts if d[3] is not None]
        missing_agents = [d for d in depts if d[3] is None]
        print(f"Existing department AI agents: {len(existing_agents)}")
        print(f"Departments without an AI agent row yet: {len(missing_agents)}")
        if missing_agents:
            print(
                "  Unprovisioned:",
                ", ".join(str(r[1]) for r in missing_agents),
            )

        updated: list[str] = []
        for (
            dept_id,
            dept_code,
            dept_name,
            agent_id,
            status,
            draft_ver,
            pub_rev_id,
            instr,
        ) in existing_agents:
            current_tools = {
                str(r[0])
                for r in conn.execute(
                    "SELECT tool_name FROM app.agent_tool_grants WHERE department_agent_id = %s",
                    (agent_id,),
                ).fetchall()
            }
            missing_tools = [t for t in PREDICTIVE_TOOLS if t not in current_tools]
            needs_instr = PREDICTIVE_INSTRUCTION_MARKER not in (instr or "")
            print(
                f"  {dept_code} ({dept_name}): status={status}, missing_tools={missing_tools}, "
                f"needs_instructions={needs_instr}"
            )

            if not args.apply or (not missing_tools and not needs_instr):
                continue

            for tool_name in missing_tools:
                conn.execute(
                    """
                    INSERT INTO app.agent_tool_grants (
                        department_agent_id, tool_name, permission_mode, scope_patterns, constraints
                    ) VALUES (%s, %s, 'allow', ARRAY[]::text[], '{}'::jsonb)
                    """,
                    (agent_id, tool_name),
                )

            new_instr = (instr or "").rstrip()
            if needs_instr:
                new_instr = new_instr + PREDICTIVE_INSTRUCTION_BLOCK

            new_draft_ver = int(draft_ver or 1) + 1
            conn.execute(
                """
                UPDATE app.department_agents
                SET instructions = %s, draft_version = %s, updated_at = now()
                WHERE id = %s
                """,
                (new_instr, new_draft_ver, agent_id),
            )

            if pub_rev_id is not None:
                rev_row = conn.execute(
                    """
                    SELECT revision_number, config_snapshot, published_by, published_by_email
                    FROM app.department_agent_revisions
                    WHERE id = %s
                    """,
                    (pub_rev_id,),
                ).fetchone()
                if rev_row is not None:
                    old_rev_num, snap_raw, pub_by, pub_email = rev_row
                    snap: dict[str, Any] = dict(snap_raw or {})
                    grants_list = list(snap.get("tool_grants") or [])
                    seen_names = {str(g.get("tool_name")) for g in grants_list}
                    for t_name in PREDICTIVE_TOOLS:
                        if t_name not in seen_names:
                            grants_list.append(
                                {
                                    "tool_name": t_name,
                                    "permission_mode": "allow",
                                    "scope_patterns": [],
                                    "constraints": {},
                                }
                            )
                    snap["tool_grants"] = grants_list
                    snap["instructions"] = new_instr
                    snap_json = json.dumps(snap, sort_keys=True, ensure_ascii=False)
                    digest = hashlib.sha256(snap_json.encode("utf-8")).hexdigest()
                    new_rev_num = int(old_rev_num) + 1
                    new_rev_id = conn.execute(
                        """
                        INSERT INTO app.department_agent_revisions (
                            department_agent_id, department_id, revision_number,
                            source_draft_version, config_snapshot, content_sha256,
                            publish_note, published_by, published_by_email
                        ) VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)
                        RETURNING id
                        """,
                        (
                            agent_id,
                            dept_id,
                            new_rev_num,
                            new_draft_ver,
                            snap_json,
                            digest,
                            "Enable read-only predictive.* intelligence tools & guidance",
                            pub_by,
                            pub_email,
                        ),
                    ).fetchone()[0]
                    conn.execute(
                        """
                        UPDATE app.department_agents
                        SET active_published_revision_id = %s, updated_at = now()
                        WHERE id = %s
                        """,
                        (new_rev_id, agent_id),
                    )
            updated.append(str(dept_code))

        if args.apply:
            print(f"Updated and published revisions for: {updated}")
        else:
            print("Dry-run complete. Re-run with --apply to write changes.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
