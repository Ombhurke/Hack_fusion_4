"""Steward A11 live FastAPI dependency wiring for all eight scoped B v4 routers."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, Literal, cast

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
    WorkspaceCallerScope,
    WorkspaceCapabilities,
    WorkspaceCaseDataProvider,
    WorkspaceConsultationView,
    WorkspaceProofPackageView,
    WorkspaceRole,
    get_workspace_caller_scope,
    get_workspace_data_provider,
)
from app.features.v4_workspace.router import router as v4_workspace_router
from app.services.evidence_service import StorageGateway, SupabaseStorageGateway
from contracts.v4 import ContractRejectionError

_ROLE_RANK = {"admin": 3, "supervisor": 2, "officer": 1}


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
            SELECT sa.role, sa.department_id, COALESCE(d.code, '')
            FROM app.staff_assignments sa
            LEFT JOIN app.departments d ON d.id = sa.department_id
            WHERE sa.user_id = %s
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role IN ('officer', 'supervisor', 'admin')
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
            LIMIT 500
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
        "supervisor"
        if top_role in {"supervisor", "admin"}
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
                "SELECT cycle_id FROM app.v4_consultation_cycles LIMIT 500"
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
    if top_role not in {"supervisor", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Independent review desk requires supervisor or admin authority.",
        )
    rev_role: ReviewRole = "platform_admin" if top_role == "admin" else "supervisor"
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
        return key in self._known_keys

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

    def __init__(self, conn: Any) -> None:
        self._conn = conn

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
            SELECT rule_id, blocker_codes
            FROM app.v4_decision_packets
            WHERE case_id = %s
            ORDER BY packet_version DESC, created_at DESC
            LIMIT 1
            """,
            (case_id,),
        ).fetchone()
        blocker_summary = None
        if d_row is not None and d_row[1]:
            blocker_summary = f"{d_row[0]}: {', '.join(str(b) for b in d_row[1])}"

        c_row = self._conn.execute(
            """
            SELECT cycle_id, evidence_version, official_sla_due_at,
                   acknowledgement_due_at, committed_completion_at, citizen_due_at
            FROM app.v4_consultation_cycles
            WHERE grievance_id::text = %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (case_id,),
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

        is_staff = role in {"officer", "supervisor", "admin"}
        is_reviewer = role in {"supervisor", "admin"}
        return V4WorkspaceCasePayload(
            caseId=str(g_row[0]),
            trackingRef=str(g_row[1]),
            epoch=epoch,
            revision=int(g_row[3] or 1),
            officialStatus=str(g_row[2]),
            role=role,
            ownerLabel=(f"Officer {str(g_row[5])[:8]}" if g_row[5] else "Unassigned"),
            blockerSummary=blocker_summary,
            nextPermittedAction="Monitor active workflow" if is_staff else "Review latest update",
            slaDueIso=g_row[4].isoformat() if g_row[4] is not None else None,
            consultation=consultation_view,
            proofPackage=proof_view,
            capabilities=WorkspaceCapabilities(
                canUploadProof=True,
                canSubmitConsultation=(role == "citizen" and consultation_view is not None),
                canViewNotices=True,
                canViewCoverage=is_staff and consultation_view is not None,
                canSubmitReview=is_reviewer,
                canViewRecurrence=is_staff,
            ),
        )


class DepartmentAiEmployeeRevisionBackend(EmployeeRevisionBackendPort):
    """Bridges v4_studio onto canonical department_ai revision storage & studio validator."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self._policy = EmployeePolicyStudioService()

    def list_revisions(self, department_code: DeptCode) -> list[PublishedPolicyRevision]:
        rows = self._conn.execute(
            """
            SELECT dar.id::text, dar.revision_number, da.prompt_template_version,
                   dar.status, dar.created_at
            FROM app.department_agent_revisions dar
            JOIN app.department_agents da ON da.id = dar.department_agent_id
            JOIN app.departments d ON d.id = da.department_id
            WHERE d.code = %s
            ORDER BY dar.revision_number DESC
            LIMIT 25
            """,
            (department_code,),
        ).fetchall()
        preset_draft = self._policy.get_preset(department_code)
        out: list[PublishedPolicyRevision] = []
        for row in rows:
            raw_status = str(row[3] or "PUBLISHED").upper()
            mapped_status: Literal["ACTIVE", "SUPERSEDED", "ROLLED_BACK"] = (
                "ACTIVE"
                if raw_status in {"ACTIVE", "PUBLISHED"}
                else ("ROLLED_BACK" if raw_status == "ROLLED_BACK" else "SUPERSEDED")
            )
            out.append(
                PublishedPolicyRevision(
                    revision_id=str(row[0]),
                    version=max(1, int(row[1] or 1)),
                    department_code=department_code,
                    policy=preset_draft,
                    published_by="department_ai_store",
                    published_at=row[4] or datetime.now(UTC),
                    status=mapped_status,
                )
            )
        return out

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
        report = self._policy.validate(draft)
        if not report.valid:
            raise ContractRejectionError("POLICY_RESTRICTED", "; ".join(report.errors))
        return self._policy.publish(draft, actor_id=actor_id, actor_role=actor_role)

    def rollback_revision(
        self,
        *,
        department_code: DeptCode,
        target_revision_id: str,
        actor_role: str,
    ) -> PublishedPolicyRevision:
        return self._policy.rollback(
            department_code=department_code,
            target_revision_id=target_revision_id,
            actor_role=actor_role,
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
        yield PostgresWorkspaceDataProvider(conn)


def _live_studio_backend(
    citizen: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> Iterator[EmployeeRevisionBackendPort]:
    _require_database_url(settings)
    with open_backend_service_transaction(settings, actor_user_id=citizen.user_id) as conn:
        yield DepartmentAiEmployeeRevisionBackend(conn)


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
