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
    extract_reply_eta_hint,
    interpret_field_reply,
    is_auto_reply_or_loop,
    is_valid_email,
    neutralize_csv_cell,
)
from app.features.department_ai.gmail_client import generate_rfc822_message_id
from app.features.status_transitions.schemas import TransitionRequest
from app.features.status_transitions.service import transition_grievance_status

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
    email: str
    jurisdictionLabel: str | None = None
    zoneOrWard: str | None = None
    responsibilities: str
    limitations: str | None = None
    availability: str | None = None
    documentVersionId: str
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


class CoordinationCommunicationView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    commId: str
    direction: str
    deliveryStatus: str
    senderEmail: str | None = None
    recipientEmail: str | None = None
    subject: str
    bodyText: str
    interpretation: str | None = None
    interpretationSummary: str | None = None
    etaHint: str | None = None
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


class CoordinationProofSummaryView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    packageId: str
    version: int
    requiresPhoto: bool
    noPhotoNote: str | None = None
    evidenceCount: int = 0
    consultationDueIso: str | None = None


class V4CoordinationSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caseId: str
    trackingRef: str
    officialStatus: str
    departmentCode: str
    departmentId: str
    workOrderTaskId: str | None = None
    workOrderStatus: str | None = None
    workOrderRevision: int = 1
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
    proofSummary: CoordinationProofSummaryView | None = None
    consultationSummary: CoordinationConsultationSummaryView | None = None
    nextRequiredAction: str


class CreateCoordinationDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contactDbId: str = Field(min_length=4, max_length=128)
    subject: str | None = Field(default=None, max_length=220)
    bodyText: str | None = Field(default=None, max_length=8000)
    outboundEmailId: str | None = Field(default=None, max_length=128)
    useDefaultTemplate: bool = True


class ApproveAndSendDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outboundEmailId: str = Field(min_length=4, max_length=128)
    subject: str | None = Field(default=None, max_length=220)
    bodyText: str | None = Field(default=None, max_length=8000)
    ackDueHours: int = Field(default=24, ge=1, le=168)
    commitmentDueHours: int = Field(default=72, ge=1, le=720)
    officerConfirmationNote: str = Field(default="", max_length=500)


class ApproveAndSendDraftResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caseId: str
    outboundEmailId: str
    commId: str
    dispatchId: str | None = None
    sendStatus: str
    providerMessageId: str | None = None
    providerThreadId: str | None = None
    rfc822MessageId: str
    threadStatus: str
    checkpointCursor: str
    ackDueIso: str | None = None
    commitmentDueIso: str | None = None
    errorDetail: str | None = None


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
) -> tuple[Literal["matched", "ambiguous", "not_found"], str, list[MatchedDirectoryContactView]]:
    """Score active directory contacts strictly on role, responsibilities, categories & scope.

    Never scores or deduplicates on email address (multiple distinct contacts may share one).
    """
    if not raw_contacts:
        return (
            "not_found",
            "No active valid-email directory contacts exist for this department.",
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

        ranked.append(
            MatchedDirectoryContactView(
                dbId=str(row["id"]),
                contactId=contact_id,
                fullName=full_name,
                designation=designation,
                fieldTeam=field_team,
                email=str(row["email"]).strip().lower(),
                jurisdictionLabel=str(jurisdiction_label) if jurisdiction_label else None,
                zoneOrWard=str(zone_or_ward) if zone_or_ward else None,
                responsibilities=responsibilities,
                limitations=str(extra.get("limitations")) if extra.get("limitations") else None,
                availability=str(extra.get("availability")) if extra.get("availability") else None,
                documentVersionId=str(row["document_version_id"]),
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
) -> tuple[str, str]:
    """Compose a formal, PII-free, case-specific coordination email draft."""
    loc_parts = [p.strip() for p in (locality, taluka) if p and p.strip()]
    location_label = ", ".join(loc_parts) if loc_parts else "Area as recorded in department queue"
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
                  AND sa.role IN ('officer', 'supervisor', 'admin')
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
                       g.assigned_officer_id::text, g.version
                FROM app.grievances g
                JOIN app.departments d ON d.id = g.department_id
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
            rank = {"admin": 3, "supervisor": 2, "officer": 1}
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
                "top_role": top_role,
            }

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
                   jurisdiction_label, zone_or_ward, extra_attributes
            FROM app.field_contacts
            WHERE department_id = %s::uuid
              AND is_active = true
              AND email_valid = true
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
                SELECT status, epoch, checkpoint_cursor
                FROM app.v4_workflow_threads
                WHERE grievance_id = %s::uuid OR case_id = %s
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (gid, gid),
            ).fetchone()
            wo_row = conn.execute(
                """
                SELECT task_id, status, task_revision, responsible_party_id, due_at
                FROM app.v4_work_order_tasks
                WHERE case_id = %s
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (gid,),
            ).fetchone()
            selected_contact_id = str(wo_row[3]) if (wo_row and wo_row[3]) else None

            raw_contacts = self._load_active_contacts(conn, dept_id)
            match_status, match_note, ranked_contacts = rank_directory_contacts(
                raw_contacts,
                title=g["title"],
                summary=g["public_summary"],
                taluka=g["broad_taluka"],
                locality=g["broad_locality"],
                priority=g["priority"],
                selected_contact_id=selected_contact_id,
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
                       in_reply_to, attachments_json, sent_at, created_at
                FROM app.field_work_communications
                WHERE grievance_id = %s::uuid
                   OR (
                       department_id = %s::uuid
                       AND direction = 'quarantined'
                       AND created_at >= now() - interval '7 days'
                   )
                ORDER BY created_at DESC
                LIMIT 40
                """,
                (gid, dept_id),
            ).fetchall()
            communications: list[CoordinationCommunicationView] = []
            for cr in comm_rows:
                raw_atts = cr[13]
                att_list = (
                    json.loads(raw_atts)
                    if isinstance(raw_atts, str)
                    else (raw_atts if isinstance(raw_atts, list) else [])
                )
                communications.append(
                    CoordinationCommunicationView(
                        commId=str(cr[0]),
                        direction=str(cr[1]),
                        deliveryStatus=str(cr[2]),
                        senderEmail=str(cr[3]) if cr[3] else None,
                        recipientEmail=str(cr[4]) if cr[4] else None,
                        subject=str(cr[5] or ""),
                        bodyText=str(cr[6] or ""),
                        interpretation=str(cr[7]) if cr[7] else None,
                        interpretationSummary=str(cr[8]) if cr[8] else None,
                        etaHint=(
                            extract_reply_eta_hint(str(cr[6] or ""))
                            if str(cr[1]) == "inbound"
                            else None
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

            p_row = conn.execute(
                """
                SELECT p.package_id, p.version, p.requires_photo, p.no_photo_intake_note,
                       p.consultation_due_at,
                       (SELECT count(*) FROM app.v4_proof_evidence e WHERE e.package_id = p.package_id)
                FROM app.v4_proof_packages p
                WHERE p.case_id = %s::uuid
                ORDER BY p.version DESC, p.created_at DESC
                LIMIT 1
                """,
                (gid,),
            ).fetchone()
            proof_summary = (
                CoordinationProofSummaryView(
                    packageId=str(p_row[0]),
                    version=int(p_row[1]),
                    requiresPhoto=bool(p_row[2]),
                    noPhotoNote=str(p_row[3]) if p_row[3] else None,
                    evidenceCount=int(p_row[5] or 0),
                    consultationDueIso=p_row[4].isoformat() if p_row[4] else None,
                )
                if p_row
                else None
            )

            c_row = conn.execute(
                """
                SELECT c.cycle_id, c.status, c.evidence_version, c.citizen_due_at,
                       c.official_sla_due_at,
                       (SELECT count(*) FROM app.v4_consultation_replies r WHERE r.cycle_id = c.cycle_id)
                FROM app.v4_consultation_cycles c
                WHERE c.grievance_id = %s::uuid
                ORDER BY c.created_at DESC
                LIMIT 1
                """,
                (gid,),
            ).fetchone()
            consult_summary: CoordinationConsultationSummaryView | None = None
            if c_row:
                lr = conn.execute(
                    """
                    SELECT outcome, note, server_received_at
                    FROM app.v4_consultation_replies
                    WHERE cycle_id = %s
                    ORDER BY server_received_at DESC
                    LIMIT 1
                    """,
                    (str(c_row[0]),),
                ).fetchone()
                consult_summary = CoordinationConsultationSummaryView(
                    cycleId=str(c_row[0]),
                    status=str(c_row[1]),
                    evidenceVersion=int(c_row[2]),
                    citizenDueIso=c_row[3].isoformat(),
                    officialSlaDueIso=c_row[4].isoformat(),
                    replyCount=int(c_row[5] or 0),
                    latestOutcome=str(lr[0]) if lr else None,
                    latestNote=str(lr[1]) if (lr and lr[1]) else None,
                    latestReceivedAtIso=lr[2].isoformat() if lr else None,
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
            next_req = "Assign officer (if needed) and approve the work order above."
        elif wo_row and str(wo_row[1]) == "APPROVED_FOR_DISPATCH" and not drafts:
            next_req = "Select a matched directory contact and generate a coordination email draft."
        else:
            next_req = "Review case details and choose the next coordination action."

        return V4CoordinationSnapshot(
            caseId=gid,
            trackingRef=g["tracking_ref"],
            officialStatus=g["status"],
            departmentCode=g["department_code"],
            departmentId=dept_id,
            workOrderTaskId=str(wo_row[0]) if wo_row else None,
            workOrderStatus=str(wo_row[1]) if wo_row else None,
            workOrderRevision=int(wo_row[2] or 1) if wo_row else 1,
            epoch=int(t_row[1]) if t_row else 1,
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
            proofSummary=proof_summary,
            consultationSummary=consult_summary,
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

            wo_row = conn.execute(
                """
                SELECT id::text, task_id, incident_id, status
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

            digest = hashlib.sha256(
                f"{wo_task_id}|{recipient_email}|{contact_ver}|v1|{final_subject}|{final_body}".encode()
            ).hexdigest()
            dedup_key = f"disp:{gid}:{outbound_email_id}"
            d_row = conn.execute(
                """
                INSERT INTO app.v4_dispatch_records (
                    work_order_id, task_id, case_id, incident_id, department_id,
                    dispatch_dedup_key, responsible_party_id, recipient_email,
                    contact_version, message_version, message_digest,
                    send_mode, send_status, rfc822_message_id,
                    provider_message_id, provider_thread_id,
                    ack_due_at, commitment_due_at, error_code, error_detail
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s,
                    %s, 'v1', %s,
                    %s, %s, %s,
                    %s, %s,
                    %s, %s, %s, %s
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
                ),
            ).fetchone()
            dispatch_id = str(d_row[0]) if d_row else None

            if send_ok and wo_pk:
                if wo_status in {"PLANNED", "READY", "APPROVED_FOR_DISPATCH", "REWORK_REQUIRED"}:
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
                                    "ack_due_at": ack_due_at.isoformat(),
                                    "commitment_due_at": commitment_due_at.isoformat(),
                                }
                            ),
                        ),
                    )

            if send_ok:
                t_row = conn.execute(
                    """
                    SELECT id::text, epoch, status, checkpoint_cursor, checkpoint_payload
                    FROM app.v4_workflow_threads
                    WHERE grievance_id = %s::uuid OR case_id = %s
                    FOR UPDATE
                    """,
                    (gid, gid),
                ).fetchone()
                if t_row:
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
                        conn.execute(
                            """
                            UPDATE app.v4_workflow_waits
                            SET status = 'CANCELLED', woken_at = now()
                            WHERE thread_id = %s::uuid
                              AND status = 'WAITING'
                              AND resume_event_kind IN (
                                  'FIELD_PROOF_OR_DISPATCH_RESULT',
                                  'contractor.reply_correlated'
                              )
                            """,
                            (tid,),
                        )
                        conn.execute(
                            """
                            INSERT INTO app.v4_workflow_waits (
                                thread_id, case_id, incident_id, cycle_id,
                                wait_kind, resume_event_kind, pinned_epoch,
                                pinned_graph_revision, wake_at, status
                            ) VALUES (
                                %s::uuid, %s, %s, %s,
                                'EVENT_OR_TIMER', 'contractor.reply_correlated', %s,
                                'v4-a07-dispatch-prep-v1', %s, 'WAITING'
                            )
                            """,
                            (tid, gid, inc_id, f"ack:{wo_task_id}", epoch, ack_due_at),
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

    def approve_and_send_draft(
        self,
        actor: AuthenticatedCitizen,
        case_id: str,
        req: ApproveAndSendDraftRequest,
    ) -> ApproveAndSendDraftResponse:
        """Officer approves & dispatches an editable draft through existing Gmail integration."""
        g = self._authorize_staff_case(actor, case_id, require_write=True)
        gid = g["id"]
        dept_id = g["department_id"]
        now = datetime.now(UTC)
        ack_due_at = now + timedelta(hours=req.ackDueHours)
        commitment_due_at = now + timedelta(hours=req.commitmentDueHours)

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
            errorDetail=sent_view.error_detail,
        )

    def sync_and_correlate_replies(
        self, actor: AuthenticatedCitizen, case_id: str
    ) -> SyncRepliesResponse:
        """Pull real Gmail messages and correlate replies STRICTLY by message/thread headers."""
        g = self._authorize_staff_case(actor, case_id, require_write=True)
        gid = g["id"]
        dept_id = g["department_id"]

        with open_backend_service_transaction(self._settings) as conn:
            mailbox = self._mailbox_health(conn, dept_id)
        if not mailbox.connected or not mailbox.mailboxId:
            return SyncRepliesResponse(
                caseId=gid,
                mailboxSynced=False,
                note=mailbox.disabledReason or "Department mailbox is not connected.",
            )

        email_svc = build_department_email_service(self._settings)
        sync_res = email_svc.sync_mailbox_manual(actor, UUID(mailbox.mailboxId))

        correlated = 0
        quarantined = 0
        deduped = 0
        auto_ignored = 0
        woken = 0

        with open_backend_service_transaction(self._settings) as conn:
            items = conn.execute(
                """
                SELECT id::text, provider_message_id, provider_thread_id,
                       rfc822_message_id, in_reply_to, sender_email,
                       subject, raw_body_sanitized, is_auto_reply,
                       is_spoof_suspect, received_at
                FROM app.department_email_intake_items
                WHERE mailbox_connection_id = %s::uuid
                  AND received_at >= now() - interval '30 days'
                ORDER BY received_at ASC
                LIMIT 100
                """,
                (mailbox.mailboxId,),
            ).fetchall()

            for item in items:
                (
                    intake_id,
                    p_msg_id,
                    p_thr_id,
                    rfc_id,
                    in_reply_to,
                    sender,
                    subj,
                    body,
                    is_auto,
                    is_spoof,
                    recv_at,
                ) = item
                p_msg_id_s = str(p_msg_id)
                idem = f"gmail-in:{p_msg_id_s}"
                dup = conn.execute(
                    "SELECT 1 FROM app.field_work_communications WHERE idempotency_key = %s",
                    (idem,),
                ).fetchone()
                if dup is not None:
                    deduped += 1
                    continue

                if is_auto or is_auto_reply_or_loop(
                    sender_email=str(sender or ""),
                    subject=str(subj or ""),
                    body_text=str(body or ""),
                    department_mailbox_email=mailbox.emailAddress,
                ):
                    auto_ignored += 1
                    conn.execute(
                        """
                        INSERT INTO app.field_work_communications (
                            department_id, direction, delivery_status, sender_email,
                            subject, body_text, rfc822_message_id, in_reply_to,
                            provider_thread_id, provider_message_id, interpretation,
                            interpretation_summary, idempotency_key, created_by
                        ) VALUES (
                            %s::uuid, 'quarantined', 'QUARANTINED', %s,
                            %s, %s, %s, %s,
                            %s, %s, 'auto_reply_ignored',
                            'Automated reply/bounce/self-mail ignored.', %s, %s::uuid
                        )
                        ON CONFLICT (idempotency_key) DO NOTHING
                        """,
                        (
                            dept_id,
                            str(sender or "").lower(),
                            str(subj or "")[:300],
                            str(body or "")[:12000],
                            str(rfc_id) if rfc_id else None,
                            str(in_reply_to) if in_reply_to else None,
                            str(p_thr_id) if p_thr_id else None,
                            p_msg_id_s,
                            idem,
                            str(actor.user_id),
                        ),
                    )
                    continue

                # STRICT header/thread correlation — NEVER email address alone!
                match = conn.execute(
                    """
                    SELECT c.field_work_task_id::text, c.grievance_id::text,
                           c.recipient_email, c.rfc822_message_id, c.provider_thread_id,
                           d.id::text, d.work_order_id, d.responsible_party_id
                    FROM app.field_work_communications c
                    LEFT JOIN app.v4_dispatch_records d
                      ON d.rfc822_message_id = c.rfc822_message_id
                    WHERE c.department_id = %s::uuid
                      AND c.direction = 'outbound'
                      AND c.delivery_status IN ('SENT','RECONCILED_ALREADY_SENT')
                      AND (
                          (%s::text IS NOT NULL AND c.provider_thread_id = %s)
                          OR (%s::text IS NOT NULL AND c.rfc822_message_id = %s)
                      )
                    ORDER BY c.sent_at DESC NULLS LAST, c.created_at DESC
                    LIMIT 1
                    """,
                    (
                        dept_id,
                        str(p_thr_id) if p_thr_id else None,
                        str(p_thr_id) if p_thr_id else None,
                        str(in_reply_to) if in_reply_to else None,
                        str(in_reply_to) if in_reply_to else None,
                    ),
                ).fetchone()

                if match is None:
                    quarantined += 1
                    conn.execute(
                        """
                        INSERT INTO app.field_work_communications (
                            department_id, direction, delivery_status, sender_email,
                            subject, body_text, rfc822_message_id, in_reply_to,
                            provider_thread_id, provider_message_id, interpretation,
                            interpretation_summary, quarantine_reason,
                            idempotency_key, created_by
                        ) VALUES (
                            %s::uuid, 'quarantined', 'QUARANTINED', %s,
                            %s, %s, %s, %s,
                            %s, %s, 'spoofed_or_ambiguous',
                            'Inbound message had no matching outbound thread/RFC822 header.',
                            'uncorrelated_header', %s, %s::uuid
                        )
                        ON CONFLICT (idempotency_key) DO NOTHING
                        """,
                        (
                            dept_id,
                            str(sender or "").lower(),
                            str(subj or "")[:300],
                            str(body or "")[:12000],
                            str(rfc_id) if rfc_id else None,
                            str(in_reply_to) if in_reply_to else None,
                            str(p_thr_id) if p_thr_id else None,
                            p_msg_id_s,
                            idem,
                            str(actor.user_id),
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO app.v4_reply_classifications (
                            dispatch_id, webhook_idempotency_key, sender_email,
                            correlation_status, quarantine_reason, reply_category,
                            proof_verified
                        ) VALUES (NULL, %s, %s, 'QUARANTINED', 'uncorrelated_header', 'unrelated', false)
                        ON CONFLICT (webhook_idempotency_key) DO NOTHING
                        """,
                        (idem, str(sender or "").lower()),
                    )
                    continue

                fwt_id, m_gid, expected_sender, _out_rfc, _out_thr, disp_id, wo_id, resp_party = match
                sender_l = str(sender or "").strip().lower()
                if is_spoof or (expected_sender and sender_l != str(expected_sender).strip().lower()):
                    quarantined += 1
                    q_reason = "spoof_suspect" if is_spoof else "sender_mismatch"
                    conn.execute(
                        """
                        INSERT INTO app.field_work_communications (
                            field_work_task_id, grievance_id, department_id,
                            direction, delivery_status, sender_email,
                            subject, body_text, rfc822_message_id, in_reply_to,
                            provider_thread_id, provider_message_id, interpretation,
                            interpretation_summary, quarantine_reason,
                            idempotency_key, created_by
                        ) VALUES (
                            %s::uuid, %s::uuid, %s::uuid,
                            'quarantined', 'QUARANTINED', %s,
                            %s, %s, %s, %s,
                            %s, %s, 'spoofed_or_ambiguous',
                            'Reply failed sender/auth validation; quarantined for officer review.',
                            %s, %s, %s::uuid
                        )
                        ON CONFLICT (idempotency_key) DO NOTHING
                        """,
                        (
                            fwt_id,
                            m_gid,
                            dept_id,
                            sender_l,
                            str(subj or "")[:300],
                            str(body or "")[:12000],
                            str(rfc_id) if rfc_id else None,
                            str(in_reply_to) if in_reply_to else None,
                            str(p_thr_id) if p_thr_id else None,
                            p_msg_id_s,
                            q_reason,
                            idem,
                            str(actor.user_id),
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO app.v4_reply_classifications (
                            dispatch_id, webhook_idempotency_key, sender_email,
                            correlation_status, quarantine_reason, reply_category,
                            proof_verified
                        ) VALUES (%s::uuid, %s, %s, 'QUARANTINED', %s, 'unrelated', false)
                        ON CONFLICT (webhook_idempotency_key) DO NOTHING
                        """,
                        (disp_id, idem, sender_l, q_reason),
                    )
                    continue

                # Validated attachments from department_email_intake_attachments
                att_rows = conn.execute(
                    """
                    SELECT filename, validation_status
                    FROM app.department_email_intake_attachments
                    WHERE intake_item_id = %s::uuid
                    """,
                    (intake_id,),
                ).fetchall()
                valid_atts = [str(r[0]) for r in att_rows if str(r[1]) == "VALIDATED"]
                rejected_atts = [
                    f"{r[0]} ({r[1]})" for r in att_rows if str(r[1]) != "VALIDATED"
                ]

                interp, interp_summary = interpret_field_reply(
                    subject=str(subj or ""),
                    body_text=str(body or ""),
                    attachment_count=len(valid_atts),
                )
                eta_hint = extract_reply_eta_hint(str(body or ""))
                if eta_hint:
                    interp_summary = f"{interp_summary} ETA noted: {eta_hint}."
                if rejected_atts:
                    interp_summary = (
                        f"{interp_summary} Rejected/unsafe attachment(s): {', '.join(rejected_atts)}."
                    )

                in_row = conn.execute(
                    """
                    INSERT INTO app.field_work_communications (
                        field_work_task_id, grievance_id, department_id,
                        direction, delivery_status, sender_email,
                        subject, body_text, rfc822_message_id, in_reply_to,
                        provider_thread_id, provider_message_id, interpretation,
                        interpretation_summary, attachments_json,
                        idempotency_key, created_by
                    ) VALUES (
                        %s::uuid, %s::uuid, %s::uuid,
                        'inbound', 'RECEIVED', %s,
                        %s, %s, %s, %s,
                        %s, %s, %s,
                        %s, %s::jsonb,
                        %s, %s::uuid
                    )
                    ON CONFLICT (idempotency_key) DO NOTHING
                    RETURNING id::text
                    """,
                    (
                        fwt_id,
                        m_gid,
                        dept_id,
                        sender_l,
                        str(subj or "")[:300],
                        str(body or "")[:12000],
                        str(rfc_id) if rfc_id else None,
                        str(in_reply_to) if in_reply_to else None,
                        str(p_thr_id) if p_thr_id else None,
                        p_msg_id_s,
                        interp,
                        interp_summary,
                        json.dumps(valid_atts),
                        idem,
                        str(actor.user_id),
                    ),
                ).fetchone()
                if in_row is None:
                    deduped += 1
                    continue

                correlated += 1
                v4_cat = map_interpretation_to_v4_category(interp)
                att_status = (
                    "ACCEPTED"
                    if valid_atts
                    else ("QUARANTINED" if rejected_atts else "NONE")
                )
                conn.execute(
                    """
                    INSERT INTO app.v4_reply_classifications (
                        dispatch_id, webhook_idempotency_key, sender_email,
                        correlation_status, reply_category, b02_attachment_status,
                        proof_verified
                    ) VALUES (%s::uuid, %s, %s, 'MATCHED', %s, %s, false)
                    ON CONFLICT (webhook_idempotency_key) DO NOTHING
                    """,
                    (disp_id, idem, sender_l, v4_cat, att_status),
                )

                # Update field work task & work order (NEVER auto-close grievance!)
                next_fwt_state = (
                    "READY_FOR_VERIFICATION"
                    if interp == "claimed_completion"
                    else (
                        "WAITING_HUMAN_ACTION"
                        if interp
                        in {
                            "clarification_requested",
                            "unsuccessful_repair",
                            "missing_evidence",
                            "refusal_or_wrong_person",
                            "partial_completion",
                        }
                        else "WAITING_FIELD_RESPONSE"
                    )
                )
                if fwt_id:
                    conn.execute(
                        """
                        UPDATE app.field_work_tasks
                        SET workflow_state = %s,
                            reminder_next_at = CASE
                                WHEN %s IN ('READY_FOR_VERIFICATION','WAITING_HUMAN_ACTION')
                                THEN NULL ELSE reminder_next_at END,
                            updated_at = now()
                        WHERE id = %s::uuid
                          AND workflow_state NOT IN ('COMPLETED','CANCELLED')
                        """,
                        (next_fwt_state, next_fwt_state, fwt_id),
                    )
                next_wo_status = {
                    "acknowledgment": "ACKNOWLEDGED",
                    "work_in_progress": "IN_PROGRESS",
                    "refusal_or_wrong_person": "BLOCKED",
                    "unsuccessful_repair": "FAILED",
                    "clarification_requested": "BLOCKED",
                    "missing_evidence": "IN_PROGRESS",
                    "partial_completion": "IN_PROGRESS",
                    "claimed_completion": "IN_PROGRESS",
                }.get(interp, "ACKNOWLEDGED")
                if wo_id:
                    conn.execute(
                        """
                        UPDATE app.v4_work_order_tasks
                        SET status = %s,
                            receipt_at = COALESCE(receipt_at, %s, now()),
                            updated_at = now()
                        WHERE case_id = %s AND task_id = %s
                          AND status NOT IN ('COMPLETED','CANCELLED')
                        """,
                        (next_wo_status, recv_at, m_gid, wo_id),
                    )

                # Wake exact workflow thread once per correlated reply event
                t_row = conn.execute(
                    """
                    SELECT id::text, epoch, checkpoint_payload
                    FROM app.v4_workflow_threads
                    WHERE grievance_id = %s::uuid OR case_id = %s
                    FOR UPDATE
                    """,
                    (m_gid, m_gid),
                ).fetchone()
                if t_row:
                    tid, epoch, raw_cp = str(t_row[0]), int(t_row[1]), t_row[2]
                    cp = (
                        json.loads(raw_cp)
                        if isinstance(raw_cp, str)
                        else (dict(raw_cp) if raw_cp else {})
                    )
                    ev_id = f"reply:{p_msg_id_s}"
                    conn.execute(
                        """
                        INSERT INTO app.v4_event_inbox (
                            event_id, idempotency_key, kind, case_id, epoch, revision,
                            task_id, correlation_id, policy_version, department_code,
                            payload, occurred_at, processing_status
                        ) VALUES (
                            %s, %s, 'contractor.reply_correlated', %s, %s, 1,
                            %s, %s, 'v4-a07-reply-v1', %s,
                            %s::jsonb, now(), 'CONSUMED'
                        )
                        ON CONFLICT (idempotency_key) DO NOTHING
                        """,
                        (
                            ev_id,
                            ev_id,
                            m_gid,
                            epoch,
                            wo_id,
                            f"corr-{ev_id}",
                            g["department_code"],
                            json.dumps(
                                {
                                    "interpretation": interp,
                                    "v4_category": v4_cat,
                                    "eta_hint": eta_hint,
                                    "valid_attachments": len(valid_atts),
                                    "rejected_attachments": len(rejected_atts),
                                    "responsible_party_id": resp_party,
                                }
                            ),
                        ),
                    )
                    conn.execute(
                        """
                        UPDATE app.v4_workflow_waits
                        SET status = 'WOKEN_BY_EVENT',
                            woke_by_event_id = %s,
                            woken_at = now()
                        WHERE thread_id = %s::uuid
                          AND status = 'WAITING'
                          AND resume_event_kind = 'contractor.reply_correlated'
                        """,
                        (ev_id, tid),
                    )
                    next_cursor = (
                        "a07:REPLY_CLAIMS_COMPLETION"
                        if interp == "claimed_completion"
                        else (
                            "a07:REPLY_NEEDS_OFFICER_ACTION"
                            if interp
                            in {
                                "refusal_or_wrong_person",
                                "clarification_requested",
                                "unsuccessful_repair",
                                "missing_evidence",
                                "partial_completion",
                            }
                            else "a07:FIELD_TEAM_ACKNOWLEDGED"
                        )
                    )
                    cp.update(
                        {
                            "last_reply_interpretation": interp,
                            "last_reply_eta_hint": eta_hint,
                            "last_reply_at": datetime.now(UTC).isoformat(),
                            "next_permitted_action": (
                                "VERIFY_COMPLETION_PROOF_OR_START_CITIZEN_VERIFICATION"
                                if interp == "claimed_completion"
                                else (
                                    "OFFICER_ACTION_REQUIRED_ON_REPLY"
                                    if next_cursor == "a07:REPLY_NEEDS_OFFICER_ACTION"
                                    else "AWAIT_FIELD_COMPLETION_PROOF"
                                )
                            ),
                        }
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
                        (next_cursor, json.dumps(cp), tid),
                    )
                    woken += 1

        note = (
            f"Fetched {sync_res.fetched_count} message(s); correlated {correlated}, "
            f"quarantined {quarantined}, deduplicated {deduped}, "
            f"ignored {auto_ignored} auto-reply(s)."
        )
        return SyncRepliesResponse(
            caseId=gid,
            mailboxSynced=True,
            fetchedCount=sync_res.fetched_count,
            correlatedCount=correlated,
            quarantinedCount=quarantined,
            deduplicatedCount=deduped,
            autoReplyIgnoredCount=auto_ignored,
            wokenThreads=woken,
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
        """Open a citizen verification cycle with separate SLA/ack/committed/citizen dates."""
        g = self._authorize_staff_case(actor, case_id, require_write=True)
        gid = g["id"]
        now = datetime.now(UTC)
        citizen_due = now + timedelta(hours=req.citizenWindowHours)
        official_sla = g["sla_due_at"] or (now + timedelta(days=5))

        with open_backend_service_transaction(self._settings) as conn:
            t_row = conn.execute(
                """
                SELECT id::text, epoch
                FROM app.v4_workflow_threads
                WHERE grievance_id = %s::uuid OR case_id = %s
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (gid, gid),
            ).fetchone()
            epoch = int(t_row[1]) if t_row else 1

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
            ack_due = (d_row[0] if d_row and d_row[0] else now)
            committed_due = (d_row[1] if d_row and d_row[1] else official_sla)

            cycle_id = f"cyc-{g['tracking_ref']}-e{epoch}-v{ev_ver}-{uuid.uuid4().hex[:6]}"
            conn.execute(
                """
                UPDATE app.v4_consultation_cycles
                SET status = 'REPLACED'
                WHERE grievance_id = %s::uuid AND status = 'ACTIVE'
                """,
                (gid,),
            )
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
                    ev_ver,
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

        if g["status"] == "IN_PROGRESS":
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

        return CoordinationConsultationSummaryView(
            cycleId=cycle_id,
            status="ACTIVE",
            evidenceVersion=ev_ver,
            citizenDueIso=citizen_due.isoformat(),
            officialSlaDueIso=official_sla.isoformat(),
            replyCount=0,
        )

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
            p_row = conn.execute(
                """
                SELECT package_id, version, requires_photo, no_photo_intake_note
                FROM app.v4_proof_packages
                WHERE case_id = %s::uuid
                ORDER BY version DESC, created_at DESC
                LIMIT 1
                """,
                (gid,),
            ).fetchone()
            lr = conn.execute(
                """
                SELECT r.outcome
                FROM app.v4_consultation_replies r
                JOIN app.v4_consultation_cycles c ON c.cycle_id = r.cycle_id
                WHERE c.grievance_id = %s::uuid
                ORDER BY r.server_received_at DESC
                LIMIT 1
                """,
                (gid,),
            ).fetchone()
            latest_citizen_outcome = str(lr[0]) if lr else None

            if req.decision == "RESOLVE":
                has_proof = p_row is not None
                has_non_photo_just = bool(
                    req.nonPhotoJustification and len(req.nonPhotoJustification.strip()) >= 10
                )
                if not has_proof and not has_non_photo_just:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=(
                            "Cannot resolve without submitted proof or an explicit non-photo "
                            "justification (minimum 10 characters)."
                        ),
                    )
                if latest_citizen_outcome in {"DENIED", "PARTIAL"} and not (
                    req.overrideDispute and g["top_role"] in {"supervisor", "admin"}
                ):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=(
                            f"Citizen reported '{latest_citizen_outcome}'. "
                            "Request rework, escalate, or obtain supervisor override."
                        ),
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
