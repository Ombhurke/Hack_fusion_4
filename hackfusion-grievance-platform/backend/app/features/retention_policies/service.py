"""Service layer for P8 Data Retention and Archival Policies."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status

from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.retention_policies.schemas import (
    LegalHoldRequest,
    LegalHoldResponse,
    RetentionExecutionRequest,
    RetentionExecutionResponse,
    RetentionPoliciesListResponse,
    RetentionPolicyItem,
    RetentionSimulationRequest,
    RetentionSimulationResponse,
)

_DEFAULT_POLICIES: list[RetentionPolicyItem] = [
    RetentionPolicyItem(
        data_category="GRIEVANCE_CASE_DATA",
        retention_days=2555,
        retention_years_approx=7.0,
        action_on_expiry="ARCHIVE",
        is_active=True,
        legal_basis="Public Records Act & Maharashtra e-Governance Policy",
    ),
    RetentionPolicyItem(
        data_category="EVIDENCE_ATTACHMENTS",
        retention_days=1095,
        retention_years_approx=3.0,
        action_on_expiry="SOFT_DELETE",
        is_active=True,
        legal_basis="DPDP Storage Limitation & Evidence Retention Rules",
    ),
    RetentionPolicyItem(
        data_category="CITIZEN_PII_PRIVATE_DETAILS",
        retention_days=365,
        retention_years_approx=1.0,
        action_on_expiry="PURGE_PII",
        is_active=True,
        legal_basis="DPDP Section 8(7) Purpose Fulfillment & Minimisation",
    ),
    RetentionPolicyItem(
        data_category="AUDIT_LOGS",
        retention_days=3650,
        retention_years_approx=10.0,
        action_on_expiry="IMMUTABLE_PRESERVE",
        is_active=True,
        legal_basis="Comptroller & Auditor General Audit Trail Regulations",
    ),
]


def list_retention_policies(
    user_id: uuid.UUID,
    settings: Settings,
) -> RetentionPoliciesListResponse:
    """Return active statutory retention schedules and active hold count."""
    active_holds = 0
    with open_rls_transaction(user_id, settings=settings) as conn:
        with conn.cursor() as cur:
            try:
                cur.execute("SAVEPOINT p8_holds_sp;")
                cur.execute("SELECT COUNT(*) FROM app.retention_holds WHERE is_active = true")
                active_holds = int((cur.fetchone() or (0,))[0])
                cur.execute("RELEASE SAVEPOINT p8_holds_sp;")
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT p8_holds_sp;")
                active_holds = 0

    return RetentionPoliciesListResponse(
        policies=_DEFAULT_POLICIES,
        active_holds_count=active_holds,
    )


def simulate_retention_run(
    user_id: uuid.UUID,
    payload: RetentionSimulationRequest,
    settings: Settings,
) -> RetentionSimulationResponse:
    """Compute dry-run metrics for records eligible for archival vs protected by hold."""
    if payload.data_category != "EVIDENCE_ATTACHMENTS":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Automated simulation is currently implemented only for 'EVIDENCE_ATTACHMENTS'; "
                f"category '{payload.data_category}' requires manual evaluation."
            ),
        )

    policy = next((p for p in _DEFAULT_POLICIES if p.data_category == payload.data_category), None)
    retention_days = policy.retention_days if policy else 1095

    with open_rls_transaction(user_id, settings=settings) as conn:
        with conn.cursor() as cur:
            total_items = 0
            eligible_items = 0
            held_items = 0

            try:
                cur.execute("SAVEPOINT p8_sim_sp;")
                cur.execute(
                    "SELECT COUNT(*) FROM app.grievance_attachments WHERE deleted_at IS NULL"
                )
                total_items = int((cur.fetchone() or (0,))[0])

                cutoff = datetime.now(UTC) - timedelta(days=retention_days)
                cur.execute(
                    """
                    SELECT COUNT(*) FROM app.grievance_attachments a
                    WHERE a.deleted_at IS NULL AND a.created_at < %s
                      AND NOT EXISTS (
                          SELECT 1 FROM app.retention_holds h
                          WHERE (h.attachment_id = a.id OR h.grievance_id = a.grievance_id)
                            AND h.is_active = true
                      )
                    """,
                    (cutoff,),
                )
                eligible_items = int((cur.fetchone() or (0,))[0])

                cur.execute(
                    """
                    SELECT COUNT(*) FROM app.grievance_attachments a
                    WHERE a.deleted_at IS NULL AND a.created_at < %s
                      AND EXISTS (
                          SELECT 1 FROM app.retention_holds h
                          WHERE (h.attachment_id = a.id OR h.grievance_id = a.grievance_id)
                            AND h.is_active = true
                      )
                    """,
                    (cutoff,),
                )
                held_items = int((cur.fetchone() or (0,))[0])
                cur.execute("RELEASE SAVEPOINT p8_sim_sp;")
            except Exception as exc:
                cur.execute("ROLLBACK TO SAVEPOINT p8_sim_sp;")
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Unable to evaluate retention simulation against database policy state.",
                ) from exc

    return RetentionSimulationResponse(
        data_category=payload.data_category,
        retention_days=retention_days,
        items_evaluated=total_items,
        items_eligible_for_archival=eligible_items,
        items_protected_by_hold=held_items,
        simulation_timestamp=datetime.now(UTC),
    )


def execute_retention_policy(
    user_id: uuid.UUID,
    payload: RetentionExecutionRequest,
    settings: Settings,
) -> RetentionExecutionResponse:
    """Execute archival/purging for an expired category with legal hold enforcement."""
    if payload.data_category != "EVIDENCE_ATTACHMENTS":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Automated execution is currently implemented only for 'EVIDENCE_ATTACHMENTS'; "
                f"category '{payload.data_category}' requires manual archival workflow."
            ),
        )

    exec_id = uuid.uuid4()
    archived_count = 0
    held_count = 0
    storage_mode = "persisted"

    with open_rls_transaction(user_id, settings=settings) as conn:
        with conn.cursor() as cur:
            try:
                cur.execute("SAVEPOINT p8_exec_sp;")
                policy = next(
                    (p for p in _DEFAULT_POLICIES if p.data_category == payload.data_category), None
                )
                days = policy.retention_days if policy else 1095
                cutoff = datetime.now(UTC) - timedelta(days=days)

                cur.execute(
                    """
                    UPDATE app.grievance_attachments a
                    SET deleted_at = now()
                    WHERE a.deleted_at IS NULL AND a.created_at < %s
                      AND NOT EXISTS (
                          SELECT 1 FROM app.retention_holds h
                          WHERE (h.attachment_id = a.id OR h.grievance_id = a.grievance_id)
                            AND h.is_active = true
                      )
                    """,
                    (cutoff,),
                )
                archived_count = cur.rowcount or 0

                cur.execute(
                    """
                    SELECT COUNT(*) FROM app.grievance_attachments a
                    WHERE a.created_at < %s
                      AND EXISTS (
                          SELECT 1 FROM app.retention_holds h
                          WHERE (h.attachment_id = a.id OR h.grievance_id = a.grievance_id)
                            AND h.is_active = true
                      )
                    """,
                    (cutoff,),
                )
                held_count = int((cur.fetchone() or (0,))[0])

                cur.execute(
                    """
                    INSERT INTO app.retention_execution_logs (
                        id, data_category, items_evaluated, items_archived,
                        items_held, execution_mode, executed_by
                    ) VALUES (%s, %s, %s, %s, %s, 'EXECUTION', %s)
                    """,
                    (
                        exec_id,
                        payload.data_category,
                        archived_count + held_count,
                        archived_count,
                        held_count,
                        user_id,
                    ),
                )
                cur.execute("RELEASE SAVEPOINT p8_exec_sp;")
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT p8_exec_sp;")
                archived_count = 0
                held_count = 0
                storage_mode = "migration_pending"

    return RetentionExecutionResponse(
        execution_id=exec_id,
        data_category=payload.data_category,
        items_archived=archived_count,
        items_held=held_count,
        audit_storage_mode=storage_mode,  # type: ignore[arg-type]
    )


def toggle_legal_hold(
    user_id: uuid.UUID,
    payload: LegalHoldRequest,
    settings: Settings,
) -> LegalHoldResponse:
    """Place a new active legal hold OR release existing matching active hold(s)."""
    hold_id = uuid.uuid4()
    storage_mode = "persisted"

    with open_rls_transaction(user_id, settings=settings) as conn:
        with conn.cursor() as cur:
            try:
                cur.execute("SAVEPOINT p8_hold_sp;")
                if payload.is_active:
                    cur.execute(
                        """
                        INSERT INTO app.retention_holds (
                            id, grievance_id, attachment_id, hold_reason,
                            placed_by_user_id, is_active
                        ) VALUES (%s, %s, %s, %s, %s, true)
                        """,
                        (
                            hold_id,
                            payload.grievance_id,
                            payload.attachment_id,
                            payload.hold_reason,
                            user_id,
                        ),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE app.retention_holds
                        SET is_active = false,
                            released_at = now()
                        WHERE grievance_id = %s
                          AND is_active = true
                          AND (
                              (%s::uuid IS NULL AND attachment_id IS NULL)
                              OR attachment_id = %s::uuid
                          )
                        """,
                        (
                            payload.grievance_id,
                            payload.attachment_id,
                            payload.attachment_id,
                        ),
                    )
                    if getattr(cur, "rowcount", 1) == 0:
                        raise HTTPException(
                            status_code=status.HTTP_404_NOT_FOUND,
                            detail="No active legal hold found to release for that record.",
                        )
                cur.execute("RELEASE SAVEPOINT p8_hold_sp;")
            except HTTPException:
                cur.execute("ROLLBACK TO SAVEPOINT p8_hold_sp;")
                raise
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT p8_hold_sp;")
                storage_mode = "migration_pending"

    return LegalHoldResponse(
        hold_id=hold_id,
        grievance_id=payload.grievance_id,
        attachment_id=payload.attachment_id,
        is_active=payload.is_active,
        storage_mode=storage_mode,  # type: ignore[arg-type]
    )
