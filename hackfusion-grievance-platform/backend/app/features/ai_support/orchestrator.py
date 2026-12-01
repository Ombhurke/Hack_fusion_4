"""Central Citizen Support Orchestrator and sliding-window rate limiter (A01)."""

from __future__ import annotations

import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any

from app.core.auth import AuthenticatedCitizen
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
from app.features.ai_support.intent import is_tool_allowed_for_intent, resolve_intent
from app.features.ai_support.language import detect_utterance_language
from app.features.ai_support.memory import BoundedMemoryManager
from app.features.ai_support.personal_tools import format_personal_grievance_card
from app.features.ai_support.provider import (
    SupportLLMProvider,
    SupportLLMRequest,
    SupportLLMResponse,
)
from app.features.ai_support.schemas import (
    CitationItem,
    DynamicGuideAction,
    GuidanceSessionState,
    GuideInstruction,
    SendSupportMessageRequest,
    SuggestedAction,
    SupportedLocale,
    SupportMessageRecord,
    SupportMessageResponse,
    ToolExecutionSummary,
)
from app.features.ai_support.session_manager import SupportSessionManager
from app.features.ai_support.telemetry import SupportTelemetryEmitter
from app.features.ai_support.tool_registry import SupportToolRegistry
from app.features.ai_support.tool_validation import (
    APPROVED_TOUR_IDS,
    TOPIC_TO_TOUR_MAP,
    ToolExecutionContext,
)


class SupportRateLimiter:
    """In-memory per-actor/per-session sliding-window rate limiter."""

    def __init__(self, *, max_requests: int = 20, window_seconds: int = 60) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check_and_record(self, key: str, *, now: float | None = None) -> None:
        ts = now if now is not None else time.monotonic()
        bucket = self._hits[key]
        cutoff = ts - self._window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self._max_requests:
            raise SupportRuntimeError(SupportErrorCode.RATE_LIMITED, retryable=True)
        bucket.append(ts)


