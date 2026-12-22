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
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from app.features.ai_case.guardrails import redact_secrets
from app.features.department_ai.embedding_client import EmbeddingTransport, cosine_similarity

RetrievalMode = Literal[
    "semantic_vector",
    "hybrid_semantic_lexical",
    "multilingual_lexical_historical_reference",
    "unavailable",
]

# Unicode-aware tokenizer preserving ASCII words and Devanagari (Marathi/Hindi) scripts.
_TOKEN_RE = re.compile(r"[A-Za-z0-9\u0900-\u097F]{2,}")
_DEFAULT_HISTORY_CSV = (
    Path(__file__).resolve().parents[4] / "data" / "source" / "mock_grievance_history.csv"
)
_DEFAULT_VECTOR_INDEX_PATH = (
    Path(__file__).resolve().parents[3] / "data" / "generated" / "historical_embeddings.json"
)


def save_historical_embedding_index(
    entries: list[HistoricalEmbeddingIndexEntry] | tuple[HistoricalEmbeddingIndexEntry, ...],
    path: Path | None = None,
) -> Path:
    """Persist fingerprinted historical embedding entries to a local JSON index file."""
    import json

    target = path or _DEFAULT_VECTOR_INDEX_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = [
        {
            "grievance_id": e.grievance_id,
            "department_id": e.department_id,
            "category_id": e.category_id,
            "content_sha256": e.content_sha256,
            "embedding_model": e.embedding_model,
            "embedding_version": e.embedding_version,
            "dimensions": e.dimensions,
            "vector": list(e.vector),
            "broad_location_taluka": e.broad_location_taluka,
            "broad_location_locality": e.broad_location_locality,
            "status": e.status,
            "resolution_summary": e.resolution_summary,
            "sla_days": e.sla_days,
        }
        for e in entries
    ]
    tmp_path = target.with_suffix(target.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload), encoding="utf-8")
    tmp_path.replace(target)
    return target


def load_historical_embedding_index(
    path: Path | None = None,
) -> list[HistoricalEmbeddingIndexEntry]:
    """Load persisted historical embedding entries if present; returns [] otherwise."""
    import json

    target = path or _DEFAULT_VECTOR_INDEX_PATH
    if not target.exists():
        return []
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(raw, list):
        return []
    entries: list[HistoricalEmbeddingIndexEntry] = []
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("vector"), list):
            continue
        entries.append(
            HistoricalEmbeddingIndexEntry(
                grievance_id=str(item.get("grievance_id") or ""),
                department_id=str(item.get("department_id") or ""),
                category_id=str(item.get("category_id") or ""),
                content_sha256=str(item.get("content_sha256") or ""),
                embedding_model=str(item.get("embedding_model") or ""),
                embedding_version=str(item.get("embedding_version") or ""),
                dimensions=int(item.get("dimensions") or len(item["vector"])),
                vector=tuple(float(v) for v in item["vector"]),
                broad_location_taluka=str(item.get("broad_location_taluka") or ""),
                broad_location_locality=str(item.get("broad_location_locality") or ""),
                status=str(item.get("status") or ""),
                resolution_summary=str(item.get("resolution_summary") or ""),
                sla_days=item.get("sla_days"),
            )
        )
    return entries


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
    retrieval_mode: RetrievalMode = "multilingual_lexical_historical_reference"
    is_authoritative_policy: Literal[False] = False
    record_origin: str = "mock_grievance_history.csv"


@dataclass(frozen=True)
class HistoricalEmbeddingIndexEntry:
    grievance_id: str
    department_id: str
    category_id: str
    content_sha256: str
    embedding_model: str
    embedding_version: str
    dimensions: int
    vector: tuple[float, ...]
    broad_location_taluka: str
    broad_location_locality: str
    status: str
    resolution_summary: str
    sla_days: int | None


@dataclass(frozen=True)
class HistoricalIngestionReport:
    total_scanned: int
    eligible_non_sensitive: int
    skipped_sensitive_or_open: int
    deduplicated_unchanged: int
    embedded_count: int
    dry_run: bool
    embedding_model: str | None
    embedding_version: str | None
    entries: tuple[HistoricalEmbeddingIndexEntry, ...] = ()


