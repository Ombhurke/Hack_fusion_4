"""Work-order DAG planning, officer review gate & common-incident dispatch dedup (A06)."""

from __future__ import annotations

import threading
from datetime import datetime
from uuid import uuid4

from app.features.v4_runtime import CanonicalLockManager

from ._contracts_bridge import (
    PILOT_FREEZE_INSTANT,
    C2CaseTaskPacket,
    C2RequiredTaskSpec,
    VirtualClock,
)
from .dag import (
    COMPLETED_TASK_STATES,
    compute_topological_waves,
    recompute_task_readiness_and_blockers,
)
from .schemas import (
    DispatchRequestPacket,
    LifecycleMilestones,
    MandatoryTaskCompletionStatus,
    OfficerReviewRequiredError,
    PrerequisiteBlockedError,
    TaskExceptionRecord,
    TaskHistoryEntry,
    TaskLifecycleAction,
    TaskPlanSnapshot,
    WorkOrderTaskNode,
    WorkOrderTaskSpecInput,
)


class WorkOrderPlanService:
    """Manages versioned field work plans, prerequisite gating, and milestone separation."""

    def __init__(
        self,
        *,
        lock_manager: CanonicalLockManager | None = None,
        clock: VirtualClock | None = None,
    ) -> None:
        self._locks = lock_manager or CanonicalLockManager()
        self._clock = clock or VirtualClock(PILOT_FREEZE_INSTANT)
        self._state_lock = threading.RLock()
        self._plans: dict[str, TaskPlanSnapshot] = {}
        self._exceptions: dict[str, list[TaskExceptionRecord]] = {}
        # Tracks issued contractor mail dispatch keys per incident/work_code/recipient/msg/attempt
        self._issued_dispatch_keys: set[str] = set()

    def _lock_targets_for(
        self, case_id: str, incident_id: str | None
    ) -> tuple[str | None, str | None]:
        return (case_id, incident_id)

    def create_plan(
        self,
        *,
        plan_id: str,
        case_id: str,
        tracking_ref: str,
        department_id: str,
        scope_jurisdiction: str,
        asset_or_zone: str,
        owner_id: str,
        specs: list[WorkOrderTaskSpecInput],
        incident_id: str | None = None,
        epoch: int = 1,
    ) -> TaskPlanSnapshot:
        """Validate DAG topology and persist initial work-order plan under canonical lock."""
        c_id, inc_id = self._lock_targets_for(case_id, incident_id)
        with self._locks.acquire(case_id=c_id, incident_id=inc_id):
            now = self._clock.now()
            tasks: list[WorkOrderTaskNode] = []
            for spec in specs:
                prereq_revs = {dep: 1 for dep in spec.depends_on_task_ids}
                tasks.append(
                    WorkOrderTaskNode(
                        work_order_id=f"wo-{uuid4().hex[:12]}",
                        plan_id=plan_id,
                        task_id=spec.task_id,
                        case_id=case_id,
                        incident_id=incident_id,
                        department_id=department_id,
                        attempt_reference=spec.attempt_reference,
                        title=spec.title,
                        work_code=spec.work_code,
                        owning_officer_id=spec.owning_officer_id,
                        responsible_party_id=spec.responsible_party_id,
                        rubric_id=spec.rubric_id,
                        asset_id=spec.asset_id,
                        due_at=spec.due_at,
                        task_revision=1,
                        depends_on_task_ids=list(spec.depends_on_task_ids),
                        prerequisite_revisions=prereq_revs,
                        mandatory=spec.mandatory,
                        status="PLANNED",
                        milestones=LifecycleMilestones(),
                        history=[
                            TaskHistoryEntry(
                                event_kind="task.planned",
                                actor_id=spec.owning_officer_id,
                                note=f"Planned {spec.work_code}",
                                occurred_at=now,
                            )
                        ],
                    )
                )

            recompute_task_readiness_and_blockers(tasks, [])
            order, waves = compute_topological_waves(tasks)
            snap = self._assemble_snapshot(
                plan_id=plan_id,
                case_id=case_id,
                tracking_ref=tracking_ref,
                department_id=department_id,
                scope_jurisdiction=scope_jurisdiction,
                asset_or_zone=asset_or_zone,
                owner_id=owner_id,
                incident_id=incident_id,
                epoch=epoch,
                plan_revision=1,
                tasks=tasks,
                exceptions=[],
                order=order,
                waves=waves,
            )
            with self._state_lock:
                self._plans[plan_id] = snap
                self._exceptions[plan_id] = []
            return snap.model_copy(deep=True)

    def get_plan(self, plan_id: str) -> TaskPlanSnapshot:
        with self._state_lock:
            snap = self._plans.get(plan_id)
            if snap is None:
                raise KeyError(f"Unknown task plan '{plan_id}'.")
            return snap.model_copy(deep=True)

    def review_task_for_dispatch(
        self,
        plan_id: str,
        task_id: str,
        *,
        officer_id: str,
        responsible_party_id: str,
        rubric_id: str,
        message_version: str,
        allow_common_incident_dedup: bool = True,
    ) -> WorkOrderTaskNode:
        """Officer approves exact task, recipient, proof rubric, and message version."""
        with self._state_lock:
            snap = self._plans.get(plan_id)
            if snap is None:
                raise KeyError(f"Unknown task plan '{plan_id}'.")
            case_id, incident_id = snap.case_id, snap.incident_id

        with self._locks.acquire(case_id=case_id, incident_id=incident_id, task_id=task_id):
            with self._state_lock:
                snap = self._plans[plan_id]
                exceptions = self._exceptions.get(plan_id, [])
                recompute_task_readiness_and_blockers(snap.tasks, exceptions)
                task = next(t for t in snap.tasks if t.task_id == task_id)
                if task.blocker_reasons:
                    raise PrerequisiteBlockedError(
                        f"Task '{task_id}' cannot be reviewed/dispatched; blockers="
                        f"{task.blocker_reasons}."
                    )
                if task.rubric_id != rubric_id:
                    raise OfficerReviewRequiredError(
                        f"Rubric mismatch on task '{task_id}': expected '{task.rubric_id}', "
                        f"got '{rubric_id}'."
                    )
                now = self._clock.now()
                task.responsible_party_id = responsible_party_id
                task.officer_reviewed = True
                task.reviewed_by_officer_id = officer_id
                task.reviewed_message_version = message_version
                task.status = "APPROVED_FOR_DISPATCH"
                if allow_common_incident_dedup and incident_id:
                    task.dispatch_dedup_key = (
                        f"inc:{incident_id}:wc:{task.work_code}:party:{responsible_party_id}:"
                        f"msg:{message_version}:att:{task.attempt_reference}"
                    )
                else:
                    task.dispatch_dedup_key = (
                        f"wo:{task.work_order_id}:msg:{message_version}:r{task.task_revision}"
                    )
                task.history.append(
                    TaskHistoryEntry(
                        event_kind="task.officer_reviewed_for_dispatch",
                        actor_id=officer_id,
                        note=f"Approved recipient={responsible_party_id}, msg={message_version}",
                        occurred_at=now,
                    )
                )
                snap.plan_revision += 1
                return task.model_copy(deep=True)

    def prepare_dispatch_request(
        self,
        plan_id: str,
        task_id: str,
    ) -> DispatchRequestPacket:
        """Emit approved work-order dispatch request for A07, deduping shared incident mails."""
        with self._state_lock:
            snap = self._plans.get(plan_id)
            if snap is None:
                raise KeyError(f"Unknown task plan '{plan_id}'.")
            case_id, incident_id = snap.case_id, snap.incident_id

        with self._locks.acquire(
            case_id=case_id,
            incident_id=incident_id,
            task_id=task_id,
        ):
            with self._state_lock:
                snap = self._plans[plan_id]
                exceptions = self._exceptions.get(plan_id, [])
                recompute_task_readiness_and_blockers(snap.tasks, exceptions)
                task = next(t for t in snap.tasks if t.task_id == task_id)
                if task.blocker_reasons:
                    raise PrerequisiteBlockedError(
                        f"Prerequisite check failed before dispatch for '{task_id}': "
                        f"{task.blocker_reasons}."
                    )
                if (
                    not task.officer_reviewed
                    or not task.responsible_party_id
                    or not task.reviewed_message_version
                ):
                    raise OfficerReviewRequiredError(
                        f"Task '{task_id}' requires officer review of recipient, rubric, "
                        "and message version."
                    )

                dedup_key = (
                    task.dispatch_dedup_key or f"wo:{task.work_order_id}:r{task.task_revision}"
                )
                is_dup_incident_mail = dedup_key in self._issued_dispatch_keys
                now = self._clock.now()
                if not is_dup_incident_mail:
                    self._issued_dispatch_keys.add(dedup_key)
                    task.status = "DISPATCHED"
                    task.milestones.receipt_at = now
                    task.history.append(
                        TaskHistoryEntry(
                            event_kind="task.dispatched_to_a07",
                            actor_id=task.reviewed_by_officer_id or task.owning_officer_id,
                            note=f"Dispatch emitted key={dedup_key}",
                            occurred_at=now,
                        )
                    )
                else:
                    task.history.append(
                        TaskHistoryEntry(
                            event_kind="task.common_incident_dispatch_deduplicated",
                            actor_id="system",
                            note=f"Suppressed duplicate contractor mail for common key={dedup_key}",
                            occurred_at=now,
                        )
                    )

                return DispatchRequestPacket(
                    plan_id=plan_id,
                    work_order_id=task.work_order_id,
                    task_id=task.task_id,
                    case_id=task.case_id,
                    incident_id=task.incident_id,
                    department_id=task.department_id,
                    responsible_party_id=task.responsible_party_id,
                    rubric_id=task.rubric_id,
                    message_version=task.reviewed_message_version,
                    attempt_reference=task.attempt_reference,
                    task_revision=task.task_revision,
                    due_at=task.due_at,
                    dispatch_dedup_key=dedup_key,
                    deduplicated_common_incident_mail=is_dup_incident_mail,
                )

    def record_task_lifecycle_event(
        self,
        plan_id: str,
        task_id: str,
        *,
        action: TaskLifecycleAction,
        actor_id: str,
        note: str = "",
        evidence_refs: list[str] | None = None,
        promised_completion_at: datetime | None = None,
    ) -> TaskPlanSnapshot:
        """Advance task milestones/failures cleanly & propagate prerequisite invalidations."""
        with self._state_lock:
            snap = self._plans.get(plan_id)
            if snap is None:
                raise KeyError(f"Unknown task plan '{plan_id}'.")
            case_id, incident_id = snap.case_id, snap.incident_id

        with self._locks.acquire(case_id=case_id, incident_id=incident_id, task_id=task_id):
            with self._state_lock:
                snap = self._plans[plan_id]
                exceptions = self._exceptions.get(plan_id, [])
                recompute_task_readiness_and_blockers(snap.tasks, exceptions)
                task = next(t for t in snap.tasks if t.task_id == task_id)

                if (
                    action in {"start_work", "manual_complete", "verify_complete", "acknowledge"}
                    and task.blocker_reasons
                ):
                    raise PrerequisiteBlockedError(
                        f"Cannot execute '{action}' on '{task_id}' while blocked: "
                        f"{task.blocker_reasons}."
                    )

                now = self._clock.now()
                if evidence_refs:
                    for ref in evidence_refs:
                        if ref not in task.evidence_refs:
                            task.evidence_refs.append(ref)

                if action == "acknowledge":
                    task.status = "ACKNOWLEDGED"
                    task.milestones.accepted_at = now
                elif action == "start_work":
                    task.status = "IN_PROGRESS"
                elif action == "delay_progress":
                    task.status = "DELAYED"
                    if promised_completion_at is not None:
                        task.milestones.promised_completion_at = promised_completion_at
                elif action in {"manual_complete", "verify_complete"}:
                    if not task.evidence_refs and not (note or "").strip():
                        raise ValueError(
                            "Manual or verified completion requires evidence_refs or a note."
                        )
                    task.status = "COMPLETED_MANUAL" if action == "manual_complete" else "COMPLETED"
                    task.milestones.actual_completed_at = now
                elif action in {"fail_check", "decline", "request_rework", "correction"}:
                    task.status = (
                        "REWORK_REQUIRED"
                        if action in {"request_rework", "correction"}
                        else "FAILED"
                    )
                    task.task_revision += 1
                    task.officer_reviewed = False
                    # Downstream dependents with mismatched prerequisite revisions stay blocked.
                elif action == "cancel":
                    task.status = "CANCELLED"
                    task.officer_reviewed = False

                task.history.append(
                    TaskHistoryEntry(
                        event_kind=f"task.{action}",
                        actor_id=actor_id,
                        note=note or action,
                        occurred_at=now,
                    )
                )

                # Propagate state/revision invalidation across all downstream tasks
                recompute_task_readiness_and_blockers(snap.tasks, exceptions)

                snap.plan_revision += 1
                updated = self._refresh_snapshot_fields(snap)
                self._plans[plan_id] = updated
                return updated.model_copy(deep=True)

    def repin_downstream_prerequisite(
        self,
        plan_id: str,
        downstream_task_id: str,
        predecessor_task_id: str,
        *,
        officer_id: str,
    ) -> TaskPlanSnapshot:
        """Explicitly acknowledge revised predecessor completion so downstream can proceed."""
        with self._state_lock:
            snap = self._plans[plan_id]
            down = next(t for t in snap.tasks if t.task_id == downstream_task_id)
            pred = next(t for t in snap.tasks if t.task_id == predecessor_task_id)
            down.prerequisite_revisions[predecessor_task_id] = pred.task_revision
            down.history.append(
                TaskHistoryEntry(
                    event_kind="task.prerequisite_re_pinned",
                    actor_id=officer_id,
                    note=(
                        f"Updated expected revision for {predecessor_task_id} "
                        f"to r{pred.task_revision}"
                    ),
                    occurred_at=self._clock.now(),
                )
            )
            exceptions = self._exceptions.get(plan_id, [])
            recompute_task_readiness_and_blockers(snap.tasks, exceptions)
            snap.plan_revision += 1
            updated = self._refresh_snapshot_fields(snap)
            self._plans[plan_id] = updated
            return updated.model_copy(deep=True)

    def grant_prerequisite_exception(
        self,
        plan_id: str,
        *,
        task_id: str,
        predecessor_task_id: str,
        authority_ref: str,
        granted_by: str,
        reason: str,
    ) -> TaskPlanSnapshot:
        """Record an authorized exception unblocking downstream work despite predecessor blocker."""
        with self._state_lock:
            snap = self._plans[plan_id]
            pred = next(t for t in snap.tasks if t.task_id == predecessor_task_id)
            exc = TaskExceptionRecord(
                plan_id=plan_id,
                task_id=task_id,
                predecessor_task_id=predecessor_task_id,
                predecessor_revision=pred.task_revision,
                authority_ref=authority_ref,
                granted_by=granted_by,
                reason=reason,
                granted_at=self._clock.now(),
            )
            excs = self._exceptions.setdefault(plan_id, [])
            excs.append(exc)
            recompute_task_readiness_and_blockers(snap.tasks, excs)
            snap.exceptions = list(excs)
            snap.plan_revision += 1
            updated = self._refresh_snapshot_fields(snap)
            self._plans[plan_id] = updated
            return updated.model_copy(deep=True)

    def emit_completion_for_a08(self, plan_id: str) -> MandatoryTaskCompletionStatus:
        """Export mandatory-task completion check consumed by A08 canonical decision engine."""
        with self._state_lock:
            snap = self._plans[plan_id]
            incomplete = [
                t.task_id
                for t in snap.tasks
                if t.mandatory and t.status not in COMPLETED_TASK_STATES
            ]
            failed = [t.task_id for t in snap.tasks if t.status in {"FAILED", "REWORK_REQUIRED"}]
            done_cnt = sum(1 for t in snap.tasks if t.status in COMPLETED_TASK_STATES)
            return MandatoryTaskCompletionStatus(
                plan_id=plan_id,
                case_id=snap.case_id,
                all_mandatory_completed=len(incomplete) == 0,
                incomplete_mandatory_task_ids=incomplete,
                failed_or_rework_task_ids=failed,
                actual_completed_count=done_cnt,
            )

    def _refresh_snapshot_fields(self, snap: TaskPlanSnapshot) -> TaskPlanSnapshot:
        order, waves = compute_topological_waves(snap.tasks)
        return self._assemble_snapshot(
            plan_id=snap.plan_id,
            case_id=snap.case_id,
            tracking_ref=snap.c2_packet.tracking_ref,
            department_id=snap.department_id,
            scope_jurisdiction=snap.c2_packet.scope_jurisdiction,
            asset_or_zone=snap.c2_packet.asset_or_zone,
            owner_id=snap.c2_packet.owner_id,
            incident_id=snap.incident_id,
            epoch=snap.epoch,
            plan_revision=snap.plan_revision,
            tasks=snap.tasks,
            exceptions=self._exceptions.get(snap.plan_id, []),
            order=order,
            waves=waves,
        )

    @staticmethod
    def _assemble_snapshot(
        *,
        plan_id: str,
        case_id: str,
        tracking_ref: str,
        department_id: str,
        scope_jurisdiction: str,
        asset_or_zone: str,
        owner_id: str,
        incident_id: str | None,
        epoch: int,
        plan_revision: int,
        tasks: list[WorkOrderTaskNode],
        exceptions: list[TaskExceptionRecord],
        order: list[str],
        waves: list[list[str]],
    ) -> TaskPlanSnapshot:
        c2_tasks = [
            C2RequiredTaskSpec(
                task_id=t.task_id,
                title=t.title,
                work_code=t.work_code,
                owning_officer_id=t.owning_officer_id,
                responsible_party_id=t.responsible_party_id,
                rubric_id=t.rubric_id,
                due_at=t.due_at,
                depends_on_task_ids=list(t.depends_on_task_ids),
                mandatory=t.mandatory,
                prerequisite_revisions=dict(t.prerequisite_revisions),
            )
            for t in tasks
        ]
        due_max = max((t.due_at for t in tasks), default=PILOT_FREEZE_INSTANT)
        c2_packet = C2CaseTaskPacket(
            packet_id=f"c2-plan-{plan_id}-r{plan_revision}",
            case_id=case_id,
            tracking_ref=tracking_ref,
            epoch=epoch,
            department_id=department_id,
            asset_or_zone=asset_or_zone,
            scope_jurisdiction=scope_jurisdiction,
            risk_level="MEDIUM",
            owner_id=owner_id,
            required_tasks=c2_tasks,
            due_at=due_max,
            proof_requirements=sorted({t.rubric_id for t in tasks}),
            exclusions=[
                f"{t.task_id}:{','.join(t.blocker_reasons)}" for t in tasks if t.blocker_reasons
            ],
        )
        blockers = {t.task_id: list(t.blocker_reasons) for t in tasks if t.blocker_reasons}
        all_done = all(t.status in COMPLETED_TASK_STATES for t in tasks if t.mandatory)
        return TaskPlanSnapshot(
            plan_id=plan_id,
            case_id=case_id,
            incident_id=incident_id,
            department_id=department_id,
            epoch=epoch,
            plan_revision=plan_revision,
            topological_order=order,
            parallel_waves=waves,
            tasks=tasks,
            exceptions=exceptions,
            active_blockers=blockers,
            all_mandatory_completed=all_done,
            c2_packet=c2_packet,
        )
