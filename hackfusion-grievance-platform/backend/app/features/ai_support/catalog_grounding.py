"""Deterministic catalog loading and grievance draft grounding helpers."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction, open_rls_transaction
from app.features.ai_support.schemas import PrefilledGrievanceDraft

_CATALOG_TTL_SECONDS = 60.0
_CACHE_TS: float = 0.0
_CACHE_SNAPSHOT: CatalogSnapshot | None = None


@dataclass(frozen=True)
class CatalogCategoryEntry:
    """Single approved category/subcategory -> responsible department mapping."""

    category_id: str
    category_name: str
    subcategory: str
    department_code: str
    department_name: str
    sla_days: int
    default_priority: str
    required_fields: tuple[str, ...] = ()
    evidence_mode: str | None = None
    sensitive: bool = False
    identity_hiding: bool = False
    auto_resolution_allowed: bool = True
    policy_version: str = "V1"


@dataclass(frozen=True)
class CatalogLocalRuleEntry:
    """Authoritative V2-V4 category+taluka local override."""

    category_id: str
    taluka_name: str
    jurisdiction_id: str | None
    department_code: str
    department_name: str
    sla_days: int
    require_review: bool = False
    policy_version: str = "V4"


@dataclass(frozen=True)
class CatalogJurisdictionEntry:
    """Approved Taluka/Jurisdiction record."""

    id: str
    jurisdiction_code: str
    name: str
    jurisdiction_level: str


@dataclass(frozen=True)
class CatalogSnapshot:
    """Authoritative catalog snapshot loaded from Postgres when available."""

    categories: tuple[CatalogCategoryEntry, ...] = ()
    jurisdictions: tuple[CatalogJurisdictionEntry, ...] = ()
    local_rules: tuple[CatalogLocalRuleEntry, ...] = ()
    policy_version: str = "V1"


_CACHE_STRICT_PROFILE: bool | None = None


def invalidate_catalog_cache() -> None:
    """Immediately drop cached Sahayak catalog/policy snapshot (called on policy activation)."""
    global _CACHE_TS, _CACHE_SNAPSHOT, _CACHE_STRICT_PROFILE
    _CACHE_TS = 0.0
    _CACHE_SNAPSHOT = None
    _CACHE_STRICT_PROFILE = None


def resolve_effective_catalog_policy(
    snapshot: CatalogSnapshot,
    category_id: str,
    *,
    taluka_name: str | None = None,
    jurisdiction_id: str | None = None,
) -> dict[str, Any] | None:
    """Resolve effective category policy (department, SLA, required fields, review) for Sahayak."""
    cid = (category_id or "").strip().upper()
    cat = next((c for c in snapshot.categories if c.category_id.upper() == cid), None)
    if cat is None:
        return None
    taluka_key = " ".join((taluka_name or "").strip().split()).lower()
    if not taluka_key and jurisdiction_id:
        jur = next((j for j in snapshot.jurisdictions if j.id == jurisdiction_id), None)
        if jur is not None:
            taluka_key = jur.name.strip().lower()
    lr: CatalogLocalRuleEntry | None = None
    if jurisdiction_id:
        lr = next(
            (r for r in snapshot.local_rules if r.category_id.upper() == cid and r.jurisdiction_id == jurisdiction_id),
            None,
        )
    if lr is None and taluka_key:
        lr = next(
            (r for r in snapshot.local_rules if r.category_id.upper() == cid and r.taluka_name.strip().lower() == taluka_key),
            None,
        )
    if lr is not None:
        auto_ok = (
            cat.auto_resolution_allowed
            and not cat.sensitive
            and not cat.identity_hiding
            and not lr.require_review
        )
        return {
            "category_id": cat.category_id,
            "department_code": lr.department_code,
            "department_name": lr.department_name,
            "sla_days": lr.sla_days,
            "required_fields": list(cat.required_fields),
            "evidence_mode": cat.evidence_mode,
            "sensitive": cat.sensitive,
            "identity_hiding": cat.identity_hiding,
            "auto_resolution_allowed": auto_ok,
            "requires_human_review": not auto_ok,
            "local_rule_applied": True,
            "policy_version": lr.policy_version or snapshot.policy_version,
        }
    auto_ok = cat.auto_resolution_allowed and not cat.sensitive and not cat.identity_hiding
    return {
        "category_id": cat.category_id,
        "department_code": cat.department_code,
        "department_name": cat.department_name,
        "sla_days": cat.sla_days,
        "required_fields": list(cat.required_fields),
        "evidence_mode": cat.evidence_mode,
        "sensitive": cat.sensitive,
        "identity_hiding": cat.identity_hiding,
        "auto_resolution_allowed": auto_ok,
        "requires_human_review": not auto_ok,
        "local_rule_applied": False,
        "policy_version": cat.policy_version or snapshot.policy_version,
    }


def load_catalog_snapshot(
    *,
    settings: Settings | None = None,
    citizen: AuthenticatedCitizen | None = None,
) -> CatalogSnapshot:
    """Load public categories, responsible departments, local rules, and jurisdictions safely.

    Cache is keyed by `hackfusion_strict_profile` and invalidated immediately on policy
    activation via `invalidate_catalog_cache()`. Never silently falls back to V1 on V4 failure.
    """
    global _CACHE_TS, _CACHE_SNAPSHOT, _CACHE_STRICT_PROFILE
    cfg = settings or get_settings()
    strict_mode = bool(cfg.hackfusion_strict_profile)
    now = time.monotonic()
    if (
        _CACHE_SNAPSHOT is not None
        and _CACHE_STRICT_PROFILE == strict_mode
        and (now - _CACHE_TS) < _CATALOG_TTL_SECONDS
    ):
        return _CACHE_SNAPSHOT

    if not cfg.database_url:
        return CatalogSnapshot()

    from app.services.canonical_catalog_service import is_canonical_nanded_taluka

    try:
        tx = (
            open_rls_transaction(citizen.user_id, settings=cfg)
            if citizen is not None
            else open_backend_service_transaction(cfg)
        )
        with tx as conn:
            cat_rows = conn.execute(
                """
                SELECT
                    cm.category_id,
                    cm.category_name,
                    COALESCE(cm.subcategory, ''),
                    COALESCE(d.source_department_id, ''),
                    d.department_name,
                    cm.sla_days,
                    cm.default_priority,
                    cm.sensitive,
                    cm.identity_hiding,
                    cm.auto_resolution_allowed
                FROM app.category_master cm
                JOIN app.departments d ON d.id = cm.responsible_department_id
                ORDER BY cm.category_id ASC
                LIMIT 150;
                """
            ).fetchall()
            jur_rows = conn.execute(
                """
                SELECT id, jurisdiction_code, name, jurisdiction_level
                FROM app.jurisdictions
                WHERE jurisdiction_level = 'TALUKA'
                ORDER BY name ASC
                LIMIT 400;
                """
            ).fetchall()

            policy_version = "V1"
            req_fields_by_cat: dict[str, tuple[str, ...]] = {}
            ev_mode_by_cat: dict[str, str | None] = {}
            local_rules: list[CatalogLocalRuleEntry] = []
            try:
                conn.execute("SAVEPOINT sp_sahayak_v4")
                snap_row = conn.execute(
                    "SELECT version_tag FROM app.policy_snapshots WHERE is_active = true LIMIT 1"
                ).fetchone()
                if snap_row and snap_row[0]:
                    policy_version = str(snap_row[0])
                ext_rows = conn.execute(
                    "SELECT category_id, required_fields, evidence_mode FROM app.category_master"
                ).fetchall()
                for er in ext_rows:
                    req_fields_by_cat[str(er[0])] = tuple(
                        str(x) for x in (er[1] or []) if str(x).strip()
                    )
                    ev_mode_by_cat[str(er[0])] = str(er[2]) if er[2] else None
                lr_rows = conn.execute(
                    """
                    SELECT
                        plr.category_id,
                        plr.taluka_name,
                        plr.jurisdiction_id,
                        d.source_department_id,
                        d.department_name,
                        plr.sla_days,
                        plr.require_review,
                        plr.policy_version
                    FROM app.policy_local_rules plr
                    JOIN app.departments d ON d.id = plr.department_id
                    ORDER BY plr.category_id ASC, plr.taluka_name ASC
                    """
                ).fetchall()
                local_rules = [
                    CatalogLocalRuleEntry(
                        category_id=str(lr[0]),
                        taluka_name=str(lr[1]),
                        jurisdiction_id=str(lr[2]) if lr[2] else None,
                        department_code=str(lr[3] or ""),
                        department_name=str(lr[4]),
                        sla_days=int(lr[5]),
                        require_review=bool(lr[6]),
                        policy_version=str(lr[7] or policy_version),
                    )
                    for lr in lr_rows
                ]
                conn.execute("RELEASE SAVEPOINT sp_sahayak_v4")
            except Exception as exc:
                try:
                    conn.execute("ROLLBACK TO SAVEPOINT sp_sahayak_v4")
                except Exception:
                    pass
                if strict_mode:
                    raise RuntimeError(
                        f"Active V4 policy context could not be read for Sahayak ({type(exc).__name__}); "
                        "refusing silent V1 fallback."
                    ) from exc

        filtered_jurs = [
            r
            for r in jur_rows
            if not strict_mode or is_canonical_nanded_taluka(str(r[2]))
        ]
        snap = CatalogSnapshot(
            categories=tuple(
                CatalogCategoryEntry(
                    category_id=str(r[0]),
                    category_name=str(r[1]),
                    subcategory=str(r[2] or ""),
                    department_code=str(r[3] or ""),
                    department_name=str(r[4]),
                    sla_days=int(r[5]),
                    default_priority=str(r[6]),
                    sensitive=bool(r[7]) if len(r) > 7 else False,
                    identity_hiding=bool(r[8]) if len(r) > 8 else False,
                    auto_resolution_allowed=bool(r[9]) if len(r) > 9 else True,
                    required_fields=req_fields_by_cat.get(str(r[0]), ()),
                    evidence_mode=ev_mode_by_cat.get(str(r[0])),
                    policy_version=policy_version,
                )
                for r in cat_rows
                if r[5] is not None and int(r[5]) > 0
            ),
            jurisdictions=tuple(
                CatalogJurisdictionEntry(
                    id=str(r[0]),
                    jurisdiction_code=str(r[1]),
                    name=str(r[2]),
                    jurisdiction_level=str(r[3]),
                )
                for r in filtered_jurs
            ),
            local_rules=tuple(local_rules),
            policy_version=policy_version,
        )
        _CACHE_SNAPSHOT = snap
        _CACHE_STRICT_PROFILE = strict_mode
        _CACHE_TS = now
        return snap
    except RuntimeError:
        raise
    except Exception:
        return CatalogSnapshot()


def format_catalog_prompt_context(snapshot: CatalogSnapshot) -> str:
    """Render a compact non-PII catalog + active local-rule index for Sahayak."""
    if not snapshot.categories and not snapshot.jurisdictions:
        return ""
    lines: list[str] = [
        f"LIVE LOKSUNO MASTER CATALOG (active policy={snapshot.policy_version}; "
        "local taluka rules override base department/SLA):"
    ]
    if snapshot.categories:
        lines.append("Categories -> Base Department:")
        for c in snapshot.categories[:80]:
            sub_part = f" / {c.subcategory}" if c.subcategory else ""
            req_part = f", required_fields={','.join(c.required_fields)}" if c.required_fields else ""
            ev_part = f", evidence={c.evidence_mode}" if c.evidence_mode else ""
            lines.append(
                f"- id={c.category_id} | {c.category_name}{sub_part} -> "
                f"{c.department_code}:{c.department_name} (SLA {c.sla_days}d, "
                f"priority={c.default_priority}{req_part}{ev_part})"
            )
    if snapshot.local_rules:
        lines.append("LOCAL TALUKA OVERRIDES (authoritative — override base department/SLA):")
        for lr in snapshot.local_rules[:260]:
            rev = ", review=required" if lr.require_review else ""
            lines.append(
                f"- {lr.category_id} @ {lr.taluka_name} -> "
                f"{lr.department_code}:{lr.department_name} (SLA {lr.sla_days}d{rev})"
            )
    if snapshot.jurisdictions:
        talukas = ", ".join(f"{j.name} [id={j.id}]" for j in snapshot.jurisdictions[:40])
        lines.append(f"Taluka Jurisdictions: {talukas}")
    return "\n".join(lines)


_PLACEHOLDER_LOCALITIES = frozenset(
    {
        "current gps location",
        "gps location",
        "current location",
        "live location",
        "user location",
        "my location",
        "location",
        "unknown",
        "not provided",
        "not specified",
        "n/a",
        "na",
        "none",
        "null",
    }
)


def is_placeholder_locality(value: str | None) -> bool:
    """Return True if a locality string is an invented placeholder rather than a real place."""
    if not value:
        return True
    cleaned = " ".join(value.strip().lower().split())
    return cleaned in _PLACEHOLDER_LOCALITIES


def sanitize_locality_value(value: str | None) -> str:
    """Strip placeholder locality text cleanly to empty string so citizens fill manually."""
    if not value or is_placeholder_locality(value):
        return ""
    return value.strip()


def format_dual_landmark_locality(local_name: str, official_name: str | None = None) -> str:
    """Preserve a citizen's local landmark/road alias alongside an official map road name."""
    local_clean = sanitize_locality_value(local_name)
    official_clean = sanitize_locality_value(official_name)
    if not local_clean:
        return official_clean[:200]
    if not official_clean:
        return local_clean[:200]
    if local_clean.lower() in official_clean.lower():
        return official_clean[:200]
    if official_clean.lower() in local_clean.lower():
        return local_clean[:200]
    combined = f"{local_clean} (Map: {official_clean})"
    return combined[:200]


