"""A03 Investigation & Ownership Orchestrator (CP01-CP05 / G01, G03, G14)."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from ._contracts_bridge import (
    C2CaseTaskPacket,
    C2RequiredTaskSpec,
    RiskLevel,
    VirtualClock,
)
from .fanout import InvestigationReadProviders, execute_bounded_fanout
from .location import resolve_permitted_location
from .privacy import (
    MultilingualSignalSummary,
    extract_mixed_language_signals,
    sanitize_external_investigation_query,
)
from .schemas import (
    CivicImpactCandidate,
    ContradictionRecord,
    DelayRiskAssessment,
    InvestigationIntakeInput,
    InvestigationResult,
    PermittedGeoResolution,
    UnknownRecord,
)

if TYPE_CHECKING:
    from app.features.v4_runtime import DurableExecutionContext, StepOutcome

_RISK_ORDER: dict[RiskLevel, int] = {
    "LOW": 1,
    "MEDIUM": 2,
    "HIGH": 3,
    "CRITICAL": 4,
}


def evaluate_civic_impact_candidate(
    intake: InvestigationIntakeInput,
    signals: MultilingualSignalSummary,
    geo: PermittedGeoResolution,
) -> CivicImpactCandidate:
    """Evaluate civic_impact strictly as a non-binding candidate (never auto-promoted)."""
    score = signals.severity_score
    if geo.asset_id:
        score = min(1.0, score + 0.05)
    # Raw complaint count adds at most a small bounded tie-breaker, never overriding severity.
    if intake.reported_complaint_count >= 5:
        score = min(1.0, score + 0.04)

    if score >= 0.85:
        band = "SEVERE"
    elif score >= 0.65:
        band = "ELEVATED"
    elif score >= 0.40:
        band = "MODERATE"
    else:
        band = "LOW"

    return CivicImpactCandidate(
        evaluated_as_candidate_only=True,
        promoted=False,
        candidate_score=round(score, 3),
        candidate_band=band,
        severity_signals=list(signals.detected_signals),
        impact_basis=(
            f"Candidate civic_impact score={score:.3f} driven by hazard severity signals "
            f"{list(signals.detected_signals) or ['ROUTINE']} "
            f"(complaint_count={intake.reported_complaint_count} advisory only)."
        ),
    )


def _compute_severity_weighted_risk(
    intake: InvestigationIntakeInput,
    signals: MultilingualSignalSummary,
) -> tuple[RiskLevel, str]:
    """Compute final risk level based on severity and life/service impact, not complaint count."""
    risk = intake.category_priority
    reasons: list[str] = [f"category_master_default={intake.category_priority}"]

    if signals.urgent_hazard_detected:
        risk = "CRITICAL"
        reasons.append("critical_hazard_or_urgent_flag")
    elif signals.sensitive_cue_detected or intake.is_sensitive or intake.identity_hiding:
        if _RISK_ORDER[risk] < _RISK_ORDER["HIGH"]:
            risk = "HIGH"
        reasons.append("sensitive_or_identity_protected")
    elif signals.severity_score >= 0.70 and _RISK_ORDER[risk] < _RISK_ORDER["HIGH"]:
        risk = "HIGH"
        reasons.append("high_service_disruption_cues")

    return risk, "; ".join(reasons)


class InvestigationOrchestrator:
    """Durable, privacy-preserving post-intake investigation & ownership planner."""

    def __init__(
        self,
        providers: InvestigationReadProviders | None = None,
        *,
        clock: VirtualClock | None = None,
        per_branch_timeout_seconds: float = 0.5,
    ) -> None:
        self._providers = providers or InvestigationReadProviders()
        self._clock = clock
        self._per_branch_timeout_seconds = per_branch_timeout_seconds
        self._lock = threading.RLock()
        self._idempotency_cache: dict[tuple[str, int, str], InvestigationResult] = {}

    def _now(self) -> datetime:
        return self._clock.now() if self._clock is not None else datetime.now(UTC)

    def investigate(self, intake: InvestigationIntakeInput) -> InvestigationResult:
        cache_key = (intake.case_id, intake.epoch, intake.idempotency_key)
        with self._lock:
            cached = self._idempotency_cache.get(cache_key)
            if cached is not None:
                return cached.model_copy(update={"idempotent_reused": True})

        now = self._now()

        # Step 01: Check urgency, sensitive, and identity-hiding flags BEFORE enrichment.
        signals = extract_mixed_language_signals(
            title=intake.title,
            description=intake.description,
            is_urgent_flag=intake.is_urgent,
            is_sensitive_flag=intake.is_sensitive,
        )
        restricted = bool(
            intake.is_sensitive or intake.identity_hiding or signals.sensitive_cue_detected
        )
        urgent = bool(intake.is_urgent or signals.urgent_hazard_detected)

        # Keep private details out of external queries (None blocks external reads entirely).
        sanitized_query = sanitize_external_investigation_query(
            category_id=intake.category_id,
            department_code=intake.department_code,
            broad_taluka=intake.taluka,
            query_topic=f"{intake.title} {intake.description[:120]}",
            is_sensitive=restricted,
            identity_hiding=intake.identity_hiding,
        )
        external_queries = [sanitized_query] if sanitized_query is not None else []

        # Step 02: Permitted coordinates, landmarks, asset, jurisdiction & candidate civic_impact.
        geo, geo_contradictions, geo_unknowns = resolve_permitted_location(
            intake,
            service_zones=self._providers.service_zones,
        )
        civic_impact = evaluate_civic_impact_candidate(intake, signals, geo)

        # Step 03: Bounded concurrent fan-out reads with explicit partial join.
        branch_results, fanout_contradictions, fanout_unknowns = execute_bounded_fanout(
            intake,
            geo,
            sanitized_query,
            self._providers,
            now=now,
            per_branch_timeout_seconds=self._per_branch_timeout_seconds,
        )

        contradictions: list[ContradictionRecord] = [
            *geo_contradictions,
            *fanout_contradictions,
        ]
        unknowns: list[UnknownRecord] = [*geo_unknowns, *fanout_unknowns]

        # Ensure schedule alone never infers service restoration.
        if intake.supply_schedule_active:
            unknowns.append(
                UnknownRecord(
                    code="SCHEDULE_NOT_RESTORATION_PROOF",
                    field="service_restoration",
                    summary=(
                        "Active supply/repair schedule cannot verify service restoration without "
                        "authorized proof or direct verification."
                    ),
                    blocking=False,
                )
            )

        risk_level, risk_basis = _compute_severity_weighted_risk(intake, signals)

        # Delay assessment combining Category Master SLA days + historical duration evidence.
        hist_branch = next((b for b in branch_results if b.branch == "historical_outcomes"), None)
        hist_days = hist_branch.facts.get("avg_resolution_days") if hist_branch else None
        hist_samples = int(hist_branch.facts.get("sample_count", 0)) if hist_branch else 0
        sla_due_at = now + timedelta(days=intake.sla_days)
        potential_delay = bool(
            hist_days is not None
            and hist_samples >= 3
            and float(hist_days) >= (0.85 * float(intake.sla_days))
        )
        delay_reason = None
        if potential_delay and hist_days is not None:
            delay_reason = (
                f"Historical average resolution ({float(hist_days):.1f}d across "
                f"n={hist_samples}) approaches/exceeds verified SLA ({intake.sla_days}d)."
            )
        delay_risk = DelayRiskAssessment(
            verified_priority=risk_level,
            sla_days=intake.sla_days,
            sla_due_at=sla_due_at,
            historical_avg_days=float(hist_days) if hist_days is not None else None,
            historical_sample_count=hist_samples,
            potential_delay_flagged=potential_delay,
            delay_reason=delay_reason,
            schedule_only_restoration_inferred=False,
        )

        # Step 04: Determine permitted next action & human vs clarification vs ready routing.
        ownership_branch = next((b for b in branch_results if b.branch == "ownership"), None)
        owner_id = (
            str(ownership_branch.facts.get("owner_id") or "")
            if ownership_branch and ownership_branch.status == "SUCCEEDED"
            else (
                geo.matched_owner_ids[0]
                if len(geo.matched_owner_ids) == 1
                else "UNASSIGNED_REVIEW_QUEUE"
            )
        )

        human_queue_reason: str | None = None
        missing_prompt = geo.missing_context_prompt
        if restricted:
            intake_routing = "IMMEDIATE_HUMAN_QUEUE"
            human_queue_reason = "SENSITIVE_OR_IDENTITY_PROTECTED_CASE"
            next_action = "ROUTE_TO_AUTHORIZED_HUMAN_RESTRICTED_QUEUE"
        elif urgent:
            intake_routing = "IMMEDIATE_HUMAN_QUEUE"
            human_queue_reason = "URGENT_HAZARD_PRIORITY"
            next_action = "DISPATCH_IMMEDIATE_HUMAN_EMERGENCY_REVIEW"
        elif any(c.blocking for c in contradictions) or geo.status in {"MISSING", "CONTRADICTORY"}:
            intake_routing = "NEEDS_CLARIFICATION"
            next_action = "REQUEST_LOCATION_OR_RESOLVE_OWNER_CONFLICT"
            if missing_prompt is None and contradictions:
                missing_prompt = contradictions[0].summary
        else:
            intake_routing = "INVESTIGATED_READY"
            next_action = (
                "PRE_BREACH_SUPERVISOR_ATTENTION"
                if potential_delay
                else "PROCEED_TO_INCIDENT_AND_ELIGIBILITY"
            )

        required_task = C2RequiredTaskSpec(
            task_id=f"inv-task-{intake.case_id}",
            title=f"Investigation follow-up: {intake.title[:120]}",
            work_code=intake.category_id,
            owning_officer_id=owner_id if len(owner_id) >= 2 else "UNASSIGNED_REVIEW_QUEUE",
            responsible_party_id=None,
            rubric_id=f"rubric:{intake.department_code.lower()}:v1",
            due_at=sla_due_at,
            mandatory=True,
        )

        exclusions: list[str] = []
        if not intake.has_photo:
            exclusions.append("NO_PHOTO_AT_INTAKE")
        for b in branch_results:
            if b.status in {"TIMED_OUT", "UNAVAILABLE", "STALE", "CONFLICT", "REDACTED_SKIPPED"}:
                exclusions.append(f"{b.branch.upper()}:{b.status}")

        c2_packet = C2CaseTaskPacket(
            packet_id=f"c2pkt-{intake.case_id}-e{intake.epoch}",
            case_id=intake.case_id,
            tracking_ref=intake.tracking_ref,
            epoch=intake.epoch,
            department_id=intake.department_code,
            asset_or_zone=geo.asset_id or geo.ward_or_zone or geo.locality or "UNRESOLVED_LOCATION",
            scope_jurisdiction=geo.jurisdiction_code
            or intake.jurisdiction_code
            or "UNRESOLVED_JURISDICTION",
            risk_level=risk_level,
            owner_id=owner_id if len(owner_id) >= 2 else "UNASSIGNED_REVIEW_QUEUE",
            required_tasks=[required_task],
            due_at=sla_due_at,
            proof_requirements=["verified_field_proof_or_authorized_inspection"],
            exclusions=exclusions,
            is_sensitive=restricted,
            identity_hiding=intake.identity_hiding,
            eligible_contractors=[],
            eligibility_outcome="NO_MATCH_MANUAL_TASK"
            if intake_routing != "INVESTIGATED_READY"
            else "ELIGIBLE",
            rejection_reasons=[c.code for c in contradictions],
        )

        result = InvestigationResult(
            case_id=intake.case_id,
            epoch=intake.epoch,
            idempotency_key=intake.idempotency_key,
            intake_routing=intake_routing,
            human_queue_reason=human_queue_reason,
            next_permitted_action=next_action,
            recommended_due_at=sla_due_at,
            risk_level=risk_level,
            risk_basis=risk_basis,
            geo_resolution=geo,
            civic_impact_candidate=civic_impact,
            delay_risk=delay_risk,
            fanout_results=branch_results,
            contradictions=contradictions,
            unknowns=unknowns,
            missing_context_prompt=missing_prompt,
            sanitized_external_queries=external_queries,
            c2_packet=c2_packet,
            idempotent_reused=False,
        )
        with self._lock:
            self._idempotency_cache[cache_key] = result
        return result


def register_a03_v4_handler(
    orchestrator: InvestigationOrchestrator,
    *,
    graph_revision: str = "v4-a03-investigation-v1",
) -> None:
    """Register the A03 investigation step onto the A02 durable runtime registry."""
    from app.features.v4_runtime import StepOutcome, V4RuntimeError, register_v4_worker_handler

    def _handler(ctx: DurableExecutionContext) -> StepOutcome:
        raw_intake = ctx.job.payload.get("intake")
        if not isinstance(raw_intake, dict):
            raise V4RuntimeError(
                "V4_MISSING_INTAKE_PAYLOAD",
                (
                    f"Durable investigation job {ctx.job.job_id} for case {ctx.thread.case_id} "
                    "is missing its canonical intake payload."
                ),
                retryable=False,
            )
        intake = InvestigationIntakeInput.model_validate(raw_intake)
        out = orchestrator.investigate(intake)
        return StepOutcome(
            outcome_kind="COMPLETED",
            next_cursor=f"a03:{out.intake_routing}",
            checkpoint_payload={
                "c2_packet_id": out.c2_packet.packet_id,
                "intake_routing": out.intake_routing,
                "risk_level": out.risk_level,
            },
        )

    register_v4_worker_handler(graph_revision, _handler)


def register_default_v4_a03_postgres_handler(
    settings: object,
    *,
    graph_revision: str = "v4-a03-investigation-v1",
) -> None:
    """Register the real PostgreSQL-backed A03 investigation handler if unset.

    Reads canonical case fields and the active published employee revision directly
    from PostgreSQL — never substitutes preset snapshots or returns false success on
    missing case data or unpublished employees.
    """
    from app.core.database import open_backend_service_transaction
    from app.features.v4_runtime import (
        StepOutcome,
        V4RuntimeError,
        get_v4_worker_handler,
        register_v4_worker_handler,
    )

    if get_v4_worker_handler(graph_revision) is not None:
        return

    def _pg_handler(ctx: DurableExecutionContext) -> StepOutcome:
        case_key = ctx.thread.grievance_id or ctx.thread.case_id
        with open_backend_service_transaction(settings) as conn:  # type: ignore[arg-type]
            row = conn.execute(
                """
                SELECT g.id::text, g.tracking_ref, g.title, g.public_summary,
                       COALESCE(pd.raw_complaint_text, g.public_summary),
                       g.category_id, d.source_department_id, g.department_id::text,
                       cm.sla_days, g.priority, g.auto_resolution_allowed,
                       g.is_sensitive, g.identity_hiding, g.preferred_language,
                       j.jurisdiction_code, g.broad_taluka, g.broad_locality,
                       da.active_published_revision_id::text,
                       dar.content_sha256,
                       dar.revision_number
                FROM app.grievances g
                JOIN app.category_master cm ON cm.category_id = g.category_id
                JOIN app.departments d ON d.id = g.department_id
                LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
                LEFT JOIN app.grievance_private_details pd ON pd.grievance_id = g.id
                LEFT JOIN app.department_agents da
                  ON da.department_id = g.department_id AND da.status = 'active'
                LEFT JOIN app.department_agent_revisions dar
                  ON dar.id = da.active_published_revision_id
                WHERE g.id::text = %s OR g.tracking_ref = %s
                LIMIT 1
                """,
                (str(case_key), str(case_key)),
            ).fetchone()
            if row is None:
                raise V4RuntimeError(
                    "V4_CASE_NOT_FOUND",
                    f"Canonical grievance '{case_key}' was not found for v4 investigation.",
                    retryable=False,
                )
            active_rev_id = str(row[17]) if row[17] is not None else None
            if not active_rev_id:
                raise V4RuntimeError(
                    "V4_EMPLOYEE_NOT_PUBLISHED",
                    (
                        f"Department {row[6]} has no active published AI employee revision "
                        f"for case {row[1]}."
                    ),
                    retryable=False,
                )
            lang_raw = str(row[13] or "en")
            lang = lang_raw if lang_raw in {"en", "hi", "mr"} else "en"
            prio = str(row[9] or "MEDIUM").upper()
            photo_row = conn.execute(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM app.grievance_attachments ga
                    WHERE ga.grievance_id = %s::uuid
                      AND ga.deleted_at IS NULL
                      AND COALESCE(ga.verified_mime_type, ga.declared_mime_type, '') LIKE 'image/%%'
                )
                """,
                (str(row[0]),),
            ).fetchone()
            has_photo = bool(photo_row[0]) if photo_row else False
            intake = InvestigationIntakeInput(
                case_id=str(row[0]),
                tracking_ref=str(row[1]),
                epoch=ctx.thread.epoch,
                idempotency_key=f"v4-a03:{row[0]}:e{ctx.thread.epoch}:r{active_rev_id}",
                title=str(row[2]),
                description=str(row[4] or row[3] or row[2]),
                category_id=str(row[5]),
                department_code=str(row[6]),
                sla_days=max(1, int(row[8] or 5)),
                category_priority=prio,  # type: ignore[arg-type]
                auto_resolution_allowed=bool(row[10]),
                is_urgent=(prio == "CRITICAL"),
                is_sensitive=bool(row[11]),
                identity_hiding=bool(row[12]),
                preferred_language=lang,  # type: ignore[arg-type]
                jurisdiction_code=str(row[14]) if row[14] is not None else None,
                taluka=str(row[15]) if row[15] is not None else None,
                locality=str(row[16]) if row[16] is not None else None,
                has_photo=has_photo,
            )
            out = InvestigationOrchestrator().investigate(intake)
            import json as _json

            asset_or_zone = str(
                out.c2_packet.asset_or_zone or intake.locality or intake.department_code
            )
            inv_row = conn.execute(
                """
                INSERT INTO app.v4_investigation_runs (
                    case_id, grievance_id, epoch, idempotency_key,
                    intake_routing, department_code, jurisdiction_code,
                    asset_or_zone, risk_level, is_urgent, is_sensitive,
                    identity_hiding, civic_impact_candidate, geo_resolution,
                    contradictions, unknowns, delay_risk, c2_packet,
                    sanitized_external_queries
                )
                VALUES (
                    %s, %s::uuid, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s::jsonb, %s::jsonb,
                    %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb,
                    %s::jsonb
                )
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING id
                """,
                (
                    str(row[0]),
                    str(row[0]),
                    ctx.thread.epoch,
                    intake.idempotency_key,
                    out.intake_routing,
                    str(row[6]),
                    intake.jurisdiction_code,
                    asset_or_zone,
                    out.risk_level,
                    bool(intake.is_urgent),
                    bool(intake.is_sensitive),
                    bool(intake.identity_hiding),
                    _json.dumps(out.civic_impact_candidate.model_dump(mode="json")),
                    _json.dumps(out.geo_resolution.model_dump(mode="json")),
                    _json.dumps([c.model_dump(mode="json") for c in out.contradictions]),
                    _json.dumps([u.model_dump(mode="json") for u in out.unknowns]),
                    _json.dumps(out.delay_risk.model_dump(mode="json")),
                    _json.dumps(out.c2_packet.model_dump(mode="json")),
                    _json.dumps(list(out.sanitized_external_queries)),
                ),
            ).fetchone()
            if inv_row is None:
                inv_row = conn.execute(
                    "SELECT id FROM app.v4_investigation_runs WHERE idempotency_key = %s",
                    (intake.idempotency_key,),
                ).fetchone()
            inv_run_id = str(inv_row[0]) if inv_row is not None else None
            if inv_run_id is not None:
                for br in out.fanout_results:
                    conn.execute(
                        """
                        INSERT INTO app.v4_investigation_read_results (
                            investigation_run_id, branch_name, read_status,
                            facts, source_references, conflicts, missing_proof,
                            latency_ms, cost_units
                        )
                        VALUES (
                            %s::uuid, %s, %s,
                            %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb,
                            %s, %s
                        )
                        ON CONFLICT (investigation_run_id, branch_name) DO NOTHING
                        """,
                        (
                            inv_run_id,
                            br.branch,
                            br.status,
                            _json.dumps(br.facts),
                            _json.dumps(list(br.source_references)),
                            _json.dumps([c.model_dump(mode="json") for c in br.conflicts]),
                            _json.dumps(list(br.missing_proof)),
                            float(br.latency_ms),
                            float(br.cost_units),
                        ),
                    )
            # Keep thread department_code aligned with the authoritative post-classification dept.
            conn.execute(
                """
                UPDATE app.v4_workflow_threads
                SET department_code = %s,
                    updated_at = now()
                WHERE id = %s
                """,
                (str(row[6]), str(ctx.thread.thread_id)),
            )
        checkpoint_payload = {
            "investigation_run_id": inv_run_id,
            "c2_packet_id": out.c2_packet.packet_id,
            "intake_routing": out.intake_routing,
            "next_permitted_action": out.next_permitted_action,
            "missing_context_prompt": out.missing_context_prompt,
            "branch_count": len(out.fanout_results),
            "risk_level": out.risk_level,
            "department_code": str(row[6]),
            "pinned_revision_id": active_rev_id,
            "pinned_revision_sha256": str(row[18] or ""),
            "pinned_revision_number": int(row[19] or 1),
        }
        if out.intake_routing == "NEEDS_CLARIFICATION":
            return StepOutcome(
                outcome_kind="WAIT",
                wait_kind="EVENT",
                resume_event_kind="CITIZEN_CLARIFICATION_SUBMITTED",
                next_cursor="a03:NEEDS_CLARIFICATION",
                checkpoint_payload=checkpoint_payload,
            )
        if out.intake_routing == "IMMEDIATE_HUMAN_QUEUE":
            return StepOutcome(
                outcome_kind="WAIT",
                wait_kind="EVENT",
                resume_event_kind="OFFICER_REVIEW_ACTION",
                next_cursor="a03:IMMEDIATE_HUMAN_QUEUE",
                checkpoint_payload=checkpoint_payload,
            )
        return StepOutcome(
            outcome_kind="COMPLETED",
            next_cursor=f"a03:{out.intake_routing}",
            checkpoint_payload=checkpoint_payload,
        )

    register_v4_worker_handler(graph_revision, _pg_handler)
