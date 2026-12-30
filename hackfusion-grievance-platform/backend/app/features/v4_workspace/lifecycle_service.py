"""V4 Lifecycle Coordinator: directory matching, editable formal drafting,
approved Gmail send, strict header-based reply correlation, internal proof,
citizen verification cycles, and canonical final officer decisions.

Zero duplicate email/storage/status engines:
- Directory contacts are read from `app.field_contacts` (active, valid-email).
  Never deduplicated or correlated by email address alone.
- Formal outbound emails persist in `app.department_email_outbound` AND
  `app.field_work_communications`, and send exclusively through
  `DepartmentEmailService.execute_approved_email_send(...)` (which enforces
  `email_delivery_policy.py`).
- Inbound replies sync through `DepartmentEmailService.sync_mailbox_manual(...)`
  and correlate strictly by `in_reply_to`, `references`, or `provider_thread_id`.
- Canonical grievance status changes go exclusively through
  `app.features.status_transitions.service.transition_grievance_status(...)`.
- Never auto-sends drafts during drafting, and never auto-closes grievances
  on AI opinion, empty proof, contractor claim, or citizen silence.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction, open_rls_transaction
from app.core.email_delivery_policy import describe_email_delivery_mode
from app.features.department_ai.classification_service import sanitize_safe_summary
from app.features.department_ai.email_service import build_department_email_service
from app.features.department_ai.fieldwork_contacts import (
    is_valid_email,
    neutralize_csv_cell,
)
from app.features.department_ai.gmail_client import generate_rfc822_message_id
from app.features.status_transitions.schemas import TransitionRequest
from app.features.status_transitions.service import transition_grievance_status
from app.features.v4_investigation.field_dispatch import ServicePin, service_pin
from app.features.v4_workspace.reply_lifecycle import (
    extract_grounded_eta_hint,
    resolve_reply_badge,
)

logger = logging.getLogger("loksuno.v4.lifecycle")

_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "near",
        "from",
        "this",
        "that",
        "have",
        "has",
        "been",
        "very",
        "our",
        "are",
        "not",
        "but",
        "into",
        "area",
        "please",
        "check",
        "issue",
        "grievance",
        "complaint",
        "department",
        "municipal",
        "local",
        "urban",
        "ward",
        "zone",
        "days",
        "day",
        "morning",
        "evening",
        "last",
        "past",
        "some",
        "several",
        "nearby",
        "homes",
        "residents",
        "unable",
        "line",
        "main",
    }
)

_GENERIC_DEPT_TOKENS = frozenset(
    {
        "water",
        "supply",
        "road",
        "roads",
        "sanitation",
        "electricity",
        "electric",
        "power",
        "public",
        "works",
        "repair",
        "service",
        "facility",
        "problem",
        "normal",
        "urgent",
        "inspection",
        "maintenance",
        "department",
        "restore",
        "prevent",
        "waste",
    }
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str | None) -> set[str]:
    if not text:
        return set()
    return {
        tok
        for tok in _TOKEN_RE.findall(text.lower())
        if len(tok) >= 3 and tok not in _STOPWORDS and tok not in _GENERIC_DEPT_TOKENS
    }


def _normalize_phrase(text: str) -> str:
    return re.sub(r"[_\-,;/]+", " ", (text or "").strip().lower()).strip()


def map_interpretation_to_v4_category(interpretation: str) -> str:
    """Map fieldwork_contacts interpretation strings onto v4_reply_classifications CHECK values."""
    if interpretation in {"acknowledgment", "work_in_progress"}:
        return "accepted"
    if interpretation == "refusal_or_wrong_person":
        return "declined"
    if interpretation in {"clarification_requested", "unsuccessful_repair", "missing_evidence"}:
        return "blocked"
    if interpretation == "claimed_completion":
        return "completed"
    if interpretation == "partial_completion":
        return "unclear"
    return "unrelated"


# ---------------------------------------------------------------------------
# Typed API DTOs
# ---------------------------------------------------------------------------


class MatchedDirectoryContactView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dbId: str
    contactId: str
    fullName: str
    designation: str
    fieldTeam: str
    email: str = ""
    emailValid: bool = True
    allowedChannels: list[str] = Field(default_factory=lambda: ["email"])
    preferredChannel: Literal["email", "whatsapp", "both"] = "email"
    whatsappPhoneMasked: str | None = None
    whatsappPhoneValid: bool = False
    whatsappOptInStatus: str = "unknown"
    whatsappWindowActive: bool = False
    whatsappReady: bool = False
    whatsappBlockedReason: str | None = None
    jurisdictionLabel: str | None = None
    zoneOrWard: str | None = None
    responsibilities: str
    limitations: str | None = None
    availability: str | None = None
    documentVersionId: str | None = None
    rowNumber: int
    score: int
    matchReasons: list[str] = Field(default_factory=list)
    isSelected: bool = False


class CoordinationMailboxHealthView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connected: bool
    mailboxId: str | None = None
    emailAddress: str | None = None
    status: str
    lastSyncError: str | None = None
    deliveryMode: str
    deliveryNotice: str
    canSendLive: bool
    disabledReason: str | None = None


class CoordinationAttachmentView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    filename: str
    mimeType: str
    sizeBytes: int
    scanStatus: str


class CoordinationDraftView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outboundEmailId: str
    commId: str | None = None
    sendStatus: str
    recipientEmail: str
    recipientName: str | None = None
    recipientDesignation: str | None = None
    contactId: str | None = None
    subject: str
    bodyText: str
    rfc822MessageId: str
    providerMessageId: str | None = None
    providerThreadId: str | None = None
    draftSource: str | None = None
    errorDetail: str | None = None
    sentAtIso: str | None = None
    createdAtIso: str
    updatedAtIso: str


class CoordinationAttachmentDetailView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str
    mimeType: str | None = None
    sizeBytes: int = 0
    validationStatus: str
    evidenceKind: str
    sha256Prefix: str | None = None
    exifStripped: bool = False
    rejectionReason: str | None = None


class CoordinationCommunicationView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    commId: str
    channel: Literal["email", "whatsapp"] = "email"
    providerLabel: str | None = None
    maskedCounterparty: str | None = None
    direction: str
    deliveryStatus: str
    senderEmail: str | None = None
    recipientEmail: str | None = None
    subject: str
    bodyText: str
    interpretation: str | None = None
    interpretationSummary: str | None = None
    semanticIntent: str | None = None
    effectMode: str | None = None
    dispositionReason: str | None = None
    matchBasis: str | None = None
    senderAuthFailed: bool = False
    displayBadge: str | None = None
    displayTone: Literal["neutral", "accent", "amber", "red", "slate"] | None = None
    etaHint: str | None = None
    assessmentSource: str | None = None
    assessmentModel: str | None = None
    recommendedNextAction: str | None = None
    claimsCompletion: bool = False
    hasCompletionProof: bool = False
    rubricVersion: str | None = None
    evidenceProfile: str | None = None
    photoRequired: bool | None = None
    evidenceAdequacy: str | None = None
    attachmentDetails: list[CoordinationAttachmentDetailView] = Field(default_factory=list)
    receivedAtIso: str | None = None
    quarantineReason: str | None = None
    providerThreadId: str | None = None
    rfc822MessageId: str | None = None
    inReplyTo: str | None = None
    attachments: list[str] = Field(default_factory=list)
    sentAtIso: str | None = None
    createdAtIso: str


class CoordinationTimersView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    officialSlaDueIso: str | None = None
    acknowledgementDueIso: str | None = None
    committedCompletionIso: str | None = None
    citizenVerificationDueIso: str | None = None
    reminderCount: int = 0
    maxReminders: int = 2
    ackOverdue: bool = False
    commitmentOverdue: bool = False


class CoordinationDispatchView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dispatchId: str
    workOrderId: str
    responsiblePartyId: str
    recipientEmail: str
    contactVersion: str
    sendMode: str
    sendStatus: str
    rfc822MessageId: str
    providerMessageId: str | None = None
    providerThreadId: str | None = None
    ackDueIso: str | None = None
    commitmentDueIso: str | None = None
    createdAtIso: str


class CoordinationEvidencePolicyView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rubricVersion: str
    evidenceProfile: str
    photoRequired: bool
    isSensitive: bool = False
    acceptableProofTypes: list[str] = Field(default_factory=list)
    missingProofGuidance: str
    policyNote: str | None = None


class CoordinationConsultationSummaryView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cycleId: str
    status: str
    evidenceVersion: int
    citizenDueIso: str
    officialSlaDueIso: str
    replyCount: int = 0
    latestOutcome: str | None = None
    latestNote: str | None = None
    latestReceivedAtIso: str | None = None
    waitActive: bool = False
    waitWakeAtIso: str | None = None
    waitState: Literal[
        "pending_response",
        "response_received",
        "expired",
        "missing_wait",
    ] = "pending_response"
    recoveredExisting: bool = False


class CoordinationResolutionGateView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    canResolve: bool
    blockingReasons: list[str] = Field(default_factory=list)
    currentEpoch: int = 1
    currentCycleId: str | None = None
    currentCycleStatus: str | None = None
    effectiveCitizenOutcome: str | None = None
    hasLateOrConflictingReply: bool = False
    finalizedEvidenceCount: int = 0
    adequateInboundEvidenceCount: int = 0
    proofPackageId: str | None = None
    proofPackageVersion: int | None = None
    photoRequired: bool = False
    isSensitive: bool = False
    rubricVersion: str | None = None
    requiresVerifiedEvidence: bool = False


class CoordinationProofSummaryView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    packageId: str
    version: int
    requiresPhoto: bool
    noPhotoNote: str | None = None
    evidenceCount: int = 0
    finalizedEvidenceCount: int = 0
    consultationDueIso: str | None = None


class V4CoordinationSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caseId: str
    trackingRef: str
    officialStatus: str
    departmentCode: str
    departmentId: str
    workOrderTaskId: str | None = None
    workOrderTitle: str | None = None
    workOrderStatus: str | None = None
    workOrderRevision: int = 1
    workOrderOfficerReviewed: bool = False
    workOrderOwningOfficerId: str | None = None
    workOrderBlockerReasons: list[str] = Field(default_factory=list)
    epoch: int = 1
    threadStatus: str | None = None
    checkpointCursor: str | None = None
    selectedContactId: str | None = None
    contactMatchStatus: Literal["matched", "ambiguous", "not_found"]
    contactMatchNote: str
    contractStatusLabel: str = "Coordination contact only (no active contractor contract)"
    contacts: list[MatchedDirectoryContactView] = Field(default_factory=list)
    mailbox: CoordinationMailboxHealthView
    citizenAttachments: list[CoordinationAttachmentView] = Field(default_factory=list)
    drafts: list[CoordinationDraftView] = Field(default_factory=list)
    dispatches: list[CoordinationDispatchView] = Field(default_factory=list)
    communications: list[CoordinationCommunicationView] = Field(default_factory=list)
    timers: CoordinationTimersView = Field(default_factory=CoordinationTimersView)
    evidencePolicy: CoordinationEvidencePolicyView | None = None
    resolutionGate: CoordinationResolutionGateView | None = None
    evidenceItems: list[Any] = Field(default_factory=list)
    proofSummary: CoordinationProofSummaryView | None = None
    consultationSummary: CoordinationConsultationSummaryView | None = None
    whatsappPreviewText: str | None = None
    whatsappPreviewLang: str = "en"
    nextRequiredAction: str


def evaluate_final_resolution_gate(
    *,
    official_status: str,
    photo_required: bool,
    is_sensitive: bool,
    rubric_version: str,
    current_epoch: int,
    current_cycle_id: str | None,
    current_cycle_status: str | None,
    effective_citizen_outcome: str | None,
    has_late_or_conflicting_reply: bool,
    finalized_evidence_count: int,
    adequate_inbound_evidence_count: int,
    proof_package_id: str | None = None,
    proof_package_version: int | None = None,
    requires_citizen_feedback: bool = False,
    override_dispute: bool = False,
    top_role: str = "officer",
) -> CoordinationResolutionGateView:
    """Single authoritative final-resolution safety gate.

    Rules enforced identically for snapshot UI readiness and server-side RESOLVE:
    - A 10-character non-photo justification, an empty proof package row, or a merely
      VALIDATED file format attachment NEVER suffices for closure.
    - Effective feedback and evidence are scoped to the current epoch / active cycle / version.
    - Physical-repair (`photo_required=True`) and sensitive (`is_sensitive=True`) cases always
      require current verified relevant evidence (citizen `confirm` alone cannot bypass).
    - Once consultation starts, only timely, undisputed confirmation can proceed.
      A dispute override does not change the citizen's reported outcome.
    - Missing, uncertain (`unsure`), expired, late, or conflicting replies fail closed and
      direct the officer to rework or independent review.
    """
    reasons: list[str] = []
    verified_total = finalized_evidence_count + adequate_inbound_evidence_count
    requires_verified_ev = bool(photo_required or is_sensitive)
    outcome_l = effective_citizen_outcome.lower() if effective_citizen_outcome else None

    if official_status in {"RESOLVED", "CLOSED"}:
        reasons.append(f"Grievance is already {official_status}.")

    if requires_citizen_feedback and not current_cycle_id:
        reasons.append("Start citizen verification for this automated assignment before resolution.")
    if current_cycle_id:
        if outcome_l in {"partial", "unresolved"}:
            reasons.append(
                f"Citizen reported '{outcome_l}'. Request rework and a fresh verification cycle."
            )
        elif outcome_l == "unsure":
            reasons.append("Citizen is unsure. Follow up before marking the issue resolved.")
        elif outcome_l != "confirm":
            reasons.append(
                "Citizen confirmation is pending. Silence cannot confirm a repair. "
                "Follow up or escalate for independent review."
            )
        if has_late_or_conflicting_reply:
            reasons.append("A late or conflicting reply requires review and fresh confirmation.")
        if (current_cycle_status or "").upper() == "REPLACED":
            reasons.append("This feedback belongs to a replaced verification cycle.")

    if requires_verified_ev:
        if verified_total == 0:
            reasons.append(
                f"Policy rubric {rubric_version} "
                f"({'sensitive case' if is_sensitive else 'physical repair'}) requires current "
                "finalized, relevant evidence or an adequate verified inspection record. "
                "Empty proof packages, merely format-validated attachments, 10-character notes, "
                "or citizen confirmation alone do not qualify."
            )
    else:
        has_timely_confirm = outcome_l == "confirm" and not has_late_or_conflicting_reply
        if verified_total == 0 and not has_timely_confirm:
            reasons.append(
                "Closure requires current verified relevant evidence or a timely effective "
                f"citizen confirmation for rubric {rubric_version}. Non-photo notes, empty proof "
                "packages, or merely format-validated attachments alone do not qualify."
            )

    return CoordinationResolutionGateView(
        canResolve=len(reasons) == 0,
        blockingReasons=reasons,
        currentEpoch=current_epoch,
        currentCycleId=current_cycle_id,
        currentCycleStatus=current_cycle_status,
        effectiveCitizenOutcome=outcome_l,
        hasLateOrConflictingReply=has_late_or_conflicting_reply,
        finalizedEvidenceCount=finalized_evidence_count,
        adequateInboundEvidenceCount=adequate_inbound_evidence_count,
        proofPackageId=proof_package_id,
        proofPackageVersion=proof_package_version,
        photoRequired=photo_required,
        isSensitive=is_sensitive,
        rubricVersion=rubric_version,
        requiresVerifiedEvidence=requires_verified_ev,
    )


def _resolve_consultation_wait_state(
    *,
    cycle_status: str,
    has_effective_timely_reply: bool,
    active_wait_exists: bool,
    consumed_wait_exists: bool,
) -> Literal["pending_response", "response_received", "expired", "missing_wait"]:
    """Derive exact durable consultation wait state without recreating consumed waits."""
    st = (cycle_status or "").upper()
    if st == "EXPIRED":
        return "expired"
    if has_effective_timely_reply or consumed_wait_exists:
        return "response_received"
    if active_wait_exists:
        return "pending_response"
    return "missing_wait"


def _count_adequate_inbound_evidence(
    comms: list[tuple[Any, ...]],
    *,
    photo_required: bool,
    is_sensitive: bool,
    epoch_since: datetime | None = None,
) -> int:
    """Count current-epoch inbound replies passing the shared typed evidence contract.

    Rejects unverified attachments, irrelevant valid PDFs/photos, document-only replies on
    physical/sensitive cases, and text-only claims.
    """
    from app.features.v4_workspace.reply_lifecycle import evaluate_inbound_evidence_for_closure

    count = 0
    for row in comms:
        direction = str(row[0] or "")
        delivery_status = str(row[1] or "")
        quarantine_reason = row[2]
        raw_summary = str(row[3] or "")
        created_at = row[4]
        if direction != "inbound" or quarantine_reason or delivery_status == "QUARANTINED":
            continue
        if epoch_since is not None and created_at is not None and created_at < epoch_since:
            continue
        if not raw_summary.startswith("{"):
            continue
        try:
            meta = json.loads(raw_summary)
        except Exception:
            continue
        if evaluate_inbound_evidence_for_closure(
            meta, photo_required=photo_required, is_sensitive=is_sensitive
        ):
            count += 1
    return count


class CreateCoordinationDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contactDbId: str = Field(min_length=4, max_length=128)
    subject: str | None = Field(default=None, max_length=220)
    bodyText: str | None = Field(default=None, max_length=8000)
    outboundEmailId: str | None = Field(default=None, max_length=128)
    useDefaultTemplate: bool = True


class ApproveAndSendDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outboundEmailId: str | None = Field(default=None, min_length=4, max_length=128)
    contactDbId: str | None = Field(default=None, min_length=4, max_length=128)
    selectedChannel: Literal["email", "whatsapp", "both"] = "email"
    subject: str | None = Field(default=None, max_length=220)
    bodyText: str | None = Field(default=None, max_length=8000)
    whatsappBodyText: str | None = Field(default=None, max_length=1600)
    ackDueHours: int = Field(default=24, ge=1, le=168)
    commitmentDueHours: int = Field(default=72, ge=1, le=720)
    officerConfirmationNote: str = Field(default="", max_length=500)


class ApproveAndSendDraftResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caseId: str
    outboundEmailId: str = ""
    commId: str = ""
    dispatchId: str | None = None
    sendStatus: str
    providerMessageId: str | None = None
    providerThreadId: str | None = None
    rfc822MessageId: str = ""
    threadStatus: str
    checkpointCursor: str
    ackDueIso: str | None = None
    commitmentDueIso: str | None = None
    errorDetail: str | None = None
    selectedChannel: Literal["email", "whatsapp", "both"] = "email"
    whatsappDispatchId: str | None = None
    whatsappStatus: str | None = None
    gmailNotice: str | None = None


class SyncRepliesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caseId: str
    mailboxSynced: bool
    fetchedCount: int = 0
    correlatedCount: int = 0
    quarantinedCount: int = 0
    deduplicatedCount: int = 0
    autoReplyIgnoredCount: int = 0
    wokenThreads: int = 0
    note: str


class SubmitInternalProofRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(min_length=5, max_length=1000)
    evidenceRefs: list[str] = Field(default_factory=list, max_length=20)
    requiresPhoto: bool = True
    noPhotoJustification: str | None = Field(default=None, max_length=500)


class StartCitizenVerificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    citizenWindowHours: int = Field(default=72, ge=12, le=336)


class FinalOfficerDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["RESOLVE", "REQUEST_REWORK", "ESCALATE"]
    rationale: str = Field(min_length=5, max_length=800)
    nonPhotoJustification: str | None = Field(default=None, max_length=500)
    overrideDispute: bool = False


class FinalOfficerDecisionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caseId: str
    decision: str
    officialStatus: str
    workOrderStatus: str | None = None
    threadStatus: str | None = None
    checkpointCursor: str | None = None
    reviewPacketId: str | None = None
    note: str


# ---------------------------------------------------------------------------
# Pure ranking & formal draft composition helpers
# ---------------------------------------------------------------------------


def rank_directory_contacts(
    raw_contacts: list[dict[str, Any]],
    *,
    title: str,
    summary: str,
    taluka: str | None,
    locality: str | None,
    priority: str,
    selected_contact_id: str | None = None,
    active_whatsapp_windows: set[str] | None = None,
    whatsapp_enabled: bool = False,
    whatsapp_send_enabled: bool = False,
    whatsapp_contractor_template_ready: bool = False,
) -> tuple[Literal["matched", "ambiguous", "not_found"], str, list[MatchedDirectoryContactView]]:
    """Score active directory contacts strictly on role, responsibilities, categories & scope.

    Supports Email-only, WhatsApp-only, and Dual-channel contacts. Never scores or
    deduplicates on email address or phone number.
    """
    if not raw_contacts:
        return (
            "not_found",
            "No active directory contacts exist for this department.",
            [],
        )

    issue_text = _normalize_phrase(f"{title} {summary}")
    issue_tokens = _tokenize(f"{title} {summary}")
    location_tokens = _tokenize(f"{taluka or ''} {locality or ''}")
    is_urgent = (priority or "").upper() in {"HIGH", "CRITICAL"}

    ranked: list[MatchedDirectoryContactView] = []
    for row in raw_contacts:
        extra = row.get("extra_attributes") or {}
        if isinstance(extra, str):
            try:
                extra = json.loads(extra)
            except Exception:
                extra = {}
        contact_id = str(
            extra.get("contact_id") or f"ROW-{row.get('row_number', 0)}"
        ).strip()
        full_name = str(row.get("full_name") or "").strip() or contact_id
        designation = str(row.get("designation") or "Coordination Contact").strip()
        field_team = str(row.get("field_team") or "").strip()
        responsibilities = str(row.get("responsibilities") or "").strip()
        jurisdiction_label = row.get("jurisdiction_label")
        zone_or_ward = row.get("zone_or_ward")
        raw_cats = str(extra.get("work_categories") or "")
        cats = [c.strip() for c in raw_cats.split(",") if c.strip()]

        score = 0
        reasons: list[str] = []

        # 1. Explicit work_categories phrase / specific token overlap (strongest signal)
        cat_hits: list[str] = []
        for cat in cats:
            cat_phrase = _normalize_phrase(cat)
            if not cat_phrase:
                continue
            ctoks = _tokenize(cat_phrase)
            if not ctoks:
                continue
            if len(ctoks) >= 2 and cat_phrase in issue_text:
                score += 8
                cat_hits.append(cat_phrase)
            else:
                overlap = ctoks & issue_tokens
                if overlap:
                    score += 4 * len(overlap)
                    cat_hits.append(" ".join(sorted(overlap)))
        if cat_hits:
            reasons.append(f"Category match: {', '.join(dict.fromkeys(cat_hits))[:100]}")

        # 2. Designation & responsibilities token overlap
        role_tokens = _tokenize(f"{designation} {responsibilities} {field_team}")
        role_overlap = sorted(role_tokens & issue_tokens)
        if role_overlap:
            score += min(len(role_overlap) * 2, 10)
            reasons.append(f"Responsibility keywords: {', '.join(role_overlap[:5])}")

        # 3. Jurisdiction & zone alignment
        scope_tokens = _tokenize(f"{jurisdiction_label or ''} {zone_or_ward or ''}")
        loc_overlap = sorted(scope_tokens & location_tokens)
        if loc_overlap:
            score += 2
            reasons.append(f"Jurisdiction match: {', '.join(loc_overlap[:3])}")
        elif "all urban" in (zone_or_ward or "").lower() or "districtwide" in (
            zone_or_ward or ""
        ).lower():
            score += 1

        # 4. Escalation roles are reserved for escalation unless complaint explicitly mentions it
        is_escalation_role = "escalation" in designation.lower() or "escalation" in raw_cats.lower()
        if is_escalation_role and not any(
            tok in issue_tokens for tok in ("substation", "esr", "tank", "outage", "sla", "breach")
        ):
            score -= 2
        if is_urgent and "24x7" in str(extra.get("availability") or "").lower():
            score += 1
            reasons.append("24x7 availability for high/critical priority")

        if not reasons:
            reasons.append("Active department directory entry (no specific keyword overlap)")

        from app.features.whatsapp.signature import mask_e164

        email_raw = str(row.get("email") or "").strip().lower()
        email_valid = bool(row.get("email_valid", bool(email_raw)))
        wa_phone = str(row.get("whatsapp_phone") or "").strip() or None
        wa_valid = bool(row.get("whatsapp_phone_valid", False) and wa_phone)
        wa_opt_in = str(row.get("whatsapp_opt_in_status") or "unknown")
        raw_allowed = row.get("allowed_channels")
        if isinstance(raw_allowed, str):
            try:
                raw_allowed = json.loads(raw_allowed)
            except Exception:
                raw_allowed = None
        allowed_channels = (
            [str(x) for x in raw_allowed if str(x) in {"email", "whatsapp"}]
            if isinstance(raw_allowed, list)
            else (["email"] if email_valid else (["whatsapp"] if wa_valid else []))
        )
        pref_raw = str(row.get("preferred_channel") or "email").strip().lower()
        pref_channel: Literal["email", "whatsapp", "both"] = (
            pref_raw if pref_raw in {"email", "whatsapp", "both"} else "email"  # type: ignore[assignment]
        )
        win_open = bool(wa_phone and active_whatsapp_windows and wa_phone in active_whatsapp_windows)
        wa_blocked: str | None = None
        if not wa_phone or not wa_valid:
            wa_blocked = "No valid WhatsApp number"
        elif wa_opt_in != "opted_in":
            wa_blocked = f"Consent {wa_opt_in}"
        elif not whatsapp_enabled or not whatsapp_send_enabled:
            wa_blocked = "WhatsApp sending disabled"
        elif not win_open and not whatsapp_contractor_template_ready:
            wa_blocked = "24h window closed · contractor must message first"
        wa_ready = wa_blocked is None

        ranked.append(
            MatchedDirectoryContactView(
                dbId=str(row["id"]),
                contactId=contact_id,
                fullName=full_name,
                designation=designation,
                fieldTeam=field_team,
                email=email_raw,
                emailValid=email_valid,
                allowedChannels=allowed_channels or ["email"],
                preferredChannel=pref_channel,
                whatsappPhoneMasked=mask_e164(wa_phone) if wa_phone else None,
                whatsappPhoneValid=wa_valid,
                whatsappOptInStatus=wa_opt_in,
                whatsappWindowActive=win_open,
                whatsappReady=wa_ready,
                whatsappBlockedReason=wa_blocked,
                jurisdictionLabel=str(jurisdiction_label) if jurisdiction_label else None,
                zoneOrWard=str(zone_or_ward) if zone_or_ward else None,
                responsibilities=responsibilities,
                limitations=str(extra.get("limitations")) if extra.get("limitations") else None,
                availability=str(extra.get("availability")) if extra.get("availability") else None,
                documentVersionId=(
                    str(row["document_version_id"]) if row["document_version_id"] is not None else None
                ),
                rowNumber=int(row["row_number"]),
                score=score,
                matchReasons=reasons,
                isSelected=bool(selected_contact_id and contact_id == selected_contact_id),
            )
        )

    ranked.sort(key=lambda c: (-c.score, c.contactId, c.rowNumber))

    if len(ranked) == 1:
        return ("matched", f"Single active directory contact: {ranked[0].fullName}.", ranked)
    top, second = ranked[0], ranked[1]
    if top.score >= 4 and (top.score - second.score) >= 2:
        return (
            "matched",
            f"Best role/responsibility match: {top.fullName} ({top.designation}).",
            ranked,
        )
    return (
        "ambiguous",
        "Multiple contacts could fit this grievance; confirm the recipient before sending.",
        ranked,
    )


def _check_message_pin(text: str | None, pin: ServicePin | None) -> None:
    for url in re.findall(r"https://www\.google\.com/maps/search/\?api=1&query=[^\s]+", text or ""):
        if not pin or url != pin.url:
            raise HTTPException(
                status_code=409,
                detail="Service location has changed. Refresh the draft before sending.",
            )


def compose_coordination_draft(
    *,
    tracking_ref: str,
    title: str,
    summary: str,
    department_name: str,
    taluka: str | None,
    locality: str | None,
    priority: str,
    sla_due_at: datetime | None,
    contact: MatchedDirectoryContactView,
    work_order_task_id: str | None,
    citizen_attachments: list[CoordinationAttachmentView],
    ack_due_hours: int = 24,
    pin: ServicePin | None = None,
) -> tuple[str, str]:
    """Compose a formal, PII-free, case-specific coordination email draft."""
    loc_parts = [p.strip() for p in (locality, taluka) if p and p.strip()]
    location_label = ", ".join(loc_parts) if loc_parts else "Area as recorded in department queue"
    location_label += "\n" + (pin.label if pin else "Confirm the site before travel.")
    sla_label = (
        sla_due_at.astimezone(UTC).strftime("%d %b %Y, %H:%M UTC")
        if sla_due_at is not None
        else "Standard department SLA"
    )
    att_block = ""
    if citizen_attachments:
        lines = [
            f"  - {a.filename} ({a.mimeType}, {a.sizeBytes} bytes)"
            for a in citizen_attachments[:5]
        ]
        att_block = (
            "\nAuthorized citizen attachment references (available in LokSuno portal):\n"
            + "\n".join(lines)
            + "\n"
        )
    else:
        att_block = "\nAuthorized attachments: None uploaded with citizen intake.\n"

    subject = sanitize_safe_summary(
        f"[{tracking_ref}] {department_name} Action Request — {title}", max_len=200
    )
    wo_line = f"  Work Order Reference: {work_order_task_id}\n" if work_order_task_id else ""
    safe_summary = sanitize_safe_summary(summary or title, max_len=900)
    body = (
        f"Dear {contact.fullName},\n"
        f"{contact.designation}{f' — {contact.fieldTeam}' if contact.fieldTeam else ''}\n\n"
        f"This coordination request concerns grievance {tracking_ref} registered with the "
        f"{department_name}.\n\n"
        f"Case Summary:\n"
        f"  Grievance Ref: {tracking_ref}\n"
        f"{wo_line}"
        f"  Issue: {title}\n"
        f"  Location: {location_label}\n"
        f"  Priority: {(priority or 'MEDIUM').upper()}\n"
        f"  Official Department SLA Target: {sla_label}\n\n"
        f"Reported Details:\n"
        f"{safe_summary}\n"
        f"{att_block}\n"
        f"Please reply directly to this email thread (keeping the reference [{tracking_ref}] "
        f"in the subject) with:\n"
        f"  1. Acknowledgement of receipt (requested within {ack_due_hours} hours).\n"
        f"  2. Estimated inspection or completion date/time.\n"
        f"  3. Findings, corrective action taken, and supporting completion evidence "
        f"(site photo, pressure/reading log, or inspection note).\n\n"
        f"If this request falls outside your responsibility or jurisdiction, please reply "
        f"indicating the appropriate team so the assigned officer can redirect it promptly.\n\n"
        f"Regards,\n"
        f"{department_name} — Grievance Coordination Desk\n"
        f"LokSuno\n"
    )
    # Remove accidental duplicate blank line if wo_line was absent
    body = re.sub(r"\n{3,}", "\n\n", body)
    return subject, body.strip()


# ---------------------------------------------------------------------------
# Coordinator Service (RLS auth verification + durable service writes)
# ---------------------------------------------------------------------------


class PostgresV4LifecycleCoordinator:
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def _authorize_staff_case(
        self,
        actor: AuthenticatedCitizen,
        case_id: str,
        *,
        require_write: bool = True,
    ) -> dict[str, Any]:
        """Verify caller holds active staff assignment AND RLS visibility of the grievance."""
        with open_rls_transaction(actor.user_id, self._settings) as conn:
            role_rows = conn.execute(
                """
                SELECT sa.role
                FROM app.staff_assignments sa
                WHERE sa.user_id = %s
                  AND sa.is_active = true
                  AND (sa.expires_at IS NULL OR sa.expires_at > now())
                  AND sa.role IN ('officer', 'admin')
                """,
                (actor.user_id,),
            ).fetchall()
            if require_write and not role_rows:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Authorized department staff role required.",
                )
            g_row = conn.execute(
                """
                SELECT g.id::text, g.tracking_ref, g.department_id::text,
                       COALESCE(d.source_department_id, ''), d.department_name,
                       g.title, g.public_summary, g.status, g.priority,
                       g.broad_taluka, g.broad_locality, g.sla_due_at,
                       g.assigned_officer_id::text, g.version,
                       g.category_id,
                       (COALESCE(g.is_sensitive, false) OR COALESCE(cm.sensitive, false)),
                       cm.subcategory, cm.policy_note,
                       COALESCE(g.identity_hiding, false),
                       COALESCE(g.preferred_language, 'en')
                FROM app.grievances g
                JOIN app.departments d ON d.id = g.department_id
                LEFT JOIN app.category_master cm ON cm.category_id = g.category_id
                WHERE g.id::text = %s OR g.tracking_ref = %s
                LIMIT 1
                """,
                (case_id, case_id),
            ).fetchone()
            if g_row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Grievance not found or outside caller authorization scope.",
                )
            top_role = "citizen"
            rank = {"admin": 2, "officer": 1}
            if role_rows:
                top_role = max((str(r[0]) for r in role_rows), key=lambda x: rank.get(x, 0))
            return {
                "id": str(g_row[0]),
                "tracking_ref": str(g_row[1]),
                "department_id": str(g_row[2]),
                "department_code": str(g_row[3]).upper(),
                "department_name": str(g_row[4]),
                "title": str(g_row[5] or ""),
                "public_summary": str(g_row[6] or ""),
                "status": str(g_row[7]),
                "priority": str(g_row[8] or "MEDIUM"),
                "broad_taluka": str(g_row[9]) if g_row[9] else None,
                "broad_locality": str(g_row[10]) if g_row[10] else None,
                "sla_due_at": g_row[11],
                "assigned_officer_id": str(g_row[12]) if g_row[12] else None,
                "version": int(g_row[13] or 1),
                "category_id": str(g_row[14]) if g_row[14] else None,
                "is_sensitive": bool(g_row[15]),
                "subcategory": str(g_row[16]) if g_row[16] else None,
                "policy_note": str(g_row[17]) if g_row[17] else None,
                "identity_hiding": bool(g_row[18]) if len(g_row) > 18 else False,
                "preferred_language": str(g_row[19] or "en") if len(g_row) > 19 else "en",
                "top_role": top_role,
            }

    def _build_shared_work_order_content(
        self,
        g: dict[str, Any],
        *,
        work_order_task_id: str,
        work_order_title: str | None,
        evidence_required: str,
    ) -> Any:
        """Build the single typed case-grounded `WorkOrderMessageContent` shared across channels."""
        from app.features.whatsapp.templates import build_work_order_content

        content = build_work_order_content(
            tracking_ref=g["tracking_ref"],
            work_order_id=work_order_task_id,
            department_code=g["department_code"],
            department_name=g["department_name"],
            priority=g["priority"],
            title=g["title"],
            public_summary=g.get("public_summary"),
            broad_taluka=g.get("broad_taluka"),
            broad_locality=g.get("broad_locality"),
            work_order_title=work_order_title,
            evidence_required=evidence_required,
            sla_due_at=g.get("sla_due_at"),
            lang=str(g.get("preferred_language") or "en"),
            is_sensitive=bool(g.get("is_sensitive", False)),
            identity_hiding=bool(g.get("identity_hiding", False)),
        )

        pin = g.get("service_pin")
        if pin and not (content.is_sensitive or content.identity_hiding):
            return content.model_copy(update={"allowed_location": content.allowed_location + "\n" + pin.label})
        return content

    def _mailbox_health(self, conn: Any, department_id: str) -> CoordinationMailboxHealthView:
        mode = (getattr(self._settings, "email_delivery_mode", "disabled") or "disabled").lower()
        notice = describe_email_delivery_mode(self._settings)
        mb = conn.execute(
            """
            SELECT id::text, email_address, status, last_sync_error
            FROM app.department_mailbox_connections
            WHERE department_id = %s::uuid
            ORDER BY CASE WHEN status = 'connected' THEN 0 ELSE 1 END, updated_at DESC
            LIMIT 1
            """,
            (department_id,),
        ).fetchone()
        if mb is None:
            return CoordinationMailboxHealthView(
                connected=False,
                status="not_configured",
                deliveryMode=mode,
                deliveryNotice=notice,
                canSendLive=False,
                disabledReason="No Gmail mailbox is connected for this department.",
            )
        mb_status = str(mb[2])
        connected = mb_status == "connected" and bool(mb[1])
        can_send = connected and mode in {"live", "sandbox"}
        disabled_reason: str | None = None
        if not connected:
            disabled_reason = f"Department mailbox status is '{mb_status}'."
        elif mode not in {"live", "sandbox"}:
            disabled_reason = (
                "EMAIL_DELIVERY_MODE is disabled; enable live or sandbox mode to send."
            )
        return CoordinationMailboxHealthView(
            connected=connected,
            mailboxId=str(mb[0]),
            emailAddress=str(mb[1]) if mb[1] else None,
            status=mb_status,
            lastSyncError=str(mb[3]) if mb[3] else None,
            deliveryMode=mode,
            deliveryNotice=notice,
            canSendLive=can_send,
            disabledReason=disabled_reason,
        )

    def _load_active_contacts(self, conn: Any, department_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT id::text, document_version_id::text, sheet_name, row_number,
                   full_name, email, designation, field_team, responsibilities,
                   jurisdiction_label, zone_or_ward, extra_attributes,
                   email_valid, whatsapp_phone, whatsapp_phone_valid,
                   allowed_channels, preferred_channel, whatsapp_opt_in_status
            FROM app.field_contacts
            WHERE department_id = %s::uuid
              AND is_active = true
              AND (email_valid = true OR whatsapp_phone_valid = true)
            ORDER BY row_number ASC
            """,
            (department_id,),
        ).fetchall()
        keys = (
            "id",
            "document_version_id",
            "sheet_name",
            "row_number",
            "full_name",
            "email",
            "designation",
            "field_team",
            "responsibilities",
            "jurisdiction_label",
            "zone_or_ward",
            "extra_attributes",
            "email_valid",
            "whatsapp_phone",
            "whatsapp_phone_valid",
            "allowed_channels",
            "preferred_channel",
            "whatsapp_opt_in_status",
        )
        return [dict(zip(keys, r, strict=True)) for r in rows]

    def get_coordination_snapshot(
        self, actor: AuthenticatedCitizen, case_id: str
    ) -> V4CoordinationSnapshot:
        g = self._authorize_staff_case(actor, case_id, require_write=True)
        gid = g["id"]
        dept_id = g["department_id"]
        now = datetime.now(UTC)

        with open_backend_service_transaction(self._settings) as conn:
            t_row = conn.execute(
                """
                SELECT status, epoch, checkpoint_cursor, created_at,
                       checkpoint_payload ? 'autonomous_policy_version', checkpoint_payload->>'blocker_summary'
                FROM app.v4_workflow_threads
                WHERE grievance_id = %s::uuid OR case_id = %s
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (gid, gid),
            ).fetchone()
            cur_epoch = int(t_row[1]) if t_row else 1
            wo_row = conn.execute(
                """
                SELECT task_id, status, task_revision, responsible_party_id, due_at,
                       title, officer_reviewed, owning_officer_id::text, blocker_reasons
                FROM app.v4_work_order_tasks
                WHERE case_id = %s
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (gid,),
            ).fetchone()
            g["service_pin"] = service_pin(conn, gid)
            selected_contact_id = str(wo_row[3]) if (wo_row and wo_row[3]) else None

            raw_contacts = self._load_active_contacts(conn, dept_id)
            active_wa_windows: set[str] = set()
            if raw_contacts:
                from_addr = (
                    (self._settings.meta_whatsapp_phone_number_id or "").strip()
                    if self._settings.whatsapp_provider == "meta_cloud"
                    else (self._settings.twilio_whatsapp_sender or "").strip()
                )
                try:
                    w_rows = conn.execute(
                        """
                        SELECT recipient_address
                        FROM app.whatsapp_service_windows
                        WHERE expires_at > now()
                          AND opt_out_status <> 'opted_out'
                          AND (%s = '' OR from_address = %s)
                        """,
                        (from_addr, from_addr),
                    ).fetchall()
                    active_wa_windows = {str(r[0]) for r in w_rows if r and r[0]}
                except Exception:
                    active_wa_windows = set()
            wa_tpl_ready = bool(
                (self._settings.meta_whatsapp_template_contractor_name or "").strip()
                if self._settings.whatsapp_provider == "meta_cloud"
                else (self._settings.twilio_whatsapp_template_contractor_sid or "").strip()
            )
            match_status, match_note, ranked_contacts = rank_directory_contacts(
                raw_contacts,
                title=g["title"],
                summary=g["public_summary"],
                taluka=g["broad_taluka"],
                locality=g["broad_locality"],
                priority=g["priority"],
                selected_contact_id=selected_contact_id,
                active_whatsapp_windows=active_wa_windows,
                whatsapp_enabled=bool(self._settings.whatsapp_enabled),
                whatsapp_send_enabled=bool(self._settings.whatsapp_send_enabled),
                whatsapp_contractor_template_ready=wa_tpl_ready,
            )
            mailbox = self._mailbox_health(conn, dept_id)

            att_rows = conn.execute(
                """
                SELECT id::text, original_filename,
                       COALESCE(verified_mime_type, declared_mime_type, 'application/octet-stream'),
                       file_size_bytes, scan_status
                FROM app.grievance_attachments
                WHERE grievance_id = %s::uuid AND deleted_at IS NULL
                ORDER BY created_at ASC
                LIMIT 20
                """,
                (gid,),
            ).fetchall()
            citizen_attachments = [
                CoordinationAttachmentView(
                    id=str(r[0]),
                    filename=str(r[1]),
                    mimeType=str(r[2]),
                    sizeBytes=int(r[3] or 0),
                    scanStatus=str(r[4]),
                )
                for r in att_rows
            ]

            draft_rows = conn.execute(
                """
                SELECT o.id::text, c.id::text, o.send_status, o.recipient_email,
                       o.subject, o.body_text, o.rfc822_message_id,
                       o.provider_message_id, o.provider_thread_id,
                       o.error_detail, o.sent_at, o.created_at, o.updated_at,
                       c.interpretation_summary
                FROM app.department_email_outbound o
                LEFT JOIN app.field_work_communications c ON c.outbound_email_id = o.id
                WHERE o.grievance_id = %s::uuid
                ORDER BY o.updated_at DESC
                LIMIT 20
                """,
                (gid,),
            ).fetchall()
            contacts_by_id = {c.contactId: c for c in ranked_contacts}
            drafts: list[CoordinationDraftView] = []
            for dr in draft_rows:
                meta_txt = str(dr[13] or "")
                c_id_found: str | None = None
                c_name: str | None = None
                c_desig: str | None = None
                d_source: str | None = None
                if meta_txt.startswith("{"):
                    try:
                        parsed = json.loads(meta_txt)
                        c_id_found = parsed.get("contact_id")
                        c_name = parsed.get("contact_name")
                        c_desig = parsed.get("contact_designation")
                        d_source = parsed.get("draft_source")
                    except Exception:
                        pass
                if c_id_found and c_id_found in contacts_by_id and not c_name:
                    c_name = contacts_by_id[c_id_found].fullName
                    c_desig = contacts_by_id[c_id_found].designation
                drafts.append(
                    CoordinationDraftView(
                        outboundEmailId=str(dr[0]),
                        commId=str(dr[1]) if dr[1] else None,
                        sendStatus=str(dr[2]),
                        recipientEmail=str(dr[3]),
                        recipientName=c_name,
                        recipientDesignation=c_desig,
                        contactId=c_id_found,
                        subject=str(dr[4]),
                        bodyText=str(dr[5]),
                        rfc822MessageId=str(dr[6]),
                        providerMessageId=str(dr[7]) if dr[7] else None,
                        providerThreadId=str(dr[8]) if dr[8] else None,
                        draftSource=d_source or "structured_case_template",
                        errorDetail=str(dr[9]) if dr[9] else None,
                        sentAtIso=dr[10].isoformat() if dr[10] else None,
                        createdAtIso=dr[11].isoformat(),
                        updatedAtIso=dr[12].isoformat(),
                    )
                )

            disp_rows = conn.execute(
                """
                SELECT id::text, work_order_id, responsible_party_id, recipient_email,
                       contact_version, send_mode, send_status, rfc822_message_id,
                       provider_message_id, provider_thread_id, ack_due_at,
                       commitment_due_at, reminder_count, max_reminders, created_at
                FROM app.v4_dispatch_records
                WHERE case_id = %s
                ORDER BY created_at DESC
                LIMIT 20
                """,
                (gid,),
            ).fetchall()
            dispatches = [
                CoordinationDispatchView(
                    dispatchId=str(r[0]),
                    workOrderId=str(r[1]),
                    responsiblePartyId=str(r[2]),
                    recipientEmail=str(r[3]),
                    contactVersion=str(r[4]),
                    sendMode=str(r[5]),
                    sendStatus=str(r[6]),
                    rfc822MessageId=str(r[7]),
                    providerMessageId=str(r[8]) if r[8] else None,
                    providerThreadId=str(r[9]) if r[9] else None,
                    ackDueIso=r[10].isoformat() if r[10] else None,
                    commitmentDueIso=r[11].isoformat() if r[11] else None,
                    createdAtIso=r[14].isoformat(),
                )
                for r in disp_rows
            ]

            comm_rows = conn.execute(
                """
                SELECT id::text, direction, delivery_status, sender_email, recipient_email,
                       subject, body_text, interpretation, interpretation_summary,
                       quarantine_reason, provider_thread_id, rfc822_message_id,
                       in_reply_to, attachments_json, sent_at, created_at,
                       channel, provider, sender_address, recipient_address, received_at
                FROM app.field_work_communications
                WHERE grievance_id = %s::uuid
                ORDER BY created_at DESC
                LIMIT 40
                """,
                (gid,),
            ).fetchall()
            communications: list[CoordinationCommunicationView] = []
            for cr in comm_rows:
                raw_atts = cr[13]
                att_list = (
                    json.loads(raw_atts)
                    if isinstance(raw_atts, str)
                    else (raw_atts if isinstance(raw_atts, list) else [])
                )
                raw_summary = str(cr[8] or "") if cr[8] else None
                parsed_meta: dict[str, Any] = {}
                display_summary = raw_summary
                if raw_summary and raw_summary.startswith("{"):
                    try:
                        obj = json.loads(raw_summary)
                        if isinstance(obj, dict):
                            parsed_meta = obj
                            display_summary = str(obj.get("summary") or "") or raw_summary
                    except Exception:
                        parsed_meta = {}
                raw_meta_intent = (
                    str(parsed_meta.get("semantic_intent"))
                    if parsed_meta.get("semantic_intent")
                    else None
                )
                raw_meta_effect = (
                    str(parsed_meta.get("effect_mode"))
                    if parsed_meta.get("effect_mode")
                    else None
                )
                raw_meta_disp = (
                    str(parsed_meta.get("disposition_reason"))
                    if parsed_meta.get("disposition_reason")
                    else None
                )
                raw_meta_basis = (
                    str(parsed_meta.get("match_basis"))
                    if parsed_meta.get("match_basis")
                    else None
                )
                raw_meta_src = (
                    str(parsed_meta.get("assessment_source"))
                    if parsed_meta.get("assessment_source")
                    else None
                )
                claims_comp = bool(parsed_meta.get("claims_completion", False))
                has_comp_proof = bool(parsed_meta.get("has_completion_proof", False))
                is_in = str(cr[1]) in {"inbound", "quarantined"}
                badge_label, badge_tone, auth_failed = (
                    resolve_reply_badge(
                        interpretation=str(cr[7]) if cr[7] else None,
                        quarantine_reason=str(cr[9]) if cr[9] else None,
                        semantic_intent=raw_meta_intent,
                        effect_mode=raw_meta_effect,
                        disposition_reason=raw_meta_disp,
                        claims_completion=claims_comp,
                        has_completion_proof=has_comp_proof,
                        assessment_source=raw_meta_src,
                    )
                    if is_in
                    else (None, None, False)
                )
                grounded_eta = (
                    extract_grounded_eta_hint(
                        str(cr[6] or ""),
                        str(parsed_meta.get("eta_hint")) if parsed_meta.get("eta_hint") else None,
                        effect_mode=raw_meta_effect,
                    )
                    if str(cr[1]) == "inbound"
                    else None
                )
                from app.features.whatsapp.signature import mask_e164

                row_channel: Literal["email", "whatsapp"] = (
                    "whatsapp" if str(cr[16] or "email") == "whatsapp" else "email"
                )
                row_provider = str(cr[17] or ("gmail" if row_channel == "email" else "whatsapp"))
                raw_counterparty = (
                    str(cr[19] or cr[4] or "")
                    if str(cr[1]) == "outbound"
                    else str(cr[18] or cr[3] or "")
                )
                masked_cp = (
                    mask_e164(raw_counterparty)
                    if row_channel == "whatsapp" and raw_counterparty
                    else (raw_counterparty or None)
                )
                communications.append(
                    CoordinationCommunicationView(
                        commId=str(cr[0]),
                        channel=row_channel,
                        providerLabel=(
                            "Meta Cloud"
                            if row_channel == "whatsapp"
                            and (
                                parsed_meta.get("whatsapp_provider") == "meta_cloud"
                                or "[meta_cloud]" in (display_summary or "")
                            )
                            else row_provider
                        ),
                        maskedCounterparty=masked_cp,
                        direction=str(cr[1]),
                        deliveryStatus=str(cr[2]),
                        senderEmail=str(cr[3]) if cr[3] else None,
                        recipientEmail=str(cr[4]) if cr[4] else None,
                        subject=str(cr[5] or ""),
                        bodyText=str(cr[6] or ""),
                        interpretation=str(cr[7]) if cr[7] else None,
                        interpretationSummary=display_summary,
                        semanticIntent=raw_meta_intent,
                        effectMode=raw_meta_effect,
                        dispositionReason=raw_meta_disp,
                        matchBasis=raw_meta_basis,
                        senderAuthFailed=auth_failed,
                        displayBadge=badge_label,
                        displayTone=badge_tone,
                        etaHint=grounded_eta,
                        assessmentSource=raw_meta_src,
                        assessmentModel=(
                            str(parsed_meta.get("model")) if parsed_meta.get("model") else None
                        ),
                        recommendedNextAction=(
                            str(parsed_meta.get("recommended_next_action"))
                            if parsed_meta.get("recommended_next_action")
                            else None
                        ),
                        claimsCompletion=bool(parsed_meta.get("claims_completion", False)),
                        hasCompletionProof=bool(parsed_meta.get("has_completion_proof", False)),
                        rubricVersion=(
                            str(parsed_meta.get("rubric_version"))
                            if parsed_meta.get("rubric_version")
                            else None
                        ),
                        evidenceProfile=(
                            str(parsed_meta.get("evidence_profile"))
                            if parsed_meta.get("evidence_profile")
                            else None
                        ),
                        photoRequired=(
                            bool(parsed_meta.get("photo_required"))
                            if "photo_required" in parsed_meta
                            else None
                        ),
                        evidenceAdequacy=(
                            str(parsed_meta.get("evidence_adequacy"))
                            if parsed_meta.get("evidence_adequacy")
                            else None
                        ),
                        attachmentDetails=[
                            CoordinationAttachmentDetailView(
                                filename=str(ad.get("filename") or "attachment"),
                                mimeType=str(ad.get("mime_type")) if ad.get("mime_type") else None,
                                sizeBytes=int(ad.get("size_bytes") or 0),
                                validationStatus=str(ad.get("validation_status") or "REJECTED"),
                                evidenceKind=str(ad.get("evidence_kind") or "other"),
                                sha256Prefix=(
                                    str(ad.get("sha256_prefix"))
                                    if ad.get("sha256_prefix")
                                    else None
                                ),
                                exifStripped=bool(ad.get("exif_stripped", False)),
                                rejectionReason=(
                                    str(ad.get("rejection_reason"))
                                    if ad.get("rejection_reason")
                                    else None
                                ),
                            )
                            for ad in (parsed_meta.get("attachment_details") or [])
                            if isinstance(ad, dict)
                        ],
                        receivedAtIso=(
                            cr[20].isoformat()
                            if len(cr) > 20 and cr[20]
                            else (
                                str(parsed_meta.get("received_at_iso"))
                                if parsed_meta.get("received_at_iso")
                                else None
                            )
                        ),
                        quarantineReason=str(cr[9]) if cr[9] else None,
                        providerThreadId=str(cr[10]) if cr[10] else None,
                        rfc822MessageId=str(cr[11]) if cr[11] else None,
                        inReplyTo=str(cr[12]) if cr[12] else None,
                        attachments=[str(x) for x in att_list],
                        sentAtIso=cr[14].isoformat() if cr[14] else None,
                        createdAtIso=cr[15].isoformat(),
                    )
                )

            # Merge outbound/queued/blocked WhatsApp dispatches into unified chronological history.
            try:
                from app.features.whatsapp.signature import mask_e164

                wa_rows = conn.execute(
                    """
                    SELECT id::text, flow_kind, provider, status, recipient_address,
                           body_text, provider_message_sid, provider_error_code,
                           sent_at, delivered_at, read_at, created_at
                    FROM app.whatsapp_dispatches
                    WHERE grievance_id = %s::uuid
                    ORDER BY created_at DESC
                    LIMIT 25
                    """,
                    (gid,),
                ).fetchall()
                for wr in wa_rows:
                    w_status = str(wr[3] or "QUEUED").upper()
                    mapped_deliv = "SENT" if w_status in {"SENT", "DELIVERED", "READ"} else w_status
                    communications.append(
                        CoordinationCommunicationView(
                            commId=f"wa-disp-{wr[0]}",
                            channel="whatsapp",
                            providerLabel="Meta Cloud" if str(wr[2]) == "meta_cloud" else str(wr[2]),
                            maskedCounterparty=mask_e164(wr[4]),
                            direction="outbound",
                            deliveryStatus=mapped_deliv,
                            subject=f"WhatsApp {str(wr[1] or 'dispatch').replace('_', ' ')} ({w_status})",
                            bodyText=str(wr[5] or ""),
                            interpretationSummary=(
                                f"Blocked: {wr[7]}" if wr[7] else f"WhatsApp status: {w_status}"
                            ),
                            providerThreadId=str(wr[6]) if wr[6] else None,
                            sentAtIso=wr[8].isoformat() if wr[8] else None,
                            createdAtIso=wr[11].isoformat(),
                        )
                    )
            except Exception:
                pass

            c_row = conn.execute(
                """
                SELECT c.cycle_id, c.status, c.evidence_version, c.citizen_due_at,
                       c.official_sla_due_at,
                       (SELECT count(*) FROM app.v4_consultation_replies r
                        WHERE r.cycle_id = c.cycle_id AND r.epoch = c.epoch)
                FROM app.v4_consultation_cycles c
                WHERE c.grievance_id = %s::uuid AND c.epoch = %s
                ORDER BY CASE WHEN c.status = 'ACTIVE' THEN 0 ELSE 1 END, c.created_at DESC
                LIMIT 1
                """,
                (gid, cur_epoch),
            ).fetchone()
            cur_cycle_id = str(c_row[0]) if c_row else None

            p_row = conn.execute(
                """
                SELECT p.package_id, p.version, p.requires_photo, p.no_photo_intake_note,
                       p.consultation_due_at,
                       (SELECT count(*) FROM app.v4_proof_evidence e
                        WHERE e.package_id = p.package_id AND e.package_version = p.version),
                       (SELECT count(*) FROM app.v4_proof_evidence e
                        WHERE e.package_id = p.package_id
                          AND e.package_version = p.version
                          AND e.upload_state = 'FINALIZED'
                          AND COALESCE(e.flagged_reuse, false) = false
                          AND (%s::text IS NULL OR e.cycle_id IS NULL OR e.cycle_id = %s))
                FROM app.v4_proof_packages p
                WHERE p.case_id = %s::uuid
                  AND (%s::text IS NULL OR p.cycle_id IS NULL OR p.cycle_id = %s)
                ORDER BY p.version DESC, p.created_at DESC
                LIMIT 1
                """,
                (cur_cycle_id, cur_cycle_id, gid, cur_cycle_id, cur_cycle_id),
            ).fetchone()
            proof_summary = (
                CoordinationProofSummaryView(
                    packageId=str(p_row[0]),
                    version=int(p_row[1]),
                    requiresPhoto=bool(p_row[2]),
                    noPhotoNote=str(p_row[3]) if p_row[3] else None,
                    evidenceCount=int(p_row[5] or 0),
                    finalizedEvidenceCount=int(p_row[6] or 0),
                    consultationDueIso=p_row[4].isoformat() if p_row[4] else None,
                )
                if p_row
                else None
            )
            consult_summary: CoordinationConsultationSummaryView | None = None
            eff_outcome: str | None = None
            has_late_or_conflict = False
            if c_row:
                lr = conn.execute(
                    """
                    SELECT outcome, note, server_received_at
                    FROM app.v4_consultation_replies
                    WHERE cycle_id = %s AND epoch = %s
                      AND is_effective = true AND is_late = false
                    ORDER BY server_received_at DESC
                    LIMIT 1
                    """,
                    (str(c_row[0]), cur_epoch),
                ).fetchone()
                if lr:
                    eff_outcome = str(lr[0]).lower()
                any_conflict = conn.execute(
                    """
                    SELECT 1
                    FROM app.v4_consultation_replies
                    WHERE cycle_id = %s AND epoch = %s
                      AND (is_late = true OR (is_effective = true AND outcome IN ('partial', 'unresolved', 'unsure')))
                    LIMIT 1
                    """,
                    (str(c_row[0]), cur_epoch),
                ).fetchone()
                has_late_or_conflict = any_conflict is not None
                wr = conn.execute(
                    """
                    SELECT wake_at
                    FROM app.v4_workflow_waits
                    WHERE cycle_id = %s AND status = 'WAITING'
                    ORDER BY wake_at ASC
                    LIMIT 1
                    """,
                    (str(c_row[0]),),
                ).fetchone()
                consumed_wr = conn.execute(
                    """
                    SELECT 1
                    FROM app.v4_workflow_waits
                    WHERE cycle_id = %s AND status IN ('WOKEN_BY_EVENT', 'WOKEN_BY_TIMER')
                    LIMIT 1
                    """,
                    (str(c_row[0]),),
                ).fetchone()
                wait_state = _resolve_consultation_wait_state(
                    cycle_status=str(c_row[1]),
                    has_effective_timely_reply=(lr is not None),
                    active_wait_exists=(wr is not None),
                    consumed_wait_exists=(consumed_wr is not None),
                )
                consult_summary = CoordinationConsultationSummaryView(
                    cycleId=str(c_row[0]),
                    status=str(c_row[1]),
                    evidenceVersion=int(c_row[2]),
                    citizenDueIso=c_row[3].isoformat(),
                    officialSlaDueIso=c_row[4].isoformat(),
                    replyCount=int(c_row[5] or 0),
                    latestOutcome=eff_outcome,
                    latestNote=str(lr[1]) if (lr and lr[1]) else None,
                    latestReceivedAtIso=lr[2].isoformat() if lr else None,
                    waitActive=(wait_state == "pending_response"),
                    waitWakeAtIso=(wr[0].isoformat() if (wr and wr[0]) else None),
                    waitState=wait_state,
                )

            from app.features.v4_workspace.evidence_verification import (
                load_unified_case_evidence_items,
            )
            from app.features.v4_workspace.reply_lifecycle import resolve_case_evidence_policy

            raw_pol = resolve_case_evidence_policy(
                department_code=g["department_code"],
                category_id=g.get("category_id"),
                subcategory=g.get("subcategory"),
                case_title=g["title"],
                policy_note=g.get("policy_note"),
            )
            latest_pkg_ver = int(p_row[1]) if p_row else None
            evidence_items = load_unified_case_evidence_items(
                conn,
                case_id=gid,
                cur_epoch=cur_epoch,
                cur_cycle_id=cur_cycle_id,
                latest_package_version=latest_pkg_ver,
                photo_required=bool(raw_pol.photo_required),
                is_sensitive=bool(g.get("is_sensitive", False)),
            )
            verified_proof_count = sum(
                1
                for ei in evidence_items
                if ei.sourceKind == "v4_proof_evidence" and ei.countsTowardClosure
            )
            adequate_inbound_count = sum(
                1
                for ei in evidence_items
                if ei.sourceKind == "inbound_email_attachment" and ei.countsTowardClosure
            )

            ack_due = disp_rows[0][10] if disp_rows else None
            comm_due = disp_rows[0][11] if disp_rows else (wo_row[4] if wo_row else None)
            has_inbound_reply = any(c.direction == "inbound" for c in communications)
            timers = CoordinationTimersView(
                officialSlaDueIso=g["sla_due_at"].isoformat() if g["sla_due_at"] else None,
                acknowledgementDueIso=ack_due.isoformat() if ack_due else None,
                committedCompletionIso=comm_due.isoformat() if comm_due else None,
                citizenVerificationDueIso=c_row[3].isoformat() if c_row else None,
                reminderCount=int(disp_rows[0][12]) if disp_rows else 0,
                maxReminders=int(disp_rows[0][13]) if disp_rows else 2,
                ackOverdue=bool(ack_due and not has_inbound_reply and now > ack_due),
                commitmentOverdue=bool(
                    comm_due and g["status"] not in {"RESOLVED", "CLOSED"} and now > comm_due
                ),
            )

        # Compute honest next required action
        if g["status"] in {"RESOLVED", "CLOSED"}:
            next_req = f"Grievance is {g['status']}."
        elif t_row and t_row[2] == "a06:WORK_ORDER_APPROVED":
            next_req = "Inspection approved. The department agent will select a verified worker and coordinate delivery."
        elif t_row and t_row[2] == "a07:DISPATCH_BLOCKED":
            blocker = t_row[5] if len(t_row) > 5 else None
            next_req = {
                "NO_LIVE_CHANNEL": "No available delivery channel. Check the mailbox and worker contact preferences.",
                "HUMAN_REVIEW_REQUIRED": "Policy or staffing requires a manual review before contacting a worker.",
                "STALE_VERSION": "The grievance changed after approval. Review the updated case.",
                "TASK_NOT_READY": "Check the current work order and existing deliveries before retrying.",
            }.get(blocker, "Delivery could not be confirmed. Check communications before retrying.")
        elif drafts and drafts[0].sendStatus in {"DRAFT", "PENDING_APPROVAL"}:
            next_req = (
                "Review the formal email draft and click Approve & Send to dispatch via Gmail."
                if mailbox.canSendLive
                else f"Draft ready; sending gated ({mailbox.disabledReason})."
            )
        elif dispatches and not has_inbound_reply and not proof_summary:
            next_req = (
                "Waiting for field team reply — click Sync Replies to check Gmail, "
                "or submit internal field proof."
            )
        elif proof_summary and not consult_summary:
            next_req = "Start citizen verification or record final officer decision."
        elif consult_summary and consult_summary.replyCount == 0:
            next_req = "Awaiting citizen verification response (silence does not close the case)."
        elif wo_row and str(wo_row[1]) in {"PLANNED", "REWORK_REQUIRED"}:
            next_req = "Approve the inspection or request changes."
        elif wo_row and str(wo_row[1]) == "APPROVED_FOR_DISPATCH" and not drafts:
            next_req = "Select a matched directory contact and generate a coordination email draft."
        else:
            next_req = "Review case details and choose the next coordination action."

        from app.features.v4_workspace.reply_lifecycle import resolve_case_evidence_policy

        raw_pol = resolve_case_evidence_policy(
            department_code=g["department_code"],
            category_id=g.get("category_id"),
            subcategory=g.get("subcategory"),
            case_title=g["title"],
            policy_note=g.get("policy_note"),
        )
        evidence_policy = CoordinationEvidencePolicyView(
            rubricVersion=raw_pol.rubric_version,
            evidenceProfile=raw_pol.evidence_profile,
            photoRequired=bool(raw_pol.photo_required),
            isSensitive=bool(g.get("is_sensitive", False)),
            acceptableProofTypes=list(raw_pol.acceptable_proof_types),
            missingProofGuidance=raw_pol.missing_proof_guidance,
            policyNote=raw_pol.policy_note,
        )

        resolution_gate = evaluate_final_resolution_gate(
            official_status=g["status"],
            photo_required=bool(raw_pol.photo_required),
            is_sensitive=bool(g.get("is_sensitive", False)),
            rubric_version=raw_pol.rubric_version,
            current_epoch=cur_epoch,
            current_cycle_id=consult_summary.cycleId if consult_summary else None,
            current_cycle_status=consult_summary.status if consult_summary else None,
            effective_citizen_outcome=eff_outcome,
            has_late_or_conflicting_reply=has_late_or_conflict,
            finalized_evidence_count=verified_proof_count,
            adequate_inbound_evidence_count=adequate_inbound_count,
            requires_citizen_feedback=bool(t_row and len(t_row) > 4 and t_row[4]),
            proof_package_id=proof_summary.packageId if proof_summary else None,
            proof_package_version=proof_summary.version if proof_summary else None,
            top_role=g.get("top_role", "officer"),
        )

        raw_blockers = wo_row[8] if (wo_row and len(wo_row) > 8) else None
        wo_blockers = (
            [str(b) for b in (json.loads(raw_blockers) if isinstance(raw_blockers, str) else raw_blockers)]
            if raw_blockers
            else []
        )

        from app.features.whatsapp.templates import render_contractor_whatsapp_message

        wo_content_preview = self._build_shared_work_order_content(
            g,
            work_order_task_id=(str(wo_row[0]) if wo_row else f"wo-{g['tracking_ref']}"),
            work_order_title=(str(wo_row[5]) if (wo_row and wo_row[5]) else None),
            evidence_required=raw_pol.missing_proof_guidance,
        )
        wa_preview_text = render_contractor_whatsapp_message(wo_content_preview)

        return V4CoordinationSnapshot(
            caseId=gid,
            trackingRef=g["tracking_ref"],
            officialStatus=g["status"],
            departmentCode=g["department_code"],
            departmentId=dept_id,
            workOrderTaskId=str(wo_row[0]) if wo_row else None,
            workOrderTitle=str(wo_row[5]) if (wo_row and wo_row[5]) else None,
            workOrderStatus=str(wo_row[1]) if wo_row else None,
            workOrderRevision=int(wo_row[2] or 1) if wo_row else 1,
            workOrderOfficerReviewed=bool(wo_row[6]) if wo_row else False,
            workOrderOwningOfficerId=str(wo_row[7]) if (wo_row and wo_row[7]) else None,
            workOrderBlockerReasons=wo_blockers,
            epoch=cur_epoch,
            threadStatus=str(t_row[0]) if t_row else None,
            checkpointCursor=str(t_row[2]) if t_row else None,
            selectedContactId=selected_contact_id,
            contactMatchStatus=match_status,
            contactMatchNote=match_note,
            contacts=ranked_contacts,
            mailbox=mailbox,
            citizenAttachments=citizen_attachments,
            drafts=drafts,
            dispatches=dispatches,
            communications=communications,
            timers=timers,
            evidencePolicy=evidence_policy,
            resolutionGate=resolution_gate,
            evidenceItems=[ei.model_dump() for ei in evidence_items],
            proofSummary=proof_summary,
            consultationSummary=consult_summary,
            whatsappPreviewText=wa_preview_text,
            whatsappPreviewLang=wo_content_preview.lang,
            nextRequiredAction=next_req,
        )

    def generate_or_save_draft(
        self,
        actor: AuthenticatedCitizen,
        case_id: str,
        req: CreateCoordinationDraftRequest,
    ) -> CoordinationDraftView:
        """Create or update a persisted editable coordination draft. NEVER auto-sends."""
        g = self._authorize_staff_case(actor, case_id, require_write=True)
        gid = g["id"]
        dept_id = g["department_id"]

        with open_backend_service_transaction(self._settings) as conn:
            mailbox = self._mailbox_health(conn, dept_id)
            if not mailbox.mailboxId:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Connect a department Gmail mailbox before generating email drafts.",
                )

            raw_contacts = self._load_active_contacts(conn, dept_id)
            target_raw = next((r for r in raw_contacts if str(r["id"]) == req.contactDbId), None)
            if target_raw is None or not is_valid_email(target_raw.get("email")):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Selected contact is not an active valid-email directory contact for this department.",
                )
            _, _, ranked = rank_directory_contacts(
                raw_contacts,
                title=g["title"],
                summary=g["public_summary"],
                taluka=g["broad_taluka"],
                locality=g["broad_locality"],
                priority=g["priority"],
            )
            contact = next(c for c in ranked if c.dbId == req.contactDbId)

            wo_row = conn.execute(
                """
                SELECT id::text, task_id, status
                FROM app.v4_work_order_tasks
                WHERE case_id = %s
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (gid,),
            ).fetchone()
            wo_pk = str(wo_row[0]) if wo_row else None
            wo_task_id = str(wo_row[1]) if wo_row else None

            att_rows = conn.execute(
                """
                SELECT id::text, original_filename,
                       COALESCE(verified_mime_type, declared_mime_type, 'application/octet-stream'),
                       file_size_bytes, scan_status
                FROM app.grievance_attachments
                WHERE grievance_id = %s::uuid AND deleted_at IS NULL
                ORDER BY created_at ASC
                LIMIT 10
                """,
                (gid,),
            ).fetchall()
            citizen_atts = [
                CoordinationAttachmentView(
                    id=str(r[0]),
                    filename=str(r[1]),
                    mimeType=str(r[2]),
                    sizeBytes=int(r[3] or 0),
                    scanStatus=str(r[4]),
                )
                for r in att_rows
            ]

            default_subj, default_body = compose_coordination_draft(
                pin=service_pin(conn, gid),
                tracking_ref=g["tracking_ref"],
                title=g["title"],
                summary=g["public_summary"],
                department_name=g["department_name"],
                taluka=g["broad_taluka"],
                locality=g["broad_locality"],
                priority=g["priority"],
                sla_due_at=g["sla_due_at"],
                contact=contact,
                work_order_task_id=wo_task_id,
                citizen_attachments=citizen_atts,
            )
            subject = neutralize_csv_cell((req.subject or default_subj).strip())[:220]
            body_text = (req.bodyText or default_body).strip()[:8000]
            if len(subject) < 3 or len(body_text) < 10:
                raise HTTPException(
                    status_code=422, detail="Draft subject and body are required."
                )

            meta_json = json.dumps(
                {
                    "contact_id": contact.contactId,
                    "contact_name": contact.fullName,
                    "contact_designation": contact.designation,
                    "contact_field_team": contact.fieldTeam,
                    "match_reasons": contact.matchReasons,
                    "draft_source": "officer_edited"
                    if (req.subject or req.bodyText)
                    else "structured_case_template",
                    "contract_status": "coordination_contact_only",
                }
            )

            # Update existing unsent draft if requested
            if req.outboundEmailId:
                existing = conn.execute(
                    """
                    SELECT id::text, send_status, rfc822_message_id, created_at
                    FROM app.department_email_outbound
                    WHERE id = %s::uuid AND grievance_id = %s::uuid
                    FOR UPDATE
                    """,
                    (req.outboundEmailId, gid),
                ).fetchone()
                if existing is None:
                    raise HTTPException(status_code=404, detail="Draft not found for this case.")
                if str(existing[1]) in {"SENT", "RECONCILED_ALREADY_SENT", "SENDING"}:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Cannot edit an email already in status '{existing[1]}'.",
                    )
                up_o = conn.execute(
                    """
                    UPDATE app.department_email_outbound
                    SET recipient_email = %s,
                        subject = %s,
                        body_text = %s,
                        send_status = 'DRAFT',
                        error_code = NULL,
                        error_detail = NULL,
                        updated_at = now()
                    WHERE id = %s::uuid
                    RETURNING id::text, rfc822_message_id, created_at, updated_at
                    """,
                    (contact.email, subject, body_text, req.outboundEmailId),
                ).fetchone()
                up_c = conn.execute(
                    """
                    UPDATE app.field_work_communications
                    SET contact_document_version_id = %s::uuid,
                        contact_sheet = %s,
                        contact_row_number = %s,
                        recipient_email = %s,
                        subject = %s,
                        body_text = %s,
                        interpretation_summary = %s,
                        delivery_status = 'DRAFT',
                        updated_at = now()
                    WHERE outbound_email_id = %s::uuid
                    RETURNING id::text
                    """,
                    (
                        contact.documentVersionId,
                        str(target_raw["sheet_name"]),
                        contact.rowNumber,
                        contact.email,
                        subject,
                        body_text,
                        meta_json,
                        req.outboundEmailId,
                    ),
                ).fetchone()
                if wo_pk:
                    conn.execute(
                        """
                        UPDATE app.v4_work_order_tasks
                        SET responsible_party_id = %s, updated_at = now()
                        WHERE id = %s::uuid
                        """,
                        (contact.contactId, wo_pk),
                    )
                return CoordinationDraftView(
                    outboundEmailId=str(up_o[0]),
                    commId=str(up_c[0]) if up_c else None,
                    sendStatus="DRAFT",
                    recipientEmail=contact.email,
                    recipientName=contact.fullName,
                    recipientDesignation=contact.designation,
                    contactId=contact.contactId,
                    subject=subject,
                    bodyText=body_text,
                    rfc822MessageId=str(up_o[1]),
                    draftSource="officer_edited",
                    createdAtIso=up_o[2].isoformat(),
                    updatedAtIso=up_o[3].isoformat(),
                )

            # Create/reuse linked field_work_tasks row so FieldWorkTasksPanel stays in sync
            fwt_idem = f"v4-wo:{wo_task_id or gid}"
            prov = {
                "document_version_id": contact.documentVersionId,
                "sheet_name": str(target_raw["sheet_name"]),
                "row_number": contact.rowNumber,
                "contact_id": contact.contactId,
                "full_name": contact.fullName,
                "designation": contact.designation,
                "field_team": contact.fieldTeam,
                "match_reasons": contact.matchReasons,
            }
            fwt_row = conn.execute(
                """
                INSERT INTO app.field_work_tasks (
                    grievance_id, department_id, owner_user_id, owner_role,
                    workflow_state, priority, action_required, reason,
                    required_evidence, contact_id, contact_document_version_id,
                    contact_email_snapshot, contact_provenance_json,
                    idempotency_key, created_by
                ) VALUES (
                    %s::uuid, %s::uuid, %s::uuid, 'field_team',
                    'WAITING_APPROVAL', %s, %s, %s,
                    'Acknowledgement, ETA, and inspection/completion evidence',
                    %s::uuid, %s::uuid, %s, %s::jsonb,
                    %s, %s::uuid
                )
                ON CONFLICT (idempotency_key) DO UPDATE
                SET contact_id = EXCLUDED.contact_id,
                    contact_document_version_id = EXCLUDED.contact_document_version_id,
                    contact_email_snapshot = EXCLUDED.contact_email_snapshot,
                    contact_provenance_json = EXCLUDED.contact_provenance_json,
                    workflow_state = CASE
                        WHEN app.field_work_tasks.workflow_state IN ('COMPLETED','CANCELLED')
                        THEN app.field_work_tasks.workflow_state
                        ELSE 'WAITING_APPROVAL'
                    END,
                    updated_at = now()
                RETURNING id::text
                """,
                (
                    gid,
                    dept_id,
                    g["assigned_officer_id"],
                    g["priority"] if g["priority"] in {"LOW", "MEDIUM", "HIGH", "CRITICAL"} else "MEDIUM",
                    sanitize_safe_summary(f"Coordinate field inspection: {g['title']}", max_len=600),
                    sanitize_safe_summary("; ".join(contact.matchReasons), max_len=800),
                    contact.dbId,
                    contact.documentVersionId,
                    contact.email,
                    json.dumps(prov),
                    fwt_idem,
                    str(actor.user_id),
                ),
            ).fetchone()
            fwt_id = str(fwt_row[0])

            rfc822_id = generate_rfc822_message_id()
            out_row = conn.execute(
                """
                INSERT INTO app.department_email_outbound (
                    mailbox_connection_id, department_id, grievance_id,
                    recipient_email, subject, body_text, rfc822_message_id,
                    idempotency_key, send_status, created_by_user_id
                ) VALUES (
                    %s::uuid, %s::uuid, %s::uuid,
                    %s, %s, %s, %s,
                    %s, 'DRAFT', %s::uuid
                )
                RETURNING id::text, created_at, updated_at
                """,
                (
                    mailbox.mailboxId,
                    dept_id,
                    gid,
                    contact.email,
                    subject,
                    body_text,
                    rfc822_id,
                    f"v4-coord-{gid}-{uuid.uuid4().hex[:12]}",
                    str(actor.user_id),
                ),
            ).fetchone()
            outbound_id = str(out_row[0])

            comm_row = conn.execute(
                """
                INSERT INTO app.field_work_communications (
                    field_work_task_id, grievance_id, department_id,
                    direction, delivery_status, contact_document_version_id,
                    contact_sheet, contact_row_number, recipient_email,
                    subject, body_text, rfc822_message_id, outbound_email_id,
                    interpretation_summary, idempotency_key, created_by
                ) VALUES (
                    %s::uuid, %s::uuid, %s::uuid,
                    'outbound', 'DRAFT', %s::uuid,
                    %s, %s, %s,
                    %s, %s, %s, %s::uuid,
                    %s, %s, %s::uuid
                )
                RETURNING id::text
                """,
                (
                    fwt_id,
                    gid,
                    dept_id,
                    contact.documentVersionId,
                    str(target_raw["sheet_name"]),
                    contact.rowNumber,
                    contact.email,
                    subject,
                    body_text,
                    rfc822_id,
                    outbound_id,
                    meta_json,
                    f"fw-out-{outbound_id}",
                    str(actor.user_id),
                ),
            ).fetchone()
            comm_id = str(comm_row[0])

            if wo_pk:
                conn.execute(
                    """
                    UPDATE app.v4_work_order_tasks
                    SET responsible_party_id = %s, updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (contact.contactId, wo_pk),
                )
                conn.execute(
                    """
                    INSERT INTO app.v4_work_order_events (
                        work_order_task_pk, event_kind, actor_id, note, event_payload
                    ) VALUES (%s::uuid, 'dispatch.draft_prepared', %s, %s, %s::jsonb)
                    """,
                    (
                        wo_pk,
                        str(actor.user_id),
                        f"Editable coordination email draft prepared for {contact.fullName} ({contact.designation}).",
                        json.dumps(
                            {
                                "outbound_email_id": outbound_id,
                                "comm_id": comm_id,
                                "contact_id": contact.contactId,
                                "contact_version_id": contact.documentVersionId,
                                "match_reasons": contact.matchReasons,
                            }
                        ),
                    ),
                )

            return CoordinationDraftView(
                outboundEmailId=outbound_id,
                commId=comm_id,
                sendStatus="DRAFT",
                recipientEmail=contact.email,
                recipientName=contact.fullName,
                recipientDesignation=contact.designation,
                contactId=contact.contactId,
                subject=subject,
                bodyText=body_text,
                rfc822MessageId=rfc822_id,
                draftSource="officer_edited"
                if (req.subject or req.bodyText)
                else "structured_case_template",
                createdAtIso=out_row[1].isoformat(),
                updatedAtIso=out_row[2].isoformat(),
            )

    def _verify_active_contact_for_draft(
        self,
        conn: Any,
        *,
        department_id: str,
        recipient_email: str,
        contact_doc_ver_id: str | None,
        contact_sheet: str | None,
        contact_row_number: int | None,
        contact_id_hint: str | None,
    ) -> tuple[str, str]:
        """Verify the draft targets an active, valid-email directory contact in this department."""
        email_norm = (recipient_email or "").strip().lower()
        if not is_valid_email(email_norm):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Draft recipient email is invalid; select an active directory contact.",
            )
        if contact_doc_ver_id and contact_sheet is not None and contact_row_number is not None:
            row = conn.execute(
                """
                SELECT fc.id::text, fc.email, fc.is_active, fc.email_valid,
                       COALESCE(fc.extra_attributes->>'contact_id', ''), fc.document_version_id::text
                FROM app.field_contacts fc
                WHERE fc.department_id = %s::uuid
                  AND fc.document_version_id = %s::uuid
                  AND fc.sheet_name = %s
                  AND fc.row_number = %s
                LIMIT 1
                """,
                (department_id, contact_doc_ver_id, contact_sheet, int(contact_row_number)),
            ).fetchone()
            if row is None or not row[2] or not row[3]:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "The selected directory contact is no longer active or its directory "
                        "version was superseded. Select an active contact and save before sending."
                    ),
                )
            if str(row[1] or "").strip().lower() != email_norm:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "Draft recipient email no longer matches the active directory contact "
                        "entry. Review and re-save the draft before sending."
                    ),
                )
            resolved_contact_id = str(row[4] or contact_id_hint or f"ROW-{contact_row_number}")
            return resolved_contact_id, str(row[5])

        fallback = conn.execute(
            """
            SELECT COALESCE(fc.extra_attributes->>'contact_id', 'ROW-' || fc.row_number::text),
                   fc.document_version_id::text
            FROM app.field_contacts fc
            WHERE fc.department_id = %s::uuid
              AND fc.is_active = true
              AND fc.email_valid = true
              AND lower(fc.email) = %s
            ORDER BY fc.row_number ASC
            LIMIT 1
            """,
            (department_id, email_norm),
        ).fetchone()
        if fallback is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "No active valid-email directory contact matches this recipient email in "
                    "the case department."
                ),
            )
        return str(contact_id_hint or fallback[0]), str(fallback[1])

    def _persist_post_send_state(
        self,
        *,
        gid: str,
        dept_id: str,
        actor_user_id: UUID,
        outbound_email_id: str,
        comm_id: str,
        fwt_id: str | None,
        contact_id: str,
        contact_ver: str,
        recipient_email: str,
        rfc822_id: str,
        final_subject: str,
        final_body: str,
        send_mode: str,
        send_status: str,
        provider_message_id: str | None,
        provider_thread_id: str | None,
        error_code: str | None,
        error_detail: str | None,
        ack_due_at: datetime,
        commitment_due_at: datetime,
        officer_confirmation_note: str,
    ) -> tuple[str | None, str, str]:
        """Idempotently persist post-send receipts, work-order state & V4 wait transition."""
        send_ok = send_status in {"SENT", "RECONCILED_ALREADY_SENT"}
        thread_status = "WAITING"
        cursor = "a07:AWAITING_FIELD_RESPONSE" if send_ok else "a07:DISPATCH_FAILED"
        dispatch_id: str | None = None

        with open_backend_service_transaction(self._settings) as conn:
            if comm_id:
                conn.execute(
                    """
                    UPDATE app.field_work_communications
                    SET delivery_status = %s,
                        provider_message_id = COALESCE(%s, provider_message_id),
                        provider_thread_id = COALESCE(%s, provider_thread_id),
                        sent_at = CASE WHEN %s THEN COALESCE(sent_at, now()) ELSE sent_at END,
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (
                        "SENT" if send_ok else send_status,
                        provider_message_id,
                        provider_thread_id,
                        send_ok,
                        comm_id,
                    ),
                )
            if send_ok and fwt_id:
                conn.execute(
                    """
                    UPDATE app.field_work_tasks
                    SET workflow_state = CASE
                            WHEN workflow_state IN (
                                'READY_FOR_VERIFICATION', 'COMPLETED', 'CANCELLED'
                            ) THEN workflow_state
                            ELSE 'WAITING_FIELD_RESPONSE'
                        END,
                        provider_thread_id = COALESCE(%s, provider_thread_id),
                        due_at = COALESCE(due_at, %s),
                        reminder_next_at = CASE
                            WHEN workflow_state IN (
                                'READY_FOR_VERIFICATION', 'COMPLETED', 'CANCELLED'
                            ) THEN reminder_next_at
                            ELSE COALESCE(reminder_next_at, %s)
                        END,
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (provider_thread_id, commitment_due_at, ack_due_at, fwt_id),
                )

            t_row = conn.execute(
                """
                SELECT id::text, epoch, status, checkpoint_cursor, checkpoint_payload
                FROM app.v4_workflow_threads
                WHERE grievance_id = %s::uuid OR case_id = %s
                FOR UPDATE
                """,
                (gid, gid),
            ).fetchone()
            thread_epoch = int(t_row[1]) if t_row else 1

            wo_row = conn.execute(
                """
                SELECT id::text, task_id, incident_id, status, task_revision
                FROM app.v4_work_order_tasks
                WHERE case_id = %s
                ORDER BY updated_at DESC
                LIMIT 1
                FOR UPDATE
                """,
                (gid,),
            ).fetchone()
            wo_pk = str(wo_row[0]) if wo_row else None
            wo_task_id = str(wo_row[1]) if wo_row else f"wo-coord-{gid[:8]}"
            inc_id = str(wo_row[2]) if (wo_row and wo_row[2]) else None
            wo_status = str(wo_row[3]) if wo_row else ""
            wo_rev = int(wo_row[4]) if (wo_row and wo_row[4] is not None) else 1
            will_bump_wo = bool(
                send_ok
                and wo_pk
                and wo_status in {"PLANNED", "READY", "APPROVED_FOR_DISPATCH", "REWORK_REQUIRED"}
            )
            pinned_task_rev = (wo_rev + 1) if will_bump_wo else wo_rev

            digest = hashlib.sha256(
                f"{wo_task_id}|{recipient_email}|{contact_ver}|v1|{final_subject}|{final_body}".encode()
            ).hexdigest()
            dedup_key = f"disp:{gid}:{outbound_email_id}"
            if send_ok:
                # Explicitly supersede any prior dispatch for the same case/task before activating this one.
                conn.execute(
                    """
                    UPDATE app.v4_dispatch_records
                    SET is_superseded = true,
                        superseded_at = COALESCE(superseded_at, now()),
                        superseded_reason = COALESCE(superseded_reason, 'replaced_by_new_dispatch'),
                        updated_at = now()
                    WHERE case_id = %s
                      AND task_id = %s
                      AND dispatch_dedup_key <> %s
                      AND is_superseded = false
                    """,
                    (gid, wo_task_id, dedup_key),
                )
            d_row = conn.execute(
                """
                INSERT INTO app.v4_dispatch_records (
                    work_order_id, task_id, case_id, incident_id, department_id,
                    dispatch_dedup_key, responsible_party_id, recipient_email,
                    contact_version, message_version, message_digest,
                    send_mode, send_status, rfc822_message_id,
                    provider_message_id, provider_thread_id,
                    ack_due_at, commitment_due_at, error_code, error_detail,
                    pinned_epoch, pinned_task_revision
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s,
                    %s, 'v1', %s,
                    %s, %s, %s,
                    %s, %s,
                    %s, %s, %s, %s,
                    %s, %s
                )
                ON CONFLICT (dispatch_dedup_key) DO UPDATE
                SET send_status = EXCLUDED.send_status,
                    provider_message_id = COALESCE(
                        EXCLUDED.provider_message_id,
                        app.v4_dispatch_records.provider_message_id
                    ),
                    provider_thread_id = COALESCE(
                        EXCLUDED.provider_thread_id,
                        app.v4_dispatch_records.provider_thread_id
                    ),
                    ack_due_at = COALESCE(
                        app.v4_dispatch_records.ack_due_at,
                        EXCLUDED.ack_due_at
                    ),
                    commitment_due_at = COALESCE(
                        app.v4_dispatch_records.commitment_due_at,
                        EXCLUDED.commitment_due_at
                    ),
                    pinned_epoch = COALESCE(
                        app.v4_dispatch_records.pinned_epoch,
                        EXCLUDED.pinned_epoch
                    ),
                    pinned_task_revision = COALESCE(
                        app.v4_dispatch_records.pinned_task_revision,
                        EXCLUDED.pinned_task_revision
                    ),
                    error_code = EXCLUDED.error_code,
                    error_detail = EXCLUDED.error_detail,
                    updated_at = now()
                RETURNING id::text
                """,
                (
                    wo_task_id,
                    wo_task_id,
                    gid,
                    inc_id,
                    dept_id,
                    dedup_key,
                    contact_id,
                    recipient_email,
                    contact_ver,
                    digest,
                    send_mode,
                    send_status,
                    rfc822_id,
                    provider_message_id,
                    provider_thread_id,
                    ack_due_at if send_ok else None,
                    commitment_due_at if send_ok else None,
                    error_code,
                    error_detail,
                    thread_epoch,
                    pinned_task_rev,
                ),
            ).fetchone()
            dispatch_id = str(d_row[0]) if d_row else None

            if comm_id and dispatch_id:
                conn.execute(
                    """
                    UPDATE app.field_work_communications
                    SET dispatch_id = COALESCE(dispatch_id, %s::uuid),
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (dispatch_id, comm_id),
                )

            if send_ok and wo_pk:
                if will_bump_wo:
                    conn.execute(
                        """
                        UPDATE app.v4_work_order_tasks
                        SET status = 'DISPATCHED',
                            responsible_party_id = %s,
                            dispatch_dedup_key = %s,
                            task_revision = task_revision + 1,
                            updated_at = now()
                        WHERE id = %s::uuid
                        """,
                        (contact_id, dedup_key, wo_pk),
                    )
                existing_ev = conn.execute(
                    """
                    SELECT 1
                    FROM app.v4_work_order_events
                    WHERE work_order_task_pk = %s::uuid
                      AND event_kind = 'dispatch.sent'
                      AND event_payload->>'outbound_email_id' = %s
                    LIMIT 1
                    """,
                    (wo_pk, outbound_email_id),
                ).fetchone()
                if existing_ev is None:
                    conn.execute(
                        """
                        INSERT INTO app.v4_work_order_events (
                            work_order_task_pk, event_kind, actor_id, note, event_payload
                        ) VALUES (%s::uuid, 'dispatch.sent', %s, %s, %s::jsonb)
                        """,
                        (
                            wo_pk,
                            str(actor_user_id),
                            officer_confirmation_note.strip()
                            or (
                                f"Officer approved and dispatched email to "
                                f"{contact_id} ({recipient_email})."
                            ),
                            json.dumps(
                                {
                                    "dispatch_id": dispatch_id,
                                    "outbound_email_id": outbound_email_id,
                                    "provider_message_id": provider_message_id,
                                    "provider_thread_id": provider_thread_id,
                                    "send_mode": send_mode,
                                    "pinned_epoch": thread_epoch,
                                    "pinned_task_revision": pinned_task_rev,
                                    "ack_due_at": ack_due_at.isoformat(),
                                    "commitment_due_at": commitment_due_at.isoformat(),
                                }
                            ),
                        ),
                    )

            if send_ok and t_row:
                tid, epoch, cur_t_status, cur_cursor, raw_cp = (
                    str(t_row[0]),
                    int(t_row[1]),
                    str(t_row[2]),
                    str(t_row[3] or ""),
                    t_row[4],
                )
                # Do not rewind a thread that already progressed past dispatch
                if cur_cursor in {
                    "a07:AWAITING_FIELD_RESPONSE",
                    "a07:FIELD_TEAM_ACKNOWLEDGED",
                    "a07:REPLY_CLAIMS_COMPLETION",
                    "a07:REPLY_NEEDS_OFFICER_ACTION",
                    "a07:PROOF_READY_FOR_VERIFICATION",
                    "b05:AWAITING_CITIZEN_VERIFICATION",
                    "a08:OFFICER_RESOLVED",
                    "b07:ESCALATED_FOR_INDEPENDENT_REVIEW",
                }:
                    thread_status = cur_t_status
                    cursor = cur_cursor
                else:
                    cp = (
                        json.loads(raw_cp)
                        if isinstance(raw_cp, str)
                        else (dict(raw_cp) if raw_cp else {})
                    )
                    cp.update(
                        {
                            "dispatch_id": dispatch_id,
                            "provider_thread_id": provider_thread_id,
                            "responsible_party_id": contact_id,
                            "ack_due_at": ack_due_at.isoformat(),
                            "commitment_due_at": commitment_due_at.isoformat(),
                            "next_permitted_action": "SYNC_REPLIES_OR_SUBMIT_FIELD_PROOF",
                        }
                    )
                    # Scope cancellation strictly to this task's prior reply wait or initial dispatch-prep wait.
                    conn.execute(
                        """
                        UPDATE app.v4_workflow_waits
                        SET status = 'CANCELLED', woken_at = now()
                        WHERE thread_id = %s::uuid
                          AND status = 'WAITING'
                          AND pinned_epoch = %s
                          AND (
                              (resume_event_kind = 'FIELD_PROOF_OR_DISPATCH_RESULT' AND task_id IS NULL)
                              OR (resume_event_kind = 'contractor.reply_correlated' AND task_id = %s)
                          )
                        """,
                        (tid, epoch, wo_task_id),
                    )
                    conn.execute(
                        """
                        INSERT INTO app.v4_workflow_waits (
                            thread_id, case_id, incident_id, cycle_id,
                            task_id, dispatch_id,
                            wait_kind, resume_event_kind, pinned_epoch,
                            pinned_graph_revision, wake_at, status
                        ) VALUES (
                            %s::uuid, %s, %s, %s,
                            %s, %s::uuid,
                            'EVENT_OR_TIMER', 'contractor.reply_correlated', %s,
                            'v4-a07-dispatch-prep-v1', %s, 'WAITING'
                        )
                        """,
                        (
                            tid,
                            gid,
                            inc_id,
                            f"ack:{dispatch_id or wo_task_id}",
                            wo_task_id,
                            dispatch_id,
                            epoch,
                            ack_due_at,
                        ),
                    )
                    conn.execute(
                        """
                        UPDATE app.v4_workflow_threads
                        SET status = 'WAITING',
                            checkpoint_cursor = %s,
                            checkpoint_payload = %s::jsonb,
                            revision = revision + 1,
                            active_lease_owner = NULL,
                            lease_until = NULL,
                            updated_at = now()
                        WHERE id = %s::uuid
                        """,
                        (cursor, json.dumps(cp), tid),
                    )

        return dispatch_id, thread_status, cursor

    def _approve_and_send_whatsapp_only(
        self,
        actor: AuthenticatedCitizen,
        g: dict[str, Any],
        req: ApproveAndSendDraftRequest,
        *,
        now: datetime,
        ack_due_at: datetime,
        commitment_due_at: datetime,
    ) -> ApproveAndSendDraftResponse:
        """Canonical approved work-order dispatch via WhatsApp alone (no fake email receipt)."""
        from app.features.whatsapp.repository import enqueue_contractor_whatsapp_if_enabled_in_tx
        from app.features.whatsapp.service import is_recipient_allowlisted
        from app.features.whatsapp.signature import mask_e164

        gid = g["id"]
        dept_id = g["department_id"]
        if not req.contactDbId:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Select a department contact before dispatching via WhatsApp.",
            )
        if not (self._settings.whatsapp_enabled and self._settings.whatsapp_send_enabled):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="WhatsApp sending is currently disabled.",
            )
        from app.features.operations_intelligence.controls import is_channel_blocked
        from app.features.whatsapp.service import is_whatsapp_allowlisted_override_active
        from app.features.work_orders.policy_incident_adapter import (
            resolve_server_lab_mock_mode,
            verify_policy_version_against_active_pointer,
        )

        if resolve_server_lab_mock_mode(self._settings) and not is_whatsapp_allowlisted_override_active(self._settings):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Strict lab mode blocks live WhatsApp dispatch.",
            )
        wa_paused, wa_pause_code = is_channel_blocked(self._settings, "WHATSAPP")
        if wa_paused:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"WhatsApp dispatch is paused ({wa_pause_code or 'CHANNEL_PAUSED'}).",
            )

        with open_backend_service_transaction(self._settings) as conn:
            authoritative_policy_ver, pol_err = verify_policy_version_against_active_pointer(
                conn, expected_policy_version=None
            )
            if pol_err is not None or not authoritative_policy_ver:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Active DB policy snapshot required before dispatch ({pol_err or 'MISSING_POLICY'}).",
                )
            mailbox = self._mailbox_health(conn, dept_id)
            gmail_notice = (
                None
                if mailbox.canSendLive
                else (mailbox.disabledReason or "Gmail mailbox unavailable; dispatched via WhatsApp only.")
            )
            fc_row = conn.execute(
                """
                SELECT id::text, document_version_id::text, full_name,
                       whatsapp_phone, whatsapp_phone_valid, allowed_channels,
                       preferred_channel, whatsapp_opt_in_status,
                       COALESCE(extra_attributes->>'contact_id', 'ROW-' || row_number::text)
                FROM app.field_contacts
                WHERE id = %s::uuid
                  AND department_id = %s::uuid
                  AND is_active = true
                LIMIT 1
                """,
                (req.contactDbId, dept_id),
            ).fetchone()
            if fc_row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Active department contact not found.",
                )
            (
                fc_uuid,
                fc_ver,
                _fc_name,
                wa_phone,
                wa_valid,
                raw_allowed,
                pref_ch,
                wa_opt_in,
                contact_code,
            ) = fc_row
            allowed_list = (
                json.loads(raw_allowed)
                if isinstance(raw_allowed, str)
                else (list(raw_allowed) if isinstance(raw_allowed, list) else [])
            )
            if (
                str(pref_ch or "email") not in {"whatsapp", "both"}
                and "whatsapp" not in [str(x) for x in allowed_list]
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Selected contact is not enabled for WhatsApp coordination.",
                )
            if not wa_phone or not bool(wa_valid):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Selected contact has no valid WhatsApp phone number.",
                )
            if str(wa_opt_in or "unknown") != "opted_in":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Selected contact has not granted WhatsApp consent.",
                )
            if not is_recipient_allowlisted(self._settings, str(wa_phone)):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Selected contact is outside WHATSAPP_RECIPIENT_ALLOWLIST.",
                )

            from_addr = (
                (self._settings.meta_whatsapp_phone_number_id or "").strip()
                if self._settings.whatsapp_provider == "meta_cloud"
                else (self._settings.twilio_whatsapp_sender or "").strip()
            )
            sw_row = conn.execute(
                """
                SELECT expires_at, opt_out_status
                FROM app.whatsapp_service_windows
                WHERE recipient_address = %s
                  AND (%s = '' OR from_address = %s)
                ORDER BY expires_at DESC
                LIMIT 1
                """,
                (str(wa_phone), from_addr, from_addr),
            ).fetchone()
            win_open = bool(
                sw_row is not None
                and str(sw_row[1] or "active") != "opted_out"
                and sw_row[0] is not None
                and sw_row[0] > now
            )
            tpl_ready = bool(
                (self._settings.meta_whatsapp_template_contractor_name or "").strip()
                if self._settings.whatsapp_provider == "meta_cloud"
                else (self._settings.twilio_whatsapp_template_contractor_sid or "").strip()
            )
            if not win_open and not tpl_ready:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="24h inbound service window is closed and no approved contractor template is configured.",
                )

            # Enforce work-order approval gate (never bypass A06 officer approval!)
            wo_row = conn.execute(
                """
                SELECT id::text, task_id, task_revision, status, officer_reviewed, incident_id
                FROM app.v4_work_order_tasks
                WHERE case_id = %s
                ORDER BY updated_at DESC
                LIMIT 1
                FOR UPDATE
                """,
                (gid,),
            ).fetchone()
            if wo_row is None or not bool(wo_row[4]):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Approve the internal work order before dispatching to a contractor.",
                )
            wo_pk, wo_task_id, wo_rev, _wo_status, _wo_rev_ok, inc_id = (
                str(wo_row[0]),
                str(wo_row[1]),
                int(wo_row[2] or 1),
                str(wo_row[3]),
                bool(wo_row[4]),
                str(wo_row[5]) if wo_row[5] else None,
            )

            t_row = conn.execute(
                """
                SELECT id::text, epoch, checkpoint_cursor, checkpoint_payload
                FROM app.v4_workflow_threads
                WHERE grievance_id = %s::uuid OR case_id = %s
                ORDER BY updated_at DESC
                LIMIT 1
                FOR UPDATE
                """,
                (gid, gid),
            ).fetchone()
            tid = str(t_row[0]) if t_row else None
            wa_epoch = int(t_row[1]) if t_row else 1
            cur_cursor = str(t_row[2] or "") if t_row else ""
            raw_cp = t_row[3] if t_row else {}

            from app.features.v4_workspace.reply_lifecycle import resolve_case_evidence_policy

            wo_pol = resolve_case_evidence_policy(
                department_code=g["department_code"],
                category_id=g.get("category_id"),
                subcategory=g.get("subcategory"),
                case_title=g["title"],
                policy_note=g.get("policy_note"),
            )
            wo_title_row = conn.execute(
                "SELECT title FROM app.v4_work_order_tasks WHERE id = %s::uuid",
                (wo_pk,),
            ).fetchone()
            pin = g["service_pin"] = service_pin(conn, gid)
            wo_content = self._build_shared_work_order_content(
                g,
                work_order_task_id=wo_task_id,
                work_order_title=(str(wo_title_row[0]) if (wo_title_row and wo_title_row[0]) else None),
                evidence_required=wo_pol.missing_proof_guidance,
            )
            approved_override = (req.whatsappBodyText or req.bodyText or "").strip() or None
            _check_message_pin(approved_override, pin)
            wa_status, wa_result = enqueue_contractor_whatsapp_if_enabled_in_tx(
                conn,
                self._settings,
                grievance_id=gid,
                tracking_ref=g["tracking_ref"],
                department_id=dept_id,
                contact_id=str(fc_uuid),
                work_order_task_id=wo_task_id,
                workflow_epoch=wa_epoch,
                case_version=int(g["version"]),
                summary=g["title"],
                proof_required_label=wo_pol.missing_proof_guidance,
                work_order_content=wo_content,
                site_coordinates=pin.coordinates if pin else None,
                approved_body_override=approved_override,
            )
            if wa_status not in {"reserved", "duplicate"}:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"WhatsApp dispatch blocked: {wa_result}",
                )
            wa_dispatch_id = str(wa_result)
            masked_phone = mask_e164(str(wa_phone)) or "whatsapp"
            digest = hashlib.sha256(
                f"wa:{gid}:{wo_task_id}:{wa_epoch}:{wa_dispatch_id}".encode()
            ).hexdigest()
            synthetic_corr_id = f"<wa-dispatch-{wa_dispatch_id}@loksuno.local>"
            dedup_key = f"disp-wa:{gid}:{wo_task_id}:e{wa_epoch}:r{wo_rev}"

            d_row = conn.execute(
                """
                INSERT INTO app.v4_dispatch_records (
                    work_order_id, task_id, case_id, incident_id, department_id,
                    dispatch_dedup_key, responsible_party_id, recipient_email,
                    contact_version, message_version, message_digest,
                    send_mode, send_status, rfc822_message_id,
                    ack_due_at, commitment_due_at,
                    pinned_epoch, pinned_task_revision,
                    channel, whatsapp_dispatch_id
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s,
                    %s, 'v1', %s,
                    'TWILIO_WHATSAPP', 'QUEUED', %s,
                    %s, %s,
                    %s, %s,
                    'whatsapp', %s::uuid
                )
                ON CONFLICT (dispatch_dedup_key) DO UPDATE
                SET whatsapp_dispatch_id = COALESCE(
                        EXCLUDED.whatsapp_dispatch_id,
                        app.v4_dispatch_records.whatsapp_dispatch_id
                    ),
                    updated_at = now()
                RETURNING id::text
                """,
                (
                    wo_pk,
                    wo_task_id,
                    gid,
                    inc_id,
                    dept_id,
                    dedup_key,
                    str(contact_code),
                    f"whatsapp:{masked_phone}",
                    str(fc_ver),
                    digest,
                    synthetic_corr_id,
                    ack_due_at,
                    commitment_due_at,
                    wa_epoch,
                    wo_rev,
                    wa_dispatch_id,
                ),
            ).fetchone()
            dispatch_id = str(d_row[0]) if d_row else None

            conn.execute(
                """
                UPDATE app.v4_work_order_tasks
                SET responsible_party_id = %s,
                    status = CASE
                        WHEN status IN ('COMPLETED', 'CANCELLED') THEN status
                        ELSE 'DISPATCHED'
                    END,
                    dispatch_dedup_key = COALESCE(dispatch_dedup_key, %s),
                    updated_at = now()
                WHERE id = %s::uuid
                """,
                (str(contact_code), dedup_key, wo_pk),
            )

            # Do NOT claim awaiting contractor response until Meta actually accepts the dispatch!
            cursor = "a07:DISPATCH_PENDING_ACCEPTANCE"
            if tid and cur_cursor not in {
                "a07:DISPATCH_PENDING_ACCEPTANCE",
                "a07:AWAITING_FIELD_RESPONSE",
                "a07:FIELD_TEAM_ACKNOWLEDGED",
                "a07:REPLY_CLAIMS_COMPLETION",
                "a07:REPLY_NEEDS_OFFICER_ACTION",
                "a07:PROOF_READY_FOR_VERIFICATION",
                "b05:AWAITING_CITIZEN_VERIFICATION",
                "a08:OFFICER_RESOLVED",
                "b07:ESCALATED_FOR_INDEPENDENT_REVIEW",
            }:
                cp = (
                    json.loads(raw_cp)
                    if isinstance(raw_cp, str)
                    else (dict(raw_cp) if raw_cp else {})
                )
                cp.update(
                    {
                        "dispatch_id": dispatch_id,
                        "whatsapp_dispatch_id": wa_dispatch_id,
                        "responsible_party_id": str(contact_code),
                        "channel": "whatsapp",
                        "ack_due_at": ack_due_at.isoformat(),
                        "commitment_due_at": commitment_due_at.isoformat(),
                        "next_permitted_action": "AWAIT_PROVIDER_ACCEPTANCE",
                    }
                )
                conn.execute(
                    """
                    UPDATE app.v4_workflow_waits
                    SET status = 'CANCELLED', woken_at = now()
                    WHERE thread_id = %s::uuid
                      AND status = 'WAITING'
                      AND pinned_epoch = %s
                      AND (
                          (resume_event_kind = 'FIELD_PROOF_OR_DISPATCH_RESULT' AND task_id IS NULL)
                          OR (resume_event_kind = 'contractor.reply_correlated' AND task_id = %s)
                      )
                    """,
                    (tid, wa_epoch, wo_task_id),
                )
                conn.execute(
                    """
                    INSERT INTO app.v4_workflow_waits (
                        thread_id, case_id, incident_id, cycle_id,
                        task_id, dispatch_id,
                        wait_kind, resume_event_kind, pinned_epoch,
                        pinned_graph_revision, wake_at, status
                    ) VALUES (
                        %s::uuid, %s, %s, %s,
                        %s, %s::uuid,
                        'EVENT_OR_TIMER', 'contractor.reply_correlated', %s,
                        'v4-a07-dispatch-prep-v1', %s, 'WAITING'
                    )
                    """,
                    (
                        tid,
                        gid,
                        inc_id,
                        f"ack:{dispatch_id or wo_task_id}",
                        wo_task_id,
                        dispatch_id,
                        wa_epoch,
                        ack_due_at,
                    ),
                )
                conn.execute(
                    """
                    UPDATE app.v4_workflow_threads
                    SET status = 'WAITING',
                        checkpoint_cursor = %s,
                        checkpoint_payload = %s::jsonb,
                        revision = revision + 1,
                        active_lease_owner = NULL,
                        lease_until = NULL,
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (cursor, json.dumps(cp), tid),
                )
            elif cur_cursor:
                cursor = cur_cursor

        if g["status"] == "ASSIGNED":
            try:
                transition_grievance_status(
                    actor,
                    gid,
                    TransitionRequest(
                        to_status="IN_PROGRESS",
                        reason_code="DISPATCHED_TO_FIELD_TEAM",
                        safe_note=f"Work order dispatched via WhatsApp to {contact_code}.",
                        expected_version=g["version"],
                    ),
                    self._settings,
                )
            except Exception as exc:
                logger.warning("Canonical ASSIGNED->IN_PROGRESS deferred for %s: %s", gid, exc)

        return ApproveAndSendDraftResponse(
            caseId=gid,
            outboundEmailId="",
            commId="",
            dispatchId=dispatch_id,
            sendStatus="QUEUED",
            rfc822MessageId=synthetic_corr_id,
            threadStatus="WAITING",
            checkpointCursor=cursor,
            ackDueIso=ack_due_at.isoformat(),
            commitmentDueIso=commitment_due_at.isoformat(),
            selectedChannel="whatsapp",
            whatsappDispatchId=wa_dispatch_id,
            whatsappStatus=wa_status,
            gmailNotice=gmail_notice,
        )

    def approve_and_send_draft(
        self,
        actor: AuthenticatedCitizen,
        case_id: str,
        req: ApproveAndSendDraftRequest,
    ) -> ApproveAndSendDraftResponse:
        """Officer approves & dispatches via Email, WhatsApp-only, or Both on the single workflow."""
        g = self._authorize_staff_case(actor, case_id, require_write=True)
        gid = g["id"]
        dept_id = g["department_id"]
        now = datetime.now(UTC)
        ack_due_at = now + timedelta(hours=req.ackDueHours)
        commitment_due_at = now + timedelta(hours=req.commitmentDueHours)

        if req.selectedChannel == "whatsapp":
            return self._approve_and_send_whatsapp_only(
                actor,
                g,
                req,
                now=now,
                ack_due_at=ack_due_at,
                commitment_due_at=commitment_due_at,
            )

        if not req.outboundEmailId:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="outboundEmailId is required when sending via Email or Both.",
            )

        reconcile_only_view: dict[str, Any] | None = None
        needs_uncertain_reconcile = False

        # Pre-check & lock rows explicitly (NEVER FOR UPDATE on nullable side of an outer join!)
        with open_backend_service_transaction(self._settings) as conn:
            mailbox = self._mailbox_health(conn, dept_id)
            out_row = conn.execute(
                """
                SELECT id::text, department_id::text, send_status, recipient_email,
                       subject, body_text, rfc822_message_id,
                       provider_message_id, provider_thread_id, updated_at
                FROM app.department_email_outbound
                WHERE id = %s::uuid AND grievance_id = %s::uuid
                FOR UPDATE
                """,
                (req.outboundEmailId, gid),
            ).fetchone()
            if out_row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Draft not found for this case.",
                )
            if str(out_row[1]) != dept_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Draft department does not match the authorized grievance department.",
                )

            comm_row = conn.execute(
                """
                SELECT id::text, field_work_task_id::text, contact_document_version_id::text,
                       contact_sheet, contact_row_number, interpretation_summary
                FROM app.field_work_communications
                WHERE outbound_email_id = %s::uuid
                ORDER BY created_at DESC
                LIMIT 1
                FOR UPDATE
                """,
                (req.outboundEmailId,),
            ).fetchone()

            cur_status = str(out_row[2])
            recipient_email = str(out_row[3])
            rfc822_id = str(out_row[6])
            existing_provider_msg_id = str(out_row[7]) if out_row[7] else None
            existing_provider_thr_id = str(out_row[8]) if out_row[8] else None
            comm_id = str(comm_row[0]) if comm_row else ""
            fwt_id = str(comm_row[1]) if (comm_row and comm_row[1]) else None
            contact_doc_ver_id = str(comm_row[2]) if (comm_row and comm_row[2]) else None
            contact_sheet = str(comm_row[3]) if (comm_row and comm_row[3] is not None) else None
            contact_row_num = int(comm_row[4]) if (comm_row and comm_row[4] is not None) else None
            meta_txt = str(comm_row[5] or "") if comm_row else ""
            contact_id_hint: str | None = None
            if meta_txt.startswith("{"):
                try:
                    raw_cid = json.loads(meta_txt).get("contact_id")
                    contact_id_hint = str(raw_cid) if raw_cid else None
                except Exception:
                    contact_id_hint = None

            final_subject = (
                neutralize_csv_cell(req.subject.strip())[:220]
                if req.subject and req.subject.strip()
                else str(out_row[4])
            )
            final_body = (
                req.bodyText.strip()[:8000]
                if req.bodyText and req.bodyText.strip()
                else str(out_row[5])
            )
            send_mode = "SANDBOX" if mailbox.deliveryMode == "sandbox" else "GMAIL_OAUTH"

            # Already accepted by Gmail: NEVER resend — reconcile receipts & wait idempotently!
            if cur_status in {"SENT", "RECONCILED_ALREADY_SENT"}:
                reconcile_only_view = {
                    "send_status": cur_status,
                    "provider_message_id": existing_provider_msg_id,
                    "provider_thread_id": existing_provider_thr_id,
                    "contact_id": contact_id_hint or "UNKNOWN",
                    "contact_ver": contact_doc_ver_id or "v2",
                    "subject": str(out_row[4]),
                    "body": str(out_row[5]),
                }
            elif cur_status == "SENDING":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "This email draft is currently being dispatched by another request. "
                        "Wait a moment and refresh before retrying."
                    ),
                )
            elif cur_status == "REJECTED":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Rejected email drafts cannot be sent.",
                )
            elif cur_status == "UNCERTAIN":
                needs_uncertain_reconcile = True
                contact_id = contact_id_hint or "UNKNOWN"
                contact_ver = contact_doc_ver_id or "v2"
            else:
                if not mailbox.canSendLive:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=mailbox.disabledReason or "Outbound email delivery is disabled.",
                    )
                if cur_status not in {"DRAFT", "PENDING_APPROVAL", "APPROVED", "FAILED"}:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Draft in status '{cur_status}' cannot be approved and sent.",
                    )
                contact_id, contact_ver = self._verify_active_contact_for_draft(
                    conn,
                    department_id=dept_id,
                    recipient_email=recipient_email,
                    contact_doc_ver_id=contact_doc_ver_id,
                    contact_sheet=contact_sheet,
                    contact_row_number=contact_row_num,
                    contact_id_hint=contact_id_hint,
                )
                _check_message_pin(final_body, service_pin(conn, gid))
                # Persist edits & explicitly mark APPROVED if previously PENDING_APPROVAL.
                next_pre_status = "APPROVED" if cur_status == "PENDING_APPROVAL" else cur_status
                conn.execute(
                    """
                    UPDATE app.department_email_outbound
                    SET subject = %s,
                        body_text = %s,
                        send_status = %s,
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (final_subject, final_body, next_pre_status, req.outboundEmailId),
                )
                if comm_id:
                    conn.execute(
                        """
                        UPDATE app.field_work_communications
                        SET subject = %s, body_text = %s, updated_at = now()
                        WHERE id = %s::uuid
                        """,
                        (final_subject, final_body, comm_id),
                    )

        # Path A: already SENT/RECONCILED_ALREADY_SENT — reconcile post-send state only!
        if reconcile_only_view is not None:
            dispatch_id, thread_status, cursor = self._persist_post_send_state(
                gid=gid,
                dept_id=dept_id,
                actor_user_id=actor.user_id,
                outbound_email_id=req.outboundEmailId,
                comm_id=comm_id,
                fwt_id=fwt_id,
                contact_id=reconcile_only_view["contact_id"],
                contact_ver=reconcile_only_view["contact_ver"],
                recipient_email=recipient_email,
                rfc822_id=rfc822_id,
                final_subject=reconcile_only_view["subject"],
                final_body=reconcile_only_view["body"],
                send_mode=send_mode,
                send_status=reconcile_only_view["send_status"],
                provider_message_id=reconcile_only_view["provider_message_id"],
                provider_thread_id=reconcile_only_view["provider_thread_id"],
                error_code=None,
                error_detail=None,
                ack_due_at=ack_due_at,
                commitment_due_at=commitment_due_at,
                officer_confirmation_note=req.officerConfirmationNote,
            )
            return ApproveAndSendDraftResponse(
                caseId=gid,
                outboundEmailId=req.outboundEmailId,
                commId=comm_id,
                dispatchId=dispatch_id,
                sendStatus=reconcile_only_view["send_status"],
                providerMessageId=reconcile_only_view["provider_message_id"],
                providerThreadId=reconcile_only_view["provider_thread_id"],
                rfc822MessageId=rfc822_id,
                threadStatus=thread_status,
                checkpointCursor=cursor,
                ackDueIso=ack_due_at.isoformat(),
                commitmentDueIso=commitment_due_at.isoformat(),
            )

        # Send/reconcile exclusively through existing DepartmentEmailService (enforces policy
        # AND atomic DRAFT/APPROVED/FAILED -> SENDING fencing under row lock!).
        email_svc = build_department_email_service(self._settings)
        if needs_uncertain_reconcile:
            sent_view = email_svc.reconcile_uncertain_outbound(actor, UUID(req.outboundEmailId))
            if sent_view.send_status == "UNCERTAIN":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "Previous Gmail send outcome is still uncertain; reconciliation did not "
                        "confirm delivery or absence. Do not resend blindly."
                    ),
                )
        else:
            sent_view = email_svc.execute_approved_email_send(actor, UUID(req.outboundEmailId))

        send_ok = sent_view.send_status in {"SENT", "RECONCILED_ALREADY_SENT"}

        try:
            dispatch_id, thread_status, cursor = self._persist_post_send_state(
                gid=gid,
                dept_id=dept_id,
                actor_user_id=actor.user_id,
                outbound_email_id=req.outboundEmailId,
                comm_id=comm_id,
                fwt_id=fwt_id,
                contact_id=contact_id,
                contact_ver=contact_ver,
                recipient_email=recipient_email,
                rfc822_id=rfc822_id,
                final_subject=final_subject,
                final_body=final_body,
                send_mode=send_mode,
                send_status=sent_view.send_status,
                provider_message_id=sent_view.provider_message_id,
                provider_thread_id=sent_view.provider_thread_id,
                error_code=sent_view.error_code,
                error_detail=sent_view.error_detail,
                ack_due_at=ack_due_at,
                commitment_due_at=commitment_due_at,
                officer_confirmation_note=req.officerConfirmationNote,
            )
        except Exception as exc:
            if send_ok:
                logger.exception(
                    "Post-send persistence failed AFTER Gmail accepted outbound=%s "
                    "provider_message_id=%s rfc822=%s",
                    req.outboundEmailId,
                    sent_view.provider_message_id,
                    rfc822_id,
                )
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail={
                        "error_code": "DISPATCH_ACCEPTED_PERSISTENCE_FAILED",
                        "message": (
                            f"Gmail accepted the email (message {sent_view.provider_message_id}), "
                            "but saving workflow state failed. Do not resend blindly; click "
                            "Refresh or retry Approve & Send to reconcile persisted receipts."
                        ),
                        "outbound_email_id": req.outboundEmailId,
                        "provider_message_id": sent_view.provider_message_id,
                        "provider_thread_id": sent_view.provider_thread_id,
                        "rfc822_message_id": rfc822_id,
                        "safe_to_retry_reconcile": True,
                    },
                ) from exc
            raise

        # Advance canonical grievance ASSIGNED -> IN_PROGRESS only after real send succeeded.
        if send_ok and g["status"] == "ASSIGNED":
            try:
                transition_grievance_status(
                    actor,
                    gid,
                    TransitionRequest(
                        to_status="IN_PROGRESS",
                        reason_code="DISPATCHED_TO_FIELD_TEAM",
                        safe_note=f"Coordination email dispatched to {contact_id}.",
                        expected_version=g["version"],
                    ),
                    self._settings,
                )
            except Exception as exc:
                logger.warning("Canonical ASSIGNED->IN_PROGRESS deferred for %s: %s", gid, exc)

        # Independent shared-channel WhatsApp dispatch (contact preference + verified + consent).
        # Runs only when selectedChannel is 'both' so 'email'-only choice never sends WhatsApp.
        # Shares the single durable contractor.reply_correlated wait and never breaks Gmail flow.
        wa_disp_id: str | None = None
        wa_disp_status: str | None = None
        if req.selectedChannel == "both" and self._settings.whatsapp_enabled:
            try:
                from app.features.whatsapp.repository import (
                    enqueue_contractor_whatsapp_if_enabled_in_tx,
                )

                with open_backend_service_transaction(self._settings) as wa_conn:
                    ep_row = wa_conn.execute(
                        "SELECT epoch FROM app.v4_workflow_threads WHERE grievance_id = %s::uuid OR case_id = %s ORDER BY updated_at DESC LIMIT 1",
                        (gid, gid),
                    ).fetchone()
                    wa_epoch = int(ep_row[0]) if ep_row else 1
                    # Resolve exact app.field_contacts.id UUID (contact_id may be a directory code like D003-WA-TEST-01).
                    fc_row = wa_conn.execute(
                        """
                        SELECT id::text
                        FROM app.field_contacts
                        WHERE department_id = %s::uuid
                          AND is_active = true
                          AND (
                              id::text = %s
                              OR extra_attributes->>'contact_id' = %s
                          )
                        ORDER BY row_number ASC
                        LIMIT 1
                        """,
                        (dept_id, str(contact_id or ""), str(contact_id or "")),
                    ).fetchone()
                    resolved_contact_uuid = str(fc_row[0]) if fc_row else contact_id
                    from app.features.v4_workspace.reply_lifecycle import (
                        resolve_case_evidence_policy,
                    )

                    wo_pol = resolve_case_evidence_policy(
                        department_code=g["department_code"],
                        category_id=g.get("category_id"),
                        subcategory=g.get("subcategory"),
                        case_title=g["title"],
                        policy_note=g.get("policy_note"),
                    )
                    dual_wo_task_id = fwt_id or dispatch_id or f"disp-{req.outboundEmailId[:8]}"
                    wo_t_row = wa_conn.execute(
                        "SELECT title FROM app.v4_work_order_tasks WHERE case_id = %s ORDER BY updated_at DESC LIMIT 1",
                        (gid,),
                    ).fetchone()
                    pin = g["service_pin"] = service_pin(wa_conn, gid)
                    _check_message_pin(req.whatsappBodyText, pin)
                    wo_content = self._build_shared_work_order_content(
                        g,
                        work_order_task_id=dual_wo_task_id,
                        work_order_title=(str(wo_t_row[0]) if (wo_t_row and wo_t_row[0]) else None),
                        evidence_required=wo_pol.missing_proof_guidance,
                    )
                    wa_disp_status, wa_out = enqueue_contractor_whatsapp_if_enabled_in_tx(
                        wa_conn,
                        self._settings,
                        grievance_id=gid,
                        tracking_ref=g["tracking_ref"],
                        department_id=dept_id,
                        contact_id=resolved_contact_uuid,
                        work_order_task_id=dual_wo_task_id,
                        workflow_epoch=wa_epoch,
                        case_version=int(g["version"]),
                        summary=g["title"],
                        proof_required_label=wo_pol.missing_proof_guidance,
                        work_order_content=wo_content,
                        site_coordinates=pin.coordinates if pin else None,
                        approved_body_override=(req.whatsappBodyText or "").strip() or None,
                    )
                    if wa_disp_status in {"reserved", "duplicate"}:
                        wa_disp_id = wa_out
            except Exception as exc:
                logger.warning("WhatsApp contractor outbox enqueue deferred for %s: %s", gid, exc)

        return ApproveAndSendDraftResponse(
            caseId=gid,
            outboundEmailId=req.outboundEmailId,
            commId=comm_id,
            dispatchId=dispatch_id,
            sendStatus=sent_view.send_status,
            providerMessageId=sent_view.provider_message_id,
            providerThreadId=sent_view.provider_thread_id,
            rfc822MessageId=rfc822_id,
            threadStatus=thread_status,
            checkpointCursor=cursor,
            ackDueIso=ack_due_at.isoformat() if send_ok else None,
            commitmentDueIso=commitment_due_at.isoformat() if send_ok else None,
            selectedChannel=req.selectedChannel,
            whatsappDispatchId=wa_disp_id,
            whatsappStatus=wa_disp_status,
            errorDetail=sent_view.error_detail,
        )

    def sync_and_correlate_replies(
        self, actor: AuthenticatedCitizen, case_id: str
    ) -> SyncRepliesResponse:
        """Immediate thread-scoped reply refresh (NEVER blocks on unrelated inbox mail)."""
        from app.features.v4_workspace.reply_lifecycle import (
            correlate_and_process_mailbox_replies,
        )

        g = self._authorize_staff_case(actor, case_id, require_write=True)
        gid = g["id"]
        dept_id = g["department_id"]

        with open_backend_service_transaction(self._settings) as conn:
            mailbox = self._mailbox_health(conn, dept_id)
        if not mailbox.mailboxId:
            return SyncRepliesResponse(
                caseId=gid,
                mailboxSynced=False,
                note=mailbox.disabledReason or "Department mailbox is not configured.",
            )

        res = correlate_and_process_mailbox_replies(
            mailbox_id=mailbox.mailboxId,
            department_id=dept_id,
            department_code=g["department_code"],
            mailbox_email=mailbox.emailAddress,
            settings=self._settings,
            grievance_id=gid,
            actor_user_id=actor.user_id,
            fetch_from_gmail=True,
            max_threads=5,
        )
        parts = [
            f"Checked {res.fetched_threads} dispatched thread(s)",
            f"staged {res.newly_staged}",
            f"correlated {res.correlated}",
        ]
        if res.reassessed:
            parts.append(f"AI re-assessed {res.reassessed}")
        if res.quarantined:
            parts.append(f"quarantined {res.quarantined}")
        if res.deduplicated:
            parts.append(f"already current {res.deduplicated}")
        note = ", ".join(parts) + "."
        if res.fetch_errors:
            note += f" Partial fetch notice: {'; '.join(res.fetch_errors)[:220]}"
        return SyncRepliesResponse(
            caseId=gid,
            mailboxSynced=not bool(res.fetch_errors),
            fetchedCount=res.fetched_threads,
            correlatedCount=res.correlated + res.reassessed,
            quarantinedCount=res.quarantined,
            deduplicatedCount=res.deduplicated,
            autoReplyIgnoredCount=res.auto_ignored,
            wokenThreads=res.woken_threads,
            note=note,
        )

    def submit_internal_proof(
        self,
        actor: AuthenticatedCitizen,
        case_id: str,
        req: SubmitInternalProofRequest,
    ) -> CoordinationProofSummaryView:
        """Record authenticated internal inspection/completion proof without auto-closing."""
        g = self._authorize_staff_case(actor, case_id, require_write=True)
        gid = g["id"]

        with open_backend_service_transaction(self._settings) as conn:
            wo_row = conn.execute(
                """
                SELECT id::text, task_id, incident_id
                FROM app.v4_work_order_tasks
                WHERE case_id = %s
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (gid,),
            ).fetchone()
            wo_pk = str(wo_row[0]) if wo_row else None
            wo_task_id = str(wo_row[1]) if wo_row else None
            inc_id = str(wo_row[2]) if (wo_row and wo_row[2]) else None

            existing = conn.execute(
                """
                SELECT package_id, COALESCE(MAX(version), 0)
                FROM app.v4_proof_packages
                WHERE case_id = %s::uuid
                GROUP BY package_id
                ORDER BY MAX(version) DESC
                LIMIT 1
                """,
                (gid,),
            ).fetchone()
            pkg_id = str(existing[0]) if existing else f"pkg-{g['tracking_ref']}"
            next_ver = (int(existing[1]) + 1) if existing else 1
            safe_note = sanitize_safe_summary(req.note, max_len=1000)
            no_photo_note = (
                sanitize_safe_summary(req.noPhotoJustification or safe_note, max_len=500)
                if not req.requiresPhoto
                else None
            )
            conn.execute(
                """
                INSERT INTO app.v4_proof_packages (
                    package_id, version, case_id, incident_id, task_id,
                    attempt_number, requires_photo, no_photo_intake_note
                ) VALUES (
                    %s, %s, %s::uuid, %s, %s,
                    %s, %s, %s
                )
                """,
                (pkg_id, next_ver, gid, inc_id, wo_task_id, next_ver, req.requiresPhoto, no_photo_note),
            )
            if next_ver > 1:
                from app.features.v4_workspace.evidence_verification import (
                    invalidate_case_evidence_verifications,
                )

                invalidate_case_evidence_verifications(
                    conn,
                    case_id=gid,
                    reason=f"superseded_by_package_v{next_ver}",
                    below_package_version=next_ver,
                )
            if wo_pk:
                conn.execute(
                    """
                    UPDATE app.v4_work_order_tasks
                    SET evidence_refs = %s::jsonb,
                        actual_completed_at = COALESCE(actual_completed_at, now()),
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (json.dumps([safe_note, *req.evidenceRefs]), wo_pk),
                )
                conn.execute(
                    """
                    INSERT INTO app.v4_work_order_events (
                        work_order_task_pk, event_kind, actor_id, note, event_payload
                    ) VALUES (%s::uuid, 'proof.internal_submitted', %s, %s, %s::jsonb)
                    """,
                    (
                        wo_pk,
                        str(actor.user_id),
                        safe_note,
                        json.dumps(
                            {
                                "package_id": pkg_id,
                                "version": next_ver,
                                "requires_photo": req.requiresPhoto,
                                "evidence_refs": req.evidenceRefs,
                            }
                        ),
                    ),
                )
            conn.execute(
                """
                UPDATE app.field_work_tasks
                SET workflow_state = 'READY_FOR_VERIFICATION',
                    completion_result = %s,
                    evidence_refs_json = %s::jsonb,
                    updated_at = now()
                WHERE grievance_id = %s::uuid
                  AND workflow_state NOT IN ('COMPLETED','CANCELLED')
                """,
                (safe_note, json.dumps(req.evidenceRefs), gid),
            )
            conn.execute(
                """
                UPDATE app.v4_workflow_threads
                SET status = 'WAITING',
                    checkpoint_cursor = 'a07:PROOF_READY_FOR_VERIFICATION',
                    revision = revision + 1,
                    active_lease_owner = NULL,
                    lease_until = NULL,
                    updated_at = now()
                WHERE grievance_id = %s::uuid OR case_id = %s
                """,
                (gid, gid),
            )
            return CoordinationProofSummaryView(
                packageId=pkg_id,
                version=next_ver,
                requiresPhoto=req.requiresPhoto,
                noPhotoNote=no_photo_note,
                evidenceCount=len(req.evidenceRefs),
            )

    def start_citizen_verification(
        self,
        actor: AuthenticatedCitizen,
        case_id: str,
        req: StartCitizenVerificationRequest,
    ) -> CoordinationConsultationSummaryView:
        """Atomically and idempotently open (or recover) an active citizen verification cycle.

        Invariants:
        - Refuses RESOLVED/CLOSED cases (409).
        - If an ACTIVE cycle already exists, recovers it without replacing it or extending
          its `citizen_due_at` deadline, and ensures a durable active `app.v4_workflow_waits`
          row exists for it.
        - Otherwise inserts the cycle and active durable wait in the same transaction.
        """
        from app.features.v4_workspace.consultation_lifecycle import (
            ensure_active_consultation_wait_in_tx,
        )

        g = self._authorize_staff_case(actor, case_id, require_write=True)
        if g["status"] in {"RESOLVED", "CLOSED"}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot start citizen verification for {g['status']} grievance.",
            )
        gid = g["id"]
        now = datetime.now(UTC)
        official_sla = g["sla_due_at"] or (now + timedelta(days=5))

        recovered_existing = False
        wait_active = False
        wait_wake_iso: str | None = None
        reply_count = 0
        latest_outcome: str | None = None
        latest_note: str | None = None
        latest_received_iso: str | None = None

        with open_backend_service_transaction(self._settings) as conn:
            t_row = conn.execute(
                """
                SELECT id::text, epoch
                FROM app.v4_workflow_threads
                WHERE grievance_id = %s::uuid OR case_id = %s
                ORDER BY updated_at DESC
                LIMIT 1
                FOR UPDATE
                """,
                (gid, gid),
            ).fetchone()
            epoch = int(t_row[1]) if t_row else 1

            # Check for an existing ACTIVE cycle FIRST — recover without replacing/extending!
            active_row = conn.execute(
                """
                SELECT c.cycle_id, c.status, c.evidence_version, c.citizen_due_at,
                       c.official_sla_due_at, c.epoch,
                       (SELECT count(*) FROM app.v4_consultation_replies r WHERE r.cycle_id = c.cycle_id)
                FROM app.v4_consultation_cycles c
                WHERE c.grievance_id = %s::uuid AND c.status = 'ACTIVE'
                ORDER BY c.created_at DESC
                LIMIT 1
                FOR UPDATE
                """,
                (gid,),
            ).fetchone()

            if active_row is not None:
                recovered_existing = True
                cycle_id = str(active_row[0])
                ev_ver = int(active_row[2])
                citizen_due = active_row[3]
                official_sla = active_row[4]
                cycle_epoch = int(active_row[5])
                reply_count = int(active_row[6] or 0)
                lr = conn.execute(
                    """
                    SELECT outcome, note, server_received_at
                    FROM app.v4_consultation_replies
                    WHERE cycle_id = %s AND epoch = %s
                      AND is_effective = true AND is_late = false
                    ORDER BY server_received_at DESC
                    LIMIT 1
                    """,
                    (cycle_id, cycle_epoch),
                ).fetchone()
                if lr:
                    latest_outcome = str(lr[0]).lower()
                    latest_note = str(lr[1]) if lr[1] else None
                    latest_received_iso = lr[2].isoformat()
                consumed_wr = conn.execute(
                    """
                    SELECT 1 FROM app.v4_workflow_waits
                    WHERE cycle_id = %s AND status IN ('WOKEN_BY_EVENT', 'WOKEN_BY_TIMER')
                    LIMIT 1
                    """,
                    (cycle_id,),
                ).fetchone()
                active_wr = conn.execute(
                    """
                    SELECT wake_at FROM app.v4_workflow_waits
                    WHERE cycle_id = %s AND status = 'WAITING'
                    LIMIT 1
                    """,
                    (cycle_id,),
                ).fetchone()
                wait_state = _resolve_consultation_wait_state(
                    cycle_status=str(active_row[1]),
                    has_effective_timely_reply=(lr is not None),
                    active_wait_exists=(active_wr is not None),
                    consumed_wait_exists=(consumed_wr is not None),
                )
                # NEVER recreate a consumed wait after a citizen response!
                if wait_state == "missing_wait" and t_row:
                    ensure_active_consultation_wait_in_tx(
                        conn,
                        thread_id=str(t_row[0]),
                        case_id=gid,
                        incident_id=None,
                        cycle_id=cycle_id,
                        epoch=cycle_epoch,
                        citizen_due_at=citizen_due,
                    )
                    wait_state = "pending_response"
                    wait_active = True
                    wait_wake_iso = citizen_due.isoformat()
                elif wait_state == "pending_response":
                    wait_active = True
                    wait_wake_iso = (
                        active_wr[0].isoformat() if (active_wr and active_wr[0]) else citizen_due.isoformat()
                    )
                else:
                    wait_active = False
                    wait_wake_iso = None
            else:
                citizen_due = now + timedelta(hours=req.citizenWindowHours)
                p_row = conn.execute(
                    """
                    SELECT package_id, version
                    FROM app.v4_proof_packages
                    WHERE case_id = %s::uuid
                    ORDER BY version DESC, created_at DESC
                    LIMIT 1
                    """,
                    (gid,),
                ).fetchone()
                ev_ver = int(p_row[1]) if p_row else 1

                max_att_row = conn.execute(
                    """
                    SELECT COALESCE(MAX(attempt_number), 0)
                    FROM app.v4_consultation_cycles
                    WHERE grievance_id = %s::uuid
                    """,
                    (gid,),
                ).fetchone()
                next_attempt = int(max_att_row[0] or 0) + 1

                d_row = conn.execute(
                    """
                    SELECT ack_due_at, commitment_due_at
                    FROM app.v4_dispatch_records
                    WHERE case_id = %s
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (gid,),
                ).fetchone()
                ack_due = d_row[0] if (d_row and d_row[0]) else now
                committed_due = d_row[1] if (d_row and d_row[1]) else official_sla

                cycle_id = f"cyc-{g['tracking_ref']}-e{epoch}-v{ev_ver}-{uuid.uuid4().hex[:6]}"
                conn.execute(
                    """
                    INSERT INTO app.v4_consultation_cycles (
                        cycle_id, grievance_id, attempt_number, epoch, evidence_version,
                        eligible_case_ids, calendar_version, notice_verified_at,
                        proof_accessible_at, official_sla_due_at,
                        acknowledgement_due_at, committed_completion_at,
                        citizen_due_at, status
                    ) VALUES (
                        %s, %s::uuid, %s, %s, %s,
                        %s::text[], 'v1-standard', %s,
                        %s, %s,
                        %s, %s,
                        %s, 'ACTIVE'
                    )
                    """,
                    (
                        cycle_id,
                        gid,
                        next_attempt,
                        epoch,
                        ev_ver,
                        [gid],
                        now,
                        now,
                        official_sla,
                        ack_due,
                        committed_due,
                        citizen_due,
                    ),
                )
                if p_row:
                    conn.execute(
                        """
                        UPDATE app.v4_proof_packages
                        SET cycle_id = %s, consultation_due_at = %s
                        WHERE package_id = %s AND version = %s
                        """,
                        (cycle_id, citizen_due, str(p_row[0]), ev_ver),
                    )
                if t_row:
                    ensure_active_consultation_wait_in_tx(
                        conn,
                        thread_id=str(t_row[0]),
                        case_id=gid,
                        incident_id=None,
                        cycle_id=cycle_id,
                        epoch=epoch,
                        citizen_due_at=citizen_due,
                    )
                    wait_active = True
                    wait_wake_iso = citizen_due.isoformat()
                    conn.execute(
                        """
                        UPDATE app.v4_workflow_threads
                        SET status = 'WAITING',
                            checkpoint_cursor = 'b05:AWAITING_CITIZEN_VERIFICATION',
                            revision = revision + 1,
                            active_lease_owner = NULL,
                            lease_until = NULL,
                            updated_at = now()
                        WHERE id = %s::uuid
                        """,
                        (str(t_row[0]),),
                    )

        if not recovered_existing and g["status"] == "IN_PROGRESS":
            try:
                transition_grievance_status(
                    actor,
                    gid,
                    TransitionRequest(
                        to_status="RESOLUTION_PENDING_REVIEW",
                        reason_code="CITIZEN_VERIFICATION_STARTED",
                        safe_note="Verification cycle opened; silence is not treated as proof of resolution.",
                        expected_version=g["version"],
                    ),
                    self._settings,
                )
            except Exception as exc:
                logger.warning("Canonical IN_PROGRESS->RESOLUTION_PENDING_REVIEW deferred: %s", exc)

        # Enqueue optional citizen WhatsApp YES/NO verification bound to exact cycle_id.
        # ContentVariables["4"] carries cycle_id for Twilio quick-reply payloads.
        if not recovered_existing and self._settings.whatsapp_enabled:
            try:
                from app.features.whatsapp.repository import (
                    enqueue_citizen_verification_whatsapp_if_enabled_in_tx,
                )

                with open_backend_service_transaction(self._settings) as wa_conn:
                    cit_row = wa_conn.execute(
                        "SELECT citizen_user_id::text, department_id::text FROM app.grievances WHERE id = %s::uuid LIMIT 1",
                        (gid,),
                    ).fetchone()
                    if cit_row and cit_row[0]:
                        enqueue_citizen_verification_whatsapp_if_enabled_in_tx(
                            wa_conn,
                            self._settings,
                            grievance_id=gid,
                            tracking_ref=g["tracking_ref"],
                            department_id=str(cit_row[1]) if cit_row[1] else None,
                            citizen_user_id=str(cit_row[0]),
                            cycle_id=cycle_id,
                            issue_short=g["title"],
                            deadline_label=citizen_due.strftime("%d %b %Y"),
                            workflow_epoch=epoch,
                            case_version=int(g["version"]),
                        )
            except Exception as exc:
                logger.warning("WhatsApp citizen verification enqueue deferred for %s: %s", gid, exc)

        # Optional Department AI Employee suggestion for citizen resolution verification voice call.
        # Strictly disabled when VOICE_INTEGRATION_ENABLED=false; never blocks V4 or places calls.
        if not recovered_existing and self._settings.voice_integration_enabled:
            try:
                from app.features.voice_bridge.service import (
                    emit_ai_employee_voice_suggestion_safely,
                )

                emit_ai_employee_voice_suggestion_safely(
                    self._settings,
                    case_ref=g["tracking_ref"],
                    objective_type="resolution_verification",
                    reason_code="VERIFICATION_CYCLE_OPENED",
                    reason_summary=f"Verify resolution for {g['title'][:120]} before deadline.",
                    cycle_id=cycle_id,
                    questions=[
                        "Has the reported problem actually been resolved at your location?",
                        "If not resolved or partial, what issue still remains?",
                    ],
                    deadline_at=citizen_due.isoformat(),
                )
            except Exception as exc:
                logger.warning("Voice verification suggestion deferred for %s: %s", gid, exc)

        return CoordinationConsultationSummaryView(
            cycleId=cycle_id,
            status="ACTIVE",
            evidenceVersion=ev_ver,
            citizenDueIso=citizen_due.isoformat(),
            officialSlaDueIso=official_sla.isoformat(),
            replyCount=reply_count,
            latestOutcome=latest_outcome,
            latestNote=latest_note,
            latestReceivedAtIso=latest_received_iso,
            waitActive=wait_active,
            waitWakeAtIso=wait_wake_iso,
            waitState=(wait_state if recovered_existing else ("pending_response" if wait_active else "missing_wait")),
            recoveredExisting=recovered_existing,
        )

    def ensure_proof_package(
        self,
        actor: AuthenticatedCitizen,
        case_id: str,
        req: Any,
    ) -> Any:
        from app.features.v4_workspace.evidence_verification import ensure_case_proof_package
        from app.features.v4_workspace.reply_lifecycle import resolve_case_evidence_policy

        g = self._authorize_staff_case(actor, case_id, require_write=True)
        gid = g["id"]
        pol = resolve_case_evidence_policy(
            department_code=g["department_code"],
            category_id=g.get("category_id"),
            subcategory=g.get("subcategory"),
            case_title=g["title"],
            policy_note=g.get("policy_note"),
        )
        with open_backend_service_transaction(self._settings) as conn:
            t_row = conn.execute(
                "SELECT epoch FROM app.v4_workflow_threads WHERE grievance_id = %s::uuid OR case_id = %s ORDER BY updated_at DESC LIMIT 1",
                (gid, gid),
            ).fetchone()
            cur_epoch = int(t_row[0]) if t_row else 1
            c_row = conn.execute(
                """
                SELECT cycle_id FROM app.v4_consultation_cycles
                WHERE grievance_id = %s::uuid AND epoch = %s
                ORDER BY CASE WHEN status = 'ACTIVE' THEN 0 ELSE 1 END, created_at DESC
                LIMIT 1
                """,
                (gid, cur_epoch),
            ).fetchone()
            cur_cycle_id = str(c_row[0]) if c_row else None
            return ensure_case_proof_package(
                conn,
                case_id=gid,
                tracking_ref=g["tracking_ref"],
                cur_cycle_id=cur_cycle_id,
                photo_required=bool(pol.photo_required or g.get("is_sensitive", False)),
                no_photo_note=getattr(req, "noPhotoNote", None),
            )

    def review_evidence(
        self,
        actor: AuthenticatedCitizen,
        case_id: str,
        req: Any,
    ) -> Any:
        from app.features.v4_workspace.evidence_verification import review_case_evidence_item

        g = self._authorize_staff_case(actor, case_id, require_write=True)
        gid = g["id"]
        with open_backend_service_transaction(self._settings) as conn:
            t_row = conn.execute(
                "SELECT epoch FROM app.v4_workflow_threads WHERE grievance_id = %s::uuid OR case_id = %s ORDER BY updated_at DESC LIMIT 1",
                (gid, gid),
            ).fetchone()
            cur_epoch = int(t_row[0]) if t_row else 1
            c_row = conn.execute(
                """
                SELECT cycle_id FROM app.v4_consultation_cycles
                WHERE grievance_id = %s::uuid AND epoch = %s
                ORDER BY CASE WHEN status = 'ACTIVE' THEN 0 ELSE 1 END, created_at DESC
                LIMIT 1
                """,
                (gid, cur_epoch),
            ).fetchone()
            cur_cycle_id = str(c_row[0]) if c_row else None
            p_row = conn.execute(
                """
                SELECT version FROM app.v4_proof_packages
                WHERE case_id = %s::uuid
                  AND (%s::text IS NULL OR cycle_id IS NULL OR cycle_id = %s)
                ORDER BY version DESC, created_at DESC
                LIMIT 1
                """,
                (gid, cur_cycle_id, cur_cycle_id),
            ).fetchone()
            latest_pkg_ver = int(p_row[0]) if p_row else None
            return review_case_evidence_item(
                conn,
                case_id=gid,
                actor_user_id=actor.user_id,
                actor_role=g["top_role"],
                cur_epoch=cur_epoch,
                cur_cycle_id=cur_cycle_id,
                latest_package_version=latest_pkg_ver,
                case_version=g["version"],
                department_code=g["department_code"],
                category_id=g.get("category_id"),
                subcategory=g.get("subcategory"),
                case_title=g["title"],
                policy_note=g.get("policy_note"),
                is_sensitive=bool(g.get("is_sensitive", False)),
                req=req,
            )

    def sign_inbound_attachment_preview(
        self,
        actor: AuthenticatedCitizen,
        case_id: str,
        attachment_id: str,
    ) -> dict[str, str]:
        """Issue a short-lived signed preview URL for a VALIDATED correlated Gmail attachment."""
        from app.services.evidence_service import create_signed_url_server_side

        g = self._authorize_staff_case(actor, case_id, require_write=True)
        gid = g["id"]
        with open_backend_service_transaction(self._settings) as conn:
            row = conn.execute(
                """
                SELECT a.filename,
                       COALESCE(a.verified_mime_type, a.declared_mime_type, 'application/octet-stream'),
                       a.validation_status,
                       COALESCE(a.storage_object_key, ''),
                       COALESCE(a.storage_bucket, '')
                FROM app.department_email_intake_attachments a
                JOIN app.department_email_intake_items i ON i.id = a.intake_item_id
                JOIN app.field_work_communications c ON c.provider_message_id = i.provider_message_id
                WHERE a.id::text = %s
                  AND c.grievance_id = %s::uuid
                  AND c.direction = 'inbound'
                  AND c.quarantine_reason IS NULL
                LIMIT 1
                """,
                (attachment_id, gid),
            ).fetchone()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Correlated inbound attachment not found for this case.",
            )
        filename = str(row[0] or "attachment")
        mime_type = str(row[1] or "application/octet-stream")
        val_status = str(row[2] or "")
        obj_key = str(row[3] or "").strip()
        bucket = str(row[4] or "").strip() or self._settings.evidence_storage_bucket
        if val_status != "VALIDATED":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Attachment with status '{val_status}' cannot be previewed.",
            )
        if not obj_key:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Attachment has no stored preview object available.",
            )
        ttl_seconds = 60
        signed_url = create_signed_url_server_side(
            settings=self._settings,
            bucket=bucket,
            object_key=obj_key,
            expires_in_seconds=ttl_seconds,
        )
        expires_at = (datetime.now(UTC) + timedelta(seconds=ttl_seconds)).isoformat()
        return {
            "signed_url": signed_url,
            "expires_at": expires_at,
            "filename": filename,
            "mime_type": mime_type,
        }

    def submit_final_officer_decision(
        self,
        actor: AuthenticatedCitizen,
        case_id: str,
        req: FinalOfficerDecisionRequest,
    ) -> FinalOfficerDecisionResponse:
        """Authoritative final officer decision — NEVER auto-closes on silence or empty proof."""
        g = self._authorize_staff_case(actor, case_id, require_write=True)
        gid = g["id"]
        rationale = req.rationale.strip()

        with open_backend_service_transaction(self._settings) as conn:
            wo_row = conn.execute(
                """
                SELECT id::text, task_id, status
                FROM app.v4_work_order_tasks
                WHERE case_id = %s
                ORDER BY updated_at DESC
                LIMIT 1
                FOR UPDATE
                """,
                (gid,),
            ).fetchone()
            t_row = conn.execute(
                """
                SELECT epoch, created_at, checkpoint_payload ? 'autonomous_policy_version'
                FROM app.v4_workflow_threads
                WHERE grievance_id = %s::uuid OR case_id = %s
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (gid, gid),
            ).fetchone()
            cur_epoch = int(t_row[0]) if t_row else 1

            c_row = conn.execute(
                """
                SELECT cycle_id, status, evidence_version
                FROM app.v4_consultation_cycles
                WHERE grievance_id = %s::uuid AND epoch = %s
                ORDER BY CASE WHEN status = 'ACTIVE' THEN 0 ELSE 1 END, created_at DESC
                LIMIT 1
                """,
                (gid, cur_epoch),
            ).fetchone()
            cur_cycle_id = str(c_row[0]) if c_row else None
            cur_cycle_status = str(c_row[1]) if c_row else None

            p_row = conn.execute(
                """
                SELECT p.package_id, p.version, p.requires_photo, p.no_photo_intake_note,
                       (SELECT count(*) FROM app.v4_proof_evidence e
                        WHERE e.package_id = p.package_id
                          AND e.package_version = p.version
                          AND e.upload_state = 'FINALIZED'
                          AND COALESCE(e.flagged_reuse, false) = false
                          AND (%s::text IS NULL OR e.cycle_id IS NULL OR e.cycle_id = %s))
                FROM app.v4_proof_packages p
                WHERE p.case_id = %s::uuid
                  AND (%s::text IS NULL OR p.cycle_id IS NULL OR p.cycle_id = %s)
                ORDER BY p.version DESC, p.created_at DESC
                LIMIT 1
                """,
                (cur_cycle_id, cur_cycle_id, gid, cur_cycle_id, cur_cycle_id),
            ).fetchone()
            from app.features.v4_workspace.evidence_verification import (
                count_verified_relevant_evidence,
            )
            from app.features.v4_workspace.reply_lifecycle import resolve_case_evidence_policy

            ev_pol = resolve_case_evidence_policy(
                department_code=g["department_code"],
                category_id=g.get("category_id"),
                subcategory=g.get("subcategory"),
                case_title=g["title"],
                policy_note=g.get("policy_note"),
            )
            verified_proof_count, adequate_inbound_count = count_verified_relevant_evidence(
                conn,
                case_id=gid,
                cur_epoch=cur_epoch,
                cur_cycle_id=cur_cycle_id,
                latest_package_version=int(p_row[1]) if p_row else None,
                photo_required=bool(ev_pol.photo_required),
                is_sensitive=bool(g.get("is_sensitive", False)),
            )

            latest_citizen_outcome: str | None = None
            has_late_or_conflict = False
            if cur_cycle_id:
                lr = conn.execute(
                    """
                    SELECT r.outcome
                    FROM app.v4_consultation_replies r
                    WHERE r.cycle_id = %s
                      AND r.epoch = %s
                      AND r.is_effective = true
                      AND r.is_late = false
                    ORDER BY r.server_received_at DESC
                    LIMIT 1
                    """,
                    (cur_cycle_id, cur_epoch),
                ).fetchone()
                latest_citizen_outcome = str(lr[0]).lower() if lr else None
                any_conflict = conn.execute(
                    """
                    SELECT 1
                    FROM app.v4_consultation_replies r
                    WHERE r.cycle_id = %s
                      AND r.epoch = %s
                      AND (r.is_late = true OR (r.is_effective = true AND r.outcome IN ('partial', 'unresolved', 'unsure')))
                    LIMIT 1
                    """,
                    (cur_cycle_id, cur_epoch),
                ).fetchone()
                has_late_or_conflict = any_conflict is not None

            if req.decision == "RESOLVE":
                from app.features.v4_workspace.reply_lifecycle import resolve_case_evidence_policy

                ev_pol = resolve_case_evidence_policy(
                    department_code=g["department_code"],
                    category_id=g.get("category_id"),
                    subcategory=g.get("subcategory"),
                    case_title=g["title"],
                    policy_note=g.get("policy_note"),
                )
                gate = evaluate_final_resolution_gate(
                    official_status=g["status"],
                    photo_required=bool(ev_pol.photo_required),
                    is_sensitive=bool(g.get("is_sensitive", False)),
                    rubric_version=ev_pol.rubric_version,
                    current_epoch=cur_epoch,
                    current_cycle_id=cur_cycle_id,
                    current_cycle_status=cur_cycle_status,
                    effective_citizen_outcome=latest_citizen_outcome,
                    has_late_or_conflicting_reply=has_late_or_conflict,
                    finalized_evidence_count=verified_proof_count,
                    adequate_inbound_evidence_count=adequate_inbound_count,
                    requires_citizen_feedback=bool(t_row and len(t_row) > 2 and t_row[2]),
                    proof_package_id=str(p_row[0]) if p_row else None,
                    proof_package_version=int(p_row[1]) if p_row else None,
                    override_dispute=bool(req.overrideDispute),
                    top_role=g["top_role"],
                )
                if not gate.canResolve:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=" ".join(gate.blockingReasons),
                    )

        new_official_status = g["status"]
        new_wo_status: str | None = str(wo_row[2]) if wo_row else None
        review_packet_id: str | None = None
        cursor = None
        thread_status = None

        if req.decision == "RESOLVE":
            # Respect canonical status graph (step ASSIGNED -> IN_PROGRESS -> RESOLVED if needed)
            cur_ver = g["version"]
            if g["status"] == "ASSIGNED":
                tr1 = transition_grievance_status(
                    actor,
                    gid,
                    TransitionRequest(
                        to_status="IN_PROGRESS",
                        reason_code="OFFICER_FIELD_REVIEW",
                        safe_note="Advancing to IN_PROGRESS prior to verified resolution.",
                        expected_version=cur_ver,
                    ),
                    self._settings,
                )
                cur_ver = tr1.version
            if g["status"] != "RESOLVED":
                tr2 = transition_grievance_status(
                    actor,
                    gid,
                    TransitionRequest(
                        to_status="RESOLVED",
                        reason_code="OFFICER_VERIFIED_RESOLUTION",
                        safe_note=sanitize_safe_summary(rationale, max_len=480),
                        expected_version=cur_ver,
                    ),
                    self._settings,
                )
                new_official_status = tr2.to_status
            new_wo_status = "COMPLETED"
            thread_status = "COMPLETED"
            cursor = "a08:OFFICER_RESOLVED"
        elif req.decision == "REQUEST_REWORK":
            if g["status"] == "RESOLUTION_PENDING_REVIEW":
                tr = transition_grievance_status(
                    actor,
                    gid,
                    TransitionRequest(
                        to_status="IN_PROGRESS",
                        reason_code="REWORK_REQUESTED",
                        safe_note=sanitize_safe_summary(rationale, max_len=480),
                        expected_version=g["version"],
                    ),
                    self._settings,
                )
                new_official_status = tr.to_status
            new_wo_status = "REWORK_REQUIRED"
            thread_status = "WAITING"
            cursor = "a06:CHANGES_REQUESTED"
        else:  # ESCALATE
            review_packet_id = f"rev-{g['tracking_ref']}-{uuid.uuid4().hex[:6]}"
            new_wo_status = "BLOCKED"
            thread_status = "WAITING"
            cursor = "b07:ESCALATED_FOR_INDEPENDENT_REVIEW"

        with open_backend_service_transaction(self._settings) as conn:
            if wo_row and new_wo_status:
                conn.execute(
                    """
                    UPDATE app.v4_work_order_tasks
                    SET status = %s,
                        task_revision = task_revision + 1,
                        actual_completed_at = CASE WHEN %s = 'COMPLETED' THEN COALESCE(actual_completed_at, now()) ELSE actual_completed_at END,
                        updated_at = now()
                    WHERE id = %s::uuid
                    """,
                    (new_wo_status, new_wo_status, str(wo_row[0])),
                )
                conn.execute(
                    """
                    INSERT INTO app.v4_work_order_events (
                        work_order_task_pk, event_kind, actor_id, note, event_payload
                    ) VALUES (%s::uuid, %s, %s, %s, %s::jsonb)
                    """,
                    (
                        str(wo_row[0]),
                        f"officer_decision.{req.decision.lower()}",
                        str(actor.user_id),
                        rationale,
                        json.dumps(
                            {
                                "official_status": new_official_status,
                                "latest_citizen_outcome": latest_citizen_outcome,
                                "review_packet_id": review_packet_id,
                            }
                        ),
                    ),
                )
            if req.decision == "ESCALATE" and review_packet_id:
                digest = hashlib.sha256(f"{gid}|{review_packet_id}|{rationale}".encode()).hexdigest()
                conn.execute(
                    """
                    INSERT INTO app.v4_independent_review_entries (
                        packet_id, packet_version, grievance_id, epoch,
                        packet_digest, packet_payload, status,
                        due_supervisor_action, formal_adjudication_required
                    ) VALUES (
                        %s, 1, %s::uuid, 1,
                        %s, %s::jsonb, 'PENDING',
                        true, false
                    )
                    """,
                    (
                        review_packet_id,
                        gid,
                        digest,
                        json.dumps(
                            {
                                "case_id": gid,
                                "tracking_ref": g["tracking_ref"],
                                "rationale": rationale,
                                "escalated_by": str(actor.user_id),
                                "latest_citizen_outcome": latest_citizen_outcome,
                            }
                        ),
                    ),
                )
            if thread_status and cursor:
                conn.execute(
                    """
                    UPDATE app.v4_workflow_threads
                    SET status = %s,
                        checkpoint_cursor = %s,
                        revision = revision + 1,
                        active_lease_owner = NULL,
                        lease_until = NULL,
                        updated_at = now()
                    WHERE grievance_id = %s::uuid OR case_id = %s
                    """,
                    (thread_status, cursor, gid, gid),
                )
            if req.decision == "RESOLVE":
                conn.execute(
                    """
                    UPDATE app.field_work_tasks
                    SET workflow_state = 'COMPLETED',
                        completion_result = %s,
                        completed_at = COALESCE(completed_at, now()),
                        updated_at = now()
                    WHERE grievance_id = %s::uuid
                      AND workflow_state NOT IN ('COMPLETED','CANCELLED')
                    """,
                    (rationale, gid),
                )

            # Non-disruptive Evidence & Verification observation + AI_SYSTEM audit receipt
            # (never alters closure gate, human review, or approval outcomes).
            from app.features.specialists.runtime_bridge import (
                build_specialist_handoff_receipt,
                observe_specialist_step,
                persist_specialist_audit_event,
            )

            with observe_specialist_step(
                "evidence_verification_agent",
                case_id=gid,
                department_id=str(g["department_code"]),
                settings=self._settings,
                extra_metadata={
                    "decision": req.decision,
                    "verified_proof_count": verified_proof_count,
                    "adequate_inbound_count": adequate_inbound_count,
                },
            ) as ev_obs:
                ev_rcpt = build_specialist_handoff_receipt(
                    specialist_id="evidence_verification_agent",
                    case_id=gid,
                    department_id=str(g["department_code"]),
                    epoch=cur_epoch,
                    version=int(g.get("version") or 1),
                    specialist_revision="v4-decision-v2",
                    idempotency_key=f"v4-final:{gid}:e{cur_epoch}:{req.decision}",
                    status="COMPLETED" if req.decision == "RESOLVE" else "HELD_FOR_REVIEW",
                    model="officer-decision+evidence-gate-v1",
                    confidence=None,
                    summary=(
                        f"Final officer decision={req.decision}; official_status={new_official_status}; "
                        f"verified_proof={verified_proof_count}; adequate_inbound={adequate_inbound_count}."
                    ),
                    policy_gate="FINAL_RESOLUTION_GATE",
                    tools_invoked=["evidence_verification.count_verified_relevant_evidence"],
                    source_ids=[x for x in (cur_cycle_id, review_packet_id) if x],
                    trace_delivered=bool(ev_obs is not None and getattr(ev_obs, "trace_id", None)),
                )
            _ev_aud = persist_specialist_audit_event(
                conn,
                grievance_uuid=UUID(gid),
                receipt=ev_rcpt,
                target_table="app.grievances",
                target_id=gid,
            )
            ev_rcpt["audit_persist_status"] = _ev_aud.status
            ev_rcpt["audit_event_id"] = str(_ev_aud.event_id) if _ev_aud.event_id else None

        return FinalOfficerDecisionResponse(
            caseId=gid,
            decision=req.decision,
            officialStatus=new_official_status,
            workOrderStatus=new_wo_status,
            threadStatus=thread_status,
            checkpointCursor=cursor,
            reviewPacketId=review_packet_id,
            note=f"Final officer decision '{req.decision}' recorded.",
        )