_IST_TZ = ZoneInfo("Asia/Kolkata")
_ALLOWED_DURATIONS = frozenset(
    {
        "today_new",
        "days_1_7",
        "weeks_1_4",
        "months_1_6",
        "months_6_plus",
        "ongoing",
        "unknown",
    }
)
_DURATION_ALIASES: dict[str, str] = {
    "today": "today_new",
    "new": "today_new",
    "few_days": "days_1_7",
    "1_7_days": "days_1_7",
    "days": "days_1_7",
    "weeks": "weeks_1_4",
    "1_4_weeks": "weeks_1_4",
    "months": "months_1_6",
    "1_6_months": "months_1_6",
    "over_6_months": "months_6_plus",
    "recurring": "ongoing",
    "not_sure": "unknown",
}


def sanitize_incident_date_value(value: str | None) -> str | None:
    """Validate optional YYYY-MM-DD incident date (not before 1950 and not in the future IST)."""
    if not value:
        return None
    cleaned = value.strip()[:16]
    if not cleaned:
        return None
    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError:
        return None
    today_ist = datetime.now(_IST_TZ).date()
    if parsed < date(1950, 1, 1) or parsed > today_ist:
        return None
    return parsed.isoformat()


def sanitize_incident_duration_value(value: str | None) -> str | None:
    """Normalize optional incident duration code against allowed domain values."""
    if not value:
        return None
    cleaned = re.sub(r"[\s\-]+", "_", value.strip().lower())[:32]
    if cleaned in _ALLOWED_DURATIONS:
        return cleaned
    return _DURATION_ALIASES.get(cleaned)


