"""Adapter converting FieldWorkTaskRecord items to A06 WorkOrderTaskNode plans."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.features.department_ai.fieldwork_service import FieldWorkTaskRecord
from app.features.v4_task_plan import (
    TaskPlanSnapshot,
    WorkOrderPlanService,
    WorkOrderTaskSpecInput,
)


def task_spec_from_fieldwork_record(
    rec: FieldWorkTaskRecord,
    *,
    work_code: str = "FIELD_REPAIR",
    rubric_id: str = "rubric:default:v1",
    asset_id: str | None = None,
    attempt_reference: str = "att-1",
    depends_on_task_ids: list[str] | None = None,
) -> WorkOrderTaskSpecInput:
    """Convert an existing FieldWorkTaskRecord into an A06 DAG node specification."""
    due = rec.due_at or (datetime.now(UTC) + timedelta(hours=48))
    return WorkOrderTaskSpecInput(
        task_id=f"fwt-{rec.id[:12]}",
        title=rec.action_required[:180],
        work_code=work_code,
        owning_officer_id=rec.owner_user_id or rec.owner_role,
        responsible_party_id=rec.contact_id,
        rubric_id=rubric_id,
        asset_id=asset_id,
        attempt_reference=attempt_reference,
        due_at=due,
        depends_on_task_ids=list(depends_on_task_ids or ()),
        mandatory=True,
    )


def plan_from_fieldwork_records(
    records: list[FieldWorkTaskRecord],
    *,
    plan_id: str,
    tracking_ref: str,
    scope_jurisdiction: str = "NNW-CITY",
    asset_or_zone: str = "FIELD-ZONE",
    incident_id: str | None = None,
    service: WorkOrderPlanService | None = None,
) -> TaskPlanSnapshot:
    """Build a verified A06 TaskPlanSnapshot cleanly from legacy FieldWorkTaskRecord rows."""
    if not records:
        raise ValueError("At least one FieldWorkTaskRecord is required to build a task plan.")
    svc = service or WorkOrderPlanService()
    specs = [task_spec_from_fieldwork_record(r) for r in records]
    first = records[0]
    return svc.create_plan(
        plan_id=plan_id,
        case_id=first.grievance_id,
        tracking_ref=tracking_ref,
        department_id=first.department_id,
        scope_jurisdiction=scope_jurisdiction,
        asset_or_zone=asset_or_zone,
        owner_id=first.owner_user_id or first.owner_role,
        specs=specs,
        incident_id=incident_id,
    )
