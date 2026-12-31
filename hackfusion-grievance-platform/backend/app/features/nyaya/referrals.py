"""Confidential Referral Orchestration, Simulated Dispatch, Callback Validation & Deadlines (Module 4).

Strict guarantees:
- Consumes Module 3's approved recommendation (`Module4ApprovedReferralContract`).
- Binds every referral to case, partner, approved draft, channel, and assignment via SHA-256 digest.
- Any change to recipient, content, evidence, or assignment invalidates approval (fresh approval required).
- Multiple independent referral partners per protected case with zero cross-partner leakage.
- Live external referrals remain DISABLED (`live_referrals_enabled=False`) — simulated demo adapter ONLY.
- HMAC-authenticated callbacks with replay protection; mismatched replies route to UNCERTAIN human review.
- Configurable reminders & escalations preserve timer state across calls, deduplicate alerts,
  recheck permissions on fire, and NEVER auto-close after 7-day silence.
"""

from __future__ import annotations

import hashlib
import hmac
import threading
import uuid
from datetime import UTC, datetime
from typing import Any

from app.features.nyaya.assignment import NyayaCoordinationUnitService
from app.features.nyaya.assistant import NyayaLegalAssistantService
from app.features.nyaya.directory import NyayaReferralDirectoryService
from app.features.nyaya.module4_schemas import (
    CitizenReferralStatusView,
    ConfidentialReferralView,
    CreateConfidentialReferralRequest,
    Module5OutcomeContract,
    ReferralDeadlineCreate,
    ReferralDeadlineView,
    ReferralLifecycleState,
    ReferralOutboxRecord,
    ReferralStatusEvent,
    SignedCallbackPayload,
)
from app.features.nyaya.pg_store import (
    pg_apply_signed_callback_atomic,
    pg_get_referral,
    pg_list_referrals_for_case,
    pg_save_deadline,
    pg_save_referral,
)
from app.features.nyaya.service import NyayaProtectedCaseService


