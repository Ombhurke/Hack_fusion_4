"""Read-only multilingual retrieval over official HackFusion historical grievance dataset.

Historical records are strictly advisory reference material — NEVER authoritative
government policies, routing overrides, canned citizen replies, or proof of repair.
- Sensitive and identity-hiding rows (127 / 800) are excluded from general retrieval.
- Eligible non-sensitive corpus: 673 rows (577 unique complaint texts):
    - 435 Resolved/Closed rows (391 unique texts) -> `resolution_precedent`
    - 238 Open rows -> `classification_example_only` (NEVER resolution precedents!)
- Embedding input is deduplicated by normalized `complaint_text` while retaining ALL
  original `grievance_id` row IDs and labels (`source_row_ids`).
- Actual elapsed durations are computed strictly from `resolution_date - submission_date`
  and explicitly labeled `duration_basis="calendar_days"` (never `sla_days`).
- Reports retrieval mode honestly (`semantic_vector`, `hybrid_semantic_lexical`,
  `multilingual_lexical_historical_reference`, or `unavailable`) with explicit abstention.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from app.core.paths import resolve_backend_dir, resolve_repo_root
from typing import Any, Literal

from app.features.ai_case.guardrails import redact_secrets
from app.features.department_ai.embedding_client import EmbeddingTransport, cosine_similarity

RetrievalMode = Literal[
    "semantic_vector",
    "hybrid_semantic_lexical",
    "multilingual_lexical_historical_reference",
    "unavailable",
]
UsageRole = Literal["resolution_precedent", "classification_example_only"]

# Unicode-aware tokenizer preserving ASCII words and Devanagari (Marathi/Hindi) scripts.
_TOKEN_RE = re.compile(r"[A-Za-z0-9\u0900-\u097F]{2,}")
_DEFAULT_HISTORY_CSV = (
    resolve_repo_root() / "data" / "source" / "mock_grievance_history.csv"
)
_DEFAULT_VECTOR_INDEX_PATH = (
    resolve_backend_dir() / "data" / "generated" / "historical_embeddings.json"
)

# Conservative relevance thresholds (explicit abstention below threshold).
DEFAULT_MIN_VECTOR_SIMILARITY = 0.68
DEFAULT_MIN_LEXICAL_SCORE = 0.25

# Non-discriminative filler / broad geography tokens excluded so location words alone
# (e.g. "near Bhokar market") cannot cause unrelated categories to match.
_NON_ISSUE_TOKENS: frozenset[str] = frozenset(
    {
        # Common function words & prepositions (prevent e.g. 'at' matching unrelated rows)
        "at", "in", "on", "of", "to", "by", "is", "it", "no", "as", "or", "an",
        "be", "we", "up", "do", "my", "so", "if", "me", "go", "am", "us", "he",
        "the", "and", "for", "with", "from", "near", "not", "are", "was", "were",
        "have", "has", "had", "been", "this", "that", "here", "there", "very",
        "into", "over", "after", "under", "about", "also", "please", "kindly",
        # Generic complaint modifiers / time words (must NOT match unrelated issues alone)
        "broken", "damaged", "working", "stopped", "delayed", "missing", "repeated",
        "issue", "problem", "concern", "complaint", "grievance", "service", "request",
        "poor", "bad", "high", "low", "new", "old", "big", "large", "small",
        "since", "days", "day", "week", "weeks", "month", "months", "today", "night",
        "one", "two", "three", "four", "five", "still", "more", "some", "many",
        # Broad locations / generic nouns / 16 Nanded talukas
        "area", "ward", "town", "market", "gate", "main", "stand", "zone", "locality",
        "city", "village", "place", "outside", "inside", "front", "behind", "corner",
        "nanded", "ardhapur", "bhokar", "biloli", "degloor", "dharmabad", "hadgaon",
        "himayatnagar", "kandhar", "kinwat", "loha", "mahur", "mudkhed",
        "mukhed", "naigaon", "umri",
        # Devanagari fillers
        "मध्ये", "आहे", "आहेत", "आणि", "येथे", "नाही", "बंद", "असून", "खूप",
        "में", "और", "है", "हैं", "की", "का", "के", "से", "को", "पर", "एक", "नहीं",
    }
)

# Exact-token civic domain cross-language bridge (en <-> hi <-> mr).
# No loose substring matching (prevents e.g. 'streetlight' matching 'water').
_CIVIC_SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset(
        {
            "water", "supply", "pipeline", "tank", "tap",
            "पाणी", "पुरवठा", "जल", "पाईप", "नल", "पानी", "जलापूर्ति", "पाइपलाइन",
        }
    ),
    frozenset({"leak", "leakage", "burst", "गळती", "लीक", "फुटली", "रिसाव", "लीकेज"}),
    frozenset({"pressure", "दाब", "दबाव"}),
    frozenset(
        {
            "road", "roads", "pothole", "potholes", "footpath", "sidewalk",
            "रस्ता", "रस्ते", "खड्डा", "खड्डे", "सड़क", "सड़कें", "गड्ढा", "गड्ढे",
        }
    ),
    frozenset(
        {
            "sewage", "drain", "drainage", "overflow", "blocked",
            "सांडपाणी", "नाला", "गटार", "नाली", "सीवेज", "जलभराव",
        }
    ),
    frozenset(
        {
            "garbage", "waste", "sanitation", "dumping", "litter", "collection",
            "कचरा", "स्वच्छता", "सफाई", "कूड़ा", "कचरापेटी",
        }
    ),
    frozenset(
        {
            "streetlight", "streetlights", "lamp", "bulb",
            "पथदिवे", "पथदिवा", "दिवा", "स्ट्रीटलाइट", "बत्ती", "रोशनी",
        }
    ),
    frozenset({"electricity", "electric", "wire", "shock", "power", "वीज", "बिजली", "तार"}),
    frozenset({"school", "classroom", "शाळा", "स्कूल", "विद्यालय"}),
    frozenset({"hospital", "clinic", "health", "medical", "दवाखाना", "अस्पताल", "स्वास्थ्य"}),
    frozenset({"ration", "pds", "grain", "रेशन", "राशन", "अनाज"}),
    frozenset({"bus", "transport", "shelter", "बस", "परिवहन"}),
    frozenset({"canal", "irrigation", "crop", "agriculture", "शेती", "कालवा", "सिंचाई", "नहर"}),
    frozenset({"veterinary", "cattle", "animal", "पशु", "पशुचिकित्सा"}),
    frozenset({"certificate", "land", "record", "revenue", "जमीन", "महसूल", "प्रमाणपत्र", "भूमि"}),
    frozenset({"park", "garden", "उद्यान", "बगीचा"}),
    frozenset({"panchayat", "village", "ग्रामपंचायत", "पंचायत", "गांव"}),
    frozenset({"flood", "flooding", "storm", "पूर", "बाढ़", "तूफान"}),
)


def _normalize_complaint_key(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def _parse_bool(raw: str | None) -> bool:
    return str(raw or "").strip().lower() in {"true", "1", "yes"}


def _compute_actual_calendar_days(sub_raw: str | None, res_raw: str | None) -> float | None:
    s_txt = str(sub_raw or "").strip()
    r_txt = str(res_raw or "").strip()
    if not s_txt or not r_txt:
        return None
    try:
        sub_d = date.fromisoformat(s_txt)
        res_d = date.fromisoformat(r_txt)
    except ValueError:
        return None
    delta = (res_d - sub_d).days
    return float(delta) if delta >= 0 else None


def _content_fingerprint(text: str) -> str:
    return hashlib.sha256(_normalize_complaint_key(text).encode("utf-8")).hexdigest()[:24]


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
    usage_role: UsageRole = "resolution_precedent"
    actual_resolution_days: float | None = None
    duration_basis: str = "calendar_days"
    source_row_ids: tuple[str, ...] = ()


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
    usage_role: UsageRole = "resolution_precedent"
    actual_resolution_days: float | None = None
    duration_basis: str = "calendar_days"
    source_row_ids: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()


@dataclass(frozen=True)
class HistoricalIngestionReport:
    total_scanned: int
    eligible_non_sensitive: int
    unique_eligible_texts: int
    eligible_resolved_closed: int
    unique_resolved_texts: int
    eligible_open_classification_only: int
    skipped_sensitive_or_identity_hiding: int
    deduplicated_unchanged: int
    embedded_count: int
    dry_run: bool
    embedding_model: str | None
    embedding_version: str | None
    entries: tuple[HistoricalEmbeddingIndexEntry, ...] = ()


@dataclass(frozen=True)
class HistoricalRetrievalResult:
    """Explicit retrieval result carrying honesty mode and abstention metadata."""

    references: list[HistoricalCaseReference]
    retrieval_mode: RetrievalMode
    abstained: bool
    abstention_reason: str | None = None
    scope: Literal["pre_routing_cross_dept_history", "post_routing_department_history"] = (
        "post_routing_department_history"
    )


def save_historical_embedding_index(
    entries: list[HistoricalEmbeddingIndexEntry] | tuple[HistoricalEmbeddingIndexEntry, ...],
    path: Path | None = None,
) -> Path:
    """Persist deduplicated, provenance-tagged historical embedding entries."""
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
            "usage_role": e.usage_role,
            "actual_resolution_days": e.actual_resolution_days,
            "duration_basis": e.duration_basis,
            "source_row_ids": list(e.source_row_ids) or [e.grievance_id],
            "labels": list(e.labels) or [e.category_id],
        }
        for e in entries
    ]
    tmp_path = target.with_suffix(target.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload), encoding="utf-8")
    tmp_path.replace(target)
    return target


def search_pgvector_top_k_embeddings(
    conn: Any,
    *,
    query_vector: list[float],
    model_name: str,
    model_version: str | None = None,
    department_code: str | None = None,
    top_k: int = 5,
    min_score: float = 0.0,
    include_open_for_classification: bool = False,
) -> list[dict[str, Any]]:
    """Dense top-k retrieval using real PostgreSQL pgvector cosine distance (`<=>`).

    Strictly isolates department (when supplied) and excludes sensitive/identity-hiding
    rows under BOTH DB flags and active V4 policy snapshot (including C005 even on drift).
    """
    from app.features.versioned_policy.evaluator import get_authoritative_protected_category_ids

    if not query_vector or top_k <= 0:
        return []
    safe_k = max(1, min(int(top_k), 50))
    vec_literal = "[" + ",".join(f"{float(v):.8f}" for v in query_vector) + "]"
    protected_ids = sorted(get_authoritative_protected_category_ids("V4"))

    clauses = [
        "COALESCE(h.sensitive, false) = false",
        "COALESCE(h.identity_hiding, false) = false",
        "NOT EXISTS (SELECT 1 FROM app.category_master cm WHERE cm.category_id = h.category_id AND (COALESCE(cm.sensitive, false) = true OR COALESCE(cm.identity_hiding, false) = true))",
        "NOT (UPPER(COALESCE(h.category_id, '')) = ANY(%s))",
        "e.model_name = %s",
    ]
    params: list[Any] = [vec_literal, protected_ids, model_name]
    if model_version:
        clauses.append("e.model_version = %s")
        params.append(model_version)
    if department_code:
        clauses.append("UPPER(COALESCE(h.source_department_id, '')) = %s")
        params.append(department_code.strip().upper())
    if not include_open_for_classification:
        clauses.append("h.status IN ('Resolved', 'Closed')")
    where_sql = " AND ".join(clauses)
    params.extend([vec_literal, safe_k])

    try:
        conn.execute("SAVEPOINT sp_pgvec_topk")
        rows = conn.execute(
            f"""
            SELECT
                e.historical_grievance_id,
                COALESCE(h.source_department_id, ''),
                COALESCE(h.category_id, ''),
                COALESCE(h.broad_location_taluka, ''),
                COALESCE(h.broad_location_locality, ''),
                COALESCE(h.status, ''),
                COALESCE(h.resolution_text, ''),
                h.sla_days,
                (1.0 - (e.embedding <=> %s::vector))::float8 AS cosine_score
            FROM app.historical_embeddings e
            JOIN app.historical_grievances h
              ON h.grievance_id = e.historical_grievance_id
            WHERE {where_sql}
            ORDER BY e.embedding <=> %s::vector ASC
            LIMIT %s
            """,
            tuple(params),
        ).fetchall()
        conn.execute("RELEASE SAVEPOINT sp_pgvec_topk")
    except Exception:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT sp_pgvec_topk")
        except Exception:
            pass
        return []

    results: list[dict[str, Any]] = []
    for r in rows:
        score = float(r[8]) if r[8] is not None else 0.0
        if score < min_score:
            continue
        results.append(
            {
                "historical_grievance_id": str(r[0]),
                "source_department_id": str(r[1]),
                "category_id": str(r[2]),
                "broad_taluka": str(r[3]),
                "broad_locality": str(r[4]),
                "status": str(r[5]),
                "resolution_text": str(r[6]),
                "sla_days": int(r[7]) if r[7] is not None else None,
                "cosine_score": round(score, 6),
                "retrieval_mode": "pgvector_cosine_sql",
            }
        )
    return results


def load_pgvector_historical_embeddings(
    conn: Any,
    *,
    model_name: str,
    model_version: str | None = None,
    department_code: str | None = None,
    include_open_for_classification: bool = False,
) -> list[HistoricalEmbeddingIndexEntry]:
    """Load non-sensitive vector rows from `app.historical_embeddings` (`pgvector 0.8.2`).

    Returns [] cleanly if table is empty or restricted; never leaks sensitive/identity-hiding rows.
    """
    # Enforce historical row flags, authoritative category_master flags, AND active V4 policy
    # snapshot (catches C005 and V2-V4 protected categories even when BOTH DB flags drift).
    from app.features.versioned_policy.evaluator import get_authoritative_protected_category_ids

    protected_ids = sorted(get_authoritative_protected_category_ids("V4"))
    clauses = [
        "COALESCE(h.sensitive, false) = false",
        "COALESCE(h.identity_hiding, false) = false",
        "NOT EXISTS (SELECT 1 FROM app.category_master cm WHERE cm.category_id = h.category_id AND (COALESCE(cm.sensitive, false) = true OR COALESCE(cm.identity_hiding, false) = true))",
        "NOT (UPPER(COALESCE(h.category_id, '')) = ANY(%s))",
        "e.model_name = %s",
    ]
    params: list[Any] = [protected_ids, model_name]
    if model_version:
        clauses.append("e.model_version = %s")
        params.append(model_version)
    if department_code:
        clauses.append("UPPER(COALESCE(h.source_department_id, '')) = %s")
        params.append(department_code.strip().upper())
    if not include_open_for_classification:
        clauses.append("h.status IN ('Resolved', 'Closed')")
    where_sql = " AND ".join(clauses)
    try:
        conn.execute("SAVEPOINT sp_load_hist_pgvec")
        rows = conn.execute(
            f"""
            SELECT
                e.historical_grievance_id,
                COALESCE(h.source_department_id, ''),
                COALESCE(h.category_id, ''),
                e.content_sha256,
                e.model_name,
                e.model_version,
                e.dimensions,
                e.embedding::text,
                COALESCE(h.broad_location_taluka, ''),
                COALESCE(h.broad_location_locality, ''),
                COALESCE(h.status, ''),
                COALESCE(h.resolution_text, ''),
                h.sla_days,
                h.submission_date,
                h.resolution_date
            FROM app.historical_embeddings e
            JOIN app.historical_grievances h
              ON h.grievance_id = e.historical_grievance_id
            WHERE {where_sql}
            LIMIT 800
            """,
            tuple(params),
        ).fetchall()
        conn.execute("RELEASE SAVEPOINT sp_load_hist_pgvec")
    except Exception:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT sp_load_hist_pgvec")
            conn.execute("RELEASE SAVEPOINT sp_load_hist_pgvec")
        except Exception:
            pass
        return []

    out: list[HistoricalEmbeddingIndexEntry] = []
    for r in rows:
        vec_txt = str(r[7] or "").strip().strip("[]")
        if not vec_txt:
            continue
        try:
            vec = tuple(float(x) for x in vec_txt.split(",") if x.strip())
        except ValueError:
            continue
        status_str = str(r[10] or "")
        role: UsageRole = (
            "resolution_precedent"
            if status_str in {"Resolved", "Closed"}
            else "classification_example_only"
        )
        sub_d, res_d = r[13], r[14]
        actual_days = (
            round(float((res_d - sub_d).days), 2)
            if (sub_d is not None and res_d is not None and res_d >= sub_d)
            else None
        )
        gid = str(r[0])
        out.append(
            HistoricalEmbeddingIndexEntry(
                grievance_id=gid,
                department_id=str(r[1]),
                category_id=str(r[2]),
                content_sha256=str(r[3]),
                embedding_model=str(r[4]),
                embedding_version=str(r[5]),
                dimensions=int(r[6] or len(vec)),
                vector=vec,
                broad_location_taluka=str(r[8]),
                broad_location_locality=str(r[9]),
                status=status_str,
                resolution_summary=str(r[11])[:300],
                sla_days=int(r[12]) if r[12] is not None else None,
                usage_role=role,
                actual_resolution_days=actual_days,
                duration_basis="calendar_days",
                source_row_ids=(gid,),
                labels=(),
            )
        )
    return out


def load_historical_embedding_index(
    path: Path | None = None,
) -> list[HistoricalEmbeddingIndexEntry]:
    """Load persisted historical embedding entries if present; returns [] otherwise."""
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
        gid = str(item.get("grievance_id") or "")
        role_raw = str(item.get("usage_role") or "resolution_precedent")
        role: UsageRole = (
            "classification_example_only"
            if role_raw == "classification_example_only"
            else "resolution_precedent"
        )
        entries.append(
            HistoricalEmbeddingIndexEntry(
                grievance_id=gid,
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
                usage_role=role,
                actual_resolution_days=item.get("actual_resolution_days"),
                duration_basis=str(item.get("duration_basis") or "calendar_days"),
                source_row_ids=tuple(str(x) for x in (item.get("source_row_ids") or [gid])),
                labels=tuple(str(x) for x in (item.get("labels") or [])),
            )
        )
    return entries


def build_historical_embedding_index(
    *,
    department_id: str | None = None,
    csv_path: Path | None = None,
    existing_fingerprints: dict[str, str] | None = None,
    transport: EmbeddingTransport | None = None,
    max_records: int = 25,
    include_open_for_classification: bool = True,
    dry_run: bool = True,
) -> HistoricalIngestionReport:
    """Prepare or build deduplicated embeddings for eligible non-sensitive history rows.

    - Excludes sensitive / identity-hiding rows (127 / 800).
    - Separates resolved/closed rows (435 rows / 391 unique texts -> `resolution_precedent`)
      from open rows (238 rows -> `classification_example_only`).
    - Deduplicates embedding input by normalized `complaint_text` (577 unique eligible texts)
      while retaining ALL original `grievance_id` row IDs and category labels.
    - Defaults strictly to `dry_run=True`; NEVER fabricates vectors.
    """
    target_path = csv_path or _DEFAULT_HISTORY_CSV
    if not target_path.exists():
        return HistoricalIngestionReport(
            total_scanned=0,
            eligible_non_sensitive=0,
            unique_eligible_texts=0,
            eligible_resolved_closed=0,
            unique_resolved_texts=0,
            eligible_open_classification_only=0,
            skipped_sensitive_or_identity_hiding=0,
            deduplicated_unchanged=0,
            embedded_count=0,
            dry_run=dry_run,
            embedding_model=None,
            embedding_version=None,
        )

    dept_norm = department_id.strip().upper() if department_id else None
    seen_fps = existing_fingerprints or {}
    total = 0
    eligible = 0
    resolved_count = 0
    open_count = 0
    skipped_sens = 0
    dedup_unchanged = 0

    grouped_by_text: dict[str, dict[str, Any]] = {}
    unique_resolved_keys: set[str] = set()

    with target_path.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            total += 1
            row_dept = str(row.get("department_id") or "").strip().upper()
            if dept_norm and row_dept != dept_norm:
                continue
            if _parse_bool(row.get("sensitive")) or _parse_bool(row.get("identity_hiding")):
                skipped_sens += 1
                continue
            status = str(row.get("status") or "").strip()
            actual_days = _compute_actual_calendar_days(
                row.get("submission_date"), row.get("resolution_date")
            )
            is_resolved = status in {"Resolved", "Closed"} and actual_days is not None
            if not is_resolved and not include_open_for_classification:
                continue

            eligible += 1
            complaint = str(row.get("complaint_text") or "").strip()
            text_key = _normalize_complaint_key(complaint)
            if is_resolved:
                resolved_count += 1
                unique_resolved_keys.add(text_key)
            else:
                open_count += 1

            gid = str(row.get("grievance_id") or "").strip()
            cid = str(row.get("category_id") or "").strip().upper()
            sla_raw = str(row.get("sla_days") or "").strip()
            res_summary = (
                redact_secrets(str(row.get("resolution_text") or "").strip())[:300]
                if is_resolved
                else ""
            )

            if text_key in grouped_by_text:
                grp = grouped_by_text[text_key]
                grp["source_row_ids"].append(gid)
                if cid not in grp["labels"]:
                    grp["labels"].append(cid)
                # Prefer a resolved precedent representative when a duplicate text has both states.
                if is_resolved and grp["usage_role"] != "resolution_precedent":
                    grp["grievance_id"] = gid
                    grp["status"] = status
                    grp["usage_role"] = "resolution_precedent"
                    grp["resolution_summary"] = res_summary
                    grp["actual_resolution_days"] = actual_days
                continue

            grouped_by_text[text_key] = {
                "grievance_id": gid,
                "department_id": row_dept,
                "category_id": cid,
                "text": complaint,
                "fp": _content_fingerprint(complaint),
                "taluka": str(row.get("broad_location_taluka") or "").strip(),
                "locality": str(row.get("broad_location_locality") or "").strip(),
                "status": status,
                "resolution_summary": res_summary,
                "sla_days": int(sla_raw) if sla_raw.isdigit() else None,
                "usage_role": "resolution_precedent" if is_resolved else "classification_example_only",
                "actual_resolution_days": actual_days if is_resolved else None,
                "source_row_ids": [gid],
                "labels": [cid],
            }

    pending: list[dict[str, Any]] = []
    cap = max(1, min(max_records, 600))
    for grp in grouped_by_text.values():
        if seen_fps.get(grp["grievance_id"]) == grp["fp"] or grp["fp"] in seen_fps.values():
            dedup_unchanged += 1
            continue
        if len(pending) < cap:
            pending.append(grp)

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
                    usage_role=p["usage_role"],
                    actual_resolution_days=p["actual_resolution_days"],
                    duration_basis="calendar_days",
                    source_row_ids=tuple(p["source_row_ids"]),
                    labels=tuple(p["labels"]),
                )
            )

    return HistoricalIngestionReport(
        total_scanned=total,
        eligible_non_sensitive=eligible,
        unique_eligible_texts=len(grouped_by_text),
        eligible_resolved_closed=resolved_count,
        unique_resolved_texts=len(unique_resolved_keys),
        eligible_open_classification_only=open_count,
        skipped_sensitive_or_identity_hiding=skipped_sens,
        deduplicated_unchanged=dedup_unchanged,
        embedded_count=len(entries),
        dry_run=dry_run,
        embedding_model=model_name,
        embedding_version=model_version,
        entries=tuple(entries),
    )


def _tokenize_multilingual(text: str) -> set[str]:
    return {t for t in _TOKEN_RE.findall((text or "").lower()) if t not in _NON_ISSUE_TOKENS}


def _expand_query_tokens(tokens: set[str]) -> set[str]:
    """Exact-token synonym expansion (no loose substring matches)."""
    expanded = set(tokens)
    for tok in tokens:
        for group in _CIVIC_SYNONYM_GROUPS:
            if tok in group:
                expanded.update(group)
    return expanded


def search_historical_grievances(
    *,
    department_id: str | None = None,
    query: str,
    category_id: str | None = None,
    top_k: int = 3,
    min_score: float = DEFAULT_MIN_LEXICAL_SCORE,
    allow_cross_department_for_triage: bool = False,
    include_open_for_classification: bool = False,
    csv_path: Path | None = None,
) -> list[HistoricalCaseReference]:
    """Return bounded, relevance-gated historical references (NEVER routing authority).

    - Post-routing (default): requires `department_id` and restricts to that department.
    - Pre-routing (`allow_cross_department_for_triage=True`): searches ONLY shared sanitized
      synthetic history across candidate departments (never private citizen/employee memory).
    - Open/unresolved rows (`classification_example_only`) are returned only when
      `include_open_for_classification=True`, NEVER as resolution precedents.
    """
    if not allow_cross_department_for_triage and not (department_id or "").strip():
        return []
    target_path = csv_path or _DEFAULT_HISTORY_CSV
    if not target_path.exists():
        return []
    raw_tokens = _tokenize_multilingual(query)
    if not raw_tokens:
        return []
    q_expanded = _expand_query_tokens(raw_tokens)
    dept_norm = department_id.strip().upper() if department_id else None
    cat_norm = category_id.strip().lower() if category_id else None
    matches: list[HistoricalCaseReference] = []

    with target_path.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            row_dept = str(row.get("department_id") or "").strip().upper()
            if dept_norm and not allow_cross_department_for_triage and row_dept != dept_norm:
                continue
            if _parse_bool(row.get("sensitive")) or _parse_bool(row.get("identity_hiding")):
                continue
            status = str(row.get("status") or "").strip()
            actual_days = _compute_actual_calendar_days(
                row.get("submission_date"), row.get("resolution_date")
            )
            is_resolved = status in {"Resolved", "Closed"} and actual_days is not None
            if not is_resolved and not include_open_for_classification:
                continue
            row_cat = str(row.get("category_id") or "").strip().lower()
            if cat_norm and row_cat != cat_norm:
                continue
            # Match against complaint + category/subcategory (avoid incidental words in resolution text).
            doc_text = " ".join(
                [
                    str(row.get("complaint_text") or ""),
                    str(row.get("category") or ""),
                    str(row.get("subcategory") or ""),
                ]
            )
            # Require at least one matching issue-bearing token (direct or exact synonym),
            # never pure modifier/preposition coincidence.
            doc_tokens = _tokenize_multilingual(doc_text)
            direct_overlap = raw_tokens & doc_tokens
            expanded_overlap = q_expanded & doc_tokens
            if not expanded_overlap:
                continue
            # Also reject single-token matches if the query contains multiple substantive issue
            # tokens and less than 50% of the query's issue vocabulary overlaps.
            coverage = len(expanded_overlap) / max(1, len(raw_tokens))
            if len(raw_tokens) >= 2 and coverage < 0.5 and not direct_overlap:
                continue
            raw_score = (len(direct_overlap) * 1.5 + len(expanded_overlap) * 0.5) / max(
                1.0, len(raw_tokens) * 1.5
            )
            score = round(min(1.0, raw_score), 4)
            if score < min_score:
                continue
            sla_raw = str(row.get("sla_days") or "").strip()
            gid = str(row.get("grievance_id") or "")
            matches.append(
                HistoricalCaseReference(
                    grievance_id=gid,
                    category_id=str(row.get("category_id") or ""),
                    department_id=row_dept,
                    broad_location_taluka=str(row.get("broad_location_taluka") or ""),
                    broad_location_locality=str(row.get("broad_location_locality") or ""),
                    status=status,
                    resolution_summary=(
                        redact_secrets(str(row.get("resolution_text") or "").strip())[:300]
                        if is_resolved
                        else ""
                    ),
                    sla_days=int(sla_raw) if sla_raw.isdigit() else None,
                    score=score,
                    retrieval_mode="multilingual_lexical_historical_reference",
                    usage_role=(
                        "resolution_precedent" if is_resolved else "classification_example_only"
                    ),
                    actual_resolution_days=actual_days if is_resolved else None,
                    duration_basis="calendar_days",
                    source_row_ids=(gid,),
                )
            )

    matches.sort(key=lambda r: (-r.score, r.grievance_id))
    return matches[: max(1, min(top_k, 10))]


def retrieve_historical_with_abstention(
    *,
    query: str,
    department_id: str | None = None,
    index_entries: list[HistoricalEmbeddingIndexEntry] | None = None,
    transport: EmbeddingTransport | None = None,
    category_id: str | None = None,
    top_k: int = 3,
    min_vector_similarity: float = DEFAULT_MIN_VECTOR_SIMILARITY,
    min_lexical_score: float = DEFAULT_MIN_LEXICAL_SCORE,
    allow_cross_department_for_triage: bool = False,
    include_open_for_classification: bool = False,
    csv_path: Path | None = None,
) -> HistoricalRetrievalResult:
    """Preferred retrieval API with explicit relevance abstention and honest mode reporting."""
    scope: Literal["pre_routing_cross_dept_history", "post_routing_department_history"] = (
        "pre_routing_cross_dept_history"
        if allow_cross_department_for_triage
        else "post_routing_department_history"
    )
    refs, mode = search_historical_grievances_hybrid(
        department_id=department_id or "",
        query=query,
        index_entries=index_entries,
        transport=transport,
        category_id=category_id,
        top_k=top_k,
        min_similarity=min_vector_similarity,
        min_lexical_score=min_lexical_score,
        allow_cross_department_for_triage=allow_cross_department_for_triage,
        include_open_for_classification=include_open_for_classification,
        csv_path=csv_path,
    )
    if not refs or mode == "unavailable":
        return HistoricalRetrievalResult(
            references=[],
            retrieval_mode="unavailable",
            abstained=True,
            abstention_reason=(
                "No eligible non-sensitive historical record cleared the relevance threshold."
            ),
            scope=scope,
        )
    return HistoricalRetrievalResult(
        references=refs,
        retrieval_mode=mode,
        abstained=False,
        abstention_reason=None,
        scope=scope,
    )


def search_historical_grievances_hybrid(
    *,
    department_id: str,
    query: str,
    index_entries: list[HistoricalEmbeddingIndexEntry] | None = None,
    transport: EmbeddingTransport | None = None,
    category_id: str | None = None,
    top_k: int = 3,
    min_similarity: float = DEFAULT_MIN_VECTOR_SIMILARITY,
    min_lexical_score: float = DEFAULT_MIN_LEXICAL_SCORE,
    allow_cross_department_for_triage: bool = False,
    include_open_for_classification: bool = False,
    csv_path: Path | None = None,
) -> tuple[list[HistoricalCaseReference], RetrievalMode]:
    """Hybrid dense-vector + exact-token lexical retrieval with honest abstention."""
    lexical_hits = search_historical_grievances(
        department_id=department_id if not allow_cross_department_for_triage else None,
        query=query,
        category_id=category_id,
        top_k=max(top_k * 2, 6),
        min_score=min_lexical_score,
        allow_cross_department_for_triage=allow_cross_department_for_triage,
        include_open_for_classification=include_open_for_classification,
        csv_path=csv_path,
    )
    if not index_entries or transport is None or not transport.is_configured():
        return lexical_hits[: max(1, min(top_k, 10))], (
            "multilingual_lexical_historical_reference" if lexical_hits else "unavailable"
        )

    dept_norm = department_id.strip().upper() if department_id else ""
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
        if not allow_cross_department_for_triage and dept_norm and entry.department_id.upper() != dept_norm:
            continue
        if cat_norm and entry.category_id.lower() != cat_norm:
            continue
        if entry.usage_role == "classification_example_only" and not include_open_for_classification:
            continue
        if entry.dimensions != q_vec.dimensions or entry.embedding_model != q_vec.model_name:
            continue
        sem = cosine_similarity(q_vec.values, list(entry.vector))
        lex = lex_by_id.get(entry.grievance_id, 0.0)
        if sem < min_similarity:
            continue
        combined = round(min(1.0, (0.8 * max(0.0, sem)) + (0.2 * lex)), 4)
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
            usage_role=entry.usage_role,
            actual_resolution_days=entry.actual_resolution_days,
            duration_basis=entry.duration_basis,
            source_row_ids=entry.source_row_ids or (entry.grievance_id,),
        )

    ranked = sorted(scored.values(), key=lambda r: (-r.score, r.grievance_id))[
        : max(1, min(top_k, 10))
    ]
    if not ranked:
        if lexical_hits:
            return lexical_hits[: max(1, min(top_k, 10))], "multilingual_lexical_historical_reference"
        return [], "unavailable"
    modes = {r.retrieval_mode for r in ranked}
    overall: RetrievalMode = (
        "hybrid_semantic_lexical" if "hybrid_semantic_lexical" in modes else "semantic_vector"
    )
    return ranked, overall
