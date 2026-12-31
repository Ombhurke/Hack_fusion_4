"""Outcome Management, Citizen Acknowledgement, Appeals & Protected Lifecycle Engine (Module 5).

Strict guarantees:
- Distinguishes AUTHORITY_REPORTED outcomes from HUMAN_VERIFIED_OFFICIAL outcomes.
- Rejects outcomes referencing unlinked referrals or mismatched partner/external references.
- Supports versioned corrections / superseding outcomes (never overwrites audit history).
- Citizen acknowledgement != agreement; silence/support response/AI NEVER auto-closes.
- Deterministic state-transition validation on backend.
- Separates external proceeding disposition from LokSuno administrative closure.
- LokSuno never determines guilt, judicial liability, or legal verdicts.
"""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime

from app.features.nyaya.assignment import NyayaCoordinationUnitService
from app.features.nyaya.legal_kb import retrieve_legal_sources
from app.features.nyaya.module5_schemas import (
    AdminCaseLifecycleState,
    AdminClosureRequest,
    AdminClosureView,
    AppealAssistanceView,
    CitizenOutcomeRedactedView,
    CitizenResponseRequest,
    CitizenResponseView,
    OfficialOutcomeView,
    RecordOutcomeRequest,
    VerifyOutcomeRequest,
)
from app.features.nyaya.pg_store import (
    pg_get_admin_closure as _pg_get_admin_closure,
    pg_list_outcomes_for_case as _pg_list_outcomes_for_case,
    pg_save_admin_closure,
    pg_save_appeal,
    pg_save_citizen_response,
    pg_save_outcome,
)
from app.features.nyaya.referrals import NyayaReferralService
from app.features.nyaya.service import NyayaProtectedCaseService

# Allowed deterministic administrative state transitions
_ALLOWED_TRANSITIONS: dict[AdminCaseLifecycleState, frozenset[AdminCaseLifecycleState]] = {
    "REGISTERED_AND_ASSIGNED": frozenset({"REFERRED_AWAITING_RESPONSE", "OUTCOME_RECEIVED_UNVERIFIED"}),
    "REFERRED_AWAITING_RESPONSE": frozenset({"OUTCOME_RECEIVED_UNVERIFIED", "REOPENED_ACTION_REQUIRED"}),
    "OUTCOME_RECEIVED_UNVERIFIED": frozenset(
        {"OUTCOME_VERIFIED_CITIZEN_NOTIFIED", "REOPENED_ACTION_REQUIRED", "OUTCOME_RECEIVED_UNVERIFIED"}
    ),
    "OUTCOME_VERIFIED_CITIZEN_NOTIFIED": frozenset(
        {
            "ACKNOWLEDGEMENT_RECEIVED",
            "REVIEW_OR_APPEAL_REQUESTED",
            "REOPENED_ACTION_REQUIRED",
            "ADMIN_CLOSURE_AUTHORIZED",
            "OUTCOME_RECEIVED_UNVERIFIED",
        }
    ),
    "ACKNOWLEDGEMENT_RECEIVED": frozenset(
        {
            "REVIEW_OR_APPEAL_REQUESTED",
            "REOPENED_ACTION_REQUIRED",
            "ADMIN_CLOSURE_AUTHORIZED",
            "OUTCOME_RECEIVED_UNVERIFIED",
        }
    ),
    "REVIEW_OR_APPEAL_REQUESTED": frozenset(
        {"REOPENED_ACTION_REQUIRED", "OUTCOME_RECEIVED_UNVERIFIED", "ADMIN_CLOSURE_AUTHORIZED"}
    ),
    "REOPENED_ACTION_REQUIRED": frozenset(
        {"REFERRED_AWAITING_RESPONSE", "OUTCOME_RECEIVED_UNVERIFIED", "REVIEW_OR_APPEAL_REQUESTED"}
    ),
    "ADMIN_CLOSURE_AUTHORIZED": frozenset({"REOPENED_ACTION_REQUIRED"}),
}


