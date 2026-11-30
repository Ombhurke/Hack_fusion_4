"""Compatibility adapter implementing the C9 CanonicalTransitionPort contract."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Literal

from psycopg import Connection

from app.features.status_transitions.schemas import TransitionRequest
from app.features.status_transitions.service import apply_status_transition_in_tx


@dataclass(frozen=True)
class TransitionHookResult:
    """Result payload aligned with C9 feedback/dispute service."""

    integration_status: Literal["PENDING_O3_ENGINE", "CONNECTED"]
    transition_applied: bool
    related_status_history_id: uuid.UUID | None = None


class CanonicalTransitionAdapter:
    """Connected O3 adapter for dispute reopen transitions requested by C9."""

    integration_status: Literal["PENDING_O3_ENGINE", "CONNECTED"] = "CONNECTED"

    def request_reopen_from_dispute(
        self,
        conn: Connection[Any],
        *,
        grievance_id: uuid.UUID,
        dispute_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        dispute_reason: str,
    ) -> TransitionHookResult:
        """Transition a resolved grievance into REOPENED via the canonical O3 engine."""
        result = apply_status_transition_in_tx(
            conn,
            grievance_lookup_sql="g.id = %s",
            grievance_lookup_val=grievance_id,
            actor_user_id=actor_user_id,
            actor_role="citizen",
            actor_kind="citizen",
            payload=TransitionRequest(
                to_status="REOPENED",
                reason_code="CITIZEN_DISPUTE",
                safe_note=f"Dispute {dispute_id}: {dispute_reason}"[:500],
            ),
        )
        return TransitionHookResult(
            integration_status="CONNECTED",
            transition_applied=True,
            related_status_history_id=result.status_history_id,
        )
