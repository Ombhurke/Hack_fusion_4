"""Comprehensive A03 verification suite (Ticket A03 — Investigation and ownership)."""

from __future__ import annotations

import time
import uuid
from datetime import timedelta

from contracts.v4 import (
    PILOT_FREEZE_INSTANT,
    C2CaseTaskPacket,
    C3EvidenceRef,
    C3ProofAssessmentPacket,
    VirtualClock,
)

from app.features.department_ai.classification_schemas import (
    CatalogueCategoryEntry,
    CatalogueDepartmentEntry,
    CatalogueJurisdictionEntry,
    ClassificationCatalogue,
    GrievanceClassificationInput,
)
from app.features.department_ai.historical_case_retrieval import HistoricalCaseReference
from app.features.department_ai.v4_investigation_adapter import (
    build_default_history_reader,
    investigate_classified_grievance,
)
from app.features.v4_investigation import (
    AdvisoryRecord,
    HistoricalOutcomeSummary,
    InvestigationIntakeInput,
    InvestigationOrchestrator,
    InvestigationReadProviders,
    OwnerRecord,
    ServiceZoneRecord,
    register_a03_v4_handler,
)
from app.features.v4_runtime import (
    C1RuntimeAdapters,
    DurableWorkflowRunner,
    InMemoryV4RuntimeStore,
    clear_v4_worker_handlers,
)


def _sample_zones() -> list[ServiceZoneRecord]:
    return [
        ServiceZoneRecord(
            zone_id="ZONE-NNW-04",
            jurisdiction_code="NNW-ZONE-A",
            ward_or_locality="Shastri Nagar",
            department_code="ELC",
            owner_id="officer-elc-04",
            asset_ids=["POLE-441", "TX-09"],
            landmarks=["Shastri Nagar School", "Shivaji Chowk"],
            min_lat=19.14,
            max_lat=19.18,
            min_lon=77.29,
            max_lon=77.33,
            max_accuracy_meters=150.0,
        ),
        ServiceZoneRecord(
            zone_id="ZONE-WTR-02",
            jurisdiction_code="NNW-ZONE-B",
            ward_or_locality="Vazirabad",
            department_code="WTR",
            owner_id="officer-wtr-02",
            asset_ids=["PIPE-MAIN-07"],
            landmarks=["Vazirabad Tank"],
            min_lat=19.15,
            max_lat=19.19,
            min_lon=77.30,
            max_lon=77.35,
            max_accuracy_meters=150.0,
        ),
    ]


def test_mixed_language_hazard_and_private_detail_exclusion() -> None:
    """Mixed EN/HI/MR hazard routes to human queue & scrubs PII from outward queries."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    orch = InvestigationOrchestrator(
        InvestigationReadProviders(service_zones=_sample_zones()),
        clock=clock,
    )
    intake = InvestigationIntakeInput(
        case_id="case-a03-mixed-01",
        tracking_ref="LS-2026-A03MIX01",
        epoch=1,
        idempotency_key="idem-a03-mixed-01",
        title="माझ्या वाडीत विजेचा खांब पडला आहे live taar sparking",
        description=(
            "Near Shastri Nagar School call me at +91 9876543210 email citizen@example.com "
            "house no 42 Aadhaar 1234 5678 9012 coordinates 19.16234, 77.31122 live wire!"
        ),
        category_id="ELC_POLE_DOWN",
        department_code="ELC",
        sla_days=2,
        category_priority="HIGH",
        preferred_language="mr",
        taluka="Nanded",
        locality="Shastri Nagar",
        landmark="Shastri Nagar School",
        asset_id="POLE-441",
    )

    res = orch.investigate(intake)
    assert res.intake_routing == "IMMEDIATE_HUMAN_QUEUE"
    assert res.human_queue_reason == "URGENT_HAZARD_PRIORITY"
    assert res.risk_level == "CRITICAL"
    assert isinstance(res.c2_packet, C2CaseTaskPacket)
    assert res.c2_packet.risk_level == "CRITICAL"
    assert res.sanitized_external_queries, "Non-sensitive urgent queries still sanitized safely"
    query_blob = " ".join(res.sanitized_external_queries)
    for leaked in ("9876543210", "citizen@example.com", "1234 5678 9012", "19.16234"):
        assert leaked not in query_blob

    # Idempotency check preserves exact investigation packet
    replay = orch.investigate(intake)
    assert replay.idempotent_reused is True
    assert replay.c2_packet.packet_id == res.c2_packet.packet_id


def test_sensitive_and_identity_hiding_block_external_queries_before_enrichment() -> None:
    """Sensitive/identity-hiding cases route to human queue with zero outward reads."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    called_external = 0

    def _fail_if_called(_q: str | None, _i: InvestigationIntakeInput):
        nonlocal called_external
        called_external += 1
        return []

    orch = InvestigationOrchestrator(
        InvestigationReadProviders(
            service_zones=_sample_zones(),
            sop_reader=_fail_if_called,
            advisory_reader=_fail_if_called,
        ),
        clock=clock,
    )
    intake = InvestigationIntakeInput(
        case_id="case-a03-sens-01",
        tracking_ref="LS-2026-A03SENS1",
        idempotency_key="idem-a03-sens-01",
        title="Confidential harassment and corruption report",
        description="Official threatened citizen on call +91 9988776655 in Vazirabad.",
        category_id="GOV_ETHICS",
        department_code="WTR",
        is_sensitive=True,
        identity_hiding=True,
        taluka="Nanded",
        locality="Vazirabad",
    )

    res = orch.investigate(intake)
    assert called_external == 0
    assert res.intake_routing == "IMMEDIATE_HUMAN_QUEUE"
    assert res.human_queue_reason == "SENSITIVE_OR_IDENTITY_PROTECTED_CASE"
    assert res.sanitized_external_queries == []
    assert res.c2_packet.is_sensitive is True
    assert res.c2_packet.identity_hiding is True
    statuses = {b.branch: b.status for b in res.fanout_results}
    assert statuses["sops"] == "REDACTED_SKIPPED"
    assert statuses["local_advisories"] == "REDACTED_SKIPPED"


