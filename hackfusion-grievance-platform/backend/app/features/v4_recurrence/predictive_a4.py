"""Dev A / A4 predictive intelligence, duration distributions, and advisory hotspot engine.

Strictly separates synthetic broad-area history (800 mock rows) from live operational
cases, distinguishes reported counts from deduplicated distinct incident counts, computes
actual closed-case durations (`resolution_date - submission_date`), suppresses low-sample
or unsupported forecasts, and emits investigation/prevention proposals only.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

DataOriginClass = Literal["SYNTHETIC_HISTORY_BROAD_AREA", "LIVE_OPERATIONAL"]
ConfidenceLabel = Literal["LOW", "MODERATE", "SUPPRESSED_LOW_SAMPLE"]


@dataclass(frozen=True)
class PredictiveRecord:
    """Normalized record fed into A4 analytics (history or live case)."""

    record_id: str
    incident_id: str | None
    category_id: str
    taluka_name: str
    locality: str
    submission_date: date
    resolution_date: date | None
    sla_days: int
    status: str
    data_origin: DataOriginClass


class DurationDistribution(BaseModel):
    """Empirical closed-case duration stats (`resolution_date - submission_date`)."""

    model_config = ConfigDict(frozen=True)

    sample_size: int = Field(ge=0)
    missing_resolution_date_count: int = Field(ge=0)
    min_days: float | None = None
    p50_days: float | None = None
    p90_days: float | None = None
    max_days: float | None = None
    mean_days: float | None = None
    uncertainty_note: str


class HotspotAdvisory(BaseModel):
    """Advisory investigation/prevention proposal grounded in verified sample counts."""

    model_config = ConfigDict(frozen=True)

    data_origin: DataOriginClass
    taluka_name: str
    locality: str
    category_id: str
    window_start: date
    window_end: date
    reported_count: int = Field(ge=0)
    distinct_incident_count: int = Field(ge=0)
    overdue_count: int = Field(ge=0)
    sample_size: int = Field(ge=0)
    confidence_level: ConfidenceLabel
    asset_level_forecast_supported: bool = False
    advisory_only: Literal[True] = True
    autonomous_action_permitted: Literal[False] = False
    proposal: str
    evidence_note: str
    uncertainty_note: str


class PredictiveA4Report(BaseModel):
    """Complete read-only A4 predictive report keeping data origins strictly isolated."""

    model_config = ConfigDict(frozen=True)

    data_origin: DataOriginClass
    window_start: date | None = None
    window_end: date | None = None
    total_reported_count: int = Field(ge=0)
    total_distinct_incident_count: int = Field(ge=0)
    missing_data_count: int = Field(ge=0)
    overall_duration: DurationDistribution
    duration_by_category: dict[str, DurationDistribution] = Field(default_factory=dict)
    hotspots: tuple[HotspotAdvisory, ...] = ()
    suppressed_bucket_count: int = Field(ge=0)
    asset_level_forecast_supported: bool = False
    limitations: tuple[str, ...] = ()


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * pct
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac, 2)


def compute_duration_distribution(
    records: Iterable[PredictiveRecord],
    *,
    min_sample_size: int = 5,
) -> DurationDistribution:
    """Compute actual duration stats from usable closed/resolved rows only."""
    durations: list[float] = []
    missing_count = 0
    for rec in records:
        if rec.resolution_date is None:
            missing_count += 1
            continue
        delta = (rec.resolution_date - rec.submission_date).days
        if delta < 0:
            missing_count += 1
            continue
        durations.append(float(delta))

    if not durations:
        return DurationDistribution(
            sample_size=0,
            missing_resolution_date_count=missing_count,
            uncertainty_note="No usable closed-case durations available.",
        )

    durations.sort()
    n = len(durations)
    note = (
        f"Low sample size (n={n} < {min_sample_size}); treat empirical percentiles as anecdotal."
        if n < min_sample_size
        else f"Empirical closed-case duration distribution (n={n}); not a guaranteed SLA."
    )
    return DurationDistribution(
        sample_size=n,
        missing_resolution_date_count=missing_count,
        min_days=round(durations[0], 2),
        p50_days=_percentile(durations, 0.5),
        p90_days=_percentile(durations, 0.9),
        max_days=round(durations[-1], 2),
        mean_days=round(mean(durations), 2),
        uncertainty_note=note,
    )


def build_predictive_a4_report(
    records: Iterable[PredictiveRecord],
    *,
    data_origin: DataOriginClass,
    reference_date: date,
    window_days: int = 365,
    min_sample_size: int = 5,
    hotspot_min_distinct: int = 3,
) -> PredictiveA4Report:
    """Build an explainable A4 predictive report for ONE data origin at a time."""
    if window_days <= 0:
        raise ValueError("window_days must be > 0.")

    window_start = reference_date - timedelta(days=window_days)
    filtered: list[PredictiveRecord] = []
    missing_data = 0

    for rec in records:
        if rec.data_origin != data_origin:
            continue
        if not (window_start <= rec.submission_date <= reference_date):
            continue
        if not rec.taluka_name.strip() or not rec.category_id.strip():
            missing_data += 1
            continue
        filtered.append(rec)

    distinct_overall = {r.incident_id or r.record_id for r in filtered}
    overall_dur = compute_duration_distribution(filtered, min_sample_size=min_sample_size)

    by_cat: dict[str, list[PredictiveRecord]] = defaultdict(list)
    by_bucket: dict[tuple[str, str, str], list[PredictiveRecord]] = defaultdict(list)
    for rec in filtered:
        by_cat[rec.category_id].append(rec)
        key = (rec.taluka_name.strip(), rec.locality.strip() or "UNKNOWN_LOCALITY", rec.category_id)
        by_bucket[key].append(rec)

    dur_by_cat = {
        cid: compute_duration_distribution(rows, min_sample_size=min_sample_size)
        for cid, rows in sorted(by_cat.items())
    }

    hotspots: list[HotspotAdvisory] = []
    suppressed = 0
    is_synthetic = data_origin == "SYNTHETIC_HISTORY_BROAD_AREA"

    for (taluka, locality, cid), rows in sorted(by_bucket.items()):
        reported_cnt = len(rows)
        distinct_cnt = len({r.incident_id or r.record_id for r in rows})
        overdue_cnt = sum(
            1
            for r in rows
            if (
                (
                    r.resolution_date is not None
                    and (r.resolution_date - r.submission_date).days > r.sla_days
                )
                or (
                    r.resolution_date is None
                    and r.status.strip().upper() not in {"RESOLVED", "CLOSED"}
                    and (reference_date - r.submission_date).days > r.sla_days
                )
            )
        )

        if distinct_cnt < hotspot_min_distinct:
            continue

        if reported_cnt < min_sample_size:
            suppressed += 1
            conf: ConfidenceLabel = "SUPPRESSED_LOW_SAMPLE"
            uncertainty = (
                f"Forecast suppressed: only {reported_cnt} report(s) (< {min_sample_size}) "
                f"in {window_days}d window."
            )
            proposal = (
                f"Insufficient evidence to propose forecast for {cid} in {locality}, {taluka}; "
                "continue routine monitoring."
            )
        else:
            conf = "LOW" if is_synthetic or reported_cnt < 15 else "MODERATE"
            uncertainty = (
                "Derived from synthetic broad-area history; asset-level forecasting unsupported."
                if is_synthetic
                else f"Observed live pattern (n={reported_cnt}, distinct={distinct_cnt}); "
                "verify locally before committing resources."
            )
            proposal = (
                f"Advisory inspection check for recurring {cid} complaints around "
                f"{locality}, {taluka} ({distinct_cnt} distinct incidents, {overdue_cnt} overdue)."
            )

        hotspots.append(
            HotspotAdvisory(
                data_origin=data_origin,
                taluka_name=taluka,
                locality=locality,
                category_id=cid,
                window_start=window_start,
                window_end=reference_date,
                reported_count=reported_cnt,
                distinct_incident_count=distinct_cnt,
                overdue_count=overdue_cnt,
                sample_size=reported_cnt,
                confidence_level=conf,
                asset_level_forecast_supported=False,
                proposal=proposal,
                evidence_note=(
                    f"origin={data_origin}; reported={reported_cnt}; "
                    f"distinct={distinct_cnt}; overdue={overdue_cnt}"
                ),
                uncertainty_note=uncertainty,
            )
        )

    hotspots.sort(
        key=lambda h: (
            h.confidence_level != "SUPPRESSED_LOW_SAMPLE",
            h.overdue_count,
            h.distinct_incident_count,
        ),
        reverse=True,
    )

    limitations = [
        "All hotspot proposals are advisory investigation/prevention prompts only; "
        "no autonomous spending.",
        "Reported complaint counts and deduplicated distinct incident counts are "
        "tracked separately.",
    ]
    if is_synthetic:
        limitations.insert(
            0,
            "Source dataset is synthetic broad-area history (mock_grievance_history.csv); "
            "asset-level failure forecasts are disabled.",
        )

    return PredictiveA4Report(
        data_origin=data_origin,
        window_start=window_start,
        window_end=reference_date,
        total_reported_count=len(filtered),
        total_distinct_incident_count=len(distinct_overall),
        missing_data_count=missing_data,
        overall_duration=overall_dur,
        duration_by_category=dur_by_cat,
        hotspots=tuple(hotspots),
        suppressed_bucket_count=suppressed,
        asset_level_forecast_supported=False,
        limitations=tuple(limitations),
    )


def records_from_canonical_history(snapshot: Any) -> list[PredictiveRecord]:
    """Adapt `CanonicalDatasetSnapshot.history` rows strictly as synthetic broad-area origin."""
    out: list[PredictiveRecord] = []
    for rec in snapshot.history:
        out.append(
            PredictiveRecord(
                record_id=rec.grievance_id,
                incident_id=None,
                category_id=rec.category_id,
                taluka_name=rec.broad_location_taluka,
                locality=rec.broad_location_locality,
                submission_date=rec.submission_date,
                resolution_date=rec.resolution_date,
                sla_days=rec.sla_days,
                status=rec.status,
                data_origin="SYNTHETIC_HISTORY_BROAD_AREA",
            )
        )
    return out
