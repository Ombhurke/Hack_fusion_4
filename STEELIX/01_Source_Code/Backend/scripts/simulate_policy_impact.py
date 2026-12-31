"""Read-only deterministic policy diff & impact simulator CLI (Dev A / A2).

Never writes to the database and never calls any LLM or communication provider.
Usage (from `backend/`):
  .venv/Scripts/python.exe scripts/simulate_policy_impact.py --from V1 --to V2
  .venv/Scripts/python.exe scripts/simulate_policy_impact.py --from V3 --to V4 --fixtures-csv V4
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
POLICY_DIR = REPO_ROOT / "HackFusion_Policy_Updates"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.features.versioned_policy import (  # noqa: E402
    DEFAULT_DEMO_DATE,
    load_fixture_cases_from_csv,
    load_policy_snapshot,
    simulate_policy_change,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only policy diff & impact simulator.")
    parser.add_argument("--from", dest="from_ver", choices=("V1", "V2", "V3", "V4"), default="V1")
    parser.add_argument("--to", dest="to_ver", choices=("V2", "V3", "V4"), default="V4")
    parser.add_argument(
        "--fixtures-csv",
        choices=("V2", "V3", "V4"),
        help="Optional policy_cases.csv snapshot to evaluate OPEN cases offline.",
    )
    parser.add_argument("--demo-date", default=DEFAULT_DEMO_DATE.isoformat())
    parser.add_argument("--max-samples", type=int, default=5)
    args = parser.parse_args(argv)

    from_snap = load_policy_snapshot(
        args.from_ver,
        repo_root=REPO_ROOT,
        policy_updates_dir=POLICY_DIR,
    )
    to_snap = load_policy_snapshot(
        args.to_ver,
        repo_root=REPO_ROOT,
        policy_updates_dir=POLICY_DIR,
    )
    demo_dt = date.fromisoformat(args.demo_date)

    if args.fixtures_csv:
        cases = load_fixture_cases_from_csv(
            POLICY_DIR / args.fixtures_csv / "policy_cases.csv",
            states=("OPEN",),
        )
    else:
        cases = [
            {
                "case_ref": "DEMO-C001-NANDED",
                "category_id": "C001",
                "taluka_name": "Nanded",
                "submitted_date": date(2026, 12, 26),
                "answers": {"landmark": "Civil Hospital Gate"},
            },
            {
                "case_ref": "DEMO-C001-MUDKHED",
                "category_id": "C001",
                "taluka_name": "Mudkhed",
                "submitted_date": date(2026, 12, 26),
                "answers": {"landmark": "Bus Stand"},
            },
        ]

    result = simulate_policy_change(
        from_snap,
        to_snap,
        cases,
        demo_date=demo_dt,
        max_samples=args.max_samples,
    )
    payload = result.model_dump()
    payload["diff_count"] = len(result.diff_entries)
    payload["diff_entries_preview"] = [d.model_dump() for d in result.diff_entries[:5]]
    payload.pop("diff_entries", None)
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
