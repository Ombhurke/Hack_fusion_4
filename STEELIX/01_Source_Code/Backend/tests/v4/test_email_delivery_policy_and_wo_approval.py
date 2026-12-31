"""Tests for fail-closed email delivery policy and V4 work-order approval/resume."""

from __future__ import annotations

from uuid import UUID

import pytest
from fastapi import HTTPException

from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction
from app.core.email_delivery_policy import (
    EmailDeliveryBlockedError,
    describe_email_delivery_mode,
    enforce_email_delivery_policy,
)
from app.features.v4_workspace.live_integration import PostgresWorkspaceDataProvider
from app.features.v4_workspace.router import WorkOrderDecisionRequest


def test_email_delivery_policy_fails_closed_by_default() -> None:
    cfg = Settings(app_env="development")
    assert cfg.email_delivery_mode == "disabled"
    with pytest.raises(EmailDeliveryBlockedError) as exc:
        enforce_email_delivery_policy(cfg, to_email="contractor@example.org")
    assert exc.value.error_code == "EMAIL_DELIVERY_DISABLED"
    assert "disabled" in describe_email_delivery_mode(cfg).lower()


def test_email_delivery_policy_blocks_sandbox_in_production_and_empty_allowlist() -> None:
    prod_cfg = Settings(
        app_env="production",
        email_delivery_mode="sandbox",
        email_sandbox_allowlist="qa-sandbox@example.org",
    )
    with pytest.raises(EmailDeliveryBlockedError) as exc:
        enforce_email_delivery_policy(prod_cfg, to_email="contractor@example.org")
    assert exc.value.error_code == "EMAIL_SANDBOX_FORBIDDEN_IN_PRODUCTION"

    empty_cfg = Settings(
        app_env="development",
        email_delivery_mode="sandbox",
        email_sandbox_allowlist="   ",
    )
    with pytest.raises(EmailDeliveryBlockedError) as exc2:
        enforce_email_delivery_policy(empty_cfg, to_email="contractor@example.org")
    assert exc2.value.error_code == "EMAIL_SANDBOX_ALLOWLIST_INVALID"

    bad_cfg = Settings(
        app_env="development",
        email_delivery_mode="sandbox",
        email_sandbox_allowlist="not-an-email",
    )
    with pytest.raises(EmailDeliveryBlockedError) as exc3:
        enforce_email_delivery_policy(bad_cfg, to_email="contractor@example.org")
    assert exc3.value.error_code == "EMAIL_SANDBOX_ALLOWLIST_INVALID"


def test_email_delivery_policy_redirects_to_cc_bcc_safely_in_sandbox() -> None:
    cfg = Settings(
        app_env="development",
        email_delivery_mode="sandbox",
        email_sandbox_allowlist="sandbox-inbox@example.org",
    )
    decision = enforce_email_delivery_policy(
        cfg,
        to_email="vendor@external.example",
        cc_emails=("cc1@external.example", "sandbox-inbox@example.org"),
        bcc_emails=("secret@external.example",),
    )
    assert decision.mode == "sandbox"
    assert decision.redirected is True
    assert decision.intended_to == "vendor@external.example"
    assert decision.intended_cc == ("cc1@external.example", "sandbox-inbox@example.org")
    assert decision.intended_bcc == ("secret@external.example",)
    assert decision.actual_to == "sandbox-inbox@example.org"
    assert decision.actual_cc == ("sandbox-inbox@example.org",)
    assert decision.actual_bcc == ()
    # Safe description never leaks the raw allowlisted address.
    assert "sandbox-inbox@example.org" not in describe_email_delivery_mode(cfg)


