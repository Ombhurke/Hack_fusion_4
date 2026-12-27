"""Bounded conversation memory management (A00/A01)."""

from __future__ import annotations

import re
import uuid
from typing import Literal

from app.features.ai_support.schemas import (
    ConversationContextWindow,
    ConversationState,
    GrievanceDraftProgressState,
    GrievanceDraftSummary,
    GuidanceSessionState,
    RequestIntentItem,
    SessionAttachmentSummary,
    SupportedLocale,
    SupportMessageRecord,
)

_TRACKING_REF_RE = re.compile(r"^[A-Z0-9-]{4,32}$")
MAX_DRAFTS_PER_SESSION = 10


def new_draft_id() -> str:
    """Create a stable unique identifier for an independent grievance draft."""
    return f"drf_{uuid.uuid4().hex[:10]}"


def derive_draft_label(draft: GrievanceDraftProgressState) -> str:
    """Build a concise citizen-readable draft label for the active-draft switcher."""
    existing_label = draft.label.strip()
    if existing_label and existing_label.lower() != "untitled grievance":
        return existing_label[:120]
    topic = (
        draft.category_name
        or draft.subcategory
        or (getattr(draft, "issue_summary", None) or "")
        or (getattr(draft, "title", None) or "")
    ).strip()
    place = (draft.taluka_name or draft.district_name or draft.locality or "").strip()
    if topic and place:
        return f"{topic} ({place})"[:120]
    if topic:
        return topic[:120]
    if place:
        return f"Grievance ({place})"[:120]
    return "New grievance draft"


def build_draft_summaries(state: ConversationState) -> list[GrievanceDraftSummary]:
    """Return ordered compact summaries for all unfinished/recent drafts in a session."""
    summaries: list[GrievanceDraftSummary] = []
    ordered_ids = [did for did in state.draft_order if did in state.drafts]
    for did in state.drafts:
        if did not in ordered_ids:
            ordered_ids.append(did)
    for did in ordered_ids:
        d = state.drafts[did]
        if d.lifecycle_stage == "cancelled":
            continue
        summaries.append(
            GrievanceDraftSummary(
                draft_id=did,
                label=derive_draft_label(d),
                stage=d.stage,
                lifecycle_stage=d.lifecycle_stage,
                version=d.version,
                category_name=d.category_name,
                department_name=d.department_name,
                taluka_name=d.taluka_name,
                locality=d.locality,
                location_source=d.location_source,
                location_confirmed=d.location_confirmed,
                evidence_status=d.evidence_status,
                attachment_count=len(d.attachment_ids),
                is_active=(did == state.active_draft_id),
                submission_ref=d.submission_ref,
            )
        )
    return summaries


def suspend_draft_copy(draft: GrievanceDraftProgressState) -> GrievanceDraftProgressState:
    """Return a suspended copy of an existing draft without clearing its gathered fields."""
    if draft.lifecycle_stage in {"submitted", "cancelled"}:
        return draft
    return draft.model_copy(
        update={
            "active": False,
            "lifecycle_stage": "suspended",
        }
    )


