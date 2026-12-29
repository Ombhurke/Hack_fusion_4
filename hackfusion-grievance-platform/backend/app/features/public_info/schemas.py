"""Typed Pydantic contracts for Public Information Search and Policy Monitoring."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictPublicInfoModel(BaseModel):
    """Strict model rejecting unexpected provider or caller fields."""

    model_config = ConfigDict(extra="forbid")


SupportedLocale = Literal["en", "hi", "mr"]

VerificationStatus = Literal[
    "officially_confirmed",
    "announced",
    "news_reported",
    "conflicting",
    "unverified",
]

PolicyLifecycleStatus = Literal[
    "announced",
    "effective",
    "expired",
    "superseded",
    "unknown",
]

AuthorityTier = Literal[1, 2, 3, 4, 5]

PublicInfoResultState = Literal[
    "answered",
    "needs_context",
    "insufficient_evidence",
    "unavailable",
]

CitizenJourneyType = Literal[
    "scheme_discovery",
    "policy_change_comparison",
    "stopped_benefits_separation",
    "rumour_verification",
    "service_outage_notice",
    "notice_dispute_draft",
    "general_public_query",
]


class PublicInformationSearchInput(StrictPublicInfoModel):
    """Sanitized structured input permitted to cross to external public search providers."""

    topic: str = Field(min_length=2, max_length=200)
    scheme_or_service: str | None = Field(default=None, max_length=120)
    jurisdiction: str | None = Field(default=None, max_length=120)
    locale: SupportedLocale = "en"
    date_context: str | None = Field(default=None, max_length=64)
    resolved_date_ist: str = Field(min_length=10, max_length=10)
    include_url_context: bool = False
    url_targets: list[str] = Field(default_factory=list, max_length=3)
    journey_type: CitizenJourneyType = "general_public_query"
    sanitized_query_text: str = Field(min_length=3, max_length=280)


class PublicInfoSource(StrictPublicInfoModel):
    """Verified or classified external public source."""

    source_id: str = Field(min_length=1, max_length=32)
    title: str = Field(min_length=1, max_length=240)
    url: str = Field(min_length=8, max_length=1000)
    domain: str = Field(min_length=1, max_length=160)
    authority_tier: AuthorityTier
    authority_label: str = Field(min_length=1, max_length=80)
    published_date: str | None = Field(default=None, max_length=40)
    effective_date: str | None = Field(default=None, max_length=40)
    verified_official: bool = False
    snippet: str | None = Field(default=None, max_length=400)


class PublicInfoClaim(StrictPublicInfoModel):
    """Structured public policy/notice claim with lifecycle status and provenance."""

    statement: str = Field(min_length=1, max_length=500)
    status: PolicyLifecycleStatus = "unknown"
    verification_label: VerificationStatus = "unverified"
    effective_date: str | None = Field(default=None, max_length=40)
    expiry_or_deadline: str | None = Field(default=None, max_length=40)
    supersedes: str | None = Field(default=None, max_length=200)
    source_ids: list[str] = Field(default_factory=list, max_length=8)
    disagreement_note: str | None = Field(default=None, max_length=240)


class SearchSuggestionChip(StrictPublicInfoModel):
    """Safe structured search suggestion derived from Google grounding attribution."""

    label: str = Field(min_length=1, max_length=140)
    search_url: str = Field(min_length=1, max_length=600)


class GoogleSearchAttribution(StrictPublicInfoModel):
    """Structured attribution data compliant with Gemini Google Search grounding rules."""

    attribution_required: bool = True
    provider_label: Literal["Google Search"] = "Google Search"
    web_search_queries: list[str] = Field(default_factory=list, max_length=6)
    suggestions: list[SearchSuggestionChip] = Field(default_factory=list, max_length=6)


class PublicInfoNextAction(StrictPublicInfoModel):
    """Safe non-blocking citizen action (portal navigation, checklist, or grievance draft)."""

    action_id: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=120)
    kind: Literal["navigate", "draft_grievance", "open_portal", "check_case"] = "navigate"
    route: str | None = Field(default=None, max_length=200)


class PublicInformationSearchResult(StrictPublicInfoModel):
    """Complete typed response contract for citizen public information lookup."""

    answer: str = Field(min_length=1, max_length=2500)
    checked_at: str = Field(min_length=10, max_length=48)
    checked_at_display: str = Field(min_length=6, max_length=80)
    jurisdiction: str | None = Field(default=None, max_length=120)
    resolved_date_ist: str = Field(min_length=10, max_length=10)
    claims: list[PublicInfoClaim] = Field(default_factory=list, max_length=12)
    sources: list[PublicInfoSource] = Field(default_factory=list, max_length=12)
    next_actions: list[PublicInfoNextAction] = Field(default_factory=list, max_length=6)
    result_state: PublicInfoResultState
    clarifying_question: str | None = Field(default=None, max_length=300)
    verification_label: VerificationStatus = "unverified"
    verification_summary: str = Field(min_length=1, max_length=300)
    checklist_items: list[str] = Field(default_factory=list, max_length=12)
    search_attribution: GoogleSearchAttribution | None = None
    disclaimer: str | None = Field(default=None, max_length=400)
    journey_type: CitizenJourneyType = "general_public_query"
    mixed_personal_notice: str | None = Field(default=None, max_length=400)
    fallback_to_official_portal: bool = False
    correlation_id: str = Field(min_length=4, max_length=64)


# ---------------------------------------------------------------------------
# Policy Monitoring & Human-Approved Knowledge Workflow Contracts (Modules 09-10)
# ---------------------------------------------------------------------------

ReviewDecisionStatus = Literal[
    "draft",
    "pending",
    "approved",
    "rejected",
    "superseded",
]

PublishState = Literal[
    "unpublished",
    "scheduled",
    "published",
    "rolled_back",
]


class PolicySourceRecord(StrictPublicInfoModel):
    """Registered official public policy or notice feed source."""

    source_id: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=2, max_length=200)
    jurisdiction: str = Field(min_length=2, max_length=120)
    authority_tier: AuthorityTier = 1
    source_kind: Literal["state_gr", "municipal_notice", "district_circular", "department_faq"]
    url: str = Field(min_length=8, max_length=1000)
    department_code: str | None = Field(default=None, max_length=64)
    enabled: bool = True
    poll_interval_minutes: int = Field(default=60, ge=5, le=10080)
    last_etag: str | None = Field(default=None, max_length=200)
    last_modified: str | None = Field(default=None, max_length=120)
    last_content_hash: str | None = Field(default=None, max_length=128)
    last_normalized_hash: str | None = Field(default=None, max_length=128)
    last_checked_at: datetime | None = None
    health_status: Literal[
        "healthy", "source_unreachable", "low_confidence_ocr", "unconfigured"
    ] = "healthy"
    failure_streak: int = Field(default=0, ge=0)
    # Set only for a notice that was found on a registered source.
    parent_source_id: str | None = Field(default=None, max_length=64)
    issuing_authority: str | None = Field(default=None, max_length=200)
    fetched_via: Literal["direct", "olostep"] | None = None


PolicyChangeKind = Literal["new", "updated", "withdrawn"]


class PolicyCandidateFacts(StrictPublicInfoModel):
    """What fixed rules found in a notice. Unverified until a reviewer checks the original."""

    change_kind: PolicyChangeKind
    title: str
    issuing_authority: str
    publication_date: date | None = None
    effective_date: date | None = None
    extract: str
    document_hash: str
    confidence: float = Field(ge=0.0, le=1.0, description="Share of the expected facts found.")
    read_through: Literal["direct", "olostep"]
    blocking_issues: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class PolicyDiscoveryResponse(StrictPublicInfoModel):
    """Result of one search on one official site."""

    source_id: str
    query: str
    found: int
    created_review_ids: list[str]
    already_known: int
    ignored: int
    unreadable: int
    credits_used_today: int
    daily_credit_limit: int


class PolicyReviewItemRecord(StrictPublicInfoModel):
    """Deduplicated change-review record awaiting human verification and publish decision."""

    review_id: str
    source_id: str
    source_name: str
    jurisdiction: str
    title: str
    source_url: str
    replacement_pdf_url: str | None = None
    status: ReviewDecisionStatus = "pending"
    publish_state: PublishState = "unpublished"
    version: int = Field(default=1, ge=1)
    content_hash: str
    normalized_hash: str
    diff_summary: str
    added_lines: list[str] = Field(default_factory=list)
    removed_lines: list[str] = Field(default_factory=list)
    low_confidence_ocr: bool = False
    ocr_confidence_note: str | None = None
    affected_department_codes: list[str] = Field(default_factory=list)
    affected_active_grievance_count: int = Field(default=0, ge=0)
    impact_summary: str = ""
    proposed_knowledge_markdown: str = ""
    published_knowledge_version: int | None = None
    effective_at: datetime | None = None
    detected_at: datetime
    decided_at: datetime | None = None
    decided_by_user_id: str | None = None
    decision_note: str | None = None
    notifications_queued_for_version: int | None = None
    facts: PolicyCandidateFacts | None = None


class PublishedPolicyKnowledgeVersion(StrictPublicInfoModel):
    """Versioned snapshot of approved policy knowledge supporting rollback."""

    knowledge_version: int = Field(ge=1)
    review_id: str
    source_id: str
    title: str
    jurisdiction: str
    department_codes: list[str] = Field(default_factory=list)
    content_markdown: str
    source_url: str
    published_at: datetime
    effective_at: datetime
    published_by_user_id: str
    superseded_by_version: int | None = None
    active: bool = True


class NotificationQueueEntry(StrictPublicInfoModel):
    """Outbound notification queued once per published version (no citizen PII leaked)."""

    notification_id: str
    review_id: str
    knowledge_version: int
    recipient_kind: Literal["authorized_officer", "opt_in_subscriber"]
    recipient_id: str
    channel: Literal["in_app", "email_digest"] = "in_app"
    title: str
    summary: str
    created_at: datetime
    status: Literal["queued", "suppressed_by_flag"] = "queued"


class PolicyMonitorDecisionRequest(StrictPublicInfoModel):
    """Reviewer approve/reject request with optimistic concurrency lock."""

    decision: Literal["approved", "rejected"]
    expected_version: int = Field(ge=1)
    effective_at: datetime | None = None
    decision_note: str | None = Field(default=None, max_length=500)


class PolicyRollbackRequest(StrictPublicInfoModel):
    """Rollback published policy knowledge to a prior approved version."""

    target_knowledge_version: int | None = Field(default=None, ge=1)
    reason: str = Field(min_length=3, max_length=300)


class PolicySubscriberPreferenceRequest(StrictPublicInfoModel):
    """Opt-in subscriber notification preference."""

    opt_in: bool
    jurisdiction: str = Field(default="Nanded, Maharashtra", max_length=120)
    topics: list[str] = Field(default_factory=list, max_length=8)


class PublicInfoMetricsSnapshot(StrictPublicInfoModel):
    """Bounded counters for public search and policy monitoring observability."""

    lookup_enabled: bool
    monitoring_enabled: bool
    publication_enabled: bool
    notifications_enabled: bool
    total_lookup_requests: int = 0
    answered_count: int = 0
    needs_context_count: int = 0
    insufficient_evidence_count: int = 0
    unavailable_count: int = 0
    privacy_blocks_count: int = 0
    rate_limited_count: int = 0
    circuit_breaker_state: str = "closed"
    pending_review_count: int = 0
    published_versions_count: int = 0
    olostep_enabled: bool = False
    lab_dataset_authoritative: bool = True
    extra: dict[str, Any] = Field(default_factory=dict)
