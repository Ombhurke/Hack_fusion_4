"""Durable protected intake, lifecycle history, and review-queue service for Nyaya Module 1."""

from __future__ import annotations

import logging
import secrets
import threading
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.features.nyaya.classifier import HybridSensitiveClassifier
from app.features.nyaya.isolation import (
    can_access_protected_case,
    redact_nyaya_payload,
)
from app.features.nyaya.pg_store import (
    pg_get_protected_case_by_id,
    pg_get_protected_case_by_idempotency,
    pg_get_protected_case_by_ref,
    pg_list_citizen_cases as _pg_list_citizen_cases,
    pg_list_queue_entries as _pg_list_queue_entries,
    pg_load_protected_cases,
    pg_save_protected_case,
)
from app.features.nyaya.routing import (
    build_minimal_follow_up_questions,
    build_safety_assessment,
    evaluate_nyaya_routing,
)
from app.features.nyaya.schemas import (
    NyayaQueueHandoffEvent,
    ProtectedCaseCitizenView,
    ProtectedCaseLifecycleState,
    ProtectedCaseStatusEvent,
    ProtectedIntakeRequest,
    SupportedLanguage,
)

logger = logging.getLogger("loksuno.nyaya.service")


def _generate_tracking_ref() -> str:
    year = datetime.now(UTC).year
    token = secrets.token_hex(4).upper()
    return f"NY-{year}-{token}"


def _build_redacted_summary(labels: list[str], routing_track: str) -> str:
    if labels:
        return f"Protected report ({', '.join(labels)}) queued for confidential review."
    if routing_track == "UNCERTAIN_CONFIDENTIAL_REVIEW":
        return "Ambiguous potentially sensitive report queued for confidential human review."
    return "Protected report queued for confidential review."


@dataclass
class StoredProtectedCase:
    case_id: uuid.UUID
    tracking_ref: str
    citizen_user_id: uuid.UUID
    routing_track: str
    concern_labels: list[str]
    safety_level: str
    urgent_escalation_required: bool
    lifecycle_state: ProtectedCaseLifecycleState
    preferred_language: SupportedLanguage
    classifier_source: str
    classifier_model_id: str | None
    policy_reasons: list[str]
    redacted_summary: str
    idempotency_key: str | None
    confidential_payload_enc_ref: str
    created_at: datetime
    updated_at: datetime
    # Module 1 invariants (always False)
    photo_required: bool = False
    gps_required: bool = False
    auto_close_allowed: bool = False
    contractor_allowed: bool = False
    public_feed_visible: bool = False
    duplicate_linking_allowed: bool = False
    voting_allowed: bool = False
    external_comms_allowed: bool = False
    status_history: list[ProtectedCaseStatusEvent] = field(default_factory=list)


@dataclass
class StoredQueueEntry:
    queue_id: uuid.UUID
    protected_case_id: uuid.UUID
    queue_status: str
    priority_rank: int
    urgent_flag: bool
    routing_track: str
    concern_labels: list[str]
    created_at: datetime


