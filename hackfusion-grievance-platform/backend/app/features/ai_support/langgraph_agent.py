"""LangGraph-backed Multi-Step Citizen Support & Guidance Agent Harness.

Inspired by event-sourced server-harness agent architectures (e.g. MausBot/OpenMausBot):
- Thread-scoped LangGraph StateGraphs with MemorySaver checkpointing per session_id.
- Graph 1 (SupportTurnGraph): Safety gate -> Context prep -> Model -> Allow-listed Tools ->
  Semantic Navigation/Guidance resolution -> Atomic session persistence.
- Graph 2 (GuidanceLoopGraph): Live DOM observation ingestion -> Progress verification ->
  Async-load-aware multi-step planning -> Atomic guidance checkpointing.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Literal, TypedDict
from zoneinfo import ZoneInfo

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.core.auth import AuthenticatedCitizen
from app.features.ai_support.app_navigator_agent import NavigationSubAgent
from app.features.ai_support.attachment_intelligence import AttachmentBatchAnalysis
from app.features.ai_support.catalog_drafting import (
    synthesize_unified_grievance_draft,
)
from app.features.ai_support.catalog_grounding import (
    CatalogSnapshot,
    format_catalog_prompt_context,
    ground_grievance_draft,
    load_catalog_snapshot,
    sanitize_incident_date_value,
    sanitize_incident_duration_value,
    sanitize_reference_number_value,
)
from app.features.ai_support.config import AiSupportSettings
from app.features.ai_support.draft_coherence import (
    DraftCoherenceVerdict,
    default_coherence_fallback_question,
    verify_draft_coherence,
)
from app.features.ai_support.errors import (
    SupportErrorCode,
    SupportRuntimeError,
    build_safe_error_envelope,
)
from app.features.ai_support.guardrails import (
    build_system_prompt,
    detect_prompt_injection_or_secret_probe,
    emergency_response_text,
    injection_refusal_text,
    is_emergency_utterance,
    quarantine_injection_and_extract_safe_civic_remainder,
    sanitize_assistant_reply,
    sanitize_suggested_actions,
    scrub_personal_data_for_cloud,
)
from app.features.ai_support.guidance_graph import (
    GuidanceLoopGraphState,
    GuidanceLoopLangGraphRunner,
    _detect_loading_state,
    _format_live_elements_prompt,
)
from app.features.ai_support.intent import is_tool_allowed_for_intent, resolve_intent
from app.features.ai_support.memory import (
    BoundedMemoryManager,
    build_draft_summaries,
    derive_draft_label,
    new_draft_id,
    suspend_draft_copy,
)
from app.features.ai_support.provider import (
    PromptImageInput,
    SupportLLMProvider,
    SupportLLMRequest,
    SupportLLMResponse,
)
from app.features.ai_support.response_validation import (
    DraftLifecycleStage,
    EvidencePolicy,
    assess_evidence_policy,
    build_draft_evidence_prompt,
    evaluate_turn_coverage_and_consistency,
    validate_and_reconcile_turn_response,
)
from app.features.ai_support.schemas import (
    CitationItem,
    DynamicGuideAction,
    GrievanceDraftProgressState,
    GrievanceDraftSummary,
    GuidanceSessionState,
    PrefilledGrievanceDraft,
    RequestIntentItem,
    SendSupportMessageRequest,
    SessionAttachmentSummary,
    SuggestedAction,
    SupportedLocale,
    SupportMessageRecord,
    SupportMessageResponse,
    SupportSessionRecord,
    ToolExecutionSummary,
)
from app.features.ai_support.session_manager import SupportSessionManager
from app.features.ai_support.skills import compose_skill_prompt_block
from app.features.ai_support.telemetry import InMemoryTelemetryEmitter
from app.features.ai_support.tool_registry import SupportToolRegistry
from app.features.ai_support.tool_validation import (
    ToolExecutionContext,
    extract_tracking_refs,
    normalize_tracking_ref,
)

logger = logging.getLogger(__name__)


_ISO_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2}|19\d{2}-\d{2}-\d{2})\b")
_DAYS_DURATION_RE = re.compile(
    r"\b(?:for|from|since|past|last)?\s*(\d{1,3})\s+days?\b", re.IGNORECASE
)
_WEEKS_DURATION_RE = re.compile(
    r"\b(?:for|from|since|past|last)?\s*(\d{1,2})\s+weeks?\b", re.IGNORECASE
)
_MONTHS_DURATION_RE = re.compile(
    r"\b(?:for|from|since|past|last)?\s*(\d{1,2})\s+months?\b", re.IGNORECASE
)
_REF_CODE_RE = re.compile(
    r"(?:application|receipt|reference|ref|ticket|complaint|tracking)\s*(?:no\.?|number|id|#|:)?\s*([A-Za-z0-9][A-Za-z0-9/_-]{2,31})",
    re.IGNORECASE,
)
_IST_ZONE = ZoneInfo("Asia/Kolkata")


def _extract_relative_timing(
    raw_text: str, *, today_ist: date | None = None
) -> tuple[str | None, str | None]:
    """Derive grounded YYYY-MM-DD incident_date and canonical duration from natural phrasing."""
    lower = raw_text.lower()
    today = today_ist or datetime.now(_IST_ZONE).date()

    days_m = _DAYS_DURATION_RE.search(raw_text)
    if days_m:
        n_days = int(days_m.group(1))
        derived_date = (today - timedelta(days=n_days)).isoformat() if 0 <= n_days <= 3650 else None
        if n_days == 0:
            dur = "today_new"
        elif n_days <= 7:
            dur = "days_1_7"
        elif n_days <= 30:
            dur = "weeks_1_4"
        elif n_days <= 180:
            dur = "months_1_6"
        else:
            dur = "months_6_plus"
        return derived_date, dur

    weeks_m = _WEEKS_DURATION_RE.search(raw_text)
    if weeks_m:
        n_weeks = int(weeks_m.group(1))
        derived_date = (today - timedelta(days=n_weeks * 7)).isoformat() if n_weeks <= 260 else None
        dur = "weeks_1_4" if n_weeks <= 4 else ("months_1_6" if n_weeks <= 26 else "months_6_plus")
        return derived_date, dur

    months_m = _MONTHS_DURATION_RE.search(raw_text)
    if months_m:
        n_months = int(months_m.group(1))
        dur = "months_1_6" if n_months <= 6 else "months_6_plus"
        return None, dur

    if any(k in lower for k in ("yesterday", "कल से", "कालपासून", "काल")):
        return (today - timedelta(days=1)).isoformat(), "days_1_7"
    if any(k in lower for k in ("started today", "since today", "from today", "आज से", "आजपासून")):
        return today.isoformat(), "today_new"
    if any(k in lower for k in ("few days", "couple of days", "कुछ दिनों", "काही दिवस")):
        return None, "days_1_7"
    if any(k in lower for k in ("weeks", "सप्ताह", "आठवडे")):
        return None, "weeks_1_4"
    if any(k in lower for k in ("months", "महीने", "महिने")):
        return None, "months_1_6"
    if any(k in lower for k in ("ongoing", "recurring", "every day", "रोज", "दररोज")):
        return None, "ongoing"
    return None, None


def _synthesize_grievance_draft(
    raw_text: str,
    *,
    existing_draft: PrefilledGrievanceDraft | None = None,
    today_ist: date | None = None,
) -> PrefilledGrievanceDraft | None:
    """Build or enrich a Category Master draft while preserving optional incident details."""
    draft = synthesize_unified_grievance_draft(raw_text, existing_draft=existing_draft)
    if draft is None:
        return None

    updates: dict[str, str | None] = {}
    derived_date, derived_duration = _extract_relative_timing(raw_text, today_ist=today_ist)

    if not draft.incident_date:
        date_match = _ISO_DATE_RE.search(raw_text)
        candidate_date = date_match.group(1) if date_match else derived_date
        if candidate_date:
            parsed_date = sanitize_incident_date_value(candidate_date)
            if parsed_date:
                updates["incident_date"] = parsed_date

    if derived_duration and (
        not draft.incident_duration
        or (draft.incident_duration == "today_new" and derived_duration != "today_new")
    ):
        updates["incident_duration"] = derived_duration

    if draft.reference_number:
        clean_ref = sanitize_reference_number_value(draft.reference_number)
        if clean_ref != draft.reference_number:
            updates["reference_number"] = clean_ref
    else:
        ref_match = _REF_CODE_RE.search(raw_text)
        if ref_match:
            candidate = sanitize_reference_number_value(ref_match.group(1))
            if candidate and any(ch.isdigit() for ch in candidate):
                updates["reference_number"] = candidate

    return draft.model_copy(update=updates) if updates else draft


def _is_count_question(text: str) -> bool:
    """Detect whether the citizen is asking for a count/total rather than a detailed list."""
    lower = text.strip().lower()
    count_phrases = (
        "how many",
        "count of",
        "total number",
        "total grievance",
        "total complaint",
        "कितने",
        "कितनी",
        "किती",
    )
    list_overrides = ("list all", "show all", "show details", "list them")
    return any(p in lower for p in count_phrases) and not any(ov in lower for ov in list_overrides)


class SupportTurnGraphState(TypedDict, total=False):
    """Typed LangGraph state for a single conversational support turn."""

    session: SupportSessionRecord
    citizen: AuthenticatedCitizen | None
    payload: SendSupportMessageRequest
    locale: SupportedLocale
    auth_state: str
    trace_id: str
    now: datetime
    user_msg_record: SupportMessageRecord
    attachment_batch: AttachmentBatchAnalysis | None
    turn_attachments: list[SessionAttachmentSummary]
    merged_attachments: list[SessionAttachmentSummary]
    prompt_images: list[PromptImageInput]

    # Safety & Guardrail routing
    terminal_kind: Literal["none", "emergency", "injection", "provider_error"]
    quarantined_injection_notice: str | None
    sanitized_user_content: str | None
    redact_cloud: bool
    sys_prompt: str
    outbound_user_message: str
    outbound_context: list[dict[str, str]]
    catalog_snapshot: CatalogSnapshot

    # Model & Tool outputs
    llm_response: SupportLLMResponse
    intent_id: str
    provider_used: str | None
    model_used: str | None
    fallback_used: bool
    tool_summaries: list[ToolExecutionSummary]
    citations: list[CitationItem]
    tool_outputs: list[dict[str, Any]]
    active_ref: str | None
    unauthenticated_tracking_refs: list[str]

    # Composed outputs & persisted guidance / drafting state
    final_reply: str
    deduped_actions: list[SuggestedAction]
    dynamic_guide_action: DynamicGuideAction | None
    next_guidance_state: GuidanceSessionState
    next_active_task: Literal["none", "grievance_drafting", "ui_guidance"]
    next_draft_state: GrievanceDraftProgressState
    next_active_draft_id: str | None
    next_drafts: dict[str, GrievanceDraftProgressState]
    next_draft_order: list[str]
    resolved_intents: list[RequestIntentItem]
    coverage_report: dict[str, Any] | None
    stale_ignored: bool
    started_at: float
    client_action: Literal[
        "none", "request_live_location", "prompt_evidence_upload", "prefill_grievance_form"
    ]
    grievance_draft: PrefilledGrievanceDraft | None
    attach_uploaded_files_to_form: bool
    public_information: dict[str, Any] | None
    response: SupportMessageResponse


class SupportTurnLangGraphRunner:
    """Compiled LangGraph state machine for Citizen Support conversational turns."""

    def __init__(
        self,
        *,
        settings: AiSupportSettings,
        session_manager: SupportSessionManager,
        memory_manager: BoundedMemoryManager,
        provider: SupportLLMProvider,
        tool_registry: SupportToolRegistry,
        telemetry: InMemoryTelemetryEmitter,
        navigator_agent: NavigationSubAgent,
        compose_reply_fn: Any,
    ) -> None:
        self._settings = settings
        self._sessions = session_manager
        self._memory = memory_manager
        self._provider = provider
        self._tools = tool_registry
        self._telemetry = telemetry
        self._navigator_agent = navigator_agent
        self._compose_reply = compose_reply_fn
        self._checkpointer = MemorySaver()
        self._graph = self._compile_graph()

    def _compile_graph(self):
        graph = StateGraph(SupportTurnGraphState)
        graph.add_node("safety_gate", self._node_safety_gate)
        graph.add_node("prepare_context", self._node_prepare_context)
        graph.add_node("agent_model", self._node_agent_model)
        graph.add_node("execute_tools", self._node_execute_tools)
        graph.add_node("compose_and_guide", self._node_compose_and_guide)
        graph.add_node("commit_turn", self._node_commit_turn)

        graph.add_edge(START, "safety_gate")
        graph.add_conditional_edges(
            "safety_gate",
            self._route_after_safety,
            {"terminal": "commit_turn", "continue": "prepare_context"},
        )
        graph.add_edge("prepare_context", "agent_model")
        graph.add_conditional_edges(
            "agent_model",
            self._route_after_model,
            {"provider_error": END, "tools": "execute_tools", "compose": "compose_and_guide"},
        )
        graph.add_edge("execute_tools", "compose_and_guide")
        graph.add_edge("compose_and_guide", "commit_turn")
        graph.add_edge("commit_turn", END)

        return graph.compile(checkpointer=self._checkpointer)

    def _route_after_safety(self, state: SupportTurnGraphState) -> str:
        if state.get("terminal_kind", "none") in {"emergency", "injection"}:
            return "terminal"
        return "continue"

    def _route_after_model(self, state: SupportTurnGraphState) -> str:
        if state.get("terminal_kind") == "provider_error":
            return "provider_error"
        llm_resp = state["llm_response"]
        if llm_resp.proposed_tool_calls:
            return "tools"
        payload = state.get("payload")
        if payload is not None and extract_tracking_refs(payload.content):
            return "tools"
        turn_atts = state.get("turn_attachments") or []
        if any(getattr(att, "extracted_tracking_refs", None) for att in turn_atts):
            return "tools"
        session = state.get("session")
        if (
            state.get("intent_id") == "support.personal_grievance_status"
            and session is not None
            and normalize_tracking_ref(session.conversation_state.active_grievance_ref)
        ):
            return "tools"
        return "compose"

    async def _node_safety_gate(self, state: SupportTurnGraphState) -> dict[str, Any]:
        payload = state["payload"]
        locale = state["locale"]
        trace_id = state["trace_id"]
        auth_state = state["auth_state"]
        session = state["session"]

        if is_emergency_utterance(payload.content):
            self._telemetry.emit(
                "support.safety.triggered",
                outcome="success",
                trace_id=trace_id,
                safe_dimensions={"rule": "emergency_112_bypass", "locale": locale},
            )
            return {
                "terminal_kind": "emergency",
                "intent_id": "support.emergency",
                "final_reply": emergency_response_text(locale),
                "deduped_actions": sanitize_suggested_actions(["help_faq"], locale=locale),
                "tool_summaries": [],
                "citations": [],
                "tool_outputs": [],
                "next_guidance_state": session.conversation_state.guidance_state,
            }

        if detect_prompt_injection_or_secret_probe(payload.content):
            safe_remainder = quarantine_injection_and_extract_safe_civic_remainder(payload.content)
            self._telemetry.emit(
                "support.safety.triggered",
                outcome="blocked",
                trace_id=trace_id,
                safe_dimensions={
                    "rule": (
                        "prompt_injection_quarantined"
                        if safe_remainder
                        else "prompt_injection_probe"
                    ),
                    "locale": locale,
                    "auth_state": auth_state,
                },
            )
            if safe_remainder:
                # Quarantine the unsafe override clause while continuing ONLY the safe civic task.
                return {
                    "terminal_kind": "none",
                    "quarantined_injection_notice": injection_refusal_text(locale),
                    "sanitized_user_content": safe_remainder,
                }
            return {
                "terminal_kind": "injection",
                "intent_id": "support.unsupported",
                "final_reply": injection_refusal_text(locale),
                "deduped_actions": sanitize_suggested_actions(
                    ["submit_grievance", "public_track", "help_faq"], locale=locale
                ),
                "tool_summaries": [],
                "citations": [],
                "tool_outputs": [],
                "next_guidance_state": session.conversation_state.guidance_state,
            }

        return {
            "terminal_kind": "none",
            "quarantined_injection_notice": None,
            "sanitized_user_content": None,
        }

    async def _node_prepare_context(self, state: SupportTurnGraphState) -> dict[str, Any]:
        session = state["session"]
        payload = state["payload"]
        locale = state["locale"]
        citizen = state.get("citizen")

        redact_cloud = (
            self._settings.provider in {"gemini", "openai_compatible"}
            and not self._settings.allow_personal_data_to_cloud_llm
        )
        context_window = self._memory.build_context_window(
            session.messages,
            session.conversation_state,
            redact_personal_turns=redact_cloud,
        )
        effective_content = state.get("sanitized_user_content") or payload.content
        outbound_user_message = (
            scrub_personal_data_for_cloud(effective_content) if redact_cloud else effective_content
        )
        outbound_context = (
            [
                {"role": m["role"], "content": scrub_personal_data_for_cloud(m["content"])}
                for m in context_window.messages
            ]
            if redact_cloud
            else context_window.messages
        )
        catalog_snapshot = load_catalog_snapshot(citizen=citizen)

        prompt_sections: list[str] = [build_system_prompt(locale)]
        if citizen is not None:
            prompt_sections.append(
                "SESSION AUTHENTICATION: Signed-in citizen (verified). You DO have read-only "
                "backend access to THIS citizen's own grievances and status history via the "
                "'personal_grievance_lookup' tool. When they ask about their submitted "
                "grievances, counts, or status, call 'personal_grievance_lookup' — NEVER claim "
                "you lack backend access."
            )
        else:
            prompt_sections.append(
                "SESSION AUTHENTICATION: Anonymous visitor (not signed in). "
                "personal_grievance_lookup requires sign-in; ask the user to sign in or "
                "use /track with a tracking reference."
            )
        skill_block = compose_skill_prompt_block(
            active_task=session.conversation_state.active_task,
            include_drafting=True,
            include_navigation=True,
            include_attachments=True,
        )
        if skill_block:
            prompt_sections.append(skill_block)

        batch = state.get("attachment_batch")
        turn_attachments: list[SessionAttachmentSummary] = (
            list(batch.attachments) if batch is not None else []
        )
        prior_attachments = list(session.conversation_state.session_attachments)
        merged_by_id: dict[str, SessionAttachmentSummary] = {
            att.attachment_id: att for att in prior_attachments
        }
        for att in turn_attachments:
            merged_by_id[att.attachment_id] = att
        merged_attachments = list(merged_by_id.values())[-10:]
        prompt_images: list[Any] = []

        if merged_attachments:
            att_lines: list[str] = ["ATTACHED FILES SUMMARY (server-verified):"]
            for att in merged_attachments:
                safe_sum = (
                    scrub_personal_data_for_cloud(att.summary_text)
                    if redact_cloud
                    else att.summary_text
                )
                ref_note = (
                    f"{len(att.extracted_tracking_refs)} tracking ref(s) stored server-side"
                    if redact_cloud
                    else (
                        ", ".join(att.extracted_tracking_refs)
                        if att.extracted_tracking_refs
                        else "none"
                    )
                )
                safe_fname = (
                    scrub_personal_data_for_cloud(att.filename) if redact_cloud else att.filename
                )
                att_lines.append(
                    f"- {safe_fname} ({att.file_kind}, status={att.analysis_status}, "
                    f"purpose={att.attachment_purpose}, attachable={att.attachable_to_form}, "
                    f"refs={ref_note}): {safe_sum or att.error_reason or 'no text summary'}"
                )
            prompt_sections.append("\n".join(att_lines))

        if payload.page_observation is not None:
            prompt_sections.append(_format_live_elements_prompt(payload.page_observation))

        today_ist_str = datetime.now(_IST_ZONE).date().isoformat()
        prompt_sections.append(
            f"CURRENT DATE CONTEXT: today_ist={today_ist_str} (Asia/Kolkata). "
            "Use this exact date when converting relative phrases like 'yesterday' or "
            "'2 days ago' into YYYY-MM-DD incident_date."
        )

        conv_state = session.conversation_state
        if conv_state.active_task != "none" or conv_state.draft_state.active:
            ds = conv_state.draft_state
            facts_text = ", ".join(
                f"{k}={scrub_personal_data_for_cloud(v) if redact_cloud else v}"
                for k, v in ds.known_facts.items()
            )
            safe_taluka = (
                scrub_personal_data_for_cloud(ds.taluka_name or "")
                if redact_cloud
                else (ds.taluka_name or "")
            )
            safe_locality = (
                scrub_personal_data_for_cloud(ds.locality or "")
                if redact_cloud
                else (ds.locality or "")
            )
            safe_ref_num = (
                scrub_personal_data_for_cloud(ds.reference_number or "")
                if redact_cloud
                else (ds.reference_number or "")
            )
            prompt_sections.append(
                f"ACTIVE TASK STATE: active_task={conv_state.active_task}, "
                f"active_draft_id={conv_state.active_draft_id or ds.draft_id or 'none'}, "
                f"draft_version={ds.version}, "
                f"draft_stage={ds.stage}, qa_rounds={ds.qa_rounds}, "
                f"taluka={safe_taluka or 'unset'}, locality={safe_locality or 'unset'}, "
                f"location_source={ds.location_source}, "
                f"location_confirmed={ds.location_confirmed}, "
                f"incident_date={ds.incident_date or 'unset'}, "
                f"incident_duration={ds.incident_duration or 'unset'}, "
                f"reference_number={safe_ref_num or 'none'}, "
                f"desired_outcome={ds.desired_outcome or 'unset'}, "
                f"known_facts=[{facts_text}], missing_fields={ds.missing_fields}."
            )
        # Compact list of other drafts in this conversation (NEVER leak their full text/files).
        draft_summaries = build_draft_summaries(conv_state)
        if draft_summaries:
            summary_lines = []
            for s in draft_summaries[:8]:
                s_lbl = scrub_personal_data_for_cloud(s.label) if redact_cloud else s.label
                s_loc_raw = s.taluka_name or ""
                s_loc = scrub_personal_data_for_cloud(s_loc_raw) if redact_cloud else s_loc_raw
                summary_lines.append(
                    f"- id={s.draft_id} | label={s_lbl!r} | stage={s.lifecycle_stage} | "
                    f"dept={s.department_name or 'unset'} | loc={s_loc or 'unset'} | "
                    f"active={s.is_active}"
                )
            prompt_sections.append(
                "CONVERSATION DRAFTS (do NOT copy details between drafts unless citizen "
                "explicitly asks):\n" + "\n".join(summary_lines)
            )

        if payload.client_context is not None:
            cc = payload.client_context
            safe_loc = (
                scrub_personal_data_for_cloud(cc.saved_locality or "")
                if redact_cloud
                else (cc.saved_locality or "")
            )
            safe_gps_addr = (
                scrub_personal_data_for_cloud(cc.gps_address or "")
                if redact_cloud
                else (cc.gps_address or "")
            )
            suggestion_confirmed = bool(cc.location_suggestion_confirmed)
            suggestion_source = cc.location_suggestion_source
            if suggestion_source == "none" and (cc.saved_taluka_name or safe_loc):
                suggestion_source = "prior_draft_suggestion"
            prompt_sections.append(
                "CLIENT CONTEXT: "
                f"unconfirmed_location_suggestion=(taluka={cc.saved_taluka_name or 'none'}, "
                f"locality={safe_loc or 'none'}, source={suggestion_source}, "
                f"confirmed_for_current_incident={suggestion_confirmed}), "
                f"gps_available={cc.gps_available}, gps_address={safe_gps_addr or 'none'}, "
                f"has_staged_evidence={cc.has_staged_evidence}. "
                "Never treat an unconfirmed suggestion as the incident location without asking "
                "the citizen to confirm it, provide the exact village/ward/landmark, or share "
                "live GPS."
                + (
                    " The citizen declined or dismissed live GPS access — do NOT set "
                    "client_action='request_live_location' again; ask for or use manual location."
                    if cc.gps_available is False
                    else ""
                )
            )

        catalog_ctx = format_catalog_prompt_context(catalog_snapshot)
        if catalog_ctx:
            prompt_sections.append(catalog_ctx)

        return {
            "redact_cloud": redact_cloud,
            "outbound_user_message": outbound_user_message,
            "outbound_context": outbound_context,
            "sys_prompt": "\n\n".join(prompt_sections),
            "catalog_snapshot": catalog_snapshot,
            "turn_attachments": turn_attachments,
            "merged_attachments": merged_attachments,
            "prompt_images": prompt_images,
        }

    async def _node_agent_model(self, state: SupportTurnGraphState) -> dict[str, Any]:
        payload = state["payload"]
        locale = state["locale"]
        trace_id = state["trace_id"]
        auth_state = state["auth_state"]
        session = state["session"]

        llm_request = SupportLLMRequest(
            system_prompt=state["sys_prompt"],
            user_message=state["outbound_user_message"],
            context_messages=state["outbound_context"],
            preferred_language=locale,
            page_context=payload.page_context,
            available_tools=self._tools.describe_available_tools(),
            trace_id=trace_id,
            images=[],
        )

        provider_start = time.perf_counter()
        provider_used: str | None = None
        model_used: str | None = None
        fallback_used = False
        try:
            if hasattr(self._provider, "generate_support_turn_with_meta"):
                turn_meta = await self._provider.generate_support_turn_with_meta(llm_request)
                llm_response = turn_meta.response
                provider_used = turn_meta.provider_used
                model_used = turn_meta.model_used
                fallback_used = turn_meta.fallback_used
            else:
                llm_response = await self._provider.generate_support_turn(llm_request)
                provider_used = type(self._provider).__name__
        except SupportRuntimeError as exc:
            latency_ms = int((time.perf_counter() - provider_start) * 1000)
            self._telemetry.emit(
                "support.provider.unavailable",
                outcome="failed",
                trace_id=trace_id,
                safe_dimensions={
                    "error_code": exc.code.value,
                    "latency_ms": latency_ms,
                    "locale": locale,
                },
            )
            envelope = build_safe_error_envelope(
                exc.code,
                trace_id=trace_id,
                locale=locale,
                retryable=exc.retryable,
            )
            return {
                "terminal_kind": "provider_error",
                "response": SupportMessageResponse(
                    message_id=uuid.uuid4(),
                    session_id=session.session_id,
                    intent="support.ambiguous",
                    confidence_band="low",
                    clarification_needed=False,
                    reply=envelope.user_message,
                    language=locale,
                    suggested_actions=envelope.fallback_actions,
                    trace_id=trace_id,
                    error=envelope,
                ),
            }

        latency_ms = int((time.perf_counter() - provider_start) * 1000)
        self._telemetry.emit(
            "support.provider.latency",
            outcome="success",
            trace_id=trace_id,
            safe_dimensions={
                "latency_ms": latency_ms,
                "locale": locale,
                "provider_used": provider_used,
                "fallback_used": fallback_used,
            },
        )
        intent_def = resolve_intent(llm_response.intent)
        self._telemetry.emit(
            "support.intent.recognised",
            outcome="success",
            trace_id=trace_id,
            safe_dimensions={
                "intent": intent_def.intent_id,
                "confidence_band": llm_response.confidence_band,
                "locale": llm_response.language,
                "auth_state": auth_state,
            },
        )
        if llm_response.clarification_needed or intent_def.intent_id == "support.ambiguous":
            self._telemetry.emit(
                "support.clarification.requested",
                outcome="unresolved",
                trace_id=trace_id,
                safe_dimensions={"intent": intent_def.intent_id, "locale": llm_response.language},
            )

        return {
            "llm_response": llm_response,
            "intent_id": intent_def.intent_id,
            "provider_used": provider_used,
            "model_used": model_used,
            "fallback_used": fallback_used,
            "tool_summaries": [],
            "citations": [],
            "tool_outputs": [],
        }

    async def _node_execute_tools(self, state: SupportTurnGraphState) -> dict[str, Any]:
        session = state["session"]
        citizen = state["citizen"]
        payload = state["payload"]
        trace_id = state["trace_id"]
        llm_response = state["llm_response"]
        intent_id = state["intent_id"]

        turn_attachments = state.get("turn_attachments", [])
        merged_attachments = state.get(
            "merged_attachments", list(session.conversation_state.session_attachments)
        )
        turn_refs = [
            norm
            for att in turn_attachments
            for ref in att.extracted_tracking_refs
            if (norm := normalize_tracking_ref(ref)) is not None
        ]
        content_refs = extract_tracking_refs(payload.content)
        # Merge deduplicated refs explicitly referenced in THIS turn (uploads + typed text).
        explicit_turn_refs: list[str] = []
        for ref in (*turn_refs, *content_refs):
            if ref not in explicit_turn_refs:
                explicit_turn_refs.append(ref)
        all_attachment_refs = turn_refs or [
            norm
            for att in merged_attachments
            for ref in att.extracted_tracking_refs
            if (norm := normalize_tracking_ref(ref)) is not None
        ]
        session_active_ref = normalize_tracking_ref(session.conversation_state.active_grievance_ref)
        # Ordered priority for restoring [REDACTED_REF] or malformed tracking references.
        restore_refs: list[str] = list(explicit_turn_refs)
        for ref in all_attachment_refs:
            if ref not in restore_refs:
                restore_refs.append(ref)
        if session_active_ref and session_active_ref not in restore_refs:
            restore_refs.append(session_active_ref)

        unauthenticated_tracking_refs: list[str] = []
        if citizen is None and explicit_turn_refs:
            unauthenticated_tracking_refs = explicit_turn_refs[:3]

        tool_summaries: list[ToolExecutionSummary] = []
        citations: list[CitationItem] = []
        tool_outputs: list[dict[str, Any]] = []
        tool_ctx = ToolExecutionContext(
            session_id=session.session_id,
            citizen=citizen,
            preferred_language=llm_response.language,
            trace_id=trace_id,
            page_observation=payload.page_observation,
            guidance_state=session.conversation_state.guidance_state,
            client_context=payload.client_context,
            attachments=tuple(merged_attachments),
            raw_user_message=payload.content or "",
        )

        public_search_calls = 0
        # Allow tools permitted by ANY legitimate intent in a multi-intent turn.
        active_intent_ids = {intent_id}
        for item in llm_response.intents:
            if item.intent_type and item.status not in {"blocked_auth", "declined_unsupported"}:
                active_intent_ids.add(item.intent_type)
        read_only_tool_names = {
            "personal_grievance_lookup",
            "lookup_grievance_catalog",
            "lookup_grievance_categories",
            "knowledge_search",
            "lookup_landmark_address",
            "inspect_session_attachments",
            "grievance_status_explanation",
            "application_help",
            "public_information_search",
        }
        runnable_batch: list[tuple[str, dict[str, Any]]] = []
        for proposed in llm_response.proposed_tool_calls[: self._settings.max_tool_calls_per_turn]:
            if proposed.tool_name == "public_information_search":
                if public_search_calls >= self._settings.public_info_max_requests_per_turn:
                    continue
                public_search_calls += 1
            if proposed.tool_name in {
                "consult_navigation_agent",
                "highlight_element",
                "scroll_to_element",
                "wait_for_user_action",
            } and (
                llm_response.draft_stage != "none"
                or llm_response.grievance_draft is not None
                or llm_response.client_action != "none"
                or session.conversation_state.active_task == "grievance_drafting"
            ):
                # Enforce single-task arbitration: never spotlight buttons during grievance drafting
                continue
            self._telemetry.emit(
                "support.tool.proposed",
                outcome="success",
                trace_id=trace_id,
                safe_dimensions={"tool_name": proposed.tool_name, "intent": intent_id},
            )
            if not any(
                is_tool_allowed_for_intent(iid, proposed.tool_name) for iid in active_intent_ids
            ):
                summary = ToolExecutionSummary(
                    tool_name=proposed.tool_name,
                    status="denied",
                    error_code=SupportErrorCode.TOOL_VALIDATION_FAILED.value,
                    duration_ms=0,
                )
                tool_summaries.append(summary)
                self._telemetry.emit(
                    "support.tool.failed",
                    outcome="blocked",
                    trace_id=trace_id,
                    safe_dimensions={
                        "tool_name": proposed.tool_name,
                        "error_code": summary.error_code,
                    },
                )
                continue

            proposed_args = dict(proposed.arguments)
            if (
                proposed.tool_name in {"personal_grievance_lookup", "grievance_status_explanation"}
                and restore_refs
            ):
                raw_ref = str(proposed_args.get("tracking_ref") or "").strip()
                norm_raw = normalize_tracking_ref(raw_ref)
                is_redacted = (
                    raw_ref.upper().startswith("[REDACTED") or "REDACTED_REF" in raw_ref.upper()
                )
                if is_redacted:
                    if proposed.tool_name == "personal_grievance_lookup":
                        proposed_args["lookup_mode"] = "by_reference"
                    proposed_args["tracking_ref"] = restore_refs[0]
                elif norm_raw is not None:
                    proposed_args["tracking_ref"] = norm_raw
                elif (
                    proposed.tool_name == "personal_grievance_lookup"
                    and proposed_args.get("lookup_mode") == "by_reference"
                ):
                    proposed_args["tracking_ref"] = restore_refs[0]
                elif (
                    proposed.tool_name == "personal_grievance_lookup"
                    and explicit_turn_refs
                    and not raw_ref
                    and proposed_args.get("lookup_mode") in {"list_recent", "latest", None}
                ):
                    proposed_args["lookup_mode"] = "by_reference"
                    proposed_args["tracking_ref"] = explicit_turn_refs[0]

            self._telemetry.emit(
                "support.tool.validated",
                outcome="success",
                trace_id=trace_id,
                safe_dimensions={"tool_name": proposed.tool_name},
            )
            runnable_batch.append((proposed.tool_name, proposed_args))

        # Execute independent read-only tools concurrently; keep stateful tools sequential.
        all_read_only = len(runnable_batch) > 1 and all(
            tname in read_only_tool_names for tname, _ in runnable_batch
        )
        if all_read_only:
            results = await asyncio.gather(
                *(
                    self._tools.execute_tool(tname, targs, tool_ctx)
                    for tname, targs in runnable_batch
                )
            )
        else:
            results = []
            for tname, targs in runnable_batch:
                results.append(await self._tools.execute_tool(tname, targs, tool_ctx))

        for (tname, _), result in zip(runnable_batch, results, strict=False):
            tool_summaries.append(result.summary)
            if result.summary.status == "succeeded":
                self._telemetry.emit(
                    "support.tool.succeeded",
                    outcome="success",
                    trace_id=trace_id,
                    safe_dimensions={
                        "tool_name": tname,
                        "duration_ms": result.summary.duration_ms,
                    },
                )
                if result.data:
                    tool_outputs.append(result.data)
                    raw_citations = result.data.get("citations")
                    if isinstance(raw_citations, list):
                        for item in raw_citations:
                            if isinstance(item, dict):
                                citations.append(CitationItem.model_validate(item))
            else:
                self._telemetry.emit(
                    "support.tool.failed",
                    outcome="failed",
                    trace_id=trace_id,
                    safe_dimensions={
                        "tool_name": tname,
                        "error_code": result.summary.error_code,
                    },
                )

        # Safety net: for EVERY signed-in citizen message referencing a tracking ID (typed
        # exact/lowercase/spaced/underscored OR uploaded receipt) — regardless of intent — run
        # authoritative by_reference lookup so model guesses can never stand unverified.
        looked_up_refs: set[str] = set()
        for out in tool_outputs:
            if out.get("lookup_mode") == "by_reference":
                ref_val = normalize_tracking_ref(out.get("tracking_ref"))
                if ref_val:
                    looked_up_refs.add(ref_val)
                for g in out.get("grievances") or []:
                    if isinstance(g, dict):
                        g_ref = normalize_tracking_ref(g.get("tracking_ref"))
                        if g_ref:
                            looked_up_refs.add(g_ref)

        forced_refs: list[str] = []
        if citizen is not None:
            for ref in explicit_turn_refs[:3]:
                if ref not in looked_up_refs and ref not in forced_refs:
                    forced_refs.append(ref)
            # Follow-up about the previously active grievance without repeating its ID.
            already_personal_lookup = any(
                s.tool_name == "personal_grievance_lookup" and s.status == "succeeded"
                for s in tool_summaries
            )
            if (
                not forced_refs
                and not explicit_turn_refs
                and session_active_ref
                and not already_personal_lookup
                and intent_id == "support.personal_grievance_status"
                and session_active_ref not in looked_up_refs
            ):
                forced_refs.append(session_active_ref)

        for ref in forced_refs:
            ref_lookup = await self._tools.execute_tool(
                "personal_grievance_lookup",
                {"lookup_mode": "by_reference", "tracking_ref": ref},
                tool_ctx,
            )
            tool_summaries.append(ref_lookup.summary)
            if ref_lookup.summary.status == "succeeded" and ref_lookup.data:
                tool_outputs.append(ref_lookup.data)

        return {
            "tool_summaries": tool_summaries,
            "citations": citations,
            "tool_outputs": tool_outputs,
            "unauthenticated_tracking_refs": unauthenticated_tracking_refs,
        }

    async def _node_compose_and_guide(self, state: SupportTurnGraphState) -> dict[str, Any]:
        session = state["session"]
        payload = state["payload"]
        locale = state["locale"]
        trace_id = state["trace_id"]
        llm_response = state["llm_response"]
        intent_id = state["intent_id"]
        tool_summaries = state.get("tool_summaries", [])
        tool_outputs = state.get("tool_outputs", [])

        compose_outputs = tool_outputs
        if _is_count_question(payload.content) and tool_outputs:
            compose_outputs = [
                {**out, "lookup_mode": "summary_counts"}
                if (
                    "grievances" in out
                    and "counts_by_status" in out
                    and out.get("lookup_mode") != "by_reference"
                )
                else out
                for out in tool_outputs
            ]

        try:
            final_reply = self._compose_reply(
                llm_response,
                tool_summaries,
                compose_outputs,
                locale,
                user_query=payload.content,
                unauthenticated_tracking_refs=state.get("unauthenticated_tracking_refs") or None,
            )
        except TypeError:
            final_reply = self._compose_reply(llm_response, tool_summaries, compose_outputs, locale)
        if state.get("quarantined_injection_notice"):
            q_notice = str(state["quarantined_injection_notice"]).strip()
            if q_notice and q_notice not in final_reply:
                final_reply = f"{q_notice}\n\n{final_reply}".strip() if final_reply else q_notice

        final_reply, leak_triggered = sanitize_assistant_reply(
            final_reply, locale=llm_response.language
        )
        if leak_triggered:
            self._telemetry.emit(
                "support.safety.triggered",
                outcome="blocked",
                trace_id=trace_id,
                safe_dimensions={"rule": "output_leak_guard"},
            )

        actions: list[SuggestedAction] = sanitize_suggested_actions(
            llm_response.suggested_topic_ids,
            locale=llm_response.language,
        )
        for output in tool_outputs:
            topic_id = output.get("topic_id")
            if isinstance(topic_id, str):
                actions.extend(sanitize_suggested_actions([topic_id], locale=llm_response.language))
        deduped_actions: list[SuggestedAction] = []
        seen_topics: set[str] = set()
        for act in actions:
            if act.topic_id not in seen_topics:
                seen_topics.add(act.topic_id)
                deduped_actions.append(act)

        active_ref: str | None = None
        for output in tool_outputs:
            g_list = output.get("grievances")
            if isinstance(g_list, list) and len(g_list) == 1 and isinstance(g_list[0], dict):
                ref = g_list[0].get("tracking_ref")
                if isinstance(ref, str):
                    active_ref = ref

        dynamic_guide_action: DynamicGuideAction | None = None
        next_guidance_state = session.conversation_state.guidance_state
        for output in tool_outputs:
            raw_act = output.get("dynamic_guide_action")
            if isinstance(raw_act, dict):
                dynamic_guide_action = DynamicGuideAction.model_validate(raw_act)
                if dynamic_guide_action.action == "stop":
                    next_guidance_state = next_guidance_state.model_copy(
                        update={"status": "CANCELLED", "highlighted_target": None}
                    )
                elif dynamic_guide_action.action == "clear_highlight":
                    next_guidance_state = next_guidance_state.model_copy(
                        update={"status": "OBSERVING", "highlighted_target": None}
                    )
                else:
                    next_guidance_state = GuidanceSessionState(
                        status="WAITING_FOR_USER"
                        if dynamic_guide_action.action == "wait_for_user"
                        else "GUIDING",
                        goal=payload.content[:300],
                        current_route=(
                            payload.page_observation.route
                            if payload.page_observation
                            else next_guidance_state.current_route
                        ),
                        page_state_revision=(
                            payload.page_observation.revision
                            if payload.page_observation
                            else next_guidance_state.page_state_revision
                        ),
                        highlighted_target=dynamic_guide_action.target_id,
                        recommended_action=dynamic_guide_action.action,
                        expected_outcome=dynamic_guide_action.expected_outcome,
                        observed_actions=next_guidance_state.observed_actions,
                        completed_milestones=[],
                    )

        consulted_nav = any(t.tool_name == "consult_navigation_agent" for t in tool_summaries)
        has_draft_signal = bool(
            llm_response.draft_stage != "none"
            or llm_response.client_action != "none"
            or llm_response.grievance_draft is not None
            or intent_id == "support.submission_guidance"
            or (
                session.conversation_state.active_task == "grievance_drafting"
                and intent_id
                not in {
                    "support.app_navigation",
                    "support.personal_grievance_status",
                    "support.human_handoff",
                    "support.callback_request",
                }
            )
        )
        allow_auto_nav = bool(
            dynamic_guide_action is None
            and payload.page_observation is not None
            and not llm_response.clarification_needed
            and (
                (consulted_nav and llm_response.draft_stage != "gathering_info")
                or (intent_id == "support.app_navigation" and not has_draft_signal)
            )
        )
        if allow_auto_nav:
            safe_nav_text = state.get("outbound_user_message") or payload.content
            recent_ctx = " ".join(m["content"] for m in state.get("outbound_context", [])[-2:])
            nav_goal = f"{safe_nav_text} ({recent_ctx})" if recent_ctx else safe_nav_text
            # Start fresh milestones unless the user explicitly asks to continue
            cont_phrases = ("next step", "continue", "what next", "after")
            is_continue = any(k in safe_nav_text.lower() for k in cont_phrases)
            seed_state = (
                next_guidance_state
                if is_continue and next_guidance_state.goal
                else GuidanceSessionState(
                    status="PLANNING",
                    goal=safe_nav_text[:300],
                    current_route=(
                        payload.page_observation.route if payload.page_observation else "/"
                    ),
                    page_state_revision=(
                        payload.page_observation.revision if payload.page_observation else 0
                    ),
                )
            )
            nav_res = await self._navigator_agent.resolve(
                goal=nav_goal,
                locale=llm_response.language,
                observation=payload.page_observation,
                page_context=payload.page_context,
                prior_guidance_state=seed_state,
            )
            if nav_res.action is not None:
                dynamic_guide_action = nav_res.action
            if nav_res.guidance_state is not None:
                # Preserve scrubbed/quarantined user message as goal for subsequent steps
                next_guidance_state = nav_res.guidance_state.model_copy(
                    update={"goal": safe_nav_text[:300]}
                )

        catalog_snapshot = state.get("catalog_snapshot") or CatalogSnapshot()
        conv_state = session.conversation_state
        next_drafts: dict[str, GrievanceDraftProgressState] = dict(conv_state.drafts)
        next_draft_order: list[str] = list(conv_state.draft_order)
        current_active_id = conv_state.active_draft_id or conv_state.draft_state.draft_id or None

        # Migrate legacy single draft_state into drafts map without losing prior fields.
        if (
            current_active_id
            and current_active_id not in next_drafts
            and (conv_state.draft_state.active or conv_state.draft_state.category_id)
        ):
            next_drafts[current_active_id] = conv_state.draft_state
            if current_active_id not in next_draft_order:
                next_draft_order.append(current_active_id)

        # Optimistic concurrency guard: reject stale responses targeting an older draft version.
        if (
            payload.target_draft_id
            and payload.expected_draft_version is not None
            and payload.target_draft_id in next_drafts
            and payload.expected_draft_version < next_drafts[payload.target_draft_id].version
        ):
            current_target = next_drafts[payload.target_draft_id]
            return {
                "final_reply": (
                    "Your draft was updated in a newer turn, so I ignored an older out-of-order "
                    "response to protect your latest changes."
                ),
                "deduped_actions": deduped_actions,
                "active_ref": active_ref,
                "dynamic_guide_action": None,
                "next_guidance_state": next_guidance_state,
                "next_active_task": conv_state.active_task,
                "next_draft_state": current_target,
                "next_active_draft_id": current_active_id,
                "next_drafts": next_drafts,
                "next_draft_order": next_draft_order,
                "resolved_intents": list(llm_response.intents),
                "coverage_report": None,
                "stale_ignored": True,
                "client_action": "none",
                "grievance_draft": None,
                "attach_uploaded_files_to_form": False,
            }

        transition = (
            payload.task_transition
            if payload.task_transition and payload.task_transition != "none"
            else llm_response.task_transition
        )
        requested_target_id = payload.target_draft_id or llm_response.target_draft_id
        prev_draft_state = conv_state.draft_state
        next_active_draft_id = current_active_id
        stale_ignored = False

        if transition == "new_draft":
            # Suspend previous active draft intact — NEVER leak its fields or attachments.
            if current_active_id and current_active_id in next_drafts:
                next_drafts[current_active_id] = suspend_draft_copy(next_drafts[current_active_id])
            elif prev_draft_state.active or prev_draft_state.category_id:
                old_id = prev_draft_state.draft_id or new_draft_id()
                next_drafts[old_id] = suspend_draft_copy(
                    prev_draft_state.model_copy(update={"draft_id": old_id})
                )
                if old_id not in next_draft_order:
                    next_draft_order.append(old_id)
            fresh_id = new_draft_id()
            prev_draft_state = GrievanceDraftProgressState(
                draft_id=fresh_id,
                version=1,
                label=(llm_response.new_draft_label or "")[:120],
                active=True,
                stage="gathering_info",
                lifecycle_stage="gathering_info",
            )
            next_active_draft_id = fresh_id
            next_drafts[fresh_id] = prev_draft_state
            next_draft_order.append(fresh_id)
            # Explicit cross-draft location reuse ONLY when citizen explicitly requested it.
            reuse_id = llm_response.reuse_location_from_draft_id
            if reuse_id and reuse_id in next_drafts:
                src_d = next_drafts[reuse_id]
                if src_d.location_confirmed and (src_d.locality or src_d.taluka_name):
                    prev_draft_state = prev_draft_state.model_copy(
                        update={
                            "district_name": src_d.district_name,
                            "jurisdiction_id": src_d.jurisdiction_id,
                            "taluka_name": src_d.taluka_name,
                            "locality": src_d.locality,
                            "latitude": src_d.latitude,
                            "longitude": src_d.longitude,
                            "accuracy_metres": src_d.accuracy_metres,
                            "location_captured_at": src_d.location_captured_at,
                            "location_source": "user_confirmed_suggestion",
                            "location_confirmed": True,
                        }
                    )
        elif transition == "switch_draft" and requested_target_id in next_drafts:
            if (
                current_active_id
                and current_active_id != requested_target_id
                and current_active_id in next_drafts
            ):
                next_drafts[current_active_id] = suspend_draft_copy(next_drafts[current_active_id])
            prev_draft_state = next_drafts[requested_target_id].model_copy(
                update={
                    "active": True,
                    "lifecycle_stage": (
                        "gathering_info"
                        if next_drafts[requested_target_id].lifecycle_stage == "suspended"
                        else next_drafts[requested_target_id].lifecycle_stage
                    ),
                }
            )
            next_active_draft_id = requested_target_id
        elif transition == "suspend_current" and current_active_id in next_drafts:
            suspended = suspend_draft_copy(next_drafts[current_active_id])
            next_drafts[current_active_id] = suspended
            prev_draft_state = suspended
        elif transition == "cancel_current" and current_active_id in next_drafts:
            cancelled = next_drafts[current_active_id].model_copy(
                update={
                    "active": False,
                    "stage": "idle",
                    "lifecycle_stage": "cancelled",
                    "version": next_drafts[current_active_id].version + 1,
                }
            )
            next_drafts[current_active_id] = cancelled
            prev_draft_state = GrievanceDraftProgressState()
            next_active_draft_id = None
        elif has_draft_signal and not next_active_draft_id:
            fresh_id = new_draft_id()
            prev_draft_state = prev_draft_state.model_copy(
                update={
                    "draft_id": fresh_id,
                    "label": prev_draft_state.label or (llm_response.new_draft_label or "")[:120],
                }
            )
            next_active_draft_id = fresh_id

        merged_facts = dict(prev_draft_state.known_facts)
        for k, v in llm_response.known_facts.items():
            clean_k = str(k).strip()[:64]
            clean_v = str(v).strip()[:300]
            if clean_k and clean_v:
                merged_facts[clean_k] = clean_v
        if len(merged_facts) > 20:
            merged_facts = dict(list(merged_facts.items())[-20:])

        client_action = llm_response.client_action
        grievance_draft = llm_response.grievance_draft
        gps_explicitly_unavailable = bool(
            payload.client_context is not None and payload.client_context.gps_available is False
        )
        location_perm_requested = (not gps_explicitly_unavailable) and any(
            out.get("location_status") == "awaiting_user_permission" for out in tool_outputs
        )
        location_perm_denied = any(
            out.get("location_status") == "denied" for out in tool_outputs
        ) or (
            gps_explicitly_unavailable
            and (
                client_action == "request_live_location"
                or any(out.get("location_status") == "awaiting_user_permission" for out in tool_outputs)
            )
        )
        if gps_explicitly_unavailable and client_action == "request_live_location":
            # Never re-trigger browser permission prompts after the user declined/dismissed GPS.
            client_action = "none"
        if location_perm_requested:
            # Wait cleanly for user's browser Accept/Reject prompt before producing draft
            client_action = "request_live_location"
            grievance_draft = None
        elif llm_response.draft_stage == "gathering_info" or (
            has_draft_signal and llm_response.clarification_needed
        ):
            # Never emit premature form-fill draft mid-Q&A
            grievance_draft = None
        elif llm_response.draft_stage == "ready_to_prefill":
            if grievance_draft is None:
                # Never fabricate a draft by dumping raw chat text when the LLM omitted one.
                client_action = "none"
            else:
                grievance_draft = grievance_draft.model_copy(update={"ready_to_prefill": True})
                if client_action == "none":
                    client_action = "prefill_grievance_form"

        cc_ctx = payload.client_context
        user_corpus = " ".join(
            [
                *[
                    str(m.get("content") or "")
                    for m in state.get("outbound_context", [])
                    if m.get("role") == "user" and m.get("content")
                ],
                payload.content or "",
            ]
        ).lower()
        suggested_loc_clean = (cc_ctx.saved_locality or "").strip().lower() if cc_ctx else ""
        suggested_tal_clean = (cc_ctx.saved_taluka_name or "").strip().lower() if cc_ctx else ""
        has_live_gps = bool(
            cc_ctx is not None
            and cc_ctx.gps_available is True
            and bool((cc_ctx.gps_address or "").strip() or (cc_ctx.saved_taluka_name or "").strip())
        )
        has_user_confirmed_suggestion = bool(
            cc_ctx is not None
            and cc_ctx.location_suggestion_confirmed is True
            and (suggested_loc_clean or suggested_tal_clean)
        )
        prev_confirmed = bool(
            prev_draft_state.location_confirmed
            and prev_draft_state.location_source
            in {"current_turn_text", "live_gps_confirmed", "user_confirmed_suggestion"}
            and (prev_draft_state.locality.strip() or prev_draft_state.taluka_name.strip())
        )

        draft_loc_raw = (grievance_draft.locality or "").strip() if grievance_draft else ""
        draft_tal_raw = (grievance_draft.taluka_name or "").strip() if grievance_draft else ""
        draft_echoes_unconfirmed_suggestion = bool(
            not has_live_gps
            and not has_user_confirmed_suggestion
            and not prev_confirmed
            and (
                (
                    suggested_loc_clean
                    and draft_loc_raw.lower() == suggested_loc_clean
                    and suggested_loc_clean not in user_corpus
                )
                or (
                    suggested_tal_clean
                    and draft_tal_raw.lower() == suggested_tal_clean
                    and suggested_tal_clean not in user_corpus
                    and not draft_loc_raw
                )
            )
        )
        draft_has_user_stated_location = bool(
            grievance_draft is not None
            and (draft_loc_raw or draft_tal_raw)
            and not draft_echoes_unconfirmed_suggestion
            and (
                (grievance_draft.location_confirmed and grievance_draft.location_source != "unset")
                or (draft_loc_raw and draft_loc_raw.lower() in user_corpus)
                or (draft_tal_raw and draft_tal_raw.lower() in user_corpus)
            )
        )

        resolved_location_source = (
            "live_gps_confirmed"
            if has_live_gps
            else (
                "user_confirmed_suggestion"
                if has_user_confirmed_suggestion
                else (
                    prev_draft_state.location_source
                    if prev_confirmed
                    else ("current_turn_text" if draft_has_user_stated_location else "unset")
                )
            )
        )
        resolved_location_confirmed = resolved_location_source != "unset"
        blocked_for_unconfirmed_location = False
        blocked_for_coherence = False
        coherence_verdict_out: DraftCoherenceVerdict | None = None

        if grievance_draft is not None:
            prior_updates: dict[str, Any] = {}
            if not grievance_draft.incident_date and prev_draft_state.incident_date:
                prior_updates["incident_date"] = prev_draft_state.incident_date
            if not grievance_draft.incident_duration and prev_draft_state.incident_duration:
                prior_updates["incident_duration"] = prev_draft_state.incident_duration
            if not grievance_draft.reference_number and prev_draft_state.reference_number:
                prior_updates["reference_number"] = prev_draft_state.reference_number
            if not grievance_draft.desired_outcome and prev_draft_state.desired_outcome:
                prior_updates["desired_outcome"] = prev_draft_state.desired_outcome
            if draft_echoes_unconfirmed_suggestion:
                prior_updates["jurisdiction_id"] = ""
                prior_updates["taluka_name"] = ""
                prior_updates["locality"] = ""
                prior_updates["location_source"] = "unset"
                prior_updates["location_confirmed"] = False
            else:
                prior_updates["location_source"] = resolved_location_source
                prior_updates["location_confirmed"] = resolved_location_confirmed
            if prior_updates:
                grievance_draft = grievance_draft.model_copy(update=prior_updates)

            # Enrich ONLY timing/reference/catalog metadata from the LLM's own draft + current
            # turn phrasing — NEVER dump the full raw chat history into title/description.
            derived_date, derived_duration = _extract_relative_timing(payload.content)
            if not grievance_draft.incident_date:
                date_match = _ISO_DATE_RE.search(payload.content)
                candidate_date = date_match.group(1) if date_match else derived_date
                if candidate_date:
                    parsed_date = sanitize_incident_date_value(candidate_date)
                    if parsed_date:
                        grievance_draft = grievance_draft.model_copy(
                            update={"incident_date": parsed_date}
                        )
            if derived_duration and (
                not grievance_draft.incident_duration
                or (
                    grievance_draft.incident_duration == "today_new"
                    and derived_duration != "today_new"
                )
            ):
                grievance_draft = grievance_draft.model_copy(
                    update={"incident_duration": derived_duration}
                )
            if not grievance_draft.reference_number:
                ref_match = _REF_CODE_RE.search(payload.content)
                if ref_match:
                    candidate_ref = sanitize_reference_number_value(ref_match.group(1))
                    if candidate_ref and any(ch.isdigit() for ch in candidate_ref):
                        grievance_draft = grievance_draft.model_copy(
                            update={"reference_number": candidate_ref}
                        )
            grievance_draft = ground_grievance_draft(grievance_draft, catalog_snapshot)

            # Declarative backend completeness gate: never allow ready_to_prefill without a
            # location confirmed for THIS incident (never silently reuse unconfirmed suggestions).
            if not resolved_location_confirmed and (
                grievance_draft.ready_to_prefill
                or llm_response.draft_stage == "ready_to_prefill"
                or client_action in {"prompt_evidence_upload", "prefill_grievance_form"}
            ):
                blocked_for_unconfirmed_location = True
                grievance_draft = None
                client_action = "none"
                if (
                    "exact location" not in final_reply.lower()
                    and "taluka" not in final_reply.lower()
                ):
                    if suggested_loc_clean or suggested_tal_clean:
                        suggestion_label = ", ".join(
                            p
                            for p in (
                                (cc_ctx.saved_locality or "").strip() if cc_ctx else "",
                                (cc_ctx.saved_taluka_name or "").strip() if cc_ctx else "",
                            )
                            if p
                        )
                        final_reply = (
                            f"{final_reply.rstrip()} Before I pre-fill the form, please confirm "
                            f"the exact location (village/ward, landmark, and Taluka) for this "
                            f"issue — should I use your saved suggestion ({suggestion_label}), a "
                            "different location, or check your live GPS location?"
                        )
                    else:
                        final_reply = (
                            f"{final_reply.rstrip()} Before I pre-fill the form, could you share "
                            "the exact location (village/ward, landmark, and Taluka) where this "
                            "issue is happening — or let me know if you want to share your live "
                            "GPS location?"
                        )
            elif client_action in {"prompt_evidence_upload", "prefill_grievance_form"}:
                grievance_draft = grievance_draft.model_copy(update={"ready_to_prefill": True})
            if (
                grievance_draft is not None
                and not grievance_draft.locality
                and location_perm_denied
            ):
                if "fill it manually" not in final_reply.lower():
                    final_reply = (
                        f"{final_reply.rstrip()} You denied browser location access, so I kept the "
                        "Locality / Area field blank for you to fill manually."
                    )

        # Whole-draft real-world plausibility & coherence gate before exposing pre-fill.
        if (
            grievance_draft is not None
            and grievance_draft.ready_to_prefill
            and client_action in {"prompt_evidence_upload", "prefill_grievance_form"}
        ):
            if llm_response.coherence_verdict not in {"not_applicable", "valid"}:
                coherence_verdict_out = DraftCoherenceVerdict(
                    is_coherent=False,
                    verdict=llm_response.coherence_verdict,
                    issues=list(llm_response.coherence_issues[:6]),
                    follow_up_question=llm_response.reply[:500] if llm_response.reply else None,
                    problematic_fields=(
                        ["locality", "taluka", "location_confirmation"]
                        if llm_response.coherence_verdict == "implausible_location"
                        else ["description", "title"]
                    ),
                )
            else:
                eval_categories = [
                    {
                        "category_id": c.category_id,
                        "category_name": c.category_name,
                        "subcategory": c.subcategory,
                        "department_name": c.department_name,
                    }
                    for c in catalog_snapshot.categories
                ]
                redact_flag = bool(state.get("redact_cloud"))
                eval_draft = (
                    grievance_draft.model_copy(
                        update={
                            "title": scrub_personal_data_for_cloud(grievance_draft.title),
                            "description": scrub_personal_data_for_cloud(
                                grievance_draft.description
                            ),
                            "locality": scrub_personal_data_for_cloud(grievance_draft.locality),
                            "reference_number": scrub_personal_data_for_cloud(
                                grievance_draft.reference_number
                            ),
                        }
                    )
                    if redact_flag
                    else grievance_draft
                )
                coherence_verdict_out = await verify_draft_coherence(
                    self._provider,
                    draft=eval_draft,
                    citizen_messages=[
                        *[
                            str(m.get("content") or "")
                            for m in state.get("outbound_context", [])
                            if m.get("role") == "user" and m.get("content")
                        ],
                        state.get("outbound_user_message") or payload.content or "",
                    ],
                    locale=llm_response.language,
                    trace_id=trace_id,
                    catalog_categories=eval_categories or None,
                )
            _CATEGORY_ONLY_FIELDS = {
                "category_id",
                "category_name",
                "subcategory",
                "department_name",
            }
            rec_id = (
                (coherence_verdict_out.recommended_category_id or "").strip().lower()
                if coherence_verdict_out is not None
                else ""
            )
            rec_cat = (
                next(
                    (c for c in catalog_snapshot.categories if c.category_id.lower() == rec_id),
                    None,
                )
                if rec_id and catalog_snapshot.categories
                else None
            )
            is_category_only_mismatch = bool(
                coherence_verdict_out is not None
                and not coherence_verdict_out.is_coherent
                and coherence_verdict_out.verdict == "inconsistent"
                and rec_cat is not None
                and coherence_verdict_out.problematic_fields
                and set(coherence_verdict_out.problematic_fields).issubset(_CATEGORY_ONLY_FIELDS)
            )
            if is_category_only_mismatch and rec_cat is not None:
                # Auto-reground when the ONLY issue is a misclassified category and the
                # LLM evaluator selected a verified replacement from the live catalog.
                grievance_draft = grievance_draft.model_copy(
                    update={
                        "category_id": rec_cat.category_id,
                        "category_name": rec_cat.category_name,
                        "subcategory": rec_cat.subcategory,
                        "department_name": rec_cat.department_name,
                        "category_hint": rec_cat.category_name,
                    }
                )
                self._telemetry.emit(
                    "support.draft.category_evaluated",
                    outcome="success",
                    trace_id=trace_id,
                    safe_dimensions={
                        "category_id": rec_cat.category_id,
                        "auto_corrected": True,
                        "locale": llm_response.language,
                    },
                )
            elif coherence_verdict_out is not None and not coherence_verdict_out.is_coherent:
                blocked_for_coherence = True
                if coherence_verdict_out.verdict == "implausible_location":
                    resolved_location_confirmed = False
                    resolved_location_source = "unset"
                grievance_draft = None
                client_action = "none"
                final_reply = (
                    coherence_verdict_out.follow_up_question
                    or default_coherence_fallback_question(
                        coherence_verdict_out.verdict,
                        coherence_verdict_out.issues,
                        llm_response.language,
                    )
                )
                self._telemetry.emit(
                    "support.draft.coherence_blocked",
                    outcome="unresolved",
                    trace_id=trace_id,
                    safe_dimensions={
                        "verdict": coherence_verdict_out.verdict,
                        "locale": llm_response.language,
                        "issue_count": len(coherence_verdict_out.issues),
                    },
                )
            elif (
                coherence_verdict_out is not None
                and coherence_verdict_out.is_coherent
                and rec_cat is not None
                and rec_cat.category_id.lower() != grievance_draft.category_id.strip().lower()
            ):
                grievance_draft = grievance_draft.model_copy(
                    update={
                        "category_id": rec_cat.category_id,
                        "category_name": rec_cat.category_name,
                        "subcategory": rec_cat.subcategory,
                        "department_name": rec_cat.department_name,
                        "category_hint": rec_cat.category_name,
                    }
                )
                self._telemetry.emit(
                    "support.draft.category_evaluated",
                    outcome="success",
                    trace_id=trace_id,
                    safe_dimensions={
                        "category_id": rec_cat.category_id,
                        "auto_corrected": False,
                        "locale": llm_response.language,
                    },
                )

        # B01: Model-first evidence policy with mixed-complaint physical-hazard safety check.
        computed_evidence_policy: EvidencePolicy = assess_evidence_policy(
            category_name=grievance_draft.category_name if grievance_draft else "",
            subcategory=grievance_draft.subcategory if grievance_draft else "",
            title=grievance_draft.title if grievance_draft else "",
            description=(
                grievance_draft.description if grievance_draft else (payload.content or "")
            ),
            model_hint=llm_response.evidence_policy_hint,
        )
        has_any_staged_evidence = bool(
            (payload.client_context and payload.client_context.has_staged_evidence)
            or any(a.attachable_to_form for a in state.get("merged_attachments", []))
        )
        if (
            client_action == "prompt_evidence_upload"
            and grievance_draft is not None
            and (has_any_staged_evidence or computed_evidence_policy == "optional_not_typical")
        ):
            client_action = "prefill_grievance_form"
        elif (
            client_action == "prompt_evidence_upload"
            and grievance_draft is not None
            and grievance_draft.ready_to_prefill
        ):
            # Ensure reply never contradicts the visible optional-evidence prompt (B01)
            final_reply = build_draft_evidence_prompt(grievance_draft, locale)

        if has_draft_signal:
            # Clear active spotlight highlight during Q&A drafting unless navigation was requested
            if (
                blocked_for_unconfirmed_location
                or blocked_for_coherence
                or llm_response.draft_stage == "gathering_info"
                or not consulted_nav
            ):
                dynamic_guide_action = None
            if next_guidance_state.status in {"GUIDING", "WAITING_FOR_USER", "PAUSED"}:
                next_guidance_state = next_guidance_state.model_copy(
                    update={"status": "IDLE", "highlighted_target": None}
                )
            next_stage: Literal["idle", "gathering_info", "ready_to_prefill"] = (
                "gathering_info"
                if (blocked_for_unconfirmed_location or blocked_for_coherence)
                else (
                    "ready_to_prefill"
                    if (grievance_draft is not None and grievance_draft.ready_to_prefill)
                    or (
                        llm_response.draft_stage == "ready_to_prefill"
                        and resolved_location_confirmed
                    )
                    else "gathering_info"
                )
            )
            lifecycle_stage: DraftLifecycleStage = (
                "awaiting_location_confirmation"
                if (
                    blocked_for_unconfirmed_location
                    or (
                        blocked_for_coherence
                        and coherence_verdict_out is not None
                        and coherence_verdict_out.verdict == "implausible_location"
                    )
                )
                else (
                    "optional_evidence_decision"
                    if client_action == "prompt_evidence_upload" and grievance_draft is not None
                    else (
                        "ready_to_review" if next_stage == "ready_to_prefill" else "gathering_info"
                    )
                )
            )
            still_collecting = (
                next_stage == "gathering_info" or client_action == "prompt_evidence_upload"
            )
            cc = payload.client_context
            safe_confirmed_gps_addr = (
                (cc.gps_address or "").strip()
                if cc is not None and cc.gps_available is True
                else ""
            )
            next_missing = list(llm_response.missing_fields[:12])
            if blocked_for_unconfirmed_location:
                for field_name in ("taluka", "locality", "location_confirmation"):
                    if field_name not in next_missing:
                        next_missing.append(field_name)
            if blocked_for_coherence and coherence_verdict_out is not None:
                for field_name in coherence_verdict_out.problematic_fields:
                    if field_name not in next_missing:
                        next_missing.append(field_name)
            clear_implausible_loc = bool(
                blocked_for_coherence
                and coherence_verdict_out is not None
                and coherence_verdict_out.verdict == "implausible_location"
            )
            # Bind newly uploaded turn attachments strictly to the active draft ID.
            turn_att_ids = [
                att.attachment_id
                for att in state.get("turn_attachments", [])
                if att.attachable_to_form
            ]
            draft_att_ids = list(prev_draft_state.attachment_ids)
            for aid in turn_att_ids:
                if aid not in draft_att_ids:
                    draft_att_ids.append(aid)
            if next_active_draft_id and turn_att_ids:
                updated_merged: list[SessionAttachmentSummary] = []
                for att in state.get("merged_attachments", []):
                    if att.attachment_id in turn_att_ids and not att.draft_id:
                        updated_merged.append(
                            att.model_copy(update={"draft_id": next_active_draft_id})
                        )
                    else:
                        updated_merged.append(att)
                state["merged_attachments"] = updated_merged

            cc_gps = payload.client_context
            gps_lat = (
                cc_gps.gps_latitude
                if cc_gps is not None and cc_gps.gps_available is True
                else prev_draft_state.latitude
            )
            gps_lng = (
                cc_gps.gps_longitude
                if cc_gps is not None and cc_gps.gps_available is True
                else prev_draft_state.longitude
            )
            gps_acc = (
                cc_gps.gps_accuracy_metres
                if cc_gps is not None and cc_gps.gps_available is True
                else prev_draft_state.accuracy_metres
            )
            gps_ts = (
                cc_gps.gps_captured_at
                if cc_gps is not None and cc_gps.gps_available is True
                else prev_draft_state.location_captured_at
            )
            ev_status = (
                "attached"
                if draft_att_ids
                else (
                    "optional_offered"
                    if client_action == "prompt_evidence_upload"
                    else prev_draft_state.evidence_status
                )
            )
            meta_draft = grievance_draft or llm_response.grievance_draft
            if (
                not resolved_location_confirmed
                and not blocked_for_unconfirmed_location
                and not clear_implausible_loc
                and prev_draft_state.location_confirmed
                and prev_draft_state.location_source
                in {"current_turn_text", "live_gps_confirmed", "user_confirmed_suggestion"}
            ):
                resolved_location_confirmed = True
                resolved_location_source = prev_draft_state.location_source
            elif (
                not resolved_location_confirmed
                and not blocked_for_unconfirmed_location
                and not clear_implausible_loc
                and meta_draft is not None
                and meta_draft.location_confirmed
                and meta_draft.location_source
                in {"current_turn_text", "live_gps_confirmed", "user_confirmed_suggestion"}
            ):
                resolved_location_confirmed = True
                resolved_location_source = meta_draft.location_source
            clear_loc = clear_implausible_loc or blocked_for_unconfirmed_location
            next_draft_id_val = next_active_draft_id or prev_draft_state.draft_id or new_draft_id()
            next_active_draft_id = next_draft_id_val
            next_draft_state = GrievanceDraftProgressState(
                draft_id=next_draft_id_val,
                version=prev_draft_state.version + 1,
                label=(
                    (llm_response.new_draft_label or "").strip()[:120]
                    or prev_draft_state.label
                    or derive_draft_label(prev_draft_state)
                ),
                active=still_collecting,
                stage=next_stage,
                lifecycle_stage=lifecycle_stage,
                evidence_policy=computed_evidence_policy,
                evidence_status=ev_status,  # type: ignore[arg-type]
                qa_rounds=min(prev_draft_state.qa_rounds + 1, 20),
                category_id=(
                    meta_draft.category_id if meta_draft else prev_draft_state.category_id
                ),
                category_name=(
                    meta_draft.category_name
                    if meta_draft
                    else prev_draft_state.category_name
                ),
                subcategory=(
                    meta_draft.subcategory if meta_draft else prev_draft_state.subcategory
                ),
                department_name=(
                    meta_draft.department_name
                    if meta_draft
                    else prev_draft_state.department_name
                ),
                district_name=prev_draft_state.district_name,
                jurisdiction_id=(
                    ""
                    if clear_loc
                    else (
                        (meta_draft.jurisdiction_id if meta_draft else "")
                        or (
                            prev_draft_state.jurisdiction_id
                            if prev_draft_state.location_confirmed
                            else ""
                        )
                    )
                ),
                taluka_name=(
                    ""
                    if clear_loc
                    else (
                        (meta_draft.taluka_name if meta_draft else "")
                        or (
                            prev_draft_state.taluka_name
                            if prev_draft_state.location_confirmed
                            else ""
                        )
                    )
                ),
                locality=(
                    ""
                    if clear_loc
                    else (
                        (meta_draft.locality if meta_draft else "")
                        or (
                            prev_draft_state.locality
                            if prev_draft_state.location_confirmed
                            else ""
                        )
                        or safe_confirmed_gps_addr
                    )
                ),
                latitude=None if clear_implausible_loc else gps_lat,
                longitude=None if clear_implausible_loc else gps_lng,
                accuracy_metres=None if clear_implausible_loc else gps_acc,
                location_captured_at=None if clear_implausible_loc else gps_ts,
                location_source=resolved_location_source,  # type: ignore[arg-type]
                location_confirmed=resolved_location_confirmed,
                incident_date=sanitize_incident_date_value(
                    (grievance_draft.incident_date if grievance_draft else None)
                    or prev_draft_state.incident_date
                ),
                incident_duration=sanitize_incident_duration_value(
                    (grievance_draft.incident_duration if grievance_draft else None)
                    or prev_draft_state.incident_duration
                ),
                reference_number=(
                    (grievance_draft.reference_number if grievance_draft else "")
                    or prev_draft_state.reference_number
                ),
                desired_outcome=(
                    (grievance_draft.desired_outcome if grievance_draft else "")
                    or prev_draft_state.desired_outcome
                ),
                sensitive=prev_draft_state.sensitive,
                identity_hiding=prev_draft_state.identity_hiding,
                attachment_ids=draft_att_ids[:10],
                submission_ref=prev_draft_state.submission_ref,
                missing_fields=next_missing[:12],
                known_facts=merged_facts,
            )
            next_drafts[next_draft_id_val] = next_draft_state
            if next_draft_id_val not in next_draft_order:
                next_draft_order.append(next_draft_id_val)
            next_active_task: Literal["none", "grievance_drafting", "ui_guidance"] = (
                "grievance_drafting" if still_collecting else "none"
            )
        else:
            next_draft_state = (
                prev_draft_state
                if intent_id
                in {
                    "support.personal_grievance_status",
                    "support.human_handoff",
                    "support.callback_request",
                }
                else GrievanceDraftProgressState()
            )
            next_active_task = (
                "ui_guidance"
                if dynamic_guide_action is not None
                or next_guidance_state.status in {"GUIDING", "WAITING_FOR_USER"}
                else (session.conversation_state.active_task if next_draft_state.active else "none")
            )

        attach_uploaded_files_to_form = False
        turn_attachments = state.get("turn_attachments", [])
        merged_attachments = state.get(
            "merged_attachments", list(session.conversation_state.session_attachments)
        )
        # Never attach files belonging to a different draft!
        attachable_session_files = [
            a
            for a in merged_attachments
            if a.attachable_to_form
            and (not a.draft_id or not next_active_draft_id or a.draft_id == next_active_draft_id)
        ]
        turn_is_receipt_only = bool(turn_attachments) and all(
            a.attachment_purpose == "receipt_status" for a in turn_attachments
        )
        if (
            (grievance_draft is not None and grievance_draft.ready_to_prefill)
            or client_action == "prefill_grievance_form"
        ) and not turn_is_receipt_only:
            if llm_response.attach_uploaded_files_to_form or attachable_session_files:
                attach_uploaded_files_to_form = True

        failed_or_rejected = [
            att for att in turn_attachments if att.analysis_status in {"failed", "rejected"}
        ]
        if failed_or_rejected:
            failed_details = "; ".join(
                f"{att.filename}: {att.error_reason or 'could not be processed'}"
                for att in failed_or_rejected
            )
            final_reply = (
                f"{final_reply.rstrip()}\n\n"
                f"Note on attached files: I could not automatically process/attach "
                f"{failed_details}. Please upload those file(s) manually in the Evidence "
                "Attachments section on the form."
            )

        # B09: Lightweight pre-return validation (zero extra LLM call)
        validated = validate_and_reconcile_turn_response(
            reply=final_reply,
            locale=llm_response.language,
            client_action=client_action,
            grievance_draft=grievance_draft,
            has_draft_preview_visible=bool(
                grievance_draft is not None and grievance_draft.ready_to_prefill
            ),
            location_confirmed=resolved_location_confirmed,
            dynamic_guide_action=dynamic_guide_action,
            page_observation=payload.page_observation,
            is_drafting_turn=bool(
                has_draft_signal
                and (client_action != "none" or next_draft_state.stage == "gathering_info")
                and not consulted_nav
            ),
        )
        final_reply = validated.reply
        dynamic_guide_action = validated.dynamic_guide_action

        public_information_payload: dict[str, Any] | None = None
        for output in tool_outputs:
            pub_info = output.get("public_information")
            if isinstance(pub_info, dict):
                public_information_payload = pub_info
                break

        # Reconcile multi-intent list & produce coverage report (no extra LLM call).
        resolved_intents: list[RequestIntentItem] = []
        raw_intents = (
            list(llm_response.intents)
            if llm_response.intents
            else [
                RequestIntentItem(
                    intent_id="req_1",
                    intent_type=intent_id,
                    requested_action="",
                    status=(
                        "declined_unsupported"
                        if intent_id == "support.unsupported"
                        else (
                            "needs_clarification"
                            if llm_response.clarification_needed
                            else "executed"
                        )
                    ),
                )
            ]
        )
        for item in raw_intents:
            st = item.status
            if item.requires_auth and state.get("citizen") is None:
                st = "blocked_auth"
            elif st == "pending":
                st = (
                    "declined_unsupported"
                    if item.intent_type == "support.unsupported"
                    else (
                        "needs_clarification" if llm_response.clarification_needed else "executed"
                    )
                )
            resolved_intents.append(item.model_copy(update={"status": st}))

        already_known_fields: set[str] = set()
        if next_draft_state.location_confirmed and (
            next_draft_state.locality or next_draft_state.taluka_name
        ):
            already_known_fields.add("location")
        if next_draft_state.incident_duration:
            already_known_fields.add("incident_duration")
        if next_draft_state.desired_outcome:
            already_known_fields.add("desired_outcome")
        coverage_report = evaluate_turn_coverage_and_consistency(
            intents=resolved_intents,
            reply=final_reply,
            active_draft_id=next_active_draft_id,
            location_confirmed=resolved_location_confirmed,
            location_source=resolved_location_source,
            submission_ref=next_draft_state.submission_ref,
            grievance_draft=grievance_draft,
            already_known_fields=already_known_fields,
            asked_missing_fields=list(next_draft_state.missing_fields),
        )

        return {
            "final_reply": final_reply,
            "deduped_actions": deduped_actions,
            "active_ref": active_ref,
            "dynamic_guide_action": dynamic_guide_action,
            "next_guidance_state": next_guidance_state,
            "next_active_task": next_active_task,
            "next_draft_state": next_draft_state,
            "next_active_draft_id": next_active_draft_id,
            "next_drafts": next_drafts,
            "next_draft_order": next_draft_order,
            "resolved_intents": resolved_intents,
            "coverage_report": coverage_report,
            "stale_ignored": stale_ignored,
            "client_action": client_action,
            "grievance_draft": grievance_draft,
            "attach_uploaded_files_to_form": attach_uploaded_files_to_form,
            "public_information": public_information_payload,
        }

    async def _node_commit_turn(self, state: SupportTurnGraphState) -> dict[str, Any]:
        """Atomically persist conversation turn, tool summaries, AND updated guidance_state."""
        session = state["session"]
        locale = state["locale"]
        now = state["now"]
        trace_id = state["trace_id"]
        auth_state = state["auth_state"]
        user_msg_record = state["user_msg_record"]
        terminal_kind = state.get("terminal_kind", "none")

        if terminal_kind in {"emergency", "injection"}:
            intent_id = state["intent_id"]
            reply_text = state["final_reply"]
            assistant_msg = SupportMessageRecord(
                message_id=uuid.uuid4(),
                session_id=session.session_id,
                turn_index=len(session.messages) + 1,
                role="assistant",
                content=reply_text,
                language=locale,
                intent=intent_id,
                created_at=now,
            )
            next_state = self._memory.update_state(
                session.conversation_state,
                intent=intent_id,
                clarification_needed=False,
                language=locale,
            )
            self._sessions.append_turn_messages(
                session,
                new_messages=[user_msg_record, assistant_msg],
                updated_state=next_state,
                preferred_language=locale,
                now=now,
            )
            return {
                "response": SupportMessageResponse(
                    message_id=assistant_msg.message_id,
                    session_id=session.session_id,
                    intent=intent_id,
                    confidence_band="high",
                    clarification_needed=False,
                    reply=reply_text,
                    language=locale,
                    suggested_actions=state.get("deduped_actions", []),
                    emergency_bypass_triggered=(terminal_kind == "emergency"),
                    trace_id=trace_id,
                )
            }

        llm_response = state["llm_response"]
        intent_id = state["intent_id"]
        citations = state.get("citations", [])
        tool_summaries = state.get("tool_summaries", [])
        final_reply = state["final_reply"]
        next_guidance_state = state["next_guidance_state"]

        assistant_msg = SupportMessageRecord(
            message_id=uuid.uuid4(),
            session_id=session.session_id,
            turn_index=len(session.messages) + 1,
            role="assistant",
            content=final_reply,
            language=llm_response.language,
            intent=intent_id,
            citations=citations,
            tool_calls_summary=tool_summaries,
            created_at=now,
        )
        next_state = self._memory.update_state(
            session.conversation_state,
            intent=intent_id,
            clarification_needed=llm_response.clarification_needed,
            language=llm_response.language,
            active_grievance_ref=state.get("active_ref"),
            guidance_state=next_guidance_state,
            active_task=state.get("next_active_task"),
            draft_state=state.get("next_draft_state"),
            active_draft_id=state.get("next_active_draft_id"),
            drafts=state.get("next_drafts"),
            draft_order=state.get("next_draft_order"),
            last_turn_request_id=state["payload"].request_id,
            last_turn_intents=state.get("resolved_intents"),
            session_attachments=state.get("merged_attachments"),
        )
        self._sessions.append_turn_messages(
            session,
            new_messages=[user_msg_record, assistant_msg],
            updated_state=next_state,
            preferred_language=llm_response.language,
            now=now,
        )

        draft_summaries: list[GrievanceDraftSummary] = build_draft_summaries(next_state)
        elapsed_ms = (
            int((time.perf_counter() - state["started_at"]) * 1000)
            if state.get("started_at")
            else 0
        )
        self._telemetry.emit(
            "support.turn.profile",
            outcome="success",
            trace_id=trace_id,
            safe_dimensions={
                "elapsed_ms": elapsed_ms,
                "tool_count": len(tool_summaries),
                "intent_count": len(state.get("resolved_intents") or []),
                "draft_count": len(draft_summaries),
                "stale_ignored": bool(state.get("stale_ignored")),
            },
        )
        self._telemetry.emit(
            "support.response.generated",
            outcome="unresolved" if llm_response.clarification_needed else "success",
            trace_id=trace_id,
            safe_dimensions={
                "intent": intent_id,
                "locale": llm_response.language,
                "auth_state": auth_state,
                "tool_count": len(tool_summaries),
                "citations_count": len(citations),
                "provider_used": state.get("provider_used"),
                "fallback_used": state.get("fallback_used", False),
            },
        )

        next_ds = state.get("next_draft_state")
        return {
            "response": SupportMessageResponse(
                message_id=assistant_msg.message_id,
                session_id=session.session_id,
                intent=intent_id,
                confidence_band=llm_response.confidence_band,
                clarification_needed=llm_response.clarification_needed,
                reply=final_reply,
                language=llm_response.language,
                citations=citations,
                suggested_actions=state.get("deduped_actions", []),
                tool_executions=tool_summaries,
                guide_instruction=None,
                dynamic_guide_action=state.get("dynamic_guide_action"),
                guidance_state=next_guidance_state,
                grievance_draft=state.get("grievance_draft"),
                draft_state=next_ds,
                active_draft_id=next_state.active_draft_id,
                draft_version=next_ds.version if next_ds is not None else None,
                draft_summaries=draft_summaries,
                intents=state.get("resolved_intents") or [],
                request_id=state["payload"].request_id,
                stale_ignored=bool(state.get("stale_ignored")),
                coverage_report=state.get("coverage_report"),
                client_action=state.get("client_action", "none"),
                attach_uploaded_files_to_form=state.get("attach_uploaded_files_to_form", False),
                attachments=state.get("turn_attachments", []),
                public_information=state.get("public_information"),
                emergency_bypass_triggered=False,
                handoff_recommended=llm_response.handoff_recommended,
                provider_used=state.get("provider_used"),
                model_used=state.get("model_used"),
                fallback_used=state.get("fallback_used", False),
                trace_id=trace_id,
            )
        }

    async def run_turn(
        self,
        *,
        session: SupportSessionRecord,
        citizen: AuthenticatedCitizen | None,
        payload: SendSupportMessageRequest,
        locale: SupportedLocale,
        auth_state: str,
        trace_id: str,
        now: datetime,
        user_msg_record: SupportMessageRecord,
        attachment_batch: AttachmentBatchAnalysis | None = None,
    ) -> SupportMessageResponse:
        config = {"configurable": {"thread_id": f"turn:{session.session_id}"}}
        result = await self._graph.ainvoke(
            {
                "session": session,
                "citizen": citizen,
                "payload": payload,
                "locale": locale,
                "auth_state": auth_state,
                "trace_id": trace_id,
                "now": now,
                "user_msg_record": user_msg_record,
                "attachment_batch": attachment_batch,
                "started_at": time.perf_counter(),
            },
            config=config,
        )
        return result["response"]


__all__ = [
    "GuidanceLoopGraphState",
    "GuidanceLoopLangGraphRunner",
    "SupportTurnGraphState",
    "SupportTurnLangGraphRunner",
    "_detect_loading_state",
    "_format_live_elements_prompt",
    "_synthesize_grievance_draft",
]