def test_real_pg_work_order_approval_and_fencing_rolled_back() -> None:
    """Verifies real LS-2026-34B4FD2D projection & atomic approval/resume in a rolled-back tx."""
    settings = get_settings()
    if not settings.database_url:
        pytest.skip("DATABASE_URL not configured")

    with open_backend_service_transaction(settings) as conn:
        row = conn.execute(
            """
            SELECT id::text, assigned_officer_id::text
            FROM app.grievances
            WHERE tracking_ref = 'LS-2026-34B4FD2D'
            """
        ).fetchone()
        if row is None or row[1] is None:
            pytest.skip("LS-2026-34B4FD2D not assigned in current test DB")
        gid, officer_id = str(row[0]), str(row[1])
        provider = PostgresWorkspaceDataProvider(conn, settings=settings)

        # Projection reflects canonical assigned officer (not stale UNASSIGNED_REVIEW_QUEUE).
        ws = provider.load_case_workspace(case_id=gid, role="officer", actor_id=officer_id)
        assert ws is not None
        assert ws.workOrder is not None
        assert ws.workOrder.status in {"PLANNED", "REWORK_REQUIRED"}
        assert ws.workOrder.owningOfficerId == officer_id
        assert "UNASSIGNED_OFFICER" not in ws.workOrder.blockerReasons
        assert ws.capabilities.canManageWorkOrder is True
        assert ws.nextPermittedAction is not None
        assert "Approve internal inspection task" in ws.nextPermittedAction

        # Citizen role is strictly forbidden from deciding work orders.
        with pytest.raises(HTTPException) as exc_cit:
            provider.decide_work_order(
                case_id=gid,
                role="citizen",
                actor_id=officer_id,
                request=WorkOrderDecisionRequest(
                    taskId=ws.workOrder.taskId,
                    expectedTaskRevision=ws.workOrder.taskRevision,
                    expectedEpoch=ws.epoch,
                    decision="APPROVE",
                    rationale="Unauthorized citizen attempt",
                ),
            )
        assert exc_cit.value.status_code == 403

        # Stale revision rejected with 409.
        with pytest.raises(HTTPException) as exc_stale:
            provider.decide_work_order(
                case_id=gid,
                role="officer",
                actor_id=officer_id,
                request=WorkOrderDecisionRequest(
                    taskId=ws.workOrder.taskId,
                    expectedTaskRevision=ws.workOrder.taskRevision + 9,
                    expectedEpoch=ws.epoch,
                    decision="APPROVE",
                    rationale="Stale revision check",
                ),
            )
        assert exc_stale.value.status_code == 409

        # Atomic APPROVE inside a savepoint so we never mutate live case state in tests.
        conn.execute("SAVEPOINT sp_wo_approve_test")
        try:
            res = provider.decide_work_order(
                case_id=gid,
                role="officer",
                actor_id=officer_id,
                request=WorkOrderDecisionRequest(
                    taskId=ws.workOrder.taskId,
                    expectedTaskRevision=ws.workOrder.taskRevision,
                    expectedEpoch=ws.epoch,
                    decision="APPROVE",
                    rationale="Approved for internal water-pressure inspection.",
                ),
            )
            assert res.status == "APPROVED_FOR_DISPATCH"
            assert res.officerReviewed is True
            assert res.owningOfficerId == officer_id
            assert res.taskRevision == ws.workOrder.taskRevision + 1
            assert res.threadStatus == "READY"
            assert res.checkpointCursor == "a06:WORK_ORDER_APPROVED"
            assert res.resumeJobId is not None
            UUID(res.resumeJobId)

            # Re-approval rejected with 409 (no duplicate resume/job).
            with pytest.raises(HTTPException) as exc_dup:
                provider.decide_work_order(
                    case_id=gid,
                    role="officer",
                    actor_id=officer_id,
                    request=WorkOrderDecisionRequest(
                        taskId=ws.workOrder.taskId,
                        expectedTaskRevision=ws.workOrder.taskRevision,
                        expectedEpoch=ws.epoch,
                        decision="APPROVE",
                        rationale="Duplicate approval attempt",
                    ),
                )
            assert exc_dup.value.status_code == 409
        finally:
            conn.execute("ROLLBACK TO SAVEPOINT sp_wo_approve_test")
