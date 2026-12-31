"""Single durable case-level LangGraph workflow orchestrating all 7 specialists.

Graph topology (no duplicate state machine):
    intake_agent
        --(unconfirmed)--> END (awaits citizen confirmation)
        --(confirmed)----> policy_triage_agent
                              --(parallel read-only fan-out)-->
                                  [case_memory_agent, incident_intelligence_agent, predictive_intelligence_agent]
                              --(join)-->
                                  action_coordination_agent
                                      --> evidence_verification_agent
                                          --> END

Uses LangGraph `StateGraph` with typed shared state, persisted checkpoints (pluggable
checkpointer, defaulting to `MemorySaver` for isolated local runs), explicit handoff
receipts, and `AI_SYSTEM` audit records (zero hidden chain-of-thought).
"""

from __future__ import annotations

import operator
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.features.department_ai.embedding_client import EmbeddingTransport
from app.features.department_ai.historical_case_retrieval import HistoricalEmbeddingIndexEntry
from app.features.specialists.adapters import (
    run_action_coordination_specialist,
    run_case_memory_specialist,
    run_evidence_verification_specialist,
    run_incident_intelligence_specialist,
    run_intake_specialist,
    run_policy_triage_specialist,
    run_predictive_intelligence_specialist,
)
from app.features.specialists.canonical_data import CanonicalDatasetSnapshot, load_canonical_dataset
from app.features.specialists.registry import get_specialist_definition
from app.features.specialists.schemas import (
    ActionCoordinationOutput,
    AiSystemAuditRecord,
    CaseMemoryOutput,
    EvidenceVerificationOutput,
    IncidentIntelligenceOutput,
    IntakeHandoffOutput,
    PolicyTriageOutput,
    PredictiveIntelligenceOutput,
    SpecialistCaseInput,
    SpecialistCaseWorkflowResult,
    SpecialistHandoffReceipt,
    SpecialistId,
)
from app.features.v4_decisions import CanonicalDecisionEngine, InMemoryDigitalRecordStore
from app.services.v4_dispute_reopen import V4DisputeAndReopenService


class SpecialistWorkflowState(TypedDict, total=False):
    """Typed shared per-case state flowing through the single LangGraph workflow."""

    case_input: dict[str, Any]
    intake: dict[str, Any]
    policy_triage: dict[str, Any]
    case_memory: dict[str, Any]
    incident_intelligence: dict[str, Any]
    predictive_intelligence: dict[str, Any]
    action_coordination: dict[str, Any]
    evidence_verification: dict[str, Any]
    handoff_receipts: Annotated[list[dict[str, Any]], operator.add]
    ai_system_audits: Annotated[list[dict[str, Any]], operator.add]
    parallel_branches_executed: Annotated[list[str], operator.add]
    memory_proposals_rejected: Annotated[list[str], operator.add]
    final_status: str


