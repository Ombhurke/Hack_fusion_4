"""Deterministic sensitive-case officer assignment engine (Nyaya Module 2).

Mandatory rules:
- Never introduce a 29th municipal department (scoped permissions only).
- Mandatory eligibility & conflict-of-interest checks ALWAYS execute BEFORE workload ranking.
- Never fall back to an unauthorized or conflicting officer.
- If no eligible independent officer is available, keep the case in a restricted unassigned
  queue and emit a confidential escalation event.
- Thread-safe transactional ownership updates with idempotency keys & case versioning.
"""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime
from typing import Any

from app.features.nyaya.module2_schemas import (
    AssignmentDecisionResult,
    AssignmentRecordView,
    AssignmentRequest,
    ConflictDeclarationRequest,
    ConflictRecordView,
    NyayaOfficerProfileConfig,
    NyayaOfficerProfileView,
    PrivateCaseNoteView,
)
from app.features.nyaya.pg_store import (
    pg_get_active_assignment,
    pg_get_officer_profile as _pg_get_officer_profile,
    pg_has_active_conflict as _pg_has_active_conflict,
    pg_list_active_assignments_for_officer as _pg_list_active_assignments_for_officer,
    pg_list_assignment_history as _pg_list_assignment_history,
    pg_list_officer_profiles as _pg_list_officer_profiles,
    pg_list_private_notes as _pg_list_private_notes,
    pg_save_assignment,
    pg_save_conflict,
    pg_save_private_note,
    pg_upsert_officer_profile,
)
from app.features.nyaya.service import NyayaProtectedCaseService