class NyayaOutcomeAndAppealService:
    """Thread-safe official outcome verification, citizen acknowledgement & appeal service."""

    def __init__(
        self,
        case_svc: NyayaProtectedCaseService,
        coord_svc: NyayaCoordinationUnitService,
        referral_svc: NyayaReferralService,
        *,
        use_postgres: bool = False,
    ) -> None:
        self._cases = case_svc
        self._coord = coord_svc
        self._referrals = referral_svc
        self._use_postgres = use_postgres
        self._lock = threading.Lock()
        self._outcomes: dict[uuid.UUID, OfficialOutcomeView] = {}
        self._outcomes_by_case: dict[uuid.UUID, list[uuid.UUID]] = {}
        self._case_states: dict[uuid.UUID, AdminCaseLifecycleState] = {}
        self._responses: list[CitizenResponseView] = []
        self._appeals: list[AppealAssistanceView] = []
        self._closures: dict[uuid.UUID, AdminClosureView] = {}

    def _require_assigned_officer(self, case_id: uuid.UUID, officer_id: uuid.UUID) -> None:
        if not self._coord.is_assigned_authorized_officer(
            protected_case_id=case_id,
            officer_user_id=officer_id,
        ):
            raise PermissionError("Only the assigned authorized sensitive-case officer may act.")

    def _transition(self, case_id: uuid.UUID, target: AdminCaseLifecycleState) -> AdminCaseLifecycleState:
        current = self._case_states.get(case_id, "REFERRED_AWAITING_RESPONSE")
        allowed = _ALLOWED_TRANSITIONS.get(current, frozenset())
        if target not in allowed:
            raise ValueError(f"INVALID_TRANSITION: Cannot move case from {current} to {target}.")
        self._case_states[case_id] = target
        return target

    def get_case_admin_state(self, case_id: uuid.UUID) -> AdminCaseLifecycleState:
        with self._lock:
            return self._case_states.get(case_id, "REGISTERED_AND_ASSIGNED")

    def attempt_silence_auto_close(self, case_id: uuid.UUID, *, days_silent: int) -> bool:
        """Module 5 hard invariant: silence NEVER closes a protected Nyaya case."""
        _ = (case_id, days_silent)
        return False

    def record_outcome(
        self,
        *,
        officer_user_id: uuid.UUID,
        req: RecordOutcomeRequest,
    ) -> OfficialOutcomeView:
        self._require_assigned_officer(req.protected_case_id, officer_user_id)

        # Validate referral belongs to case and partner matches
        ref = self._referrals._referrals.get(req.referral_id)
        if ref is None or ref.protected_case_id != req.protected_case_id:
            raise ValueError("Referral not found for this protected case.")
        if ref.partner_code != req.partner_code:
            raise ValueError("CONFLICTING_PARTNER: Outcome partner does not match referral partner.")
        if (
            ref.external_reference
            and req.external_reference
            and ref.external_reference != req.external_reference
        ):
            raise ValueError("CONFLICTING_REFERENCE: External reference does not match referral.")
        # Support partners can assist but cannot issue authoritative legal outcomes
        if ref.partner_class == "SUPPORT_PARTNER":
            raise ValueError("SUPPORT_PARTNER_CANNOT_ISSUE_AUTHORITATIVE_OUTCOME")

        now = datetime.now(UTC)
        new_id = uuid.uuid4()
        version = 1

        with self._lock:
            if req.supersedes_outcome_id is not None:
                prev = self._outcomes.get(req.supersedes_outcome_id)
                if prev is None or prev.protected_case_id != req.protected_case_id:
                    raise ValueError("Outcome to supersede not found on this case.")
                version = prev.version + 1
                self._outcomes[prev.outcome_id] = prev.model_copy(
                    update={"outcome_status": "SUPERSEDED", "superseded_by_outcome_id": new_id}
                )

            outcome = OfficialOutcomeView(
                outcome_id=new_id,
                protected_case_id=req.protected_case_id,
                referral_id=req.referral_id,
                partner_code=req.partner_code,
                external_reference=req.external_reference or ref.external_reference,
                issuing_authority=req.issuing_authority,
                outcome_status="AUTHORITY_REPORTED",
                outcome_summary=req.outcome_summary,
                restricted_evidence_ref=req.restricted_evidence_ref,
                version=version,
                determines_guilt=False,
                created_at=now,
            )
            self._outcomes[new_id] = outcome
            self._outcomes_by_case.setdefault(req.protected_case_id, []).append(new_id)
            self._transition(req.protected_case_id, "OUTCOME_RECEIVED_UNVERIFIED")
        if self._use_postgres:
            if req.supersedes_outcome_id is not None:
                pg_save_outcome(self._outcomes[req.supersedes_outcome_id])
            pg_save_outcome(outcome)
        return outcome

    def verify_outcome(
        self,
        *,
        outcome_id: uuid.UUID,
        officer_user_id: uuid.UUID,
        req: VerifyOutcomeRequest,
    ) -> OfficialOutcomeView:
        with self._lock:
            outcome = self._outcomes.get(outcome_id)
            if outcome is None:
                raise KeyError("Outcome not found.")
        self._require_assigned_officer(outcome.protected_case_id, officer_user_id)

        now = datetime.now(UTC)
        with self._lock:
            if outcome.outcome_status == "SUPERSEDED":
                raise ValueError("Cannot verify a superseded outcome version.")
            if req.verified:
                updated = outcome.model_copy(
                    update={
                        "outcome_status": "HUMAN_VERIFIED_OFFICIAL",
                        "verified_by_officer_id": officer_user_id,
                        "verified_at": now,
                    }
                )
                self._outcomes[outcome_id] = updated
                self._transition(outcome.protected_case_id, "OUTCOME_VERIFIED_CITIZEN_NOTIFIED")
            else:
                updated = outcome.model_copy(
                    update={
                        "outcome_status": "REJECTED_UNAUTHENTIC",
                        "verified_by_officer_id": officer_user_id,
                        "verified_at": now,
                    }
                )
                self._outcomes[outcome_id] = updated
                self._transition(outcome.protected_case_id, "REOPENED_ACTION_REQUIRED")
        if self._use_postgres:
            pg_save_outcome(updated)
        return updated

    def get_admin_closure(self, case_id: uuid.UUID) -> AdminClosureView | None:
        if self._use_postgres:
            r = _pg_get_admin_closure(case_id)
            return AdminClosureView(**r) if r is not None else None
        with self._lock:
            return self._closures.get(case_id)

    def list_citizen_outcomes(
        self,
        *,
        citizen_user_id: uuid.UUID,
        tracking_ref: str,
    ) -> list[CitizenOutcomeRedactedView]:
        case = self._cases.get_case_for_actor(
            tracking_ref=tracking_ref,
            actor_user_id=citizen_user_id,
            actor_role="citizen",
        )
        if case is None:
            return []
        if self._use_postgres:
            rows = _pg_list_outcomes_for_case(case.case_id)
            state = self._case_states.get(case.case_id, "OUTCOME_VERIFIED_CITIZEN_NOTIFIED")
            return [
                CitizenOutcomeRedactedView(
                    outcome_id=r["outcome_id"],
                    tracking_ref=case.tracking_ref,
                    partner_code=r["partner_code"],
                    outcome_status=r["outcome_status"],
                    redacted_outcome_summary=r["outcome_summary"],
                    external_reference_present=bool(r["external_reference"]),
                    admin_case_state=state,
                    acknowledgement_is_not_agreement=True,
                    verified_at=r["verified_at"],
                )
                for r in rows
                if r["outcome_status"] == "HUMAN_VERIFIED_OFFICIAL"
            ]
        with self._lock:
            ids = self._outcomes_by_case.get(case.case_id, [])
            state = self._case_states.get(case.case_id, "REFERRED_AWAITING_RESPONSE")
            out: list[CitizenOutcomeRedactedView] = []
            for oid in ids:
                o = self._outcomes[oid]
                # Only expose verified official outcomes (not rejected/unauthenticated drafts)
                if o.outcome_status != "HUMAN_VERIFIED_OFFICIAL":
                    continue
                out.append(
                    CitizenOutcomeRedactedView(
                        outcome_id=o.outcome_id,
                        tracking_ref=case.tracking_ref,
                        partner_code=o.partner_code,
                        outcome_status=o.outcome_status,
                        redacted_outcome_summary=o.outcome_summary,
                        external_reference_present=bool(o.external_reference),
                        admin_case_state=state,
                        acknowledgement_is_not_agreement=True,
                        verified_at=o.verified_at,
                    )
                )
            return out

    def submit_citizen_response(
        self,
        *,
        citizen_user_id: uuid.UUID,
        tracking_ref: str,
        req: CitizenResponseRequest,
    ) -> tuple[CitizenResponseView, AppealAssistanceView | None]:
        case = self._cases.get_case_for_actor(
            tracking_ref=tracking_ref,
            actor_user_id=citizen_user_id,
            actor_role="citizen",
        )
        if case is None:
            raise KeyError("Protected case not found.")
        with self._lock:
            outcome = self._outcomes.get(req.outcome_id)
            if outcome is None or outcome.protected_case_id != case.case_id:
                raise ValueError("Outcome does not belong to this case.")
            if outcome.outcome_status != "HUMAN_VERIFIED_OFFICIAL":
                raise ValueError("Citizen response requires a verified official outcome.")

            now = datetime.now(UTC)
            resp = CitizenResponseView(
                response_id=uuid.uuid4(),
                protected_case_id=case.case_id,
                outcome_id=outcome.outcome_id,
                response_kind=req.response_kind,
                message=req.message,
                acknowledgement_is_not_agreement=True,
                triggers_auto_close=False,
                created_at=now,
            )
            self._responses.append(resp)

            appeal: AppealAssistanceView | None = None
            if req.response_kind == "ACKNOWLEDGED_RECEIPT":
                self._transition(case.case_id, "ACKNOWLEDGEMENT_RECEIVED")
            elif req.response_kind in {"REQUEST_APPEAL_ASSISTANCE", "EXPRESS_DISSATISFACTION"}:
                self._transition(case.case_id, "REVIEW_OR_APPEAL_REQUESTED")
                sources, _ = retrieve_legal_sources(list(case.concern_labels), include_superseded=False)
                appeal = AppealAssistanceView(
                    appeal_id=uuid.uuid4(),
                    protected_case_id=case.case_id,
                    outcome_id=outcome.outcome_id,
                    appeal_reason=req.message or req.response_kind,
                    guidance_summary=(
                        "Potential review/appeal options depend on the issuing authority's rules. "
                        "A qualified human legal reviewer must verify deadlines and eligibility."
                    ),
                    citations=sources,
                    human_legal_verification_required=True,
                    status="OPEN_FOR_HUMAN_REVIEW",
                    created_at=now,
                )
                self._appeals.append(appeal)
            else:
                self._transition(case.case_id, "REOPENED_ACTION_REQUIRED")

        if self._use_postgres:
            pg_save_citizen_response(resp, citizen_user_id)
            if appeal is not None:
                pg_save_appeal(appeal, citizen_user_id)
        return resp, appeal

    def authorize_admin_closure(
        self,
        *,
        protected_case_id: uuid.UUID,
        officer_user_id: uuid.UUID,
        req: AdminClosureRequest,
    ) -> AdminClosureView:
        self._require_assigned_officer(protected_case_id, officer_user_id)
        with self._lock:
            ids = self._outcomes_by_case.get(protected_case_id, [])
            verified_ids = [
                oid for oid in ids if self._outcomes[oid].outcome_status == "HUMAN_VERIFIED_OFFICIAL"
            ]
            if not verified_ids:
                raise ValueError(
                    "CLOSURE_BLOCKED: At least one HUMAN_VERIFIED_OFFICIAL outcome is required."
                )
            unverified_pending = [
                oid for oid in ids if self._outcomes[oid].outcome_status == "AUTHORITY_REPORTED"
            ]
            if unverified_pending:
                raise ValueError(
                    "CLOSURE_BLOCKED: Pending unverified outcome(s) must be reviewed first."
                )
            self._transition(protected_case_id, "ADMIN_CLOSURE_AUTHORIZED")
            closure = AdminClosureView(
                closure_id=uuid.uuid4(),
                protected_case_id=protected_case_id,
                authorized_by_officer_id=officer_user_id,
                closure_basis=req.closure_basis,
                documented_outcome_ids=verified_ids,
                external_proceeding_note=req.external_proceeding_note,
                admin_case_state="ADMIN_CLOSURE_AUTHORIZED",
                auto_closed=False,
                created_at=datetime.now(UTC),
            )
            self._closures[protected_case_id] = closure
        if self._use_postgres:
            pg_save_admin_closure(closure)
        return closure
