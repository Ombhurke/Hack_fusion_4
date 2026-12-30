"""Steward A11 live FastAPI dependency wiring for all eight scoped B v4 routers."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, Literal, cast
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, status

from app.core.auth import AuthenticatedCitizen, get_citizen_bearer_token, get_current_citizen
from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction, open_rls_transaction
from app.features.v4_consultation.postgres_repository import PostgresConsultationRepository
from app.features.v4_consultation.router import (
    ConsultationCallerScope,
    ConsultationRole,
    get_consultation_caller_scope,
    get_consultation_service,
)
from app.features.v4_consultation.router import router as v4_consultation_router
from app.features.v4_consultation.service import ConsultationCycleService
from app.features.v4_coverage.postgres_repository import PostgresCoverageSnapshotRepository
from app.features.v4_coverage.repository import CoverageSnapshotRepositoryPort
from app.features.v4_coverage.router import (
    CoverageCallerRole,
    CoverageCallerScope,
    get_coverage_caller_scope,
    get_coverage_repository,
)
from app.features.v4_coverage.router import router as v4_coverage_router
from app.features.v4_notices.postgres_repository import PostgresNoticeReceiptRepository
from app.features.v4_notices.router import (
    NoticeCallerRole,
    NoticesCallerScope,
    get_notices_caller_scope,
    get_notices_service,
)
from app.features.v4_notices.router import router as v4_notices_router
from app.features.v4_notices.service import MilestoneNotificationService
from app.features.v4_proof.postgres_repository import PostgresProofRepository
from app.features.v4_proof.router import (
    ProofCallerScope,
    get_proof_caller_scope,
    get_v4_proof_service,
)
from app.features.v4_proof.router import router as v4_proof_router
from app.features.v4_proof.schemas import AudienceScope
from app.features.v4_proof.service import PrivateProofIntakeService, PrivateProofStoragePort
from app.features.v4_recurrence.postgres_repository import PostgresRecurrenceRepository
from app.features.v4_recurrence.router import (
    RecurrenceCallerRole,
    RecurrenceCallerScope,
    get_recurrence_caller_scope,
    get_recurrence_service,
)
from app.features.v4_recurrence.router import router as v4_recurrence_router
from app.features.v4_recurrence.service import RecurrenceWatchService
from app.features.v4_review.postgres_repository import PostgresReviewDeskRepository
from app.features.v4_review.router import (
    ReviewCallerScope,
    ReviewRole,
    get_review_caller_scope,
    get_review_service,
)
from app.features.v4_review.router import router as v4_review_router
from app.features.v4_review.service import IndependentReviewDeskService
from app.features.v4_studio.router import (
    EmployeeRevisionBackendPort,
    StudioCallerAuthority,
    get_employee_revision_backend,
    get_studio_caller_authority,
)
from app.features.v4_studio.router import router as v4_studio_router
from app.features.v4_studio.service import (
    DeptCode,
    EmployeePolicyDraft,
    EmployeePolicyStudioService,
    PolicyValidationReport,
    PublishedPolicyRevision,
)
from app.features.v4_workspace.router import (
    V4WorkspaceCasePayload,
    WorkOrderDecisionRequest,
    WorkOrderDecisionResponse,
    WorkspaceCallerScope,
    WorkspaceCapabilities,
    WorkspaceCaseDataProvider,
    WorkspaceConsultationView,
    WorkspaceProofPackageView,
    WorkspaceRole,
    WorkspaceWorkOrderView,
    get_workspace_caller_scope,
    get_workspace_data_provider,
)
from app.features.v4_workspace.router import router as v4_workspace_router
from app.services.evidence_service import StorageGateway, SupabaseStorageGateway
from contracts.v4 import ContractRejectionError

_ROLE_RANK = {"admin": 2, "officer": 1}


def _require_database_url(settings: Settings) -> str:
    if not settings.database_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Live PostgreSQL database URL is not configured for v4 runtime.",
        )
    return settings.database_url


def _resolve_actor_scope_from_db(
    citizen: AuthenticatedCitizen,
    settings: Settings,
) -> tuple[WorkspaceRole, set[str], dict[str, str], set[DeptCode]]:
    """Derive verified staff/citizen role and authorized case IDs via PostgreSQL RLS."""
    _require_database_url(settings)
    with open_rls_transaction(citizen.user_id, settings) as conn:
        role_rows = conn.execute(
            """
            SELECT sa.role, sa.department_id, COALESCE(d.source_department_id, '')
            FROM app.staff_assignments sa
            LEFT JOIN app.departments d ON d.id = sa.department_id
            WHERE sa.user_id = %s
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'admin')
            """,
            (citizen.user_id,),
        ).fetchall()

        top_role: WorkspaceRole = "citizen"
        allowed_depts: set[DeptCode] = set()
        if role_rows:
            best = max(role_rows, key=lambda r: _ROLE_RANK.get(str(r[0]), 0))
            top_role = cast(WorkspaceRole, str(best[0]))
            for row in role_rows:
                code = str(row[2] or "").upper()
                if code in {"D001", "D002", "D003", "D005"}:
                    allowed_depts.add(cast(DeptCode, code))
            if top_role == "admin":
                allowed_depts = {"D001", "D002", "D003", "D005"}

        g_rows = conn.execute(
            """
            SELECT id::text, citizen_user_id::text
            FROM app.grievances
            """
        ).fetchall()
        authorized_cases = {str(r[0]) for r in g_rows}
        case_owners = {str(r[0]): str(r[1]) for r in g_rows if r[1] is not None}
        return top_role, authorized_cases, case_owners, allowed_depts


def _resolve_workspace_scope(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> WorkspaceCallerScope:
    top_role, cases, _, _ = _resolve_actor_scope_from_db(citizen, settings)
    return WorkspaceCallerScope(
        actor_id=str(citizen.user_id),
        verified_role=top_role,
        authorized_case_ids=cases,
    )


def _resolve_proof_scope(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ProofCallerScope:
    top_role, cases, _, _ = _resolve_actor_scope_from_db(citizen, settings)
    scope: AudienceScope = (
        "admin"
        if top_role == "admin"
        else ("officer" if top_role == "officer" else "citizen_owner")
    )
    return ProofCallerScope(
        actor_id=str(citizen.user_id),
        role_scope=scope,
        authorized_case_ids=cases,
    )


def _resolve_notices_scope(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> NoticesCallerScope:
    top_role, cases, _, _ = _resolve_actor_scope_from_db(citizen, settings)
    mapped: NoticeCallerRole = (
        "citizen_owner" if top_role == "citizen" else cast(NoticeCallerRole, top_role)
    )
    return NoticesCallerScope(
        actor_id=str(citizen.user_id),
        role_scope=mapped,
        authorized_case_ids=cases,
    )


def _resolve_consultation_scope(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ConsultationCallerScope:
    top_role, cases, owners, _ = _resolve_actor_scope_from_db(citizen, settings)
    mapped: ConsultationRole = (
        "citizen_owner" if top_role == "citizen" else cast(ConsultationRole, top_role)
    )
    return ConsultationCallerScope(
        actor_id=str(citizen.user_id),
        role_scope=mapped,
        authorized_case_ids=cases,
        case_owner_ids=owners,
    )


def _resolve_coverage_scope(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> CoverageCallerScope:
    top_role, cases, _, _ = _resolve_actor_scope_from_db(citizen, settings)
    mapped: CoverageCallerRole = (
        "citizen_owner" if top_role == "citizen" else cast(CoverageCallerRole, top_role)
    )
    cycle_ids: set[str] = set()
    if cases:
        with open_rls_transaction(citizen.user_id, settings) as conn:
            rows = conn.execute(
                """
                SELECT c.cycle_id
                FROM app.v4_consultation_cycles c
                JOIN app.grievances g ON g.id = c.grievance_id
                WHERE g.id::text = ANY(%s)
                """,
                (sorted(cases),),
            ).fetchall()
            cycle_ids = {str(r[0]) for r in rows}
    return CoverageCallerScope(
        actor_id=str(citizen.user_id),
        role_scope=mapped,
        authorized_cycle_ids=cycle_ids,
    )


def _resolve_review_scope(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> ReviewCallerScope:
    top_role, cases, _, _ = _resolve_actor_scope_from_db(citizen, settings)
    if top_role not in {"officer", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Independent review desk requires officer or admin authority.",
        )
    rev_role: ReviewRole = "platform_admin" if top_role == "admin" else "independent_reviewer"
    return ReviewCallerScope(
        actor_id=str(citizen.user_id),
        reviewer_role=rev_role,
        authorized_case_ids=cases,
    )


def _resolve_recurrence_scope(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> RecurrenceCallerScope:
    top_role, cases, _, _ = _resolve_actor_scope_from_db(citizen, settings)
    mapped: RecurrenceCallerRole = (
        "citizen_owner" if top_role == "citizen" else cast(RecurrenceCallerRole, top_role)
    )
    return RecurrenceCallerScope(
        actor_id=str(citizen.user_id),
        role_scope=mapped,
        authorized_case_ids=cases,
    )


def _resolve_studio_authority(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> StudioCallerAuthority:
    top_role, _, _, depts = _resolve_actor_scope_from_db(citizen, settings)
    if top_role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Employee Policy Studio mutations require platform administrator role.",
        )
    return StudioCallerAuthority(
        actor_id=str(citizen.user_id),
        role="platform_admin",
        allowed_department_codes=depts,
    )


class SupabasePrivateProofStorageAdapter(PrivateProofStoragePort):
    """Bridges B02 PrivateProofStoragePort onto live SupabaseStorageGateway."""

    def __init__(
        self,
        gateway: StorageGateway,
        *,
        bucket: str,
        bearer_token: str,
    ) -> None:
        self._gateway = gateway
        self._bucket = bucket
        self._token = bearer_token
        self._known_keys: set[str] = set()

    def put_private(self, key: str, content: bytes, mime_type: str) -> None:
        self._gateway.upload_object(
            bucket=self._bucket,
            object_key=key,
            data=content,
            content_type=mime_type,
            citizen_token=self._token,
        )
        self._known_keys.add(key)

    def get_private(self, key: str) -> bytes:
        return self._gateway.download_object(
            bucket=self._bucket,
            object_key=key,
            citizen_token=self._token,
        )

    def exists(self, key: str) -> bool:
        if key in self._known_keys:
            return True
        try:
            self._gateway.download_object(
                bucket=self._bucket,
                object_key=key,
                citizen_token=self._token,
            )
            self._known_keys.add(key)
            return True
        except HTTPException as exc:
            if exc.status_code == status.HTTP_404_NOT_FOUND:
                return False
            raise

    def delete_staged(self, key: str) -> bool:
        self._gateway.delete_object(
            bucket=self._bucket,
            object_key=key,
            citizen_token=self._token,
        )
        self._known_keys.discard(key)
        return True

    def issue_signed_url(self, key: str, *, ttl_seconds: int) -> str:
        return self._gateway.create_signed_url(
            bucket=self._bucket,
            object_key=key,
            expires_in_seconds=ttl_seconds,
            citizen_token=self._token,
        )


class PostgresWorkspaceDataProvider(WorkspaceCaseDataProvider):
    """Reads unified A+B canonical case, thread, decision, consultation, proof & review state."""

    def __init__(self, conn: Any, settings: Settings | None = None) -> None:
        self._conn = conn
        self._settings = settings

    def load_case_workspace(
        self,
        *,
        case_id: str,
        role: WorkspaceRole,
        actor_id: str,
    ) -> V4WorkspaceCasePayload | None:
        _ = actor_id
        g_row = self._conn.execute(
            """
            SELECT id::text, tracking_ref, status, version, sla_due_at, assigned_officer_id::text
            FROM app.grievances
            WHERE id::text = %s
            """,
            (case_id,),
        ).fetchone()
        if g_row is None:
            return None

        t_row = self._conn.execute(
            """
            SELECT epoch
            FROM app.v4_workflow_threads
            WHERE case_id = %s
            """,
            (case_id,),
        ).fetchone()
        epoch = int(t_row[0]) if t_row is not None else 1

        d_row = self._conn.execute(
            """
            SELECT controlling_rule_id, all_blockers
            FROM app.v4_decision_packets
            WHERE case_id = %s
            ORDER BY version DESC, created_at DESC
            LIMIT 1
            """,
            (case_id,),
        ).fetchone()
        blocker_summary = None
        if d_row is not None and d_row[1]:
            raw_blockers = d_row[1]
            if isinstance(raw_blockers, str):
                raw_blockers = json.loads(raw_blockers)
            if isinstance(raw_blockers, list) and raw_blockers:
                blocker_summary = f"{d_row[0]}: {', '.join(str(b) for b in raw_blockers)}"

        c_row = self._conn.execute(
            """
            SELECT cycle_id, evidence_version, official_sla_due_at,
                   acknowledgement_due_at, committed_completion_at, citizen_due_at, status
            FROM app.v4_consultation_cycles
            WHERE grievance_id::text = %s AND epoch = %s AND status <> 'REPLACED'
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (case_id, epoch),
        ).fetchone()
        consultation_view = (
            WorkspaceConsultationView(
                cycleId=str(c_row[0]),
                evidenceVersion=int(c_row[1]),
                officialSlaDueIso=c_row[2].isoformat(),
                acknowledgementDueIso=c_row[3].isoformat(),
                committedCompletionIso=c_row[4].isoformat(),
                citizenDueIso=c_row[5].isoformat(),
            )
            if c_row is not None
            else None
        )

        p_row = self._conn.execute(
            """
            SELECT package_id, version, attempt_number, cycle_id,
                   requires_photo, consultation_due_at
            FROM app.v4_proof_packages
            WHERE case_id::text = %s
            ORDER BY version DESC, created_at DESC
            LIMIT 1
            """,
            (case_id,),
        ).fetchone()
        proof_view = (
            WorkspaceProofPackageView(
                packageId=str(p_row[0]),
                version=int(p_row[1]),
                attemptNumber=int(p_row[2]),
                cycleId=str(p_row[3]) if p_row[3] is not None else None,
                requiresPhoto=bool(p_row[4]),
                consultationDueIso=p_row[5].isoformat() if p_row[5] is not None else None,
            )
            if p_row is not None
            else None
        )

        t_row = self._conn.execute(
            """
            SELECT status, epoch, revision, checkpoint_cursor, checkpoint_payload
            FROM app.v4_workflow_threads
            WHERE grievance_id = %s::uuid OR case_id = %s
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (case_id, case_id),
        ).fetchone()
        w_row = self._conn.execute(
            """
            SELECT wait_kind, resume_event_kind, wake_at
            FROM app.v4_workflow_waits
            WHERE case_id = %s AND status = 'WAITING'
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (case_id,),
        ).fetchone()
        elig_row = self._conn.execute(
            """
            SELECT outcome, exclusions
            FROM app.v4_eligibility_decisions
            WHERE case_id = %s
            ORDER BY epoch DESC, created_at DESC
            LIMIT 1
            """,
            (case_id,),
        ).fetchone()
        wo_row = self._conn.execute(
            """
            SELECT id::text, task_id, plan_id::text, title, work_code, status,
                   task_revision, officer_reviewed, owning_officer_id,
                   responsible_party_id, due_at, blocker_reasons
            FROM app.v4_work_order_tasks
            WHERE case_id = %s
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (case_id,),
        ).fetchone()

        from app.core.email_delivery_policy import describe_email_delivery_mode

        is_staff = role in {"officer", "admin"}
        is_reviewer = role in {"officer", "admin"}
        canonical_assigned = str(g_row[5]) if g_row[5] is not None else None
        delivery_notice = (
            describe_email_delivery_mode(self._settings)
            if (is_staff and self._settings is not None)
            else None
        )

        next_action = (
            "Pending workflow initialization" if is_staff else "Submitted for department review"
        )
        owner_label = f"Officer {canonical_assigned[:8]}" if canonical_assigned else "Unassigned"
        if t_row is not None:
            t_status = str(t_row[0])
            t_cursor = str(t_row[3] or "")
            raw_cp = t_row[4]
            cp = (
                json.loads(raw_cp)
                if isinstance(raw_cp, str)
                else (raw_cp if isinstance(raw_cp, dict) else {})
            )
            cp_next = str(cp.get("next_permitted_action") or "").strip()
            cp_blocker = str(cp.get("blocker_summary") or "").strip()
            if cp_blocker and not blocker_summary and is_staff:
                parts = [p.strip() for p in cp_blocker.split(";") if p.strip()]
                if canonical_assigned:
                    parts = [p for p in parts if p != "UNASSIGNED_OFFICER"]
                blocker_summary = "; ".join(parts) if parts else None
            if elig_row is not None and is_staff:
                elig_outcome = str(elig_row[0])
                raw_excl = elig_row[1]
                excl_list = (
                    json.loads(raw_excl)
                    if isinstance(raw_excl, str)
                    else (raw_excl if isinstance(raw_excl, list) else [])
                )
                if canonical_assigned:
                    excl_list = [x for x in excl_list if str(x) != "UNASSIGNED_OFFICER"]
                if elig_outcome != "ELIGIBLE" and excl_list and not blocker_summary:
                    joined = ", ".join(str(x) for x in excl_list)
                    blocker_summary = f"Manual routing ({elig_outcome}): {joined}"

            if t_cursor == "a06:AWAITING_OFFICER_APPROVAL" and t_status == "WAITING":
                if is_staff:
                    if wo_row is not None and str(wo_row[5]) in {"PLANNED", "REWORK_REQUIRED"}:
                        next_action = (
                            f"Approve internal inspection task ({wo_row[1]})"
                            if canonical_assigned
                            else f"Assign officer and approve internal task ({wo_row[1]})"
                        )
                    else:
                        next_action = "Approve internal work order for inspection"
                else:
                    next_action = "Awaiting department officer approval of inspection plan"
            elif t_cursor == "a07:AWAITING_DISPATCH_OR_FIELD_PROOF" and t_status == "WAITING":
                next_action = (
                    "Select a directory contact to draft a coordination email, or submit field proof"
                    if is_staff
                    else "Department preparing field coordination"
                )
            elif t_cursor == "a07:AWAITING_FIELD_RESPONSE" and t_status == "WAITING":
                next_action = (
                    "Waiting for field reply — click Sync Replies to check Gmail or submit proof"
                    if is_staff
                    else "Field team contacted; awaiting update"
                )
            elif t_cursor == "a07:FIELD_TEAM_ACKNOWLEDGED" and t_status == "WAITING":
                next_action = (
                    "Field team acknowledged; monitor ETA or submit inspection proof"
                    if is_staff
                    else "Field team acknowledged request and scheduled inspection"
                )
            elif t_cursor == "a07:REPLY_CLAIMS_COMPLETION" and t_status == "WAITING":
                next_action = (
                    "Field reply claims completion — verify proof, start citizen verification, or decide"
                    if is_staff
                    else "Field team reported completion; officer verification in progress"
                )
            elif t_cursor == "a07:REPLY_WITH_EVIDENCE_READY_FOR_VERIFICATION" and t_status == "WAITING":
                next_action = (
                    "Validated evidence received — start citizen verification or inspect before resolving"
                    if is_staff
                    else "Department submitted evidence; citizen verification pending"
                )
            elif t_cursor == "a07:REPLY_CLAIMS_COMPLETION_NO_PROOF" and t_status == "WAITING":
                next_action = (
                    "Completion claimed without proof attachment — request proof or verify before resolving"
                    if is_staff
                    else "Field team reported completion; department verification pending"
                )
            elif t_cursor == "a07:REPLY_NEEDS_OFFICER_ACTION" and t_status == "WAITING":
                next_action = (
                    "Officer action required on field reply (clarification, refusal, or partial work)"
                    if is_staff
                    else "Department officer reviewing field update"
                )
            elif t_cursor == "a07:PROOF_READY_FOR_VERIFICATION" and t_status == "WAITING":
                next_action = (
                    "Proof submitted — start citizen verification or record final officer decision"
                    if is_staff
                    else "Inspection proof submitted; verification pending"
                )
            elif t_cursor == "b05:AWAITING_CITIZEN_VERIFICATION" and t_status == "WAITING":
                next_action = (
                    "Awaiting citizen verification response (silence does not close the case)"
                    if is_staff
                    else "Please verify whether the issue is resolved"
                )
            elif t_cursor == "b05:CITIZEN_CONFIRMED_READY_FOR_OFFICER_FINAL" and t_status == "WAITING":
                next_action = (
                    "Citizen confirmed resolution — review evidence policy and record final officer decision"
                    if is_staff
                    else "Your confirmation was recorded; officer final review is pending"
                )
            elif t_cursor == "b05:CITIZEN_DISPUTED_ACTION_REQUIRED" and t_status == "WAITING":
                next_action = (
                    "Citizen reported partial or unresolved issue — request rework or escalate"
                    if is_staff
                    else "Your dispute was recorded; department follow-up is required"
                )
            elif t_cursor == "b05:CITIZEN_UNCERTAIN_OR_LATE_REVIEW" and t_status == "WAITING":
                next_action = (
                    "Citizen response was uncertain or late — manual officer review required"
                    if is_staff
                    else "Your response was recorded for department officer review"
                )
            elif t_cursor == "b05:CITIZEN_TIMEOUT_ESCALATED_REVIEW" and t_status == "WAITING":
                next_action = (
                    "Citizen verification window expired with no reply — escalated for review (not auto-resolved)"
                    if is_staff
                    else "Verification window ended; escalated for department review"
                )
            elif t_cursor == "a08:OFFICER_RESOLVED":
                next_action = (
                    "Resolved by authorized officer decision"
                    if is_staff
                    else "Issue marked resolved by department officer"
                )
            elif t_cursor == "b07:ESCALATED_FOR_INDEPENDENT_REVIEW":
                next_action = (
                    "Escalated for independent officer/admin review"
                    if is_staff
                    else "Escalated for senior department review"
                )
            elif t_cursor == "a06:CHANGES_REQUESTED" and t_status == "WAITING":
                next_action = (
                    "Revise and re-approve internal inspection work order"
                    if is_staff
                    else "Inspection plan under department revision"
                )
            elif t_cursor == "a06:WORK_ORDER_CANCELLED" and t_status == "WAITING":
                next_action = (
                    "Work order cancelled — create revised routing plan"
                    if is_staff
                    else "Department reviewing next routing step"
                )
            elif t_cursor == "a03:NEEDS_CLARIFICATION" and t_status == "WAITING":
                next_action = (
                    "Awaiting citizen clarification or location confirmation"
                    if is_staff
                    else "Provide requested location or issue clarification"
                )
            elif t_cursor == "a03:IMMEDIATE_HUMAN_QUEUE" and t_status == "WAITING":
                next_action = (
                    "Urgent/sensitive case — authorized officer review required"
                    if is_staff
                    else "Prioritized for department officer review"
                )
            elif t_cursor == "a03:INVESTIGATED_READY" and t_status == "COMPLETED":
                next_action = (
                    "Continuation required: run A04/A05 incident & eligibility planning"
                    if is_staff
                    else "Initial department assessment complete; planning next step"
                )
                if is_staff and not blocker_summary:
                    blocker_summary = (
                        "Investigation finished without advancing to A04/A05 planning."
                    )
            elif w_row is not None and is_staff:
                next_action = f"Waiting for event: {w_row[1] or w_row[0]}"
            elif cp_next and is_staff:
                next_action = cp_next.replace("_", " ").capitalize()
            elif t_status == "READY" and is_staff:
                next_action = f"Queued for V4 step ({t_cursor or 'pending'})"
            elif not is_staff:
                canon_st = str(g_row[2] or "").upper()
                if canon_st in {"RESOLVED", "CLOSED"}:
                    next_action = "Review resolution details and provide feedback"
                elif canon_st == "SUBMITTED":
                    next_action = "Submitted — awaiting initial department routing"
                elif canon_st == "TRIAGE_PENDING":
                    next_action = "Under initial review — awaiting department routing and officer review"
                    if not blocker_summary:
                        blocker_summary = (
                            "Initial automated routing is pending or requires manual officer review."
                        )
                else:
                    next_action = "Department verification and resolution work in progress"

            if wo_row is not None and is_staff and wo_row[8]:
                if canonical_assigned:
                    owner_label = f"Officer {canonical_assigned[:8]}"
                else:
                    owner_str = str(wo_row[8])
                    owner_label = (
                        "Unassigned review queue"
                        if owner_str == "UNASSIGNED_REVIEW_QUEUE"
                        else f"Officer {owner_str[:8]}"
                    )

        work_order_view: WorkspaceWorkOrderView | None = None
        if wo_row is not None and is_staff:
            raw_blockers = wo_row[11]
            parsed_blockers = (
                json.loads(raw_blockers)
                if isinstance(raw_blockers, str)
                else (raw_blockers if isinstance(raw_blockers, list) else [])
            )
            eff_blockers = [
                str(b)
                for b in parsed_blockers
                if not (canonical_assigned and str(b) == "UNASSIGNED_OFFICER")
            ]
            eff_owner = canonical_assigned or (
                str(wo_row[8])
                if wo_row[8] and str(wo_row[8]) != "UNASSIGNED_REVIEW_QUEUE"
                else None
            )
            work_order_view = WorkspaceWorkOrderView(
                taskId=str(wo_row[1]),
                planId=str(wo_row[2]),
                title=str(wo_row[3]),
                workCode=str(wo_row[4]),
                status=str(wo_row[5]),
                taskRevision=int(wo_row[6] or 1),
                officerReviewed=bool(wo_row[7]),
                owningOfficerId=eff_owner,
                responsiblePartyId=str(wo_row[9]) if wo_row[9] is not None else None,
                dueIso=wo_row[10].isoformat() if wo_row[10] is not None else None,
                blockerReasons=eff_blockers,
                deliveryOverrideNotice=delivery_notice,
            )

        can_manage_wo = (
            is_staff
            and work_order_view is not None
            and work_order_view.status in {"PLANNED", "REWORK_REQUIRED"}
        )

        return V4WorkspaceCasePayload(
            caseId=str(g_row[0]),
            trackingRef=str(g_row[1]),
            epoch=epoch,
            revision=int(g_row[3] or 1),
            officialStatus=str(g_row[2]),
            role=role,
            ownerLabel=owner_label,
            blockerSummary=blocker_summary,
            nextPermittedAction=next_action,
            slaDueIso=g_row[4].isoformat() if g_row[4] is not None else None,
            consultation=consultation_view,
            proofPackage=proof_view,
            workOrder=work_order_view,
            capabilities=WorkspaceCapabilities(
                canUploadProof=(role in {"citizen", "officer", "admin"}),
                canSubmitConsultation=(
                    role == "citizen" and c_row is not None and c_row[6] == "ACTIVE"
                    and g_row[2] not in ("RESOLVED", "CLOSED")
                ),
                canViewNotices=True,
                canViewCoverage=is_staff and consultation_view is not None,
                canSubmitReview=is_reviewer,
                canViewRecurrence=is_staff,
                canManageWorkOrder=can_manage_wo,
            ),
        )

    def decide_work_order(
        self,
        *,
        case_id: str,
        role: WorkspaceRole,
        actor_id: str,
        request: WorkOrderDecisionRequest,
    ) -> WorkOrderDecisionResponse:
        """Atomically approve, request changes, or cancel a work order and wake the thread."""
        from app.core.email_delivery_policy import describe_email_delivery_mode

        if role not in {"officer", "admin"}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only authorized staff may decide work orders.",
            )
        g_row = self._conn.execute(
            """
            SELECT id::text, department_id::text, assigned_officer_id::text, tracking_ref,
                   status, version
            FROM app.grievances
            WHERE id::text = %s OR tracking_ref = %s
            LIMIT 1 FOR UPDATE
            """,
            (case_id, case_id),
        ).fetchone()
        if g_row is None:
            raise HTTPException(status_code=404, detail=f"Case '{case_id}' not found.")
        gid, dept_uuid, assigned_officer_id, _tracking_ref = (
            str(g_row[0]),
            str(g_row[1]),
            str(g_row[2]) if g_row[2] is not None else None,
            str(g_row[3]),
        )

        case_status, case_version = str(g_row[4]), int(g_row[5])
        if case_status in {"RESOLVED", "CLOSED", "REJECTED", "WITHDRAWN"}:
            raise HTTPException(status_code=409, detail="This grievance is no longer open.")

        wo_row = self._conn.execute(
            """
            SELECT id::text, task_id, status, task_revision, incident_id, blocker_reasons
            FROM app.v4_work_order_tasks
            WHERE case_id = %s AND task_id = %s
            FOR UPDATE
            """,
            (gid, request.taskId),
        ).fetchone()
        if wo_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Work order '{request.taskId}' not found for this case.",
            )
        wo_pk, task_id, cur_status, cur_rev, inc_id, raw_blockers = (
            str(wo_row[0]),
            str(wo_row[1]),
            str(wo_row[2]),
            int(wo_row[3] or 1),
            str(wo_row[4]) if wo_row[4] is not None else None,
            wo_row[5],
        )
        if cur_rev != request.expectedTaskRevision:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Stale work order revision (expected r{request.expectedTaskRevision}, "
                    f"current r{cur_rev}). Refresh and try again."
                ),
            )
        if cur_status not in {"PLANNED", "REWORK_REQUIRED"}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Work order in status '{cur_status}' cannot accept '{request.decision}'.",
            )

        t_row = self._conn.execute(
            """
            SELECT id::text, epoch, department_code, status, checkpoint_payload
            FROM app.v4_workflow_threads
            WHERE grievance_id = %s::uuid OR case_id = %s
            FOR UPDATE
            """,
            (gid, gid),
        ).fetchone()
        if t_row is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="No active V4 workflow thread exists for this case.",
            )
        thread_id, epoch, dept_code = str(t_row[0]), int(t_row[1]), str(t_row[2])
        if epoch != request.expectedEpoch:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Stale case epoch (expected e{request.expectedEpoch}, current e{epoch}). "
                    "Refresh before acting."
                ),
            )

        if request.decision == "APPROVE" and not assigned_officer_id:
            # An eligible officer can take responsibility in the approval transaction.
            # A scoped admin cannot silently act as a department officer.
            assigned = self._conn.execute(
                """
                UPDATE app.grievances g
                SET assigned_officer_id = %s::uuid,
                    status = CASE WHEN status IN ('SUBMITTED','TRIAGE_PENDING')
                                  THEN 'ASSIGNED' ELSE status END,
                    version = version + 1, updated_at = now()
                WHERE g.id = %s::uuid AND g.assigned_officer_id IS NULL
                  AND EXISTS (
                    SELECT 1 FROM app.staff_assignments sa
                    WHERE sa.user_id = %s::uuid AND sa.role = 'officer'
                      AND sa.department_id = g.department_id AND sa.is_active
                      AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
                      AND COALESCE(sa.availability_status, 'AVAILABLE') = 'AVAILABLE'
                      AND (sa.expires_at IS NULL OR sa.expires_at > now())
                  )
                RETURNING status, version
                """, (actor_id, gid, actor_id),
            ).fetchone() if role == "officer" else None
            if not assigned:
                raise HTTPException(status_code=409, detail="Assign an available department officer first.")
            assigned_officer_id = actor_id
            self._conn.execute(
                """UPDATE app.ai_action_approvals
                   SET status = 'EXPIRED', updated_at = now(),
                       decision_note = 'Superseded by officer assignment during work order approval.'
                   WHERE grievance_id = %s::uuid AND action_type = 'PROPOSE_ASSIGNMENT'
                     AND status = 'PENDING'""",
                (gid,),
            )
            case_version = int(assigned[1])
            if assigned[0] != case_status:
                self._conn.execute(
                    """INSERT INTO app.grievance_status_history
                       (grievance_id, from_status, to_status, changed_by_user_id, actor_kind, reason_code, safe_note)
                       VALUES (%s::uuid, %s, %s, %s::uuid, 'officer', 'OFFICER_ACCEPTED_FOR_PROCESSING',
                               'Officer took responsibility when approving the field inspection.')""",
                    (gid, case_status, assigned[0], actor_id),
                )

        parsed_blockers = (
            json.loads(raw_blockers)
            if isinstance(raw_blockers, str)
            else (raw_blockers if isinstance(raw_blockers, list) else [])
        )
        synced_blockers = [
            str(b)
            for b in parsed_blockers
            if not (assigned_officer_id and str(b) == "UNASSIGNED_OFFICER")
        ]
        new_owner = assigned_officer_id or "UNASSIGNED_REVIEW_QUEUE"
        new_rev = cur_rev + 1
        event_id = f"wo-dec:{gid}:{task_id}:r{cur_rev}:{request.decision}"
        corr_id = f"corr-{event_id}"

        if request.decision == "APPROVE":
            new_status = "APPROVED_FOR_DISPATCH"
            next_cursor = "a06:WORK_ORDER_APPROVED"
            next_thread_status = "READY"
            event_kind = "work_order.approved"
            wait_status = "WOKEN_BY_EVENT"
        elif request.decision == "REQUEST_CHANGES":
            new_status = "REWORK_REQUIRED"
            next_cursor = "a06:CHANGES_REQUESTED"
            next_thread_status = "WAITING"
            event_kind = "work_order.changes_requested"
            wait_status = "WAITING"
        else:
            new_status = "CANCELLED"
            next_cursor = "a06:WORK_ORDER_CANCELLED"
            next_thread_status = "WAITING"
            event_kind = "work_order.cancelled"
            wait_status = "CANCELLED"

        self._conn.execute(
            """
            UPDATE app.v4_work_order_tasks
            SET status = %s,
                officer_reviewed = true,
                owning_officer_id = %s,
                task_revision = %s,
                blocker_reasons = %s::jsonb,
                updated_at = now()
            WHERE id = %s::uuid
            """,
            (new_status, new_owner, new_rev, json.dumps(synced_blockers), wo_pk),
        )
        if assigned_officer_id and inc_id:
            self._conn.execute(
                """
                UPDATE app.v4_incidents
                SET lead_owner_id = %s, review_required = false, updated_at = now()
                WHERE incident_key = %s AND lead_owner_id = 'UNASSIGNED_REVIEW_QUEUE'
                """,
                (assigned_officer_id, inc_id),
            )
        self._conn.execute(
            """
            INSERT INTO app.v4_work_order_events (
                work_order_task_pk, event_kind, actor_id, note, event_payload
            )
            VALUES (%s::uuid, %s, %s, %s, %s::jsonb)
            """,
            (
                wo_pk,
                event_kind,
                actor_id,
                request.rationale.strip(),
                json.dumps(
                    {
                        "decision": request.decision,
                        "previous_status": cur_status,
                        "new_status": new_status,
                        "previous_revision": cur_rev,
                        "new_revision": new_rev,
                        "assigned_officer_id": assigned_officer_id,
                        "event_id": event_id,
                    }
                ),
            ),
        )
        self._conn.execute(
            """
            INSERT INTO app.v4_event_inbox (
                event_id, idempotency_key, kind, case_id, epoch, revision,
                incident_id, task_id, correlation_id, policy_version,
                department_code, payload, occurred_at, processing_status
            )
            VALUES (
                %s, %s, 'OFFICER_WORK_ORDER_APPROVAL', %s, %s, %s,
                %s, %s, %s, 'v4-a06-approval-v1',
                %s, %s::jsonb, now(), 'BUFFERED'
            )
            ON CONFLICT (idempotency_key) DO NOTHING
            """,
            (
                event_id,
                event_id,
                gid,
                epoch,
                new_rev,
                inc_id,
                task_id,
                corr_id,
                dept_code,
                json.dumps(
                    {
                        "decision": request.decision,
                        "actor_id": actor_id,
                        "rationale": request.rationale.strip(),
                        "task_revision": new_rev,
                    }
                ),
            ),
        )

        resume_job_id: str | None = None
        if request.decision == "APPROVE":
            self._conn.execute(
                """
                UPDATE app.v4_workflow_waits
                SET status = %s,
                    woke_by_event_id = %s,
                    woken_at = now()
                WHERE thread_id = %s::uuid
                  AND status = 'WAITING'
                  AND resume_event_kind = 'OFFICER_WORK_ORDER_APPROVAL'
                """,
                (wait_status, event_id, thread_id),
            )
            j_row = self._conn.execute(
                """
                INSERT INTO app.workflow_jobs (
                    job_type, grievance_id, department_id, workflow_thread_id,
                    workflow_epoch, pinned_graph_revision, checkpoint_cursor,
                    idempotency_key, status, attempt_count
                )
                VALUES (
                    'v4_durable_workflow_step', %s::uuid, %s::uuid, %s::uuid,
                    %s, 'v4-a07-dispatch-prep-v1', %s,
                    %s, 'PENDING', 0
                )
                ON CONFLICT (idempotency_key) DO UPDATE
                SET updated_at = now()
                RETURNING id::text
                """,
                (
                    gid,
                    dept_uuid,
                    thread_id,
                    epoch,
                    next_cursor,
                    f"v4:v4-a07-dispatch-prep-v1:{gid}:e{epoch}:{wo_pk}:r{new_rev}",
                ),
            ).fetchone()
            resume_job_id = str(j_row[0]) if j_row is not None else None
        elif request.decision == "CANCEL":
            self._conn.execute(
                """
                UPDATE app.v4_workflow_waits
                SET status = 'CANCELLED', woke_by_event_id = %s, woken_at = now()
                WHERE thread_id = %s::uuid AND status = 'WAITING'
                """,
                (event_id, thread_id),
            )

        raw_cp = t_row[4]
        cp = json.loads(raw_cp) if isinstance(raw_cp, str) else (dict(raw_cp) if raw_cp else {})
        cp.update(
            {
                "work_order_task_id": task_id,
                "approved_case_version": case_version if request.decision == "APPROVE" else None,
                "assigned_officer_id": assigned_officer_id,
                "work_order_status": new_status,
                "work_order_revision": new_rev,
                "officer_reviewed": True,
                "last_decision_event_id": event_id,
                "next_permitted_action": (
                    "DISPATCH_APPROVED_INSPECTION"
                    if request.decision == "APPROVE"
                    else (
                        "REVISE_AND_APPROVE_WORK_ORDER"
                        if request.decision == "REQUEST_CHANGES"
                        else "CREATE_REVISED_WORK_ORDER_PLAN"
                    )
                ),
            }
        )
        self._conn.execute(
            """
            UPDATE app.v4_workflow_threads
            SET status = %s,
                checkpoint_cursor = %s,
                checkpoint_payload = %s::jsonb,
                pinned_graph_revision = CASE
                    WHEN %s = 'APPROVE' THEN 'v4-a07-dispatch-prep-v1'
                    ELSE pinned_graph_revision
                END,
                revision = revision + 1,
                active_lease_owner = NULL,
                lease_until = NULL,
                updated_at = now()
            WHERE id = %s::uuid
            """,
            (
                next_thread_status,
                next_cursor,
                json.dumps(cp),
                request.decision,
                thread_id,
            ),
        )

        notice = (
            describe_email_delivery_mode(self._settings)
            if self._settings is not None
            else None
        )
        return WorkOrderDecisionResponse(
            caseId=gid,
            taskId=task_id,
            status=new_status,
            taskRevision=new_rev,
            officerReviewed=True,
            owningOfficerId=assigned_officer_id,
            threadStatus=next_thread_status,
            checkpointCursor=next_cursor,
            resumeJobId=resume_job_id,
            eventId=event_id,
            deliveryModeNotice=notice,
        )


class DepartmentAiEmployeeRevisionBackend(EmployeeRevisionBackendPort):
    """Bridges v4_studio directly onto canonical app.department_agents & revisions SQL.

    Zero in-memory fallbacks or preset substitutions: reads real `config_snapshot` JSON,
    writes immutable `app.department_agent_revisions` rows with SHA-256 checksums, and
    atomically updates `active_published_revision_id` for publish and rollback.
    """

    def __init__(
        self,
        conn: Any,
        *,
        actor_user_id: UUID | None = None,
        actor_email: str | None = None,
    ) -> None:
        self._conn = conn
        self._actor_user_id = actor_user_id
        self._actor_email = actor_email
        self._policy = EmployeePolicyStudioService()

    @staticmethod
    def _snapshot_to_policy(
        department_code: DeptCode,
        snapshot_raw: Any,
    ) -> EmployeePolicyDraft:
        snap = json.loads(snapshot_raw) if isinstance(snapshot_raw, str) else snapshot_raw
        if not isinstance(snap, dict):
            raise ContractRejectionError(
                "SCOPE_MISMATCH",
                f"Persisted revision snapshot for {department_code} is missing or malformed.",
            )
        limits = snap.get("operational_limits")
        limits_dict = limits if isinstance(limits, dict) else {}
        v4_policy = snap.get("v4_policy")
        v4_dict = v4_policy if isinstance(v4_policy, dict) else {}
        raw_tools = snap.get("allowed_tools") or v4_dict.get("allowed_tools") or []
        if not raw_tools and isinstance(snap.get("tool_grants"), list):
            raw_tools = [
                str(g.get("tool_name"))
                for g in snap["tool_grants"]
                if isinstance(g, dict)
                and g.get("permission_mode") != "deny"
                and g.get("tool_name")
            ]
        raw_sources = snap.get("allowed_sources") or v4_dict.get("allowed_sources") or []
        emp_name = str(snap.get("employee_name") or "").strip()
        model_name = str(snap.get("model_name") or "").strip()
        rubric_ver = str(
            v4_dict.get("rubric_version") or snap.get("rubric_version") or "legacy-unversioned"
        ).strip()
        if len(emp_name) < 3 or len(model_name) < 3:
            raise ContractRejectionError(
                "SCOPE_MISMATCH",
                (
                    f"Persisted snapshot for {department_code} lacks required "
                    "employee_name/model_name."
                ),
            )
        return EmployeePolicyDraft(
            department_code=department_code,
            employee_name=emp_name[:120],
            model_name=model_name[:80],
            rubric_version=rubric_ver[:64],
            photo_required=bool(v4_dict.get("photo_required", department_code != "D002")),
            consultation_days=max(1, min(30, int(v4_dict.get("consultation_days", 7)))),
            max_tool_calls=max(
                1,
                min(12, int(v4_dict.get("max_tool_calls", limits_dict.get("max_tool_calls", 6)))),
            ),
            allowed_sources=[str(s) for s in raw_sources if s],
            allowed_tools=[str(t) for t in raw_tools if t],
            sensitive_auto_close=False,
        )

    def _row_to_published(
        self,
        department_code: DeptCode,
        row: tuple[Any, ...],
        *,
        active_revision_id: str | None,
    ) -> PublishedPolicyRevision:
        rev_id = str(row[0])
        policy = self._snapshot_to_policy(department_code, row[2])
        mapped_status: Literal["ACTIVE", "SUPERSEDED", "ROLLED_BACK"] = (
            "ACTIVE" if active_revision_id and rev_id == active_revision_id else "SUPERSEDED"
        )
        return PublishedPolicyRevision(
            revision_id=rev_id,
            version=max(1, int(row[1] or 1)),
            department_code=department_code,
            policy=policy,
            published_by=str(row[3] or row[4] or "unknown"),
            published_at=row[5] or datetime.now(UTC),
            status=mapped_status,
        )

    def list_revisions(self, department_code: DeptCode) -> list[PublishedPolicyRevision]:
        rows = self._conn.execute(
            """
            SELECT dar.id::text,
                   dar.revision_number,
                   dar.config_snapshot,
                   dar.published_by_email,
                   dar.published_by::text,
                   dar.published_at,
                   da.active_published_revision_id::text
            FROM app.department_agent_revisions dar
            JOIN app.department_agents da ON da.id = dar.department_agent_id
            JOIN app.departments d ON d.id = da.department_id
            WHERE d.source_department_id = %s
            ORDER BY dar.revision_number DESC
            LIMIT 25
            """,
            (department_code,),
        ).fetchall()
        return [
            self._row_to_published(
                department_code,
                r,
                active_revision_id=str(r[6]) if r[6] is not None else None,
            )
            for r in rows
        ]

    def validate_draft(self, draft: EmployeePolicyDraft) -> PolicyValidationReport:
        return self._policy.validate(draft)

    def simulate_draft(self, draft: EmployeePolicyDraft) -> dict[str, object]:
        return self._policy.simulate(draft)

    def publish_revision(
        self,
        draft: EmployeePolicyDraft,
        *,
        actor_id: str,
        actor_role: str,
    ) -> PublishedPolicyRevision:
        if actor_role not in {"platform_admin", "department_admin", "admin"}:
            raise ContractRejectionError(
                "POLICY_RESTRICTED",
                "Only platform or department administrators may publish policy revisions.",
            )
        report = self._policy.validate(draft)
        if not report.valid:
            raise ContractRejectionError("POLICY_RESTRICTED", "; ".join(report.errors))

        ag_row = self._conn.execute(
            """
            SELECT da.id, da.department_id, da.draft_version, da.employee_name,
                   da.purpose, da.instructions, da.model_provider, da.model_name,
                   da.scope_mode, da.jurisdiction_ids, da.temperature,
                   da.enabled_capabilities, da.operational_limits, da.escalation_policy
            FROM app.department_agents da
            JOIN app.departments d ON d.id = da.department_id
            WHERE d.source_department_id = %s
            FOR UPDATE OF da
            """,
            (draft.department_code,),
        ).fetchone()
        if ag_row is None:
            raise ContractRejectionError(
                "PREREQUISITE_NOT_MET",
                (
                    f"No canonical department_agents record exists for {draft.department_code}. "
                    "Create and save the employee draft in AI Studio first."
                ),
            )

        agent_id = ag_row[0]
        dept_id = ag_row[1]
        draft_version = int(ag_row[2] or 1)
        next_rev = int(
            self._conn.execute(
                """
                SELECT COALESCE(MAX(revision_number), 0) + 1
                FROM app.department_agent_revisions
                WHERE department_agent_id = %s
                """,
                (str(agent_id),),
            ).fetchone()[0]
        )

        base_limits = ag_row[12] if isinstance(ag_row[12], dict) else {}
        base_esc = ag_row[13] if isinstance(ag_row[13], dict) else {}
        safe_limits = {**base_limits, "max_tool_calls": draft.max_tool_calls}
        safe_esc = {
            **base_esc,
            "allow_auto_close_sensitive": False,
            "allow_auto_reject": False,
            "bypass_human_review_on_sensitive": False,
        }
        snapshot: dict[str, Any] = {
            "department_code": draft.department_code,
            "employee_name": draft.employee_name,
            "purpose": str(ag_row[4] or ""),
            "instructions": str(ag_row[5] or ""),
            "model_provider": str(ag_row[6] or "google_gemini"),
            "model_name": draft.model_name,
            "scope_mode": str(ag_row[8] or "department_all"),
            "jurisdiction_ids": [str(j) for j in (ag_row[9] or [])],
            "temperature": float(ag_row[10] if ag_row[10] is not None else 0.2),
            "enabled_capabilities": list(ag_row[11] or []),
            "operational_limits": safe_limits,
            "escalation_policy": safe_esc,
            "allowed_tools": list(draft.allowed_tools),
            "allowed_sources": list(draft.allowed_sources),
            "v4_policy": {
                "rubric_version": draft.rubric_version,
                "photo_required": draft.photo_required,
                "consultation_days": draft.consultation_days,
                "max_tool_calls": draft.max_tool_calls,
                "allowed_tools": list(draft.allowed_tools),
                "allowed_sources": list(draft.allowed_sources),
                "sensitive_auto_close": False,
            },
        }
        snap_json = json.dumps(snapshot, sort_keys=True, default=str)
        content_sha = hashlib.sha256(snap_json.encode("utf-8")).hexdigest()
        publisher_uid = str(self._actor_user_id) if self._actor_user_id else actor_id

        rev_row = self._conn.execute(
            """
            INSERT INTO app.department_agent_revisions (
                department_agent_id, department_id, revision_number,
                source_draft_version, config_snapshot, content_sha256,
                publish_note, published_by, published_by_email
            )
            VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)
            RETURNING id::text, revision_number, config_snapshot,
                      published_by_email, published_by::text, published_at
            """,
            (
                str(agent_id),
                str(dept_id),
                next_rev,
                draft_version,
                snap_json,
                content_sha,
                f"v4 studio publish ({draft.rubric_version})",
                publisher_uid,
                self._actor_email,
            ),
        ).fetchone()

        self._conn.execute(
            """
            UPDATE app.department_agents
            SET active_published_revision_id = %s,
                employee_name = %s,
                model_name = %s,
                operational_limits = %s::jsonb,
                escalation_policy = %s::jsonb,
                status = CASE WHEN status = 'draft' THEN 'active' ELSE status END,
                draft_version = draft_version + 1,
                updated_by = %s,
                updated_at = now()
            WHERE id = %s
            """,
            (
                str(rev_row[0]),
                draft.employee_name,
                draft.model_name,
                json.dumps(safe_limits),
                json.dumps(safe_esc),
                publisher_uid,
                str(agent_id),
            ),
        )
        return self._row_to_published(
            draft.department_code,
            rev_row,
            active_revision_id=str(rev_row[0]),
        )

    def rollback_revision(
        self,
        *,
        department_code: DeptCode,
        target_revision_id: str,
        actor_role: str,
    ) -> PublishedPolicyRevision:
        if actor_role not in {"platform_admin", "department_admin", "admin"}:
            raise ContractRejectionError(
                "POLICY_RESTRICTED",
                "Only administrators may roll back a published policy revision.",
            )
        ag_row = self._conn.execute(
            """
            SELECT da.id, da.department_id
            FROM app.department_agents da
            JOIN app.departments d ON d.id = da.department_id
            WHERE d.source_department_id = %s
            FOR UPDATE OF da
            """,
            (department_code,),
        ).fetchone()
        if ag_row is None:
            raise ContractRejectionError(
                "SCOPE_MISMATCH",
                f"Department AI employee not found for {department_code}.",
            )
        rev_row = self._conn.execute(
            """
            SELECT id::text, revision_number, config_snapshot,
                   published_by_email, published_by::text, published_at
            FROM app.department_agent_revisions
            WHERE id = %s AND department_id = %s
            """,
            (target_revision_id, str(ag_row[1])),
        ).fetchone()
        if rev_row is None:
            raise ContractRejectionError(
                "SCOPE_MISMATCH",
                f"Revision {target_revision_id} not found for {department_code}.",
            )
        self._conn.execute(
            """
            UPDATE app.department_agents
            SET active_published_revision_id = %s,
                draft_version = draft_version + 1,
                updated_by = %s,
                updated_at = now()
            WHERE id = %s
            """,
            (
                target_revision_id,
                str(self._actor_user_id) if self._actor_user_id else None,
                str(ag_row[0]),
            ),
        )
        return self._row_to_published(
            department_code,
            rev_row,
            active_revision_id=str(rev_row[0]),
        )


def _live_proof_service(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    token: str = Depends(get_citizen_bearer_token),
    settings: Settings = Depends(get_settings),
) -> Iterator[PrivateProofIntakeService]:
    _require_database_url(settings)
    gateway = SupabaseStorageGateway(settings)
    storage = SupabasePrivateProofStorageAdapter(
        gateway, bucket=settings.evidence_storage_bucket, bearer_token=token
    )
    with open_backend_service_transaction(settings, actor_user_id=citizen.user_id) as conn:
        yield PrivateProofIntakeService(storage, repository=PostgresProofRepository(conn))


def _live_notices_service(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> Iterator[MilestoneNotificationService]:
    _require_database_url(settings)
    with open_backend_service_transaction(settings, actor_user_id=citizen.user_id) as conn:
        yield MilestoneNotificationService(repository=PostgresNoticeReceiptRepository(conn))


def _live_consultation_service(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> Iterator[ConsultationCycleService]:
    _require_database_url(settings)
    with open_backend_service_transaction(settings, actor_user_id=citizen.user_id) as conn:
        yield ConsultationCycleService(repository=PostgresConsultationRepository(conn))


def _live_coverage_repository(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> Iterator[CoverageSnapshotRepositoryPort]:
    _require_database_url(settings)
    with open_backend_service_transaction(settings, actor_user_id=citizen.user_id) as conn:
        yield PostgresCoverageSnapshotRepository(conn)


def _live_review_service(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> Iterator[IndependentReviewDeskService]:
    _require_database_url(settings)
    with open_backend_service_transaction(settings, actor_user_id=citizen.user_id) as conn:
        yield IndependentReviewDeskService(repository=PostgresReviewDeskRepository(conn))


def _live_recurrence_service(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> Iterator[RecurrenceWatchService]:
    _require_database_url(settings)
    with open_backend_service_transaction(settings, actor_user_id=citizen.user_id) as conn:
        yield RecurrenceWatchService(repository=PostgresRecurrenceRepository(conn))


def _live_workspace_provider(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> Iterator[WorkspaceCaseDataProvider]:
    _require_database_url(settings)
    with open_backend_service_transaction(settings, actor_user_id=citizen.user_id) as conn:
        yield PostgresWorkspaceDataProvider(conn, settings=settings)


def _live_studio_backend(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> Iterator[EmployeeRevisionBackendPort]:
    _require_database_url(settings)
    with open_rls_transaction(citizen.user_id, settings) as conn:
        yield DepartmentAiEmployeeRevisionBackend(
            conn,
            actor_user_id=citizen.user_id,
            actor_email=getattr(citizen, "email", None),
        )


V4_B_ROUTERS = (
    v4_workspace_router,
    v4_proof_router,
    v4_notices_router,
    v4_consultation_router,
    v4_coverage_router,
    v4_review_router,
    v4_recurrence_router,
    v4_studio_router,
)


def register_v4_integrated_routes(application: FastAPI) -> None:
    """Mount all 8 scoped B v4 routers under /api/v1 and wire live auth/DB dependencies."""
    for router in V4_B_ROUTERS:
        application.include_router(router, prefix="/api/v1")

    application.dependency_overrides.update(
        {
            get_workspace_caller_scope: _resolve_workspace_scope,
            get_workspace_data_provider: _live_workspace_provider,
            get_proof_caller_scope: _resolve_proof_scope,
            get_v4_proof_service: _live_proof_service,
            get_notices_caller_scope: _resolve_notices_scope,
            get_notices_service: _live_notices_service,
            get_consultation_caller_scope: _resolve_consultation_scope,
            get_consultation_service: _live_consultation_service,
            get_coverage_caller_scope: _resolve_coverage_scope,
            get_coverage_repository: _live_coverage_repository,
            get_review_caller_scope: _resolve_review_scope,
            get_review_service: _live_review_service,
            get_recurrence_caller_scope: _resolve_recurrence_scope,
            get_recurrence_service: _live_recurrence_service,
            get_studio_caller_authority: _resolve_studio_authority,
            get_employee_revision_backend: _live_studio_backend,
        }
    )