def test_conflicting_owner_records_surface_typed_contradiction() -> None:
    """Conflicting owners fail closed into NEEDS_CLARIFICATION with typed contradiction."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    orch = InvestigationOrchestrator(
        InvestigationReadProviders(
            service_zones=_sample_zones(),
            ownership_reader=lambda _i: [
                OwnerRecord(
                    owner_id="officer-elc-04",
                    department_code="ELC",
                    jurisdiction_code="NNW-ZONE-A",
                    source_ref="zone_master_v2",
                ),
                OwnerRecord(
                    owner_id="officer-pwd-09",
                    department_code="PWD",
                    jurisdiction_code="NNW-ZONE-B",
                    source_ref="ward_roster_2026",
                ),
            ],
        ),
        clock=clock,
    )
    intake = InvestigationIntakeInput(
        case_id="case-a03-conflict-01",
        tracking_ref="LS-2026-A03CONF1",
        idempotency_key="idem-a03-conflict-01",
        title="Roadlight pole ownership disputed at ward boundary",
        description="Streetlight pole broken along boundary lane near Shastri Nagar School.",
        category_id="ELC_STREETLIGHT",
        department_code="ELC",
        taluka="Nanded",
        locality="Shastri Nagar",
        landmark="Shastri Nagar School",
    )

    res = orch.investigate(intake)
    assert res.intake_routing == "NEEDS_CLARIFICATION"
    assert any(c.code == "CONFLICTING_OWNER_RECORDS" for c in res.contradictions)
    own_branch = next(b for b in res.fanout_results if b.branch == "ownership")
    assert own_branch.status == "CONFLICT"


def test_missing_and_low_accuracy_location_never_assume_gps() -> None:
    """Missing location or noisy GPS refuses silent snapping and prompts for context."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    orch = InvestigationOrchestrator(
        InvestigationReadProviders(service_zones=_sample_zones()),
        clock=clock,
    )
    no_loc = InvestigationIntakeInput(
        case_id="case-a03-noloc-01",
        tracking_ref="LS-2026-A03NOLOC",
        idempotency_key="idem-a03-noloc-01",
        title="Streetlight out since yesterday",
        description="Light not turning on after sunset in our lane.",
        category_id="ELC_STREETLIGHT",
        department_code="ELC",
        gps_consent=False,
    )
    res_missing = orch.investigate(no_loc)
    assert res_missing.geo_resolution.status == "MISSING"
    assert res_missing.geo_resolution.assumed_gps_avoided is True
    assert res_missing.geo_resolution.gps_lat is None
    assert res_missing.intake_routing == "NEEDS_CLARIFICATION"
    assert res_missing.missing_context_prompt is not None
    assert any(u.code == "MISSING_LOCATION_CONTEXT" for u in res_missing.unknowns)

    low_acc_gps = no_loc.model_copy(
        update={
            "case_id": "case-a03-lowgps-01",
            "idempotency_key": "idem-a03-lowgps-01",
            "gps_consent": True,
            "permitted_lat": 19.16,
            "permitted_lon": 77.31,
            "gps_accuracy_meters": 650.0,
        }
    )
    res_noisy = orch.investigate(low_acc_gps)
    assert res_noisy.geo_resolution.gps_permitted is False
    assert res_noisy.geo_resolution.gps_lat is None
    assert any(u.code == "GPS_LOW_ACCURACY_IGNORED" for u in res_noisy.unknowns)


