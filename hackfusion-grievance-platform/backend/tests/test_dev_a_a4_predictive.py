"""Dev A / A4 tests: provenance separation, deduplication, duration stats, and suppression."""

from __future__ import annotations

from datetime import date

from app.features.specialists.canonical_data import load_canonical_dataset
from app.features.v4_recurrence.predictive_a4 import (
    PredictiveRecord,
    build_predictive_a4_report,
    compute_duration_distribution,
    records_from_canonical_history,
)


def test_provenance_separation_and_deduplicated_counts() -> None:
    recs = [
        PredictiveRecord(
            record_id="L1",
            incident_id="INC-1",
            category_id="C001",
            taluka_name="Nanded",
            locality="Station Road",
            submission_date=date(2026, 12, 1),
            resolution_date=date(2026, 12, 4),
            sla_days=5,
            status="Resolved",
            data_origin="LIVE_OPERATIONAL",
        ),
        PredictiveRecord(
            record_id="L2",
            incident_id="INC-1",  # same incident as L1
            category_id="C001",
            taluka_name="Nanded",
            locality="Station Road",
            submission_date=date(2026, 12, 2),
            resolution_date=date(2026, 12, 5),
            sla_days=5,
            status="Resolved",
            data_origin="LIVE_OPERATIONAL",
        ),
        PredictiveRecord(
            record_id="H1",
            incident_id=None,
            category_id="C001",
            taluka_name="Nanded",
            locality="Station Road",
            submission_date=date(2026, 12, 1),
            resolution_date=date(2026, 12, 10),
            sla_days=5,
            status="Resolved",
            data_origin="SYNTHETIC_HISTORY_BROAD_AREA",
        ),
    ]
    recs.append(
        PredictiveRecord(
            record_id="OLD_MISSING",
            incident_id=None,
            category_id="",
            taluka_name="",
            locality="",
            submission_date=date(2020, 1, 1),
            resolution_date=None,
            sla_days=5,
            status="Open",
            data_origin="LIVE_OPERATIONAL",
        )
    )
    live = build_predictive_a4_report(
        recs,
        data_origin="LIVE_OPERATIONAL",
        reference_date=date(2026, 12, 29),
    )
    assert live.total_reported_count == 2
    assert live.total_distinct_incident_count == 1
    assert live.missing_data_count == 0
    assert live.overall_duration.mean_days == 3.0
    assert live.overall_duration.missing_resolution_date_count == 0


def test_low_sample_suppression_and_missing_duration_accounting() -> None:
    recs = [
        PredictiveRecord(
            record_id=f"R{i}",
            incident_id=f"I{i}",
            category_id="C003",
            taluka_name="Nanded",
            locality="Waghala",
            submission_date=date(2026, 12, 10),
            resolution_date=None if i == 0 else date(2026, 12, 14),
            sla_days=2,
            status="Open" if i == 0 else "Resolved",
            data_origin="LIVE_OPERATIONAL",
        )
        for i in range(4)  # < min_sample_size=5
    ]
    dur = compute_duration_distribution(recs, min_sample_size=5)
    assert dur.sample_size == 3
    assert dur.missing_resolution_date_count == 1
    assert "Low sample size" in dur.uncertainty_note

    report = build_predictive_a4_report(
        recs,
        data_origin="LIVE_OPERATIONAL",
        reference_date=date(2026, 12, 29),
        min_sample_size=5,
        hotspot_min_distinct=3,
    )
    assert report.suppressed_bucket_count == 1
    assert report.hotspots[0].confidence_level == "SUPPRESSED_LOW_SAMPLE"
    assert report.hotspots[0].advisory_only is True
    assert report.hotspots[0].autonomous_action_permitted is False


def test_synthetic_history_800_rows_disables_asset_forecasts() -> None:
    snap = load_canonical_dataset()
    records = records_from_canonical_history(snap)
    assert len(records) == 800
    max_sub = max(r.submission_date for r in records)
    report = build_predictive_a4_report(
        records,
        data_origin="SYNTHETIC_HISTORY_BROAD_AREA",
        reference_date=max_sub,
        window_days=3650,
    )
    assert report.total_reported_count == 800
    assert report.asset_level_forecast_supported is False
    assert report.overall_duration.sample_size > 0
    assert all(h.advisory_only and not h.autonomous_action_permitted for h in report.hotspots)
    assert any("synthetic broad-area history" in lim.lower() for lim in report.limitations)
