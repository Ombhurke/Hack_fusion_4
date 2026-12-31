"""FastAPI sub-router for Field Work Tasks, Versioned Contact Directory & Reply Correlation."""

from __future__ import annotations

import json
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.department_ai.fieldwork_service import (
    ActivateVersionResponse,
    ContactDirectoryPreviewResponse,
    ContactMatchResponse,
    CreateFieldWorkTaskRequest,
    DraftFieldworkEmailRequest,
    FieldContactDocumentVersionSummary,
    FieldContactRecord,
    FieldWorkCommunicationRecord,
    FieldworkService,
    FieldWorkTaskActionRequest,
    FieldWorkTaskRecord,
    IngestFieldReplyRequest,
    MailboxReadinessView,
    build_fieldwork_service,
)

fieldwork_router = APIRouter()


def get_fieldwork_service(
    settings: Settings = Depends(get_settings),
) -> FieldworkService:
    return build_fieldwork_service(settings)


@fieldwork_router.get(
    "/officer/fieldwork/readiness",
    response_model=MailboxReadinessView,
)
def get_fieldwork_mailbox_readiness(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: FieldworkService = Depends(get_fieldwork_service),
) -> MailboxReadinessView:
    _ = actor
    return service.get_mailbox_readiness()


@fieldwork_router.post(
    "/admin/fieldwork/contacts/upload-preview",
    response_model=ContactDirectoryPreviewResponse,
)
async def upload_field_contact_directory_preview(
    department_id: UUID = Form(...),
    display_name: str = Form(...),
    document_id: UUID | None = Form(default=None),
    mapping_override_json: str | None = Form(default=None),
    file: UploadFile = File(...),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: FieldworkService = Depends(get_fieldwork_service),
) -> ContactDirectoryPreviewResponse:
    mapping_override = None
    if mapping_override_json and mapping_override_json.strip():
        try:
            parsed = json.loads(mapping_override_json)
            if not isinstance(parsed, dict):
                raise ValueError("mapping_override_json must be a JSON object.")
            mapping_override = parsed
        except (json.JSONDecodeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=f"Invalid mapping override: {exc}") from exc
    content = await file.read()
    return service.upload_and_preview_contact_document(
        actor,
        department_id=department_id,
        display_name=display_name,
        filename=file.filename or "contacts.csv",
        content=content,
        document_id=document_id,
        mapping_override=mapping_override,
    )


@fieldwork_router.post(
    "/admin/fieldwork/contacts/versions/{version_id}/activate",
    response_model=ActivateVersionResponse,
)
def activate_field_contact_directory_version(
    version_id: UUID,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: FieldworkService = Depends(get_fieldwork_service),
) -> ActivateVersionResponse:
    return service.activate_contact_version(actor, version_id)


@fieldwork_router.get(
    "/officer/fieldwork/contacts/versions",
    response_model=list[FieldContactDocumentVersionSummary],
)
def list_field_contact_versions(
    department_id: UUID = Query(...),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: FieldworkService = Depends(get_fieldwork_service),
) -> list[FieldContactDocumentVersionSummary]:
    return service.list_contact_versions(actor, department_id)


@fieldwork_router.get(
    "/officer/fieldwork/contacts",
    response_model=list[FieldContactRecord],
)
def list_active_field_contacts(
    department_id: UUID = Query(...),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: FieldworkService = Depends(get_fieldwork_service),
) -> list[FieldContactRecord]:
    return service.list_active_contacts(actor, department_id)


@fieldwork_router.get(
    "/officer/fieldwork/contacts/match",
    response_model=ContactMatchResponse,
)
def match_active_field_contacts(
    department_id: UUID = Query(...),
    q: str = Query(default="", max_length=160),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: FieldworkService = Depends(get_fieldwork_service),
) -> ContactMatchResponse:
    return service.match_field_contacts(actor, department_id=department_id, query=q)


@fieldwork_router.post(
    "/officer/fieldwork/tasks",
    response_model=FieldWorkTaskRecord,
    status_code=status.HTTP_201_CREATED,
)
def create_field_work_task(
    payload: CreateFieldWorkTaskRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: FieldworkService = Depends(get_fieldwork_service),
) -> FieldWorkTaskRecord:
    return service.create_task(actor, payload)


@fieldwork_router.get(
    "/officer/fieldwork/tasks",
    response_model=list[FieldWorkTaskRecord],
)
def list_field_work_tasks(
    grievance_id: UUID | None = Query(default=None),
    department_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: FieldworkService = Depends(get_fieldwork_service),
) -> list[FieldWorkTaskRecord]:
    return service.list_tasks(actor, grievance_id=grievance_id, department_id=department_id)


@fieldwork_router.post(
    "/officer/fieldwork/tasks/{task_id}/action",
    response_model=FieldWorkTaskRecord,
)
def perform_field_work_task_action(
    task_id: UUID,
    payload: FieldWorkTaskActionRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: FieldworkService = Depends(get_fieldwork_service),
) -> FieldWorkTaskRecord:
    return service.apply_task_action(actor, task_id, payload)


@fieldwork_router.post(
    "/officer/fieldwork/tasks/{task_id}/draft-email",
    response_model=FieldWorkCommunicationRecord,
    status_code=status.HTTP_201_CREATED,
)
def draft_fieldwork_email(
    task_id: UUID,
    payload: DraftFieldworkEmailRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: FieldworkService = Depends(get_fieldwork_service),
) -> FieldWorkCommunicationRecord:
    return service.draft_fieldwork_email(actor, task_id, payload)


@fieldwork_router.post(
    "/officer/fieldwork/communications/{comm_id}/dispatch",
    response_model=FieldWorkCommunicationRecord,
)
def dispatch_fieldwork_email(
    comm_id: UUID,
    outbound_email_id: UUID | None = Query(default=None),
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: FieldworkService = Depends(get_fieldwork_service),
) -> FieldWorkCommunicationRecord:
    return service.dispatch_fieldwork_email(actor, comm_id, outbound_email_id=outbound_email_id)


@fieldwork_router.post(
    "/officer/fieldwork/communications/inbound",
    response_model=FieldWorkCommunicationRecord,
)
def ingest_inbound_field_reply(
    payload: IngestFieldReplyRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    service: FieldworkService = Depends(get_fieldwork_service),
) -> FieldWorkCommunicationRecord:
    return service.ingest_inbound_reply(actor, payload)
