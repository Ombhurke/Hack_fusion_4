"""B04 Milestone Notification Delivery package."""

from app.features.v4_notices.service import (
    RECIPIENT_MATRIX,
    TEMPLATE_REVISION_V1,
    TEMPLATES,
    ChannelDeliveryResult,
    MilestoneKind,
    MilestoneNoticeIntent,
    MilestoneNotificationService,
    NoticeDeliveryAdapter,
    build_logical_notice_id,
    render_milestone_message,
)

__all__ = [
    "ChannelDeliveryResult",
    "MilestoneKind",
    "MilestoneNoticeIntent",
    "MilestoneNotificationService",
    "NoticeDeliveryAdapter",
    "RECIPIENT_MATRIX",
    "TEMPLATES",
    "TEMPLATE_REVISION_V1",
    "build_logical_notice_id",
    "render_milestone_message",
]