def _content_fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def build_historical_embedding_index(
    *,
    department_id: str | None = None,
    csv_path: Path | None = None,
    existing_fingerprints: dict[str, str] | None = None,
    transport: EmbeddingTransport | None = None,
    max_records: int = 25,
    dry_run: bool = True,
) -> HistoricalIngestionReport:
    """Safely prepare or build fingerprinted embeddings for eligible historical grievances.

    - Excludes sensitive / identity-hiding and non-terminal rows.
    - Deduplicates unchanged rows via `existing_fingerprints` (`grievance_id -> sha256`).
    - Defaults to `dry_run=True` and bounds provider calls via `max_records`.
    """
    target_path = csv_path or _DEFAULT_HISTORY_CSV
    if not target_path.exists():
        return HistoricalIngestionReport(
            total_scanned=0,
            eligible_non_sensitive=0,
            skipped_sensitive_or_open=0,
            deduplicated_unchanged=0,
            embedded_count=0,
            dry_run=dry_run,
            embedding_model=None,
            embedding_version=None,
        )
    dept_norm = department_id.strip().upper() if department_id else None
    seen = existing_fingerprints or {}
    total = 0
    eligible = 0
    skipped = 0
    dedup = 0
    pending: list[dict[str, Any]] = []

    with target_path.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            total += 1
            row_dept = str(row.get("department_id") or "").strip().upper()
            if dept_norm and row_dept != dept_norm:
                continue
            status = str(row.get("status") or "").strip()
            sensitive = str(row.get("sensitive") or "").strip().lower() in {"true", "1", "yes"}
            identity_hiding = str(row.get("identity_hiding") or "").strip().lower() in {
                "true",
                "1",
                "yes",
            }
            if status not in {"Resolved", "Closed"} or sensitive or identity_hiding:
                skipped += 1
                continue
            eligible += 1
            gid = str(row.get("grievance_id") or "").strip()
            text = " ".join(
                [
                    str(row.get("complaint_text") or "").strip(),
                    str(row.get("category") or "").strip(),
                    str(row.get("subcategory") or "").strip(),
                    str(row.get("resolution_text") or "").strip(),
                ]
            ).strip()
            fp = _content_fingerprint(text)
            if gid and seen.get(gid) == fp:
                dedup += 1
                continue
            if len(pending) < max(1, min(max_records, 200)):
                sla_raw = str(row.get("sla_days") or "").strip()
                pending.append(
                    {
                        "grievance_id": gid,
                        "department_id": row_dept,
                        "category_id": str(row.get("category_id") or "").strip(),
                        "text": text,
                        "fp": fp,
                        "taluka": str(row.get("broad_location_taluka") or "").strip(),
                        "locality": str(row.get("broad_location_locality") or "").strip(),
                        "status": status,
                        "resolution_summary": redact_secrets(
                            str(row.get("resolution_text") or "").strip()
                        )[:300],
                        "sla_days": int(sla_raw) if sla_raw.isdigit() else None,
                    }
                )

    entries: list[HistoricalEmbeddingIndexEntry] = []
    model_name: str | None = None
    model_version: str | None = None
    if not dry_run and transport is not None and transport.is_configured() and pending:
        vectors = transport.embed_texts(
            [p["text"] for p in pending],
            task_type="RETRIEVAL_DOCUMENT",
        )
        model_name = transport.model_name
        model_version = transport.model_version
        for p, vec in zip(pending, vectors, strict=True):
            entries.append(
                HistoricalEmbeddingIndexEntry(
                    grievance_id=p["grievance_id"],
                    department_id=p["department_id"],
                    category_id=p["category_id"],
                    content_sha256=p["fp"],
                    embedding_model=vec.model_name,
                    embedding_version=vec.model_version,
                    dimensions=vec.dimensions,
                    vector=tuple(vec.values),
                    broad_location_taluka=p["taluka"],
                    broad_location_locality=p["locality"],
                    status=p["status"],
                    resolution_summary=p["resolution_summary"],
                    sla_days=p["sla_days"],
                )
            )
    return HistoricalIngestionReport(
        total_scanned=total,
        eligible_non_sensitive=eligible,
        skipped_sensitive_or_open=skipped,
        deduplicated_unchanged=dedup,
        embedded_count=len(entries),
        dry_run=dry_run,
        embedding_model=model_name,
        embedding_version=model_version,
        entries=tuple(entries),
    )


