"""Comprehensive A06 verification suite (Playbook pp. 16, G04, G14, X26)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest

from app.features.department_ai.fieldwork_service import FieldWorkTaskRecord
from app.features.department_ai.v4_task_adapter import plan_from_fieldwork_records
from app.features.v4_task_plan import (
    OfficerReviewRequiredError,
    PrerequisiteBlockedError,
    WorkOrderPlanService,
    WorkOrderTaskSpecInput,
)
from contracts.v4 import (
    PILOT_FREEZE_INSTANT,
    C2CaseTaskPacket,
    ContractRejectionError,
    VirtualClock,
)


def _due(clock: VirtualClock, days: int) -> datetime:
    return clock.now() + timedelta(days=days)


def test_pipeline_repair_dag_parallel_waves_early_block_and_pressure_invalidation() -> None:
    """Exercise inspection->excavation->repair->pressure_test->clearance->resurface."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    svc = WorkOrderPlanService(clock=clock)

    specs = [
        WorkOrderTaskSpecInput(
            task_id="inspection",
            title="Site Inspection",
            work_code="INSPECT",
            owning_officer_id="officer-wtr-1",
            rubric_id="rubric:wtr:v1",
            due_at=_due(clock, 1),
        ),
        WorkOrderTaskSpecInput(
            task_id="barricade_parallel",
            title="Parallel Safety Barricade",
            work_code="SAFETY_BARRICADE",
            owning_officer_id="officer-rds-1",
            rubric_id="rubric:rds:v1",
            due_at=_due(clock, 1),
        ),
        WorkOrderTaskSpecInput(
            task_id="excavation",
            title="Excavate Trench",
            work_code="EXCAVATE",
            owning_officer_id="officer-wtr-1",
            rubric_id="rubric:wtr:v1",
            due_at=_due(clock, 2),
            depends_on_task_ids=["inspection", "barricade_parallel"],
        ),
        WorkOrderTaskSpecInput(
            task_id="pipeline_repair",
            title="Repair Main Pipe",
            work_code="PIPE_LEAK",
            owning_officer_id="officer-wtr-1",
            rubric_id="rubric:wtr:v1",
            due_at=_due(clock, 3),
            depends_on_task_ids=["excavation"],
        ),
        WorkOrderTaskSpecInput(
            task_id="pressure_test",
            title="Hydro Pressure Test",
            work_code="PRESSURE_TEST",
            owning_officer_id="officer-wtr-1",
            rubric_id="rubric:wtr:v1",
            due_at=_due(clock, 4),
            depends_on_task_ids=["pipeline_repair"],
        ),
        WorkOrderTaskSpecInput(
            task_id="clearance",
            title="Backfill & Site Clearance",
            work_code="CLEARANCE",
            owning_officer_id="officer-san-1",
            rubric_id="rubric:san:v1",
            due_at=_due(clock, 5),
            depends_on_task_ids=["pressure_test"],
        ),
        WorkOrderTaskSpecInput(
            task_id="resurfacing",
            title="Road Resurfacing",
            work_code="RESURFACE",
            owning_officer_id="officer-rds-1",
            rubric_id="rubric:rds:v1",
            due_at=_due(clock, 6),
            depends_on_task_ids=["clearance"],
        ),
    ]

    snap = svc.create_plan(
        plan_id="plan-pipe-44",
        case_id="case-pipe-44",
        tracking_ref="LS-2026-PIPE44",
        department_id="D002",
        scope_jurisdiction="NNW-CITY",
        asset_or_zone="PIPE-MAIN-07",
        owner_id="officer-wtr-1",
        incident_id="inc-pipe-44",
        specs=specs,
    )
    assert set(snap.parallel_waves[0]) == {"barricade_parallel", "inspection"}

    # X26: early downstream action blocked cleanly while prerequisites incomplete
    with pytest.raises(PrerequisiteBlockedError):
        svc.record_task_lifecycle_event(
            "plan-pipe-44",
            "resurfacing",
            action="manual_complete",
            actor_id="officer-rds-1",
            evidence_refs=["ev-early"],
        )

    # Complete wave 1 -> excavation -> pipeline_repair -> review & pass pressure_test
    svc.record_task_lifecycle_event(
        "plan-pipe-44",
        "inspection",
        action="manual_complete",
        actor_id="officer-wtr-1",
        note="Leak pinpointed at joint B",
    )
    svc.record_task_lifecycle_event(
        "plan-pipe-44",
        "barricade_parallel",
        action="manual_complete",
        actor_id="officer-rds-1",
        note="Cones & signage deployed",
    )
    svc.record_task_lifecycle_event(
        "plan-pipe-44",
        "excavation",
        action="manual_complete",
        actor_id="officer-wtr-1",
        evidence_refs=["ev-trench-open"],
    )

    # Review & dispatch pipeline_repair + test milestone separation
    svc.review_task_for_dispatch(
        "plan-pipe-44",
        "pipeline_repair",
        officer_id="officer-wtr-1",
        responsible_party_id="SIM-D002-01",
        rubric_id="rubric:wtr:v1",
        message_version="msg-pipe-v1",
    )
    svc.prepare_dispatch_request("plan-pipe-44", "pipeline_repair")
    clock.advance(hours=3)
    svc.record_task_lifecycle_event(
        "plan-pipe-44",
        "pipeline_repair",
        action="acknowledge",
        actor_id="SIM-D002-01",
    )
    clock.advance(hours=2)
    svc.record_task_lifecycle_event(
        "plan-pipe-44",
        "pipeline_repair",
        action="delay_progress",
        actor_id="SIM-D002-01",
        promised_completion_at=_due(clock, 3),
        note="Awaiting coupling clamp",
    )
    clock.advance(hours=4)
    svc.record_task_lifecycle_event(
        "plan-pipe-44",
        "pipeline_repair",
        action="verify_complete",
        actor_id="officer-wtr-1",
        evidence_refs=["ev-weld-photo-1"],
    )
    pipe_task = next(
        t for t in svc.get_plan("plan-pipe-44").tasks if t.task_id == "pipeline_repair"
    )
    assert pipe_task.milestones.receipt_at is not None
    assert pipe_task.milestones.accepted_at is not None
    assert pipe_task.milestones.promised_completion_at is not None
    assert pipe_task.milestones.actual_completed_at is not None
    assert pipe_task.milestones.receipt_at < pipe_task.milestones.accepted_at
    assert pipe_task.milestones.accepted_at < pipe_task.milestones.actual_completed_at

    # Complete pressure_test on rev 1, review clearance, then fail pressure_test!
    svc.record_task_lifecycle_event(
        "plan-pipe-44",
        "pressure_test",
        action="verify_complete",
        actor_id="officer-wtr-1",
        evidence_refs=["ev-pressure-v1"],
    )
    svc.review_task_for_dispatch(
        "plan-pipe-44",
        "clearance",
        officer_id="officer-san-1",
        responsible_party_id="SIM-D003-01",
        rubric_id="rubric:san:v1",
        message_version="msg-clr-v1",
    )
    # Now pressure_test fails post-check inspection -> MUST invalidate clearance approval!
    after_fail = svc.record_task_lifecycle_event(
        "plan-pipe-44",
        "pressure_test",
        action="fail_check",
        actor_id="supervisor-wtr-9",
        note="Micro-seepage detected at 3 bar",
    )
    clr = next(t for t in after_fail.tasks if t.task_id == "clearance")
    assert clr.status == "BLOCKED"
    assert clr.officer_reviewed is False
    assert any("PREREQUISITE_INVALIDATED:pressure_test" in b for b in clr.blocker_reasons)

    # Rework & pass pressure_test on rev 2, then re-pin clearance and complete resurfacing!
    svc.record_task_lifecycle_event(
        "plan-pipe-44",
        "pressure_test",
        action="verify_complete",
        actor_id="officer-wtr-1",
        evidence_refs=["ev-pressure-v2-pass"],
    )
    # Still blocked until downstream explicitly acknowledges revised r2 predecessor
    with pytest.raises(PrerequisiteBlockedError):
        svc.record_task_lifecycle_event(
            "plan-pipe-44",
            "clearance",
            action="manual_complete",
            actor_id="officer-san-1",
            note="Clearance done",
        )

    svc.repin_downstream_prerequisite(
        "plan-pipe-44", "clearance", "pressure_test", officer_id="officer-san-1"
    )
    svc.record_task_lifecycle_event(
        "plan-pipe-44",
        "clearance",
        action="manual_complete",
        actor_id="officer-san-1",
        evidence_refs=["ev-cleared"],
    )
    svc.record_task_lifecycle_event(
        "plan-pipe-44",
        "resurfacing",
        action="manual_complete",
        actor_id="officer-rds-1",
        evidence_refs=["ev-asphalt-done"],
    )

    done_check = svc.emit_completion_for_a08("plan-pipe-44")
    assert done_check.all_mandatory_completed is True
    assert done_check.incomplete_mandatory_task_ids == []


