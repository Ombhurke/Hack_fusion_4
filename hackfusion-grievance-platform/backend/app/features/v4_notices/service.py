"""B04 Milestone Notification Delivery templates, recipient matrix, and C7 receipts.

Reuses `app.features.notifications.service.sanitize_operational_message` for PII scrubbing.
Never addresses live recipients in synthetic/test mode; keeps sent vs delivered distinct.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.features.notifications.service import sanitize_operational_message
from app.features.v4_notices.repository import NoticeReceiptRepositoryPort
from contracts.v4 import (
    C7NotificationReceipt,
    DeliveryChannel,
    LocaleCode,
    ReceiptStatus,
    TraceVisibility,
)

MilestoneKind = Literal[
    "assignment",
    "acknowledgement",
    "proof_review",
    "consultation",
    "additional_work",
    "decision",
    "dispute",
    "reassignment",
    "recurrence",
]

AudienceRole = Literal["citizen_owner", "assigned_officer", "supervisor", "admin"]

RECIPIENT_MATRIX: dict[MilestoneKind, tuple[AudienceRole, ...]] = {
    "assignment": ("assigned_officer", "citizen_owner"),
    "acknowledgement": ("citizen_owner",),
    "proof_review": ("assigned_officer", "supervisor"),
    "consultation": ("citizen_owner",),
    "additional_work": ("assigned_officer", "supervisor"),
    "decision": ("citizen_owner", "assigned_officer"),
    "dispute": ("supervisor", "assigned_officer"),
    "reassignment": ("assigned_officer", "supervisor"),
    "recurrence": ("supervisor",),
}

TEMPLATE_REVISION_V1 = "v4-notice-tpl-1.0.0"

# Trilingual safe templates — explicitly say "Repair reported • please verify" pre-resolution
# and keep general incident restoration distinct from a recipient's unresolved case.
TEMPLATES: dict[tuple[MilestoneKind, LocaleCode], str] = {
    ("consultation", "en"): "Repair reported • please verify for case {ref}. Due: {due}.",
    ("consultation", "hi"): "मरम्मत की सूचना दी गई • कृपया केस {ref} की पुष्टि करें। अंतिम तिथि: {due}।",
    ("consultation", "mr"): "दुरुस्ती नोंदवली • कृपया प्रकरण {ref} ची पडताळणी करा. अंतिम तारीख: {due}.",
    ("decision", "en"): "Official decision recorded for case {ref}: {outcome}.",
    ("decision", "hi"): "केस {ref} के लिए आधिकारिक निर्णय दर्ज: {outcome}।",
    ("decision", "mr"): "प्रकरण {ref} साठी अधिकृत निर्णय नोंदवला: {outcome}.",
    ("assignment", "en"): "Case {ref} assigned for action.",
    ("assignment", "hi"): "केस {ref} कार्रवाई के लिए सौंपा गया।",
    ("assignment", "mr"): "प्रकरण {ref} कार्यवाहीसाठी सोपवले गेले.",
    ("acknowledgement", "en"): "Case {ref} received and acknowledged.",
    ("acknowledgement", "hi"): "केस {ref} प्राप्त और दर्ज किया गया।",
    ("acknowledgement", "mr"): "प्रकरण {ref} प्राप्त व नोंदवले गेले.",
    ("proof_review", "en"): "Proof package ready for review on case {ref}.",
    ("proof_review", "hi"): "केस {ref} का प्रमाण समीक्षा हेतु तैयार है।",
    ("proof_review", "mr"): "प्रकरण {ref} चा पुरावा पुनरावलोकनासाठी तयार आहे.",
    ("additional_work", "en"): "Additional work requested for case {ref}.",
    ("additional_work", "hi"): "केस {ref} के लिए अतिरिक्त कार्य अपेक्षित है।",
    ("additional_work", "mr"): "प्रकरण {ref} साठी अतिरिक्त काम आवश्यक आहे.",
    ("dispute", "en"): "Dispute recorded on case {ref}; routed for authorized review.",
    ("dispute", "hi"): "केस {ref} पर आपत्ति दर्ज; अधिकृत समीक्षा हेतु भेजा गया।",
    ("dispute", "mr"): "प्रकरण {ref} वर आक्षेप नोंदवला; अधिकृत पुनरावलोकनासाठी पाठवले.",
    ("reassignment", "en"): "Case {ref} ownership reassigned under policy.",
    ("reassignment", "hi"): "केस {ref} नीति के अनुसार पुनः आवंटित किया गया।",
    ("reassignment", "mr"): "प्रकरण {ref} धोरणानुसार पुन्हा सोपवले गेले.",
    ("recurrence", "en"): "Possible recurrence flagged for review near case {ref}.",
    ("recurrence", "hi"): "केस {ref} के पास संभावित पुनरावृत्ति समीक्षा हेतु चिह्नित।",
    ("recurrence", "mr"): "प्रकरण {ref} जवळ संभाव्य पुनरावृत्ती पुनरावलोकनासाठी चिन्हांकित.",
}

_PARTIAL_RESTORATION_NOTE: dict[LocaleCode, str] = {
    "en": " General incident restoration reported separately; your case remains unresolved.",
    "hi": " सामान्य सुधार अलग से दर्ज है; आपका केस अभी अनसुलझा है।",
    "mr": " सामान्य दुरुस्ती स्वतंत्रपणे नोंदवली आहे; तुमचे प्रकरण अद्याप प्रलंबित आहे.",
}


class MilestoneNoticeIntent(BaseModel):
    """Notification intent persisted inside the committing event transaction."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=4, max_length=128)
    case_id: str = Field(min_length=4, max_length=128)
    tracking_ref: str = Field(min_length=3, max_length=64)
    cycle_id: str = Field(default="cyc-0", min_length=1, max_length=64)
    milestone: MilestoneKind
    recipient_key: str = Field(min_length=3, max_length=160)
    recipient_role: AudienceRole
    channel: DeliveryChannel
    language: LocaleCode = "en"
    opted_in: bool = True
    canonical_committed: bool = True
    partial_incident_recipient_unresolved: bool = False
    due_label: str = ""
    outcome_label: str = ""
    template_revision: str = TEMPLATE_REVISION_V1


