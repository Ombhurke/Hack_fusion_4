"""Bounded fan-out read orchestrator joining partial/failed/stale/conflicting branches."""

from __future__ import annotations

import concurrent.futures
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ._contracts_bridge import C3ProofAssessmentPacket
from .location import PermittedGeoResolution
from .schemas import (
    BranchReadResult,
    ContradictionRecord,
    FanoutBranchName,
    InvestigationIntakeInput,
    ServiceZoneRecord,
    UnknownRecord,
)

BranchReaderFn = Callable[[InvestigationIntakeInput], BranchReadResult]


@dataclass
class HistoricalOutcomeSummary:
    sample_count: int
    avg_resolution_days: float | None
    source_ref: str = "mock_grievance_history.csv"


@dataclass
class AdvisoryRecord:
    notice_id: str
    title: str
    effective_until: datetime
    status: str = "ACTIVE"
    summary: str = ""
    source_url: str = "https://nanded.gov.in/advisories"


@dataclass
class OwnerRecord:
    owner_id: str
    department_code: str
    jurisdiction_code: str
    source_ref: str


@dataclass
class InvestigationReadProviders:
    """Injectable read adapters for all six bounded A03 fan-out branches."""

    evidence_reader: BranchReaderFn | None = None
    history_reader: Callable[[InvestigationIntakeInput], HistoricalOutcomeSummary] | None = None
    sop_reader: Callable[[str | None, InvestigationIntakeInput], list[dict[str, Any]]] | None = None
    advisory_reader: (
        Callable[[str | None, InvestigationIntakeInput], list[AdvisoryRecord]] | None
    ) = None
    related_incident_reader: Callable[[InvestigationIntakeInput], list[dict[str, Any]]] | None = (
        None
    )
    ownership_reader: Callable[[InvestigationIntakeInput], list[OwnerRecord]] | None = None
    service_zones: list[ServiceZoneRecord] = field(default_factory=list)


def _default_evidence_branch(intake: InvestigationIntakeInput) -> BranchReadResult:
    c3: C3ProofAssessmentPacket | None = intake.c3_proof
    if c3 is not None:
        conflicts = [
            ContradictionRecord(
                code="C3_EVIDENCE_CONTRADICTION",
                field="evidence",
                summary=msg,
                sources=[ref.evidence_id for ref in c3.evidence_refs] or [c3.package_id],
                blocking=True,
            )
            for msg in c3.contradictions
        ]
        status = (
            "CONFLICT"
            if conflicts
            else ("UNAVAILABLE" if c3.verdict == "unavailable" else "SUCCEEDED")
        )
        missing = list(c3.limitations)
        if c3.required_next_check:
            missing.append(c3.required_next_check)
        return BranchReadResult(
            branch="evidence",
            status=status,
            facts={
                "package_id": c3.package_id,
                "verdict": c3.verdict,
                "evidence_count": len(c3.evidence_refs),
                "has_photo": intake.has_photo,
            },
            source_references=[c3.package_id, *(r.evidence_id for r in c3.evidence_refs)],
            conflicts=conflicts,
            missing_proof=missing,
            cost_units=0.05,
        )

    missing = [] if intake.has_photo else ["NO_CITIZEN_PHOTO_ATTACHED_AT_INTAKE"]
    return BranchReadResult(
        branch="evidence",
        status="SUCCEEDED",
        facts={
            "intake_without_photo_accepted": True,
            "has_photo": intake.has_photo,
            "completion_requires_valid_proof": True,
        },
        source_references=[intake.case_id],
        missing_proof=missing,
        cost_units=0.0,
    )