_NO_REFERENCE_LITERALS = frozenset(
    {
        "none",
        "no",
        "nil",
        "na",
        "n/a",
        "not applicable",
        "nothing",
        "no reference",
        "no prior reference",
    }
)


def sanitize_reference_number_value(value: str | None) -> str:
    """Normalize optional prior reference ID, dropping placeholder 'none'/'N/A' replies."""
    cleaned = " ".join((value or "").split())[:100]
    if cleaned.lower() in _NO_REFERENCE_LITERALS:
        return ""
    return cleaned


_CATALOG_MATCH_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "our",
        "from",
        "this",
        "that",
        "with",
        "have",
        "has",
        "had",
        "never",
        "been",
        "are",
        "was",
        "were",
        "will",
        "would",
        "into",
        "not",
        "there",
        "their",
        "your",
        "you",
        "about",
        "causing",
        "please",
        "request",
        "requesting",
        "kindly",
        "issue",
        "issues",
        "problem",
        "problems",
        "service",
        "services",
        "facility",
        "facilities",
        "department",
        "public",
        "civic",
        "concern",
        "concerns",
        "grievance",
        "complaint",
        "proper",
        "severe",
        "daily",
        "ongoing",
        "near",
        "area",
        "ensure",
        "lack",
        "introduce",
        "scheduled",
        "route",
        "help",
        "need",
        "needs",
    }
)