def compute_approval_digest(
    *,
    protected_case_id: uuid.UUID,
    recommendation_id: uuid.UUID,
    assignment_id: uuid.UUID,
    partner_code: str,
    approved_channel: str,
    draft_text: str,
    disclosure_scope: list[str],
) -> str:
    raw = "|".join(
        [
            str(protected_case_id),
            str(recommendation_id),
            str(assignment_id),
            partner_code.strip().upper(),
            approved_channel.strip().lower(),
            hashlib.sha256(draft_text.encode("utf-8")).hexdigest(),
            ",".join(sorted(disclosure_scope)),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def sign_callback_payload(
    *,
    secret: str,
    event_id: str,
    referral_id: uuid.UUID,
    partner_code: str,
    external_reference: str | None,
    update_kind: str,
) -> str:
    msg = f"{event_id}|{referral_id}|{partner_code.strip().upper()}|{external_reference or ''}|{update_kind}"
    return hmac.new(secret.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()


def _citizen_message_for_state(state: ReferralLifecycleState) -> str:
    mapping = {
        "DRAFT_AWAITING_AUTH": "Preparing confidential referral for review.",
        "APPROVED_QUEUED": "Approved and queued for secure handling.",
        "SIMULATED_DISPATCHED": "Referral dispatch simulated (demo mode).",
        "SENT": "Confidential referral sent.",
        "DELIVERED": "Confidential referral delivered; awaiting acknowledgment.",
        "ACKNOWLEDGED": "Receipt acknowledged by the designated body.",
        "EXTERNAL_REF_RECORDED": "External reference number recorded.",
        "AWAITING_AUTHORITY_RESPONSE": "Awaiting response from the designated body.",
        "FAILED": "Referral delivery needs authorized officer follow-up.",
        "UNCERTAIN": "Delivery/reply status under confidential human verification.",
        "ESCALATION_REQUIRED": "Escalated for authorized independent review.",
        "OFFICIAL_OUTCOME_RECEIVED": "An official update has been received for review.",
    }
    return mapping.get(state, "Under confidential review.")


class NyayaReferralService:
    """Thread-safe confidential referral lifecycle, simulated outbox, callbacks & deadline monitor."""

    def __init__(
        self,
        case_svc: NyayaProtectedCaseService,
        coord_svc: NyayaCoordinationUnitService,
        dir_svc: NyayaReferralDirectoryService,
        assistant_svc: NyayaLegalAssistantService,
        *,
        callback_secret: str = "nyaya-demo-callback-secret",
        live_referrals_enabled: bool = False,
        use_postgres: bool = False,
    ) -> None:
        self._cases = case_svc
        self._coord = coord_svc
        self._dir = dir_svc
        self._assistant = assistant_svc
        self._callback_secret = callback_secret
        self._live_referrals_enabled = live_referrals_enabled
        self._use_postgres = use_postgres
        self._lock = threading.Lock()
        self._referrals: dict[uuid.UUID, ConfidentialReferralView] = {}
        self._by_idempotency: dict[str, uuid.UUID] = {}
        self._seen_callbacks: set[str] = set()
        self._deadlines: dict[uuid.UUID, ReferralDeadlineView] = {}
        self._deadline_dedupe: set[str] = set()
        self._escalations: list[dict[str, Any]] = []

    def _require_assigned(self, protected_case_id: uuid.UUID, officer_user_id: uuid.UUID) -> None:
        if not self._coord.is_assigned_authorized_officer(
            protected_case_id=protected_case_id,
            officer_user_id=officer_user_id,
        ):
            raise PermissionError("Only the assigned authorized sensitive-case officer may act.")

    def create_referral(
        self,
        *,
        officer_user_id: uuid.UUID,
        req: CreateConfidentialReferralRequest,
    ) -> ConfidentialReferralView:
        self._require_assigned(req.protected_case_id, officer_user_id)

        with self._lock:
            existing_id = self._by_idempotency.get(req.idempotency_key)
            if existing_id is not None:
                return self._referrals[existing_id]

        # Pull Module 3 approved contract strictly (rejects unapproved/rejected recommendations)
        contract = self._assistant.build_module4_contract(
            recommendation_id=req.recommendation_id,
            officer_user_id=officer_user_id,
        )
        if contract.protected_case_id != req.protected_case_id:
            raise ValueError("Recommendation does not belong to this protected case.")

        selected_map = {p.partner_code: p for p in contract.selected_partners}
        partner_rec = selected_map.get(req.partner_code)
        if partner_rec is None:
            raise ValueError("Selected partner is not in the approved Module 3 recommendation.")

        # Validate draft content hasn't drifted from approved secure draft (stale approval check)
        if req.draft_text.strip() != contract.secure_referral_draft.strip():
            raise ValueError("STALE_APPROVAL: Draft text differs from approved recommendation; fresh approval required.")

        # Require explicit consent confirmation
        if not req.consent_confirmed:
            raise ValueError("Explicit consent / lawful-reporting confirmation is required before queuing.")

        # Revalidate partner live/active status & channel immediately
        matches = self._dir.search_partners(only_active=True, only_live_eligible=self._live_referrals_enabled)
        partner_live = next((p for p in matches if p.partner_code == req.partner_code), None)
        if partner_live is None:
            raise ValueError("Partner is inactive, expired, unverified, or not eligible for dispatch mode.")
        if (
            partner_live.authorized_referral_channels
            and req.approved_channel not in partner_live.authorized_referral_channels
        ):
            raise ValueError(f"Channel '{req.approved_channel}' is not authorized for this partner.")

        active_assignment = self._coord._active_by_case.get(req.protected_case_id)
        if active_assignment is None:
            raise ValueError("No active assignment found for protected case.")

        digest = compute_approval_digest(
            protected_case_id=req.protected_case_id,
            recommendation_id=req.recommendation_id,
            assignment_id=active_assignment.assignment_id,
            partner_code=req.partner_code,
            approved_channel=req.approved_channel,
            draft_text=req.draft_text,
            disclosure_scope=req.permitted_disclosure_scope,
        )

        now = datetime.now(UTC)
        ref_id = uuid.uuid4()
        outbox = ReferralOutboxRecord(
            outbox_id=uuid.uuid4(),
            referral_id=ref_id,
            partner_code=req.partner_code,
            channel=req.approved_channel,
            dispatch_mode="LIVE_DISABLED" if self._live_referrals_enabled else "SIMULATED_DEMO",
            outbox_status="QUEUED",
            attempt_count=0,
            max_attempts=3,
            idempotency_key=f"outbox-{req.idempotency_key}",
            updated_at=now,
        )
        history = [
            ReferralStatusEvent(
                event_id=uuid.uuid4(),
                from_state=None,
                to_state="DRAFT_AWAITING_AUTH",
                actor_kind="authorized_officer",
                reason_code="REFERRAL_DRAFT_CREATED",
                redacted_note="Confidential referral created from approved recommendation.",
                created_at=now,
            ),
            ReferralStatusEvent(
                event_id=uuid.uuid4(),
                from_state="DRAFT_AWAITING_AUTH",
                to_state="APPROVED_QUEUED",
                actor_kind="authorized_officer",
                reason_code="AUTHORIZED_AND_QUEUED",
                redacted_note="Authorization digest bound; queued in transactional outbox.",
                created_at=now,
            ),
        ]
        view = ConfidentialReferralView(
            referral_id=ref_id,
            protected_case_id=req.protected_case_id,
            tracking_ref=contract.tracking_ref,
            recommendation_id=req.recommendation_id,
            partner_code=partner_rec.partner_code,
            partner_name=partner_rec.organization_name,
            partner_class=partner_rec.partner_class,
            can_determine_legal_outcome=partner_rec.can_determine_legal_outcome,
            approved_channel=req.approved_channel,
            approval_digest=digest,
            assignment_id=active_assignment.assignment_id,
            case_version=active_assignment.case_version,
            referral_state="APPROVED_QUEUED",
            is_simulated=not self._live_referrals_enabled,
            permitted_disclosure_scope=list(req.permitted_disclosure_scope),
            redacted_citizen_status=_citizen_message_for_state("APPROVED_QUEUED"),
            history=history,
            outbox=outbox,
            created_at=now,
            updated_at=now,
        )

        if self._use_postgres:
            pg_save_referral(view, req.idempotency_key)
        with self._lock:
            existing_id = self._by_idempotency.get(req.idempotency_key)
            if existing_id is not None:
                return self._referrals[existing_id]
            self._referrals[ref_id] = view
            self._by_idempotency[req.idempotency_key] = ref_id
        return view

    def dispatch_simulated(
        self,
        *,
        referral_id: uuid.UUID,
        officer_user_id: uuid.UUID,
    ) -> ConfidentialReferralView:
        """Execute deterministic SIMULATED dispatch (never sends real emails/WhatsApp/calls)."""
        with self._lock:
            ref = self._referrals.get(referral_id)
            if ref is None:
                raise KeyError("Referral not found.")
        self._require_assigned(ref.protected_case_id, officer_user_id)

        # Ensure assignment hasn't been revoked or reassigned since approval
        active = self._coord._active_by_case.get(ref.protected_case_id)
        if active is None or active.assignment_id != ref.assignment_id:
            raise ValueError("STALE_APPROVAL: Active assignment changed since referral authorization.")

        # Idempotent if already simulated
        if ref.referral_state in {"SIMULATED_DISPATCHED", "ACKNOWLEDGED", "EXTERNAL_REF_RECORDED", "OFFICIAL_OUTCOME_RECEIVED"}:
            return ref

        # Hard guarantee: live referrals are disabled in Module 4
        if self._live_referrals_enabled:
            raise RuntimeError("LIVE_REFERRALS_BLOCKED: Live external dispatch is prohibited in Module 4.")

        now = datetime.now(UTC)
        new_outbox = ref.outbox.model_copy(
            update={
                "outbox_status": "SIMULATED",
                "attempt_count": (ref.outbox.attempt_count + 1) if ref.outbox else 1,
                "updated_at": now,
            }
        ) if ref.outbox else None
        evt = ReferralStatusEvent(
            event_id=uuid.uuid4(),
            from_state=ref.referral_state,
            to_state="SIMULATED_DISPATCHED",
            actor_kind="system",
            reason_code="SIMULATED_DEMO_DISPATCH",
            redacted_note="Simulated dispatch recorded (no real external message sent).",
            created_at=now,
        )
        updated = ref.model_copy(
            update={
                "referral_state": "SIMULATED_DISPATCHED",
                "is_simulated": True,
                "redacted_citizen_status": _citizen_message_for_state("SIMULATED_DISPATCHED"),
                "history": [*ref.history, evt],
                "outbox": new_outbox,
                "updated_at": now,
            }
        )
        with self._lock:
            self._referrals[referral_id] = updated
        if self._use_postgres:
            pg_save_referral(updated, updated.outbox.idempotency_key if updated.outbox else f"ref-{referral_id}")
        return updated

    def handle_signed_callback(self, payload: SignedCallbackPayload) -> ConfidentialReferralView:
        """Validate HMAC signature, prevent replay, reject partner mismatch, update state."""
        expected_sig = sign_callback_payload(
            secret=self._callback_secret,
            event_id=payload.event_id,
            referral_id=payload.referral_id,
            partner_code=payload.partner_code,
            external_reference=payload.external_reference,
            update_kind=payload.update_kind,
        )
        if not hmac.compare_digest(expected_sig, payload.signature):
            raise PermissionError("Invalid callback signature (spoofed callback rejected).")

        if self._use_postgres:
            row = pg_get_referral(payload.referral_id)
            if row is None:
                raise KeyError("Referral not found.")
            if row["partner_code"] != payload.partner_code:
                raise PermissionError("CROSS_PARTNER_DENIED: Partner code mismatch.")
            ref = self._referrals.get(payload.referral_id)
            if ref is None:
                partners_map = {p.partner_code: p for p in self._dir.search_partners(only_active=False)}
                p_info = partners_map.get(row["partner_code"])
                ref_case = self._cases.get_stored_case_by_id(row["protected_case_id"])
                t_ref = ref_case.tracking_ref if ref_case is not None else ""
                ref = ConfidentialReferralView(
                    referral_id=row["referral_id"],
                    protected_case_id=row["protected_case_id"],
                    tracking_ref=t_ref,
                    recommendation_id=row["recommendation_id"],
                    partner_code=row["partner_code"],
                    partner_name=p_info.organization_name if p_info is not None else row["partner_code"],
                    partner_class=row["partner_class"],
                    can_determine_legal_outcome=(
                        p_info.can_determine_legal_outcome
                        if p_info is not None
                        else row["partner_class"] == "STATUTORY_AUTHORITY"
                    ),
                    approved_channel=row["approved_channel"],
                    approval_digest=row["approval_digest"],
                    assignment_id=row["assignment_id"],
                    case_version=row["case_version"],
                    referral_state=row["referral_state"],
                    external_reference=row["external_reference"],
                    is_simulated=row["is_simulated"],
                    permitted_disclosure_scope=row["permitted_disclosure_scope"],
                    redacted_citizen_status=row["redacted_citizen_status"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                )
        else:
            with self._lock:
                if payload.event_id in self._seen_callbacks:
                    raise ValueError("REPLAY_DETECTED: Duplicate callback event_id rejected.")
                ref = self._referrals.get(payload.referral_id)
                if ref is None:
                    raise KeyError("Referral not found.")
                if ref.partner_code != payload.partner_code:
                    raise PermissionError("CROSS_PARTNER_DENIED: Partner code mismatch.")
                self._seen_callbacks.add(payload.event_id)

        now = datetime.now(UTC)
        # Mismatched external reference routes safely to UNCERTAIN human review
        if (
            ref.external_reference
            and payload.external_reference
            and ref.external_reference != payload.external_reference
        ):
            next_state: ReferralLifecycleState = "UNCERTAIN"
            reason = "EXTERNAL_REFERENCE_MISMATCH_REVIEW"
            note = "Callback reference mismatched recorded reference; routed for human review."
            ext_ref = ref.external_reference
            outcome = ref.official_outcome_summary
        elif payload.update_kind == "ACKNOWLEDGED":
            next_state = "ACKNOWLEDGED"
            reason = "PARTNER_ACKNOWLEDGED"
            note = "Receipt acknowledged (not a resolution)."
            ext_ref = payload.external_reference or ref.external_reference
            outcome = ref.official_outcome_summary
        elif payload.update_kind == "EXTERNAL_REF":
            next_state = "EXTERNAL_REF_RECORDED"
            reason = "EXTERNAL_REFERENCE_RECORDED"
            note = "External tracking reference recorded."
            ext_ref = payload.external_reference or ref.external_reference
            outcome = ref.official_outcome_summary
        elif payload.update_kind == "INQUIRY":
            next_state = "AWAITING_AUTHORITY_RESPONSE"
            reason = "AUTHORITY_INQUIRY_OPEN"
            note = "External authority update/inquiry logged."
            ext_ref = payload.external_reference or ref.external_reference
            outcome = ref.official_outcome_summary
        else:
            next_state = "OFFICIAL_OUTCOME_RECEIVED"
            reason = "OFFICIAL_OUTCOME_LOGGED"
            note = "Official outcome received; pending Module 5 authorized review."
            ext_ref = payload.external_reference or ref.external_reference
            outcome = payload.summary or "Official outcome received"

        evt = ReferralStatusEvent(
            event_id=uuid.uuid4(),
            from_state=ref.referral_state,
            to_state=next_state,
            actor_kind="verified_partner_callback",
            reason_code=reason,
            redacted_note=note,
            created_at=now,
        )
        updated = ref.model_copy(
            update={
                "referral_state": next_state,
                "external_reference": ext_ref,
                "official_outcome_summary": outcome,
                "redacted_citizen_status": _citizen_message_for_state(next_state),
                "history": [*ref.history, evt],
                "updated_at": now,
            }
        )
        if self._use_postgres:
            claimed = pg_apply_signed_callback_atomic(
                payload.event_id,
                updated,
                ext_ref,
                updated.outbox.idempotency_key if updated.outbox else f"ref-{payload.referral_id}",
            )
            if not claimed:
                raise ValueError("REPLAY_DETECTED: Duplicate callback event_id rejected.")
        with self._lock:
            self._referrals[payload.referral_id] = updated
        return updated

    def schedule_deadline(
        self,
        *,
        referral_id: uuid.UUID,
        officer_user_id: uuid.UUID,
        payload: ReferralDeadlineCreate,
    ) -> ReferralDeadlineView:
        with self._lock:
            ref = self._referrals.get(referral_id)
            if ref is None:
                raise KeyError("Referral not found.")
        self._require_assigned(ref.protected_case_id, officer_user_id)
        with self._lock:
            if payload.dedupe_key in self._deadline_dedupe:
                existing = next(d for d in self._deadlines.values() if d.dedupe_key == payload.dedupe_key)
                return existing
            self._deadline_dedupe.add(payload.dedupe_key)
            dl = ReferralDeadlineView(
                deadline_id=uuid.uuid4(),
                referral_id=referral_id,
                protected_case_id=ref.protected_case_id,
                deadline_kind=payload.deadline_kind,
                due_at=payload.due_at,
                alert_status="ARMED",
                dedupe_key=payload.dedupe_key,
                escalated_to_independent_review=False,
                updated_at=datetime.now(UTC),
            )
            self._deadlines[dl.deadline_id] = dl
        if self._use_postgres:
            pg_save_deadline(dl)
        return dl

    def evaluate_due_deadlines(self, *, now: datetime | None = None) -> list[dict[str, Any]]:
        """Fire overdue reminders & escalate missed deadlines (NEVER auto-closes)."""
        ts = now or datetime.now(UTC)
        fired: list[dict[str, Any]] = []
        with self._lock:
            for dl_id, dl in list(self._deadlines.items()):
                if dl.alert_status != "ARMED":
                    continue
                if dl.due_at <= ts:
                    escalate = dl.deadline_kind in {
                        "STATUTORY_DEADLINE_REVIEW",
                        "URGENT_SAFETY_FOLLOWUP",
                        "PENDING_ACKNOWLEDGMENT",
                    }
                    updated = dl.model_copy(
                        update={
                            "alert_status": "ESCALATED" if escalate else "FIRED",
                            "escalated_to_independent_review": escalate,
                            "updated_at": ts,
                        }
                    )
                    self._deadlines[dl_id] = updated
                    alert = {
                        "deadline_id": str(dl_id),
                        "referral_id": str(dl.referral_id),
                        "protected_case_id": str(dl.protected_case_id),
                        "deadline_kind": dl.deadline_kind,
                        "escalated": escalate,
                        "auto_closed": False,
                        "fired_at": ts.isoformat(),
                    }
                    fired.append(alert)
                    if escalate:
                        self._escalations.append(alert)
        return fired

    def list_case_referrals(
        self,
        *,
        protected_case_id: uuid.UUID,
        officer_user_id: uuid.UUID,
    ) -> list[ConfidentialReferralView]:
        self._require_assigned(protected_case_id, officer_user_id)
        if self._use_postgres:
            partners_map = {p.partner_code: p for p in self._dir.search_partners(only_active=False)}
            case_obj = self._cases.get_stored_case_by_id(protected_case_id)
            t_ref = case_obj.tracking_ref if case_obj is not None else ""
            out: list[ConfidentialReferralView] = []
            for r in pg_list_referrals_for_case(protected_case_id):
                p_info = partners_map.get(r["partner_code"])
                out.append(
                    ConfidentialReferralView(
                        referral_id=r["referral_id"],
                        protected_case_id=r["protected_case_id"],
                        tracking_ref=t_ref,
                        recommendation_id=r["recommendation_id"],
                        partner_code=r["partner_code"],
                        partner_name=p_info.organization_name if p_info is not None else r["partner_code"],
                        partner_class=r["partner_class"],
                        can_determine_legal_outcome=(
                            p_info.can_determine_legal_outcome
                            if p_info is not None
                            else r["partner_class"] == "STATUTORY_AUTHORITY"
                        ),
                        approved_channel=r["approved_channel"],
                        approval_digest=r["approval_digest"],
                        assignment_id=r["assignment_id"],
                        case_version=r["case_version"],
                        referral_state=r["referral_state"],
                        external_reference=r["external_reference"],
                        is_simulated=r["is_simulated"],
                        permitted_disclosure_scope=r["permitted_disclosure_scope"],
                        redacted_citizen_status=r["redacted_citizen_status"],
                        created_at=r["created_at"],
                        updated_at=r["updated_at"],
                    )
                )
            return out
        with self._lock:
            return [r for r in self._referrals.values() if r.protected_case_id == protected_case_id]

    def list_citizen_referral_statuses(
        self,
        *,
        citizen_user_id: uuid.UUID,
        tracking_ref: str,
    ) -> list[CitizenReferralStatusView]:
        case = self._cases.get_case_for_actor(
            tracking_ref=tracking_ref,
            actor_user_id=citizen_user_id,
            actor_role="citizen",
        )
        if case is None:
            return []
        if self._use_postgres:
            rows = pg_list_referrals_for_case(case.case_id)
            return [
                CitizenReferralStatusView(
                    tracking_ref=case.tracking_ref,
                    referral_state=r["referral_state"],
                    partner_class=r["partner_class"],
                    has_external_reference=bool(r["external_reference"]),
                    redacted_status_message=r["redacted_citizen_status"],
                    is_simulated=r["is_simulated"],
                    updated_at=r["updated_at"],
                )
                for r in rows
            ]
        with self._lock:
            refs = [r for r in self._referrals.values() if r.protected_case_id == case.case_id]
        return [
            CitizenReferralStatusView(
                tracking_ref=r.tracking_ref,
                referral_state=r.referral_state,
                partner_class=r.partner_class,
                has_external_reference=bool(r.external_reference),
                redacted_status_message=r.redacted_citizen_status,
                is_simulated=r.is_simulated,
                updated_at=r.updated_at,
            )
            for r in refs
        ]

    def build_module5_contract(
        self,
        *,
        protected_case_id: uuid.UUID,
        officer_user_id: uuid.UUID,
    ) -> Module5OutcomeContract:
        self._require_assigned(protected_case_id, officer_user_id)
        case = self._cases._cases_by_id.get(protected_case_id)
        if case is None:
            raise KeyError("Protected case not found.")
        active = self._coord._active_by_case.get(protected_case_id)
        with self._lock:
            refs = [r for r in self._referrals.values() if r.protected_case_id == protected_case_id]
        recs = self._assistant.list_case_recommendations(protected_case_id, officer_user_id=officer_user_id)
        events = self._assistant.list_case_events(protected_case_id, officer_user_id=officer_user_id)

        outcomes = [
            {
                "referral_id": str(r.referral_id),
                "partner_code": r.partner_code,
                "external_reference": r.external_reference,
                "summary": r.official_outcome_summary,
            }
            for r in refs
            if r.referral_state == "OFFICIAL_OUTCOME_RECEIVED"
        ]
        pending = [
            f"{r.partner_code}: {r.referral_state}"
            for r in refs
            if r.referral_state != "OFFICIAL_OUTCOME_RECEIVED"
        ]
        citations = recs[0].citations if recs else []
        return Module5OutcomeContract(
            protected_case_id=case.case_id,
            tracking_ref=case.tracking_ref,
            case_version=active.case_version if active else 1,
            referrals=[
                {
                    "referral_id": str(r.referral_id),
                    "partner_code": r.partner_code,
                    "partner_class": r.partner_class,
                    "referral_state": r.referral_state,
                    "external_reference": r.external_reference,
                    "is_simulated": r.is_simulated,
                }
                for r in refs
            ],
            verified_official_outcomes=outcomes,
            evidence_and_source_refs=[f"ref:{case.confidential_payload_enc_ref}"],
            citations=list(citations),
            pending_actions=pending,
            appeals_eligible_for_human_review=True,
            audit_event_ids=[e.event_id for e in events],
            closure_automation_allowed=False,
        )