def _read_historical_branch(
    intake: InvestigationIntakeInput,
    providers: InvestigationReadProviders,
) -> BranchReadResult:
    if providers.history_reader is None:
        return BranchReadResult(
            branch="historical_outcomes",
            status="UNAVAILABLE",
            facts={"sample_count": 0, "avg_resolution_days": None},
            source_references=[],
            missing_proof=["HISTORICAL_PROVIDER_NOT_CONFIGURED"],
            cost_units=0.0,
            error_code="PROVIDER_NOT_CONFIGURED",
        )
    summary = providers.history_reader(intake)
    missing = ["INSUFFICIENT_HISTORICAL_SAMPLES"] if summary.sample_count < 3 else []
    return BranchReadResult(
        branch="historical_outcomes",
        status="SUCCEEDED" if summary.sample_count > 0 else "UNAVAILABLE",
        facts={
            "sample_count": summary.sample_count,
            "avg_resolution_days": summary.avg_resolution_days,
        },
        source_references=[summary.source_ref] if summary.sample_count > 0 else [],
        missing_proof=missing,
        cost_units=0.0,
        error_code=None if summary.sample_count > 0 else "NO_HISTORICAL_RECORDS",
    )


def _read_sops_branch(
    intake: InvestigationIntakeInput,
    sanitized_query: str | None,
    providers: InvestigationReadProviders,
) -> BranchReadResult:
    if sanitized_query is None:
        return BranchReadResult(
            branch="sops",
            status="REDACTED_SKIPPED",
            facts={"reason": "sensitive_or_identity_hiding_blocks_external_sop_query"},
            source_references=[],
            cost_units=0.0,
        )
    if providers.sop_reader is None:
        return BranchReadResult(
            branch="sops",
            status="UNAVAILABLE",
            facts={"sops": [], "sanitized_query": sanitized_query},
            source_references=[],
            missing_proof=["SOP_PROVIDER_NOT_CONFIGURED"],
            cost_units=0.0,
            error_code="PROVIDER_NOT_CONFIGURED",
        )
    sops = providers.sop_reader(sanitized_query, intake)
    if not sops:
        return BranchReadResult(
            branch="sops",
            status="UNAVAILABLE",
            facts={"sops": [], "sanitized_query": sanitized_query},
            source_references=[],
            missing_proof=["NO_ACTIVE_KNOWLEDGE_SOURCES"],
            cost_units=0.0,
            error_code="NO_ACTIVE_KNOWLEDGE_SOURCES",
        )
    refs = [str(s.get("sop_id") or s.get("title") or "sop") for s in sops]
    return BranchReadResult(
        branch="sops",
        status="SUCCEEDED",
        facts={"sops": sops, "sanitized_query": sanitized_query},
        source_references=refs,
        cost_units=0.0,
    )


def _read_advisories_branch(
    intake: InvestigationIntakeInput,
    sanitized_query: str | None,
    providers: InvestigationReadProviders,
    *,
    now: datetime,
) -> BranchReadResult:
    if sanitized_query is None:
        return BranchReadResult(
            branch="local_advisories",
            status="REDACTED_SKIPPED",
            facts={"reason": "sensitive_or_identity_hiding_blocks_external_advisory_query"},
            source_references=[],
            cost_units=0.0,
        )
    if providers.advisory_reader is None:
        return BranchReadResult(
            branch="local_advisories",
            status="UNAVAILABLE",
            facts={"advisories": [], "sanitized_query": sanitized_query},
            source_references=[],
            missing_proof=["ADVISORY_PROVIDER_NOT_CONFIGURED"],
            cost_units=0.0,
            error_code="PROVIDER_NOT_CONFIGURED",
        )
    notices = providers.advisory_reader(sanitized_query, intake)
    stale_notices: list[dict[str, Any]] = []
    active_notices: list[dict[str, Any]] = []
    for n in notices:
        entry = {
            "notice_id": n.notice_id,
            "title": n.title,
            "effective_until": n.effective_until.isoformat(),
            "status": n.status,
            "source_url": n.source_url,
        }
        if n.effective_until < now or n.status.upper() in {"EXPIRED", "SUPERSEDED", "STALE"}:
            stale_notices.append(entry)
        else:
            active_notices.append(entry)
    stale_detected = len(stale_notices) > 0 and len(active_notices) == 0
    return BranchReadResult(
        branch="local_advisories",
        status="STALE" if stale_detected else "SUCCEEDED",
        facts={
            "active_advisories": active_notices,
            "stale_advisories": stale_notices,
            "sanitized_query": sanitized_query,
        },
        source_references=[n.source_url for n in notices],
        missing_proof=(
            [f"STALE_LOCAL_NOTICE:{stale_notices[0]['notice_id']}"] if stale_notices else []
        ),
        stale_detected=bool(stale_notices),
        cost_units=0.03,
        error_code="STALE_NOTICE" if stale_detected else None,
    )


