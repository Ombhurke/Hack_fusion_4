"""Idempotent CLI to validate and activate HackFusion Policy Update snapshots (V2, V3, V4).

Usage examples (from `backend/`):
  .venv/Scripts/python.exe scripts/import_policy_updates.py --version V4
  .venv/Scripts/python.exe scripts/import_policy_updates.py --sequence V2 V3 V4 --apply
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import psycopg

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = _BACKEND_DIR.parent
_POLICY_UPDATES_DIR = _REPO_ROOT / "HackFusion_Policy_Updates"

if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.services.policy_update_service import (  # noqa: E402
    apply_policy_snapshot,
    validate_policy_snapshot_dir,
)


def _resolve_db_url() -> str:
    env_url = os.environ.get("SUPABASE_MIGRATION_DATABASE_URL")
    if env_url:
        return env_url
    settings = get_settings()
    if settings.supabase_migration_database_url:
        return settings.supabase_migration_database_url
    raise RuntimeError(
        "SUPABASE_MIGRATION_DATABASE_URL is not configured; refusing to apply policy snapshot."
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate and optionally apply HackFusion Policy Updates (V2/V3/V4)."
    )
    parser.add_argument(
        "--version",
        choices=("V2", "V3", "V4"),
        help="Single version folder inside HackFusion_Policy_Updates/.",
    )
    parser.add_argument(
        "--sequence",
        nargs="+",
        choices=("V2", "V3", "V4"),
        help="Ordered sequence of version folders to validate/apply (e.g. V2 V3 V4).",
    )
    parser.add_argument(
        "--snapshot-dir",
        type=Path,
        help="Explicit directory containing the four policy CSVs.",
    )
    parser.add_argument(
        "--version-tag",
        type=str,
        help="Override version tag stored in policy_snapshots when using --snapshot-dir.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit validated policy updates to PostgreSQL (default: --dry-run).",
    )
    args = parser.parse_args(argv)

    targets: list[tuple[str, Path]] = []
    if args.snapshot_dir is not None:
        tag = args.version_tag or args.snapshot_dir.name
        targets.append((tag, args.snapshot_dir))
    elif args.sequence:
        targets.extend((ver, _POLICY_UPDATES_DIR / ver) for ver in args.sequence)
    else:
        ver = args.version or "V4"
        targets.append((ver, _POLICY_UPDATES_DIR / ver))

    validated = []
    for tag, folder in targets:
        snap = validate_policy_snapshot_dir(folder, version_tag=tag, dry_run=not args.apply)
        validated.append(snap)
        print(json.dumps(snap.report.to_dict(), indent=2))
        if not snap.report.valid:
            return 1

    if not args.apply:
        return 0

    db_url = _resolve_db_url()
    results = []
    with psycopg.connect(db_url) as conn:
        for snap in validated:
            with conn.transaction():
                res = apply_policy_snapshot(conn, snap)
                results.append(res)

    print(json.dumps({"applied": results}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
