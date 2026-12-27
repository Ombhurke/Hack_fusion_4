"""Central Citizen Support Orchestrator backed by LangGraph StateGraph (A01)."""

from __future__ import annotations

import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any

from app.core.auth import AuthenticatedCitizen
from app.core.langfuse_tracing import (
    observe_operation,
    propagate_trace_attributes,
    safe_update_observation,
)
from app.features.ai_support.app_navigator_agent import NavigationSubAgent
from app.features.ai_support.attachment_intelligence import (
    AttachmentAnalysisSubAgent,
    RawAttachmentUpload,
)
from app.features.ai_support.config import AiSupportSettings
from app.features.ai_support.errors import (
    SupportErrorCode,
    SupportRuntimeError,
    build_safe_error_envelope,
)
from app.features.ai_support.langgraph_agent import (
    SupportTurnLangGraphRunner,
    _synthesize_grievance_draft,
)
from app.features.ai_support.language import detect_utterance_language
from app.features.ai_support.memory import BoundedMemoryManager
from app.features.ai_support.personal_tools import format_personal_grievance_card
from app.features.ai_support.provider import (
    SupportLLMProvider,
    SupportLLMResponse,
)
from app.features.ai_support.response_validation import (
    detect_query_facets,
    unauthenticated_tracking_notice,
    verify_tracking_factual_grounding,
)
from app.features.ai_support.schemas import (
    SendSupportMessageRequest,
    SupportedLocale,
    SupportMessageRecord,
    SupportMessageResponse,
    ToolExecutionSummary,
)
from app.features.ai_support.session_manager import SupportSessionManager
from app.features.ai_support.telemetry import SupportTelemetryEmitter
from app.features.ai_support.tool_registry import SupportToolRegistry