def _read_related_incidents_branch(
    intake: InvestigationIntakeInput,
    providers: InvestigationReadProviders,
) -> BranchReadResult:
    if providers.related_incident_reader is None:
        return BranchReadResult(
            branch="related_incidents",
            status="UNAVAILABLE",
            facts={"candidate_incidents": []},
            source_references=[],
            missing_proof=["RELATED_INCIDENT_PROVIDER_NOT_CONFIGURED"],
            cost_units=0.0,
            error_code="PROVIDER_NOT_CONFIGURED",
        )
    candidates = providers.related_incident_reader(intake)
    return BranchReadResult(
        branch="related_incidents",
        status="SUCCEEDED",
        facts={"candidate_incidents": candidates, "candidate_count": len(candidates)},
        source_references=[str(c.get("incident_id") or "cand") for c in candidates],
        cost_units=0.0,
    )


def _read_ownership_branch(
    intake: InvestigationIntakeInput,
    geo: PermittedGeoResolution,
    providers: InvestigationReadProviders,
) -> BranchReadResult:
    if providers.ownership_reader is not None:
        owners = providers.ownership_reader(intake)
    else:
        owners = [
            OwnerRecord(
                owner_id=oid,
                department_code=intake.department_code,
                jurisdiction_code=geo.jurisdiction_code or "UNRESOLVED",
                source_ref=geo.ward_or_zone or "service_zone_master",
            )
            for oid in geo.matched_owner_ids
        ]

    unique_owner_ids = sorted({o.owner_id for o in owners})
    unique_depts = sorted({o.department_code for o in owners})
    conflicts: list[ContradictionRecord] = []
    if len(unique_owner_ids) > 1 or len(unique_depts) > 1:
        conflicts.append(
            ContradictionRecord(
                code="CONFLICTING_OWNER_RECORDS",
                field="owner_id",
                summary=(
                    f"Conflicting ownership records: owners={unique_owner_ids}, "
                    f"departments={unique_depts}."
                ),
                sources=[o.source_ref for o in owners],
                blocking=True,
            )
        )
        return BranchReadResult(
            branch="ownership",
            status="CONFLICT",
            facts={"owners": [o.owner_id for o in owners], "departments": unique_depts},
            source_references=[o.source_ref for o in owners],
            conflicts=conflicts,
            cost_units=0.02,
            error_code="CONFLICTING_OWNER_RECORDS",
        )

    if not owners:
        return BranchReadResult(
            branch="ownership",
            status="MISSING_INPUT",
            facts={"owners": []},
            source_references=[],
            missing_proof=["UNRESOLVED_SERVICE_ZONE_OWNER"],
            cost_units=0.0,
            error_code="OWNERSHIP_MISSING",
        )

    return BranchReadResult(
        branch="ownership",
        status="SUCCEEDED",
        facts={
            "owner_id": owners[0].owner_id,
            "department_code": owners[0].department_code,
            "jurisdiction_code": owners[0].jurisdiction_code,
        },
        source_references=[owners[0].source_ref],
        cost_units=0.01,
    )


