"""Pydantic v2 schemas for LokSuno Nyaya Module 3 (AI Legal & Referral Assistant)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.features.nyaya.schemas import NyayaConcernLabel, NyayaSafetyLevel

ProvisionStatus = Literal["ACTIVE", "AMENDED", "REPEALED", "SUPERSEDED"]
RecommendationApprovalStatus = Literal[
    "PENDING_OFFICER_APPROVAL",
    "APPROVED",
    "MODIFIED",
    "REJECTED",
]
OfficerDecisionKind = Literal["APPROVE", "MODIFY", "REJECT"]
AgentStepName = Literal[
    "ANALYZING_PROTECTED_CASE_CONTEXT",
    "RETRIEVING_OFFICIAL_LEGAL_INFO",
    "CHECKING_JURISDICTION",
    "QUERYING_ELIGIBLE_REFERRAL_PARTNERS",
    "VALIDATING_SOURCE_APPLICABILITY",
    "PREPARING_RECOMMENDATIONS",
    "AWAITING_OFFICER_APPROVAL",
]


class StrictM3Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LegalSourceRecord(BaseModel):
    source_code: str
    title: str
    authority_body: str
    jurisdiction: str
    concern_labels: list[NyayaConcernLabel]
    provision_status: ProvisionStatus
    effective_date: str | None = None
    retrieved_at: str
    official_url: str | None = None
    summary: str
    version: str = "1.0"
    superseded_by_code: str | None = None


class RankedPartnerRecommendation(BaseModel):
    partner_code: str
    organization_name: str
    partner_class: Literal["STATUTORY_AUTHORITY", "SUPPORT_PARTNER"]
    authority_type: str
    can_determine_legal_outcome: bool
    legal_jurisdiction: str
    data_origin: Literal["SYNTHETIC_DEMO", "VERIFIED_REAL"]
    eligible_for_live_referral: bool
    rank_score: float
    rationale: str


class NyayaAgentEvent(BaseModel):
    event_id: uuid.UUID
    protected_case_id: uuid.UUID
    recommendation_id: uuid.UUID | None = None
    step_name: AgentStepName
    step_status: Literal["STARTED", "SUCCEEDED", "WARNING", "FAILED"]
    summary: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class NyayaRecommendationRequest(StrictM3Model):
    jurisdiction: str = Field(default="Nanded District", min_length=2, max_length=120)
    include_synthetic_partners: bool = False
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)
    # Optional untrusted text snippet solely for prompt-injection & missing-info checks
    # (never sent to public web search or logged!)
    case_context_hint: str | None = Field(default=None, max_length=2000)


class NyayaRecommendationView(BaseModel):
    recommendation_id: uuid.UUID
    protected_case_id: uuid.UUID
    tracking_ref: str
    concern_labels: list[NyayaConcernLabel]
    recommended_partners: list[RankedPartnerRecommendation]
    legal_frameworks: list[str]
    citations: list[LegalSourceRecord]
    outdated_citations_excluded: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    safety_level: NyayaSafetyLevel
    urgent_escalation_required: bool
    consent_requirements: list[str]
    draft_referral_text: str
    justification: str
    requires_qualified_human_review: bool = True
    approval_status: RecommendationApprovalStatus = "PENDING_OFFICER_APPROVAL"
    prompt_injection_detected: bool = False
    assistant_source: Literal[
        "deterministic_grounded",
        "hybrid_ai_grounded",
        "fail_closed_human_review",
    ]
    # Responsible-AI invariants
    determines_guilt: Literal[False] = False
    declares_allegations_false: Literal[False] = False
    external_dispatch_allowed: Literal[False] = False
    created_at: datetime
    updated_at: datetime


class OfficerRecommendationDecisionRequest(StrictM3Model):
    decision: OfficerDecisionKind
    selected_partner_codes: list[str] = Field(default_factory=list)
    modified_draft_text: str | None = Field(default=None, max_length=6000)
    decision_note: str = Field(default="", max_length=1000)


class OfficerRecommendationDecisionView(BaseModel):
    decision_id: uuid.UUID
    recommendation_id: uuid.UUID
    protected_case_id: uuid.UUID
    officer_user_id: uuid.UUID
    decision: OfficerDecisionKind
    selected_partner_codes: list[str]
    decision_note: str
    approval_status: RecommendationApprovalStatus
    created_at: datetime


class Module4ApprovedReferralContract(BaseModel):
    """Stable versioned handoff contract for Module 4 (external communication remains DISABLED)."""

    contract_version: str = "nyaya-m4-contract-v1"
    protected_case_id: uuid.UUID
    tracking_ref: str
    recommendation_id: uuid.UUID
    approved_status: Literal["APPROVED", "MODIFIED"]
    selected_partners: list[RankedPartnerRecommendation]
    officer_approval: OfficerRecommendationDecisionView
    disclosure_and_consent_restrictions: list[str]
    secure_referral_draft: str
    citations: list[LegalSourceRecord]
    audit_event_ids: list[uuid.UUID]
    idempotency_key: str
    live_external_comms_enabled: Literal[False] = False