def test_cycle_rejection_common_incident_mail_dedup_exception_and_legacy_adapter() -> None:
    """Reject cycles, dedup shared incident mails, honor exceptions & bridge legacy records."""
    clock = VirtualClock(PILOT_FREEZE_INSTANT)
    svc = WorkOrderPlanService(clock=clock)

    # Cycle detection
    with pytest.raises(ContractRejectionError) as cyc_exc:
        svc.create_plan(
            plan_id="plan-cycle",
            case_id="case-cyc-1",
            tracking_ref="LS-2026-CYC1",
            department_id="D001",
            scope_jurisdiction="NNW-CITY",
            asset_or_zone="SEG-A",
            owner_id="officer-rds-1",
            specs=[
                WorkOrderTaskSpecInput(
                    task_id="step_a",
                    title="Step A",
                    work_code="POTHOLE",
                    owning_officer_id="officer-rds-1",
                    rubric_id="rubric:rds:v1",
                    due_at=_due(clock, 2),
                    depends_on_task_ids=["step_b"],
                ),
                WorkOrderTaskSpecInput(
                    task_id="step_b",
                    title="Step B",
                    work_code="RESURFACE",
                    owning_officer_id="officer-rds-1",
                    rubric_id="rubric:rds:v1",
                    due_at=_due(clock, 3),
                    depends_on_task_ids=["step_a"],
                ),
            ],
        )
    assert cyc_exc.value.code == "DEPENDENCY_CYCLE_DETECTED"

    # Common incident mail dedup across two linked cases sharing incident_id
    for idx in (1, 2):
        pid = f"plan-shared-{idx}"
        svc.create_plan(
            plan_id=pid,
            case_id=f"case-shared-{idx}",
            tracking_ref=f"LS-2026-SH{idx}",
            department_id="D001",
            scope_jurisdiction="NNW-CITY",
            asset_or_zone="POTHOLE-SR-01",
            owner_id="officer-rds-1",
            incident_id="inc-shared-patch-1",
            specs=[
                WorkOrderTaskSpecInput(
                    task_id="patch_task",
                    title="Patch Road Segment",
                    work_code="POTHOLE",
                    owning_officer_id="officer-rds-1",
                    rubric_id="rubric:rds:v1",
                    due_at=_due(clock, 3),
                )
            ],
        )
        # Cannot dispatch without officer review
        with pytest.raises(OfficerReviewRequiredError):
            svc.prepare_dispatch_request(pid, "patch_task")

        svc.review_task_for_dispatch(
            pid,
            "patch_task",
            officer_id="officer-rds-1",
            responsible_party_id="SIM-D001-01",
            rubric_id="rubric:rds:v1",
            message_version="msg-common-v1",
        )

    d1 = svc.prepare_dispatch_request("plan-shared-1", "patch_task")
    d2 = svc.prepare_dispatch_request("plan-shared-2", "patch_task")
    assert d1.deduplicated_common_incident_mail is False
    assert d2.deduplicated_common_incident_mail is True
    assert d1.dispatch_dedup_key == d2.dispatch_dedup_key

    # Authorized prerequisite exception unblocks step 2 safely & bridges legacy FieldWorkTaskRecord
    svc.create_plan(
        plan_id="plan-exc",
        case_id="case-exc-1",
        tracking_ref="LS-2026-EXC1",
        department_id="D001",
        scope_jurisdiction="NNW-CITY",
        asset_or_zone="SEG-B",
        owner_id="officer-rds-1",
        specs=[
            WorkOrderTaskSpecInput(
                task_id="pre_survey",
                title="Survey",
                work_code="SURVEY",
                owning_officer_id="officer-rds-1",
                rubric_id="rubric:rds:v1",
                due_at=_due(clock, 1),
            ),
            WorkOrderTaskSpecInput(
                task_id="patch_work",
                title="Emergency Patch",
                work_code="POTHOLE",
                owning_officer_id="officer-rds-1",
                rubric_id="rubric:rds:v1",
                due_at=_due(clock, 2),
                depends_on_task_ids=["pre_survey"],
            ),
        ],
    )
    after_exc = svc.grant_prerequisite_exception(
        "plan-exc",
        task_id="patch_work",
        predecessor_task_id="pre_survey",
        authority_ref="AUTH-EMERGENCY-09",
        granted_by="supervisor-rds-1",
        reason="Emergency ambulance route clearance",
    )
    patch = next(t for t in after_exc.tasks if t.task_id == "patch_work")
    assert patch.status == "READY"
    assert isinstance(after_exc.c2_packet, C2CaseTaskPacket)

    legacy = FieldWorkTaskRecord(
        id=str(uuid.uuid4()),
        grievance_id="case-legacy-fwt",
        department_id="D001",
        owner_user_id="officer-rds-1",
        owner_role="officer",
        workflow_state="WAITING_HUMAN_ACTION",
        ui_state_label="Waiting",
        priority="HIGH",
        action_required="Inspect drain grate",
        reason="Flooding risk",
        required_evidence="Photo",
        reminders_sent=0,
        max_reminders=2,
        needs_recipient_review=False,
        created_at=clock.now(),
        updated_at=clock.now(),
    )
    legacy_snap = plan_from_fieldwork_records(
        [legacy],
        plan_id="plan-leg-1",
        tracking_ref="LS-2026-LEG1",
        service=svc,
    )
    assert len(legacy_snap.tasks) == 1
