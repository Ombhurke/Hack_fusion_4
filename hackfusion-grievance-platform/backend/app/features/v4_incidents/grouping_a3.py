"""Dev A / A3 extensions for shared incident grouping, bilingual matching, and lifecycle rules.

Reuses `v4_incidents.matching` structural checks and emits the frozen `IncidentSnapshot`
contract from `app.features.versioned_policy.contracts` without duplicating models.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from app.features.v4_incidents.matching import _haversine_meters
from app.features.v4_incidents.schemas import IncidentReportCandidate
from app.features.versioned_policy.contracts import IncidentLinkDecision, IncidentSnapshot

GpsConfidence = Literal["HIGH", "MEDIUM", "LOW", "UNAVAILABLE"]
IncidentJoinAction = Literal[
    "ADD_TO_CONTEXT_AND_REFRESH",
    "REUSE_SINGLE_INTERVENTION",
    "REASSESS_BEFORE_REUSE",
    "OPEN_RECURRENCE_OR_NEW_CASE",
    "KEEP_SEPARATE",
]

# Bilingual Marathi/Hindi -> canonical English civic concept tokens (matched on whole tokens).
_BILINGUAL_PHRASE_MAP: tuple[tuple[str, str], ...] = (
    ("बस स्थानक", "bus_stand"),
    ("बस स्टॉप", "bus_stand"),
    ("bus stand", "bus_stand"),
    ("bus stop", "bus_stand"),
    ("पाणी गळती", "water_leak"),
    ("स्ट्रीट लाईट", "streetlight"),
    ("street light", "streetlight"),
    ("civil hospital", "civil_hospital"),
)

_BILINGUAL_TOKEN_MAP: dict[str, str] = {
    "खड्डा": "pothole",
    "खड्डे": "pothole",
    "गड्ढा": "pothole",
    "गड्ढे": "pothole",
    "रस्ता": "road",
    "सड़क": "road",
    "रुग्णालय": "hospital",
    "अस्पताल": "hospital",
    "शाळा": "school",
    "विद्यालय": "school",
    "स्कूल": "school",
    "नाला": "drain",
    "गटार": "drain",
    "ड्रेनेज": "drain",
    "नाली": "drain",
    "कचरा": "garbage",
    "कचराकुंडी": "garbage",
    "पाइपलाईन": "pipeline",
    "गळती": "leak",
    "लीकेज": "leak",
    "वीज": "electricity",
    "खांब": "pole",
}

_FILLER_TOKENS: frozenset[str] = frozenset({"near", "opposite", "जवळ", "पास", "समोर"})

# Category-specific (max_distance_meters, max_time_window_hours).
CATEGORY_MATCH_THRESHOLDS: dict[str, tuple[float, float]] = {
    "C001": (150.0, 72.0),  # Potholes / damaged roads
    "C003": (250.0, 48.0),  # Pipeline leakage
    "C006": (200.0, 48.0),  # Waste collection / sanitation
    "C008": (300.0, 72.0),  # Blocked drainage
    "C009": (100.0, 48.0),  # Streetlight not working
    "C010": (100.0, 24.0),  # Exposed wire / electrical hazard
    "C021": (200.0, 72.0),  # Transport / bus stop
    "C043": (100.0, 48.0),  # Missing manhole cover
}
DEFAULT_MATCH_THRESHOLD: tuple[float, float] = (200.0, 72.0)

# Cross-category dependency pairs (linked as DEPENDENCY, NEVER merged).
CROSS_CATEGORY_DEPENDENCIES: frozenset[frozenset[str]] = frozenset(
    {
        frozenset({"C006", "C008"}),  # Garbage blocking drainage
        frozenset({"C008", "C027"}),  # Drainage overflow causing flooding
        frozenset({"C001", "C051"}),  # Road pothole & open excavation
        frozenset({"C003", "C051"}),  # Pipeline leak & road excavation
        frozenset({"C038", "C021"}),  # Faulty traffic signal & bus route impact
    }
)

# Conflicting explicit cause token pairs within the same category.
_CONFLICTING_CAUSE_PAIRS: tuple[tuple[frozenset[str], frozenset[str]], ...] = (
    (frozenset({"leak", "burst", "broken"}), frozenset({"pressure", "timing", "supply"})),
    (frozenset({"pothole", "crater", "damaged"}), frozenset({"encroachment", "parking"})),
    (frozenset({"wire", "sparking", "shock"}), frozenset({"dark", "bulb", "dim"})),
)

_NON_WORD_RE = re.compile(r"[^\w\s\u0900-\u097F]+", re.UNICODE)


def normalize_landmark_and_text(text: str | None) -> str:
    """Normalize English/Marathi/Hindi landmarks and civic phrases on whole-token boundaries."""
    normalized = (text or "").strip().lower()
    if not normalized:
        return ""
    for src, dst in _BILINGUAL_PHRASE_MAP:
        normalized = normalized.replace(src, f" {dst} ")
    normalized = _NON_WORD_RE.sub(" ", normalized)
    tokens: list[str] = []
    for tok in normalized.split():
        if tok in _FILLER_TOKENS:
            continue
        tokens.append(_BILINGUAL_TOKEN_MAP.get(tok, tok))
    return " ".join(tokens)


def compute_gps_confidence(accuracy_meters: float | None) -> GpsConfidence:
    """Classify GPS accuracy conservatively; missing/poor accuracy blocks blind auto-merge."""
    if accuracy_meters is None or accuracy_meters < 0:
        return "UNAVAILABLE"
    if accuracy_meters <= 25.0:
        return "HIGH"
    if accuracy_meters <= 100.0:
        return "MEDIUM"
    return "LOW"


def _has_competing_cause(tokens_a: set[str], tokens_b: set[str]) -> bool:
    for group_x, group_y in _CONFLICTING_CAUSE_PAIRS:
        if (tokens_a & group_x and tokens_b & group_y) or (
            tokens_b & group_x and tokens_a & group_y
        ):
            return True
    return False


@dataclass(frozen=True)
class A3MatchResult:
    """Typed A3 incident matching decision with explanation and privacy-safe signals."""

    source_case_id: str
    target_case_id: str
    decision: IncidentLinkDecision
    distance_meters: float | None
    hours_apart: float
    gps_confidence_min: GpsConfidence
    bilingual_similarity: float
    max_distance_threshold: float
    max_time_window_hours: float
    signals: tuple[str, ...]
    explanation: str


def _min_gps_confidence(a: GpsConfidence, b: GpsConfidence) -> GpsConfidence:
    order = {"UNAVAILABLE": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3}
    return a if order[a] <= order[b] else b


def evaluate_a3_incident_match(
    source: IncidentReportCandidate,
    candidate: IncidentReportCandidate,
) -> A3MatchResult:
    """Classify two reports into CONFIRMED_SHARED, REVIEW_AMBIGUOUS, DEPENDENCY, or SEPARATE."""
    max_dist, max_hours = CATEGORY_MATCH_THRESHOLDS.get(
        source.category_id, DEFAULT_MATCH_THRESHOLD
    )
    hours_apart = round(
        abs((source.occurred_at - candidate.occurred_at).total_seconds()) / 3600.0, 2
    )
    dist_m: float | None = None
    if (
        source.lat is not None
        and source.lon is not None
        and candidate.lat is not None
        and candidate.lon is not None
    ):
        dist_m = round(_haversine_meters(source.lat, source.lon, candidate.lat, candidate.lon), 1)

    gps_conf = _min_gps_confidence(
        compute_gps_confidence(source.gps_accuracy_meters),
        compute_gps_confidence(candidate.gps_accuracy_meters),
    )

    norm_a = normalize_landmark_and_text(f"{source.title} {source.description} {source.locality}")
    norm_b = normalize_landmark_and_text(
        f"{candidate.title} {candidate.description} {candidate.locality}"
    )
    toks_a = set(norm_a.split())
    toks_b = set(norm_b.split())
    union = toks_a | toks_b
    bi_sim = round((len(toks_a & toks_b) / len(union)) if union else 0.0, 3)

    signals: list[str] = [f"gps_confidence_{gps_conf.lower()}"]
    if dist_m is not None:
        signals.append(f"distance_{int(dist_m)}m")
    signals.append(f"hours_apart_{hours_apart}")
    if bi_sim >= 0.25:
        signals.append("bilingual_semantic_overlap")

    # 1. Cross-category dependency check (NEVER merge different categories!)
    cat_pair = frozenset({source.category_id, candidate.category_id})
    if source.category_id != candidate.category_id:
        within_space = dist_m is not None and dist_m <= max(max_dist, 250.0)
        same_loc = (
            bool(source.locality and candidate.locality)
            and normalize_landmark_and_text(source.locality)
            == normalize_landmark_and_text(candidate.locality)
        )
        if cat_pair in CROSS_CATEGORY_DEPENDENCIES and hours_apart <= max_hours and (
            within_space or same_loc
        ):
            signals.append("cross_category_dependency")
            return A3MatchResult(
                source_case_id=source.case_id,
                target_case_id=candidate.case_id,
                decision="DEPENDENCY",
                distance_meters=dist_m,
                hours_apart=hours_apart,
                gps_confidence_min=gps_conf,
                bilingual_similarity=bi_sim,
                max_distance_threshold=max_dist,
                max_time_window_hours=max_hours,
                signals=tuple(signals),
                explanation=(
                    f"Related cross-category dependency ({source.category_id} <-> "
                    f"{candidate.category_id}); linked for awareness, never merged."
                ),
            )
        return A3MatchResult(
            source_case_id=source.case_id,
            target_case_id=candidate.case_id,
            decision="SEPARATE",
            distance_meters=dist_m,
            hours_apart=hours_apart,
            gps_confidence_min=gps_conf,
            bilingual_similarity=bi_sim,
            max_distance_threshold=max_dist,
            max_time_window_hours=max_hours,
            signals=tuple(signals),
            explanation="Different category/department boundary; kept separate.",
        )

    # 2. Explicit conflicting asset or segment keeps adjacent defects SEPARATE.
    asset_both = bool(source.asset_id and candidate.asset_id)
    asset_match = asset_both and source.asset_id == candidate.asset_id
    asset_conflict = asset_both and source.asset_id != candidate.asset_id

    seg_both = bool(source.segment_key and candidate.segment_key)
    seg_match = seg_both and source.segment_key == candidate.segment_key
    seg_conflict = seg_both and source.segment_key != candidate.segment_key

    if asset_conflict or (seg_conflict and not asset_match):
        signals.append("distinct_explicit_asset_or_segment")
        return A3MatchResult(
            source_case_id=source.case_id,
            target_case_id=candidate.case_id,
            decision="SEPARATE",
            distance_meters=dist_m,
            hours_apart=hours_apart,
            gps_confidence_min=gps_conf,
            bilingual_similarity=bi_sim,
            max_distance_threshold=max_dist,
            max_time_window_hours=max_hours,
            signals=tuple(signals),
            explanation="Distinct verified asset or segment; adjacent defects remain separate.",
        )

    # 3. Competing cause within same category keeps reports SEPARATE.
    if _has_competing_cause(toks_a, toks_b):
        signals.append("competing_cause_detected")
        return A3MatchResult(
            source_case_id=source.case_id,
            target_case_id=candidate.case_id,
            decision="SEPARATE",
            distance_meters=dist_m,
            hours_apart=hours_apart,
            gps_confidence_min=gps_conf,
            bilingual_similarity=bi_sim,
            max_distance_threshold=max_dist,
            max_time_window_hours=max_hours,
            signals=tuple(signals),
            explanation="Competing root cause detected within same category; kept separate.",
        )

    # 4. Confirmed shared defect: same dept, same cat, verified asset/segment, time & distance.
    same_dept = source.department_code == candidate.department_code
    within_time = hours_apart <= max_hours
    within_dist = dist_m is None or dist_m <= max_dist
    if same_dept and within_time and within_dist and (asset_match or seg_match):
        if asset_match:
            signals.append("asset_id_match")
        if seg_match:
            signals.append("segment_match")
        return A3MatchResult(
            source_case_id=source.case_id,
            target_case_id=candidate.case_id,
            decision="CONFIRMED_SHARED",
            distance_meters=dist_m,
            hours_apart=hours_apart,
            gps_confidence_min=gps_conf,
            bilingual_similarity=bi_sim,
            max_distance_threshold=max_dist,
            max_time_window_hours=max_hours,
            signals=tuple(signals),
            explanation=(
                "Confirmed shared defect: identical department/category, verified asset or "
                "segment, compatible time window, and no competing cause."
            ),
        )

    # 5. Ambiguous near match (missing asset/segment or low GPS confidence) -> human review.
    same_norm_locality = (
        bool(source.locality and candidate.locality)
        and normalize_landmark_and_text(source.locality)
        == normalize_landmark_and_text(candidate.locality)
    )
    if same_dept and within_time and ((dist_m is not None and dist_m <= max_dist) or (
        same_norm_locality and bi_sim >= 0.2
    )):
        signals.append("missing_structural_identity_requires_review")
        return A3MatchResult(
            source_case_id=source.case_id,
            target_case_id=candidate.case_id,
            decision="REVIEW_AMBIGUOUS",
            distance_meters=dist_m,
            hours_apart=hours_apart,
            gps_confidence_min=gps_conf,
            bilingual_similarity=bi_sim,
            max_distance_threshold=max_dist,
            max_time_window_hours=max_hours,
            signals=tuple(signals),
            explanation=(
                "Ambiguous near match (vague landmark or missing asset/segment identity); "
                "officer review required before linking."
            ),
        )

    return A3MatchResult(
        source_case_id=source.case_id,
        target_case_id=candidate.case_id,
        decision="SEPARATE",
        distance_meters=dist_m,
        hours_apart=hours_apart,
        gps_confidence_min=gps_conf,
        bilingual_similarity=bi_sim,
        max_distance_threshold=max_dist,
        max_time_window_hours=max_hours,
        signals=tuple(signals),
        explanation="Outside shared spatial, structural, or time-window scope.",
    )


def decide_incident_join_action(
    *,
    incident_state: str,
    match_decision: IncidentLinkDecision,
    same_policy_version: bool = True,
    has_contradictory_evidence: bool = False,
) -> IncidentJoinAction:
    """Determine safe operational action when a new report matches an existing incident."""
    if match_decision != "CONFIRMED_SHARED":
        return "KEEP_SEPARATE"

    st = (incident_state or "").strip().upper()
    if st in {"VERIFIED", "RESOLVED", "CLOSED"}:
        return "OPEN_RECURRENCE_OR_NEW_CASE"
    if st in {"INVESTIGATION", "UNDER_REVIEW", "PROPOSED"}:
        return "ADD_TO_CONTEXT_AND_REFRESH"
    if st in {"ACTIVE_WORK", "ACTIVE", "IN_PROGRESS", "RESTORATION_REPORTED", "VERIFYING"}:
        if has_contradictory_evidence or not same_policy_version:
            return "REASSESS_BEFORE_REUSE"
        return "REUSE_SINGLE_INTERVENTION"
    return "REASSESS_BEFORE_REUSE"


def evaluate_policy_change_on_group(
    *,
    member_departments_before: dict[str, str],
    member_departments_after: dict[str, str],
) -> dict[str, list[str]]:
    """Identify member cases needing split/reroute audit without resetting deadlines."""
    retained: list[str] = []
    rerouted: list[str] = []
    for case_ref, before_dept in sorted(member_departments_before.items()):
        after_dept = member_departments_after.get(case_ref, before_dept)
        if after_dept == before_dept:
            retained.append(case_ref)
        else:
            rerouted.append(case_ref)
    return {"retained_case_refs": retained, "rerouted_for_split_audit": rerouted}


def build_sanitized_incident_snapshot(
    *,
    incident_id: str,
    decision: IncidentLinkDecision,
    category_id: str,
    department_id: str,
    taluka_name: str,
    members: list[IncidentReportCandidate],
    policy_version: str,
    reason_codes: tuple[str, ...] = (),
    updated_at: datetime | None = None,
) -> IncidentSnapshot:
    """Build Dev A's frozen `IncidentSnapshot` with sensitive/identity-hiding redaction."""
    any_protected = any(m.is_sensitive or m.identity_hiding for m in members)
    case_refs = () if any_protected else tuple(sorted(m.tracking_ref for m in members))
    return IncidentSnapshot(
        incident_id=incident_id,
        decision=decision,
        category_id=category_id,
        department_id=department_id,
        taluka_name=taluka_name,
        member_case_refs=case_refs,
        member_count=len(members),
        policy_version=policy_version,
        is_sensitive_redacted=any_protected,
        reason_codes=reason_codes,
        updated_at=updated_at or datetime.now(UTC),
    )
