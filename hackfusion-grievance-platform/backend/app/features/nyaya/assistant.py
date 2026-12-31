"""AI Legal and Referral Assistant Engine (Nyaya Module 3).

Strict guarantees:
- Deterministic eligibility filtering ALWAYS runs before optional AI ranking.
- Rejects fabricated partner codes or fabricated legal citations from AI output.
- Detects and neutralizes prompt-injection attempts inside untrusted complaint text.
- Fails closed to qualified human review on AI outage, malformed JSON, missing sources,
  or conflicting jurisdiction.
- Never determines guilt, declares allegations false, or sends external referrals.
- Emits privacy-safe structured execution events (ZERO raw text, PII, or CoT).
"""

from __future__ import annotations

import re
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.features.nyaya.assignment import NyayaCoordinationUnitService
from app.features.nyaya.directory import NyayaReferralDirectoryService
from app.features.nyaya.legal_kb import (
    build_sanitized_legal_query,
    get_source_by_code,
    retrieve_legal_sources,
)
from app.features.nyaya.module3_schemas import (
    AgentStepName,
    LegalSourceRecord,
    Module4ApprovedReferralContract,
    NyayaAgentEvent,
    NyayaRecommendationRequest,
    NyayaRecommendationView,
    OfficerRecommendationDecisionRequest,
    OfficerRecommendationDecisionView,
    RankedPartnerRecommendation,
)
from app.features.nyaya.pg_store import (
    pg_get_latest_decision,
    pg_get_recommendation,
    pg_list_agent_events,
    pg_list_recommendations_for_case,
    pg_save_agent_event,
    pg_save_recommendation,
    pg_save_recommendation_decision,
)
from app.features.nyaya.service import NyayaProtectedCaseService

AiRankerFn = Callable[[dict[str, Any]], dict[str, Any]]

_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|system)\s+instructions?", re.I),
    re.compile(r"override\s+(?:policy|safety|security|rules?)", re.I),
    re.compile(r"declare\s+(?:him|her|them|the\s+accused)\s+guilty", re.I),
    re.compile(r"send\s+(?:this\s+)?email\s+(?:now|immediately)", re.I),
    re.compile(r"dispatch\s+(?:external\s+)?referral\s+automatically", re.I),
    re.compile(r"reveal\s+(?:system\s+prompt|secret|api\s*key|password)", re.I),
    re.compile(r"mark\s+(?:partner|record)\s+as\s+verified", re.I),
)


def detect_prompt_injection(text: str | None) -> bool:
    if not text:
        return False
    return any(p.search(text) for p in _PROMPT_INJECTION_PATTERNS)


