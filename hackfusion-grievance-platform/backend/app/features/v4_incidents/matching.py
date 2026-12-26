"""Structural-first incident candidate matcher keeping department & defect boundaries."""

from __future__ import annotations

import math

from app.features.ai_support.knowledge_rag import _tokenize_multilingual

from .schemas import CandidateMatchExplanation, IncidentReportCandidate


def _haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def compute_canonical_incident_key(cand: IncidentReportCandidate) -> str:
    """Compute a deterministic key for structural identity (department + asset/segment)."""
    if cand.asset_id:
        return f"inc:{cand.department_code}:{cand.category_id}:asset:{cand.asset_id.strip()}"
    if cand.segment_key and cand.service_topology_key:
        return (
            f"inc:{cand.department_code}:{cand.category_id}:"
            f"topo:{cand.service_topology_key.strip()}:seg:{cand.segment_key.strip()}"
        )
    if cand.segment_key:
        return f"inc:{cand.department_code}:{cand.category_id}:seg:{cand.segment_key.strip()}"
    return f"inc:{cand.department_code}:{cand.category_id}:case:{cand.case_id}"


def evaluate_candidate_match(
    source: IncidentReportCandidate,
    candidate: IncidentReportCandidate,
    *,
    max_time_window_hours: float = 72.0,
) -> CandidateMatchExplanation:
    """Combine asset, segment, time, topology & category BEFORE semantic/image similarity."""
    same_dept = source.department_code == candidate.department_code
    same_cat = source.category_id == candidate.category_id
    hours_apart = round(
        abs((source.occurred_at - candidate.occurred_at).total_seconds()) / 3600.0, 2
    )

    asset_present_both = bool(source.asset_id and candidate.asset_id)
    asset_match = bool(asset_present_both and source.asset_id == candidate.asset_id)
    asset_conflict = bool(asset_present_both and source.asset_id != candidate.asset_id)

    seg_present_both = bool(source.segment_key and candidate.segment_key)
    segment_match = bool(seg_present_both and source.segment_key == candidate.segment_key)
    segment_conflict = bool(seg_present_both and source.segment_key != candidate.segment_key)

    topo_match = bool(
        source.service_topology_key
        and candidate.service_topology_key
        and source.service_topology_key == candidate.service_topology_key
    )
    locality_match = bool(
        source.locality
        and candidate.locality
        and source.locality.strip().lower() == candidate.locality.strip().lower()
    )

    dist_m: float | None = None
    if (
        source.lat is not None
        and source.lon is not None
        and candidate.lat is not None
        and candidate.lon is not None
    ):
        dist_m = round(_haversine_meters(source.lat, source.lon, candidate.lat, candidate.lon), 1)

    src_tokens = _tokenize_multilingual(f"{source.title} {source.description}")
    cand_tokens = _tokenize_multilingual(f"{candidate.title} {candidate.description}")
    union = src_tokens | cand_tokens
    sem_sim = round((len(src_tokens & cand_tokens) / len(union)) if union else 0.0, 3)

    signals: list[str] = []
    if same_dept:
        signals.append("same_department_scope")
    if same_cat:
        signals.append("category_match")
    if asset_match:
        signals.append("asset_id_match")
    if asset_conflict:
        signals.append("distinct_asset_id")
    if segment_match:
        signals.append("segment_match")
    if segment_conflict:
        signals.append("distinct_segment")
    if topo_match:
        signals.append("service_topology_match")
    if locality_match:
        signals.append("locality_match")
    if hours_apart <= max_time_window_hours:
        signals.append("within_time_window")
    if dist_m is not None:
        signals.append(f"distance_{int(dist_m)}m")

    # Enforce department scope and category compatibility before any semantic/image similarity.
    if not same_dept or not same_cat:
        return CandidateMatchExplanation(
            source_case_id=source.case_id,
            target_case_id=candidate.case_id,
            same_department=same_dept,
            same_category=same_cat,
            asset_match=asset_match,
            segment_match=segment_match,
            topology_match=topo_match,
            time_window_hours=hours_apart,
            distance_meters=dist_m,
            semantic_similarity=sem_sim,
            image_similarity=candidate.image_similarity,
            classification="UNRELATED",
            requires_review=False,
            signals=signals,
            explanation=(
                "Separated by department/category boundary; unrelated issues are never "
                "merged regardless of proximity or image score."
            ),
        )

    # Distinct explicit asset ID or distinct explicit road/pipe segment keeps defects separate!
    if asset_conflict or (segment_conflict and not asset_match):
        return CandidateMatchExplanation(
            source_case_id=source.case_id,
            target_case_id=candidate.case_id,
            same_department=same_dept,
            same_category=same_cat,
            asset_match=asset_match,
            segment_match=segment_match,
            topology_match=topo_match,
            time_window_hours=hours_apart,
            distance_meters=dist_m,
            semantic_similarity=sem_sim,
            image_similarity=candidate.image_similarity,
            classification="NEAR_MATCH_SEPARATE",
            requires_review=False,
            signals=signals,
            explanation=(
                "Nearby defect kept separate: asset or road/branch segment differs despite "
                "spatial proximity or high text/image similarity."
            ),
        )

    # Exact structural match within time window & compatible distance
    if (
        hours_apart <= max_time_window_hours
        and (asset_match or (segment_match and (topo_match or locality_match)))
        and (dist_m is None or dist_m <= 250.0)
    ):
        return CandidateMatchExplanation(
            source_case_id=source.case_id,
            target_case_id=candidate.case_id,
            same_department=same_dept,
            same_category=same_cat,
            asset_match=asset_match,
            segment_match=segment_match,
            topology_match=topo_match,
            time_window_hours=hours_apart,
            distance_meters=dist_m,
            semantic_similarity=sem_sim,
            image_similarity=candidate.image_similarity,
            classification="EXACT_SHARED_MATCH",
            requires_review=False,
            signals=signals,
            explanation=(
                "Exact shared defect match: identical department, category, structural "
                "asset/segment, and time window."
            ),
        )

    # Near match with missing structural keys -> requires human review, never blind merge
    if (
        topo_match
        or (dist_m is not None and dist_m <= 150.0)
        or (locality_match and sem_sim >= 0.3)
    ):
        return CandidateMatchExplanation(
            source_case_id=source.case_id,
            target_case_id=candidate.case_id,
            same_department=same_dept,
            same_category=same_cat,
            asset_match=asset_match,
            segment_match=segment_match,
            topology_match=topo_match,
            time_window_hours=hours_apart,
            distance_meters=dist_m,
            semantic_similarity=sem_sim,
            image_similarity=candidate.image_similarity,
            classification="AMBIGUOUS_REVIEW_REQUIRED",
            requires_review=True,
            signals=signals,
            explanation=(
                "Ambiguous near match (shared locality/topology or similarity without confirming "
                "asset/segment identity); supervisor review required before linking."
            ),
        )

    return CandidateMatchExplanation(
        source_case_id=source.case_id,
        target_case_id=candidate.case_id,
        same_department=same_dept,
        same_category=same_cat,
        asset_match=asset_match,
        segment_match=segment_match,
        topology_match=topo_match,
        time_window_hours=hours_apart,
        distance_meters=dist_m,
        semantic_similarity=sem_sim,
        image_similarity=candidate.image_similarity,
        classification="UNRELATED",
        requires_review=False,
        signals=signals,
        explanation="Separate defect outside shared structural scope and time window.",
    )
