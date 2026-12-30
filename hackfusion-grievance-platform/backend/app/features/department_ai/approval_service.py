"""Phase 4 Human Approval Service for gated Department AI actions."""

from __future__ import annotations

import logging
from collections.abc import Callable
from uuid import UUID

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings, get_settings
from app.features.department_ai.action_policy_and_execution import Phase4Repository
from app.features.department_ai.phase4_repository import PostgresPhase4Repository
from app.features.department_ai.phase4_schemas import (
    AiActionApprovalRecord,
    ApprovalDecisionRequest,
    ApprovalDecisionResponse,
    PaginatedApprovalsResponse,
)


class AiApprovalService:
    """Coordinates listing and atomic single-execution approval/rejection of AI action proposals."""

    def __init__(
        self,
        repo: Phase4Repository,
        on_email_approval_executed: Callable[[AuthenticatedCitizen, UUID], None] | None = None,
        on_communication_approval_executed: Callable[[AuthenticatedCitizen, AiActionApprovalRecord], None] | None = None,
    ) -> None:
        self._repo = repo
        self._on_email_approval_executed = on_email_approval_executed
        self._on_communication_approval_executed = on_communication_approval_executed

    def list_approvals(
        self,
        actor: AuthenticatedCitizen,
        *,
        status_filter: str = "all",
        grievance_ref_or_id: str | None = None,
    ) -> list[AiActionApprovalRecord]:
        return self._repo.list_approvals(
            actor.user_id,
            status_filter=status_filter,
            grievance_ref_or_id=grievance_ref_or_id,
        )

    def list_approvals_paged(
        self,
        actor: AuthenticatedCitizen,
        *,
        status_filter: str = "all",
        grievance_ref_or_id: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> PaginatedApprovalsResponse:
        return self._repo.list_approvals_paged(
            actor.user_id,
            status_filter=status_filter,
            grievance_ref_or_id=grievance_ref_or_id,
            limit=limit,
            offset=offset,
        )

    def get_approval(
        self, actor: AuthenticatedCitizen, approval_id: UUID
    ) -> AiActionApprovalRecord:
        return self._repo.get_approval(actor.user_id, approval_id)

    def decide_approval(
        self,
        actor: AuthenticatedCitizen,
        approval_id: UUID,
        payload: ApprovalDecisionRequest,
    ) -> ApprovalDecisionResponse:
        approval, executed, work_item = self._repo.decide_and_execute_approval(
            actor.user_id,
            approval_id,
            payload,
        )
        if (
            approval.action_type == "PROPOSE_COMMUNICATION"
            and approval.status == "APPROVED"
            and self._on_communication_approval_executed is not None
        ):
            self._on_communication_approval_executed(actor, approval)
            approval = self._repo.get_approval(actor.user_id, approval.id)
            exec_res = dict(approval.execution_result or {})
            executed = bool(approval.status == "EXECUTED" and exec_res.get("dispatched", True))
            if approval.work_item_id is not None:
                work_item = self._repo.get_work_item_detail(actor.user_id, approval.work_item_id)
        if (
            approval.action_type == "SEND_DEPARTMENT_EMAIL"
            and approval.status == "APPROVED"
            and self._on_email_approval_executed is not None
        ):
            self._on_email_approval_executed(actor, approval.id)
            approval = self._repo.get_approval(actor.user_id, approval.id)
            executed = approval.status == "EXECUTED"
            if approval.work_item_id is not None:
                work_item = self._repo.get_work_item_detail(actor.user_id, approval.work_item_id)
        events = self._repo.list_execution_events(actor.user_id, grievance_id=approval.grievance_id)
        try:
            from app.features.department_ai.continuation_service import record_domain_continuation

            if approval.status in {"APPROVED", "EXECUTED", "REJECTED"}:
                accepted = approval.status != "REJECTED"
                item = work_item.work_item if work_item else None
                # Never emit continuation resume if PROPOSE_COMMUNICATION did not actually dispatch.
                if approval.action_type == "PROPOSE_COMMUNICATION" and accepted and not executed:
                    resumed = None
                else:
                    # SQL already creates the exact resume job for an approved checkpoint.
                    # Never enqueue a second job just because the approved action executed.
                    resumed = item and item.status == "QUEUED_FOR_EMPLOYEE" and item.workflow_job_id
                record_domain_continuation(
                    event_id=f"approval:{approval.id}:{'accepted' if accepted else 'rejected'}",
                    grievance_id=str(approval.grievance_id),
                    trigger="approval_accepted" if accepted else "approval_rejected",
                    previous_version=max(1, approval.expected_case_version or 1),
                    current_version=max(1, approval.expected_case_version or 1),
                    work_item_id=str(approval.work_item_id) if approval.work_item_id else None,
                    execution_completed=bool(
                        accepted and executed and item and item.status == "COMPLETED"
                    ),
                    durable_enqueue=bool(resumed if accepted else approval.work_item_id),
                    enqueue_fn=(lambda **_: str(resumed)) if accepted and resumed else None,
                )
        except Exception:
            logging.getLogger(__name__).warning("Could not record approval continuation")
        return ApprovalDecisionResponse(
            approval=approval,
            execution_performed=executed,
            resumed_work_item=work_item,
            execution_events=events,
        )


def build_ai_approval_service(
    settings: Settings | None = None,
    *,
    repo: Phase4Repository | None = None,
    email_gateway: object | None = None,
    whatsapp_gateway: object | None = None,
    voice_gateway: object | None = None,
    email_service_factory: Callable[[Settings], object] | None = None,
    voice_store_factory: Callable[[Settings], object] | None = None,
    comm_tx_factory: object | None = None,
    comm_state_loader: object | None = None,
    comm_resume_emitter: object | None = None,
) -> AiApprovalService:
    """Production approval service wiring email, WhatsApp, voice, and canonical V4 wake."""
    from app.features.department_ai.employee_comm_orchestrator import (
        default_email_gateway,
        default_voice_gateway,
        execute_approved_communication_proposal,
    )

    cfg = settings or get_settings()

    def _dispatch_email(actor: AuthenticatedCitizen, approval_id: UUID) -> None:
        from app.features.department_ai.email_service import build_department_email_service

        svc = email_service_factory(cfg) if email_service_factory else build_department_email_service(cfg)
        svc.execute_by_approval_id(actor, approval_id)  # type: ignore[attr-defined]

    resolved_email_gateway = email_gateway or (
        lambda **kw: default_email_gateway(
            **kw, email_service_factory=email_service_factory
        )
    )
    resolved_voice_gateway = voice_gateway or (
        lambda **kw: default_voice_gateway(
            **kw, voice_store_factory=voice_store_factory
        )
    )

    def _dispatch_communication(
        actor: AuthenticatedCitizen, approval: AiActionApprovalRecord
    ) -> None:
        execute_approved_communication_proposal(
            actor,
            approval,
            cfg,
            tx_factory=comm_tx_factory,
            state_loader=comm_state_loader,
            email_gateway=resolved_email_gateway,
            whatsapp_gateway=whatsapp_gateway,
            voice_gateway=resolved_voice_gateway,
            resume_emitter=comm_resume_emitter,
        )

    return AiApprovalService(
        repo=repo or PostgresPhase4Repository(cfg),
        on_email_approval_executed=_dispatch_email,
        on_communication_approval_executed=_dispatch_communication,
    )
