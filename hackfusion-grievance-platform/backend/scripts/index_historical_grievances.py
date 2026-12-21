"""Repeatable dry-run / controlled batch indexer for official mock_grievance_history.csv.

Usage:
    python scripts/index_historical_grievances.py --department D002 --max-records 10 --dry-run
    python scripts/index_historical_grievances.py --department D002 --max-records 10 --live

NEVER writes to hosted Supabase. Defaults strictly to `--dry-run`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.features.department_ai.embedding_client import HttpxEmbeddingTransport
from app.features.department_ai.historical_case_retrieval import build_historical_embedding_index


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dry-run / bounded historical grievance indexer")
    parser.add_argument("--department", type=str, default=None, help="Department code (e.g., D002)")
    parser.add_argument("--max-records", type=int, default=25, help="Max records per batch (<=200)")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Invoke configured embedding provider (default is safe --dry-run)",
    )
    args = parser.parse_args(argv)

    transport = HttpxEmbeddingTransport(get_settings()) if args.live else None
    report = build_historical_embedding_index(
        department_id=args.department,
        transport=transport,
        max_records=args.max_records,
        dry_run=not args.live,
    )
    print(
        json.dumps(
            {
                "dry_run": report.dry_run,
                "total_scanned": report.total_scanned,
                "eligible_non_sensitive": report.eligible_non_sensitive,
                "skipped_sensitive_or_open": report.skipped_sensitive_or_open,
                "deduplicated_unchanged": report.deduplicated_unchanged,
                "embedded_count": report.embedded_count,
                "embedding_model": report.embedding_model,
                "embedding_version": report.embedding_version,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
