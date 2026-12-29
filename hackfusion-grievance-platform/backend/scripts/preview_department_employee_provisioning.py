"""Dry-run idempotent AI employee provisioning preview for all 28 official departments.

Strictly read-only: NEVER writes to PostgreSQL, NEVER auto-publishes, and NEVER overwrites
existing employee configurations. Derives identity, categories, local-rule counts, and
instructions strictly from the validated active policy snapshot (V4 by default).

Usage:
    python scripts/preview_department_employee_provisioning.py --version V4
    python scripts/preview_department_employee_provisioning.py --version V4 --json-out preview.json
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

from app.features.operations_intelligence.employee_onboarding import (  # noqa: E402
    DEFAULT_APPROVAL_REQUIRED_TOOLS,
    DEFAULT_OPERATIONAL_LIMITS,
    DEFAULT_PROPOSE_ALLOW_TOOLS,
    DEFAULT_READ_ALLOW_TOOLS,
    build_onboarding_preview_from_bundle,
    load_db_onboarding_bundle,
)
from app.features.versioned_policy.evaluator import REPO_ROOT, load_policy_snapshot  # noqa: E402

DEFAULT_TEMPLATE_SLUG = None  # Never invent a nonexistent template slug.
DEFAULT_PERMITTED_TOOLS = (
    *DEFAULT_READ_ALLOW_TOOLS,
    *DEFAULT_PROPOSE_ALLOW_TOOLS,
    *DEFAULT_APPROVAL_REQUIRED_TOOLS,
)
DEFAULT_DAILY_RUN_LIMIT = DEFAULT_OPERATIONAL_LIMITS.max_daily_runs
DEFAULT_MAX_STEPS_PER_RUN = DEFAULT_OPERATIONAL_LIMITS.max_steps_per_run


def build_provisioning_preview(
    version_tag: str = "V4",
    *,
    existing_employees: dict[str, dict[str, Any]] | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Generate a deterministic, reviewable provisioning preview for every official department."""
    snap = load_policy_snapshot(version_tag, repo_root=repo_root)
    existing = existing_employees or {}

    entries: list[dict[str, Any]] = []
    for dept_id in sorted(snap.departments):
        dept = snap.departments[dept_id]
        base_cats = sorted(
            c.category_id
            for c in snap.categories.values()
            if c.responsible_department_id == dept_id
        )
        local_override_rules = sorted(
            f"{r.category_id}@{r.taluka}"
            for r in snap.local_rules.values()
            if r.department_id == dept_id
        )
        sensitive_cats = sorted(
            c.category_id
            for c in snap.categories.values()
            if c.responsible_department_id == dept_id and (c.sensitive or c.identity_hiding)
        )
        talukas = sorted(str(t) for t in dept.get("talukas", []))
        dept_name = str(dept["department_name"])

        instructions = (
            f"You are the Department AI Coordinator for {dept_name} ({dept_id}) "
            f"under active policy snapshot {snap.version_tag} ({snap.snapshot_id}). "
            f"Operate strictly within your authorized base categories ({', '.join(base_cats) or 'local-rule overrides only'}) "
            f"and {len(local_override_rules)} local taluka override rule(s). "
            f"Never override canonical effective policy, invent contractors/recipients, "
            f"skip required evidence, or auto-close sensitive/identity-hiding cases "
            f"({', '.join(sensitive_cats) or 'none'})."
        )

        proposed = {
            "department_id": dept_id,
            "department_name": dept_name,
            "template_slug": DEFAULT_TEMPLATE_SLUG,
            "status_target": "draft_awaiting_admin_publish",
            "auto_publish": False,
            "permitted_tools": list(DEFAULT_PERMITTED_TOOLS),
            "daily_run_limit": DEFAULT_DAILY_RUN_LIMIT,
            "max_steps_per_run": DEFAULT_MAX_STEPS_PER_RUN,
            "base_category_ids": base_cats,
            "local_rule_override_count": len(local_override_rules),
            "local_rule_examples": local_override_rules[:10],
            "sensitive_or_identity_hiding_categories": sensitive_cats,
            "taluka_scope_count": len(talukas),
            "policy_version": snap.version_tag,
            "policy_snapshot_id": snap.snapshot_id,
            "instructions": instructions,
        }

        cur = existing.get(dept_id)
        if cur is None:
            action = "CREATE"
            diff_fields: list[str] = []
        else:
            diff_fields = sorted(
                k
                for k in ("policy_version", "permitted_tools", "daily_run_limit", "instructions")
                if cur.get(k) != proposed.get(k)
            )
            action = "DIFF_REVIEW_REQUIRED" if diff_fields else "NOOP"

        entries.append(
            {
                "action": action,
                "diff_fields": diff_fields,
                "proposed": proposed,
            }
        )

    return {
        "dry_run": True,
        "auto_publish": False,
        "policy_version": snap.version_tag,
        "policy_snapshot_id": snap.snapshot_id,
        "department_count": len(entries),
        "summary": {
            "create": sum(1 for e in entries if e["action"] == "CREATE"),
            "diff_review_required": sum(1 for e in entries if e["action"] == "DIFF_REVIEW_REQUIRED"),
            "noop": sum(1 for e in entries if e["action"] == "NOOP"),
        },
        "departments": entries,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default="V4", help="Validated policy snapshot version (default: V4)")
    parser.add_argument(
        "--from-db",
        action="store_true",
        help="Read active published policy snapshot and reference tables directly from PostgreSQL (read-only).",
    )
    parser.add_argument("--existing-json", type=Path, default=None, help="Optional JSON snapshot of current employees for diffing")
    parser.add_argument("--json-out", type=Path, default=None, help="Optional path to write JSON preview")
    args = parser.parse_args(argv)

    if args.from_db:
        from app.core.config import get_settings
        from app.core.database import open_backend_service_transaction

        settings = get_settings()
        with open_backend_service_transaction(settings) as conn:
            conn.execute("SET TRANSACTION READ ONLY")
            bundle = load_db_onboarding_bundle(conn, settings)
        preview = build_onboarding_preview_from_bundle(bundle)
        diff_count = preview["summary"]["diff"]
    else:
        existing: dict[str, dict[str, Any]] | None = None
        if args.existing_json and args.existing_json.exists():
            existing = json.loads(args.existing_json.read_text(encoding="utf-8"))
        preview = build_provisioning_preview(args.version, existing_employees=existing)
        diff_count = preview["summary"]["diff_review_required"]

    if args.json_out:
        args.json_out.write_text(json.dumps(preview, indent=2), encoding="utf-8")
    print(
        f"Provisioning preview ({preview['policy_version']} / {preview['policy_snapshot_id']}): "
        f"departments={preview['department_count']} "
        f"create={preview['summary']['create']} "
        f"diff={diff_count} "
        f"noop={preview['summary']['noop']} (DRY RUN — NO WRITES)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
