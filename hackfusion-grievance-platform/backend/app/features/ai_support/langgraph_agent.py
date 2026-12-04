"""LangGraph-backed Multi-Step Citizen Support & Guidance Agent Harness.

Inspired by event-sourced server-harness agent architectures (e.g. MausBot/OpenMausBot):
- Thread-scoped LangGraph StateGraphs with MemorySaver checkpointing per session_id.
- Graph 1 (SupportTurnGraph): Safety gate -> Context prep -> Model -> Allow-listed Tools ->
  Semantic Navigation/Guidance resolution -> Atomic session persistence.
- Graph 2 (GuidanceLoopGraph): Live DOM observation ingestion -> Progress verification ->
  Async-load-aware multi-step planning -> Atomic guidance checkpointing.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime
from typing import Any, Literal, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from app.core.auth import AuthenticatedCitizen
from app.features.ai_support.app_navigator_agent import NavigationResolution, NavigationSubAgent
from app.features.ai_support.catalog_drafting import (
    is_civic_problem_text,
    synthesize_unified_grievance_draft,
)
from app.features.ai_support.config import AiSupportSettings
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
    sanitize_assistant_reply,
    sanitize_suggested_actions,
    scrub_personal_data_for_cloud,
)
from app.features.ai_support.guidance_planner import evaluate_guidance_progress
from app.features.ai_support.intent import is_tool_allowed_for_intent, resolve_intent
from app.features.ai_support.memory import BoundedMemoryManager
from app.features.ai_support.provider import (
    SupportLLMProvider,
    SupportLLMRequest,
    SupportLLMResponse,
)
from app.features.ai_support.schemas import (
    CitationItem,
    DynamicGuideAction,
    GuidanceObserveResponse,
    GuidanceSessionState,
    PrefilledGrievanceDraft,
    SafePageObservationPayload,
    SendSupportMessageRequest,
    SuggestedAction,
    SupportedLocale,
    SupportMessageRecord,
    SupportMessageResponse,
    SupportSessionRecord,
    ToolExecutionSummary,
)
from app.features.ai_support.session_manager import SupportSessionManager
from app.features.ai_support.telemetry import InMemoryTelemetryEmitter
from app.features.ai_support.tool_registry import SupportToolRegistry
from app.features.ai_support.tool_validation import ToolExecutionContext

logger = logging.getLogger(__name__)


def _synthesize_grievance_draft(raw_text: str) -> PrefilledGrievanceDraft | None:
    """Build a structured prefilled draft grounded in Category Master when describing an issue."""
    return synthesize_unified_grievance_draft(raw_text)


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
    return any(p in lower for p in count_phrases) and not any(
        ov in lower for ov in list_overrides
    )


def _format_live_elements_prompt(obs: SafePageObservationPayload) -> str:
    """Format up to 60 live DOM elements, putting main-content actions first so none get lost."""
    main_els = [e for e in obs.elements if e.position_region != "sidebar"]
    nav_els = [e for e in obs.elements if e.position_region == "sidebar"]
    ordered = (main_els + nav_els)[:60]
    el_summary = "; ".join(
        f"{e.element_id}({e.element_type},{e.position_region},{e.tone_hint},"
        f"{'enabled' if e.enabled else 'disabled'}):{e.label}"
        for e in ordered
    )
    return (
        f"Live page: route={obs.route}, stage={obs.workflow_stage}, "
        f"dialogs={obs.open_dialogs}, visible_elements=[{el_summary}]."
    )


def _detect_loading_state(obs: SafePageObservationPayload) -> bool:
    """Detect active async loading indicators in the observed page DOM."""
    if any("loading" in (dlg or "").lower() for dlg in obs.open_dialogs):
        return True
    for el in obs.elements:
        lbl = el.label.lower()
        if "loading" in lbl or "fetching" in lbl or el.element_id.endswith("_loading"):
            return True
    return False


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

    # Safety & Guardrail routing
    terminal_kind: Literal["none", "emergency", "injection", "provider_error"]
    redact_cloud: bool
    sys_prompt: str
    outbound_user_message: str
    outbound_context: list[dict[str, str]]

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

    # Composed outputs & persisted guidance
    final_reply: str
    deduped_actions: list[SuggestedAction]
    dynamic_guide_action: DynamicGuideAction | None
    next_guidance_state: GuidanceSessionState
    grievance_draft: PrefilledGrievanceDraft | None
    response: SupportMessageResponse


class GuidanceLoopGraphState(TypedDict, total=False):
    """Typed LangGraph state for multi-step live DOM guidance observation & replanning."""

    session: SupportSessionRecord
    observation: SafePageObservationPayload
    user_action_hint: str | None
    locale: SupportedLocale

    cur_state: GuidanceSessionState
    clicked_id: str | None
    loading_detected: bool
    route_changed: bool
    next_state: GuidanceSessionState
    action: DynamicGuideAction | None
    replan_needed: bool
    needs_next_step: bool
    response: GuidanceObserveResponse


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
            self._telemetry.emit(
                "support.safety.triggered",
                outcome="blocked",
                trace_id=trace_id,
                safe_dimensions={
                    "rule": "prompt_injection_probe",
                    "locale": locale,
                    "auth_state": auth_state,
                },
            )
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

        return {"terminal_kind": "none"}

    async def _node_prepare_context(self, state: SupportTurnGraphState) -> dict[str, Any]:
        session = state["session"]
        payload = state["payload"]
        locale = state["locale"]

        redact_cloud = (
            self._settings.provider in {"gemini", "openai_compatible"}
            and not self._settings.allow_personal_data_to_cloud_llm
        )
        context_window = self._memory.build_context_window(
            session.messages,
            session.conversation_state,
            redact_personal_turns=redact_cloud,
        )
        outbound_user_message = (
            scrub_personal_data_for_cloud(payload.content) if redact_cloud else payload.content
        )
        outbound_context = (
            [
                {"role": m["role"], "content": scrub_personal_data_for_cloud(m["content"])}
                for m in context_window.messages
            ]
            if redact_cloud
            else context_window.messages
        )
        sys_prompt = build_system_prompt(locale)
        if payload.page_observation is not None:
            sys_prompt = f"{sys_prompt} {_format_live_elements_prompt(payload.page_observation)}"

        return {
            "redact_cloud": redact_cloud,
            "outbound_user_message": outbound_user_message,
            "outbound_context": outbound_context,
            "sys_prompt": sys_prompt,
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
        )

        for proposed in llm_response.proposed_tool_calls[: self._settings.max_tool_calls_per_turn]:
            self._telemetry.emit(
                "support.tool.proposed",
                outcome="success",
                trace_id=trace_id,
                safe_dimensions={"tool_name": proposed.tool_name, "intent": intent_id},
            )
            if not is_tool_allowed_for_intent(intent_id, proposed.tool_name):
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

            self._telemetry.emit(
                "support.tool.validated",
                outcome="success",
                trace_id=trace_id,
                safe_dimensions={"tool_name": proposed.tool_name},
            )
            result = await self._tools.execute_tool(
                proposed.tool_name,
                proposed.arguments,
                tool_ctx,
            )
            tool_summaries.append(result.summary)
            if result.summary.status == "succeeded":
                self._telemetry.emit(
                    "support.tool.succeeded",
                    outcome="success",
                    trace_id=trace_id,
                    safe_dimensions={
                        "tool_name": proposed.tool_name,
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
                        "tool_name": proposed.tool_name,
                        "error_code": result.summary.error_code,
                    },
                )

        return {
            "tool_summaries": tool_summaries,
            "citations": citations,
            "tool_outputs": tool_outputs,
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

        final_reply = self._compose_reply(llm_response, tool_summaries, compose_outputs, locale)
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

        consulted_nav = any(
            t.tool_name == "consult_navigation_agent" for t in tool_summaries
        )
        if dynamic_guide_action is None and (
            consulted_nav
            or (
                intent_id
                in {
                    "support.app_navigation",
                    "support.submission_guidance",
                    "support.general_help",
                }
                and payload.page_observation is not None
            )
        ):
            recent_ctx = " ".join(m["content"] for m in state.get("outbound_context", [])[-2:])
            nav_goal = f"{payload.content} ({recent_ctx})" if recent_ctx else payload.content
            # Start fresh milestones unless the user explicitly asks to continue
            cont_phrases = ("next step", "continue", "what next", "after")
            is_continue = any(k in payload.content.lower() for k in cont_phrases)
            seed_state = (
                next_guidance_state
                if is_continue and next_guidance_state.goal
                else GuidanceSessionState(
                    status="PLANNING",
                    goal=payload.content[:300],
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
                # Preserve exact user message as goal for subsequent observation steps
                next_guidance_state = nav_res.guidance_state.model_copy(
                    update={"goal": payload.content[:300]}
                )

        grievance_draft = llm_response.grievance_draft
        issue_source = payload.content
        prior_citizen = [
            m["content"]
            for m in state.get("outbound_context", [])
            if m.get("role") == "user" and m.get("content")
        ]
        if not is_civic_problem_text(issue_source) and prior_citizen:
            for candidate in reversed(prior_citizen):
                if is_civic_problem_text(candidate):
                    issue_source = candidate
                    break
        should_synthesize = (
            grievance_draft is not None
            or intent_id == "support.submission_guidance"
            or (
                intent_id in {"support.general_help", "support.ambiguous"}
                and is_civic_problem_text(issue_source)
            )
        )
        if should_synthesize:
            enriched = synthesize_unified_grievance_draft(
                issue_source,
                existing_draft=grievance_draft,
            )
            if enriched is not None:
                grievance_draft = enriched

        return {
            "final_reply": final_reply,
            "deduped_actions": deduped_actions,
            "active_ref": active_ref,
            "dynamic_guide_action": dynamic_guide_action,
            "next_guidance_state": next_guidance_state,
            "grievance_draft": grievance_draft,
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
        )
        self._sessions.append_turn_messages(
            session,
            new_messages=[user_msg_record, assistant_msg],
            updated_state=next_state,
            preferred_language=llm_response.language,
            now=now,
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
            },
            config=config,
        )
        return result["response"]


class GuidanceLoopLangGraphRunner:
    """Compiled LangGraph state machine for multi-step UI guidance observation & replanning."""

    def __init__(
        self,
        *,
        session_manager: SupportSessionManager,
        provider: SupportLLMProvider,
    ) -> None:
        self._sessions = session_manager
        self._navigator = NavigationSubAgent(provider)
        self._checkpointer = MemorySaver()
        self._graph = self._compile_graph()

    def _compile_graph(self):
        graph = StateGraph(GuidanceLoopGraphState)
        graph.add_node("ingest_observation", self._node_ingest_observation)
        graph.add_node("evaluate_progress", self._node_evaluate_progress)
        graph.add_node("plan_next_step", self._node_plan_next_step)
        graph.add_node("commit_guidance", self._node_commit_guidance)

        graph.add_edge(START, "ingest_observation")
        graph.add_edge("ingest_observation", "evaluate_progress")
        graph.add_conditional_edges(
            "evaluate_progress",
            self._route_after_evaluate,
            {"plan": "plan_next_step", "commit": "commit_guidance"},
        )
        graph.add_edge("plan_next_step", "commit_guidance")
        graph.add_edge("commit_guidance", END)

        return graph.compile(checkpointer=self._checkpointer)

    def _route_after_evaluate(self, state: GuidanceLoopGraphState) -> str:
        if state.get("needs_next_step") and state.get("action") is None:
            cur_state = state["cur_state"]
            if cur_state.goal:
                return "plan"
        return "commit"

    async def _node_ingest_observation(self, state: GuidanceLoopGraphState) -> dict[str, Any]:
        session = state["session"]
        observation = state["observation"]
        hint = state.get("user_action_hint")
        cur_state = session.conversation_state.guidance_state

        clicked_id: str | None = None
        if hint:
            actions = [*cur_state.observed_actions, hint][-20:]
            milestones = list(cur_state.completed_milestones)
            if hint.startswith("clicked:"):
                clicked_id = hint.split(":", 1)[1].strip()
                if clicked_id and clicked_id not in milestones:
                    milestones.append(clicked_id)
            cur_state = cur_state.model_copy(
                update={"observed_actions": actions, "completed_milestones": milestones[-20:]}
            )

        loading_detected = _detect_loading_state(observation)
        route_changed = observation.route != cur_state.current_route
        return {
            "cur_state": cur_state,
            "clicked_id": clicked_id,
            "loading_detected": loading_detected,
            "route_changed": route_changed,
        }

    async def _node_evaluate_progress(self, state: GuidanceLoopGraphState) -> dict[str, Any]:
        cur_state = state["cur_state"]
        observation = state["observation"]
        locale = state["locale"]
        clicked_id = state.get("clicked_id")
        route_changed = state.get("route_changed", False)

        next_state, action, replan = evaluate_guidance_progress(
            cur_state,
            observation,
            locale=locale,
        )
        needs_next_step = bool(
            clicked_id
            or (replan and route_changed)
            or (
                cur_state.status in {"GUIDING", "REPLANNING", "VERIFYING"}
                and cur_state.highlighted_target is None
            )
        )
        return {
            "next_state": next_state,
            "action": action,
            "replan_needed": replan,
            "needs_next_step": needs_next_step,
        }

    async def _node_plan_next_step(self, state: GuidanceLoopGraphState) -> dict[str, Any]:
        cur_state = state["cur_state"]
        next_state = state["next_state"]
        observation = state["observation"]
        locale = state["locale"]
        clicked_id = state.get("clicked_id")
        loading_detected = state.get("loading_detected", False)

        nav_res: NavigationResolution = await self._navigator.resolve(
            goal=cur_state.goal or "",
            locale=locale,
            observation=observation,
            prior_guidance_state=next_state,
        )
        if (
            nav_res.action is not None
            and nav_res.action.target_id not in cur_state.completed_milestones
        ):
            # Preserve VERIFYING on unexpected route change without an explicit target click
            next_status = (
                "WAITING_FOR_USER"
                if (clicked_id or cur_state.status in {"REPLANNING", "VERIFYING"})
                else next_state.status
            )
            updated_state = next_state.model_copy(
                update={
                    "status": next_status,
                    "highlighted_target": nav_res.action.target_id,
                    "recommended_action": nav_res.action.explanation[:240],
                    "expected_outcome": nav_res.action.expected_outcome,
                    "retry_count": 0,
                }
            )
            return {"action": nav_res.action, "next_state": updated_state}

        if nav_res.status_hint == "completed":
            updated_state = next_state.model_copy(
                update={"status": "COMPLETED", "highlighted_target": None, "retry_count": 0}
            )
            return {
                "next_state": updated_state,
                "action": DynamicGuideAction(
                    action="complete",
                    explanation=(nav_res.explanation or "Guided steps completed.")[:600],
                    language=locale,
                ),
            }

        if clicked_id or cur_state.status in {"REPLANNING", "VERIFYING"}:
            # Wait patiently while the destination view is loading over the network
            if loading_detected or nav_res.status_hint == "waiting_for_page":
                updated_state = next_state.model_copy(
                    update={
                        "status": "REPLANNING",
                        "highlighted_target": None,
                        "retry_count": min(cur_state.retry_count + 1, 4),
                    }
                )
                return {"next_state": updated_state}

            retries = cur_state.retry_count + 1
            if retries >= 8:
                if cur_state.completed_milestones:
                    updated_state = next_state.model_copy(
                        update={"status": "COMPLETED", "highlighted_target": None, "retry_count": 0}
                    )
                    return {
                        "next_state": updated_state,
                        "action": DynamicGuideAction(
                            action="complete",
                            explanation="Guided workflow completed on the current screen.",
                            language=locale,
                        ),
                    }
                updated_state = next_state.model_copy(
                    update={"status": "BLOCKED", "highlighted_target": None, "retry_count": 0}
                )
                return {
                    "next_state": updated_state,
                    "action": DynamicGuideAction(
                        action="stop",
                        explanation=(
                            nav_res.explanation
                            or "Could not locate the next control for your request on this page."
                        )[:600],
                        language=locale,
                    ),
                }

            updated_state = next_state.model_copy(
                update={
                    "status": "REPLANNING",
                    "highlighted_target": None,
                    "retry_count": retries,
                }
            )
            return {"next_state": updated_state}

        return {}

    async def _node_commit_guidance(self, state: GuidanceLoopGraphState) -> dict[str, Any]:
        session = state["session"]
        next_state = state["next_state"]
        action = state.get("action")
        replan = state.get("replan_needed", False)

        updated_conv = session.conversation_state.model_copy(update={"guidance_state": next_state})
        self._sessions.append_turn_messages(
            session,
            new_messages=[],
            updated_state=updated_conv,
            preferred_language=session.preferred_language,
        )
        return {
            "response": GuidanceObserveResponse(
                guidance_state=next_state,
                dynamic_guide_action=action,
                replan_needed=replan,
            )
        }

    async def observe(
        self,
        *,
        session: SupportSessionRecord,
        observation: SafePageObservationPayload,
        user_action_hint: str | None,
    ) -> GuidanceObserveResponse:
        config = {"configurable": {"thread_id": f"guide:{session.session_id}"}}
        result = await self._graph.ainvoke(
            {
                "session": session,
                "observation": observation,
                "user_action_hint": user_action_hint,
                "locale": session.preferred_language,
            },
            config=config,
        )
        return result["response"]