def tokenize_catalog_text(text: str) -> list[str]:
    """Extract lowercase Unicode word tokens (preserving Devanagari vowel signs/matras)."""
    return [
        tok
        for tok in re.findall(r"(?:[^\W_]|[\u0900-\u097f])+", (text or "").lower())
        if len(tok) >= 2
    ]


def _whole_phrase_in(phrase_tokens: list[str], query_padded: str) -> bool:
    if not phrase_tokens:
        return False
    return f" {' '.join(phrase_tokens)} " in query_padded


def matches_keyword_boundary(text: str, keyword: str) -> bool:
    """Match keyword as a whole word/phrase (never substring like 'city' in 'electricity')."""
    kw_tokens = tokenize_catalog_text(keyword)
    if not kw_tokens:
        return False
    text_padded = f" {' '.join(tokenize_catalog_text(text))} "
    return _whole_phrase_in(kw_tokens, text_padded)


def score_catalog_text_match(
    query: str,
    *,
    category_name: str,
    subcategory: str,
    department_name: str,
) -> int:
    """Dynamically score query relevance against a catalog row using whole-word token sets."""
    raw_query_tokens = tokenize_catalog_text(query)
    if not raw_query_tokens:
        return 0
    query_tokens = {
        tok for tok in raw_query_tokens if len(tok) >= 3 and tok not in _CATALOG_MATCH_STOPWORDS
    }
    if not query_tokens:
        return 0
    query_padded = f" {' '.join(raw_query_tokens)} "

    sub_list = tokenize_catalog_text(subcategory)
    cat_list = tokenize_catalog_text(category_name)
    dept_list = tokenize_catalog_text(department_name)

    sub_tokens = {t for t in sub_list if len(t) >= 3 and t not in _CATALOG_MATCH_STOPWORDS}
    cat_tokens = {t for t in cat_list if len(t) >= 3 and t not in _CATALOG_MATCH_STOPWORDS}
    dept_tokens = {t for t in dept_list if len(t) >= 3 and t not in _CATALOG_MATCH_STOPWORDS}

    score = 0
    if _whole_phrase_in(sub_list, query_padded):
        score += 12
    if _whole_phrase_in(cat_list, query_padded):
        score += 8
    if _whole_phrase_in(dept_list, query_padded):
        score += 6

    for tok in query_tokens:
        if tok in sub_tokens:
            score += 5
        elif tok in cat_tokens:
            score += 4
        elif tok in dept_tokens:
            score += 3
    return score


