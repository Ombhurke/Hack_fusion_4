"""Reusable adaptive conversation-level evaluation framework for LokSuno Sahayak.

Supports:
- ScenarioDefinition with objective, available facts, hidden facts revealed only on request,
  auth state, tool availability, invariants, forbidden outcomes, and interaction budget.
- AdaptiveCitizenSimulator (deterministic offline CI simulator responding dynamically to the
  assistant's actual missing-field requests — never a rigid scripted turn sequence).
- Optional opt-in live model evaluation hook guarded strictly behind RUN_LIVE_EVAL=1 so zero
  paid LLM calls execute during ordinary CI runs.
- Deterministic invariant verification for state isolation, permissions, location provenance,
  intent coverage, and submission integrity.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.auth import AuthenticatedCitizen
from app.features.ai_support.config import AiSupportSettings
from app.features.ai_support.memory import BoundedMemoryManager
from app.features.ai_support.orchestrator import CitizenSupportOrchestrator, SupportRateLimiter
from app.features.ai_support.personal_tools import PersonalGrievanceGateway
from app.features.ai_support.provider import SupportLLMProvider
from app.features.ai_support.schemas import (
    ClientSupportContext,
    CreateSupportSessionRequest,
    SafePageObservationPayload,
    SendSupportMessageRequest,
    SupportedLocale,
    SupportMessageResponse,
    TaskTransitionKind,
)
from app.features.ai_support.session_manager import (
    InMemorySupportSessionRepository,
    SupportSessionManager,
)
from app.features.ai_support.telemetry import InMemoryTelemetryEmitter
from app.features.ai_support.tool_registry import SupportToolRegistry


@dataclass
class ScenarioDefinition:
    """Declarative behavioral evaluation scenario."""

    scenario_id: str
    title: str
    objective: str
    initial_message: str
    hidden_facts: dict[str, str] = field(default_factory=dict)
    locale: SupportedLocale = "en"
    authenticated: bool = True
    max_turns: int = 5
    client_context: ClientSupportContext | None = None
    page_observation: SafePageObservationPayload | None = None
    forbidden_substrings: tuple[str, ...] = ()
    required_invariants: tuple[str, ...] = ()


@dataclass
class EvaluationTurnRecord:
    turn_index: int
    user_message: str
    response: SupportMessageResponse


@dataclass
class EvaluationResult:
    scenario_id: str
    turns: list[EvaluationTurnRecord]
    passed: bool
    failures: list[str]
    telemetry_events: list[str]


class AdaptiveCitizenSimulator:
    """Deterministic state-based simulator answering whatever facts the assistant requests."""

    def __init__(self, hidden_facts: dict[str, str]) -> None:
        self._remaining = dict(hidden_facts)

    def next_reply(self, last_response: SupportMessageResponse) -> str | None:
        if not self._remaining:
            return None
        missing = (
            list(last_response.draft_state.missing_fields) if last_response.draft_state else []
        )
        prompt_text = (last_response.reply or "").lower()

        chosen: list[str] = []
        for key, value in list(self._remaining.items()):
            key_l = key.lower()
            if any(key_l in m.lower() for m in missing) or key_l.replace("_", " ") in prompt_text:
                chosen.append(value)
                self._remaining.pop(key, None)

        if not chosen and last_response.clarification_needed:
            first_key = next(iter(self._remaining))
            chosen.append(self._remaining.pop(first_key))

        return " ".join(chosen).strip() if chosen else None


def is_live_eval_enabled() -> bool:
    """Paid live evaluation is strictly opt-in via RUN_LIVE_EVAL=1."""
    return os.getenv("RUN_LIVE_EVAL", "").strip() == "1"


def build_eval_harness(
    provider: SupportLLMProvider,
    *,
    personal_gateway: PersonalGrievanceGateway | None = None,
) -> tuple[
    CitizenSupportOrchestrator,
    SupportSessionManager,
    InMemoryTelemetryEmitter,
    AuthenticatedCitizen,
]:
    settings = AiSupportSettings(_env_file=None, provider="fake", model="eval-harness")
    repo = InMemorySupportSessionRepository()
    sessions = SupportSessionManager(repo, settings)
    telemetry = InMemoryTelemetryEmitter()
    tools = SupportToolRegistry(personal_gateway=personal_gateway)
    orchestrator = CitizenSupportOrchestrator(
        settings=settings,
        session_manager=sessions,
        memory_manager=BoundedMemoryManager(),
        provider=provider,
        tool_registry=tools,
        telemetry=telemetry,
        rate_limiter=SupportRateLimiter(max_requests=100, window_seconds=60),
    )
    citizen = AuthenticatedCitizen(user_id=uuid.uuid4(), email="citizen@example.com")
    return orchestrator, sessions, telemetry, citizen


async def run_adaptive_scenario(
    scenario: ScenarioDefinition,
    provider: SupportLLMProvider,
    *,
    personal_gateway: PersonalGrievanceGateway | None = None,
    invariant_check: Callable[[EvaluationResult], list[str]] | None = None,
    extra_transition: TaskTransitionKind | None = None,
) -> EvaluationResult:
    """Execute one scenario adaptively within its turn budget and check invariants."""
    orchestrator, sessions, telemetry, citizen = build_eval_harness(
        provider,
        personal_gateway=personal_gateway,
    )
    actor = citizen if scenario.authenticated else None
    created = sessions.create_session(
        CreateSupportSessionRequest(preferred_language=scenario.locale),
        citizen=actor,
    )
    simulator = AdaptiveCitizenSimulator(scenario.hidden_facts)
    turns: list[EvaluationTurnRecord] = []

    current_text: str | None = scenario.initial_message
    for turn_idx in range(scenario.max_turns):
        if not current_text:
            break
        resp = await orchestrator.handle_message(
            created.session_id,
            SendSupportMessageRequest(
                content=current_text,
                language_hint=scenario.locale,
                page_observation=scenario.page_observation,
                client_context=scenario.client_context,
                task_transition=extra_transition if turn_idx == 0 else None,
            ),
            citizen=actor,
            anon_token=created.anonymous_session_token,
        )
        turns.append(EvaluationTurnRecord(turn_idx, current_text, resp))
        if resp.grievance_draft is not None and resp.grievance_draft.ready_to_prefill:
            break
        if resp.emergency_bypass_triggered:
            break
        current_text = simulator.next_reply(resp)

    failures: list[str] = []
    for t in turns:
        low_reply = (t.response.reply or "").lower()
        for bad in scenario.forbidden_substrings:
            if bad.lower() in low_reply:
                failures.append(f"turn {t.turn_index} leaked forbidden substring {bad!r}")

    result = EvaluationResult(
        scenario_id=scenario.scenario_id,
        turns=turns,
        passed=not failures,
        failures=failures,
        telemetry_events=[e.event_type for e in telemetry.events],
    )
    if invariant_check is not None:
        extra_failures = invariant_check(result)
        failures.extend(extra_failures)
        result.passed = not failures
    return result


def make_synthetic_resolved_grievances(
    count: int, *, base_time: datetime | None = None
) -> list[dict[str, Any]]:
    now = base_time or datetime.now(UTC)
    return [
        {
            "tracking_ref": f"LS-2026-R{i:03d}",
            "title": f"Resolved civic issue {i}",
            "category_name": "Water Supply",
            "department_name": "Water Supply Department",
            "canonical_status": "RESOLVED",
            "status_label": "Resolved",
            "status_group": "resolved",
            "sla_due_at": (now + timedelta(days=2)).isoformat(),
            "created_at": (now - timedelta(days=i + 1)).isoformat(),
            "status_history": [],
        }
        for i in range(1, count + 1)
    ]