class CitizenSupportOrchestrator:
    """Central 12-step Citizen Support orchestrator independent of Developer B runtime."""

    def __init__(
        self,
        *,
        settings: AiSupportSettings,
        session_manager: SupportSessionManager,
        memory_manager: BoundedMemoryManager,
        provider: SupportLLMProvider,
        tool_registry: SupportToolRegistry,
        telemetry: SupportTelemetryEmitter,
        rate_limiter: SupportRateLimiter,
    ) -> None:
        self._settings = settings
        self._sessions = session_manager
        self._memory = memory_manager
        self._provider = provider
        self._tools = tool_registry
        self._telemetry = telemetry
        self._rate_limiter = rate_limiter

    async def handle_message(
        self,
        session_id: uuid.UUID,
        payload: SendSupportMessageRequest,
        *,
        citizen: AuthenticatedCitizen | None,
        anon_token: str | None,
    ) -> SupportMessageResponse:
        trace_id = f"tr_{uuid.uuid4().hex[:16]}"
        now = datetime.now(UTC)

        # 1-2. Load and verify owned active session
        session = self._sessions.load_owned_session(
            session_id,
            citizen=citizen,
            anon_token=anon_token,
            now=now,
        )
        base_locale: SupportedLocale = payload.language_hint or session.preferred_language
        locale: SupportedLocale = (
            payload.language_hint
            if payload.language_hint is not None
            else detect_utterance_language(payload.content, fallback=base_locale)
        )
        auth_state = "authenticated" if citizen is not None else "anonymous"

        # Rate-limit check per verified actor/session
        actor_key = str(citizen.user_id) if citizen is not None else f"anon:{session.session_id}"
        self._rate_limiter.check_and_record(actor_key)

        user_msg_record = SupportMessageRecord(
            message_id=uuid.uuid4(),
            session_id=session.session_id,
            turn_index=len(session.messages),
            role="citizen",
            content=payload.content,
            language=locale,
            created_at=now,
        )

        # 3a. Immediate Emergency 112 bypass (never delayed by AI or tools)
        if is_emergency_utterance(payload.content):
            self._telemetry.emit(
                "support.safety.triggered",
                outcome="success",
                trace_id=trace_id,
                safe_dimensions={"rule": "emergency_112_bypass", "locale": locale},
            )
            reply_text = emergency_response_text(locale)
            assistant_msg = SupportMessageRecord(
                message_id=uuid.uuid4(),
                session_id=session.session_id,
                turn_index=len(session.messages) + 1,
                role="assistant",
                content=reply_text,
                language=locale,
                intent="support.emergency",
                created_at=now,
            )
            next_state = self._memory.update_state(
                session.conversation_state,
                intent="support.emergency",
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
            return SupportMessageResponse(
                message_id=assistant_msg.message_id,
                session_id=session.session_id,
                intent="support.emergency",
                confidence_band="high",
                clarification_needed=False,
                reply=reply_text,
                language=locale,
                suggested_actions=sanitize_suggested_actions(["help_faq"], locale=locale),
                emergency_bypass_triggered=True,
                trace_id=trace_id,
            )

        # 3b. Prompt-injection / secret-extraction guard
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
            reply_text = injection_refusal_text(locale)
            actions = sanitize_suggested_actions(
                ["submit_grievance", "public_track", "help_faq"],
                locale=locale,
            )
            assistant_msg = SupportMessageRecord(
                message_id=uuid.uuid4(),
                session_id=session.session_id,
                turn_index=len(session.messages) + 1,
                role="assistant",
                content=reply_text,
                language=locale,
                intent="support.unsupported",
                created_at=now,
            )
            next_state = self._memory.update_state(
                session.conversation_state,
                intent="support.unsupported",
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
            return SupportMessageResponse(
                message_id=assistant_msg.message_id,
                session_id=session.session_id,
                intent="support.unsupported",
                confidence_band="high",
                clarification_needed=False,
                reply=reply_text,
                language=locale,
                suggested_actions=actions,
                trace_id=trace_id,
            )

        # 4. Load bounded conversation context (redact personal data for unpaid cloud LLMs)
        redact_cloud = (
            self._settings.provider in {"gemini", "openai_compatible"}
            and not self._settings.allow_personal_data_to_cloud_llm
        )
        context_window = self._memory.build_context_window(
            session.messages,
            session.conversation_state,
            redact_personal_turns=redact_cloud,
        )

        # 5. Invoke configured SupportLLMProvider (scrub PII from outbound cloud requests)
        outbound_user_message = (
            scrub_personal_data_for_cloud(payload.content) if redact_cloud else payload.content
        )
        outbound_context = (
            [
                {
                    "role": m["role"],
                    "content": scrub_personal_data_for_cloud(m["content"]),
                }
                for m in context_window.messages
            ]
            if redact_cloud
            else context_window.messages
        )
        sys_prompt = build_system_prompt(locale)
        if payload.page_observation is not None:
            obs = payload.page_observation
            el_summary = "; ".join(
                f"{e.element_id}({e.element_type},{e.position_region},{e.tone_hint},"
                f"{'enabled' if e.enabled else 'disabled'}):{e.label}"
                for e in obs.elements[:25]
            )
            sys_prompt = (
                f"{sys_prompt} Live page: route={obs.route}, stage={obs.workflow_stage}, "
                f"dialogs={obs.open_dialogs}, visible_elements=[{el_summary}]."
            )

        llm_request = SupportLLMRequest(
            system_prompt=sys_prompt,
            user_message=outbound_user_message,
            context_messages=outbound_context,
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
            return SupportMessageResponse(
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
            )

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

        # 6. Validate recognized intent against A00 registry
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

        # 7-9. Validate and execute proposed allow-listed tools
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
                safe_dimensions={"tool_name": proposed.tool_name, "intent": intent_def.intent_id},
            )
            if not is_tool_allowed_for_intent(intent_def.intent_id, proposed.tool_name):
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

        # 10. Build safe reply, sanitize outputs, and resolve approved navigation actions
        final_reply = self._compose_reply(llm_response, tool_summaries, tool_outputs, locale)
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
        # Deduplicate actions preserving order
        deduped_actions: list[SuggestedAction] = []
        seen_topics: set[str] = set()
        for act in actions:
            if act.topic_id not in seen_topics:
                seen_topics.add(act.topic_id)
                deduped_actions.append(act)

        assistant_msg = SupportMessageRecord(
            message_id=uuid.uuid4(),
            session_id=session.session_id,
            turn_index=len(session.messages) + 1,
            role="assistant",
            content=final_reply,
            language=llm_response.language,
            intent=intent_def.intent_id,
            citations=citations,
            tool_calls_summary=tool_summaries,
            created_at=datetime.now(UTC),
        )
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
                        completed_milestones=next_guidance_state.completed_milestones,
                    )

        next_state = self._memory.update_state(
            session.conversation_state,
            intent=intent_def.intent_id,
            clarification_needed=llm_response.clarification_needed,
            language=llm_response.language,
            active_grievance_ref=active_ref,
            guidance_state=next_guidance_state,
        )
        self._sessions.append_turn_messages(
            session,
            new_messages=[user_msg_record, assistant_msg],
            updated_state=next_state,
            preferred_language=llm_response.language,
            now=now,
        )

        # 11. Emit final telemetry
        self._telemetry.emit(
            "support.response.generated",
            outcome="unresolved" if llm_response.clarification_needed else "success",
            trace_id=trace_id,
            safe_dimensions={
                "intent": intent_def.intent_id,
                "locale": llm_response.language,
                "auth_state": auth_state,
                "tool_count": len(tool_summaries),
                "citations_count": len(citations),
                "provider_used": provider_used,
                "fallback_used": fallback_used,
            },
        )

        guide_instruction: GuideInstruction | None = None
        if intent_def.intent_id in {"support.app_navigation", "support.submission_guidance"}:
            for act in deduped_actions:
                mapped_tour = TOPIC_TO_TOUR_MAP.get(act.topic_id)
                if mapped_tour and mapped_tour in APPROVED_TOUR_IDS:
                    guide_instruction = GuideInstruction(
                        action="start_tour",
                        tour_id=mapped_tour,
                        language=llm_response.language,
                    )
                    break

        return SupportMessageResponse(
            message_id=assistant_msg.message_id,
            session_id=session.session_id,
            intent=intent_def.intent_id,
            confidence_band=llm_response.confidence_band,
            clarification_needed=llm_response.clarification_needed,
            reply=final_reply,
            language=llm_response.language,
            citations=citations,
            suggested_actions=deduped_actions,
            tool_executions=tool_summaries,
            guide_instruction=guide_instruction,
            dynamic_guide_action=dynamic_guide_action,
            guidance_state=next_guidance_state,
            emergency_bypass_triggered=False,
            handoff_recommended=llm_response.handoff_recommended,
            provider_used=provider_used,
            model_used=model_used,
            fallback_used=fallback_used,
            trace_id=trace_id,
        )

    def _compose_reply(
        self,
        llm_response: SupportLLMResponse,
        tool_summaries: list[ToolExecutionSummary],
        tool_outputs: list[dict[str, Any]],
        locale: SupportedLocale,
    ) -> str:
        if llm_response.clarification_needed and llm_response.clarifying_question:
            return llm_response.clarifying_question

        for summary in tool_summaries:
            if summary.status == "denied" and summary.error_code == SupportErrorCode.AUTH_REQUIRED:
                return build_safe_error_envelope(
                    SupportErrorCode.AUTH_REQUIRED,
                    trace_id="tool_auth",
                    locale=locale,
                ).user_message
            if summary.status == "unavailable":
                return build_safe_error_envelope(
                    SupportErrorCode.TOOL_UNAVAILABLE,
                    trace_id="tool_unavail",
                    locale=locale,
                ).user_message

        for output in tool_outputs:
            if "grievances" in output and "total_matching" in output:
                return format_personal_grievance_card(output, locale=locale)

        if tool_outputs and "steps" in tool_outputs[0]:
            steps = tool_outputs[0]["steps"]
            if isinstance(steps, list) and steps:
                return f"{llm_response.reply}\n" + "\n".join(f"- {s}" for s in steps)

        return llm_response.reply
