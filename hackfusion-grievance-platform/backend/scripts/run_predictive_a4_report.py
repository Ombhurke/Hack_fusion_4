"""Read-only CLI generating Dev A / A4 predictive report over the 800 synthetic history rows.

Zero database writes, zero LLM calls, zero fabricated forecasts.
Usage (from `backend/`):
  .venv/Scripts/python.exe scripts/run_predictive_a4_report.py
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.features.specialists.canonical_data import load_canonical_dataset  # noqa: E402
from app.features.v4_recurrence.predictive_a4 import (  # noqa: E402
    build_predictive_a4_report,
    records_from_canonical_history,
)


def main() -> int:
    snap = load_canonical_dataset()
    records = records_from_canonical_history(snap)
    max_sub = max((r.submission_date for r in records), default=date(2026, 12, 29))
    report = build_predictive_a4_report(
        records,
        data_origin="SYNTHETIC_HISTORY_BROAD_AREA",
        reference_date=max_sub,
        window_days=365,
        min_sample_size=5,
        hotspot_min_distinct=3,
    )
    payload = report.model_dump(mode="json")
    payload["hotspots_top_5"] = payload.pop("hotspots")[:5]
    payload["duration_by_category_count"] = len(payload.pop("duration_by_category"))
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
