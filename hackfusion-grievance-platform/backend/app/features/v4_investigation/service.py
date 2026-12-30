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
    from .autonomous_execution import AutonomousExecutionResult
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
        # Preserve canonical stored grievance sla_due_at whenever available (never reset SLA).
        hist_branch = next((b for b in branch_results if b.branch == "historical_outcomes"), None)
        hist_days = hist_branch.facts.get("avg_resolution_days") if hist_branch else None
        hist_samples = int(hist_branch.facts.get("sample_count", 0)) if hist_branch else 0
        sla_due_at = intake.canonical_sla_due_at or (now + timedelta(days=intake.sla_days))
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
                "PRE_BREACH_OFFICER_ATTENTION"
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

        resolved_owner = owner_id if len(owner_id) >= 2 else "UNASSIGNED_REVIEW_QUEUE"
        eligible_contractors: list[dict[str, object]] = []
        rejection_reasons = [c.code for c in contradictions]
        if not eligible_contractors:
            rejection_reasons.append("NO_VERIFIED_CONTRACTORS_IN_DIRECTORY")
        if resolved_owner == "UNASSIGNED_REVIEW_QUEUE":
            rejection_reasons.append("UNVERIFIED_OWNERSHIP")
        # Never claim ELIGIBLE with zero verified contractors or unverified ownership.
        eligibility_outcome = (
            "ELIGIBLE"
            if (
                intake_routing == "INVESTIGATED_READY"
                and len(eligible_contractors) > 0
                and resolved_owner != "UNASSIGNED_REVIEW_QUEUE"
            )
            else "NO_MATCH_MANUAL_TASK"
        )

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
            owner_id=resolved_owner,
            required_tasks=[required_task],
            due_at=sla_due_at,
            proof_requirements=["verified_field_proof_or_authorized_inspection"],
            exclusions=exclusions,
            is_sensitive=restricted,
            identity_hiding=intake.identity_hiding,
            eligible_contractors=eligible_contractors,
            eligibility_outcome=eligibility_outcome,
            rejection_reasons=rejection_reasons,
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
                       dar.revision_number,
                       g.sla_due_at,
                       g.assigned_officer_id::text,
                       g.jurisdiction_id::text,
                       dar.config_snapshot,
                       g.created_at,
                       g.status,
                       g.critical_ack_due_at,
                       g.version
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
                return StepOutcome(
                    outcome_kind="WAIT",
                    wait_kind="EVENT",
                    resume_event_kind="OFFICER_REVIEW_ACTION",
                    next_cursor="a03:IMMEDIATE_HUMAN_QUEUE",
                    checkpoint_payload={
                        **(ctx.thread.checkpoint_payload or {}),
                        "blocker_summary": "V4_EMPLOYEE_NOT_PUBLISHED",
                        "next_permitted_action": "OFFICER_REVIEW_ACTION",
                        "external_dispatch_allowed": False,
                    },
                )
            lang_raw = str(row[13] or "en")
            lang = lang_raw if lang_raw in {"en", "hi", "mr"} else "en"
            prio = str(row[9] or "MEDIUM").upper()
            import json as _json

            from .fanout import HistoricalOutcomeSummary, OwnerRecord
            from .schemas import BranchReadResult

            grievance_uuid = str(row[0])
            dept_uuid = str(row[7])
            jur_uuid = str(row[22]) if row[22] is not None else None
            canonical_sla_due_at = row[20]
            assigned_officer_id = str(row[21]) if row[21] is not None else None
            canonical_created_at = row[24]
            canonical_status = str(row[25] or "SUBMITTED")
            canonical_critical_ack_due_at = row[26]
            canonical_grievance_version = int(row[27] or 1)
            raw_snap = row[23]
            snap_dict = (
                _json.loads(raw_snap)
                if isinstance(raw_snap, str)
                else (raw_snap if isinstance(raw_snap, dict) else {})
            )
            pinned_model = str(snap_dict.get("model_name") or "")
            pinned_limits = (
                snap_dict.get("operational_limits")
                if isinstance(snap_dict.get("operational_limits"), dict)
                else {}
            )

            # Real permission-scoped PostgreSQL read providers (zero PII sent externally).
            # Every branch DB call is serialized with a lock and isolated in its own SAVEPOINT
            # so a single branch error (e.g. InsufficientPrivilege on historical_grievances)
            # can NEVER leave the shared transaction in InFailedSqlTransaction or race on `conn`.
            import threading as _threading
            from typing import Any as _Any

            _conn_lock = _threading.Lock()

            def _run_with_savepoint(sp_name: str, fn: _Any) -> _Any:
                with _conn_lock:
                    conn.execute(f"SAVEPOINT {sp_name}")
                    try:
                        val = fn()
                        conn.execute(f"RELEASE SAVEPOINT {sp_name}")
                        return val
                    except Exception:
                        try:
                            conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                            conn.execute(f"RELEASE SAVEPOINT {sp_name}")
                        except Exception:
                            pass
                        raise

            def _pg_evidence_reader(inp: InvestigationIntakeInput) -> BranchReadResult:
                def _do() -> tuple[list[_Any], list[_Any]]:
                    att_rows = conn.execute(
                        """
                        SELECT id::text, COALESCE(verified_mime_type, declared_mime_type, 'unknown')
                        FROM app.grievance_attachments
                        WHERE grievance_id = %s::uuid AND deleted_at IS NULL
                        ORDER BY created_at
                        LIMIT 20
                        """,
                        (inp.case_id,),
                    ).fetchall()
                    proof_rows = conn.execute(
                        """
                        SELECT evidence_id, upload_state
                        FROM app.v4_proof_evidence
                        WHERE case_id = %s::uuid
                        ORDER BY received_at DESC
                        LIMIT 20
                        """,
                        (inp.case_id,),
                    ).fetchall()
                    return att_rows, proof_rows

                att_rows, proof_rows = _run_with_savepoint("sp_a03_evidence", _do)
                refs = [f"attachment:{r[0]}" for r in att_rows] + [
                    f"proof:{r[0]}" for r in proof_rows
                ]
                has_img = any(str(r[1]).startswith("image/") for r in att_rows)
                missing_list = (
                    [] if (has_img or proof_rows) else ["NO_CITIZEN_PHOTO_ATTACHED_AT_INTAKE"]
                )
                return BranchReadResult(
                    branch="evidence",
                    status="SUCCEEDED",
                    facts={
                        "intake_without_photo_accepted": True,
                        "attachment_count": len(att_rows),
                        "proof_evidence_count": len(proof_rows),
                        "has_photo": has_img,
                        "completion_requires_valid_proof": True,
                    },
                    source_references=refs or [f"grievance:{inp.case_id}"],
                    missing_proof=missing_list,
                    cost_units=0.0,
                )

            hist_durations_hours: list[float] = []
            hist_cited_ids: list[str] = []
            hist_retrieval_mode: list[str] = ["db_historical_calendar_days"]
            hist_pgvec_used: list[bool] = [False]

            def _pg_history_reader(inp: InvestigationIntakeInput) -> HistoricalOutcomeSummary:
                """Read actual elapsed calendar-day durations and semantic precedents.

                Keeps synthetic historical corpus strictly separate from active `app.grievances`,
                excludes sensitive/identity-hiding and unresolved rows, computes duration strictly
                from `resolution_date - submission_date` (NEVER `sla_days`), and ranks cited
                resolved precedents using `app.historical_embeddings` (`pgvector`) when populated.
                """
                from app.features.versioned_policy.evaluator import (
                    get_authoritative_protected_category_ids as _get_v4_protected_ids,
                )

                _hist_protected = sorted(_get_v4_protected_ids("V4"))
                hist_rows = _run_with_savepoint(
                    "sp_a03_history",
                    lambda: conn.execute(
                        """
                        SELECT
                            h.grievance_id,
                            (h.resolution_date - h.submission_date)::float8 AS actual_calendar_days
                        FROM app.historical_grievances h
                        WHERE h.source_department_id = %s
                          AND h.category_id = %s
                          AND h.status IN ('Resolved', 'Closed')
                          AND h.resolution_date IS NOT NULL
                          AND h.resolution_date >= h.submission_date
                          AND COALESCE(h.sensitive, false) = false
                          AND COALESCE(h.identity_hiding, false) = false
                          AND NOT EXISTS (
                              SELECT 1
                              FROM app.category_master cm
                              WHERE cm.category_id = h.category_id
                                AND (COALESCE(cm.sensitive, false) = true OR COALESCE(cm.identity_hiding, false) = true)
                          )
                          AND NOT (UPPER(COALESCE(h.category_id, '')) = ANY(%s))
                        ORDER BY h.resolution_date DESC, h.grievance_id ASC
                        LIMIT 50
                        """,
                        (inp.department_code, inp.category_id, _hist_protected),
                    ).fetchall(),
                )
                durations = [float(r[1]) for r in hist_rows if r[1] is not None]
                hist_durations_hours.clear()
                hist_durations_hours.extend(d * 24.0 for d in durations)
                fallback_cited = [str(r[0]) for r in hist_rows[:5] if r[0]]
                semantic_cited: list[str] = []
                if not (inp.is_sensitive or inp.identity_hiding):
                    try:
                        from app.core.config import get_settings as _get_hist_settings
                        from app.features.department_ai.embedding_client import (
                            HttpxEmbeddingTransport,
                        )
                        from app.features.department_ai.historical_case_retrieval import (
                            load_pgvector_historical_embeddings,
                            retrieve_historical_with_abstention,
                        )

                        _hs = _get_hist_settings()
                        pg_entries = _run_with_savepoint(
                            "sp_a03_hist_pgvec",
                            lambda: load_pgvector_historical_embeddings(
                                conn,
                                model_name=_hs.embedding_model,
                                model_version=_hs.embedding_version,
                                department_code=inp.department_code,
                                include_open_for_classification=False,
                            ),
                        )
                        if pg_entries:
                            emb_transport = HttpxEmbeddingTransport(_hs)
                            if emb_transport.is_configured():
                                sem_res = retrieve_historical_with_abstention(
                                    query=f"{inp.title} {inp.description[:300]}",
                                    department_id=inp.department_code,
                                    index_entries=pg_entries,
                                    transport=emb_transport,
                                    top_k=5,
                                    allow_cross_department_for_triage=False,
                                    include_open_for_classification=False,
                                )
                                if not sem_res.abstained and sem_res.references:
                                    semantic_cited = [r.grievance_id for r in sem_res.references]
                                    hist_retrieval_mode[0] = sem_res.retrieval_mode
                                    hist_pgvec_used[0] = sem_res.retrieval_mode in {
                                        "semantic_vector",
                                        "hybrid_semantic_lexical",
                                    }
                    except Exception:
                        semantic_cited = []
                hist_cited_ids.clear()
                hist_cited_ids.extend(semantic_cited if semantic_cited else fallback_cited)
                cnt = len(durations)
                avg_d = (sum(durations) / cnt) if cnt else None
                refs_suffix = f":refs={','.join(hist_cited_ids)}" if hist_cited_ids else ":no_match"
                return HistoricalOutcomeSummary(
                    sample_count=cnt,
                    avg_resolution_days=round(avg_d, 2) if avg_d is not None else None,
                    source_ref=(
                        f"app.historical_grievances:calendar_days:"
                        f"{inp.department_code}:{inp.category_id}{refs_suffix}"
                    ),
                )

            def _pg_sop_reader(
                _q: str | None, inp: InvestigationIntakeInput
            ) -> list[dict[str, object]]:
                rows = _run_with_savepoint(
                    "sp_a03_sops",
                    lambda: conn.execute(
                        """
                        SELECT id::text, source_key, title, source_type, version
                        FROM app.department_knowledge_sources
                        WHERE department_id = %s::uuid
                          AND is_active = true
                          AND deleted_at IS NULL
                          AND revoked_at IS NULL
                        ORDER BY updated_at DESC
                        LIMIT 5
                        """,
                        (dept_uuid,),
                    ).fetchall(),
                )
                return [
                    {
                        "sop_id": str(r[1] or r[0]),
                        "title": str(r[2]),
                        "source_type": str(r[3]),
                        "version": int(r[4] or 1),
                    }
                    for r in rows
                ]

            related_candidate_rows: list[dict[str, object]] = []

            def _pg_related_reader(inp: InvestigationIntakeInput) -> list[dict[str, object]]:
                rel_rows = _run_with_savepoint(
                    "sp_a03_related",
                    lambda: conn.execute(
                        """
                        SELECT g.id::text, g.tracking_ref, g.title, COALESCE(g.public_summary, ''),
                               g.status, COALESCE(g.broad_locality, ''), g.created_at, g.sla_due_at
                        FROM app.grievances g
                        WHERE g.department_id = %s::uuid
                          AND g.category_id = %s
                          AND g.id <> %s::uuid
                          AND (%s::uuid IS NULL OR g.jurisdiction_id = %s::uuid)
                          AND g.status NOT IN ('CLOSED', 'REJECTED', 'WITHDRAWN')
                        ORDER BY g.created_at DESC
                        LIMIT 5
                        """,
                        (dept_uuid, inp.category_id, inp.case_id, jur_uuid, jur_uuid),
                    ).fetchall(),
                )
                related_candidate_rows.clear()
                items: list[dict[str, object]] = []
                for r in rel_rows:
                    entry = {
                        "case_id": str(r[0]),
                        "tracking_ref": str(r[1]),
                        "title": str(r[2] or ""),
                        "description": str(r[3] or ""),
                        "status": str(r[4]),
                        "broad_locality": "" if (inp.is_sensitive or inp.identity_hiding) else str(r[5]),
                        "created_at": r[6],
                        "sla_due_at": r[7],
                    }
                    related_candidate_rows.append(entry)
                    items.append(
                        {
                            "incident_id": str(r[1]),
                            "status": str(r[4]),
                            "broad_locality": entry["broad_locality"],
                        }
                    )
                return items

            def _pg_ownership_reader(inp: InvestigationIntakeInput) -> list[OwnerRecord]:
                if assigned_officer_id:
                    return [
                        OwnerRecord(
                            owner_id=assigned_officer_id,
                            department_code=inp.department_code,
                            jurisdiction_code=inp.jurisdiction_code or "UNRESOLVED",
                            source_ref=f"app.grievances.assigned_officer_id:{inp.tracking_ref}",
                        )
                    ]
                # Unassigned case: keep owners empty so A03/A05 explicitly request assignment
                # rather than silently auto-assigning one officer from a multi-officer pool.
                return []

            eligible_officer_rows = conn.execute(
                """
                SELECT sa.user_id::text, sa.role
                FROM app.staff_assignments sa
                WHERE sa.department_id = %s::uuid
                  AND sa.is_active = true
                  AND (sa.expires_at IS NULL OR sa.expires_at > now())
                  AND (
                      %s::uuid IS NULL
                      OR sa.jurisdiction_id IS NULL
                      OR sa.jurisdiction_id = %s::uuid
                  )
                ORDER BY sa.role, sa.user_id
                LIMIT 10
                """,
                (dept_uuid, jur_uuid, jur_uuid),
            ).fetchall()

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
                (grievance_uuid,),
            ).fetchone()
            has_photo = bool(photo_row[0]) if photo_row else False
            intake = InvestigationIntakeInput(
                case_id=grievance_uuid,
                tracking_ref=str(row[1]),
                epoch=ctx.thread.epoch,
                idempotency_key=f"v4-a03:{grievance_uuid}:e{ctx.thread.epoch}:r{active_rev_id}",
                title=str(row[2]),
                description=str(row[4] or row[3] or row[2]),
                category_id=str(row[5]),
                department_code=str(row[6]),
                sla_days=max(1, int(row[8] or 5)),
                canonical_sla_due_at=canonical_sla_due_at,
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
            # Recall scoped, trusted departmental memory BEFORE running investigation so
            # approved memory genuinely informs routing and context (never overriding policy).
            from uuid import UUID

            from app.core.config import get_settings
            from app.features.department_ai.scoped_memory_service import (
                ScopedDepartmentMemoryService,
                ScopedMemoryQuery,
            )

            mem_svc = ScopedDepartmentMemoryService(get_settings())
            mem_recall = mem_svc.recall_memories(
                ScopedMemoryQuery(
                    department_id=UUID(dept_uuid),
                    department_code=str(row[6]),
                    grievance_id=UUID(grievance_uuid),
                    pinned_epoch=ctx.thread.epoch,
                    query_text=f"{intake.title} {intake.locality or ''} {intake.category_id}",
                    actor_kind="system_worker",
                    include_sensitive=False,
                    max_items=6,
                )
            )

            def _pg_sop_reader_with_memory(
                q: str | None, inp: InvestigationIntakeInput
            ) -> list[dict[str, object]]:
                base_sops = _pg_sop_reader(q, inp)
                mem_entries: list[dict[str, object]] = [
                    {
                        "sop_id": f"memory:{m['id']}",
                        "title": f"Approved Dept Memory ({m['memory_type']})",
                        "summary": m["content"],
                        "source_ref": m["source_ref"],
                        "trust_tier": m["trust_tier"],
                    }
                    for m in mem_recall.items
                ]
                return [*base_sops, *mem_entries]

            providers = InvestigationReadProviders(
                evidence_reader=_pg_evidence_reader,
                history_reader=_pg_history_reader,
                sop_reader=_pg_sop_reader_with_memory,
                advisory_reader=None,
                related_incident_reader=_pg_related_reader,
                ownership_reader=_pg_ownership_reader,
            )
            out = InvestigationOrchestrator(providers=providers).investigate(intake)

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
        # Persist an AI-proposed candidate memory (pending_review ONLY — never auto-promoted
        # to verified_fact or approved_instruction without authorized human review).
        mem_proposal_status: str | None = None
        mem_proposal_id: str | None = None
        if inv_run_id is not None and not intake.is_sensitive:
            summary_fact = (
                f"V4 investigation {out.intake_routing} for {intake.tracking_ref} "
                f"(risk={out.risk_level}, eligibility={out.c2_packet.eligibility_outcome}, "
                f"zone={asset_or_zone}, branches={len(out.fanout_results)})."
            )
            prop_res = mem_svc.propose_memory(
                department_id=UUID(dept_uuid),
                department_code=str(row[6]),
                content=summary_fact,
                memory_type="pending_followup",
                source_ref=f"v4_investigation:{inv_run_id}",
                proposal_source="ai_proposal",
                grievance_id=UUID(grievance_uuid),
                pinned_epoch=ctx.thread.epoch,
                employee_revision_id=UUID(active_rev_id),
                run_id=UUID(inv_run_id),
                is_sensitive=bool(intake.is_sensitive),
                actor_kind="ai_employee",
            )
            mem_proposal_status = prop_res.status
            mem_proposal_id = prop_res.memory_id

        from app.features.sla.risk import compute_duration_stats, predict_sla_deadline_risk
        from app.features.sla_escalation.service import classify_escalation
        from app.features.specialists.runtime_bridge import (
            build_specialist_handoff_receipt,
            observe_specialist_step,
            persist_specialist_audit_event,
        )
        from app.features.v4_incidents.matching import evaluate_candidate_match
        from app.features.v4_incidents.schemas import IncidentReportCandidate

        dept_code_str = str(row[6])
        case_id_str = str(ctx.job.case_id)
        ep_num = int(ctx.thread.epoch)
        now_utc = datetime.now(UTC)
        mem_branch = next((b for b in out.fanout_results if b.branch == "historical_outcomes"), None)
        rel_branch = next((b for b in out.fanout_results if b.branch == "related_incidents"), None)

        # 1. Real deterministic SLA deadline risk using canonical row fields
        #    (created_at, status, critical_ack_due_at, sla_due_at) — NEVER submitted_at=now
        #    and NEVER conflating civic severity (out.risk_level) with SLA risk.
        hist_stats = compute_duration_stats(
            hist_durations_hours,
            source_label=f"app.historical_grievances:calendar_days:{dept_code_str}:{intake.category_id}",
        )
        sla_pred = predict_sla_deadline_risk(
            submitted_at=canonical_created_at if isinstance(canonical_created_at, datetime) else now_utc,
            sla_due_at=canonical_sla_due_at,
            reference_now=now_utc,
            canonical_status=canonical_status,
            historical_stats=hist_stats,
        )
        esc_decision = classify_escalation(
            now=now_utc,
            canonical_status=canonical_status,
            priority=out.risk_level,
            sla_due_at=canonical_sla_due_at,
            critical_ack_due_at=canonical_critical_ack_due_at,
            risk_prediction=sla_pred,
        )
        esc_tier = esc_decision[0] if esc_decision else None
        esc_trigger = esc_decision[1] if esc_decision else None
        sla_dedup_key = (
            f"sla-alert:{case_id_str}:e{ep_num}:{esc_tier or sla_pred.risk_level}"
            if (esc_decision is not None or sla_pred.risk_level in {"APPROACHING", "AT_RISK", "OVERDUE"})
            else None
        )
        # Idempotently persist qualifying pre-deadline / overdue alerts into app.sla_escalations
        # (reusing existing table and UNIQUE idempotency_key; zero duplicate jobs).
        esc_persist_status = "not_triggered"
        esc_row_id: str | None = None
        if esc_decision is not None and sla_dedup_key is not None:
            try:
                conn.execute("SAVEPOINT sp_a03_sla_esc")
                ins_row = conn.execute(
                    """
                    INSERT INTO app.sla_escalations (
                        grievance_id, escalation_tier, trigger_kind, idempotency_key
                    )
                    VALUES (%s::uuid, %s, %s, %s)
                    ON CONFLICT (idempotency_key) DO NOTHING
                    RETURNING id::text
                    """,
                    (grievance_uuid, esc_tier, esc_trigger, sla_dedup_key),
                ).fetchone()
                conn.execute("RELEASE SAVEPOINT sp_a03_sla_esc")
                if ins_row is not None and ins_row[0]:
                    esc_persist_status = "persisted"
                    esc_row_id = str(ins_row[0])
                else:
                    esc_persist_status = "deduplicated"
            except Exception as _esc_exc:
                try:
                    conn.execute("ROLLBACK TO SAVEPOINT sp_a03_sla_esc")
                    conn.execute("RELEASE SAVEPOINT sp_a03_sla_esc")
                except Exception:
                    pass
                esc_persist_status = f"unavailable:{type(_esc_exc).__name__}"

        sla_risk_assessment = {
            "risk_level": sla_pred.risk_level,
            "basis": sla_pred.basis,
            "canonical_status": canonical_status,
            "sample_size": sla_pred.sample_size,
            "duration_basis": "calendar_days",
            "median_resolution_hours": sla_pred.median_resolution_hours,
            "p75_resolution_hours": sla_pred.p75_resolution_hours,
            "p90_resolution_hours": sla_pred.p90_resolution_hours,
            "case_age_hours": sla_pred.case_age_hours,
            "remaining_hours": sla_pred.remaining_hours,
            "sla_window_hours": sla_pred.sla_window_hours,
            "is_ml_model": False,
            "uses_llm": False,
            "escalation_tier": esc_tier,
            "trigger_kind": esc_trigger,
            "dedup_key": sla_dedup_key,
            "escalation_persist_status": esc_persist_status,
            "escalation_row_id": esc_row_id,
            "explanation": sla_pred.explanation,
        }

        # 2. Real structural/geo/time incident matching over loaded live sibling candidates.
        masked_geo = bool(intake.is_sensitive or intake.identity_hiding)
        matched_refs: list[str] = []
        uncertain_refs: list[str] = []
        src_cand = IncidentReportCandidate(
            case_id=grievance_uuid,
            tracking_ref=intake.tracking_ref,
            department_code=dept_code_str,
            category_id=intake.category_id,
            title=intake.title,
            description=intake.description,
            locality=None if masked_geo else intake.locality,
            asset_id=intake.asset_id,
            occurred_at=now_utc,
            case_due_at=canonical_sla_due_at or (now_utc + timedelta(days=intake.sla_days)),
        )
        for raw_sib in related_candidate_rows:
            sib_ts = raw_sib.get("created_at")
            sib_occurred = sib_ts if isinstance(sib_ts, datetime) else now_utc
            sib_due = raw_sib.get("sla_due_at")
            sib_cand = IncidentReportCandidate(
                case_id=str(raw_sib["case_id"]),
                tracking_ref=str(raw_sib["tracking_ref"]),
                department_code=dept_code_str,
                category_id=intake.category_id,
                title=str(raw_sib.get("title") or ""),
                description=str(raw_sib.get("description") or ""),
                locality=None if masked_geo else (str(raw_sib.get("broad_locality") or "") or None),
                occurred_at=sib_occurred,
                case_due_at=sib_due if isinstance(sib_due, datetime) else (sib_occurred + timedelta(days=intake.sla_days)),
            )
            expl = evaluate_candidate_match(src_cand, sib_cand)
            if expl.classification in {"LIKELY_DUPLICATE", "SHARED_INCIDENT"}:
                matched_refs.append(str(raw_sib["tracking_ref"]))
            elif expl.requires_review:
                uncertain_refs.append(str(raw_sib["tracking_ref"]))

        # 3. Emit honest specialist receipts (actual tools invoked, confidence=None for deterministic),
        #    observe real tracing spans (never claiming delivery when disabled), and persist AI_SYSTEM audit events.
        mem_tools: list[str] = []
        if mem_branch is not None:
            mem_tools.append("app.historical_grievances.calendar_days_query")
        if hist_pgvec_used[0]:
            mem_tools.append("pgvector.historical_embeddings_search")
        if mem_recall.status != "outage":
            mem_tools.append("scoped_memory.recall_memories")
        mem_status = (
            "FAILED"
            if (mem_branch and mem_branch.status in {"UNAVAILABLE", "TIMED_OUT"})
            else ("DEGRADED" if mem_recall.status == "outage" else "COMPLETED")
        )
        effective_mem_mode = hist_retrieval_mode[0]
        with observe_specialist_step(
            "case_memory_agent",
            case_id=case_id_str,
            department_id=dept_code_str,
            settings=get_settings(),
            extra_metadata={
                "retrieval_mode": effective_mem_mode,
                "pgvector_used": hist_pgvec_used[0],
                "sample_size": len(hist_durations_hours),
            },
        ) as mem_obs:
            mem_trace_ok = bool(mem_obs is not None and getattr(mem_obs, "trace_id", None))
            mem_receipt = build_specialist_handoff_receipt(
                specialist_id="case_memory_agent",
                case_id=case_id_str,
                department_id=dept_code_str,
                epoch=ep_num,
                version=int(row[19] or 1),
                specialist_revision="v4-a03-v2",
                idempotency_key=f"v4-a03:{grievance_uuid}:e{ep_num}:case_memory_agent",
                status=mem_status,
                model="pgvector+db-history+scoped-memory-v1" if hist_pgvec_used[0] else "db-history+scoped-memory-v1",
                confidence=None,
                summary=(
                    f"History samples={len(hist_durations_hours)} (calendar_days), "
                    f"cited={len(hist_cited_ids)} ({effective_mem_mode}), "
                    f"memory_recalled={len(mem_recall.items)}, "
                    f"memory_status={mem_recall.status}."
                ),
                policy_gate="MEMORY_ADVISORY_ONLY",
                tools_invoked=mem_tools,
                source_ids=list(hist_cited_ids[:5]) + [f"memory:{m['id']}" for m in mem_recall.items[:4]],
                retrieval_mode=effective_mem_mode,
                trace_delivered=mem_trace_ok,
            )

        inc_status = (
            "FAILED"
            if (rel_branch and rel_branch.status in {"UNAVAILABLE", "TIMED_OUT"})
            else ("HELD_FOR_REVIEW" if (masked_geo or uncertain_refs) else "COMPLETED")
        )
        with observe_specialist_step(
            "incident_intelligence_agent",
            case_id=case_id_str,
            department_id=dept_code_str,
            settings=get_settings(),
            extra_metadata={"matched_count": len(matched_refs), "uncertain_count": len(uncertain_refs), "masked": masked_geo},
        ) as inc_obs:
            inc_trace_ok = bool(inc_obs is not None and getattr(inc_obs, "trace_id", None))
            inc_receipt = build_specialist_handoff_receipt(
                specialist_id="incident_intelligence_agent",
                case_id=case_id_str,
                department_id=dept_code_str,
                epoch=ep_num,
                version=int(row[19] or 1),
                specialist_revision="v4-a03-v2",
                idempotency_key=f"v4-a03:{grievance_uuid}:e{ep_num}:incident_intelligence_agent",
                status=inc_status,
                model="v4-incidents-structural-matcher-v1",
                confidence=None,
                summary=(
                    f"Evaluated {len(related_candidate_rows)} live sibling(s): "
                    f"matched={len(matched_refs)}, uncertain={len(uncertain_refs)}, "
                    f"masked={masked_geo}."
                ),
                policy_gate="INCIDENT_ZERO_SILENT_MERGE",
                tools_invoked=["v4_incidents.evaluate_candidate_match"] if related_candidate_rows else [],
                source_ids=matched_refs[:6] + uncertain_refs[:6],
                trace_delivered=inc_trace_ok,
            )

        with observe_specialist_step(
            "predictive_intelligence_agent",
            case_id=case_id_str,
            department_id=dept_code_str,
            settings=get_settings(),
            extra_metadata={"sla_risk_level": sla_pred.risk_level, "sample_size": sla_pred.sample_size, "uses_llm": False},
        ) as pred_obs:
            pred_trace_ok = bool(pred_obs is not None and getattr(pred_obs, "trace_id", None))
            pred_receipt = build_specialist_handoff_receipt(
                specialist_id="predictive_intelligence_agent",
                case_id=case_id_str,
                department_id=dept_code_str,
                epoch=ep_num,
                version=int(row[19] or 1),
                specialist_revision="v4-a03-v2",
                idempotency_key=f"v4-a03:{grievance_uuid}:e{ep_num}:predictive_intelligence_agent",
                status="COMPLETED",
                model="deterministic-sla-risk-v1",
                confidence=None,
                summary=(
                    f"SLA risk={sla_pred.risk_level} (basis={sla_pred.basis}, "
                    f"n={sla_pred.sample_size}, civic_severity={out.risk_level}, "
                    f"escalation={esc_tier or 'none'})."
                ),
                policy_gate=f"SLA_RISK_{sla_pred.risk_level}",
                tools_invoked=["sla.compute_duration_stats", "sla.predict_sla_deadline_risk", "sla_escalation.classify_escalation"],
                source_ids=[sla_dedup_key] if sla_dedup_key else [],
                alert_dedup_key=sla_dedup_key,
                trace_delivered=pred_trace_ok,
            )

        a03_receipts = [mem_receipt, inc_receipt, pred_receipt]
        for _rcpt in a03_receipts:
            _rcpt["version"] = canonical_grievance_version
            _aud_res = persist_specialist_audit_event(
                conn,
                grievance_uuid=UUID(grievance_uuid),
                receipt=_rcpt,
                target_table="app.v4_investigation_runs",
                target_id=inv_run_id,
                fallback_settings=get_settings(),
            )
            _rcpt["audit_persist_status"] = _aud_res.status
            _rcpt["audit_event_id"] = str(_aud_res.event_id) if _aud_res.event_id else None
            if _aud_res.error_code:
                _rcpt["audit_error_code"] = _aud_res.error_code

        checkpoint_payload = {
            "investigation_run_id": inv_run_id,
            "c2_packet_id": out.c2_packet.packet_id,
            "intake_routing": out.intake_routing,
            "eligibility_outcome": out.c2_packet.eligibility_outcome,
            "next_permitted_action": out.next_permitted_action,
            "missing_context_prompt": out.missing_context_prompt,
            "branch_count": len(out.fanout_results),
            "memory_recall_status": mem_recall.status,
            "memory_recalled_count": len(mem_recall.items),
            "memory_conflicts_count": len(mem_recall.conflicts),
            "memory_source_refs": [f"memory:{m['id']}" for m in mem_recall.items[:6]],
            "memory_receipt_id": mem_recall.receipt_id,
            "memory_error_code": mem_recall.error_code,
            "memory_proposal_status": mem_proposal_status,
            "memory_proposal_id": mem_proposal_id,
            "unavailable_branches": [
                b.branch for b in out.fanout_results if b.status in {"UNAVAILABLE", "TIMED_OUT"}
            ],
            "eligible_officer_pool_count": len(eligible_officer_rows),
            "risk_level": out.risk_level,
            "sla_risk_assessment": sla_risk_assessment,
            "sla_alert_dedup_key": sla_dedup_key,
            "incident_matched_refs": matched_refs,
            "incident_uncertain_refs": uncertain_refs,
            "specialist_receipts": a03_receipts,
            "department_code": dept_code_str,
            "official_sla_due_at": (
                canonical_sla_due_at.isoformat() if canonical_sla_due_at is not None else None
            ),
            "pinned_revision_id": active_rev_id,
            "pinned_revision_sha256": str(row[18] or ""),
            "pinned_revision_number": int(row[19] or 1),
            "pinned_model_name": pinned_model or None,
            "pinned_max_tool_calls": pinned_limits.get("max_tool_calls"),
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
        # INVESTIGATED_READY never marks the workflow thread COMPLETED — it durably advances
        # into A04 shared incidents, A05 eligibility verification, and A06 task planning.
        checkpoint_payload["advance_to_graph_revision"] = "v4-a04-a05-plan-v1"
        checkpoint_payload["next_permitted_action"] = "EVALUATE_INCIDENT_AND_ELIGIBILITY"
        return StepOutcome(
            outcome_kind="COMPLETED",
            next_cursor="a03:INVESTIGATED_READY",
            checkpoint_payload=checkpoint_payload,
        )

    register_v4_worker_handler(graph_revision, _pg_handler)


def register_default_v4_a04_a05_plan_handler(
    settings: object,
    *,
    graph_revision: str = "v4-a04-a05-plan-v1",
) -> None:
    """Register durable A04 incident link + A05 contractor eligibility + A06 work-order planner.

    Always preserves canonical `grievances.sla_due_at`, never fabricates eligible contractors,
    never dispatches external messages, and parks the thread at an explicit durable WAIT
    (`a06:AWAITING_OFFICER_APPROVAL`) releasing the worker lease cleanly.
    """
    import hashlib
    import json as _json
    from uuid import UUID as _UUID

    from app.core.database import open_backend_service_transaction
    from app.features.v4_runtime import (
        StepOutcome,
        V4RuntimeError,
        get_v4_worker_handler,
        register_v4_worker_handler,
    )

    if get_v4_worker_handler(graph_revision) is not None:
        return

    def _plan_handler(ctx: DurableExecutionContext) -> StepOutcome:
        case_key = ctx.thread.grievance_id or ctx.thread.case_id
        with open_backend_service_transaction(settings) as conn:  # type: ignore[arg-type]
            g_row = conn.execute(
                """
                SELECT g.id::text, g.tracking_ref, g.title, g.category_id,
                       d.source_department_id, g.department_id::text,
                       j.jurisdiction_code, g.broad_locality,
                       g.sla_due_at, g.assigned_officer_id::text,
                       g.is_sensitive, g.identity_hiding, g.jurisdiction_id::text,
                       g.version
                FROM app.grievances g
                JOIN app.departments d ON d.id = g.department_id
                LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
                WHERE g.id::text = %s OR g.tracking_ref = %s
                LIMIT 1
                """,
                (str(case_key), str(case_key)),
            ).fetchone()
            if g_row is None:
                raise V4RuntimeError(
                    "V4_CASE_NOT_FOUND",
                    f"Canonical grievance '{case_key}' not found for A04/A05 planning.",
                    retryable=False,
                )
            gid, tracking_ref, title, cat_id, dept_code, dept_uuid = (
                str(g_row[0]),
                str(g_row[1]),
                str(g_row[2]),
                str(g_row[3]),
                str(g_row[4]),
                str(g_row[5]),
            )
            jur_code = str(g_row[6]) if g_row[6] is not None else "UNRESOLVED_JURISDICTION"
            locality = str(g_row[7] or jur_code)
            sla_due_at = g_row[8]
            assigned_officer_id = str(g_row[9]) if g_row[9] is not None else None
            is_sensitive = bool(g_row[10])
            identity_hiding = bool(g_row[11])
            jur_uuid = str(g_row[12]) if g_row[12] is not None else None
            case_version = int(g_row[13]) if (len(g_row) > 13 and g_row[13] is not None) else 1

            inv_row = conn.execute(
                """
                SELECT id::text, asset_or_zone, c2_packet, risk_level
                FROM app.v4_investigation_runs
                WHERE grievance_id = %s::uuid
                ORDER BY epoch DESC, created_at DESC
                LIMIT 1
                """,
                (gid,),
            ).fetchone()
            if inv_row is None:
                raise V4RuntimeError(
                    "V4_INVESTIGATION_REQUIRED",
                    f"Case {tracking_ref} has no persisted A03 investigation run.",
                    retryable=False,
                )
            inv_run_id = str(inv_row[0])
            asset_or_zone = str(inv_row[1] or locality)
            c2_raw = inv_row[2]
            c2_pkt = (
                _json.loads(c2_raw)
                if isinstance(c2_raw, str)
                else (c2_raw if isinstance(c2_raw, dict) else {})
            )

            # A04: Link case into canonical shared incident (1 lead owner / structural key).
            inc_key = f"inc:{dept_code}:{cat_id}:{jur_code}"
            lead_owner = assigned_officer_id or "UNASSIGNED_REVIEW_QUEUE"
            inc_row = conn.execute(
                """
                INSERT INTO app.v4_incidents (
                    incident_key, lead_department_code, lead_owner_id,
                    authority_ref, asset_id, category_id, jurisdiction_code,
                    projection_state, review_required, merge_rationale,
                    is_sensitive_cohort
                )
                VALUES (%s, %s, %s, 'CATEGORY_MASTER_V1', %s, %s, %s, 'INVESTIGATION', %s, %s, %s)
                ON CONFLICT (incident_key) DO UPDATE
                SET updated_at = now()
                RETURNING id::text, scope_revision
                """,
                (
                    inc_key,
                    dept_code,
                    lead_owner,
                    asset_or_zone,
                    cat_id,
                    jur_code,
                    assigned_officer_id is None,
                    f"Canonical {dept_code}/{cat_id} scope in {jur_code}",
                    is_sensitive,
                ),
            ).fetchone()
            incident_uuid, scope_rev = str(inc_row[0]), int(inc_row[1])
            audience_scope = (
                "restricted_staff" if (is_sensitive or identity_hiding) else "department_staff"
            )
            conn.execute(
                """
                INSERT INTO app.v4_incident_case_links (
                    incident_id, scope_revision, case_id, grievance_id,
                    tracking_ref, department_code, audience_scope,
                    proof_access_scope, case_due_at, link_status,
                    link_reason, match_signals, is_sensitive, identity_hiding
                )
                VALUES (
                    %s::uuid, %s, %s, %s::uuid,
                    %s, %s, %s,
                    %s, %s, 'LINKED',
                    'structural_department_category_jurisdiction', %s::jsonb, %s, %s
                )
                ON CONFLICT DO NOTHING
                """,
                (
                    incident_uuid,
                    scope_rev,
                    gid,
                    gid,
                    tracking_ref,
                    dept_code,
                    audience_scope,
                    audience_scope,
                    sla_due_at,
                    _json.dumps(["department_code", "category_id", "jurisdiction_code"]),
                    is_sensitive,
                    identity_hiding,
                ),
            )

            # A05: Verify active unexpired contractor providers + contracts (never invent matches).
            from app.features.work_orders.service import (
                eligible_coordination_contacts_in_tx,
                verified_contract_providers_in_tx,
            )

            c_rows = verified_contract_providers_in_tx(conn, department_code=dept_code)
            coordination_contacts = eligible_coordination_contacts_in_tx(
                conn, department_id=dept_uuid, jurisdiction_id=jur_uuid, category_id=cat_id
            )
            exclusions: list[str] = []
            eligible_ids = [str(r[0]) for r in c_rows]
            if not eligible_ids:
                exclusions.append(
                    "NO_VERIFIED_CONTRACT_AUTHORITY"
                    if coordination_contacts
                    else "NO_VERIFIED_CONTRACTORS_IN_DIRECTORY"
                )
            if assigned_officer_id is None:
                exclusions.append("UNASSIGNED_OFFICER")
            att_cnt = conn.execute(
                """
                SELECT count(*) FROM app.grievance_attachments
                WHERE grievance_id = %s::uuid AND deleted_at IS NULL
                """,
                (gid,),
            ).fetchone()[0]
            if int(att_cnt or 0) == 0:
                exclusions.append("NO_CITIZEN_PHOTO_AT_INTAKE")

            # Hosted app.user_profiles has no is_active column; enforce canonical
            # app.staff_assignments eligibility (active, unexpired, available, role).
            # Never broaden eligibility to single-taluka officers if case jurisdiction is NULL!
            officer_pool_rows = conn.execute(
                """
                SELECT
                    sa.user_id::text,
                    sa.role,
                    sa.is_active,
                    (sa.expires_at IS NOT NULL AND sa.expires_at <= now()) AS is_expired,
                    COALESCE(sa.availability_status, 'AVAILABLE') AS availability_status,
                    (
                        SELECT count(*)::int
                        FROM app.grievances og
                        WHERE og.assigned_officer_id = sa.user_id
                          AND og.department_id = %s::uuid
                          AND og.status NOT IN ('RESOLVED', 'CLOSED', 'REJECTED', 'WITHDRAWN')
                    ) AS open_workload
                FROM app.staff_assignments sa
                WHERE sa.department_id = %s::uuid
                  AND sa.is_active = true
                  AND sa.role IN ('officer', 'admin')
                  AND (sa.expires_at IS NULL OR sa.expires_at > now())
                  AND COALESCE(sa.availability_status, 'AVAILABLE') = 'AVAILABLE'
                  AND (
                      (%s::uuid IS NULL AND sa.jurisdiction_id IS NULL)
                      OR (%s::uuid IS NOT NULL AND (sa.jurisdiction_id = %s::uuid OR sa.jurisdiction_id IS NULL))
                  )
                ORDER BY open_workload ASC, sa.user_id ASC
                LIMIT 25
                """,
                (dept_uuid, dept_uuid, jur_uuid, jur_uuid, jur_uuid),
            ).fetchall()
            officer_pool = [(r[0],) for r in officer_pool_rows]

            # Reuse A09 deterministic workload/eligibility policy for officer selection!
            from app.features.reassignment.v4_policy import (
                RosterOfficerCandidate,
                select_reassignment_target,
            )

            area_key = str(jur_uuid or dept_uuid)
            roster_candidates = [
                RosterOfficerCandidate(
                    officer_id=str(r[0]),
                    department_id=str(dept_uuid),
                    area_id=area_key,
                    role=str(r[1] or "officer"),
                    is_active=bool(r[2]) and str(r[4]).upper() == "AVAILABLE",
                    expired=bool(r[3]),
                    conflicted=False,
                    open_workload=max(0, int(r[5] or 0)),
                )
                for r in officer_pool_rows
            ]
            officer_selection = select_reassignment_target(
                prior_owner_id=assigned_officer_id or None,
                department_id=str(dept_uuid),
                area_id=area_key,
                roster=roster_candidates,
            )
            officer_assignment_decision: dict[str, object] = {
                "outcome": (
                    "ALREADY_ASSIGNED"
                    if assigned_officer_id
                    else (
                        "PROPOSAL_PENDING_PERSIST"
                        if officer_selection.selected_owner_id
                        else "NO_ELIGIBLE_OFFICER_AVAILABLE"
                    )
                ),
                "selected_officer_id": assigned_officer_id or officer_selection.selected_owner_id,
                "policy_outcome_code": officer_selection.outcome_code,
                "rationale": officer_selection.rationale,
                "eligible_count": sum(1 for c in roster_candidates if c.is_active and not c.expired),
                "expected_case_version": case_version,
                "proposal_approval_id": None,
                "proposal_error": None,
            }
            # Queue ONE version-fenced PROPOSE_ASSIGNMENT approval when unassigned & eligible.
            # Savepoint wraps ALL potentially failing ops; NEVER report queued if persist fails!
            if not assigned_officer_id and officer_selection.selected_owner_id and dept_uuid:
                savepoint_open = False
                try:
                    conn.execute("SAVEPOINT v4_a05_assign_sp;")
                    savepoint_open = True
                    from app.features.department_ai.action_policy_and_execution import (
                        APPROVAL_TTL_MINUTES as _AP_TTL,
                        compute_action_digest as _ap_digest,
                    )

                    _assign_payload = {
                        "ref_or_id": gid,
                        "target_officer_id": officer_selection.selected_owner_id,
                        "department_id": str(dept_uuid),
                        "jurisdiction_id": str(jur_uuid) if jur_uuid else None,
                        "expected_case_version": case_version,
                        "rationale": officer_selection.rationale[:400],
                        "selection_policy": "v4_workload_and_scope",
                    }
                    _ap_key = f"v4-a05-assign:{gid}:e{ctx.thread.epoch}"
                    _dig = _ap_digest(
                        action_type="PROPOSE_ASSIGNMENT",
                        target_id=gid,
                        action_payload=_assign_payload,
                        department_id=_UUID(str(dept_uuid)),
                    )
                    _ap_row = conn.execute(
                        """
                        INSERT INTO app.ai_action_approvals (
                            grievance_id, department_id, jurisdiction_id,
                            tool_name, action_type, target_table, target_id,
                            action_payload, action_digest, expected_case_version,
                            scope_snapshot, rationale, status, expires_at,
                            execution_idempotency_key
                        )
                        VALUES (
                            %s::uuid, %s::uuid, %s::uuid,
                            'assignment.propose', 'PROPOSE_ASSIGNMENT', 'app.grievances', %s,
                            %s::jsonb, %s, %s,
                            %s::jsonb, %s, 'PENDING', now() + make_interval(mins => %s),
                            %s
                        )
                        ON CONFLICT (execution_idempotency_key) DO UPDATE
                            SET updated_at = app.ai_action_approvals.updated_at
                        RETURNING id::text
                        """,
                        (
                            gid,
                            str(dept_uuid),
                            jur_uuid,
                            gid,
                            _json.dumps(_assign_payload),
                            _dig,
                            case_version,
                            _json.dumps({"department_id": str(dept_uuid), "source": "v4_a05"}),
                            officer_selection.rationale[:400],
                            int(_AP_TTL),
                            _ap_key,
                        ),
                    ).fetchone()
                    conn.execute("RELEASE SAVEPOINT v4_a05_assign_sp;")
                    savepoint_open = False
                    if _ap_row is not None:
                        officer_assignment_decision["outcome"] = "PROPOSAL_QUEUED"
                        officer_assignment_decision["proposal_approval_id"] = str(_ap_row[0])
                    else:
                        officer_assignment_decision["outcome"] = "PROPOSAL_PERSIST_FAILED"
                        officer_assignment_decision["proposal_error"] = "NO_ROW_RETURNED"
                except Exception as _assign_exc:
                    if savepoint_open:
                        try:
                            conn.execute("ROLLBACK TO SAVEPOINT v4_a05_assign_sp;")
                        except Exception:
                            pass
                    officer_assignment_decision["outcome"] = "PROPOSAL_PERSIST_FAILED"
                    officer_assignment_decision["proposal_error"] = type(_assign_exc).__name__

            elig_outcome = (
                "ELIGIBLE"
                if (eligible_ids and assigned_officer_id is not None)
                else "NO_MATCH_MANUAL_TASK"
            )
            manual_task = None
            if elig_outcome != "ELIGIBLE":
                manual_task = {
                    "task_kind": "INTERNAL_OFFICER_INSPECTION_AND_ROUTING",
                    "department_code": dept_code,
                    "jurisdiction_code": jur_code,
                    "assigned_officer_id": assigned_officer_id,
                    "eligible_officer_pool": [str(r[0]) for r in officer_pool],
                    "officer_assignment_decision": officer_assignment_decision,
                    "reason_codes": exclusions,
                    "external_dispatch_allowed": False,
                }
            snap_hash = hashlib.sha256(
                _json.dumps(
                    {
                        "case_id": gid,
                        "epoch": ctx.thread.epoch,
                        "eligible_ids": eligible_ids,
                        "exclusions": exclusions,
                    },
                    sort_keys=True,
                ).encode("utf-8")
            ).hexdigest()

            existing_elig = conn.execute(
                """
                SELECT id::text FROM app.v4_eligibility_decisions
                WHERE case_id = %s AND epoch = %s
                ORDER BY created_at DESC LIMIT 1
                """,
                (gid, ctx.thread.epoch),
            ).fetchone()
            if existing_elig is not None:
                elig_id = str(existing_elig[0])
            else:
                elig_id = str(
                    conn.execute(
                        """
                        INSERT INTO app.v4_eligibility_decisions (
                            case_id, epoch, snapshot_hash, directory_version,
                            municipality_code, department_id, zone_or_ward, work_code,
                            outcome, selected_contractor_id, selected_contact_version,
                            eligible_contractor_ids, exclusions, manual_routing_task
                        )
                        VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s::jsonb, %s::jsonb, %s::jsonb
                        )
                        RETURNING id::text
                        """,
                        (
                            gid,
                            ctx.thread.epoch,
                            snap_hash,
                            str(c_rows[0][2]) if c_rows else "live-db-empty",
                            jur_code,
                            dept_code,
                            asset_or_zone,
                            cat_id,
                            elig_outcome,
                            str(c_rows[0][0]) if c_rows else None,
                            str(c_rows[0][1]) if c_rows else None,
                            _json.dumps(eligible_ids),
                            _json.dumps(exclusions),
                            _json.dumps(manual_task) if manual_task is not None else None,
                        ),
                    ).fetchone()[0]
                )

            # A06: Create idempotent internal task plan + PLANNED task awaiting officer approval.
            plan_key = f"plan:{gid}:e{ctx.thread.epoch}"
            plan_row = conn.execute(
                """
                INSERT INTO app.v4_task_plans (
                    plan_key, case_id, incident_id, epoch, plan_revision,
                    lead_owner_id, c2_packet_snapshot
                )
                VALUES (%s, %s, %s, %s, 1, %s, %s::jsonb)
                ON CONFLICT (plan_key) DO UPDATE
                SET updated_at = now()
                RETURNING id::text
                """,
                (plan_key, gid, inc_key, ctx.thread.epoch, lead_owner, _json.dumps(c2_pkt)),
            ).fetchone()
            plan_id = str(plan_row[0])
            task_id = f"wo-internal-{tracking_ref}-e{ctx.thread.epoch}"
            existing_task = conn.execute(
                """
                SELECT id::text, status FROM app.v4_work_order_tasks
                WHERE plan_id = %s::uuid AND task_id = %s
                LIMIT 1
                """,
                (plan_id, task_id),
            ).fetchone()
            if existing_task is not None:
                wo_pk, wo_status = str(existing_task[0]), str(existing_task[1])
            else:
                wo_status = "PLANNED"
                wo_pk = str(
                    conn.execute(
                        """
                        INSERT INTO app.v4_work_order_tasks (
                            plan_id, task_id, case_id, incident_id,
                            attempt_reference, work_code, title,
                            owning_officer_id, responsible_party_id, rubric_id,
                            asset_id, due_at, status, officer_reviewed,
                            blocker_reasons
                        )
                        VALUES (
                            %s::uuid, %s, %s, %s,
                            'attempt-1', %s, %s,
                            %s, %s, %s,
                            %s, %s, 'PLANNED', false,
                            %s::jsonb
                        )
                        RETURNING id::text
                        """,
                        (
                            plan_id,
                            task_id,
                            gid,
                            inc_key,
                            cat_id,
                            f"Internal inspection & routing: {title[:120]}",
                            lead_owner,
                            str(coordination_contacts[0].id) if coordination_contacts else None,
                            f"rubric:{dept_code.lower()}:v1",
                            asset_or_zone,
                            sla_due_at,
                            _json.dumps(exclusions),
                        ),
                    ).fetchone()[0]
                )

            next_action = (
                "APPROVE_WORK_ORDER_FOR_INTERNAL_INSPECTION"
                if assigned_officer_id is not None
                else "ASSIGN_OFFICER_AND_APPROVE_INTERNAL_INSPECTION"
            )
            blocker_summary = (
                "; ".join(exclusions) if exclusions else "Awaiting officer work-order approval."
            )
            prev_payload = dict(ctx.thread.checkpoint_payload or {})
            prev_payload.pop("advance_to_graph_revision", None)
            from app.features.specialists.runtime_bridge import build_specialist_handoff_receipt

            prior_rcpts = list(prev_payload.get("specialist_receipts") or [])
            prior_rcpts.append(
                build_specialist_handoff_receipt(
                    specialist_id="incident_intelligence_agent",
                    case_id=str(ctx.job.case_id),
                    department_id=str(dept_code),
                    version=int(ctx.thread.epoch),
                    status="COMPLETED",
                    model="v4-a04-a05-planner-v1",
                    confidence=0.95,
                    summary=f"Incident={inc_key}, eligibility={elig_outcome}, work_order={task_id} ({wo_status}).",
                    policy_gate="A04_A05_PLAN_JOIN",
                    tools_invoked=["incident.propose_link"],
                    source_ids=[inc_key, task_id],
                )
            )
            prev_payload.update(
                {
                    "investigation_run_id": inv_run_id,
                    "specialist_receipts": prior_rcpts[-20:],
                    "incident_id": inc_key,
                    "incident_uuid": incident_uuid,
                    "eligibility_decision_id": elig_id,
                    "eligibility_outcome": elig_outcome,
                    "plan_id": plan_id,
                    "work_order_task_id": task_id,
                    "work_order_pk": wo_pk,
                    "work_order_status": wo_status,
                    "exclusions": exclusions,
                    "blocker_summary": blocker_summary,
                    "next_permitted_action": next_action,
                    "official_sla_due_at": (
                        sla_due_at.isoformat() if sla_due_at is not None else None
                    ),
                    "external_dispatch_allowed": bool(
                        eligible_ids
                        and assigned_officer_id
                        and not is_sensitive
                        and not identity_hiding
                    ),
                    "verified_coordination_contact_count": len(coordination_contacts),
                    "acknowledgement_due_at": None,
                    "committed_completion_at": None,
                    "citizen_response_due_at": None,
                }
            )
        # Check if this case is policy-authorized for autonomous routine execution
        # (non-critical, non-sensitive, non-identity-hiding, no local require_review,
        # verified officer + verified scoped Group 4 coordination contact + live channel).
        should_attempt_auto = bool(
            not is_sensitive
            and not identity_hiding
            and coordination_contacts
            and (assigned_officer_id or officer_selection.selected_owner_id)
            and jur_uuid is not None
        )
        if should_attempt_auto:
            from app.features.v4_investigation.autonomous_execution import (
                execute_policy_authorized_autonomous_flow,
            )

            try:
                auto_res = execute_policy_authorized_autonomous_flow(
                    settings,  # type: ignore[arg-type]
                    grievance_id=gid,
                    expected_case_version=case_version,
                    expected_epoch=int(ctx.thread.epoch),
                    expected_task_id=task_id,
                )
            except Exception as _auto_exc:
                auto_res = None
                prev_payload["autonomous_error"] = type(_auto_exc).__name__
                prev_payload["blocker_summary"] = "Automatic dispatch failed. Check delivery before retrying."
            if auto_res is not None and not auto_res.executed:
                prev_payload["blocker_summary"] = auto_res.send_status
                prev_payload["autonomous_blockers"] = (
                    auto_res.blockers if not auto_res.send_status.startswith("BLOCKED_HTTP") else []
                )
            if auto_res is not None and auto_res.executed:
                return _field_dispatch_wait(auto_res, prev_payload)

        # Durable WAIT releases worker lease cleanly until authenticated officer acts.
        return StepOutcome(
            outcome_kind="WAIT",
            wait_kind="EVENT",
            resume_event_kind="OFFICER_WORK_ORDER_APPROVAL",
            next_cursor="a06:AWAITING_OFFICER_APPROVAL",
            checkpoint_payload=prev_payload,
        )

    register_v4_worker_handler(graph_revision, _plan_handler)


def _field_dispatch_wait(auto_res: AutonomousExecutionResult, prev_payload: dict) -> StepOutcome:
    """Both authorized paths use the same correlated field response wait."""
    from app.features.v4_runtime import StepOutcome

    queued = auto_res.send_status == "QUEUED"
    prev_payload.update(
        {
            "assigned_officer_id": auto_res.assigned_officer_id,
            "work_order_status": "APPROVED_FOR_DISPATCH" if queued else "DISPATCHED",
            "dispatch_state": "DISPATCH_PENDING_ACCEPTANCE" if queued else "AWAITING_FIELD_RESPONSE",
            "autonomous_policy_version": auto_res.policy_version,
            "acknowledgement_due_at": auto_res.wake_at.isoformat() if auto_res.wake_at else None,
            "dispatch_id": auto_res.dispatch_id,
            "dispatch_channel": auto_res.channel,
            "outbound_email_id": auto_res.outbound_email_id,
            "provider_message_id": auto_res.provider_message_id,
            "provider_thread_id": auto_res.provider_thread_id,
            "autonomous_authority_kind": auto_res.authority_kind,
            "contract_authority_verified": auto_res.contract_authority_verified,
            "external_dispatch_allowed": True,
            "blocker_summary": "",
            "next_permitted_action": (
                "AWAIT_PROVIDER_ACCEPTANCE" if queued else "AWAIT_FIELD_REPLY_AND_EVIDENCE"
            ),
        }
    )
    return StepOutcome(
        outcome_kind="WAIT",
        wait_kind="EVENT_OR_TIMER",
        resume_event_kind="contractor.reply_correlated",
        next_cursor=auto_res.thread_cursor,
        wake_at=auto_res.wake_at,
        checkpoint_payload=prev_payload,
    )


def register_default_v4_a07_dispatch_prep_handler(
    settings: object,
    *,
    graph_revision: str = "v4-a07-dispatch-prep-v1",
    force_replace: bool = False,
    comm_context_loader: object | None = None,
    comm_approval_persister: object | None = None,
    model_transport: object | None = None,
    tx_factory: object | None = None,
) -> None:
    """Dispatch a newly approved inspection, preserving legacy proposal and resume paths."""
    import json as _json
    from datetime import UTC as _UTC, datetime as _datetime, timedelta as _timedelta
    from uuid import UUID as _UUID

    from app.core.database import open_backend_service_transaction
    from app.core.email_delivery_policy import describe_email_delivery_mode
    from app.features.department_ai.action_policy_and_execution import (
        APPROVAL_TTL_MINUTES,
        compute_action_digest,
    )
    from app.features.department_ai.employee_comm_orchestrator import (
        ApprovedDirectoryContact,
        build_employee_communication_proposal,
        select_approved_department_contact,
    )
    from app.features.v4_runtime import (
        StepOutcome,
        get_v4_worker_handler,
        register_v4_worker_handler,
    )
    from app.features.work_orders.policy_incident_adapter import (
        load_active_policy_pointer_safely,
    )

    if not force_replace and get_v4_worker_handler(graph_revision) is not None:
        return

    open_tx = tx_factory or (lambda: open_backend_service_transaction(settings))  # type: ignore[arg-type]

    def _prep_handler(ctx: DurableExecutionContext) -> StepOutcome:
        # Canonical resume after approved communication dispatch: consume the inbox event
        # EXACTLY ONCE without rerunning A07 preparation or creating another approval!
        resume_cursor = str(ctx.job.checkpoint_cursor or ctx.thread.checkpoint_cursor or "")
        job_payload = dict(ctx.job.payload or {})
        prev_resume_cp = dict(ctx.thread.checkpoint_payload or {})
        if resume_cursor == "a07:COMMUNICATION_DISPATCH_RESULT" or (
            job_payload.get("resume_event_kind") == "FIELD_PROOF_OR_DISPATCH_RESULT"
            and prev_resume_cp.get("communication_approval_id")
        ):
            case_id_str = str(ctx.thread.grievance_id or ctx.thread.case_id)
            epoch = int(ctx.thread.epoch)
            bound_task_id = prev_resume_cp.get("last_dispatch_task_id") or prev_resume_cp.get("work_order_task_id")
            resume_event_id = str(
                job_payload.get("woke_by_event_id")
                or prev_resume_cp.get("last_dispatch_resume_event_id")
                or ""
            )
            preserved_wake_at = prev_resume_cp.get("last_dispatch_reply_due_at")
            with open_tx() as rconn:  # type: ignore[operator]
                # Fallback to canonical persisted wait record (real app.workflow_jobs has no payload col).
                if not resume_event_id:
                    wrow = rconn.execute(
                        """
                        SELECT woke_by_event_id, task_id, wake_at
                        FROM app.v4_workflow_waits
                        WHERE thread_id = %s::uuid
                          AND pinned_epoch = %s
                          AND status = 'WOKEN_BY_EVENT'
                          AND resume_event_kind = 'FIELD_PROOF_OR_DISPATCH_RESULT'
                        ORDER BY woken_at DESC NULLS LAST, created_at DESC
                        LIMIT 1
                        """,
                        (str(ctx.thread.thread_id), epoch),
                    ).fetchone()
                    if wrow is not None:
                        resume_event_id = str(wrow[0] or "")
                        if not bound_task_id and wrow[1]:
                            bound_task_id = str(wrow[1])
                        if not preserved_wake_at and wrow[2] is not None:
                            preserved_wake_at = (
                                wrow[2].isoformat() if hasattr(wrow[2], "isoformat") else str(wrow[2])
                            )
                consumed_count = 0
                if resume_event_id:
                    crow = rconn.execute(
                        """
                        UPDATE app.v4_event_inbox
                        SET processing_status = 'CONSUMED',
                            consumed_at = COALESCE(consumed_at, now())
                        WHERE event_id = %s
                          AND case_id = %s
                          AND epoch = %s
                          AND (%s::text IS NULL OR task_id IS NULL OR task_id = %s::text)
                          AND processing_status <> 'CONSUMED'
                        RETURNING event_id
                        """,
                        (
                            resume_event_id,
                            case_id_str,
                            epoch,
                            bound_task_id,
                            bound_task_id,
                        ),
                    ).fetchone()
                    consumed_count = 1 if crow is not None else 0
            prev_resume_cp.update(
                {
                    "dispatch_state": "AWAITING_FIELD_PROOF_OR_REPLY",
                    "last_dispatch_resume_event_id": resume_event_id or None,
                    "last_dispatch_task_id": bound_task_id,
                    "last_dispatch_reply_due_at": preserved_wake_at,
                    "last_dispatch_event_consumed": bool(consumed_count),
                    "authority_version": int(ctx.thread.authority_version),
                    "thread_revision": int(ctx.thread.revision),
                    "a07_prep_rerun": False,
                    "next_permitted_action": "AWAIT_REPLY_OR_FIELD_PROOF",
                }
            )
            return StepOutcome(
                outcome_kind="WAIT",
                wait_kind="EVENT",
                resume_event_kind="contractor.reply_correlated",
                next_cursor="a07:AWAITING_FIELD_PROOF_OR_REPLY",
                checkpoint_payload=prev_resume_cp,
            )

        case_key = ctx.thread.grievance_id or ctx.thread.case_id
        if resume_cursor == "a06:WORK_ORDER_APPROVED" and prev_resume_cp.get("approved_case_version"):
            from app.features.v4_investigation.autonomous_execution import (
                execute_policy_authorized_autonomous_flow,
            )

            result = execute_policy_authorized_autonomous_flow(
                settings,
                grievance_id=str(case_key),
                expected_epoch=int(ctx.thread.epoch),
                expected_task_id=prev_resume_cp["work_order_task_id"],
                expected_case_version=int(prev_resume_cp["approved_case_version"]),
                approved_revision=int(prev_resume_cp["work_order_revision"]),
                tx_factory=open_tx,
            )
            if result.executed:
                return _field_dispatch_wait(result, prev_resume_cp)

            # Preserve the approval without creating another approval or a second send.
            prev_resume_cp.update({
                "blocker_summary": result.send_status,
                "dispatch_state": "DISPATCH_BLOCKED",
                "external_dispatch_allowed": False,
                "next_permitted_action": "REVIEW_DISPATCH_BLOCKER",
            })
            return StepOutcome(
                outcome_kind="WAIT",
                wait_kind="EVENT",
                resume_event_kind="FIELD_PROOF_OR_DISPATCH_RESULT",
                next_cursor="a07:DISPATCH_BLOCKED",
                checkpoint_payload=prev_resume_cp,
            )

        with open_tx() as conn:  # type: ignore[operator]
            if callable(comm_context_loader):
                loaded = dict(comm_context_loader(conn, ctx))
                gid = str(loaded["grievance_id"])
                dept_uuid = loaded.get("department_id")
                jur_uuid = loaded.get("jurisdiction_id")
                tracking_ref = str(loaded.get("tracking_ref") or gid)
                case_version = int(loaded.get("case_version") or 1)
                case_title = str(loaded.get("title") or tracking_ref)
                is_sensitive = bool(loaded.get("is_sensitive", False))
                identity_hiding = bool(loaded.get("identity_hiding", False))
                mb_status = str(loaded.get("mailbox_status") or "none")
                wo_pk = loaded.get("work_order_pk")
                wo_task_id = loaded.get("work_order_task_id")
                wo_rev = loaded.get("work_order_revision")
                wo_responsible = loaded.get("responsible_party_id")
                contacts = list(loaded.get("contacts") or [])
                policy_ver = str(loaded.get("policy_version") or "")
                email_ready = bool(loaded.get("email_provider_ready", False))
                wa_window_open = bool(loaded.get("whatsapp_window_open", False))
                wa_template_ready = bool(loaded.get("whatsapp_template_ready", False))
                req_channels = tuple(loaded.get("requested_channels") or ("whatsapp",))
            else:
                g_row = conn.execute(
                    """
                    SELECT g.id::text, g.department_id::text, g.jurisdiction_id::text,
                           g.tracking_ref, g.version, g.title, g.is_sensitive,
                           g.identity_hiding, g.category_id
                    FROM app.grievances g
                    WHERE g.id::text = %s OR g.tracking_ref = %s
                    LIMIT 1
                    """,
                    (str(case_key), str(case_key)),
                ).fetchone()
                gid = str(g_row[0]) if g_row else str(case_key)
                dept_uuid = str(g_row[1]) if (g_row and g_row[1]) else None
                jur_uuid = str(g_row[2]) if (g_row and g_row[2]) else None
                tracking_ref = str(g_row[3]) if g_row else str(case_key)
                case_version = int(g_row[4]) if (g_row and g_row[4] is not None) else 1
                case_title = str(g_row[5] or tracking_ref) if g_row else tracking_ref
                is_sensitive = bool(g_row[6]) if g_row else False
                identity_hiding = bool(g_row[7]) if g_row else False

                mb_status = "none"
                if dept_uuid:
                    mb_row = conn.execute(
                        """
                        SELECT status FROM app.department_mailbox_connections
                        WHERE department_id = %s::uuid
                        ORDER BY updated_at DESC LIMIT 1
                        """,
                        (dept_uuid,),
                    ).fetchone()
                    if mb_row is not None:
                        mb_status = str(mb_row[0])

                wo_row = conn.execute(
                    """
                    SELECT id::text, task_id, status, responsible_party_id, task_revision
                    FROM app.v4_work_order_tasks
                    WHERE case_id = %s
                    ORDER BY updated_at DESC LIMIT 1
                    """,
                    (gid,),
                ).fetchone()
                wo_pk = str(wo_row[0]) if wo_row else None
                wo_task_id = str(wo_row[1]) if wo_row else None
                wo_responsible = str(wo_row[3]) if (wo_row and wo_row[3]) else None
                wo_rev = int(wo_row[4]) if (wo_row and wo_row[4] is not None) else None

                ptr, _ = load_active_policy_pointer_safely(conn)
                policy_ver = str(ptr.version_tag) if ptr is not None else ""
                email_ready = mb_status == "connected" and (
                    str(getattr(settings, "email_delivery_mode", "disabled") or "disabled").strip().lower()
                    in {"sandbox", "live"}
                )
                wa_template_ready = bool(
                    (getattr(settings, "meta_whatsapp_template_contractor_name", "") or "").strip()
                    if str(getattr(settings, "whatsapp_provider", "") or "").strip().lower() == "meta_cloud"
                    else (getattr(settings, "twilio_whatsapp_template_contractor_sid", "") or "").strip()
                )
                from app.features.work_orders.service import eligible_coordination_contacts_in_tx

                approved_coordination = eligible_coordination_contacts_in_tx(
                    conn,
                    department_id=str(dept_uuid or ""),
                    jurisdiction_id=jur_uuid,
                    category_id=str(g_row[8] or "") if g_row else "",
                )
                approved_ids = {str(c.id) for c in approved_coordination}
                contacts = []
                wa_window_open = False
                if (
                    dept_uuid
                    and approved_ids
                    and wo_row
                    and str(wo_row[2]) == "APPROVED_FOR_DISPATCH"
                ):
                    try:
                        conn.execute("SAVEPOINT v4_a07_fc_sp;")
                        fc_rows = conn.execute(
                            """
                            SELECT id::text, document_version_id::text, full_name, department_id::text,
                                   jurisdiction_id::text, is_active, email, email_valid,
                                   whatsapp_phone, whatsapp_phone_valid, whatsapp_opt_in_status,
                                   allowed_channels, preferred_channel, voice_opt_in_status
                            FROM app.field_contacts
                            WHERE department_id = %s::uuid AND is_active = true
                              AND id = ANY(%s::uuid[])
                            ORDER BY id ASC
                            """,
                            (dept_uuid, sorted(approved_ids)),
                        ).fetchall()
                        conn.execute("RELEASE SAVEPOINT v4_a07_fc_sp;")
                    except Exception:
                        conn.execute("ROLLBACK TO SAVEPOINT v4_a07_fc_sp;")
                        fc_rows = conn.execute(
                            """
                            SELECT id::text, document_version_id::text, full_name, department_id::text,
                                   jurisdiction_id::text, is_active, email, email_valid,
                                   whatsapp_phone, whatsapp_phone_valid, whatsapp_opt_in_status,
                                   allowed_channels, preferred_channel, 'unknown'::text
                            FROM app.field_contacts
                            WHERE department_id = %s::uuid AND is_active = true
                              AND id = ANY(%s::uuid[])
                            ORDER BY id ASC
                            """,
                            (dept_uuid, sorted(approved_ids)),
                        ).fetchall()
                    for r in fc_rows:
                        if str(r[0]) not in approved_ids:
                            continue
                        raw_ch = r[11]
                        ch_tup = (
                            tuple(str(x).strip().lower() for x in _json.loads(raw_ch))
                            if isinstance(raw_ch, str)
                            else (tuple(str(x).strip().lower() for x in raw_ch) if isinstance(raw_ch, list) else ("email",))
                        )
                        contacts.append(
                            ApprovedDirectoryContact(
                                contact_id=str(r[0]),
                                contact_version=str(r[1] or "v1"),
                                full_name=str(r[2] or ""),
                                department_id=str(r[3]),
                                jurisdiction_id=str(r[4]) if r[4] else None,
                                is_active=bool(r[5]),
                                email=str(r[6]) if (r[6] and bool(r[7])) else None,
                                whatsapp_phone=str(r[8]) if r[8] else None,
                                whatsapp_phone_valid=bool(r[9]),
                                whatsapp_opt_in_status=str(r[10] or "unknown"),
                                allowed_channels=ch_tup,
                                preferred_channel=str(r[12] or "email"),
                                voice_consent_confirmed=(str(r[13] or "unknown").lower() == "opted_in"),
                            )
                        )
                # If the officer-approved internal work order has no explicit
                # recipient, retain canonical workload/specialization ranking.
                if not wo_responsible and contacts:
                    available_ids = {c.contact_id for c in contacts}
                    wo_responsible = next(
                        (str(c.id) for c in approved_coordination if str(c.id) in available_ids),
                        None,
                    )
                req_channels = ("whatsapp", "email") if email_ready else ("whatsapp",)

            delivery_notice = describe_email_delivery_mode(settings)  # type: ignore[arg-type]
            delivery_mode = str(getattr(settings, "email_delivery_mode", "disabled") or "disabled")

            # Optional scripted/model-driven channel selection inside the V4 worker step.
            chosen_contact_id = wo_responsible
            chosen_subject = f"Work order dispatch: {tracking_ref}"
            chosen_body = (
                f"LOKSUNO | FIELD INSPECTION REQUEST\n"
                f"Reference: {tracking_ref}\n"
                f"Reported issue: {case_title}\n\n"
                "Required action: Inspect the reported issue and identify the cause. "
                "Please acknowledge receipt, provide an estimated inspection time, "
                "and report your findings and proposed corrective action. "
                "Provide relevant supporting evidence when work is completed. "
                "This request does not establish that the issue has been resolved."
            )
            if model_transport is not None:
                from app.features.department_ai.model_client import ModelTurnMessage

                m_resp = model_transport.complete_turn(  # type: ignore[attr-defined]
                    provider=str(getattr(settings, "llm_provider", "google_gemini")),
                    model=str(getattr(settings, "llm_model", "gemini-2.5-flash")),
                    temperature=0.0,
                    messages=[
                        ModelTurnMessage(
                            role="system",
                            content="Select approved contact and propose work-order communication for officer review.",
                        ),
                        ModelTurnMessage(
                            role="user",
                            content=f"Case {tracking_ref} ({case_title}), contacts={[c.contact_id for c in contacts]}",
                        ),
                    ],
                    tools=[],
                    timeout_seconds=10.0,
                    max_tokens=512,
                )
                for tc in m_resp.tool_calls or []:
                    if tc.tool_name == "communication.propose":
                        chosen_contact_id = (
                            str(tc.arguments.get("contact_id") or chosen_contact_id or "") or None
                        )
                        req_channels = (
                            tuple(
                                str(c).strip().lower()
                                for c in (tc.arguments.get("requested_channels") or req_channels)
                                if str(c).strip().lower() in {"email", "whatsapp", "voice"}
                            )
                            or req_channels
                        )
                        chosen_subject = str(tc.arguments.get("subject") or chosen_subject)[:220]
                        chosen_body = str(tc.arguments.get("body_text") or chosen_body)[:4000]

            # Core unified contact selection & pinned communication proposal (NO invented contacts!).
            sel = select_approved_department_contact(
                settings,  # type: ignore[arg-type]
                contacts=contacts,
                department_id=str(dept_uuid or ""),
                jurisdiction_id=jur_uuid,
                requested_contact_id=chosen_contact_id,
                requested_channels=req_channels,  # type: ignore[arg-type]
                email_provider_ready=email_ready,
                whatsapp_window_open=wa_window_open,
                whatsapp_template_ready=wa_template_ready,
            )
            proposal = build_employee_communication_proposal(
                settings,  # type: ignore[arg-type]
                grievance_id=gid,
                tracking_ref=tracking_ref,
                case_version=case_version,
                current_case_version=case_version,
                workflow_epoch=int(ctx.thread.epoch),
                current_workflow_epoch=int(ctx.thread.epoch),
                policy_version=policy_ver,
                current_policy_version=policy_ver,
                work_order_task_id=wo_task_id,
                work_order_revision=wo_rev,
                current_order_version=wo_rev,
                selection=sel,
                requested_channels=req_channels,  # type: ignore[arg-type]
                subject=chosen_subject,
                body_text=chosen_body,
                sensitive_or_identity_hiding=(is_sensitive or identity_hiding),
            )

            blockers_json = [
                {
                    "channel": b.channel,
                    "code": b.code,
                    "detail": b.detail,
                    "actionable_next_step": b.actionable_next_step,
                }
                for b in proposal.blockers
            ]
            approval_id_str: str | None = None
            dispatch_state = "AWAITING_FIELD_PROOF_INTERNAL"
            next_cursor = "a07:AWAITING_DISPATCH_OR_FIELD_PROOF"
            event_kind = "communication.blocked"
            if proposal.allowed_to_queue and dept_uuid:
                approval_payload = {
                    "proposal_id": proposal.proposal_id,
                    "initiated_by": proposal.initiated_by,
                    "grievance_id": proposal.grievance_id,
                    "tracking_ref": proposal.tracking_ref,
                    "case_version": proposal.case_version,
                    "workflow_epoch": proposal.workflow_epoch,
                    "policy_version": proposal.policy_version,
                    "work_order_task_id": proposal.work_order_task_id,
                    "work_order_revision": proposal.work_order_revision,
                    "contact_id": proposal.contact_id,
                    "contact_version": proposal.contact_version,
                    "selected_channels": list(sel.available_channels),
                    "requested_channels": list(proposal.selected_channels),
                    "subject": proposal.subject,
                    "body_text": proposal.body_text,
                    "content_digest": proposal.content_digest,
                    "sensitive_or_identity_hiding": proposal.sensitive_or_identity_hiding,
                    "rationale": f"V4 A07 coordination proposal for {tracking_ref}.",
                }
                idem_key = f"v4-a07-comm:{gid}:e{ctx.thread.epoch}:wo{wo_rev or 0}:d{proposal.content_digest[:12]}"
                digest = compute_action_digest(
                    action_type="PROPOSE_COMMUNICATION",
                    target_id=gid,
                    action_payload=approval_payload,
                    department_id=_UUID(str(dept_uuid)),
                )
                try:
                    if callable(comm_approval_persister):
                        approval_id_str = str(
                            comm_approval_persister(
                                conn,
                                grievance_id=gid,
                                department_id=str(dept_uuid),
                                jurisdiction_id=jur_uuid,
                                expected_case_version=case_version,
                                action_payload=approval_payload,
                                action_digest=digest,
                                execution_idempotency_key=idem_key,
                            )
                        )
                    else:
                        conn.execute("SAVEPOINT v4_a07_ap_sp;")
                        ap_row = conn.execute(
                            """
                            INSERT INTO app.ai_action_approvals (
                                grievance_id, department_id, jurisdiction_id,
                                tool_name, action_type, target_table, target_id,
                                action_payload, action_digest, expected_case_version,
                                scope_snapshot, rationale, status, expires_at,
                                execution_idempotency_key
                            )
                            VALUES (
                                %s::uuid, %s::uuid, %s::uuid,
                                'communication.propose', 'PROPOSE_COMMUNICATION', 'app.grievances', %s,
                                %s::jsonb, %s, %s,
                                %s::jsonb, %s, 'PENDING', %s,
                                %s
                            )
                            ON CONFLICT (execution_idempotency_key) DO UPDATE
                                SET updated_at = app.ai_action_approvals.updated_at
                            RETURNING id::text
                            """,
                            (
                                gid,
                                str(dept_uuid),
                                jur_uuid,
                                gid,
                                _json.dumps(approval_payload),
                                digest,
                                case_version,
                                _json.dumps({"department_id": str(dept_uuid), "source": "v4_a07"}),
                                f"V4 A07 communication proposal for {tracking_ref}"[:500],
                                _datetime.now(_UTC) + _timedelta(minutes=APPROVAL_TTL_MINUTES),
                                idem_key,
                            ),
                        ).fetchone()
                        conn.execute("RELEASE SAVEPOINT v4_a07_ap_sp;")
                        approval_id_str = str(ap_row[0]) if ap_row else None
                    dispatch_state = "AWAITING_COMMUNICATION_APPROVAL"
                    next_cursor = "a07:AWAITING_COMMUNICATION_APPROVAL"
                    event_kind = "communication.proposed_awaiting_approval"
                except Exception as exc:
                    try:
                        conn.execute("ROLLBACK TO SAVEPOINT v4_a07_ap_sp;")
                    except Exception:
                        pass
                    blockers_json.append(
                        {
                            "channel": "approval",
                            "code": "PROPOSE_COMMUNICATION_SCHEMA_PENDING",
                            "detail": f"Approval row could not be persisted ({type(exc).__name__}); review migration 20261230000500.",
                            "actionable_next_step": "Review and approve migration 20261230000500 before enabling live proposals.",
                        }
                    )
                    dispatch_state = "BLOCKED_SCHEMA_PENDING"
                    event_kind = "communication.blocked_schema_pending"
            elif wo_task_id is None:
                dispatch_state = "AWAITING_FIELD_PROOF_INTERNAL"
            else:
                dispatch_state = "MANUAL_COPY" if not email_ready else "READY_MANUAL_DRAFT"

            if wo_pk is not None:
                conn.execute(
                    """
                    INSERT INTO app.v4_work_order_events (
                        work_order_task_pk, event_kind, actor_id, note, event_payload
                    )
                    VALUES (%s::uuid, %s, 'backend_worker', %s, %s::jsonb)
                    """,
                    (
                        str(wo_pk),
                        event_kind,
                        f"Prepared {dispatch_state} (no automatic external message sent).",
                        _json.dumps(
                            {
                                "dispatch_state": dispatch_state,
                                "approval_id": approval_id_str,
                                "selected_channels": list(sel.available_channels),
                                "contact_id": proposal.contact_id,
                                "blockers": blockers_json,
                                "mailbox_status": mb_status,
                                "email_delivery_mode": delivery_mode,
                                "automatic_send": False,
                            }
                        ),
                    ),
                )

            prev_payload = dict(ctx.thread.checkpoint_payload or {})
            prev_payload.pop("advance_to_graph_revision", None)
            from app.features.specialists.runtime_bridge import (
                build_specialist_handoff_receipt,
                observe_specialist_step,
                persist_specialist_audit_event,
            )

            prior_a07_rcpts = list(prev_payload.get("specialist_receipts") or [])
            a07_tools = ["communication.select_contact", "communication.propose"]
            if wo_pk is not None:
                a07_tools.append("v4_work_order_events.insert")
            with observe_specialist_step(
                "action_coordination_agent",
                case_id=str(ctx.job.case_id),
                department_id=str(prev_payload.get("department_code") or "UNMAPPED"),
                settings=settings,
                extra_metadata={
                    "dispatch_state": dispatch_state,
                    "approval_id": approval_id_str,
                    "automatic_send": False,
                },
            ) as a07_obs:
                a07_rcpt = build_specialist_handoff_receipt(
                    specialist_id="action_coordination_agent",
                    case_id=str(ctx.job.case_id),
                    department_id=str(prev_payload.get("department_code") or "UNMAPPED"),
                    epoch=int(ctx.thread.epoch),
                    version=int(prev_payload.get("pinned_revision_number") or 1),
                    specialist_revision="v4-a07-v3",
                    idempotency_key=f"v4-a07:{gid}:e{ctx.thread.epoch}:action_coordination_agent",
                    status="COMPLETED" if approval_id_str else "HELD",
                    model="v4-a07-dispatch-prep-v1",
                    confidence=None,
                    summary=(
                        f"Prepared {dispatch_state} "
                        f"(approval_id={approval_id_str or 'none'}, blockers={len(blockers_json)}, automatic_send=False)."
                    ),
                    policy_gate="ACTION_NO_AUTO_EXTERNAL_SEND",
                    tools_invoked=a07_tools,
                    source_ids=[str(wo_task_id)] if wo_task_id is not None else [],
                    trace_delivered=bool(a07_obs is not None and getattr(a07_obs, "trace_id", None)),
                )
            if not callable(comm_context_loader):
                persist_specialist_audit_event(
                    conn,
                    grievance_uuid=_UUID(gid),
                    receipt=a07_rcpt,
                    target_table="app.v4_workflow_threads",
                    target_id=str(ctx.thread.thread_id),
                )
            prior_a07_rcpts.append(a07_rcpt)
            prev_payload.update(
                {
                    "dispatch_state": dispatch_state,
                    "communication_approval_id": approval_id_str,
                    "communication_proposal_digest": proposal.content_digest if approval_id_str else None,
                    "communication_selected_channels": list(sel.available_channels),
                    "communication_contact_id": proposal.contact_id,
                    "communication_blockers": blockers_json,
                    "specialist_receipts": prior_a07_rcpts[-20:],
                    "mailbox_status": mb_status,
                    "email_delivery_mode": delivery_mode,
                    "delivery_mode_notice": delivery_notice,
                    "automatic_send_executed": False,
                    "next_permitted_action": (
                        "APPROVE_COMMUNICATION_PROPOSAL"
                        if approval_id_str
                        else ("RESOLVE_COMMUNICATION_BLOCKER" if blockers_json else "SUBMIT_FIELD_INSPECTION_PROOF")
                    ),
                }
            )
        return StepOutcome(
            outcome_kind="WAIT",
            wait_kind="EVENT",
            resume_event_kind="FIELD_PROOF_OR_DISPATCH_RESULT",
            next_cursor=next_cursor,
            checkpoint_payload=prev_payload,
        )

    register_v4_worker_handler(graph_revision, _prep_handler)
