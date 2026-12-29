"""Strict tool allowlist and tenant/citizen/department memory isolation guards."""

from __future__ import annotations

from dataclasses import dataclass

from app.features.ai_case.guardrails import inspect_untrusted_text
from app.features.department_ai.scoped_memory_service import sanitize_memory_text
from app.features.specialists.registry import get_specialist_definition
from app.features.specialists.schemas import SpecialistId


class SpecialistIsolationError(PermissionError):
    """Raised when a specialist attempts an unauthorized tool call or memory access."""


@dataclass(frozen=True)
class MemoryAccessRequest:
    """Scoped read/write request checked before touching any memory backend."""

    specialist_id: SpecialistId
    operation: str  # "read" | "write" | "propose"
    target_scope: str  # "citizen_private_session" | "department_case_epoch"
    actor_citizen_id: str | None = None
    target_citizen_id: str | None = None
    actor_department_id: str | None = None
    target_department_id: str | None = None
    source_trust: str = "ai_interpretation"  # "system_verified" | "approved_feedback" | etc.
    content: str = ""


def assert_tool_allowed(specialist_id: SpecialistId, tool_name: str) -> None:
    """Enforce exact per-specialist tool allowlist (zero unrestricted agents)."""
    defn = get_specialist_definition(specialist_id)
    if tool_name not in defn.allowed_tools:
        raise SpecialistIsolationError(
            f"Specialist '{specialist_id}' is not authorized to invoke tool '{tool_name}'."
        )


def validate_memory_access(request: MemoryAccessRequest) -> tuple[bool, str]:
    """Verify strict citizen/department/trust boundaries; returns `(allowed, reason)`."""
    defn = get_specialist_definition(request.specialist_id)

    # 1. Citizen-private Sahayak isolation
    if request.specialist_id == "intake_agent":
        if request.target_scope != "citizen_private_session":
            return (
                False,
                "Sahayak (intake_agent) cannot access department private or employee memory.",
            )
        if (
            request.actor_citizen_id
            and request.target_citizen_id
            and request.actor_citizen_id != request.target_citizen_id
        ):
            return (
                False,
                "Cross-citizen private session memory access denied.",
            )
        return (True, "citizen_session_scoped")

    # 2. Department AI specialists cannot read private citizen chats
    if request.target_scope == "citizen_private_session":
        return (
            False,
            f"Specialist '{request.specialist_id}' cannot read private Sahayak citizen sessions.",
        )

    # 3. Strict cross-department isolation
    if request.target_scope == "department_case_epoch":
        actor_dept = (request.actor_department_id or "").strip().upper()
        target_dept = (request.target_department_id or "").strip().upper()
        if not actor_dept or not target_dept or actor_dept != target_dept:
            return (
                False,
                f"Cross-department memory {request.operation} denied "
                f"('{actor_dept or 'UNSET'}' -> '{target_dept or 'UNSET'}').",
            )

    # 4. Prevent untrusted AI/email/citizen claims from direct trusted memory writes
    if request.operation == "write":
        if request.source_trust not in {"system_verified", "authoritative_policy", "human_review"}:
            return (
                False,
                f"Direct write rejected for untrusted source '{request.source_trust}'; "
                "use approval-gated proposal flow instead.",
            )

    # 5. Disarm prompt injection before storing or proposing text
    if request.content:
        guard = inspect_untrusted_text(request.content)
        if not guard.allowed:
            return (
                False,
                f"Memory {request.operation} rejected due to prompt-injection cues: "
                f"{guard.matched_rule or guard.blocked_reason or 'blocked'}.",
            )

    if defn.memory_scope != request.target_scope:
        return (False, "Memory scope mismatch for specialist definition.")

    return (True, "department_case_scoped")


def sanitize_for_specialist_memory(text: str) -> str:
    """Reuse existing secret/PII/injection sanitizer from `scoped_memory_service`."""
    return sanitize_memory_text(text, max_len=1200)
