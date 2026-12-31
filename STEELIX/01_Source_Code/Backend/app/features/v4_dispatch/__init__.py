"""LokSuno v4 Dispatch and Reply Processing package (Ticket A07)."""

from .classifier import (
    classify_correlated_reply,
    detect_auto_reply,
    strip_untrusted_mail_instructions,
)
from .schemas import (
    B02AttachmentOutcome,
    B02AttachmentPort,
    B02AttachmentResult,
    DispatchCommand,
    DispatchEscalationRecord,
    DispatchRecordView,
    EmailProviderPort,
    EmailSendReceipt,
    InboundReplyResult,
    InboundReplyWebhook,
    ReplyCategory,
    SendMode,
    SendStatus,
    UncertainSendError,
)
from .service import (
    DispatchAndReplyService,
    FakeEmailProvider,
    StubB02AttachmentPort,
    compute_message_digest,
)

__all__ = [
    "B02AttachmentOutcome",
    "B02AttachmentPort",
    "B02AttachmentResult",
    "DispatchAndReplyService",
    "DispatchCommand",
    "DispatchEscalationRecord",
    "DispatchRecordView",
    "EmailProviderPort",
    "EmailSendReceipt",
    "FakeEmailProvider",
    "InboundReplyResult",
    "InboundReplyWebhook",
    "ReplyCategory",
    "SendMode",
    "SendStatus",
    "StubB02AttachmentPort",
    "UncertainSendError",
    "classify_correlated_reply",
    "compute_message_digest",
    "detect_auto_reply",
    "strip_untrusted_mail_instructions",
]