def test_provider_timeout_and_stale_notice_never_return_empty_success() -> None:
    """Timed-out branch and expired advisory join explicitly with typed unknowns."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)

    def _slow_incidents(_i: InvestigationIntakeInput):
        time.sleep(0.18)
        return []

    def _stale_advisory(_q: str | None, _i: InvestigationIntakeInput):
        return [
            AdvisoryRecord(
                notice_id="ADV-OLD-2025",
                title="Scheduled maintenance complete",
                effective_until=clock.now() - timedelta(days=5),
                status="EXPIRED",
                source_url="https://nanded.gov.in/old-notice",
            )
        ]

    orch = InvestigationOrchestrator(
        InvestigationReadProviders(
            service_zones=_sample_zones(),
            advisory_reader=_stale_advisory,
            related_incident_reader=_slow_incidents,
            history_reader=lambda _i: HistoricalOutcomeSummary(
                sample_count=5, avg_resolution_days=4.5
            ),
        ),
        clock=clock,
        per_branch_timeout_seconds=0.05,
    )
    intake = InvestigationIntakeInput(
        case_id="case-a03-partial-01",
        tracking_ref="LS-2026-A03PART1",
        idempotency_key="idem-a03-partial-01",
        title="Tap water supply irregular",
        description="Water pressure low for 2 days in Vazirabad near Vazirabad Tank.",
        category_id="WTR_LOW_PRESSURE",
        department_code="WTR",
        sla_days=4,
        taluka="Nanded",
        locality="Vazirabad",
        landmark="Vazirabad Tank",
        asset_id="PIPE-MAIN-07",
        supply_schedule_active=True,
    )

    res = orch.investigate(intake)
    by_branch = {b.branch: b for b in res.fanout_results}
    assert by_branch["related_incidents"].status == "TIMED_OUT"
    assert by_branch["local_advisories"].status == "STALE"
    assert by_branch["local_advisories"].stale_detected is True
    unknown_codes = {u.code for u in res.unknowns}
    assert {"PROVIDER_TIMEOUT", "STALE_NOTICE", "SCHEDULE_NOT_RESTORATION_PROOF"} <= unknown_codes
    assert res.delay_risk.potential_delay_flagged is True
    assert res.delay_risk.schedule_only_restoration_inferred is False
    assert res.civic_impact_candidate.evaluated_as_candidate_only is True
    assert res.civic_impact_candidate.promoted is False


def test_risk_weighted_by_severity_and_impact_over_raw_complaint_count() -> None:
    """Single severe safety hazard outranks high raw complaint volume minor defect."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    orch = InvestigationOrchestrator(
        InvestigationReadProviders(service_zones=_sample_zones()),
        clock=clock,
    )
    high_count_minor = InvestigationIntakeInput(
        case_id="case-a03-count-50",
        tracking_ref="LS-2026-A03CNT50",
        idempotency_key="idem-a03-count-50",
        title="Park bench paint faded",
        description="Paint peeling on footpath bench near Shastri Nagar School.",
        category_id="PWD_COSMETIC",
        department_code="ELC",
        category_priority="LOW",
        locality="Shastri Nagar",
        landmark="Shastri Nagar School",
        reported_complaint_count=50,
    )
    single_critical = InvestigationIntakeInput(
        case_id="case-a03-crit-1",
        tracking_ref="LS-2026-A03CRIT1",
        idempotency_key="idem-a03-crit-1",
        title="Sparking transformer and live wire near school gate",
        description="Live wire sparking outside Shastri Nagar School gate after rain.",
        category_id="ELC_HAZARD",
        department_code="ELC",
        category_priority="MEDIUM",
        locality="Shastri Nagar",
        landmark="Shastri Nagar School",
        reported_complaint_count=1,
    )

    minor_res = orch.investigate(high_count_minor)
    crit_res = orch.investigate(single_critical)

    assert minor_res.risk_level == "LOW"
    assert crit_res.risk_level == "CRITICAL"
    assert (
        crit_res.civic_impact_candidate.candidate_score
        > minor_res.civic_impact_candidate.candidate_score
    )