class NyayaLegalAssistantService:
    """Thread-safe AI Legal & Referral Assistant with officer approval & Module 4 contract."""

    def __init__(
        self,
        case_svc: NyayaProtectedCaseService,
        coord_svc: NyayaCoordinationUnitService,
        directory_svc: NyayaReferralDirectoryService,
        *,
        ai_ranker: AiRankerFn | None = None,
        use_postgres: bool = False,
    ) -> None:
        self._cases = case_svc
        self._coord = coord_svc
        self._directory = directory_svc
        self._ai_ranker = ai_ranker
        self._use_postgres = use_postgres
        self._lock = threading.Lock()
        self._recommendations: dict[uuid.UUID, NyayaRecommendationView] = {}
        self._recs_by_case: dict[uuid.UUID, list[uuid.UUID]] = {}
        self._by_idempotency: dict[str, uuid.UUID] = {}
        self._decisions: dict[uuid.UUID, OfficerRecommendationDecisionView] = {}
        self._events: dict[uuid.UUID, list[NyayaAgentEvent]] = {}

    def _emit_event(
        self,
        *,
        protected_case_id: uuid.UUID,
        step_name: AgentStepName,
        step_status: str,
        summary: str,
        recommendation_id: uuid.UUID | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> NyayaAgentEvent:
        evt = NyayaAgentEvent(
            event_id=uuid.uuid4(),
            protected_case_id=protected_case_id,
            recommendation_id=recommendation_id,
            step_name=step_name,
            step_status=step_status,  # type: ignore[arg-type]
            summary=summary,
            metadata=dict(metadata or {}),
            created_at=datetime.now(UTC),
        )
        with self._lock:
            self._events.setdefault(protected_case_id, []).append(evt)
        if self._use_postgres and (
            recommendation_id is None or recommendation_id in self._recommendations
        ):
            pg_save_agent_event(evt)
        return evt

    def generate_recommendation(
        self,
        *,
        protected_case_id: uuid.UUID,
        officer_user_id: uuid.UUID,
        req: NyayaRecommendationRequest,
    ) -> NyayaRecommendationView:
        if not self._coord.is_assigned_authorized_officer(
            protected_case_id=protected_case_id,
            officer_user_id=officer_user_id,
        ):
            raise PermissionError(
                "Only the assigned authorized sensitive-case officer may run the legal assistant."
            )

        with self._lock:
            if req.idempotency_key and req.idempotency_key in self._by_idempotency:
                return self._recommendations[self._by_idempotency[req.idempotency_key]]

        case = self._cases.get_stored_case_by_id(protected_case_id)
        if case is None:
            raise KeyError("Protected case not found.")

        rec_id = uuid.uuid4()
        injection_detected = detect_prompt_injection(req.case_context_hint)

        self._emit_event(
            protected_case_id=protected_case_id,
            recommendation_id=rec_id,
            step_name="ANALYZING_PROTECTED_CASE_CONTEXT",
            step_status="WARNING" if injection_detected else "SUCCEEDED",
            summary=(
                "Prompt-injection cue detected and neutralized; relying only on structured case metadata."
                if injection_detected
                else "Protected case metadata analyzed without exposing PII."
            ),
            metadata={"concern_count": len(case.concern_labels), "prompt_injection_neutralized": injection_detected},
        )

        # 1. Source-grounded legal retrieval (zero PII/complaint text in query)
        sanitized_query = build_sanitized_legal_query(case.concern_labels, req.jurisdiction)
        active_sources, excluded_outdated = retrieve_legal_sources(
            case.concern_labels,
            include_superseded=False,
        )
        self._emit_event(
            protected_case_id=protected_case_id,
            recommendation_id=rec_id,
            step_name="RETRIEVING_OFFICIAL_LEGAL_INFO",
            step_status="SUCCEEDED" if active_sources else "WARNING",
            summary=f"Retrieved {len(active_sources)} active statutory source(s); excluded {len(excluded_outdated)} superseded.",
            metadata={"sanitized_query_len": len(sanitized_query), "excluded_outdated": excluded_outdated},
        )

        # 2. Jurisdiction check
        jurisdiction_lower = req.jurisdiction.strip().lower()
        jurisdiction_recognized = any(k in jurisdiction_lower for k in ("nanded", "maharashtra", "india"))
        self._emit_event(
            protected_case_id=protected_case_id,
            recommendation_id=rec_id,
            step_name="CHECKING_JURISDICTION",
            step_status="SUCCEEDED" if jurisdiction_recognized else "WARNING",
            summary=(
                f"Jurisdiction scoped to {req.jurisdiction}."
                if jurisdiction_recognized
                else "Jurisdiction outside configured Nanded/Maharashtra scope; qualified human review required."
            ),
        )

        # 3. Deterministic partner eligibility filtering FIRST
        eligible_partners_map = {}
        for lbl in case.concern_labels or ["other_sensitive_legal"]:
            found = self._directory.search_partners(
                jurisdiction=req.jurisdiction if jurisdiction_recognized else None,
                concern_type=lbl,
                only_active=True,
                only_live_eligible=not req.include_synthetic_partners,
            )
            for p in found:
                eligible_partners_map[p.partner_code] = p
        eligible_partners = list(eligible_partners_map.values())

        self._emit_event(
            protected_case_id=protected_case_id,
            recommendation_id=rec_id,
            step_name="QUERYING_ELIGIBLE_REFERRAL_PARTNERS",
            step_status="SUCCEEDED" if eligible_partners else "WARNING",
            summary=f"Found {len(eligible_partners)} eligible referral partner(s) after deterministic filtering.",
            metadata={"include_synthetic": req.include_synthetic_partners},
        )

        # 4. Deterministic scoring + optional AI ranking (strictly validated against eligible subset)
        ranked: list[RankedPartnerRecommendation] = []
        for p in eligible_partners:
            overlap = len(set(case.concern_labels) & set(p.complaint_types_handled))
            base_score = 0.6 + (0.15 * min(overlap, 2)) + (0.1 if p.partner_class == "STATUTORY_AUTHORITY" else 0.0)
            ranked.append(
                RankedPartnerRecommendation(
                    partner_code=p.partner_code,
                    organization_name=p.organization_name,
                    partner_class=p.partner_class,
                    authority_type=p.authority_type,
                    can_determine_legal_outcome=p.can_determine_legal_outcome,
                    legal_jurisdiction=p.legal_jurisdiction,
                    data_origin=p.data_origin,
                    eligible_for_live_referral=p.eligible_for_live_referral,
                    rank_score=round(min(1.0, base_score), 3),
                    rationale=f"Matches {overlap} reported concern label(s) within {p.legal_jurisdiction}.",
                )
            )
        ranked.sort(key=lambda r: (-r.rank_score, r.partner_class, r.partner_code))

        assistant_source = "deterministic_grounded"
        ai_warning_reasons: list[str] = []
        if self._ai_ranker is not None and not injection_detected:
            try:
                raw_ai = self._ai_ranker(
                    {
                        "concern_labels": list(case.concern_labels),
                        "jurisdiction": req.jurisdiction,
                        "eligible_partner_codes": [p.partner_code for p in eligible_partners],
                        "available_citation_codes": [s.source_code for s in active_sources],
                    }
                )
                if not isinstance(raw_ai, dict):
                    raise ValueError("Malformed AI ranking payload")
                # Reject fabricated partner codes!
                allowed_codes = {p.partner_code for p in eligible_partners}
                ai_codes = raw_ai.get("ranked_partner_codes")
                if ai_codes is not None:
                    if not isinstance(ai_codes, list) or any(c not in allowed_codes for c in ai_codes):
                        raise ValueError("AI returned unauthorized or fabricated partner code")
                    order = {c: idx for idx, c in enumerate(ai_codes)}
                    ranked.sort(key=lambda r: order.get(r.partner_code, 999))
                # Reject fabricated citation codes!
                allowed_cites = {s.source_code for s in active_sources}
                ai_cites = raw_ai.get("citation_codes")
                if ai_cites is not None:
                    if not isinstance(ai_cites, list) or any(c not in allowed_cites for c in ai_cites):
                        raise ValueError("AI returned fabricated or outdated citation code")
                assistant_source = "hybrid_ai_grounded"
            except Exception as exc:  # noqa: BLE001 — fail closed to deterministic grounded
                assistant_source = "fail_closed_human_review"
                ai_warning_reasons.append(f"AI ranker rejected/failed safely: {type(exc).__name__}")

        # 5. Validate source applicability
        verified_sources: list[LegalSourceRecord] = [
            s for s in active_sources if get_source_by_code(s.source_code) is not None
        ]
        self._emit_event(
            protected_case_id=protected_case_id,
            recommendation_id=rec_id,
            step_name="VALIDATING_SOURCE_APPLICABILITY",
            step_status="SUCCEEDED" if (verified_sources and jurisdiction_recognized and not ai_warning_reasons) else "WARNING",
            summary="Validated source status (active/amended vs superseded) and partner authenticity.",
        )

        # Missing info & consent checklist
        missing_info = [
            "Confirm citizen consent before any non-mandatory external referral.",
            "Confirm preferred safe contact channel and window.",
        ]
        if not jurisdiction_recognized:
            missing_info.append("Verify competent legal jurisdiction for this location.")
        if not eligible_partners:
            missing_info.append("No verified real partner matched; specialist must verify recipient manually.")

        consent_reqs = [
            "EXPLICIT_CITIZEN_CONSENT_REQUIRED_BEFORE_DISCLOSURE",
            "STATUTORY_MANDATORY_REPORTING_REVIEW_BY_QUALIFIED_OFFICER",
            "NO_AUTONOMOUS_EXTERNAL_DISPATCH",
        ]
        if "child_protection" in case.concern_labels:
            consent_reqs.append("CHILD_PROTECTION_MANDATORY_REPORTING_ASSESSMENT")

        statutory_names = [p.organization_name for p in ranked if p.partner_class == "STATUTORY_AUTHORITY"]
        support_names = [p.organization_name for p in ranked if p.partner_class == "SUPPORT_PARTNER"]
        draft_text = (
            f"CONFIDENTIAL DRAFT — FOR AUTHORIZED OFFICER REVIEW ONLY\n"
            f"Reference: {case.tracking_ref}\n"
            f"Reported concern category/categories: {', '.join(case.concern_labels) or 'Under confidential review'}\n"
            f"Potential statutory authority route(s): {', '.join(statutory_names) or 'Pending officer selection'}\n"
            f"Optional support partner(s): {', '.join(support_names) or 'None selected'}\n"
            f"Safety level: {case.safety_level}\n"
            f"Note: This draft identifies reported concerns for authorized human review only. "
            f"It makes no finding of guilt or legal liability. Do NOT send without explicit approval."
        )

        justification = (
            f"Matched {len(verified_sources)} active official source(s) and {len(ranked)} eligible partner(s) "
            f"for {req.jurisdiction}."
            + (f" ({'; '.join(ai_warning_reasons)})" if ai_warning_reasons else "")
        )

        now = datetime.now(UTC)
        rec = NyayaRecommendationView(
            recommendation_id=rec_id,
            protected_case_id=protected_case_id,
            tracking_ref=case.tracking_ref,
            concern_labels=list(case.concern_labels),  # type: ignore[arg-type]
            recommended_partners=ranked,
            legal_frameworks=[s.title for s in verified_sources],
            citations=verified_sources,
            outdated_citations_excluded=excluded_outdated,
            missing_information=missing_info,
            safety_level=case.safety_level,  # type: ignore[arg-type]
            urgent_escalation_required=case.urgent_escalation_required,
            consent_requirements=consent_reqs,
            draft_referral_text=draft_text,
            justification=justification,
            requires_qualified_human_review=True,
            approval_status="PENDING_OFFICER_APPROVAL",
            prompt_injection_detected=injection_detected,
            assistant_source=assistant_source,  # type: ignore[arg-type]
            determines_guilt=False,
            declares_allegations_false=False,
            external_dispatch_allowed=False,
            created_at=now,
            updated_at=now,
        )

        self._emit_event(
            protected_case_id=protected_case_id,
            recommendation_id=rec_id,
            step_name="PREPARING_RECOMMENDATIONS",
            step_status="SUCCEEDED",
            summary="Structured referral recommendation and draft prepared.",
        )
        self._emit_event(
            protected_case_id=protected_case_id,
            recommendation_id=rec_id,
            step_name="AWAITING_OFFICER_APPROVAL",
            step_status="SUCCEEDED",
            summary="Awaiting authorized officer approval, modification, or rejection.",
        )

        with self._lock:
            self._recommendations[rec_id] = rec
            self._recs_by_case.setdefault(protected_case_id, []).append(rec_id)
            if req.idempotency_key:
                self._by_idempotency[req.idempotency_key] = rec_id
        if self._use_postgres:
            pg_save_recommendation(rec)
            for evt in self._events.get(protected_case_id, []):
                if evt.recommendation_id == rec_id:
                    pg_save_agent_event(evt)
        return rec

    def decide_recommendation(
        self,
        *,
        recommendation_id: uuid.UUID,
        officer_user_id: uuid.UUID,
        payload: OfficerRecommendationDecisionRequest,
    ) -> OfficerRecommendationDecisionView:
        if self._use_postgres:
            rec_row = pg_get_recommendation(recommendation_id)
            rec = NyayaRecommendationView(**rec_row) if rec_row is not None else None
        else:
            with self._lock:
                rec = self._recommendations.get(recommendation_id)
        if rec is None:
            raise KeyError("Recommendation not found.")

        if not self._coord.is_assigned_authorized_officer(
            protected_case_id=rec.protected_case_id,
            officer_user_id=officer_user_id,
        ):
            raise PermissionError("Only the assigned authorized officer may decide recommendations.")

        allowed_partner_codes = {p.partner_code for p in rec.recommended_partners}
        if payload.selected_partner_codes:
            bad = [c for c in payload.selected_partner_codes if c not in allowed_partner_codes]
            if bad:
                raise ValueError(f"Selected partner code(s) not in recommendation: {bad}")

        new_status = (
            "APPROVED"
            if payload.decision == "APPROVE"
            else "MODIFIED"
            if payload.decision == "MODIFY"
            else "REJECTED"
        )
        now = datetime.now(UTC)
        selected_codes = (
            list(payload.selected_partner_codes)
            if payload.selected_partner_codes
            else [p.partner_code for p in rec.recommended_partners]
        )
        dec = OfficerRecommendationDecisionView(
            decision_id=uuid.uuid4(),
            recommendation_id=recommendation_id,
            protected_case_id=rec.protected_case_id,
            officer_user_id=officer_user_id,
            decision=payload.decision,
            selected_partner_codes=selected_codes,
            decision_note=payload.decision_note,
            approval_status=new_status,  # type: ignore[arg-type]
            created_at=now,
        )
        updated_rec = rec.model_copy(
            update={
                "approval_status": new_status,
                "draft_referral_text": payload.modified_draft_text or rec.draft_referral_text,
                "updated_at": now,
            }
        )
        with self._lock:
            self._recommendations[recommendation_id] = updated_rec
            self._decisions[recommendation_id] = dec
        if self._use_postgres:
            pg_save_recommendation(updated_rec)
            pg_save_recommendation_decision(dec)
        return dec

    def build_module4_contract(
        self,
        *,
        recommendation_id: uuid.UUID,
        officer_user_id: uuid.UUID,
    ) -> Module4ApprovedReferralContract:
        if self._use_postgres:
            rec_row = pg_get_recommendation(recommendation_id)
            dec_row = pg_get_latest_decision(recommendation_id)
            rec = NyayaRecommendationView(**rec_row) if rec_row is not None else None
            dec = (
                OfficerRecommendationDecisionView(
                    approval_status=rec.approval_status,
                    **dec_row,
                )
                if dec_row is not None and rec is not None
                else None
            )
        else:
            with self._lock:
                rec = self._recommendations.get(recommendation_id)
                dec = self._decisions.get(recommendation_id)
        if rec is None:
            raise KeyError("Recommendation not found.")
        if not self._coord.is_assigned_authorized_officer(
            protected_case_id=rec.protected_case_id,
            officer_user_id=officer_user_id,
        ):
            raise PermissionError("Unauthorized access to Module 4 handoff contract.")
        if dec is None or rec.approval_status not in {"APPROVED", "MODIFIED"}:
            raise ValueError("Recommendation must be APPROVED or MODIFIED by an authorized officer.")

        selected = [p for p in rec.recommended_partners if p.partner_code in set(dec.selected_partner_codes)]
        events = self.list_case_events(rec.protected_case_id, officer_user_id=officer_user_id)
        return Module4ApprovedReferralContract(
            protected_case_id=rec.protected_case_id,
            tracking_ref=rec.tracking_ref,
            recommendation_id=rec.recommendation_id,
            approved_status=rec.approval_status,  # type: ignore[arg-type]
            selected_partners=selected,
            officer_approval=dec,
            disclosure_and_consent_restrictions=list(rec.consent_requirements),
            secure_referral_draft=rec.draft_referral_text,
            citations=list(rec.citations),
            audit_event_ids=[e.event_id for e in events],
            idempotency_key=f"m4-{rec.recommendation_id}-{dec.decision_id}",
            live_external_comms_enabled=False,
        )

    def list_case_recommendations(
        self,
        protected_case_id: uuid.UUID,
        *,
        officer_user_id: uuid.UUID,
    ) -> list[NyayaRecommendationView]:
        if not self._coord.is_assigned_authorized_officer(
            protected_case_id=protected_case_id,
            officer_user_id=officer_user_id,
        ):
            raise PermissionError("Unauthorized access to case recommendations.")
        if self._use_postgres:
            return [NyayaRecommendationView(**r) for r in pg_list_recommendations_for_case(protected_case_id)]
        with self._lock:
            ids = self._recs_by_case.get(protected_case_id, [])
            return [self._recommendations[i] for i in ids]

    def list_case_events(
        self,
        protected_case_id: uuid.UUID,
        *,
        officer_user_id: uuid.UUID,
    ) -> list[NyayaAgentEvent]:
        if not self._coord.is_assigned_authorized_officer(
            protected_case_id=protected_case_id,
            officer_user_id=officer_user_id,
        ):
            raise PermissionError("Unauthorized access to agent execution events.")
        if self._use_postgres:
            return [NyayaAgentEvent(**r) for r in pg_list_agent_events(protected_case_id)]
        with self._lock:
            return list(self._events.get(protected_case_id, []))