def _emit_receipt_and_audit(
    *,
    specialist_id: SpecialistId,
    started_at: datetime,
    status: str,
    confidence: float,
    summary: str,
    policy_gate: str,
    tools_invoked: list[str],
    source_ids: list[str],
    next_handoff: SpecialistId | str,
    model_label: str = "deterministic-policy-v1",
    fallback_mode: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    finished_at = datetime.now(UTC)
    defn = get_specialist_definition(specialist_id)
    receipt = SpecialistHandoffReceipt(
        receipt_id=f"rcpt-{specialist_id}-{uuid.uuid4().hex[:10]}",
        specialist_id=specialist_id,
        display_name=defn.display_name,
        station_id=defn.station_id,
        status=status,  # type: ignore[arg-type]
        started_at=started_at,
        finished_at=finished_at,
        confidence=max(0.0, min(1.0, confidence)),
        summary=summary[:500],
        tools_invoked=tools_invoked,
        source_ids=source_ids,
        policy_gate=policy_gate,
        fallback_mode=fallback_mode,
        next_handoff=next_handoff,  # type: ignore[arg-type]
    )
    audit = AiSystemAuditRecord(
        actor="AI_SYSTEM",
        model=model_label,
        confidence=max(0.0, min(1.0, confidence)),
        timestamp=finished_at,
        reasoning=summary[:500],
        specialist_id=specialist_id,
        policy_rule=policy_gate,
        source_ids=source_ids,
        tool_calls=tools_invoked,
        db_actor_kind="agent" if defn.uses_llm_on_tick else "system",
    )
    return receipt.model_dump(mode="json"), audit.model_dump(mode="json")


def build_specialist_workflow_graph(
    *,
    dataset: CanonicalDatasetSnapshot | None = None,
    embedding_index: list[HistoricalEmbeddingIndexEntry] | None = None,
    embedding_transport: EmbeddingTransport | None = None,
    digital_store: InMemoryDigitalRecordStore | None = None,
    decision_engine: CanonicalDecisionEngine | None = None,
    dispute_service: V4DisputeAndReopenService | None = None,
    checkpointer: Any | None = None,
    now_override: datetime | None = None,
) -> Any:
    """Compile the single case-level 7-specialist LangGraph workflow with checkpoints.

    NOTE: This builder is NOT registered as a parallel worker handler (`specialist-v1`).
    Live execution stays owned by the existing pinned V4 pipeline in `workflow_worker.py`.
    Production callers must inject authoritative DB-backed ports (no silent in-memory fallbacks).
    """
    snap = dataset or load_canonical_dataset()
    d_store = digital_store
    d_engine = decision_engine
    disputes = dispute_service

    def intake_node(state: SpecialistWorkflowState) -> dict[str, Any]:
        started = datetime.now(UTC)
        inp = SpecialistCaseInput.model_validate(state["case_input"])
        out = run_intake_specialist(inp)
        rcpt, audit = _emit_receipt_and_audit(
            specialist_id="intake_agent",
            started_at=started,
            status="COMPLETED" if out.ready_for_triage else "HELD_FOR_REVIEW",
            confidence=inp.triage_confidence,
            summary=(
                f"Citizen-confirmed {out.preferred_language} {out.intake_channel} draft ready."
                if out.ready_for_triage
                else "Awaiting explicit citizen confirmation before submission."
            ),
            policy_gate="INTAKE_CITIZEN_CONFIRMATION_GATE",
            tools_invoked=["sahayak.request_citizen_confirmation"],
            source_ids=[inp.tracking_ref],
            next_handoff="policy_triage_agent" if out.ready_for_triage else "END",
            model_label="sahayak-intake-adapter-v1",
        )
        return {
            "intake": out.model_dump(mode="json"),
            "handoff_receipts": [rcpt],
            "ai_system_audits": [audit],
            "final_status": "AWAITING_CITIZEN_CONFIRMATION" if not out.ready_for_triage else "IN_TRIAGE",
        }

    def route_after_intake(state: SpecialistWorkflowState) -> str:
        intake = state.get("intake") or {}
        return "policy_triage_agent" if intake.get("ready_for_triage") else END

    def policy_triage_node(state: SpecialistWorkflowState) -> dict[str, Any]:
        started = datetime.now(UTC)
        inp = SpecialistCaseInput.model_validate(state["case_input"])
        out = run_policy_triage_specialist(inp, dataset=snap)
        rcpt, audit = _emit_receipt_and_audit(
            specialist_id="policy_triage_agent",
            started_at=started,
            status="HELD_FOR_REVIEW" if out.requires_human_review else "COMPLETED",
            confidence=out.confidence,
            summary=out.policy_gate_reason,
            policy_gate=out.policy_rule,
            tools_invoked=[
                "policy.lookup_category_master",
                "policy.lookup_department_directory",
                "policy.validate_nanded_taluka",
            ],
            source_ids=[x for x in (out.category_id, out.department_id) if x],
            next_handoff="case_memory_agent",
        )
        return {
            "policy_triage": out.model_dump(mode="json"),
            "handoff_receipts": [rcpt],
            "ai_system_audits": [audit],
        }

    def parallel_intelligence_fanout_node(state: SpecialistWorkflowState) -> dict[str, Any]:
        """Run independent read-only retrieval, incident, and SLA checks in parallel safely."""
        inp = SpecialistCaseInput.model_validate(state["case_input"])
        triage = PolicyTriageOutput.model_validate(state["policy_triage"])
        started_mem = datetime.now(UTC)
        started_inc = datetime.now(UTC)
        started_pred = datetime.now(UTC)

        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="loksuno-spec") as pool:
            f_mem = pool.submit(
                run_case_memory_specialist,
                inp,
                triage,
                dataset=snap,
                embedding_index=embedding_index,
                embedding_transport=embedding_transport,
            )
            f_inc = pool.submit(
                run_incident_intelligence_specialist,
                inp,
                triage,
                now=now_override,
                has_embeddings=bool(embedding_index),
            )
            f_pred = pool.submit(
                run_predictive_intelligence_specialist,
                inp,
                triage,
                None,
                dataset=snap,
                now=now_override,
            )
            mem_out = f_mem.result()
            inc_out = f_inc.result()
            pred_out = f_pred.result()

        # Enrich recurrence count deterministically post-join without any extra LLM call.
        if inc_out.matched_candidates:
            pred_out = pred_out.model_copy(
                update={"recurrence_count": len(inc_out.matched_candidates)}
            )

        mem_rcpt, mem_audit = _emit_receipt_and_audit(
            specialist_id="case_memory_agent",
            started_at=started_mem,
            status="COMPLETED" if mem_out.is_vector_retrieval else "DEGRADED",
            confidence=triage.confidence,
            summary=f"{mem_out.honesty_note} Citations={len(mem_out.top_k_citations)}.",
            policy_gate="MEMORY_ADVISORY_ONLY",
            tools_invoked=["memory.search_historical_cases"],
            source_ids=[c.grievance_id for c in mem_out.top_k_citations],
            next_handoff="action_coordination_agent",
            fallback_mode=None if mem_out.is_vector_retrieval else mem_out.retrieval_mode,
        )
        inc_rcpt, inc_audit = _emit_receipt_and_audit(
            specialist_id="incident_intelligence_agent",
            started_at=started_inc,
            status="HELD_FOR_REVIEW" if inc_out.requires_human_review else "COMPLETED",
            confidence=triage.confidence,
            summary=(
                f"Matched={len(inc_out.matched_candidates)}, "
                f"Uncertain={len(inc_out.uncertain_candidates)}, "
                f"PreservedRefs={len(inc_out.preserved_tracking_refs)}, "
                f"Masked={inc_out.masked_for_sensitivity}."
            ),
            policy_gate="INCIDENT_ZERO_SILENT_MERGE",
            tools_invoked=["incident.evaluate_candidate_match"],
            source_ids=list(inc_out.preserved_tracking_refs),
            next_handoff="action_coordination_agent",
        )
        pred_rcpt, pred_audit = _emit_receipt_and_audit(
            specialist_id="predictive_intelligence_agent",
            started_at=started_pred,
            status="COMPLETED",
            confidence=0.90 if pred_out.actual_sample_size >= 3 else 0.60,
            summary=pred_out.explanation[:480],
            policy_gate=f"SLA_RISK_{pred_out.risk_level}",
            tools_invoked=["sla.compute_actual_duration_stats", "sla.predict_deadline_risk"],
            source_ids=[x for x in (pred_out.alert_dedup_key,) if x],
            next_handoff="action_coordination_agent",
        )

        return {
            "case_memory": mem_out.model_dump(mode="json"),
            "incident_intelligence": inc_out.model_dump(mode="json"),
            "predictive_intelligence": pred_out.model_dump(mode="json"),
            "handoff_receipts": [mem_rcpt, inc_rcpt, pred_rcpt],
            "ai_system_audits": [mem_audit, inc_audit, pred_audit],
            "parallel_branches_executed": [
                "case_memory_agent",
                "incident_intelligence_agent",
                "predictive_intelligence_agent",
            ],
        }

    def action_coordination_node(state: SpecialistWorkflowState) -> dict[str, Any]:
        started = datetime.now(UTC)
        inp = SpecialistCaseInput.model_validate(state["case_input"])
        triage = PolicyTriageOutput.model_validate(state["policy_triage"])
        out = run_action_coordination_specialist(
            inp,
            triage,
            dataset=snap,
            digital_store=d_store,
            now=now_override,
        )
        rcpt, audit = _emit_receipt_and_audit(
            specialist_id="action_coordination_agent",
            started_at=started,
            status=(
                "BLOCKED"
                if out.action_status == "BLOCKED_MISSING_POLICY"
                else "COMPLETED"
            ),
            confidence=triage.confidence,
            summary=(
                f"Action={out.action_status}, Party={out.responsible_party}, "
                f"ExternalSend={out.external_send_executed}, N8nDeferred={out.n8n_deferred}."
            ),
            policy_gate="ACTION_SAFE_LOCAL_ADAPTER",
            tools_invoked=[
                "action.execute_local_safe_adapter"
                if out.action_status != "ROUTED_HUMAN_QUEUE"
                else "action.route_human_queue"
            ],
            source_ids=[x for x in (out.work_order_id, out.mock_webhook_id) if x],
            next_handoff="evidence_verification_agent",
        )
        return {
            "action_coordination": out.model_dump(mode="json"),
            "handoff_receipts": [rcpt],
            "ai_system_audits": [audit],
        }

    def evidence_verification_node(state: SpecialistWorkflowState) -> dict[str, Any]:
        started = datetime.now(UTC)
        inp = SpecialistCaseInput.model_validate(state["case_input"])
        triage = PolicyTriageOutput.model_validate(state["policy_triage"])
        action = ActionCoordinationOutput.model_validate(state["action_coordination"])
        out = run_evidence_verification_specialist(
            inp,
            triage,
            action,
            digital_store=d_store,
            decision_engine=d_engine,
            dispute_service=disputes,
            now=now_override,
        )
        rcpt, audit = _emit_receipt_and_audit(
            specialist_id="evidence_verification_agent",
            started_at=started,
            status=(
                "BLOCKED"
                if out.injection_blocked
                else ("HELD_FOR_REVIEW" if out.requires_human_review else "COMPLETED")
            ),
            confidence=1.0 if out.digital_readback_verified else triage.confidence,
            summary=out.rationale,
            policy_gate=out.controlling_rule_id,
            tools_invoked=[
                "evidence.inspect_untrusted_reply",
                "evidence.evaluate_r00_r10_rules",
            ],
            source_ids=[x for x in (out.digital_readback_receipt, inp.tracking_ref) if x],
            next_handoff="END",
        )
        return {
            "evidence_verification": out.model_dump(mode="json"),
            "handoff_receipts": [rcpt],
            "ai_system_audits": [audit],
            "final_status": out.decision_outcome,
        }

    graph = StateGraph(SpecialistWorkflowState)
    graph.add_node("intake_agent", intake_node)
    graph.add_node("policy_triage_agent", policy_triage_node)
    graph.add_node("parallel_intelligence_fanout", parallel_intelligence_fanout_node)
    graph.add_node("action_coordination_agent", action_coordination_node)
    graph.add_node("evidence_verification_agent", evidence_verification_node)

    graph.add_edge(START, "intake_agent")
    graph.add_conditional_edges(
        "intake_agent",
        route_after_intake,
        {"policy_triage_agent": "policy_triage_agent", END: END},
    )
    graph.add_edge("policy_triage_agent", "parallel_intelligence_fanout")
    graph.add_edge("parallel_intelligence_fanout", "action_coordination_agent")
    graph.add_edge("action_coordination_agent", "evidence_verification_agent")
    graph.add_edge("evidence_verification_agent", END)

    return graph.compile(checkpointer=checkpointer or MemorySaver())