class ChannelDeliveryResult(BaseModel):
    """Result from a pluggable delivery adapter (never called live in synthetic tests)."""

    model_config = ConfigDict(extra="forbid")

    status: ReceiptStatus
    delivered_at: datetime | None = None
    error_class: str | None = None


class NoticeDeliveryAdapter(Protocol):
    def send(
        self,
        *,
        logical_notice_id: str,
        channel: DeliveryChannel,
        audience_key: str,
        rendered_message: str,
    ) -> ChannelDeliveryResult: ...

    def reconcile(self, *, logical_notice_id: str) -> ChannelDeliveryResult | None: ...


def build_logical_notice_id(intent: MilestoneNoticeIntent) -> str:
    return (
        f"ntc:{intent.event_id}:{intent.recipient_key}:{intent.channel}:{intent.cycle_id}"
    )[:128]


def render_milestone_message(intent: MilestoneNoticeIntent) -> str:
    tpl = TEMPLATES[(intent.milestone, intent.language)]
    msg = tpl.format(
        ref=intent.tracking_ref,
        due=intent.due_label or "TBD",
        outcome=intent.outcome_label or "updated",
    )
    if intent.partial_incident_recipient_unresolved:
        msg += _PARTIAL_RESTORATION_NOTE[intent.language]
    return sanitize_operational_message(msg, max_len=400)