def ground_grievance_draft(
    draft: PrefilledGrievanceDraft,
    snapshot: CatalogSnapshot,
) -> PrefilledGrievanceDraft:
    """Deterministically normalize category, department, and jurisdiction fields against catalog."""
    cat_match: CatalogCategoryEntry | None = None
    if snapshot.categories:
        raw_id = draft.category_id.strip().lower()
        if raw_id:
            cat_match = next(
                (c for c in snapshot.categories if c.category_id.lower() == raw_id),
                None,
            )
        if cat_match is None:
            hints = " ".join(
                p
                for p in (
                    draft.subcategory,
                    draft.category_name,
                    draft.category_hint,
                    draft.department_name,
                )
                if p
            )
            best_score = 0
            for c in snapshot.categories:
                score = score_catalog_text_match(
                    hints,
                    category_name=c.category_name,
                    subcategory=c.subcategory,
                    department_name=c.department_name,
                )
                if score > best_score:
                    best_score = score
                    cat_match = c

    jur_match: CatalogJurisdictionEntry | None = None
    if snapshot.jurisdictions:
        raw_jid = draft.jurisdiction_id.strip().lower()
        if raw_jid:
            jur_match = next((j for j in snapshot.jurisdictions if j.id.lower() == raw_jid), None)
        if jur_match is None:
            loc_text = f"{draft.taluka_name} {draft.locality}".lower()
            jur_match = next(
                (j for j in snapshot.jurisdictions if j.name.lower() in loc_text),
                None,
            )

    updates: dict[str, Any] = {}
    cleaned_locality = sanitize_locality_value(draft.locality)
    if cleaned_locality != draft.locality:
        updates["locality"] = cleaned_locality
    clean_date = sanitize_incident_date_value(draft.incident_date)
    if clean_date != draft.incident_date:
        updates["incident_date"] = clean_date
    clean_duration = sanitize_incident_duration_value(draft.incident_duration)
    if clean_duration != draft.incident_duration:
        updates["incident_duration"] = clean_duration
    clean_ref = sanitize_reference_number_value(draft.reference_number)
    if clean_ref != draft.reference_number:
        updates["reference_number"] = clean_ref
    clean_outcome = (draft.desired_outcome or "").strip()[:500]
    if clean_outcome != draft.desired_outcome:
        updates["desired_outcome"] = clean_outcome
    if cat_match is not None:
        updates["category_id"] = cat_match.category_id
        updates["category_name"] = cat_match.category_name
        updates["subcategory"] = cat_match.subcategory
        updates["department_name"] = cat_match.department_name
        if not draft.category_hint:
            updates["category_hint"] = cat_match.category_name
    if jur_match is not None:
        updates["jurisdiction_id"] = jur_match.id
        updates["taluka_name"] = jur_match.name
    elif draft.jurisdiction_id.strip():
        import uuid as _uuid

        try:
            _uuid.UUID(draft.jurisdiction_id.strip())
        except ValueError:
            updates["jurisdiction_id"] = ""

    return draft.model_copy(update=updates) if updates else draft


