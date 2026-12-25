"""Canonical R00-R10 / R99 decision engine, digital correction gate, and replay store."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.features.v4_runtime import CanonicalLockManager

from ._contracts_bridge import C5DecisionPacket, C7NotificationReceipt, VirtualClock
from .rules import evaluate_decision_rules
from .schemas import (
    DecisionCommitBlockedError,
    DecisionCommitRequest,
    DecisionCommitResult,
    DecisionEvaluationInput,
    DecisionPreviewResult,
    DigitalCorrectionMismatchError,
    DigitalCorrectionPort,
    DigitalEffectReceipt,
)


class InMemoryDigitalRecordStore(DigitalCorrectionPort):
    """Test/sandbox digital correction port with independent read-back verification."""

    def __init__(
        self,
        initial_records: dict[tuple[str, str], str] | None = None,
        *,
        injected_readback_mismatch: dict[tuple[str, str], str | None] | None = None,
    ) -> None:
        self._records: dict[tuple[str, str], str] = dict(initial_records or {})
        self._injected_mismatch: dict[tuple[str, str], str | None] = dict(
            injected_readback_mismatch or {}
        )
        self.apply_count: int = 0
        self.readback_count: int = 0
        self.applied_history: list[dict[str, Any]] = []

    def get_record(self, target_record_id: str, field_name: str) -> str | None:
        return self._records.get((target_record_id, field_name))

    def apply_correction(
        self,
        *,
        case_id: str,
        target_record_id: str,
        field_name: str,
        new_value: str,
    ) -> dict[str, Any]:
        key = (target_record_id, field_name)
        before_value = self._records.get(key)
        self._records[key] = new_value
        self.apply_count += 1
        receipt_ref = f"dig_{uuid.uuid4().hex[:14]}"
        entry = {
            "case_id": case_id,
            "target_record_id": target_record_id,
            "field_name": field_name,
            "before_value": before_value,
            "after_value": new_value,
            "receipt_ref": receipt_ref,
        }
        self.applied_history.append(entry)
        return entry

    def read_back(self, *, target_record_id: str, field_name: str) -> str | None:
        self.readback_count += 1
        key = (target_record_id, field_name)
        if key in self._injected_mismatch:
            return self._injected_mismatch[key]
        return self._records.get(key)


class CanonicalDecisionEngine:
    """Separates pure decision preview from locked, transactional, idempotent commit."""

    def __init__(
        self,
        *,
        lock_manager: CanonicalLockManager | None = None,
        digital_store: DigitalCorrectionPort | None = None,
        clock: VirtualClock | None = None,
    ) -> None:
        self._locks = lock_manager or CanonicalLockManager()
        self._digital_store = digital_store or InMemoryDigitalRecordStore()
        self._clock = clock
        self._packets: dict[str, C5DecisionPacket] = {}
        self._commits_by_key: dict[str, DecisionCommitResult] = {}
        self._commits_by_case: dict[str, list[DecisionCommitResult]] = {}
        self._audit_events: list[dict[str, Any]] = []
        self._outbox_notices: list[C7NotificationReceipt] = []

    def _now(self) -> datetime:
        if self._clock is not None:
            return self._clock.now()
        return datetime.now(UTC)

    @property
    def audit_events(self) -> list[dict[str, Any]]:
        return list(self._audit_events)

    @property
    def outbox_notices(self) -> list[C7NotificationReceipt]:
        return list(self._outbox_notices)

    def get_commits_for_case(self, case_id: str) -> list[DecisionCommitResult]:
        return list(self._commits_by_case.get(case_id, []))

    def preview(self, inp: DecisionEvaluationInput) -> DecisionPreviewResult:
        """Pure non-mutating R00-R10 / R99 evaluation returning all blockers + C5 packet."""
        res = evaluate_decision_rules(inp, now=self._now())
        self._packets[f"{inp.packet_id}:{inp.packet_version}"] = res.c5_packet
        return res

    def commit(
        self,
        req: DecisionCommitRequest,
        initial_input: DecisionEvaluationInput,
        *,
        state_reloader: Callable[[DecisionEvaluationInput], DecisionEvaluationInput] | None = None,
    ) -> DecisionCommitResult:
        """Lock case, re-read state in tx, enforce rules/read-back, emit C6+C7 atomically."""
        targets = CanonicalLockManager.canonicalize_targets(
            case_id=initial_input.case_id,
            outbox_key=req.idempotency_key,
        )
        with self._locks.acquire_many(targets):
            existing = self._commits_by_key.get(req.idempotency_key)
            if existing is not None:
                return existing.model_copy(update={"replayed_from_original": True})

            now = self._now()
            live_input = (
                state_reloader(initial_input) if state_reloader is not None else initial_input
            )
            preview_res = evaluate_decision_rules(live_input, now=now)
            self._packets[f"{live_input.packet_id}:{live_input.packet_version}"] = (
                preview_res.c5_packet
            )

            if preview_res.blockers:
                top_blocker = preview_res.blockers[0]
                self._audit_events.append(
                    {
                        "event": "DECISION_COMMIT_BLOCKED",
                        "case_id": live_input.case_id,
                        "epoch": live_input.current_epoch,
                        "controlling_rule_id": top_blocker.rule_id,
                        "blocker_codes": [b.blocker_code for b in preview_res.blockers],
                        "actor_kind": req.actor_kind,
                        "actor_id": req.actor_id,
                        "idempotency_key": req.idempotency_key,
                        "recorded_at": now.isoformat(),
                    }
                )
                raise DecisionCommitBlockedError(
                    top_blocker.rule_id,
                    f"{top_blocker.blocker_code}: {top_blocker.explanation}",
                )

            digital_receipt: DigitalEffectReceipt | None = None
            digital_verified = False

            if preview_res.can_auto_resolve_digital:
                # G02: Routine digital auto-resolution executes under AI_SYSTEM by default
                if req.digital_correction is None:
                    raise DecisionCommitBlockedError(
                        "R08",
                        "Routine digital correction requires target digital_correction payload.",
                    )
                applied = self._digital_store.apply_correction(
                    case_id=live_input.case_id,
                    target_record_id=req.digital_correction.target_record_id,
                    field_name=req.digital_correction.field_name,
                    new_value=req.digital_correction.new_value,
                )
                readback_value = self._digital_store.read_back(
                    target_record_id=req.digital_correction.target_record_id,
                    field_name=req.digital_correction.field_name,
                )
                if readback_value != req.digital_correction.new_value:
                    self._audit_events.append(
                        {
                            "event": "DIGITAL_CORRECTION_READBACK_MISMATCH",
                            "case_id": live_input.case_id,
                            "target_record_id": req.digital_correction.target_record_id,
                            "field_name": req.digital_correction.field_name,
                            "expected": req.digital_correction.new_value,
                            "actual_readback": readback_value,
                            "recorded_at": now.isoformat(),
                        }
                    )
                    raise DigitalCorrectionMismatchError(
                        f"Read-back mismatch on {req.digital_correction.target_record_id}."
                        f"{req.digital_correction.field_name}: expected "
                        f"'{req.digital_correction.new_value}', got '{readback_value}'."
                    )
                digital_receipt = DigitalEffectReceipt(
                    target_record_id=req.digital_correction.target_record_id,
                    field_name=req.digital_correction.field_name,
                    before_value=applied.get("before_value"),
                    expected_after_value=req.digital_correction.new_value,
                    readback_value=readback_value,
                    readback_matched=True,
                    receipt_ref=str(applied.get("receipt_ref") or f"dig_{uuid.uuid4().hex[:12]}"),
                    recorded_at=now,
                )
                digital_verified = True
            else:
                # R09 physical / R10 manual digital: explicit human approval required
                if req.actor_kind == "AI_SYSTEM":
                    raise DecisionCommitBlockedError(
                        "R01",
                        "AI_SYSTEM cannot commit physical or non-auto-resolvable decisions.",
                    )
                if not req.explicit_human_approval:
                    raise DecisionCommitBlockedError(
                        preview_res.controlling_rule_id,
                        "Explicit human approval checkbox/confirmation is required before commit.",
                    )
                if req.digital_correction is not None and not live_input.is_physical_work:
                    applied = self._digital_store.apply_correction(
                        case_id=live_input.case_id,
                        target_record_id=req.digital_correction.target_record_id,
                        field_name=req.digital_correction.field_name,
                        new_value=req.digital_correction.new_value,
                    )
                    readback_value = self._digital_store.read_back(
                        req.digital_correction.target_record_id,
                        req.digital_correction.field_name,
                    )
                    if readback_value != req.digital_correction.new_value:
                        raise DigitalCorrectionMismatchError(
                            f"Read-back mismatch on {req.digital_correction.target_record_id}."
                            f"{req.digital_correction.field_name}."
                        )
                    digital_receipt = DigitalEffectReceipt(
                        target_record_id=req.digital_correction.target_record_id,
                        field_name=req.digital_correction.field_name,
                        before_value=applied.get("before_value"),
                        expected_after_value=req.digital_correction.new_value,
                        readback_value=readback_value,
                        readback_matched=True,
                        receipt_ref=str(
                            applied.get("receipt_ref") or f"dig_{uuid.uuid4().hex[:12]}"
                        ),
                        recorded_at=now,
                    )
                    digital_verified = True

            commit_id = f"dec_{uuid.uuid4().hex[:16]}"
            resolution_identity_id = f"res_{uuid.uuid4().hex[:16]}"
            r07_version: int | None = None
            retained_timeout_receipt: str | None = None
            if (
                live_input.c4_consultation is not None
                and (
                    live_input.c4_consultation.timed_out_count > 0
                    or live_input.c4_consultation.unreachable_count > 0
                    or live_input.c4_consultation.responded_count == 0
                )
                and live_input.r07_exception is not None
                and live_input.r07_exception.evidence_version
                == live_input.c4_consultation.evidence_version
            ):
                r07_version = live_input.r07_exception.evidence_version
                retained_timeout_receipt = live_input.r07_exception.historical_timeout_receipt

            notice_citizen = C7NotificationReceipt(
                action_id=f"act_dec_{commit_id}",
                logical_notice_id=f"notice_dec_{live_input.case_id}_{commit_id}",
                channel="in_app",
                audience_key=f"citizen_case:{live_input.case_id}",
                visibility="citizen_owner",
                redacted_facts={
                    "case_id": live_input.case_id,
                    "controlling_rule_id": preview_res.controlling_rule_id,
                    "resulting_status": "RESOLVED",
                    "resolution_identity_id": resolution_identity_id,
                },
                receipt_status="queued",
                recorded_at=now,
                delivered_at=None,
                template_revision="v4-a08-r1",
            )
            notices = [notice_citizen]
            if retained_timeout_receipt is not None or live_input.is_sensitive:
                notices.append(
                    C7NotificationReceipt(
                        action_id=f"act_sup_{commit_id}",
                        logical_notice_id=f"notice_sup_{live_input.case_id}_{commit_id}",
                        channel="in_app",
                        audience_key=f"supervisor_case:{live_input.case_id}",
                        visibility="staff_scoped",
                        redacted_facts={
                            "case_id": live_input.case_id,
                            "controlling_rule_id": preview_res.controlling_rule_id,
                            "retained_timeout_receipt": retained_timeout_receipt or "none",
                        },
                        receipt_status="queued",
                        recorded_at=now,
                        delivered_at=None,
                        template_revision="v4-a08-r1",
                    )
                )

            result = DecisionCommitResult(
                commit_id=commit_id,
                idempotency_key=req.idempotency_key,
                case_id=live_input.case_id,
                epoch=live_input.current_epoch,
                resolution_identity_id=resolution_identity_id,
                packet_id=preview_res.c5_packet.packet_id,
                packet_version=preview_res.c5_packet.version,
                packet_digest=preview_res.c5_packet.digest,
                controlling_rule_id=preview_res.controlling_rule_id,
                resulting_status="RESOLVED",
                actor_kind=req.actor_kind,
                actor_id=req.actor_id,
                blockers=[],
                digital_effect_receipt=digital_receipt,
                digital_readback_verified=digital_verified,
                r07_exception_evidence_version=r07_version,
                retained_timeout_receipt=retained_timeout_receipt,
                c7_notice_intents=notices,
                audit_event_recorded=True,
                replayed_from_original=False,
                committed_at=now,
            )

            self._commits_by_key[req.idempotency_key] = result
            self._commits_by_case.setdefault(live_input.case_id, []).append(result)
            self._outbox_notices.extend(notices)
            self._audit_events.append(
                {
                    "event": "DECISION_COMMITTED",
                    "commit_id": commit_id,
                    "resolution_identity_id": resolution_identity_id,
                    "case_id": live_input.case_id,
                    "epoch": live_input.current_epoch,
                    "controlling_rule_id": preview_res.controlling_rule_id,
                    "actor_kind": req.actor_kind,
                    "actor_id": req.actor_id,
                    "packet_digest": preview_res.c5_packet.digest,
                    "r07_exception_evidence_version": r07_version,
                    "retained_timeout_receipt": retained_timeout_receipt,
                    "recorded_at": now.isoformat(),
                }
            )
            return result