__all__ = [
    "CitizenSupportOrchestrator",
    "SupportRateLimiter",
    "_synthesize_grievance_draft",
]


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
    """Citizen Support orchestrator executing turns via a LangGraph StateGraph runner."""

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
        self._navigator_agent = NavigationSubAgent(provider)
        self._turn_graph = SupportTurnLangGraphRunner(
            settings=settings,
            session_manager=session_manager,
            memory_manager=memory_manager,
            provider=provider,
            tool_registry=tool_registry,
            telemetry=telemetry,
            navigator_agent=self._navigator_agent,
            compose_reply_fn=self._compose_reply,
        )
        self._attachment_agent = AttachmentAnalysisSubAgent(provider)

    async def handle_message(
        self,
        session_id: uuid.UUID,
        payload: SendSupportMessageRequest,
        *,
        citizen: AuthenticatedCitizen | None,
        anon_token: str | None,
        raw_attachments: list[RawAttachmentUpload] | None = None,
    ) -> SupportMessageResponse:
        trace_id = f"tr_{uuid.uuid4().hex[:16]}"
        now = datetime.now(UTC)

        # Load and verify owned active session + sliding-window rate limit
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
        actor_key = str(citizen.user_id) if citizen is not None else f"anon:{session.session_id}"
        self._rate_limiter.check_and_record(actor_key)

        user_id_label = str(citizen.user_id) if citizen is not None else "anonymous"
        with observe_operation(
            name="run-citizen-support-turn",
            as_type="agent",
            input={
                "message": payload.content,
                "language": locale,
                "attachment_count": len(raw_attachments or []),
            },
            metadata={
                "feature": "ai_support",
                "trace_id": trace_id,
                "language": locale,
                "auth_state": auth_state,
            },
        ) as agent_obs:
            with propagate_trace_attributes(
                user_id=user_id_label,
                session_id=str(session.session_id),
                trace_name="run-citizen-support-turn",
                tags=["citizen-support", locale, auth_state],
                metadata={
                    "feature": "ai_support",
                    "locale": locale,
                    "auth_state": auth_state,
                    "app_trace_id": trace_id,
                },
            ):
                attachment_batch = None
                if raw_attachments:
                    attachment_batch = await self._attachment_agent.analyze_uploads(
                        uploads=raw_attachments,
                        citizen_note=payload.content,
                        preferred_language=locale,
                        trace_id=trace_id,
                    )

                user_msg_record = SupportMessageRecord(
                    message_id=uuid.uuid4(),
                    session_id=session.session_id,
                    turn_index=len(session.messages),
                    role="citizen",
                    content=payload.content,
                    language=locale,
                    attachments=(list(attachment_batch.attachments) if attachment_batch else []),
                    created_at=now,
                )

                response = await self._turn_graph.run_turn(
                    session=session,
                    citizen=citizen,
                    payload=payload,
                    locale=locale,
                    auth_state=auth_state,
                    trace_id=trace_id,
                    now=now,
                    user_msg_record=user_msg_record,
                    attachment_batch=attachment_batch,
                )
            safe_update_observation(
                agent_obs,
                output={
                    "reply": response.reply,
                    "intent": response.intent,
                    "confidence_band": response.confidence_band,
                    "clarification_needed": response.clarification_needed,
                    "client_action": response.client_action,
                    "tool_count": len(response.tool_executions),
                    "tools": [t.tool_name for t in response.tool_executions[:10]],
                },
            )
            return response

    def _compose_reply(
        self,
        llm_response: SupportLLMResponse,
        tool_summaries: list[ToolExecutionSummary],
        tool_outputs: list[dict[str, Any]],
        locale: SupportedLocale,
        *,
        user_query: str = "",
        unauthenticated_tracking_refs: list[str] | None = None,
    ) -> str:
        """Compose multi-part replies with authoritative tracking grounding."""
        if (
            llm_response.clarification_needed
            and llm_response.clarifying_question
            and not tool_outputs
            and not unauthenticated_tracking_refs
        ):
            return llm_response.clarifying_question

        notices: list[str] = []
        has_succeeded_tool = any(s.status == "succeeded" for s in tool_summaries)
        for summary in tool_summaries:
            if summary.status == "denied" and summary.error_code == SupportErrorCode.AUTH_REQUIRED:
                msg = build_safe_error_envelope(
                    SupportErrorCode.AUTH_REQUIRED,
                    trace_id="tool_auth",
                    locale=locale,
                ).user_message
                if msg not in notices:
                    notices.append(msg)
            elif summary.status in {"unavailable", "failed", "timed_out"}:
                msg = build_safe_error_envelope(
                    SupportErrorCode.TOOL_UNAVAILABLE,
                    trace_id="tool_unavail",
                    locale=locale,
                ).user_message
                if msg not in notices:
                    notices.append(msg)

        llm_text = (llm_response.reply or "").strip()
        personal_outputs = [
            out for out in tool_outputs if "grievances" in out and "total_matching" in out
        ]

        # Guard unauthenticated tracking-ref inquiries against fabricated status/dept/SLA.
        if unauthenticated_tracking_refs and not personal_outputs:
            safe_llm_text, _ = verify_tracking_factual_grounding(
                llm_text,
                authoritative_outputs=[],
                unauthenticated_refs=unauthenticated_tracking_refs,
            )
            auth_notice = unauthenticated_tracking_notice(
                unauthenticated_tracking_refs, locale=locale
            )
            if auth_notice not in notices:
                notices.insert(0, auth_notice)
            parts = [p for p in (safe_llm_text, *notices) if p]
            return "\n\n".join(parts)

        # If NO tool succeeded and there is no meaningful model reply, return the notice directly.
        if notices and not has_succeeded_tool and not tool_outputs:
            if llm_text and (llm_response.draft_stage != "none" or len(llm_response.intents) > 1):
                return f"{llm_text}\n\n" + "\n".join(notices)
            return "\n".join(notices)

        parts = []
        personal_card: str | None = None
        if personal_outputs:
            seen_by_ref: set[str] = set()
            by_ref_outputs: list[dict[str, Any]] = []
            other_outputs: list[dict[str, Any]] = []
            seen_other_modes: set[str] = set()
            for o in personal_outputs:
                if o.get("lookup_mode") == "by_reference":
                    r_key = str(o.get("tracking_ref") or "").strip().upper()
                    if r_key and r_key in seen_by_ref:
                        continue
                    if r_key:
                        seen_by_ref.add(r_key)
                    by_ref_outputs.append(o)
                else:
                    m_key = str(o.get("lookup_mode") or "list_recent")
                    if m_key in seen_other_modes:
                        continue
                    seen_other_modes.add(m_key)
                    other_outputs.append(o)
            cards = [
                format_personal_grievance_card(out, locale=locale, user_query=user_query)
                for out in [*by_ref_outputs, *other_outputs]
            ]
            personal_card = "\n\n".join(c for c in cards if c)

        if personal_card is not None:
            parts.append(personal_card)
            query_facets = detect_query_facets(user_query) if user_query else set()
            has_declined_intent = any(
                item.status == "declined_unsupported" or item.intent_type == "support.unsupported"
                for item in llm_response.intents
            )
            has_boundary_question = "access_boundary" in query_facets
            # Keep grounded non-contradicting LLM prose when the user asked multiple things
            # (e.g., tracking + boundary refusal, unsupported request, knowledge/policy, or draft).
            has_non_personal_work = (
                any("snippets" in out and isinstance(out["snippets"], list) for out in tool_outputs)
                or llm_response.draft_stage != "none"
                or len(llm_response.intents) > 1
                or llm_response.grievance_draft is not None
                or has_declined_intent
                or has_boundary_question
            )
            if has_non_personal_work and llm_text and llm_text not in personal_card:
                grounded_text, _ = verify_tracking_factual_grounding(
                    llm_text,
                    authoritative_outputs=personal_outputs,
                )
                if grounded_text and grounded_text not in personal_card:
                    parts.append(grounded_text)
            # If the citizen asked a cross-citizen / cross-department boundary question and
            # the model did not include an explicit refusal, add a calm authoritative refusal.
            combined_so_far = "\n".join(parts).lower()
            if has_boundary_question and not any(
                tok in combined_so_far
                for tok in ("cannot", "not allowed", "only your own", "unauthorized", "नहीं", "नाही")
            ):
                if locale == "hi":
                    parts.insert(
                        0,
                        "नहीं — एक नागरिक के रूप में आप अन्य नागरिकों की निजी जानकारी नहीं देख "
                        "सकते और किसी अन्य विभाग की शिकायत को स्वीकृत या संशोधित नहीं कर सकते। "
                        "आप केवल अपनी स्वयं की शिकायतें देख सकते हैं।",
                    )
                elif locale == "mr":
                    parts.insert(
                        0,
                        "नाही — नागरिक म्हणून तुम्ही इतर नागरिकांची खाजगी माहिती पाहू शकत नाही "
                        "आणि दुसऱ्या विभागाची तक्रार मंजूर किंवा बदलू शकत नाही. तुम्ही फक्त "
                        "तुमच्या स्वतःच्या तक्रारी पाहू शकता.",
                    )
                else:
                    parts.insert(
                        0,
                        "No — as a citizen, you cannot access other citizens' private addresses "
                        "or records, and you cannot approve or act on another department's case. "
                        "You can only view your own submitted grievances.",
                    )
            # Explicitly decline any unsupported intent if the model reply failed to mention it.
            elif has_declined_intent and not any(
                tok in combined_so_far
                for tok in ("cannot", "can't", "unable", "unsupported", "outside", "नहीं", "नाही")
            ):
                parts.append(
                    "Note: I cannot fulfil unsupported non-civic or unauthorized requests, "
                    "but I can help with LokSuno grievances and status tracking."
                )
        elif tool_outputs and "steps" in tool_outputs[0]:
            steps = tool_outputs[0]["steps"]
            if isinstance(steps, list) and steps:
                parts.append(f"{llm_text}\n" + "\n".join(f"- {s}" for s in steps))
            elif llm_text:
                parts.append(llm_text)
        elif llm_text:
            parts.append(llm_text)

        for output in tool_outputs:
            pub_info = output.get("public_information")
            if isinstance(pub_info, dict) and isinstance(pub_info.get("answer"), str):
                answer_text = pub_info["answer"].strip()
                mixed_notice = pub_info.get("mixed_personal_notice")
                if isinstance(mixed_notice, str) and mixed_notice.strip():
                    return f"{answer_text}\n\n{mixed_notice.strip()}"
                return answer_text

        if notices:
            parts.extend(n for n in notices if n not in "\n".join(parts))

        return "\n\n".join(p for p in parts if p) if parts else llm_text