def estimate_tokens(text: str) -> int:
    """Conservative token estimate (~4 chars per token, minimum 1)."""
    return max(1, (len(text) + 3) // 4)


class BoundedMemoryManager:
    """Enforces 20-turn and ~8,000-token context caps and prevents PII leakage in state."""

    def __init__(self, *, max_turns: int = 20, max_tokens: int = 8000) -> None:
        self.max_turns = max_turns
        self.max_tokens = max_tokens

    def build_context_window(
        self,
        messages: list[SupportMessageRecord],
        state: ConversationState,
        *,
        redact_personal_turns: bool = False,
    ) -> ConversationContextWindow:
        """Select the most recent turns fitting within both turn and token bounds."""
        recent_slice = messages[-self.max_turns :]
        selected: list[dict[str, str]] = []
        total_tokens = 0

        for msg in reversed(recent_slice):
            role = "user" if msg.role == "citizen" else "assistant"
            content = msg.content
            if redact_personal_turns and role == "assistant":
                used_personal = any(
                    t.tool_name == "personal_grievance_lookup" for t in msg.tool_calls_summary
                )
                if used_personal or msg.intent == "support.personal_grievance_status":
                    content = "[PERSONAL_GRIEVANCE_SUMMARY_REDACTED]"
            msg_tokens = estimate_tokens(content) + 4
            if selected and (total_tokens + msg_tokens > self.max_tokens):
                break
            if not selected and msg_tokens > self.max_tokens:
                # Truncate oversized single message safely to fit budget
                char_budget = max(100, (self.max_tokens - 4) * 4)
                selected.append({"role": role, "content": content[:char_budget]})
                total_tokens += self.max_tokens
                break
            selected.append({"role": role, "content": content})
            total_tokens += msg_tokens

        selected.reverse()
        truncated_turns = max(0, len(messages) - len(selected))

        return ConversationContextWindow(
            messages=selected,
            estimated_tokens=total_tokens,
            truncated_turns=truncated_turns,
            state=state,
        )

    def update_state(
        self,
        current: ConversationState,
        *,
        intent: str,
        clarification_needed: bool,
        language: SupportedLocale,
        active_grievance_ref: str | None = None,
        guidance_state: GuidanceSessionState | None = None,
        active_task: Literal["none", "grievance_drafting", "ui_guidance"] | None = None,
        draft_state: GrievanceDraftProgressState | None = None,
        active_draft_id: str | None = None,
        drafts: dict[str, GrievanceDraftProgressState] | None = None,
        draft_order: list[str] | None = None,
        last_turn_request_id: str | None = None,
        last_turn_intents: list[RequestIntentItem] | None = None,
        session_attachments: list[SessionAttachmentSummary] | None = None,
    ) -> ConversationState:
        """Return updated bounded non-PII ConversationState with multi-draft isolation."""
        safe_ref = current.active_grievance_ref
        if active_grievance_ref and _TRACKING_REF_RE.match(active_grievance_ref):
            safe_ref = active_grievance_ref

        next_drafts = dict(drafts) if drafts is not None else dict(current.drafts)
        next_order = list(draft_order) if draft_order is not None else list(current.draft_order)
        next_active_id = active_draft_id if active_draft_id is not None else current.active_draft_id
        next_active_draft = draft_state if draft_state is not None else current.draft_state

        if next_active_draft.draft_id:
            next_active_id = next_active_draft.draft_id
            next_drafts[next_active_id] = next_active_draft
            if next_active_id not in next_order:
                next_order.append(next_active_id)
        elif next_active_id and next_active_id in next_drafts and draft_state is None:
            next_active_draft = next_drafts[next_active_id]

        # Bound stored drafts to avoid unbounded session state growth.
        while len(next_order) > MAX_DRAFTS_PER_SESSION:
            drop_id = next_order.pop(0)
            if drop_id != next_active_id:
                next_drafts.pop(drop_id, None)
            else:
                next_order.append(drop_id)
                break

        attempts = (current.clarification_attempts + 1) if clarification_needed else 0
        return ConversationState(
            active_intent=intent,
            active_task=active_task if active_task is not None else current.active_task,
            clarification_pending=clarification_needed,
            clarification_attempts=min(attempts, 5),
            preferred_language=language,
            active_grievance_ref=safe_ref,
            guidance_state=guidance_state or current.guidance_state,
            draft_state=next_active_draft,
            active_draft_id=next_active_id,
            drafts=next_drafts,
            draft_order=next_order,
            last_turn_request_id=(
                last_turn_request_id
                if last_turn_request_id is not None
                else current.last_turn_request_id
            ),
            last_turn_intents=(
                last_turn_intents[:10]
                if last_turn_intents is not None
                else current.last_turn_intents
            ),
            session_attachments=(
                session_attachments[-10:]
                if session_attachments is not None
                else current.session_attachments
            ),
        )