@dataclass(frozen=True)
class LocationDecision:
    """Authoritative location selection and provenance decision for one grievance draft."""

    source: str
    confirmed: bool
    taluka_name: str
    district_name: str
    locality: str
    latitude: float | None
    longitude: float | None
    accuracy_metres: float | None
    needs_confirmation: bool
    ambiguous_matches: tuple[str, ...] = ()
    outside_maharashtra: bool = False
    reason: str = ""


def evaluate_location_decision(
    *,
    explicit_text: str,
    draft_locality: str = "",
    draft_taluka: str = "",
    gps_available: bool | None = None,
    gps_latitude: float | None = None,
    gps_longitude: float | None = None,
    gps_accuracy_metres: float | None = None,
    gps_address: str = "",
    saved_taluka: str = "",
    saved_locality: str = "",
    saved_confirmed: bool = False,
    low_accuracy_threshold_m: float = 250.0,
) -> LocationDecision:
    """Resolve incident location without ever silently reusing saved home addresses or Nanded.

    Priority:
    1. Explicit incident location stated in the user's message (never overridden by device GPS).
    2. Confirmed live browser GPS (checks Maharashtra envelope & accuracy threshold).
    3. Explicitly confirmed saved profile/prior-draft suggestion.
    4. Unset (requires clarification / live GPS offer).
    """
    from app.db.geospatial.maharashtra_geography import (
        detect_outside_maharashtra_mention,
        is_coordinates_in_maharashtra_envelope,
        resolve_maharashtra_districts,
        resolve_maharashtra_subdistricts,
    )

    clean_explicit = (explicit_text or "").strip()
    clean_draft_loc = sanitize_locality_value(draft_locality)
    clean_draft_tal = (draft_taluka or "").strip()

    # 1. Explicit location in citizen utterance always takes precedence over device GPS.
    if clean_explicit and (clean_draft_loc or clean_draft_tal):
        combined_exp = f"{clean_draft_tal} {clean_draft_loc}".strip()
        outside = detect_outside_maharashtra_mention(combined_exp) is not None
        dist_hits = resolve_maharashtra_districts(combined_exp)
        sub_hits = resolve_maharashtra_subdistricts(
            clean_draft_tal or combined_exp,
            district_lgd_code=dist_hits[0].lgd_code if len(dist_hits) == 1 else None,
        )
        if len(sub_hits) > 1 and len(dist_hits) == 0:
            return LocationDecision(
                source="unset",
                confirmed=False,
                taluka_name=clean_draft_tal,
                district_name="",
                locality=clean_draft_loc,
                latitude=None,
                longitude=None,
                accuracy_metres=None,
                needs_confirmation=True,
                ambiguous_matches=tuple(
                    f"{s.name} ({s.parent_district_name})" for s in sub_hits[:5]
                ),
                outside_maharashtra=outside,
                reason="ambiguous_subdistrict_across_districts",
            )
        return LocationDecision(
            source="current_turn_text",
            confirmed=not outside,
            taluka_name=sub_hits[0].name if len(sub_hits) == 1 else clean_draft_tal,
            district_name=(
                dist_hits[0].name
                if len(dist_hits) == 1
                else (sub_hits[0].parent_district_name if len(sub_hits) == 1 else "")
            ),
            locality=clean_draft_loc,
            latitude=None,
            longitude=None,
            accuracy_metres=None,
            needs_confirmation=outside,
            outside_maharashtra=outside,
            reason="outside_maharashtra" if outside else "explicit_incident_location",
        )

    # 2. Confirmed live browser GPS coordinates.
    if gps_available is True and gps_latitude is not None and gps_longitude is not None:
        outside_env = not is_coordinates_in_maharashtra_envelope(gps_latitude, gps_longitude)
        poor_acc = (
            gps_accuracy_metres is not None and gps_accuracy_metres > low_accuracy_threshold_m
        )
        clean_gps_addr = sanitize_locality_value(gps_address)
        return LocationDecision(
            source="live_gps_confirmed",
            confirmed=not outside_env and not poor_acc,
            taluka_name=clean_draft_tal,
            district_name="",
            locality=clean_gps_addr,
            latitude=gps_latitude,
            longitude=gps_longitude,
            accuracy_metres=gps_accuracy_metres,
            needs_confirmation=outside_env or poor_acc or not clean_gps_addr,
            outside_maharashtra=outside_env,
            reason=(
                "outside_maharashtra"
                if outside_env
                else ("poor_gps_accuracy" if poor_acc else "live_gps_confirmed")
            ),
        )

    # 3. Explicitly confirmed saved profile or prior-draft suggestion.
    if saved_confirmed and (saved_locality.strip() or saved_taluka.strip()):
        return LocationDecision(
            source="user_confirmed_suggestion",
            confirmed=True,
            taluka_name=saved_taluka.strip(),
            district_name="",
            locality=sanitize_locality_value(saved_locality),
            latitude=None,
            longitude=None,
            accuracy_metres=None,
            needs_confirmation=False,
            reason="user_confirmed_suggestion",
        )

    # 4. Unset — never silently select saved home address or Nanded.
    return LocationDecision(
        source="unset",
        confirmed=False,
        taluka_name="",
        district_name="",
        locality="",
        latitude=None,
        longitude=None,
        accuracy_metres=None,
        needs_confirmation=True,
        reason="location_missing",
    )
