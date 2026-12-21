"""Read-only retrieval over official HackFusion historical grievance reference dataset.

Historical resolutions are strictly advisory reference material — NEVER authoritative
government SOPs or policies. Sensitive and identity-hiding rows are excluded from
general retrieval, and department isolation is always enforced.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.features.ai_case.guardrails import redact_secrets

_TOKEN_RE = re.compile(r"[a-z0-9]{3,}")
_DEFAULT_HISTORY_CSV = (
    Path(__file__).resolve().parents[4] / "data" / "source" / "mock_grievance_history.csv"
)


@dataclass(frozen=True)
class HistoricalCaseReference:
    grievance_id: str
    category_id: str
    department_id: str
    broad_location_taluka: str
    broad_location_locality: str
    status: str
    resolution_summary: str
    sla_days: int | None
    score: float
    retrieval_mode: Literal["lexical_historical_reference"] = "lexical_historical_reference"
    is_authoritative_policy: Literal[False] = False
    record_origin: str = "mock_grievance_history.csv"


def _tokenize(text: str) -> set[str]:
    return set(_TOKEN_RE.findall((text or "").lower()))


def search_historical_grievances(
    *,
    department_id: str,
    query: str,
    category_id: str | None = None,
    top_k: int = 3,
    csv_path: Path | None = None,
) -> list[HistoricalCaseReference]:
    """Return top-k resolved/closed historical references scoped to one department."""
    target_path = csv_path or _DEFAULT_HISTORY_CSV
    if not target_path.exists():
        return []
    q_tokens = _tokenize(query)
    if not q_tokens:
        return []
    dept_norm = department_id.strip().upper()
    cat_norm = category_id.strip().lower() if category_id else None
    matches: list[HistoricalCaseReference] = []

    with target_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            row_dept = str(row.get("department_id") or "").strip().upper()
            if row_dept != dept_norm:
                continue
            status = str(row.get("status") or "").strip()
            if status not in {"Resolved", "Closed"}:
                continue
            sensitive = str(row.get("sensitive") or "").strip().lower() in {"true", "1", "yes"}
            identity_hiding = str(row.get("identity_hiding") or "").strip().lower() in {
                "true",
                "1",
                "yes",
            }
            if sensitive or identity_hiding:
                continue
            row_cat = str(row.get("category_id") or "").strip().lower()
            if cat_norm and row_cat != cat_norm:
                continue
            doc_text = " ".join(
                [
                    str(row.get("complaint_text") or ""),
                    str(row.get("subcategory") or ""),
                    str(row.get("resolution_text") or ""),
                ]
            )
            doc_tokens = _tokenize(doc_text)
            overlap = q_tokens & doc_tokens
            if not overlap:
                continue
            score = round(len(overlap) / max(1, len(q_tokens)), 4)
            sla_raw = str(row.get("sla_days") or "").strip()
            sla_days = int(sla_raw) if sla_raw.isdigit() else None
            matches.append(
                HistoricalCaseReference(
                    grievance_id=str(row.get("grievance_id") or ""),
                    category_id=str(row.get("category_id") or ""),
                    department_id=row_dept,
                    broad_location_taluka=str(row.get("broad_location_taluka") or ""),
                    broad_location_locality=str(row.get("broad_location_locality") or ""),
                    status=status,
                    resolution_summary=redact_secrets(
                        str(row.get("resolution_text") or "").strip()
                    )[:300],
                    sla_days=sla_days,
                    score=score,
                )
            )

    matches.sort(key=lambda r: (-r.score, r.grievance_id))
    return matches[: max(1, min(top_k, 10))]
