"""B08 Recurrence & Asset History Watch (G15 — read-only candidate-only, zero mutation)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from contracts.v4 import C6RecurrenceOrDisputeEvent

MatchClassification = Literal[
    "possible_recurrence",
    "adjacent_defect",
    "location_unavailable_manual_review",
    "expired_watch_ignored",
    "different_category",
]


class RecurrenceWatchRecord(BaseModel):
    """Category-bounded read-only watch window opened after a committed resolution."""

    model_config = ConfigDict(extra="forbid")

    watch_id: str
    case_id: str
    prior_resolution_id: str
    prior_epoch: int = Field(ge=1)
    department_code: str
    category_id: str
    asset_or_segment_id: str
    opened_at: datetime
    expires_at: datetime
    active: bool = True
    # Watch records NEVER mutate prior official status.
    mutates_prior_case_status: Literal[False] = False


class QualifyingReportEvent(BaseModel):
    """New report/inspection evaluated against active read-only watch windows."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    case_id: str
    department_code: str
    category_id: str
    asset_or_segment_id: str | None = None
    location_accuracy_m: float | None = Field(default=None, ge=0.0)
    occurred_at: datetime


class RecurrenceMatchOutcome(BaseModel):
    """Structured candidate output routed to A09/supervisor (no fan-out reopening)."""

    model_config = ConfigDict(extra="forbid")

    classification: MatchClassification
    candidate_event: C6RecurrenceOrDisputeEvent | None = None
    accepts_ordinary_grievance: Literal[True] = True
    infers_contractor_fault: Literal[False] = False
    prior_status_preserved: Literal[True] = True


class RecurrenceWatchService:
    """Bounded, event-driven recurrence watcher emitting C6 candidates only."""

    def __init__(self, *, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._watches: dict[str, RecurrenceWatchRecord] = {}
        self._seen_events: dict[str, RecurrenceMatchOutcome] = {}

    def open_watch(
        self,
        *,
        case_id: str,
        prior_resolution_id: str,
        prior_epoch: int,
        department_code: str,
        category_id: str,
        asset_or_segment_id: str,
        window_days: int = 30,
    ) -> RecurrenceWatchRecord:
        now = self._clock()
        rec = RecurrenceWatchRecord(
            watch_id=f"wtc_{uuid.uuid4().hex[:12]}",
            case_id=case_id,
            prior_resolution_id=prior_resolution_id,
            prior_epoch=prior_epoch,
            department_code=department_code,
            category_id=category_id,
            asset_or_segment_id=asset_or_segment_id,
            opened_at=now,
            expires_at=now + timedelta(days=max(1, window_days)),
        )
        self._watches[rec.watch_id] = rec
        return rec

    def evaluate_report(
        self,
        watch_id: str,
        report: QualifyingReportEvent,
    ) -> RecurrenceMatchOutcome:
        dedupe_key = f"{watch_id}:{report.event_id}"
        if dedupe_key in self._seen_events:
            return self._seen_events[dedupe_key]

        watch = self._watches[watch_id]
        if not watch.active or report.occurred_at > watch.expires_at:
            out = RecurrenceMatchOutcome(classification="expired_watch_ignored")
            self._seen_events[dedupe_key] = out
            return out

        if (
            report.department_code != watch.department_code
            or report.category_id != watch.category_id
        ):
            out = RecurrenceMatchOutcome(classification="different_category")
            self._seen_events[dedupe_key] = out
            return out

        if not report.asset_or_segment_id or (
            report.location_accuracy_m is not None and report.location_accuracy_m > 150.0
        ):
            out = RecurrenceMatchOutcome(classification="location_unavailable_manual_review")
            self._seen_events[dedupe_key] = out
            return out

        if report.asset_or_segment_id != watch.asset_or_segment_id:
            out = RecurrenceMatchOutcome(classification="adjacent_defect")
            self._seen_events[dedupe_key] = out
            return out

        candidate = C6RecurrenceOrDisputeEvent(
            dispute_or_recurrence_id=f"rec_{uuid.uuid4().hex[:12]}",
            kind="recurrence_candidate",
            case_id=watch.case_id,
            prior_resolution_id=watch.prior_resolution_id,
            prior_epoch=watch.prior_epoch,
            current_epoch=watch.prior_epoch,
            outcome="ROUTED_TO_SUPERVISOR_REVIEW",
            recorded_at=report.occurred_at,
            no_fanout_reopening=True,
        )
        out = RecurrenceMatchOutcome(
            classification="possible_recurrence",
            candidate_event=candidate,
        )
        self._seen_events[dedupe_key] = out
        return out

    def cancel_superseded_watch(self, watch_id: str) -> None:
        if watch_id in self._watches:
            self._watches[watch_id] = self._watches[watch_id].model_copy(update={"active": False})
