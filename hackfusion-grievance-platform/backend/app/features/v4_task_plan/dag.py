"""Directed acyclic dependency validation & prerequisite invalidation logic (A06)."""

from __future__ import annotations

from collections import deque

from ._contracts_bridge import C2RequiredTaskSpec, validate_c2_task_dag
from .schemas import TaskExceptionRecord, WorkOrderTaskNode

COMPLETED_TASK_STATES = frozenset({"COMPLETED", "COMPLETED_MANUAL"})
INVALIDATED_PREREQ_STATES = frozenset({"FAILED", "REWORK_REQUIRED", "CANCELLED", "BLOCKED"})


def compute_topological_waves(tasks: list[WorkOrderTaskNode]) -> tuple[list[str], list[list[str]]]:
    """Validate acyclic DAG via contracts.v4 and group independent parallel tasks into waves."""
    c2_specs = [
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
    validate_c2_task_dag(c2_specs)

    in_degree: dict[str, int] = {t.task_id: len(t.depends_on_task_ids) for t in tasks}
    children: dict[str, list[str]] = {t.task_id: [] for t in tasks}
    for t in tasks:
        for dep in t.depends_on_task_ids:
            children[dep].append(t.task_id)

    queue: deque[str] = deque(sorted(tid for tid, deg in in_degree.items() if deg == 0))
    order: list[str] = []
    waves: list[list[str]] = []

    while queue:
        wave = sorted(queue)
        queue.clear()
        waves.append(wave)
        order.extend(wave)
        next_ready: list[str] = []
        for node in wave:
            for ch in children[node]:
                in_degree[ch] -= 1
                if in_degree[ch] == 0:
                    next_ready.append(ch)
        for nxt in sorted(next_ready):
            queue.append(nxt)

    return order, waves


def recompute_task_readiness_and_blockers(
    tasks: list[WorkOrderTaskNode],
    exceptions: list[TaskExceptionRecord],
) -> None:
    """Propagate prerequisite completion, revision mismatches & blockers across the DAG."""
    by_id = {t.task_id: t for t in tasks}
    exc_keys = {(e.task_id, e.predecessor_task_id, e.predecessor_revision) for e in exceptions}
    order, _waves = compute_topological_waves(tasks)

    for tid in order:
        task = by_id[tid]
        if task.status in COMPLETED_TASK_STATES or task.status == "CANCELLED":
            task.blocker_reasons = []
            continue

        blockers: list[str] = []
        for dep_id in task.depends_on_task_ids:
            dep = by_id[dep_id]
            expected_rev = task.prerequisite_revisions.get(dep_id, dep.task_revision)
            has_exc = (tid, dep_id, dep.task_revision) in exc_keys

            if has_exc:
                continue
            if dep.status in INVALIDATED_PREREQ_STATES:
                blockers.append(f"PREREQUISITE_INVALIDATED:{dep_id}:{dep.status}")
            elif dep.status not in COMPLETED_TASK_STATES:
                blockers.append(f"PREREQUISITE_INCOMPLETE:{dep_id}:{dep.status}")
            elif dep.task_revision != expected_rev:
                blockers.append(
                    f"PREREQUISITE_REVISION_MISMATCH:{dep_id}:"
                    f"expected_r{expected_rev}_got_r{dep.task_revision}"
                )

        task.blocker_reasons = blockers
        if blockers:
            # Failed/revised predecessors invalidate any downstream ready or approved state
            if task.status in {"READY", "APPROVED_FOR_DISPATCH", "DISPATCHED"}:
                task.status = "BLOCKED"
                task.officer_reviewed = False
            elif task.status == "PLANNED":
                task.status = "BLOCKED"
        else:
            if task.status in {"PLANNED", "BLOCKED"}:
                task.status = "READY"