class NyayaProtectedCaseService:
    """Thread-safe durable protected case intake & queue service (Module 1)."""

    def __init__(
        self,
        *,
        classifier: HybridSensitiveClassifier | None = None,
        storage_mode: str = "memory",
        use_postgres: bool = False,
    ) -> None:
        self._classifier = classifier or HybridSensitiveClassifier()
        self._use_postgres = use_postgres
        self._storage_mode = "postgres" if use_postgres else storage_mode
        self._lock = threading.Lock()
        self._cases_by_id: dict[uuid.UUID, StoredProtectedCase] = {}
        self._cases_by_ref: dict[str, uuid.UUID] = {}
        self._cases_by_idempotency: dict[tuple[uuid.UUID, str], uuid.UUID] = {}
        self._queue: dict[uuid.UUID, StoredQueueEntry] = {}
        self._events: list[NyayaQueueHandoffEvent] = []

    @property
    def storage_mode(self) -> str:
        return self._storage_mode

    def _to_citizen_view(
        self,
        record: StoredProtectedCase,
        *,
        deduplicated: bool = False,
    ) -> ProtectedCaseCitizenView:
        clf_preview = self._classifier.classify(
            "",
            language=record.preferred_language,
        )
        # Reconstruct safety & follow-up cleanly without re-exposing raw complaint text
        clf_preview.concern_labels = list(record.concern_labels)  # type: ignore[assignment]
        clf_preview.is_sensitive_legal = record.routing_track == "SENSITIVE_LEGAL"
        clf_preview.is_ambiguous = record.routing_track == "UNCERTAIN_CONFIDENTIAL_REVIEW"
        if record.urgent_escalation_required:
            clf_preview.urgency_signals = ["immediate_danger"]
        safety = build_safety_assessment(clf_preview, language=record.preferred_language)
        follow_ups = build_minimal_follow_up_questions(
            clf_preview,
            record.routing_track,  # type: ignore[arg-type]
            language=record.preferred_language,
        )
        return ProtectedCaseCitizenView(
            case_id=record.case_id,
            tracking_ref=record.tracking_ref,
            routing_track=record.routing_track,  # type: ignore[arg-type]
            lifecycle_state=record.lifecycle_state,
            concern_labels=list(record.concern_labels),  # type: ignore[arg-type]
            safety_level=record.safety_level,  # type: ignore[arg-type]
            urgent_escalation_required=record.urgent_escalation_required,
            preferred_language=record.preferred_language,
            safety=safety,
            follow_up_questions=follow_ups,
            status_history=list(record.status_history),
            created_at=record.created_at,
            updated_at=record.updated_at,
            deduplicated_existing=deduplicated,
        )

    def _dict_to_stored_case(self, r: dict[str, Any]) -> StoredProtectedCase:
        history = [
            ProtectedCaseStatusEvent(
                event_id=h["event_id"],
                from_state=h["from_state"],
                to_state=h["to_state"],
                actor_kind=h["actor_kind"],
                reason_code=h["reason_code"],
                redacted_note=h["redacted_note"],
                created_at=h["created_at"],
            )
            for h in r["status_history"]
        ]
        return StoredProtectedCase(
            case_id=r["case_id"],
            tracking_ref=r["tracking_ref"],
            citizen_user_id=r["citizen_user_id"],
            routing_track=r["routing_track"],
            concern_labels=r["concern_labels"],
            safety_level=r["safety_level"],
            urgent_escalation_required=r["urgent_escalation_required"],
            lifecycle_state=r["lifecycle_state"],
            preferred_language=r["preferred_language"],
            classifier_source=r["classifier_source"],
            classifier_model_id=r["classifier_model_id"],
            policy_reasons=r["policy_reasons"],
            redacted_summary=r["redacted_summary"],
            idempotency_key=r["idempotency_key"],
            confidential_payload_enc_ref=r["confidential_payload_enc_ref"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
            status_history=history,
        )

    def get_stored_case_by_id(self, case_id: uuid.UUID) -> StoredProtectedCase | None:
        if self._use_postgres:
            row = pg_get_protected_case_by_id(case_id)
            return self._dict_to_stored_case(row) if row is not None else None
        with self._lock:
            return self._cases_by_id.get(case_id)

    def submit_protected_intake(
        self,
        *,
        citizen_user_id: uuid.UUID,
        payload: ProtectedIntakeRequest,
    ) -> ProtectedCaseCitizenView:
        """Register a confidential sensitive/uncertain grievance idempotently."""
        idem_key = (payload.idempotency_key or "").strip() or None

        if self._use_postgres and idem_key is not None:
            existing_row = pg_get_protected_case_by_idempotency(citizen_user_id, idem_key)
            if existing_row is not None:
                return self._to_citizen_view(
                    self._dict_to_stored_case(existing_row),
                    deduplicated=True,
                )

        with self._lock:
            if idem_key is not None:
                existing_id = self._cases_by_idempotency.get((citizen_user_id, idem_key))
                if existing_id is not None:
                    return self._to_citizen_view(
                        self._cases_by_id[existing_id],
                        deduplicated=True,
                    )

        decision = evaluate_nyaya_routing(
            payload.complaint_text,
            classifier=self._classifier,
            language=payload.preferred_language,
        )

        # Fail closed: if intake comes through the confidential Nyaya endpoint,
        # never route it into ordinary municipal automation even if text is minimal.
        routing_track = (
            decision.routing_track
            if decision.routing_track in {"SENSITIVE_LEGAL", "UNCERTAIN_CONFIDENTIAL_REVIEW"}
            else "UNCERTAIN_CONFIDENTIAL_REVIEW"
        )
        now = datetime.now(UTC)
        case_id = uuid.uuid4()
        tracking_ref = _generate_tracking_ref()
        urgent = decision.safety.urgent_escalation_required
        final_state: ProtectedCaseLifecycleState = (
            "URGENT_HUMAN_ESCALATION" if urgent else "QUEUED_FOR_CONFIDENTIAL_REVIEW"
        )
        priority_rank = 10 if urgent else (30 if decision.safety.safety_level == "ELEVATED" else 50)
        redacted_summary = _build_redacted_summary(
            list(decision.classification.concern_labels),
            routing_track,
        )

        history = [
            ProtectedCaseStatusEvent(
                event_id=uuid.uuid4(),
                from_state=None,
                to_state="CONFIDENTIAL_RECEIVED",
                actor_kind="citizen",
                reason_code="CONFIDENTIAL_INTAKE_RECORDED",
                redacted_note="Report received in confidential protected storage.",
                created_at=now,
            ),
            ProtectedCaseStatusEvent(
                event_id=uuid.uuid4(),
                from_state="CONFIDENTIAL_RECEIVED",
                to_state="SAFETY_ASSESSMENT_COMPLETE",
                actor_kind="system",
                reason_code=f"SAFETY_LEVEL_{decision.safety.safety_level}",
                redacted_note="Automated safety screening complete.",
                created_at=now,
            ),
            ProtectedCaseStatusEvent(
                event_id=uuid.uuid4(),
                from_state="SAFETY_ASSESSMENT_COMPLETE",
                to_state=final_state,
                actor_kind="system",
                reason_code="URGENT_HUMAN_ESCALATION" if urgent else "QUEUED_FOR_MODULE2_REVIEW",
                redacted_note=(
                    "Escalated for immediate authorized human attention."
                    if urgent
                    else "Safely queued for confidential authorized review."
                ),
                created_at=now,
            ),
        ]

        record = StoredProtectedCase(
            case_id=case_id,
            tracking_ref=tracking_ref,
            citizen_user_id=citizen_user_id,
            routing_track=routing_track,
            concern_labels=list(decision.classification.concern_labels),
            safety_level=decision.safety.safety_level,
            urgent_escalation_required=urgent,
            lifecycle_state=final_state,
            preferred_language=payload.preferred_language,
            classifier_source=decision.classification.classifier_source,
            classifier_model_id=decision.classification.classifier_model_id,
            policy_reasons=list(decision.policy_reasons),
            redacted_summary=redacted_summary,
            idempotency_key=idem_key,
            # Placeholder reference pointing to private encrypted storage boundary
            confidential_payload_enc_ref=f"private://nyaya-cases/{case_id}/payload.enc",
            created_at=now,
            updated_at=now,
            status_history=history,
        )

        queue_entry = StoredQueueEntry(
            queue_id=uuid.uuid4(),
            protected_case_id=case_id,
            queue_status="ESCALATED" if urgent else "QUEUED",
            priority_rank=priority_rank,
            urgent_flag=urgent,
            routing_track=routing_track,
            concern_labels=list(decision.classification.concern_labels),
            created_at=now,
        )

        event = NyayaQueueHandoffEvent(
            event_type=(
                "nyaya.protected_case.urgent_escalated"
                if urgent
                else "nyaya.protected_case.queued"
            ),
            protected_case_id=case_id,
            tracking_ref=tracking_ref,
            routing_track=routing_track,  # type: ignore[arg-type]
            concern_labels=list(decision.classification.concern_labels),  # type: ignore[arg-type]
            safety_level=decision.safety.safety_level,
            urgent_flag=urgent,
            queue_status="ESCALATED" if urgent else "QUEUED",
            priority_rank=priority_rank,
            occurred_at=now,
            metadata={
                "has_evidence_refs": bool(payload.evidence_attachment_refs),
                "photo_required": False,
                "gps_required": False,
            },
        )

        with self._lock:
            if idem_key is not None:
                existing_id = self._cases_by_idempotency.get((citizen_user_id, idem_key))
                if existing_id is not None:
                    return self._to_citizen_view(
                        self._cases_by_id[existing_id],
                        deduplicated=True,
                    )
            if self._use_postgres:
                pg_save_protected_case(record, queue_entry)
            if idem_key is not None:
                self._cases_by_idempotency[(citizen_user_id, idem_key)] = case_id
            self._cases_by_id[case_id] = record
            self._cases_by_ref[tracking_ref] = case_id
            self._queue[case_id] = queue_entry
            self._events.append(event)

        # Log strictly redacted metadata (never raw complaint text, PII, or GPS)
        logger.info("Nyaya protected case queued: %s", redact_nyaya_payload(event.model_dump(mode="json")))

        return self._to_citizen_view(record, deduplicated=False)

    def list_citizen_cases(self, citizen_user_id: uuid.UUID) -> list[ProtectedCaseCitizenView]:
        if self._use_postgres:
            rows = _pg_list_citizen_cases(citizen_user_id)
            return [self._to_citizen_view(self._dict_to_stored_case(r)) for r in rows]
        with self._lock:
            records = [
                r for r in self._cases_by_id.values() if r.citizen_user_id == citizen_user_id
            ]
        records.sort(key=lambda r: r.created_at, reverse=True)
        return [self._to_citizen_view(r) for r in records]

    def get_case_for_actor(
        self,
        *,
        tracking_ref: str,
        actor_user_id: uuid.UUID,
        actor_role: str,
        is_nyaya_specialist: bool = False,
    ) -> ProtectedCaseCitizenView | None:
        if self._use_postgres:
            row = pg_get_protected_case_by_ref(tracking_ref)
            if row is None:
                return None
            record = self._dict_to_stored_case(row)
        else:
            with self._lock:
                case_id = self._cases_by_ref.get(tracking_ref.strip().upper())
                if case_id is None:
                    return None
                record = self._cases_by_id[case_id]
        if not can_access_protected_case(
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            case_owner_id=record.citizen_user_id,
            is_nyaya_specialist=is_nyaya_specialist,
        ):
            raise PermissionError("Not authorized to access this protected case.")
        return self._to_citizen_view(record)

    def list_queue_handoff_events(self) -> list[NyayaQueueHandoffEvent]:
        with self._lock:
            return list(self._events)

    def list_queue_entries(self) -> list[dict[str, Any]]:
        if self._use_postgres:
            return _pg_list_queue_entries()
        with self._lock:
            entries = sorted(
                self._queue.values(),
                key=lambda q: (not q.urgent_flag, q.priority_rank, q.created_at),
            )
        return [
            {
                "queue_id": str(q.queue_id),
                "protected_case_id": str(q.protected_case_id),
                "queue_status": q.queue_status,
                "priority_rank": q.priority_rank,
                "urgent_flag": q.urgent_flag,
                "routing_track": q.routing_track,
                "concern_labels": list(q.concern_labels),
                "created_at": q.created_at.isoformat(),
            }
            for q in entries
        ]


    def reload_from_postgres(self) -> int:
        """Hydrate in-process cache from durable PostgreSQL tables (restart recovery)."""
        if not self._use_postgres:
            return 0
        rows = pg_load_protected_cases()
        with self._lock:
            self._cases_by_id.clear()
            self._cases_by_ref.clear()
            self._cases_by_idempotency.clear()
            for r in rows:
                history = [
                    ProtectedCaseStatusEvent(
                        event_id=h["event_id"],
                        from_state=h["from_state"],
                        to_state=h["to_state"],
                        actor_kind=h["actor_kind"],
                        reason_code=h["reason_code"],
                        redacted_note=h["redacted_note"],
                        created_at=h["created_at"],
                    )
                    for h in r["status_history"]
                ]
                rec = StoredProtectedCase(
                    case_id=r["case_id"],
                    tracking_ref=r["tracking_ref"],
                    citizen_user_id=r["citizen_user_id"],
                    routing_track=r["routing_track"],
                    concern_labels=r["concern_labels"],
                    safety_level=r["safety_level"],
                    urgent_escalation_required=r["urgent_escalation_required"],
                    lifecycle_state=r["lifecycle_state"],
                    preferred_language=r["preferred_language"],
                    classifier_source=r["classifier_source"],
                    classifier_model_id=r["classifier_model_id"],
                    policy_reasons=r["policy_reasons"],
                    redacted_summary=r["redacted_summary"],
                    idempotency_key=r["idempotency_key"],
                    confidential_payload_enc_ref=r["confidential_payload_enc_ref"],
                    created_at=r["created_at"],
                    updated_at=r["updated_at"],
                    status_history=history,
                )
                self._cases_by_id[rec.case_id] = rec
                self._cases_by_ref[rec.tracking_ref] = rec.case_id
                if rec.idempotency_key:
                    self._cases_by_idempotency[(rec.citizen_user_id, rec.idempotency_key)] = (
                        rec.case_id
                    )
        return len(rows)


_DEFAULT_SERVICE = NyayaProtectedCaseService(use_postgres=True)


def get_nyaya_service() -> NyayaProtectedCaseService:
    return _DEFAULT_SERVICE
