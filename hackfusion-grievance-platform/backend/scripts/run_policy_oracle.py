"""Offline deterministic oracle CLI for all 24,000 HackFusion policy_cases.csv rows (Dev A / A1).

Zero database writes, zero LLM calls, zero paid provider usage.
Usage (from `backend/`):
  .venv/Scripts/python.exe scripts/run_policy_oracle.py
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
POLICY_DIR = REPO_ROOT / "HackFusion_Policy_Updates"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.features.versioned_policy.evaluator import (  # noqa: E402
    DEFAULT_DEMO_DATE,
    evaluate_effective_policy,
    evaluate_policy_cases_csv,
    load_policy_snapshot,
)


def main() -> int:
    c001_progression = []
    oracle_runs = []
    total_cases = 0

    for ver in ("V1", "V2", "V3", "V4"):
        snap = load_policy_snapshot(ver, repo_root=REPO_ROOT, policy_updates_dir=POLICY_DIR)
        dec = evaluate_effective_policy(
            snap,
            category_id="C001",
            taluka_name="Nanded",
            submitted_date=DEFAULT_DEMO_DATE,
        )
        c001_progression.append(
            {
                "version": ver,
                "snapshot_id": snap.snapshot_id,
                "department": dec.responsible_department_id,
                "sla_days": dec.sla_days,
                "due_date": dec.due_date.isoformat() if dec.due_date else None,
                "required_fields": list(dec.required_fields),
                "evidence_mode": dec.evidence_mode,
                "escalation_hours": (
                    f"{dec.escalation_supervisor_hours}|{dec.escalation_senior_hours}"
                ),
                "requires_human_review": dec.requires_human_review,
            }
        )

        if ver != "V1":
            csv_path = POLICY_DIR / ver / "policy_cases.csv"
            run = evaluate_policy_cases_csv(
                snap,
                csv_path,
                demo_date=date(2026, 12, 29),
            )
            oracle_runs.append(run.to_dict())
            total_cases += run.total_rows

    output = {
        "demo_date": DEFAULT_DEMO_DATE.isoformat(),
        "total_fixture_cases_evaluated": total_cases,
        "c001_nanded_progression": c001_progression,
        "oracle_runs": oracle_runs,
    }
    print(json.dumps(output, indent=2))
    has_errors = any(bool(r["parse_errors"]) for r in oracle_runs)
    return 1 if has_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