def test_classification_adapter_c3_proof_and_a02_runtime_integration() -> None:
    """Category Master adapter + C3 evidence + A02 DurableWorkflowRunner compose cleanly."""
    dept_id = uuid.uuid4()
    jur_id = uuid.uuid4()
    cat = ClassificationCatalogue(
        catalogue_version="cat-test-v1",
        categories=[
            CatalogueCategoryEntry(
                category_id="WTR_CONTAMINATED",
                category_name="Water Supply",
                subcategory="Contaminated Water",
                responsible_department_id=dept_id,
                source_department_id="WTR",
                department_name="Water Supply",
                sla_days=3,
                sensitive=False,
                identity_hiding=False,
                default_priority="HIGH",
                auto_resolution_allowed=False,
            )
        ],
        departments=[
            CatalogueDepartmentEntry(
                department_id=dept_id,
                source_department_id="WTR",
                department_name="Water Supply",
                jurisdiction_ids=[jur_id],
            )
        ],
        jurisdictions=[
            CatalogueJurisdictionEntry(
                id=jur_id,
                jurisdiction_code="NNW-ZONE-B",
                name="Nanded North West B",
                jurisdiction_level="zone",
            )
        ],
    )
    grievance = GrievanceClassificationInput(
        grievance_id=uuid.uuid4(),
        tracking_ref="LS-2026-WTR777",
        title="गढूळ पाणी coming in Vazirabad pipeline",
        description="Dirty drinking water supply near Vazirabad Tank since morning.",
        broad_taluka="Nanded",
        broad_locality="Vazirabad",
        submitted_category_id="WTR_CONTAMINATED",
        submitted_jurisdiction_id=jur_id,
        preferred_language="mr",
    )
    hist_refs = [
        HistoricalCaseReference(
            grievance_id=f"hist-{i}",
            category_id="WTR_CONTAMINATED",
            department_id="WTR",
            broad_location_taluka="Nanded",
            broad_location_locality="Vazirabad",
            status="RESOLVED",
            resolution_summary="Flushed main valve",
            sla_days=4,
            score=0.9,
        )
        for i in range(3)
    ]

    providers = InvestigationReadProviders(
        history_reader=build_default_history_reader(hist_refs),
        service_zones=_sample_zones(),
    )
    res = investigate_classified_grievance(
        grievance,
        cat,
        idempotency_key="adapter-wtr-777",
        extra_providers=providers,
    )
    assert res.c2_packet.department_id == "WTR"
    assert res.delay_risk.sla_days == 3
    assert res.delay_risk.potential_delay_flagged is True

    # Integrate C3 contradiction + A02 DurableWorkflowRunner step
    clear_v4_worker_handlers()
    try:
        clock = VirtualClock(PILOT_FREEZE_INSTANT)
        store = InMemoryV4RuntimeStore(clock=clock)
        adapters = C1RuntimeAdapters(store)
        orch = InvestigationOrchestrator(providers, clock=clock)
        register_a03_v4_handler(orch, graph_revision="v4-a03-investigation-v1")

        c3 = C3ProofAssessmentPacket(
            package_id="c3-pkg-1",
            version=1,
            case_id="case-a03-run-1",
            evidence_refs=[
                C3EvidenceRef(
                    evidence_id="ev-101",
                    role_scope="officer",
                    content_sha256="a" * 32,
                    captured_or_received_at="2026-12-25T10:00:00Z",
                )
            ],
            verdict="contradictory",
            contradictions=["Before/after street sign mismatch"],
            rubric_version="roads-rubric-v1",
        )
        step_intake = InvestigationIntakeInput(
            case_id="case-a03-run-1",
            tracking_ref="LS-2026-A03RUN1",
            idempotency_key="idem-a03-run-1",
            title="Pipeline leak near Vazirabad Tank",
            description="Water main leaking near Vazirabad Tank junction.",
            category_id="WTR_CONTAMINATED",
            department_code="WTR",
            taluka="Nanded",
            locality="Vazirabad",
            landmark="Vazirabad Tank",
            c3_proof=c3,
        )
        job, _ = adapters.enqueue(
            case_id="case-a03-run-1",
            pinned_graph_revision="v4-a03-investigation-v1",
            idempotency_key="a03-job-1",
            department_code="WTR",
            payload={"intake": step_intake.model_dump(mode="json")},
        )
        runner = DurableWorkflowRunner(store, adapters=adapters)
        claimed = store.claim_next_job("w-a03")
        assert claimed is not None and claimed.job_id == job.job_id
        assert runner.process_claimed_job(claimed, worker_id="w-a03") == "completed"
        thread = store.get_thread("case-a03-run-1")
        assert thread is not None and thread.checkpoint_cursor == "a03:NEEDS_CLARIFICATION"
    finally:
        clear_v4_worker_handlers()
