"""Adapter bridging existing Department AI classification/history into A03 investigation.

Preserves Category Master authoritative SLAs/departments, intake idempotency, and
approved PublicInformationService boundaries without mutating existing classification routes.
"""

from __future__ import annotations

from app.features.department_ai.classification_schemas import (
    ClassificationCatalogue,
    GrievanceClassificationInput,
    GrievanceTriageRunRecord,
)
from app.features.department_ai.historical_case_retrieval import (
    HistoricalCaseReference,
    search_historical_grievances,
)
from app.features.v4_investigation import (
    HistoricalOutcomeSummary,
    InvestigationIntakeInput,
    InvestigationOrchestrator,
    InvestigationReadProviders,
    InvestigationResult,
    ServiceZoneRecord,
)


def build_intake_from_classification(
    grievance: GrievanceClassificationInput,
    catalogue: ClassificationCatalogue,
    *,
    triage: GrievanceTriageRunRecord | None = None,
    idempotency_key: str,
    epoch: int = 1,
    has_photo: bool = False,
    landmark: str | None = None,
    asset_id: str | None = None,
) -> InvestigationIntakeInput:
    """Convert an intake/triage record + Category Master entry into an A03 intake packet."""
    cat_id = (
        (triage.recommended_category_id if triage else None)
        or grievance.submitted_category_id
        or "UNCLASSIFIED"
    )
    cat_entry = catalogue.category_map().get(cat_id)
    jur_entry = (
        catalogue.jurisdiction_by_id().get(grievance.submitted_jurisdiction_id)
        if grievance.submitted_jurisdiction_id is not None
        else None
    )

    dept_code = (
        (triage.recommended_department_code if triage else None)
        or (cat_entry.source_department_id if cat_entry else None)
        or "PWD"
    )
    jur_code = (triage.recommended_jurisdiction_code if triage else None) or (
        jur_entry.jurisdiction_code if jur_entry else None
    )
    sla_days = cat_entry.sla_days if cat_entry is not None else 5
    cat_priority = (
        (triage.recommended_priority if triage else None)
        or (cat_entry.default_priority if cat_entry else None)
        or "MEDIUM"
    )
    sensitive = bool(
        grievance.is_sensitive
        or (cat_entry.sensitive if cat_entry else False)
        or (triage.is_sensitive if triage else False)
    )
    identity_hiding = bool(
        grievance.identity_hiding
        or (cat_entry.identity_hiding if cat_entry else False)
        or (triage.identity_hiding if triage else False)
    )
    auto_allowed = bool(cat_entry.auto_resolution_allowed if cat_entry else False)

    lang = (
        grievance.preferred_language if grievance.preferred_language in {"en", "hi", "mr"} else "en"
    )

    return InvestigationIntakeInput(
        case_id=str(grievance.grievance_id),
        tracking_ref=grievance.tracking_ref,
        epoch=epoch,
        idempotency_key=idempotency_key,
        title=grievance.title,
        description=grievance.description,
        category_id=cat_id,
        department_code=dept_code,
        sla_days=sla_days,
        category_priority=cat_priority,
        auto_resolution_allowed=auto_allowed,
        is_urgent=cat_priority == "CRITICAL",
        is_sensitive=sensitive,
        identity_hiding=identity_hiding,
        preferred_language=lang,  # type: ignore[arg-type]
        jurisdiction_code=jur_code,
        taluka=grievance.broad_taluka,
        locality=grievance.broad_locality,
        landmark=landmark,
        asset_id=asset_id,
        has_photo=has_photo,
    )


def build_default_history_reader(
    reference_records: list[HistoricalCaseReference] | None = None,
):
    """Wrap `search_historical_grievances` cleanly as an A03 historical outcome provider.

    Uses actual elapsed calendar days (`resolution_date - submission_date`) from resolved/closed
    non-sensitive historical cases — NEVER substitutes configured `sla_days` as duration.
    """

    def _reader(intake: InvestigationIntakeInput) -> HistoricalOutcomeSummary:
        refs = (
            reference_records
            if reference_records is not None
            else search_historical_grievances(
                query=f"{intake.title} {intake.description[:120]}",
                department_id=intake.department_code,
                top_k=5,
            )
        )
        # Only resolved/closed precedents carry actual elapsed resolution duration.
        duration_samples = [
            float(r.actual_resolution_days)
            for r in refs
            if r.usage_role == "resolution_precedent" and r.actual_resolution_days is not None
        ]
        avg_days = (sum(duration_samples) / len(duration_samples)) if duration_samples else None
        cited_ids = [r.grievance_id for r in refs]
        return HistoricalOutcomeSummary(
            sample_count=len(duration_samples),
            avg_resolution_days=round(avg_days, 2) if avg_days is not None else None,
            source_ref=(
                f"historical_case_retrieval:calendar_days:refs={','.join(cited_ids)}"
                if cited_ids
                else "historical_case_retrieval:calendar_days:no_match"
            ),
        )

    return _reader


def investigate_classified_grievance(
    grievance: GrievanceClassificationInput,
    catalogue: ClassificationCatalogue,
    *,
    triage: GrievanceTriageRunRecord | None = None,
    idempotency_key: str,
    service_zones: list[ServiceZoneRecord] | None = None,
    extra_providers: InvestigationReadProviders | None = None,
) -> InvestigationResult:
    """Run A03 investigation cleanly from existing Department AI classification inputs."""
    intake = build_intake_from_classification(
        grievance,
        catalogue,
        triage=triage,
        idempotency_key=idempotency_key,
    )
    providers = extra_providers or InvestigationReadProviders(
        history_reader=build_default_history_reader(),
        service_zones=service_zones or [],
    )
    return InvestigationOrchestrator(providers).investigate(intake)