def run_specialist_case_workflow(
    case_input: SpecialistCaseInput,
    *,
    compiled_graph: Any | None = None,
    thread_id: str | None = None,
    **builder_kwargs: Any,
) -> SpecialistCaseWorkflowResult:
    """Execute the single LangGraph specialist workflow and return a validated result."""
    app = compiled_graph or build_specialist_workflow_graph(**builder_kwargs)
    effective_thread = thread_id or f"{case_input.case_id}:e{case_input.epoch}"
    config = {"configurable": {"thread_id": effective_thread}}
    final_state = app.invoke(
        {"case_input": case_input.model_dump(mode="json")},
        config=config,
    )
    ckpt = app.get_state(config)
    ckpt_id = str(getattr(ckpt, "config", {}).get("configurable", {}).get("checkpoint_id") or effective_thread)
    ev_out = (
        EvidenceVerificationOutput.model_validate(final_state["evidence_verification"])
        if "evidence_verification" in final_state
        else None
    )
    return SpecialistCaseWorkflowResult(
        case_id=case_input.case_id,
        tracking_ref=case_input.tracking_ref,
        epoch=ev_out.new_epoch if ev_out else case_input.epoch,
        checkpoint_id=ckpt_id,
        final_status=str(final_state.get("final_status") or "UNKNOWN"),
        intake=IntakeHandoffOutput.model_validate(final_state["intake"]),
        policy_triage=(
            PolicyTriageOutput.model_validate(final_state["policy_triage"])
            if "policy_triage" in final_state
            else None
        ),
        case_memory=(
            CaseMemoryOutput.model_validate(final_state["case_memory"])
            if "case_memory" in final_state
            else None
        ),
        incident_intelligence=(
            IncidentIntelligenceOutput.model_validate(final_state["incident_intelligence"])
            if "incident_intelligence" in final_state
            else None
        ),
        predictive_intelligence=(
            PredictiveIntelligenceOutput.model_validate(final_state["predictive_intelligence"])
            if "predictive_intelligence" in final_state
            else None
        ),
        action_coordination=(
            ActionCoordinationOutput.model_validate(final_state["action_coordination"])
            if "action_coordination" in final_state
            else None
        ),
        evidence_verification=ev_out,
        handoff_receipts=[
            SpecialistHandoffReceipt.model_validate(r)
            for r in final_state.get("handoff_receipts", [])
        ],
        ai_system_audits=[
            AiSystemAuditRecord.model_validate(a)
            for a in final_state.get("ai_system_audits", [])
        ],
        memory_proposals_rejected=list(final_state.get("memory_proposals_rejected", [])),
        parallel_branches_executed=list(final_state.get("parallel_branches_executed", [])),
    )
