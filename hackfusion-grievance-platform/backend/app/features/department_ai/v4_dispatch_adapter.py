"""Adapter binding A06 work-order plans and EmailOutboundMixin into A07 DispatchAndReplyService."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.core.auth import AuthenticatedCitizen
from app.features.v4_dispatch import DispatchCommand
from app.features.v4_task_plan import DispatchRequestPacket


def dispatch_command_from_a06(
    packet: DispatchRequestPacket,
    *,
    recipient_email: str,
    contact_version: str,
    subject: str,
    body_text: str,
    is_synthetic: bool = False,
) -> DispatchCommand:
    """Convert an approved A06 DispatchRequestPacket cleanly into an A07 DispatchCommand."""
    return DispatchCommand(
        work_order_id=packet.work_order_id,
        task_id=packet.task_id,
        case_id=packet.case_id,
        incident_id=packet.incident_id,
        department_id=packet.department_id,
        dispatch_dedup_key=packet.dispatch_dedup_key,
        responsible_party_id=packet.responsible_party_id,
        recipient_email=recipient_email,
        contact_version=contact_version,
        message_version=packet.message_version,
        subject=subject,
        body_text=body_text,
        commitment_due_at=packet.due_at,
        is_synthetic=is_synthetic,
    )


def execute_bound_outbound_send(
    email_service: Any,
    actor: AuthenticatedCitizen,
    outbound_email_id: UUID,
) -> Any:
    """Delegate approved fieldwork draft send through the existing execute_approved_email_send."""
    return email_service.execute_approved_email_send(actor, outbound_email_id)
