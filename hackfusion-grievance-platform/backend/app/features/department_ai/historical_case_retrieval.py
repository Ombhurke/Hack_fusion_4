"""Read-only multilingual retrieval over official HackFusion historical grievance dataset.

Historical resolutions are strictly advisory reference material — NEVER authoritative
government SOPs or policies. Sensitive and identity-hiding rows are excluded from
general retrieval, and department isolation is always enforced.

NOTE: This module uses Unicode/Devanagari-aware lexical matching with an explicit
cross-language civic synonym bridge (English / Hindi / Marathi) and honestly reports
`retrieval_mode="multilingual_lexical_historical_reference"` — it never claims to be
semantic vector embedding retrieval.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.features.ai_case.guardrails import redact_secrets

# Unicode-aware tokenizer preserving ASCII words and Devanagari (Marathi/Hindi) scripts.
_TOKEN_RE = re.compile(r"[A-Za-z0-9\u0900-\u097F]{2,}")
_DEFAULT_HISTORY_CSV = (
    Path(__file__).resolve().parents[4] / "data" / "source" / "mock_grievance_history.csv"
)

# Focused civic domain cross-language bridge (en <-> hi <-> mr) so Marathi/Hindi queries
# match English-stored historical records without pretending to be neural embeddings.
_CIVIC_SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"water", "supply", "pipeline", "tank", "पाणी", "पुरवठा", "जल", "पाईप", "नल"}),
    frozenset({"leak", "leakage", "burst", "गळती", "लीक", "फुटली", "रिसाव"}),
    frozenset({"road", "pothole", "damage", "रस्ता", "खड्डा", "खड्डे", "सड़क", "गड्ढा"}),
    frozenset({"sewage", "drain", "drainage", "overflow", "सांडपाणी", "नाला", "गटार", "सीवेज"}),
    frozenset({"garbage", "waste", "sanitation", "clean", "कचरा", "स्वच्छता", "सफाई", "कूड़ा"}),
    frozenset(
        {"light", "streetlight", "lamp", "dark", "पथदिवे", "दिवा", "लाइट", "बिजली", "स्ट्रीटलाइट"}
    ),
    frozenset({"school", "शाळा", "स्कूल", "विद्यालय"}),
    frozenset({"pressure", "दाब", "दबाव"}),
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
    retrieval_mode: Literal["multilingual_lexical_historical_reference"] = (
        "multilingual_lexical_historical_reference"
    )
    is_authoritative_policy: Literal[False] = False
    record_origin: str = "mock_grievance_history.csv"


def _tokenize_multilingual(text: str) -> set[str]:
    return set(_TOKEN_RE.findall((text or "").lower()))


def _expand_query_tokens(tokens: set[str]) -> set[str]:
    expanded = set(tokens)
    for tok in tokens:
        for group in _CIVIC_SYNONYM_GROUPS:
            if tok in group or any(g in tok for g in group if len(g) >= 3):
                expanded.update(group)
    return expanded


def search_historical_grievances(
    *,
    department_id: str,
    query: str,
    category_id: str | None = None,
    top_k: int = 3,
    csv_path: Path | None = None,
) -> list[HistoricalCaseReference]:
    """Return top-k resolved/closed historical references scoped strictly to one department."""
    target_path = csv_path or _DEFAULT_HISTORY_CSV
    if not target_path.exists():
        return []
    raw_tokens = _tokenize_multilingual(query)
    if not raw_tokens:
        return []
    q_expanded = _expand_query_tokens(raw_tokens)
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
                    str(row.get("category") or ""),
                    str(row.get("subcategory") or ""),
                    str(row.get("resolution_text") or ""),
                ]
            )
            doc_tokens = _tokenize_multilingual(doc_text)
            direct_overlap = raw_tokens & doc_tokens
            expanded_overlap = q_expanded & doc_tokens
            if not expanded_overlap:
                continue
            # Prefer direct token matches; cross-language bridge matches score cleanly in (0, 1].
            raw_score = (len(direct_overlap) * 1.5 + len(expanded_overlap) * 0.5) / max(
                1.0, len(raw_tokens) * 1.5
            )
            score = round(min(1.0, raw_score), 4)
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