class NyayaCoordinationUnitService:
    """In-memory / DB-ready service for sensitive-case officers, conflicts, assignments & notes."""

    def __init__(
        self,
        case_service: NyayaProtectedCaseService,
        *,
        use_postgres: bool = False,
    ) -> None:
        self._cases = case_service
        self._use_postgres = use_postgres
        self._lock = threading.Lock()
        self._officers: dict[uuid.UUID, NyayaOfficerProfileView] = {}
        self._conflicts: list[ConflictRecordView] = []
        self._assignments: list[AssignmentRecordView] = []
        self._active_by_case: dict[uuid.UUID, AssignmentRecordView] = {}
        self._previous_officers_by_case: dict[uuid.UUID, set[uuid.UUID]] = {}
        self._by_idempotency: dict[str, AssignmentDecisionResult] = {}
        self._notes: list[PrivateCaseNoteView] = []
        self._escalations: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Admin officer configuration (does NOT grant complaint read access!)
    # ------------------------------------------------------------------
    def upsert_officer_profile(self, cfg: NyayaOfficerProfileConfig) -> NyayaOfficerProfileView:
        now = datetime.now(UTC)
        with self._lock:
            existing = self._officers.get(cfg.officer_user_id)
            active_workload = existing.active_workload if existing else 0
            created_at = existing.created_at if existing else now
            view = NyayaOfficerProfileView(
                **cfg.model_dump(),
                active_workload=active_workload,
                created_at=created_at,
                updated_at=now,
            )
            self._officers[cfg.officer_user_id] = view
        if self._use_postgres:
            pg_upsert_officer_profile(view)
        return view

    def list_officer_profiles(self) -> list[NyayaOfficerProfileView]:
        if self._use_postgres:
            return [NyayaOfficerProfileView(**r) for r in _pg_list_officer_profiles()]
        with self._lock:
            return list(self._officers.values())

    def get_officer_profile(self, officer_user_id: uuid.UUID) -> NyayaOfficerProfileView | None:
        if self._use_postgres:
            r = _pg_get_officer_profile(officer_user_id)
            return NyayaOfficerProfileView(**r) if r is not None else None
        with self._lock:
            return self._officers.get(officer_user_id)

    # ------------------------------------------------------------------
    # Conflict-of-interest registry
    # ------------------------------------------------------------------
    def declare_conflict(
        self,
        *,
        actor_user_id: uuid.UUID,
        payload: ConflictDeclarationRequest,
    ) -> ConflictRecordView:
        rec = ConflictRecordView(
            id=uuid.uuid4(),
            protected_case_id=payload.protected_case_id,
            officer_user_id=payload.officer_user_id,
            conflict_type=payload.conflict_type,
            reason_redacted=payload.reason_redacted,
            declared_by_user_id=actor_user_id,
            is_active=True,
            created_at=datetime.now(UTC),
        )
        with self._lock:
            self._conflicts.append(rec)
        if self._use_postgres:
            pg_save_conflict(rec)
        return rec

    def _has_active_conflict(
        self,
        protected_case_id: uuid.UUID,
        officer_user_id: uuid.UUID,
        excluded: set[uuid.UUID],
    ) -> str | None:
        if officer_user_id in excluded:
            return "EXCLUDED_OR_NAMED_IN_COMPLAINT"
        if self._use_postgres:
            return "CONFLICT:DB_ACTIVE_CONFLICT" if _pg_has_active_conflict(protected_case_id, officer_user_id) else None
        for c in self._conflicts:
            if (
                c.is_active
                and c.protected_case_id == protected_case_id
                and c.officer_user_id == officer_user_id
            ):
                return f"CONFLICT:{c.conflict_type}"
        return None

    # ------------------------------------------------------------------
    # Deterministic assignment & reassignment engine
    # ------------------------------------------------------------------
    def _evaluate_candidate(
        self,
        officer: NyayaOfficerProfileView,
        *,
        protected_case_id: uuid.UUID,
        jurisdiction: str | None,
        excluded: set[uuid.UUID],
    ) -> str | None:
        """Return rejection reason if ineligible, or None if eligible."""
        if not officer.is_active:
            return "INACTIVE_OFFICER"
        if not officer.can_handle_sensitive_cases:
            return "MISSING_SENSITIVE_PERMISSION"
        conflict = self._has_active_conflict(protected_case_id, officer.officer_user_id, excluded)
        if conflict is not None:
            return conflict
        if jurisdiction:
            req_jur = jurisdiction.strip().lower()
            covers_all = officer.jurisdiction_scope.strip().upper() == "NANDED_DISTRICT"
            covered = {t.strip().lower() for t in officer.covered_talukas}
            if not covers_all and req_jur not in covered and officer.jurisdiction_scope.strip().lower() != req_jur:
                return "OUT_OF_JURISDICTION"
        if officer.availability_status == "UNAVAILABLE":
            return "OFFICER_UNAVAILABLE"
        if officer.active_workload >= officer.max_concurrent_cases:
            return "WORKLOAD_CAPACITY_FULL"
        return None

    def assign_case(
        self,
        req: AssignmentRequest,
        *,
        actor_user_id: uuid.UUID | None = None,
        assignment_kind: str = "AUTO_ASSIGN",
    ) -> AssignmentDecisionResult:
        with self._lock:
            if req.idempotency_key and req.idempotency_key in self._by_idempotency:
                cached = self._by_idempotency[req.idempotency_key]
                return cached.model_copy(update={"deduplicated": True})

            case = self._cases.get_stored_case_by_id(req.protected_case_id)
            if case is None:
                raise KeyError("Protected case not found.")

            excluded = set(req.excluded_officer_user_ids)
            concern_set = set(case.concern_labels)
            previous_set = self._previous_officers_by_case.get(req.protected_case_id, set())

            rejected: list[dict[str, str]] = []
            eligible: list[tuple[tuple[int, int, int, str], NyayaOfficerProfileView]] = []

            if req.preferred_officer_user_id is not None:
                target = (
                    self.get_officer_profile(req.preferred_officer_user_id)
                    if self._use_postgres
                    else self._officers.get(req.preferred_officer_user_id)
                )
                if target is None:
                    rejected.append(
                        {"officer_user_id": str(req.preferred_officer_user_id), "reason": "OFFICER_NOT_FOUND"}
                    )
                else:
                    reason = self._evaluate_candidate(
                        target,
                        protected_case_id=req.protected_case_id,
                        jurisdiction=req.jurisdiction,
                        excluded=excluded,
                    )
                    if reason is not None:
                        rejected.append({"officer_user_id": str(target.officer_user_id), "reason": reason})
                    else:
                        eligible.append(((0, 0, target.active_workload, str(target.officer_user_id)), target))
            else:
                officer_iter = (
                    self.list_officer_profiles()
                    if self._use_postgres
                    else list(self._officers.values())
                )
                for off in officer_iter:
                    reason = self._evaluate_candidate(
                        off,
                        protected_case_id=req.protected_case_id,
                        jurisdiction=req.jurisdiction,
                        excluded=excluded,
                    )
                    if reason is not None:
                        rejected.append({"officer_user_id": str(off.officer_user_id), "reason": reason})
                        continue
                    spec_overlap = len(concern_set & set(off.specializations))
                    continuity_bonus = 0 if off.officer_user_id in previous_set else 1
                    # Rank: higher specialization overlap -> lower workload -> continuity -> deterministic ID
                    sort_key = (-spec_overlap, off.active_workload, continuity_bonus, str(off.officer_user_id))
                    eligible.append((sort_key, off))

            if not eligible:
                esc_event = {
                    "event_type": "nyaya.assignment.no_eligible_officer_escalated",
                    "protected_case_id": str(req.protected_case_id),
                    "tracking_ref": case.tracking_ref,
                    "safety_level": case.safety_level,
                    "reason": "NO_ELIGIBLE_INDEPENDENT_OFFICER",
                    "occurred_at": datetime.now(UTC).isoformat(),
                }
                self._escalations.append(esc_event)
                result = AssignmentDecisionResult(
                    assigned=False,
                    assignment=None,
                    escalated_unassigned=True,
                    escalation_event=esc_event,
                    rejected_candidates=rejected,
                )
                if req.idempotency_key:
                    self._by_idempotency[req.idempotency_key] = result
                return result

            eligible.sort(key=lambda pair: pair[0])
            chosen = eligible[0][1]
            now = datetime.now(UTC)

            prev_active = self._active_by_case.get(req.protected_case_id)
            prev_officer_id: uuid.UUID | None = None
            new_version = 1
            if prev_active is not None:
                prev_officer_id = prev_active.officer_user_id
                new_version = prev_active.case_version + 1
                released = prev_active.model_copy(update={"assignment_status": "REASSIGNED"})
                self._assignments = [
                    released if a.assignment_id == prev_active.assignment_id else a
                    for a in self._assignments
                ]
                prev_off = self._officers.get(prev_active.officer_user_id)
                if prev_off is not None and prev_off.active_workload > 0:
                    self._officers[prev_active.officer_user_id] = prev_off.model_copy(
                        update={"active_workload": prev_off.active_workload - 1, "updated_at": now}
                    )

            new_assignment = AssignmentRecordView(
                assignment_id=uuid.uuid4(),
                protected_case_id=req.protected_case_id,
                officer_user_id=chosen.officer_user_id,
                previous_officer_user_id=prev_officer_id,
                assignment_kind=(
                    "REASSIGN"
                    if prev_active is not None
                    else assignment_kind  # type: ignore[arg-type]
                ),
                assignment_status="ACTIVE",
                reason_code=req.reason_code,
                case_version=new_version,
                created_at=now,
            )
            self._assignments.append(new_assignment)
            self._active_by_case[req.protected_case_id] = new_assignment
            self._previous_officers_by_case.setdefault(req.protected_case_id, set()).add(
                chosen.officer_user_id
            )
            self._officers[chosen.officer_user_id] = chosen.model_copy(
                update={"active_workload": chosen.active_workload + 1, "updated_at": now}
            )

            result = AssignmentDecisionResult(
                assigned=True,
                assignment=new_assignment,
                escalated_unassigned=False,
                rejected_candidates=rejected,
            )
            if req.idempotency_key:
                self._by_idempotency[req.idempotency_key] = result
            if self._use_postgres:
                pg_save_assignment(new_assignment, prev_active.assignment_id if prev_active else None)
            return result

    def is_assigned_authorized_officer(
        self,
        *,
        protected_case_id: uuid.UUID,
        officer_user_id: uuid.UUID,
    ) -> bool:
        if self._use_postgres:
            off_row = _pg_get_officer_profile(officer_user_id)
            if (
                off_row is None
                or not off_row["is_active"]
                or not off_row["can_handle_sensitive_cases"]
            ):
                return False
            if _pg_has_active_conflict(protected_case_id, officer_user_id):
                return False
            active_row = pg_get_active_assignment(protected_case_id)
            return active_row is not None and active_row["officer_user_id"] == officer_user_id
        with self._lock:
            off = self._officers.get(officer_user_id)
            if off is None or not off.is_active or not off.can_handle_sensitive_cases:
                return False
            active = self._active_by_case.get(protected_case_id)
            return active is not None and active.officer_user_id == officer_user_id

    def list_officer_assigned_cases(self, officer_user_id: uuid.UUID) -> list[dict[str, Any]]:
        if self._use_postgres:
            off_row = _pg_get_officer_profile(officer_user_id)
            if (
                off_row is None
                or not off_row["is_active"]
                or not off_row["can_handle_sensitive_cases"]
            ):
                raise PermissionError("Active sensitive-case officer authorization required.")
            return _pg_list_active_assignments_for_officer(officer_user_id)
        with self._lock:
            off = self._officers.get(officer_user_id)
            if off is None or not off.is_active or not off.can_handle_sensitive_cases:
                raise PermissionError("Active sensitive-case officer authorization required.")
            out: list[dict[str, Any]] = []
            for case_id, active in self._active_by_case.items():
                if active.officer_user_id != officer_user_id:
                    continue
                case = self._cases._cases_by_id.get(case_id)
                if case is None:
                    continue
                out.append(
                    {
                        "protected_case_id": str(case.case_id),
                        "tracking_ref": case.tracking_ref,
                        "routing_track": case.routing_track,
                        "concern_labels": list(case.concern_labels),
                        "safety_level": case.safety_level,
                        "urgent_escalation_required": case.urgent_escalation_required,
                        "lifecycle_state": case.lifecycle_state,
                        "redacted_summary": case.redacted_summary,
                        "assignment_id": str(active.assignment_id),
                        "case_version": active.case_version,
                        "created_at": case.created_at.isoformat(),
                    }
                )
            return out

    def get_assignment_history(self, protected_case_id: uuid.UUID) -> list[AssignmentRecordView]:
        if self._use_postgres:
            return [AssignmentRecordView(**r) for r in _pg_list_assignment_history(protected_case_id)]
        with self._lock:
            return [a for a in self._assignments if a.protected_case_id == protected_case_id]

    def add_private_note(
        self,
        *,
        protected_case_id: uuid.UUID,
        officer_user_id: uuid.UUID,
        note_text: str,
    ) -> PrivateCaseNoteView:
        if not self.is_assigned_authorized_officer(
            protected_case_id=protected_case_id,
            officer_user_id=officer_user_id,
        ):
            raise PermissionError("Only the assigned authorized specialist may add private notes.")
        note = PrivateCaseNoteView(
            note_id=uuid.uuid4(),
            protected_case_id=protected_case_id,
            author_officer_user_id=officer_user_id,
            note_text=note_text.strip(),
            created_at=datetime.now(UTC),
        )
        with self._lock:
            self._notes.append(note)
        if self._use_postgres:
            pg_save_private_note(note)
        return note

    def list_private_notes(
        self,
        *,
        protected_case_id: uuid.UUID,
        officer_user_id: uuid.UUID,
    ) -> list[PrivateCaseNoteView]:
        if not self.is_assigned_authorized_officer(
            protected_case_id=protected_case_id,
            officer_user_id=officer_user_id,
        ):
            raise PermissionError("Only the assigned authorized specialist may read private notes.")
        if self._use_postgres:
            return [PrivateCaseNoteView(**r) for r in _pg_list_private_notes(protected_case_id)]
        with self._lock:
            return [n for n in self._notes if n.protected_case_id == protected_case_id]

    def list_escalations(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._escalations)