def execute_bounded_fanout(
    intake: InvestigationIntakeInput,
    geo: PermittedGeoResolution,
    sanitized_query: str | None,
    providers: InvestigationReadProviders,
    *,
    now: datetime | None = None,
    per_branch_timeout_seconds: float = 0.5,
) -> tuple[list[BranchReadResult], list[ContradictionRecord], list[UnknownRecord]]:
    """Run all 6 bounded read branches concurrently and join partial/timeout results explicitly."""
    ref_now = now or datetime.now(UTC)

    tasks: dict[FanoutBranchName, Callable[[], BranchReadResult]] = {
        "evidence": lambda: (
            providers.evidence_reader(intake)
            if providers.evidence_reader is not None
            else _default_evidence_branch(intake)
        ),
        "historical_outcomes": lambda: _read_historical_branch(intake, providers),
        "sops": lambda: _read_sops_branch(intake, sanitized_query, providers),
        "local_advisories": lambda: _read_advisories_branch(
            intake, sanitized_query, providers, now=ref_now
        ),
        "related_incidents": lambda: _read_related_incidents_branch(intake, providers),
        "ownership": lambda: _read_ownership_branch(intake, geo, providers),
    }

    results_by_branch: dict[FanoutBranchName, BranchReadResult] = {}
    contradictions: list[ContradictionRecord] = []
    unknowns: list[UnknownRecord] = []

    def _run_timed(
        branch: FanoutBranchName, fn: Callable[[], BranchReadResult]
    ) -> BranchReadResult:
        t0 = time.perf_counter()
        res = fn()
        elapsed_ms = round(max(0.0, (time.perf_counter() - t0) * 1000.0), 3)
        if res.latency_ms == 0.0:
            res = res.model_copy(update={"latency_ms": elapsed_ms})
        return res

    with concurrent.futures.ThreadPoolExecutor(
        max_workers=6,
        thread_name_prefix="a03-fanout",
    ) as pool:
        futures: dict[FanoutBranchName, concurrent.futures.Future[BranchReadResult]] = {
            branch: pool.submit(_run_timed, branch, fn) for branch, fn in tasks.items()
        }
        # Enforce bounded wait across all futures before joining individual timeouts.
        _done, _pending = concurrent.futures.wait(
            futures.values(),
            timeout=max(0.01, per_branch_timeout_seconds),
        )
        for branch, fut in futures.items():
            if not fut.done():
                fut.cancel()
                results_by_branch[branch] = BranchReadResult(
                    branch=branch,
                    status="TIMED_OUT",
                    latency_ms=round(per_branch_timeout_seconds * 1000.0, 3),
                    missing_proof=[f"BRANCH_TIMEOUT:{branch}"],
                    error_code="PROVIDER_TIMEOUT",
                )
                unknowns.append(
                    UnknownRecord(
                        code="PROVIDER_TIMEOUT",
                        field=branch,
                        summary=(
                            f"Bounded read branch '{branch}' timed out after "
                            f"{per_branch_timeout_seconds}s."
                        ),
                        blocking=False,
                    )
                )
                continue
            try:
                res = fut.result()
            except TimeoutError:
                res = BranchReadResult(
                    branch=branch,
                    status="TIMED_OUT",
                    latency_ms=round(per_branch_timeout_seconds * 1000.0, 3),
                    missing_proof=[f"BRANCH_TIMEOUT:{branch}"],
                    error_code="PROVIDER_TIMEOUT",
                )
                unknowns.append(
                    UnknownRecord(
                        code="PROVIDER_TIMEOUT",
                        field=branch,
                        summary=f"Bounded read branch '{branch}' timed out.",
                        blocking=False,
                    )
                )
            except Exception as exc:
                res = BranchReadResult(
                    branch=branch,
                    status="UNAVAILABLE",
                    missing_proof=[f"BRANCH_UNAVAILABLE:{branch}"],
                    error_code=type(exc).__name__[:64],
                )
                unknowns.append(
                    UnknownRecord(
                        code="PROVIDER_UNAVAILABLE",
                        field=branch,
                        summary=f"Branch '{branch}' unavailable: {type(exc).__name__}.",
                        blocking=False,
                    )
                )

            results_by_branch[branch] = res
            contradictions.extend(res.conflicts)
            if res.status == "STALE":
                unknowns.append(
                    UnknownRecord(
                        code="STALE_NOTICE",
                        field=branch,
                        summary="Only expired or superseded advisories were returned.",
                        blocking=False,
                    )
                )
            elif res.status == "UNAVAILABLE" and branch not in {"historical_outcomes"}:
                unknowns.append(
                    UnknownRecord(
                        code="BRANCH_UNAVAILABLE",
                        field=branch,
                        summary=f"Branch '{branch}' returned UNAVAILABLE ({res.error_code}).",
                        blocking=False,
                    )
                )

    ordered: list[BranchReadResult] = [
        results_by_branch[b]
        for b in (
            "evidence",
            "historical_outcomes",
            "sops",
            "local_advisories",
            "related_incidents",
            "ownership",
        )
    ]
    return ordered, contradictions, unknowns
