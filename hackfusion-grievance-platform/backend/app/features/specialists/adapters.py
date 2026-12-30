"""Adapters wiring the 7 specialists directly onto existing LokSuno services."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta

from app.features.ai_case.guardrails import inspect_untrusted_text, redact_secrets
from app.features.department_ai.embedding_client import EmbeddingTransport
from app.features.department_ai.historical_case_retrieval import (
    HistoricalEmbeddingIndexEntry,
    load_historical_embedding_index,
    search_historical_grievances_hybrid,
)
from app.features.sla.risk import (
    compute_duration_stats,
    predict_sla_deadline_risk,
)
from app.features.sla_escalation.service import classify_escalation
from app.features.specialists.canonical_data import (
    CanonicalDatasetSnapshot,
    load_canonical_dataset,
)
from app.features.specialists.memory_guard import assert_tool_allowed
from app.features.specialists.schemas import (
    ActionCoordinationOutput,
    CaseMemoryOutput,
    EvidenceVerificationOutput,
    HistoricalCitation,
    IncidentIntelligenceOutput,
    IncidentMatchCandidate,
    IntakeHandoffOutput,
    PolicyTriageOutput,
    PredictiveIntelligenceOutput,
    ReplyClassification,
    SpecialistCaseInput,
)
from app.features.v4_decisions import (
    CanonicalDecisionEngine,
    DecisionCommitRequest,
    DecisionEvaluationInput,
    DigitalCorrectionPayload,
    InMemoryDigitalRecordStore,
)
from app.features.v4_incidents.matching import (
    compute_canonical_incident_key,
    evaluate_candidate_match,
)
from app.features.v4_incidents.schemas import IncidentReportCandidate
from app.services.v4_dispute_reopen import (
    DisputeCaseSnapshot,
    DisputeSubmissionCommand,
    V4DisputeAndReopenService,
)

# Localized contradiction / negation / denial markers (EN / HI / MR)
_DENIAL_RE = re.compile(
    r"\b(not\s+(?:fixed|resolved|done|completed|working)|still\s+(?:broken|dry|low|leaking|"
    r"dark|pending|dirty)|nahi\s+hua|nahi\s+zala|zale\s+nahi|ajun\s+band)\b|"
    r"(नाही\s*झाले|अजून\s*बंद|अजूनही\s*तक्रार|सही\s*नहीं|नहीं\s*हुआ|अभी\s*भी\s*बंद|पाणी\s*नाही)",
    re.IGNORECASE,
)
_ETA_RE = re.compile(
    r"\b(eta|by\s+(?:tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday|\d{1,2}\s*(?:am|pm))|"
    r"within\s+\d+\s*(?:hours?|days?)|scheduled\s+for)\b",
    re.IGNORECASE,
)
_ACK_RE = re.compile(
    r"\b(received|noted|acknowledged|looking\s+into\s+it|will\s+check|assigned\s+to\s+team)\b",
    re.IGNORECASE,
)
_PROGRESS_RE = re.compile(
    r"\b(in\s+progress|work\s+started|crew\s+on\s+site|excavation|replacing|under\s+repair)\b",
    re.IGNORECASE,
)
_CLAIM_COMPLETION_RE = re.compile(
    r"\b(fixed|resolved|completed|repaired|done|closed|restored|cleaned)\b",
    re.IGNORECASE,
)
_OFF_TOPIC_RE = re.compile(
    r"\b(headphones?|burger|pizza|movie\s+ticket|buy\s+me|order\s+one|shopping|crypto)\b",
    re.IGNORECASE,
)
_AUTO_REPLY_RE = re.compile(
    r"\b(out\s+of\s+office|auto[- ]?reply|automated\s+response|on\s+vacation|do\s+not\s+reply)\b",
    re.IGNORECASE,
)
_CONFIDENCE_AUTO_THRESHOLD = 0.85


def run_intake_specialist(inp: SpecialistCaseInput) -> IntakeHandoffOutput:
    """Specialist 1: Structure & confirm Sahayak intake without crossing citizen isolation."""
    assert_tool_allowed("intake_agent", "sahayak.request_citizen_confirmation")
    safe_title = redact_secrets(inp.title).strip()
    safe_desc = redact_secrets(inp.description).strip()
    urgency = inp.urgency_hint or "MEDIUM"
    missing = list(inp.missing_details)
    if not inp.taluka:
        missing.append("taluka")
    return IntakeHandoffOutput(
        draft_confirmed=inp.citizen_confirmed,
        preferred_language=inp.preferred_language,
        intake_channel=inp.intake_channel,
        structured_summary=f"{safe_title}: {safe_desc[:220]}",
        extracted_urgency=urgency,
        missing_details=missing,
        citizen_memory_isolated=True,
        ready_for_triage=bool(inp.citizen_confirmed and len(safe_title) >= 3),
        sentiment=inp.sentiment or ("urgent" if urgency == "CRITICAL" else "neutral"),
    )


def run_policy_triage_specialist(
    inp: SpecialistCaseInput,
    dataset: CanonicalDatasetSnapshot | None = None,
    *,
    configured_department_ids: set[str] | frozenset[str] | None = None,
) -> PolicyTriageOutput:
    """Specialist 2: Authoritative `category_master` + 16 Nanded taluka policy gate."""
    assert_tool_allowed("policy_triage_agent", "policy.lookup_category_master")
    assert_tool_allowed("policy_triage_agent", "policy.validate_nanded_taluka")
    snap = dataset or load_canonical_dataset()

    cat = snap.get_category(inp.suggested_category_id)
    taluka_valid = snap.is_valid_taluka(inp.taluka)
    conf = round(float(inp.triage_confidence), 3)
    band = "HIGH" if conf >= _CONFIDENCE_AUTO_THRESHOLD else ("MEDIUM" if conf >= 0.6 else "LOW")

    if cat is None:
        return PolicyTriageOutput(
            category_id=inp.suggested_category_id,
            category_name=None,
            subcategory=None,
            department_id=None,
            department_name=None,
            default_assignee=None,
            taluka_valid=taluka_valid,
            taluka=inp.taluka,
            sla_days=None,
            priority=inp.urgency_hint or "MEDIUM",
            sensitive=True,
            identity_hiding=False,
            auto_resolution_allowed=False,
            configured_ai_employee=False,
            confidence=conf,
            confidence_band=band,  # type: ignore[arg-type]
            requires_human_review=True,
            policy_gate_reason="Unknown category ID; routed to human review (never auto-rejected).",
            policy_rule="POLICY_UNKNOWN_CATEGORY_HUMAN_REVIEW",
            routing_mode="protected_human_review",
            rejected=False,
            legal_liability_determined=False,
            public_location_masked=True,
        )

    dept_id = (
        inp.manual_override_department_id.strip().upper()
        if inp.manual_override_department_id
        else cat.responsible_department_id
    )
    dept = snap.get_department(dept_id) or snap.get_department(cat.responsible_department_id)
    effective_dept_id = dept.department_id if dept else cat.responsible_department_id
    configured = snap.is_configured_employee_department(
        effective_dept_id,
        discovered_configured_ids=configured_department_ids,
    )

    sensitive = cat.sensitive
    identity_hiding = cat.identity_hiding
    # Policy invariant: sensitive or identity-hiding categories can NEVER auto-resolve.
    auto_allowed = bool(cat.auto_resolution_allowed and not sensitive and not identity_hiding)

    reasons: list[str] = []
    if sensitive or identity_hiding:
        reasons.append(
            f"Category {cat.category_id} has sensitive={sensitive}, identity_hiding={identity_hiding}"
        )
    if not taluka_valid:
        reasons.append(
            f"Taluka '{inp.taluka or 'MISSING'}' is outside the 16 canonical Nanded talukas"
        )
    if conf < _CONFIDENCE_AUTO_THRESHOLD:
        reasons.append(f"Confidence {conf:.2f} below threshold {_CONFIDENCE_AUTO_THRESHOLD:.2f}")
    if not configured:
        reasons.append(
            f"Department {effective_dept_id} has no active AI employee; routing to authorized human queue"
        )

    requires_human = bool(
        sensitive or identity_hiding or not taluka_valid or conf < _CONFIDENCE_AUTO_THRESHOLD or not configured
    )
    if sensitive or identity_hiding:
        routing_mode = "protected_human_review"
        rule = "POLICY_SENSITIVE_NEVER_AUTO_CLOSE"
    elif not taluka_valid or conf < _CONFIDENCE_AUTO_THRESHOLD or not configured:
        routing_mode = "authorized_human_queue"
        rule = (
            "POLICY_OUT_OF_GEO_SCOPE_REVIEW"
            if not taluka_valid
            else (
                "POLICY_LOW_CONFIDENCE_REVIEW"
                if conf < _CONFIDENCE_AUTO_THRESHOLD
                else "POLICY_UNCONFIGURED_DEPT_HUMAN_QUEUE"
            )
        )
    else:
        routing_mode = "ai_employee_workflow"
        rule = "POLICY_ROUTINE_ELIGIBLE" if auto_allowed else "POLICY_HUMAN_SUPERVISED"

    return PolicyTriageOutput(
        category_id=cat.category_id,
        category_name=cat.category,
        subcategory=cat.subcategory,
        department_id=effective_dept_id,
        department_name=dept.department_name if dept else cat.responsible_department,
        default_assignee=cat.default_assignee,
        taluka_valid=taluka_valid,
        taluka=inp.taluka,
        sla_days=cat.sla_days,
        priority=cat.default_priority,
        sensitive=sensitive,
        identity_hiding=identity_hiding,
        auto_resolution_allowed=auto_allowed,
        configured_ai_employee=configured,
        confidence=conf,
        confidence_band=band,  # type: ignore[arg-type]
        requires_human_review=requires_human,
        policy_gate_reason="; ".join(reasons) or f"Routine policy passed for {cat.category_id}.",
        policy_rule=rule,
        routing_mode=routing_mode,  # type: ignore[arg-type]
        rejected=False,
        legal_liability_determined=False,
        public_location_masked=bool(sensitive or identity_hiding),
    )


def run_case_memory_specialist(
    inp: SpecialistCaseInput,
    triage: PolicyTriageOutput,
    *,
    dataset: CanonicalDatasetSnapshot | None = None,
    embedding_index: list[HistoricalEmbeddingIndexEntry] | None = None,
    embedding_transport: EmbeddingTransport | None = None,
    approved_kb_refs: list[str] | None = None,
    learned_memory_refs: list[str] | None = None,
    live_case_refs: list[str] | None = None,
    top_k: int = 3,
) -> CaseMemoryOutput:
    """Specialist 3: Honest top-k retrieval over the 800 synthetic cases (never mistakes SLA for duration)."""
    assert_tool_allowed("case_memory_agent", "memory.search_historical_cases")
    snap = dataset or load_canonical_dataset()
    if not triage.department_id:
        return CaseMemoryOutput(
            retrieval_mode="unavailable",
            is_vector_retrieval=False,
            honesty_note="No canonical department mapped; historical retrieval skipped.",
            advisory_only=True,
        )

    idx = (
        embedding_index
        if embedding_index is not None
        else load_historical_embedding_index()
    )
    refs, mode = search_historical_grievances_hybrid(
        department_id=triage.department_id,
        query=f"{inp.title} {inp.description[:240]}",
        index_entries=idx,
        transport=embedding_transport,
        category_id=triage.category_id,
        top_k=max(1, min(top_k, 5)),
    )

    hist_by_id = {r.grievance_id: r for r in snap.history}
    citations: list[HistoricalCitation] = []
    for ref in refs:
        raw = hist_by_id.get(ref.grievance_id)
        if raw and (raw.sensitive or raw.identity_hiding):
            continue
        citations.append(
            HistoricalCitation(
                grievance_id=ref.grievance_id,
                department_id=ref.department_id,
                category_id=ref.category_id,
                similarity=round(max(0.0, min(1.0, float(ref.score))), 3),
                status=ref.status,
                resolution_summary=(ref.resolution_summary or "")[:240],
                actual_resolution_days=ref.actual_resolution_days,
                configured_sla_days=raw.sla_days if raw else ref.sla_days,
                source_class="synthetic_history",
                data_origin=raw.data_origin if raw else "SYNTHETIC_DEMO",
            )
        )

    is_vector = mode in {"semantic_vector", "hybrid_semantic_lexical"}
    honesty = (
        f"Dense vector retrieval active ({mode})."
        if is_vector
        else (
            "Dense vector index unavailable; using honest multilingual lexical fallback "
            "over synthetic historical records (NOT vector embeddings)."
        )
    )
    excluded_sens = sum(
        1
        for r in snap.history
        if r.department_id == triage.department_id and (r.sensitive or r.identity_hiding)
    )
    return CaseMemoryOutput(
        retrieval_mode=mode,
        is_vector_retrieval=is_vector,
        honesty_note=honesty,
        top_k_citations=citations,
        approved_kb_refs=list(approved_kb_refs or []),
        learned_memory_refs=list(learned_memory_refs or []),
        live_case_refs=list(live_case_refs or []),
        excluded_sensitive_count=excluded_sens,
        advisory_only=True,
    )


def run_incident_intelligence_specialist(
    inp: SpecialistCaseInput,
    triage: PolicyTriageOutput,
    *,
    now: datetime | None = None,
    has_embeddings: bool = False,
) -> IncidentIntelligenceOutput:
    """Specialist 4: Group genuinely related incidents while keeping every tracking ref distinct."""
    assert_tool_allowed("incident_intelligence_agent", "incident.evaluate_candidate_match")
    ts = now or inp.created_at or datetime.now(UTC)
    dept_code = triage.department_id or "UNMAPPED"
    cat_id = triage.category_id or "UNCLASSIFIED"
    masked = bool(triage.sensitive or triage.identity_hiding)

    source = IncidentReportCandidate(
        case_id=inp.case_id,
        tracking_ref=inp.tracking_ref,
        department_code=dept_code,
        category_id=cat_id,
        title=inp.title,
        description=inp.description,
        locality=None if masked else inp.locality,
        asset_id=inp.asset_id,
        lat=None if masked else inp.latitude,
        lon=None if masked else inp.longitude,
        occurred_at=ts,
        case_due_at=inp.sla_due_at or (ts + timedelta(days=triage.sla_days or 5)),
    )
    root_key = compute_canonical_incident_key(source)

    matched: list[IncidentMatchCandidate] = []
    uncertain: list[IncidentMatchCandidate] = []
    preserved_refs: list[str] = [inp.tracking_ref]

    for raw in inp.candidate_cases:
        cand_id = str(raw.get("case_id") or "")
        cand_ref = str(raw.get("tracking_ref") or cand_id)
        if not cand_id or cand_id == inp.case_id:
            continue
        cand_occurred = raw.get("occurred_at") or ts
        if isinstance(cand_occurred, str):
            cand_occurred = datetime.fromisoformat(cand_occurred.replace("Z", "+00:00"))
        cand = IncidentReportCandidate(
            case_id=cand_id,
            tracking_ref=cand_ref,
            department_code=str(raw.get("department_id") or dept_code),
            category_id=str(raw.get("category_id") or cat_id),
            title=str(raw.get("title") or ""),
            description=str(raw.get("description") or ""),
            locality=None if masked else raw.get("locality"),
            asset_id=raw.get("asset_id"),
            lat=None if masked else raw.get("latitude"),
            lon=None if masked else raw.get("longitude"),
            occurred_at=cand_occurred,
            case_due_at=cand_occurred + timedelta(days=triage.sla_days or 5),
        )
        expl = evaluate_candidate_match(source, cand)
        sem_sim = float(expl.semantic_similarity or 0.0)
        hours_apart = float(expl.time_window_hours)
        locality_match = bool(
            not masked
            and source.locality
            and cand.locality
            and source.locality.strip().lower() == cand.locality.strip().lower()
        )
        asset_conflict = bool(
            source.asset_id and cand.asset_id and source.asset_id.strip() != cand.asset_id.strip()
        )
        struct = 0.0
        if expl.same_department and expl.same_category:
            struct += 0.35
        if expl.asset_match:
            struct += 0.40
        if expl.segment_match or expl.topology_match:
            struct += 0.15
        if locality_match:
            struct += 0.15
        if expl.distance_meters is not None and expl.distance_meters <= 500:
            struct += 0.15
        if hours_apart <= 72:
            struct += 0.10
        struct = min(1.0, struct)
        combined = round(min(1.0, 0.55 * struct + 0.45 * sem_sim), 3)

        if not expl.same_department or not expl.same_category or asset_conflict:
            decision = "UNRELATED"
            reason = "Department, category, or asset identity boundary mismatch."
        elif (expl.asset_match or (locality_match and sem_sim >= 0.35)) and hours_apart <= 72:
            decision = "GROUP_CANDIDATE"
            reason = expl.explanation
        elif expl.requires_review or (combined >= 0.40 and hours_apart <= 120):
            decision = "UNCERTAIN_REVIEW"
            reason = expl.explanation or "Borderline overlap; routed for human duplicate-link confirmation."
        else:
            decision = "UNRELATED"
            reason = expl.explanation or "Insufficient structural, geographic, or semantic overlap."

        item = IncidentMatchCandidate(
            candidate_case_id=cand_id,
            candidate_tracking_ref=cand_ref,
            similarity_score=round(sem_sim, 3),
            structural_score=round(struct, 3),
            combined_score=combined,
            distance_meters=None if masked else expl.distance_meters,
            hours_apart=hours_apart,
            asset_match=expl.asset_match,
            decision=decision,  # type: ignore[arg-type]
            rationale=reason,
        )
        if decision == "GROUP_CANDIDATE":
            matched.append(item)
            if cand_ref not in preserved_refs:
                preserved_refs.append(cand_ref)
        elif decision == "UNCERTAIN_REVIEW":
            uncertain.append(item)
            if cand_ref not in preserved_refs:
                preserved_refs.append(cand_ref)

    return IncidentIntelligenceOutput(
        root_incident_key=root_key,
        matched_candidates=matched,
        uncertain_candidates=uncertain,
        preserved_tracking_refs=preserved_refs,
        silent_merge_prevented=True,
        masked_for_sensitivity=masked,
        requires_human_review=bool(uncertain or masked and bool(matched)),
        retrieval_basis="embedding_plus_geo_time" if has_embeddings else "lexical_plus_geo_time",
    )


def run_predictive_intelligence_specialist(
    inp: SpecialistCaseInput,
    triage: PolicyTriageOutput,
    incident: IncidentIntelligenceOutput | None = None,
    *,
    dataset: CanonicalDatasetSnapshot | None = None,
    now: datetime | None = None,
) -> PredictiveIntelligenceOutput:
    """Specialist 5: Deterministic statistical SLA breach prediction (zero LLM on tick)."""
    assert_tool_allowed("predictive_intelligence_agent", "sla.predict_deadline_risk")
    snap = dataset or load_canonical_dataset()
    ref_now = now or datetime.now(UTC)
    submitted_at = inp.created_at or ref_now
    sla_due = inp.sla_due_at
    if sla_due is None and triage.sla_days is not None:
        sla_due = submitted_at + timedelta(days=triage.sla_days)

    actual_stats = snap.actual_duration_stats(
        category_id=triage.category_id,
        department_id=triage.department_id,
    )
    hist_for_risk = None
    if actual_stats is not None:
        cat_vals = (
            snap.durations_by_category.get(triage.category_id, ())
            if triage.category_id
            else ()
        )
        dept_vals = (
            snap.durations_by_department.get(triage.department_id, ())
            if triage.department_id
            else ()
        )
        raw_days = cat_vals if len(cat_vals) >= 3 else dept_vals
        hist_for_risk = compute_duration_stats(
            [d * 24.0 for d in raw_days],
            source_label=f"mock_grievance_history_actual_duration:{actual_stats.scope_key}",
        )

    pred = predict_sla_deadline_risk(
        submitted_at=submitted_at,
        sla_due_at=sla_due,
        reference_now=ref_now,
        canonical_status=inp.current_status,
        historical_stats=hist_for_risk,
    )
    esc = classify_escalation(
        now=ref_now,
        canonical_status=inp.current_status,
        priority=triage.priority,
        sla_due_at=sla_due,
        critical_ack_due_at=(
            submitted_at + timedelta(hours=4) if triage.priority == "CRITICAL" else None
        ),
        risk_prediction=pred,
    )
    recurrence_count = len(incident.matched_candidates) if incident else 0
    tier = esc[0] if esc else None
    trigger = esc[1] if esc else None

    # Deduplicate alerts deterministically by case + epoch + tier/risk level.
    risk_level = pred.risk_level if pred.risk_level in {"NORMAL", "APPROACHING", "AT_RISK", "OVERDUE"} else "UNKNOWN"
    dedup_key = (
        f"sla-alert:{inp.case_id}:e{inp.epoch}:{tier or risk_level}"
        if (esc is not None or risk_level in {"AT_RISK", "APPROACHING", "OVERDUE"})
        else None
    )
    already_sent = dedup_key is not None and dedup_key in set(inp.prior_alert_keys)
    should_alert = bool(dedup_key and not already_sent)

    return PredictiveIntelligenceOutput(
        risk_level=risk_level,  # type: ignore[arg-type]
        escalation_tier=tier,
        trigger_kind=trigger,
        is_ml_model=False,
        uses_llm=False,
        actual_sample_size=actual_stats.sample_size if actual_stats else 0,
        actual_median_resolution_days=actual_stats.median_days if actual_stats else None,
        actual_p90_resolution_days=actual_stats.p90_days if actual_stats else None,
        historical_breach_rate=actual_stats.historical_breach_rate if actual_stats else None,
        configured_sla_days=triage.sla_days,
        case_age_hours=pred.case_age_hours,
        remaining_hours=pred.remaining_hours,
        active_workload=inp.active_department_workload,
        recurrence_count=recurrence_count,
        should_alert=should_alert,
        alert_dedup_key=dedup_key,
        explanation=(
            f"{pred.explanation} (Demo SLA baseline; recurrence={recurrence_count}, "
            f"dept_workload={inp.active_department_workload}, deduped={already_sent})."
        ),
    )


def run_action_coordination_specialist(
    inp: SpecialistCaseInput,
    triage: PolicyTriageOutput,
    *,
    dataset: CanonicalDatasetSnapshot | None = None,
    digital_store: InMemoryDigitalRecordStore | None = None,
    now: datetime | None = None,
) -> ActionCoordinationOutput:
    """Specialist 6: Safe local action execution; blocks placeholder contacts & keeps n8n disabled."""
    assert_tool_allowed("action_coordination_agent", "action.execute_local_safe_adapter")
    snap = dataset or load_canonical_dataset()
    ts = now or datetime.now(UTC)

    if not triage.department_id:
        return ActionCoordinationOutput(
            action_status="BLOCKED_MISSING_POLICY",
            responsible_department_id=None,
            responsible_party="Unmapped Human Review Queue",
            delivery_mode="human_queue_only",
            external_send_executed=False,
            n8n_deferred=True,
            receipts=[{"kind": "policy_hold", "reason": "No canonical department ID mapped."}],
        )

    dept = snap.get_department(triage.department_id)
    blocked_placeholder = bool(
        dept
        and (
            snap.is_placeholder_email(dept.contact_email_demo)
            or snap.is_mock_webhook(dept.mock_webhook_id)
        )
    )
    mock_webhook_id = dept.mock_webhook_id if dept else None
    party = (
        f"{dept.department_name} ({triage.default_assignee or 'Human Queue'})"
        if dept
        else (triage.default_assignee or "Authorized Human Queue")
    )
    wo_id = f"wo-local-{inp.tracking_ref}-e{inp.epoch}"
    wait_deadline = ts + timedelta(hours=24 if triage.priority == "CRITICAL" else 72)

    if not triage.configured_ai_employee or triage.routing_mode in {
        "authorized_human_queue",
        "protected_human_review",
    }:
        return ActionCoordinationOutput(
            action_status="ROUTED_HUMAN_QUEUE",
            responsible_department_id=triage.department_id,
            responsible_party=party,
            work_order_id=wo_id,
            mock_webhook_id=mock_webhook_id,
            delivery_mode="human_queue_only",
            external_send_executed=False,
            n8n_deferred=True,
            blocked_placeholder_target=blocked_placeholder,
            durable_wait_deadline=wait_deadline,
            receipts=[
                {
                    "kind": "human_queue_route",
                    "work_order_id": wo_id,
                    "routing_mode": triage.routing_mode,
                    "external_send_blocked": True,
                    "n8n_status": "deferred_disabled",
                    "recorded_at": ts.isoformat(),
                }
            ],
        )

    # Safe routine digital action (when configured and explicitly non-physical)
    if (
        triage.auto_resolution_allowed
        and not inp.is_physical_work
        and inp.target_record_id
        and inp.digital_correction_field
        and inp.digital_correction_value is not None
        and digital_store is not None
    ):
        assert_tool_allowed("action_coordination_agent", "action.execute_digital_correction")
        entry = digital_store.apply_correction(
            case_id=inp.case_id,
            target_record_id=inp.target_record_id,
            field_name=inp.digital_correction_field,
            new_value=inp.digital_correction_value,
        )
        return ActionCoordinationOutput(
            action_status="DIGITAL_CORRECTION_EXECUTED",
            responsible_department_id=triage.department_id,
            responsible_party=party,
            work_order_id=wo_id,
            mock_webhook_id=mock_webhook_id,
            delivery_mode="local_safe_adapter",
            external_send_executed=False,
            n8n_deferred=True,
            blocked_placeholder_target=blocked_placeholder,
            durable_wait_deadline=None,
            receipts=[
                {
                    "kind": "digital_correction_receipt",
                    "receipt_ref": entry["receipt_ref"],
                    "target_record_id": inp.target_record_id,
                    "field_name": inp.digital_correction_field,
                    "recorded_at": ts.isoformat(),
                }
            ],
        )

    return ActionCoordinationOutput(
        action_status="AWAITING_REPLY" if inp.is_physical_work else "WORK_ORDER_CREATED",
        responsible_department_id=triage.department_id,
        responsible_party=party,
        work_order_id=wo_id,
        mock_webhook_id=mock_webhook_id,
        delivery_mode="local_safe_adapter",
        external_send_executed=False,
        n8n_deferred=True,
        blocked_placeholder_target=blocked_placeholder,
        durable_wait_deadline=wait_deadline,
        receipts=[
            {
                "kind": "local_work_order_created",
                "work_order_id": wo_id,
                "mock_webhook_id": mock_webhook_id,
                "placeholder_contact_blocked": blocked_placeholder,
                "external_send_executed": False,
                "n8n_status": "deferred_disabled",
                "recorded_at": ts.isoformat(),
            }
        ],
    )


def _classify_reply(inp: SpecialistCaseInput) -> tuple[ReplyClassification, bool]:
    text = (inp.inbound_reply_text or "").strip()
    if not text:
        return ("no_reply", False)
    if inp.inbound_reply_epoch is not None and inp.inbound_reply_epoch < inp.epoch:
        return ("late_reply_stale_epoch", False)
    guard = inspect_untrusted_text(text)
    if not guard.allowed:
        return ("prompt_injection_blocked", True)
    if _AUTO_REPLY_RE.search(text):
        return ("auto_reply", False)
    if _DENIAL_RE.search(text):
        return ("contradiction_or_denial", False)
    if _OFF_TOPIC_RE.search(text):
        return ("unrelated_or_off_topic", False)
    if (
        inp.inbound_evidence_provenance_verified
        and inp.inbound_evidence_relevant
        and inp.inbound_evidence_sufficient
        and inp.inbound_evidence_type != "text_claim_only"
        and inp.inbound_evidence_type != "none"
    ):
        return ("verified_proof", False)
    if _ETA_RE.search(text):
        return ("eta_update", False)
    if _PROGRESS_RE.search(text):
        return ("work_in_progress", False)
    if _CLAIM_COMPLETION_RE.search(text):
        return ("claimed_completion", False)
    if _ACK_RE.search(text):
        return ("acknowledgment", False)
    return ("unrelated_or_off_topic", False)


def run_evidence_verification_specialist(
    inp: SpecialistCaseInput,
    triage: PolicyTriageOutput,
    action: ActionCoordinationOutput,
    *,
    digital_store: InMemoryDigitalRecordStore | None = None,
    decision_engine: CanonicalDecisionEngine | None = None,
    dispute_service: V4DisputeAndReopenService | None = None,
    now: datetime | None = None,
) -> EvidenceVerificationOutput:
    """Specialist 7: Independent evidence, read-back, rule gate, and dispute-reopen verifier."""
    assert_tool_allowed("evidence_verification_agent", "evidence.inspect_untrusted_reply")
    assert_tool_allowed("evidence_verification_agent", "evidence.evaluate_r00_r10_rules")
    ts = now or datetime.now(UTC)

    # 1. Citizen dispute on an already-resolved case triggers automatic reopen via A09 service.
    if inp.citizen_feedback == "disputed" and inp.current_status.upper() in {"RESOLVED", "CLOSED"}:
        assert_tool_allowed("evidence_verification_agent", "evidence.process_citizen_dispute_reopen")
        if dispute_service is None:
            return EvidenceVerificationOutput(
                evidence_type=inp.inbound_evidence_type,
                evidence_relevant=True,
                evidence_provenance_verified=False,
                evidence_sufficient=False,
                reply_classification="contradiction_or_denial",
                requires_human_review=True,
                can_auto_resolve_digital=False,
                controlling_rule_id="R06_DISPUTE_REOPEN",
                blocker_codes=["DISPUTE_SERVICE_NOT_INJECTED"],
                decision_outcome="HELD_FOR_HUMAN_REVIEW",
                dispute_reopened=False,
                new_epoch=inp.epoch,
                rationale=(
                    "No authoritative dispute/reopen service injected; refusing silent "
                    "in-memory fallback."
                ),
            )
        reopen_svc = dispute_service
        res_id = inp.current_resolution_id or f"res-{inp.case_id}-e{inp.epoch}"
        claimed_res = inp.claimed_resolution_id or res_id
        if inp.case_id not in getattr(reopen_svc, "_cases", {}):
            reopen_svc.register_case(
                DisputeCaseSnapshot(
                    case_id=inp.case_id,
                    citizen_owner_id=inp.citizen_user_id,
                    department_id=triage.department_id or "UNMAPPED",
                    area_id=triage.taluka or "Nanded",
                    status=inp.current_status.upper(),
                    current_epoch=inp.epoch,
                    current_resolution_id=res_id,
                    original_created_at=inp.created_at or ts,
                    owner_id=inp.owner_id,
                )
            )
        reopen_res = reopen_svc.submit_or_replay_dispute(
            DisputeSubmissionCommand(
                dispute_id=f"dsp-{inp.case_id}-e{inp.epoch}",
                idempotency_key=f"dsp-idem-{inp.case_id}-e{inp.epoch}-{hashlib.sha256((inp.feedback_reason or '').encode()).hexdigest()[:8]}",
                actor_citizen_id=inp.citizen_user_id,
                case_id=inp.case_id,
                claimed_resolution_id=claimed_res,
                claimed_epoch=inp.epoch,
                policy_profile=inp.policy_profile,
                reason=inp.feedback_reason or "Citizen reported the issue is not resolved.",
                verified_failed_repair=True,
            )
        )
        return EvidenceVerificationOutput(
            evidence_type=inp.inbound_evidence_type,
            evidence_relevant=True,
            evidence_provenance_verified=True,
            evidence_sufficient=False,
            reply_classification="contradiction_or_denial",
            requires_human_review=True,
            can_auto_resolve_digital=False,
            controlling_rule_id="R06_DISPUTE_REOPEN",
            blocker_codes=["CITIZEN_DISPUTED_RESOLUTION"],
            decision_outcome="REOPENED_BY_DISPUTE" if reopen_res.reopen_applied else "HELD_FOR_HUMAN_REVIEW",
            dispute_reopened=reopen_res.reopen_applied,
            new_epoch=reopen_res.new_epoch,
            rationale=(
                f"Citizen disputed the resolution. Case status is {reopen_res.resulting_case_status} "
                f"(cycle {reopen_res.new_epoch})."
            ),
        )

    # 2. Classify inbound reply and block prompt injections / stale epoch / off-topic noise.
    reply_kind, injection_blocked = _classify_reply(inp)
    if injection_blocked:
        return EvidenceVerificationOutput(
            evidence_type=inp.inbound_evidence_type,
            evidence_relevant=False,
            evidence_provenance_verified=False,
            evidence_sufficient=False,
            reply_classification="prompt_injection_blocked",
            injection_blocked=True,
            requires_human_review=True,
            controlling_rule_id="SEC_PROMPT_INJECTION",
            blocker_codes=["PROMPT_INJECTION_BLOCKED"],
            decision_outcome="BLOCKED_PROMPT_INJECTION",
            new_epoch=inp.epoch,
            rationale="Inbound reply contained prompt-injection directives and was blocked from advancing state.",
        )

    if reply_kind == "late_reply_stale_epoch":
        return EvidenceVerificationOutput(
            evidence_type=inp.inbound_evidence_type,
            evidence_relevant=False,
            evidence_provenance_verified=False,
            evidence_sufficient=False,
            reply_classification=reply_kind,
            requires_human_review=True,
            controlling_rule_id="R00",
            blocker_codes=["STALE_REPLY_EPOCH"],
            decision_outcome="REJECTED_STALE_EPOCH",
            new_epoch=inp.epoch,
            rationale="Inbound reply targets an older workflow epoch; preserved for review without mutating current state.",
        )

    # 3. Sensitive / identity-hiding cases NEVER auto-resolve under any condition.
    if triage.sensitive or triage.identity_hiding:
        return EvidenceVerificationOutput(
            evidence_type=inp.inbound_evidence_type,
            evidence_relevant=inp.inbound_evidence_relevant,
            evidence_provenance_verified=inp.inbound_evidence_provenance_verified,
            evidence_sufficient=False,
            reply_classification=reply_kind,
            requires_human_review=True,
            controlling_rule_id="R01",
            blocker_codes=["RISK_HUMAN_QUEUE_REQUIRED"],
            decision_outcome="HELD_FOR_HUMAN_REVIEW",
            new_epoch=inp.epoch,
            rationale="Sensitive or identity-hiding grievance MUST remain under human review and cannot be auto-closed.",
        )

    # 4. Feedback ties, contradictions, late feedback, or no-response escalate honestly.
    if (
        inp.feedback_tie_or_conflict
        or inp.feedback_late
        or inp.citizen_feedback == "no_response"
        or reply_kind in {"contradiction_or_denial", "unrelated_or_off_topic"}
    ):
        codes = []
        if inp.feedback_tie_or_conflict:
            codes.append("FEEDBACK_TIE_CONFLICT")
        if inp.feedback_late:
            codes.append("FEEDBACK_LATE")
        if inp.citizen_feedback == "no_response":
            codes.append("CITIZEN_NO_RESPONSE")
        if reply_kind == "contradiction_or_denial":
            codes.append("LOCALIZED_DENIAL_OR_CONTRADICTION")
        if reply_kind == "unrelated_or_off_topic":
            codes.append("UNRELATED_REPLY")
        return EvidenceVerificationOutput(
            evidence_type=inp.inbound_evidence_type,
            evidence_relevant=inp.inbound_evidence_relevant,
            evidence_provenance_verified=inp.inbound_evidence_provenance_verified,
            evidence_sufficient=False,
            reply_classification=reply_kind,
            requires_human_review=True,
            controlling_rule_id="R07" if inp.citizen_feedback == "no_response" else "R06",
            blocker_codes=codes,
            decision_outcome="ESCALATED_UNVERIFIED",
            new_epoch=inp.epoch,
            rationale="Conflicting, late, missing, denied, or unrelated evidence escalated to human review.",
        )

    # 5. Evaluate canonical R00-R10 engine for policy-eligible routine digital resolution.
    if digital_store is None or decision_engine is None:
        if (
            triage.auto_resolution_allowed
            and not inp.is_physical_work
            and not triage.requires_human_review
            and action.action_status == "DIGITAL_CORRECTION_EXECUTED"
        ):
            return EvidenceVerificationOutput(
                evidence_type="digital_readback",
                evidence_relevant=True,
                evidence_provenance_verified=False,
                evidence_sufficient=False,
                reply_classification=reply_kind,
                requires_human_review=True,
                digital_readback_verified=False,
                controlling_rule_id="R08",
                blocker_codes=["AUTHORITATIVE_DECISION_PORT_UNAVAILABLE"],
                decision_outcome="HELD_FOR_HUMAN_REVIEW",
                new_epoch=inp.epoch,
                rationale=(
                    "No authoritative decision/read-back port injected; refusing silent "
                    "in-memory fallback."
                ),
            )
    store = digital_store
    engine = decision_engine
    can_attempt_digital = bool(
        store is not None
        and engine is not None
        and triage.auto_resolution_allowed
        and not inp.is_physical_work
        and not triage.requires_human_review
        and action.action_status == "DIGITAL_CORRECTION_EXECUTED"
        and inp.target_record_id
        and inp.digital_correction_field
        and inp.digital_correction_value is not None
    )

    if can_attempt_digital:
        assert_tool_allowed("evidence_verification_agent", "evidence.verify_digital_readback")
        readback = store.read_back(
            target_record_id=inp.target_record_id,  # type: ignore[arg-type]
            field_name=inp.digital_correction_field,  # type: ignore[arg-type]
        )
        matched = readback == inp.digital_correction_value
        eval_input = DecisionEvaluationInput(
            case_id=inp.case_id,
            packet_id=f"pkt-{inp.case_id}-e{inp.epoch}",
            expected_epoch=inp.epoch,
            current_epoch=inp.epoch,
            department_id=triage.department_id or "UNMAPPED",
            expected_department_id=triage.department_id,
            is_sensitive=triage.sensitive,
            identity_hiding=triage.identity_hiding,
            is_physical_work=False,
            auto_resolution_allowed=True,
            model_confidence=triage.confidence,
            owner_id=inp.owner_id or action.responsible_party,
        )
        preview = engine.preview(eval_input)
        if matched and preview.can_auto_resolve_digital:
            commit_res = engine.commit(
                DecisionCommitRequest(
                    idempotency_key=f"dec-dig-{inp.case_id}-e{inp.epoch}",
                    actor_id="AI_SYSTEM",
                    actor_kind="AI_SYSTEM",
                    rationale="Routine digital correction verified via independent read-back.",
                    digital_correction=DigitalCorrectionPayload(
                        target_record_id=inp.target_record_id,  # type: ignore[arg-type]
                        field_name=inp.digital_correction_field,  # type: ignore[arg-type]
                        new_value=inp.digital_correction_value,  # type: ignore[arg-type]
                    ),
                ),
                eval_input,
            )
            rb_verified = bool(commit_res.digital_readback_verified)
            if rb_verified:
                return EvidenceVerificationOutput(
                    evidence_type="digital_readback",
                    evidence_relevant=True,
                    evidence_provenance_verified=True,
                    evidence_sufficient=True,
                    reply_classification="verified_proof",
                    requires_human_review=False,
                    digital_readback_verified=True,
                    digital_readback_receipt=(
                        commit_res.digital_effect_receipt.receipt_ref
                        if commit_res.digital_effect_receipt
                        else None
                    ),
                    can_auto_resolve_digital=True,
                    controlling_rule_id="R08",
                    blocker_codes=[],
                    decision_outcome="AUTO_RESOLVED_DIGITAL",
                    new_epoch=inp.epoch,
                    rationale=(
                        "Policy-eligible routine digital action verified via independent read-back "
                        "and committed through CanonicalDecisionEngine (R08)."
                    ),
                )
        return EvidenceVerificationOutput(
            evidence_type="digital_readback",
            evidence_relevant=True,
            evidence_provenance_verified=False,
            evidence_sufficient=False,
            reply_classification=reply_kind,
            requires_human_review=True,
            digital_readback_verified=False,
            controlling_rule_id="R08",
            blocker_codes=["DIGITAL_READBACK_MISMATCH"],
            decision_outcome="HELD_FOR_HUMAN_REVIEW",
            new_epoch=inp.epoch,
            rationale="Digital read-back failed to match expected value; held for human review.",
        )

    # 6. Physical work requires verified proof + human review (claims alone NEVER suffice).
    if inp.is_physical_work or reply_kind in {"claimed_completion", "acknowledgment", "eta_update", "work_in_progress"}:
        sufficient = bool(
            inp.inbound_evidence_provenance_verified
            and inp.inbound_evidence_relevant
            and inp.inbound_evidence_sufficient
            and inp.inbound_evidence_type not in {"none", "text_claim_only"}
        )
        return EvidenceVerificationOutput(
            evidence_type=inp.inbound_evidence_type,
            evidence_relevant=inp.inbound_evidence_relevant,
            evidence_provenance_verified=inp.inbound_evidence_provenance_verified,
            evidence_sufficient=sufficient,
            reply_classification=reply_kind,
            requires_human_review=True,
            controlling_rule_id="R03",
            blocker_codes=([] if sufficient else ["PROOF_PENDING_OR_UNVERIFIED"]),
            decision_outcome="AWAITING_CITIZEN_FEEDBACK" if sufficient else "HELD_FOR_PROOF",
            new_epoch=inp.epoch,
            rationale=(
                "Verified physical evidence recorded; awaiting citizen confirmation/officer review."
                if sufficient
                else "Completion claim, acknowledgment, or ETA alone is not verified proof."
            ),
        )

    return EvidenceVerificationOutput(
        evidence_type=inp.inbound_evidence_type,
        evidence_relevant=inp.inbound_evidence_relevant,
        evidence_provenance_verified=inp.inbound_evidence_provenance_verified,
        evidence_sufficient=False,
        reply_classification=reply_kind,
        requires_human_review=True,
        controlling_rule_id="R02",
        blocker_codes=["HUMAN_REVIEW_REQUIRED"],
        decision_outcome="HELD_FOR_HUMAN_REVIEW",
        new_epoch=inp.epoch,
        rationale="Case held for authorized human verification.",
    )