def search_historical_grievances_hybrid(
    *,
    department_id: str,
    query: str,
    index_entries: list[HistoricalEmbeddingIndexEntry] | None = None,
    transport: EmbeddingTransport | None = None,
    category_id: str | None = None,
    top_k: int = 3,
    min_similarity: float = 0.2,
    csv_path: Path | None = None,
) -> tuple[list[HistoricalCaseReference], RetrievalMode]:
    """Hybrid semantic + multilingual lexical retrieval with honest mode reporting."""
    lexical_hits = search_historical_grievances(
        department_id=department_id,
        query=query,
        category_id=category_id,
        top_k=max(top_k * 2, 6),
        csv_path=csv_path,
    )
    if not index_entries or transport is None or not transport.is_configured():
        return lexical_hits[: max(1, min(top_k, 10))], (
            "multilingual_lexical_historical_reference" if lexical_hits else "unavailable"
        )

    dept_norm = department_id.strip().upper()
    cat_norm = category_id.strip().lower() if category_id else None
    try:
        q_vec = transport.embed_texts([query], task_type="RETRIEVAL_QUERY")[0]
    except Exception:
        return lexical_hits[: max(1, min(top_k, 10))], (
            "multilingual_lexical_historical_reference" if lexical_hits else "unavailable"
        )

    lex_by_id = {h.grievance_id: h.score for h in lexical_hits}
    scored: dict[str, HistoricalCaseReference] = {}
    for entry in index_entries:
        if entry.department_id.upper() != dept_norm:
            continue
        if cat_norm and entry.category_id.lower() != cat_norm:
            continue
        if entry.dimensions != q_vec.dimensions or entry.embedding_model != q_vec.model_name:
            continue
        sem = cosine_similarity(q_vec.values, list(entry.vector))
        lex = lex_by_id.get(entry.grievance_id, 0.0)
        if sem < min_similarity and lex == 0.0:
            continue
        combined = round(min(1.0, (0.7 * max(0.0, sem)) + (0.3 * lex)), 4)
        mode: RetrievalMode = "hybrid_semantic_lexical" if lex > 0 else "semantic_vector"
        scored[entry.grievance_id] = HistoricalCaseReference(
            grievance_id=entry.grievance_id,
            category_id=entry.category_id,
            department_id=entry.department_id,
            broad_location_taluka=entry.broad_location_taluka,
            broad_location_locality=entry.broad_location_locality,
            status=entry.status,
            resolution_summary=entry.resolution_summary,
            sla_days=entry.sla_days,
            score=combined,
            retrieval_mode=mode,
        )

    for h in lexical_hits:
        if h.grievance_id not in scored:
            scored[h.grievance_id] = HistoricalCaseReference(
                grievance_id=h.grievance_id,
                category_id=h.category_id,
                department_id=h.department_id,
                broad_location_taluka=h.broad_location_taluka,
                broad_location_locality=h.broad_location_locality,
                status=h.status,
                resolution_summary=h.resolution_summary,
                sla_days=h.sla_days,
                score=round(0.3 * h.score, 4),
                retrieval_mode="multilingual_lexical_historical_reference",
            )

    ranked = sorted(scored.values(), key=lambda r: (-r.score, r.grievance_id))[
        : max(1, min(top_k, 10))
    ]
    if not ranked:
        return [], "unavailable"
    modes = {r.retrieval_mode for r in ranked}
    if "hybrid_semantic_lexical" in modes:
        overall: RetrievalMode = "hybrid_semantic_lexical"
    elif "semantic_vector" in modes:
        overall = "semantic_vector"
    else:
        overall = "multilingual_lexical_historical_reference"
    return ranked, overall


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