class MilestoneNotificationService:
    """Idempotent milestone notice dispatcher producing canonical C7 receipts."""

    def __init__(
        self,
        delivery_adapter: NoticeDeliveryAdapter | None = None,
        *,
        repository: NoticeReceiptRepositoryPort | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        from app.features.v4_notices.repository import InMemoryNoticeReceiptRepository

        self._adapter = delivery_adapter
        self._repo: NoticeReceiptRepositoryPort = repository or InMemoryNoticeReceiptRepository()
        self._clock = clock or (lambda: datetime.now(UTC))

    def dispatch_intent(self, intent: MilestoneNoticeIntent) -> C7NotificationReceipt:
        """Process one intent idempotently; never mutates/retries grievance transitions."""
        logical_id = build_logical_notice_id(intent)

        # Replay strictly returns the frozen original template revision & receipt state.
        existing = self._repo.get_receipt(logical_id)
        if existing is not None:
            return existing

        now = self._clock()
        visibility: TraceVisibility = (
            "citizen_owner" if intent.recipient_role == "citizen_owner" else "staff_scoped"
        )
        frozen_tpl = (
            self._repo.get_frozen_template_rev(logical_id) or intent.template_revision
        )

        # Verify role scope against recipient matrix.
        allowed_roles = RECIPIENT_MATRIX[intent.milestone]
        if intent.recipient_role not in allowed_roles:
            receipt = C7NotificationReceipt(
                action_id=f"act_{uuid.uuid4().hex[:12]}",
                logical_notice_id=logical_id,
                channel=intent.channel,
                audience_key=intent.recipient_key,
                visibility=visibility,
                redacted_facts={"milestone": intent.milestone, "reason": "role_not_eligible"},
                receipt_status="suppressed",
                recorded_at=now,
                error_class="AUDIENCE_ROLE_NOT_ALLOWED",
                template_revision=frozen_tpl,
            )
            self._repo.save_receipt(
                receipt,
                frozen_template_rev=frozen_tpl,
                grievance_id=intent.case_id,
            )
            return receipt

        # Never alert officer/citizen for an uncommitted transition.
        if not intent.canonical_committed:
            receipt = C7NotificationReceipt(
                action_id=f"act_{uuid.uuid4().hex[:12]}",
                logical_notice_id=logical_id,
                channel=intent.channel,
                audience_key=intent.recipient_key,
                visibility=visibility,
                redacted_facts={"milestone": intent.milestone, "reason": "uncommitted_event"},
                receipt_status="queued",
                recorded_at=now,
                error_class="AWAITING_CANONICAL_COMMIT",
                template_revision=frozen_tpl,
            )
            self._repo.save_receipt(
                receipt,
                frozen_template_rev=frozen_tpl,
                grievance_id=intent.case_id,
            )
            return receipt

        # Respect recipient opt-out (external channels suppressed; in_app remains available).
        if not intent.opted_in and intent.channel != "in_app":
            receipt = C7NotificationReceipt(
                action_id=f"act_{uuid.uuid4().hex[:12]}",
                logical_notice_id=logical_id,
                channel=intent.channel,
                audience_key=intent.recipient_key,
                visibility=visibility,
                redacted_facts={"milestone": intent.milestone, "reason": "recipient_opted_out"},
                receipt_status="suppressed",
                recorded_at=now,
                error_class="OPTED_OUT",
                template_revision=frozen_tpl,
            )
            self._repo.save_receipt(
                receipt,
                frozen_template_rev=frozen_tpl,
                grievance_id=intent.case_id,
            )
            return receipt

        rendered = render_milestone_message(intent)
        if intent.channel == "in_app":
            receipt = C7NotificationReceipt(
                action_id=f"act_{uuid.uuid4().hex[:12]}",
                logical_notice_id=logical_id,
                channel="in_app",
                audience_key=intent.recipient_key,
                visibility=visibility,
                redacted_facts={
                    "milestone": intent.milestone,
                    "ref": intent.tracking_ref,
                    "message": rendered,
                },
                receipt_status="delivered",
                recorded_at=now,
                delivered_at=now,
                template_revision=frozen_tpl,
            )
            self._repo.save_receipt(
                receipt,
                frozen_template_rev=frozen_tpl,
                grievance_id=intent.case_id,
            )
            return receipt

        if self._adapter is None or intent.channel == "webhook_disabled":
            receipt = C7NotificationReceipt(
                action_id=f"act_{uuid.uuid4().hex[:12]}",
                logical_notice_id=logical_id,
                channel=intent.channel,
                audience_key=intent.recipient_key,
                visibility=visibility,
                redacted_facts={"milestone": intent.milestone, "ref": intent.tracking_ref},
                receipt_status="failed",
                recorded_at=now,
                error_class="CHANNEL_DISABLED_MANUAL_FALLBACK",
                template_revision=frozen_tpl,
            )
            self._repo.save_receipt(
                receipt,
                frozen_template_rev=frozen_tpl,
                grievance_id=intent.case_id,
            )
            return receipt

        res = self._adapter.send(
            logical_notice_id=logical_id,
            channel=intent.channel,
            audience_key=intent.recipient_key,
            rendered_message=rendered,
        )
        receipt = C7NotificationReceipt(
            action_id=f"act_{uuid.uuid4().hex[:12]}",
            logical_notice_id=logical_id,
            channel=intent.channel,
            audience_key=intent.recipient_key,
            visibility=visibility,
            redacted_facts={
                "milestone": intent.milestone,
                "ref": intent.tracking_ref,
                "message": rendered,
            },
            receipt_status=res.status,
            recorded_at=now,
            delivered_at=res.delivered_at if res.status == "delivered" else None,
            error_class=res.error_class,
            template_revision=frozen_tpl,
        )
        self._repo.save_receipt(
            receipt,
            frozen_template_rev=frozen_tpl,
            grievance_id=intent.case_id,
        )
        return receipt

    def reconcile_uncertain(self, logical_notice_id: str) -> C7NotificationReceipt:
        """Reconcile an uncertain receipt before any retry attempt (never blind resend)."""
        current = self._repo.get_receipt(logical_notice_id)
        if current is None:
            raise KeyError(f"Unknown logical_notice_id: {logical_notice_id}")
        if current.receipt_status != "uncertain" or self._adapter is None:
            return current
        reconciled = self._adapter.reconcile(logical_notice_id=logical_notice_id)
        if reconciled is None:
            return current
        updated = current.model_copy(
            update={
                "receipt_status": reconciled.status,
                "delivered_at": reconciled.delivered_at
                if reconciled.status == "delivered"
                else None,
                "error_class": reconciled.error_class,
                "recorded_at": self._clock(),
            }
        )
        self._repo.save_receipt(updated, frozen_template_rev=updated.template_revision)
        return updated

    def list_receipts(self) -> list[C7NotificationReceipt]:
        return self._repo.list_receipts()

    def list_receipts_for_case(self, case_id: str) -> list[C7NotificationReceipt]:
        return self._repo.list_receipts_for_case(case_id)
