"""Shared incident coordinator enforcing incident locking, independence & privacy."""

from __future__ import annotations

import threading
from typing import Any

from app.features.v4_runtime import CanonicalLockManager

from ._contracts_bridge import C4ConsultationCoverageSnapshot, VirtualClock
from .matching import compute_canonical_incident_key, evaluate_candidate_match
from .schemas import (
    AggregateMutationBlockedError,
    CrossDepartmentVisibilityError,
    DepartmentalIncidentTask,
    IncidentMapFeature,
    IncidentProjectionState,
    IncidentRecordView,
    IncidentReportCandidate,
    LinkedCaseProjection,
    MapAndListProjection,
    TaskExecutionState,
)


class SharedIncidentCoordinator:
    """Thread-safe coordinator managing incident aggregates without eroding case independence."""

    def __init__(
        self,
        *,
        lock_manager: CanonicalLockManager | None = None,
        clock: VirtualClock | None = None,
        min_public_cohort_size: int = 3,
    ) -> None:
        self._locks = lock_manager or CanonicalLockManager()
        self._clock = clock
        self._min_public_cohort_size = max(2, min_public_cohort_size)
        self._state_lock = threading.RLock()
        self._incidents: dict[str, IncidentRecordView] = {}
        self._case_to_incident: dict[str, str] = {}
        self._consultation_active_incidents: set[str] = set()

    def get_incident(self, incident_id: str) -> IncidentRecordView | None:
        with self._locks.acquire(incident_id=incident_id):
            with self._state_lock:
                rec = self._incidents.get(incident_id)
                return rec.model_copy(deep=True) if rec is not None else None

    def set_consultation_active(self, incident_id: str, *, active: bool = True) -> None:
        with self._locks.acquire(incident_id=incident_id):
            with self._state_lock:
                if active:
                    self._consultation_active_incidents.add(incident_id)
                else:
                    self._consultation_active_incidents.discard(incident_id)

    def coordinate_report(
        self,
        report: IncidentReportCandidate,
        *,
        authority_ref: str = "CATEGORY_MASTER_SUPERVISOR_V1",
    ) -> IncidentRecordView:
        """Acquire an incident lock, match candidates, and ensure 1 repair task for matches."""
        candidate_key = compute_canonical_incident_key(report)

        with self._locks.acquire(incident_id=candidate_key):
            with self._state_lock:
                existing = self._incidents.get(candidate_key)

            # Check existing incidents inside same department/category if key falls back to case_id
            matched_incident_id: str | None = candidate_key if existing is not None else None
            match_reason = "canonical_structural_identity"
            matched_signals: list[str] = []
            review_required = False

            if matched_incident_id is None:
                with self._state_lock:
                    dept_cands = [
                        inc
                        for inc in self._incidents.values()
                        if inc.lead_department_code == report.department_code
                        and inc.category_id == report.category_id
                    ]
                for inc in dept_cands:
                    if not inc.linked_cases:
                        continue
                    rep = inc.linked_cases[0]
                    synthetic_rep = IncidentReportCandidate(
                        case_id=rep.case_id,
                        tracking_ref=rep.tracking_ref,
                        department_code=inc.lead_department_code,
                        category_id=inc.category_id,
                        jurisdiction_code=inc.jurisdiction_code,
                        asset_id=inc.asset_id,
                        segment_key=inc.segment_key,
                        service_topology_key=inc.service_topology_key,
                        owner_id=inc.lead_owner_id,
                        title=inc.merge_rationale or report.title,
                        description=inc.merge_rationale or report.description,
                        lat=inc.lat,
                        lon=inc.lon,
                        occurred_at=report.occurred_at,
                        case_due_at=rep.case_due_at,
                    )
                    expl = evaluate_candidate_match(synthetic_rep, report)
                    if expl.classification == "EXACT_SHARED_MATCH":
                        matched_incident_id = inc.incident_id
                        match_reason = expl.explanation
                        matched_signals = expl.signals
                        break
                    if expl.classification == "AMBIGUOUS_REVIEW_REQUIRED":
                        matched_incident_id = inc.incident_id
                        match_reason = expl.explanation
                        matched_signals = expl.signals
                        review_required = True
                        break

            with self._state_lock:
                target_id = matched_incident_id or candidate_key
                target = self._incidents.get(target_id)
                audience = (
                    "restricted"
                    if (report.is_sensitive or report.identity_hiding)
                    else "citizen_owner"
                )
                proof_scope = f"case_private:{report.case_id}:role:{audience}"

                new_link = LinkedCaseProjection(
                    case_id=report.case_id,
                    tracking_ref=report.tracking_ref,
                    department_code=report.department_code,
                    audience_scope=audience,  # type: ignore[arg-type]
                    proof_access_scope=proof_scope,
                    case_due_at=report.case_due_at,
                    link_status="PROPOSED_REVIEW" if review_required else "LINKED",
                    link_reason=match_reason,
                    match_signals=matched_signals,
                    independent_case_status=report.independent_status,
                    is_sensitive=report.is_sensitive,
                    identity_hiding=report.identity_hiding,
                )

                if target is None:
                    repair_task = DepartmentalIncidentTask(
                        task_id=f"task-{target_id}-{report.department_code}",
                        incident_id=target_id,
                        department_code=report.department_code,
                        owning_officer_id=report.owner_id,
                        work_code=report.work_code,
                        task_status="PLANNED",
                        affected_segment=report.segment_key,
                        shared_metadata={
                            "asset_id": report.asset_id,
                            "segment_key": report.segment_key,
                            "jurisdiction_code": report.jurisdiction_code,
                        },
                        supervisor_approved_metadata=False,
                    )
                    target = IncidentRecordView(
                        incident_id=target_id,
                        scope_revision=1,
                        lead_department_code=report.department_code,
                        lead_owner_id=report.owner_id,
                        authority_ref=authority_ref,
                        asset_id=report.asset_id,
                        segment_key=report.segment_key,
                        service_topology_key=report.service_topology_key,
                        category_id=report.category_id,
                        jurisdiction_code=report.jurisdiction_code,
                        projection_state="INVESTIGATION",
                        review_required=review_required,
                        merge_rationale=(
                            f"{report.title}: grouped by {report.department_code}/"
                            f"{report.asset_id or report.segment_key or report.case_id}."
                        ),
                        affected_scope={
                            "jurisdiction_code": report.jurisdiction_code,
                            "locality": report.locality,
                            "asset_id": report.asset_id,
                            "segment_key": report.segment_key,
                        },
                        linked_cases=[new_link],
                        tasks=[repair_task],
                        authorized_cohort_refs=[report.case_id],
                        lat=report.lat,
                        lon=report.lon,
                    )
                    self._incidents[target_id] = target
                else:
                    if all(lc.case_id != report.case_id for lc in target.linked_cases):
                        target.linked_cases.append(new_link)
                        target.scope_revision += 1
                    if report.case_id not in target.authorized_cohort_refs:
                        target.authorized_cohort_refs.append(report.case_id)
                    if review_required:
                        target.review_required = True
                    # Do NOT create a duplicate repair request for the same lead department!
                    if all(t.department_code != report.department_code for t in target.tasks):
                        target.tasks.append(
                            DepartmentalIncidentTask(
                                task_id=f"task-{target_id}-{report.department_code}",
                                incident_id=target_id,
                                department_code=report.department_code,
                                owning_officer_id=report.owner_id,
                                work_code=report.work_code,
                                task_status="PLANNED",
                                affected_segment=report.segment_key,
                                shared_metadata={},
                                supervisor_approved_metadata=False,
                            )
                        )

                self._case_to_incident[report.case_id] = target.incident_id
                return target.model_copy(deep=True)

    def add_departmental_task(
        self,
        incident_id: str,
        *,
        department_code: str,
        owning_officer_id: str,
        work_code: str,
        affected_segment: str | None = None,
        shared_metadata: dict[str, Any] | None = None,
        supervisor_approved_metadata: bool = False,
    ) -> DepartmentalIncidentTask:
        """Create a separate department task without sharing unapproved metadata cross-dept."""
        with self._locks.acquire(incident_id=incident_id):
            with self._state_lock:
                inc = self._incidents.get(incident_id)
                if inc is None:
                    raise KeyError(f"Unknown incident '{incident_id}'.")
                existing = next(
                    (
                        t
                        for t in inc.tasks
                        if t.department_code == department_code
                        and t.work_code == work_code
                        and (t.affected_segment or "") == (affected_segment or "")
                    ),
                    None,
                )
                if existing is not None:
                    return existing.model_copy(deep=True)
                task = DepartmentalIncidentTask(
                    task_id=f"task-{incident_id}-{department_code}-{len(inc.tasks) + 1}",
                    incident_id=incident_id,
                    department_code=department_code,
                    owning_officer_id=owning_officer_id,
                    work_code=work_code,
                    task_status="PLANNED",
                    affected_segment=affected_segment,
                    shared_metadata=dict(shared_metadata or {}),
                    supervisor_approved_metadata=supervisor_approved_metadata,
                )
                inc.tasks.append(task)
                inc.scope_revision += 1
                return task.model_copy(deep=True)

    def get_department_scoped_tasks(
        self,
        incident_id: str,
        *,
        viewer_department_code: str,
        is_supervisor_or_admin: bool = False,
    ) -> list[DepartmentalIncidentTask]:
        """Enforce cross-department visibility: unapproved internal tasks stay hidden."""
        with self._locks.acquire(incident_id=incident_id):
            with self._state_lock:
                inc = self._incidents.get(incident_id)
                if inc is None:
                    raise KeyError(f"Unknown incident '{incident_id}'.")
                visible: list[DepartmentalIncidentTask] = []
                for task in inc.tasks:
                    if is_supervisor_or_admin or task.department_code == viewer_department_code:
                        visible.append(task.model_copy(deep=True))
                    elif task.supervisor_approved_metadata:
                        # Cross-department partner sees only approved metadata projection.
                        visible.append(
                            DepartmentalIncidentTask(
                                task_id=task.task_id,
                                incident_id=task.incident_id,
                                department_code=task.department_code,
                                owning_officer_id="[SUPERVISOR_COORDINATED]",
                                work_code=task.work_code,
                                task_status=task.task_status,
                                affected_segment=task.affected_segment,
                                shared_metadata=dict(task.shared_metadata),
                                supervisor_approved_metadata=True,
                            )
                        )
                return visible

    def assert_cross_department_task_access(
        self,
        incident_id: str,
        *,
        task_id: str,
        viewer_department_code: str,
        is_supervisor: bool = False,
    ) -> DepartmentalIncidentTask:
        with self._locks.acquire(incident_id=incident_id):
            with self._state_lock:
                inc = self._incidents[incident_id]
                task = next(t for t in inc.tasks if t.task_id == task_id)
                if (
                    not is_supervisor
                    and task.department_code != viewer_department_code
                    and not task.supervisor_approved_metadata
                ):
                    raise CrossDepartmentVisibilityError(
                        f"Department '{viewer_department_code}' cannot inspect unapproved internal "
                        f"task '{task_id}' owned by '{task.department_code}'."
                    )
                return task.model_copy(deep=True)

    def unlink_case(
        self,
        incident_id: str,
        *,
        case_id: str,
        reason: str = "operator_split",
    ) -> tuple[IncidentRecordView, IncidentRecordView]:
        """Split a case into an independent incident even while consultation is active."""
        with self._locks.acquire(incident_id=incident_id):
            with self._state_lock:
                inc = self._incidents.get(incident_id)
                if inc is None:
                    raise KeyError(f"Unknown incident '{incident_id}'.")
                target_link = next((lc for lc in inc.linked_cases if lc.case_id == case_id), None)
                if target_link is None:
                    raise KeyError(f"Case '{case_id}' is not linked to '{incident_id}'.")

                during_consultation = incident_id in self._consultation_active_incidents
                target_link.link_status = "UNLINKED"
                target_link.link_reason = (
                    f"{reason} (split during active consultation)"
                    if during_consultation
                    else reason
                )
                inc.authorized_cohort_refs = [
                    cid for cid in inc.authorized_cohort_refs if cid != case_id
                ]
                inc.scope_revision += 1

                # Create standalone single-case incident preserving SLA/status independence
                new_id = f"{incident_id}:split:{case_id}"
                standalone_link = target_link.model_copy(
                    update={"link_status": "LINKED", "link_reason": f"split_from:{incident_id}"}
                )
                standalone = IncidentRecordView(
                    incident_id=new_id,
                    scope_revision=1,
                    lead_department_code=target_link.department_code,
                    lead_owner_id=inc.lead_owner_id,
                    authority_ref=inc.authority_ref,
                    category_id=inc.category_id,
                    jurisdiction_code=inc.jurisdiction_code,
                    projection_state=inc.projection_state,
                    merge_rationale=f"Unlinked standalone incident for {target_link.tracking_ref}.",
                    affected_scope={"case_id": case_id},
                    linked_cases=[standalone_link],
                    tasks=[
                        DepartmentalIncidentTask(
                            task_id=f"task-{new_id}",
                            incident_id=new_id,
                            department_code=target_link.department_code,
                            owning_officer_id=inc.lead_owner_id,
                            work_code="STANDALONE_FOLLOWUP",
                            task_status="ACTIVE" if during_consultation else "PLANNED",
                        )
                    ],
                    authorized_cohort_refs=[case_id],
                )
                self._incidents[new_id] = standalone
                self._case_to_incident[case_id] = new_id
                return inc.model_copy(deep=True), standalone.model_copy(deep=True)

    def update_projection_state(
        self,
        incident_id: str,
        *,
        projection_state: IncidentProjectionState,
        task_status: TaskExecutionState | None = None,
    ) -> IncidentRecordView:
        with self._locks.acquire(incident_id=incident_id):
            with self._state_lock:
                inc = self._incidents[incident_id]
                inc.projection_state = projection_state
                if task_status is not None and inc.tasks:
                    inc.tasks[0].task_status = task_status
                return inc.model_copy(deep=True)

    def record_b06_failure_segments(
        self,
        incident_id: str,
        *,
        failed_segments: list[str],
        dissenting_case_ids: list[str] | None = None,
        coverage_snapshot: C4ConsultationCoverageSnapshot | None = None,
    ) -> IncidentRecordView:
        """Accept B06 failure segment & localized dissent projections without bulk-closing cases."""
        with self._locks.acquire(incident_id=incident_id):
            with self._state_lock:
                inc = self._incidents[incident_id]
                for seg in failed_segments:
                    if seg not in inc.failed_segments:
                        inc.failed_segments.append(seg)
                dissent_set = set(dissenting_case_ids or [])
                if coverage_snapshot is not None:
                    for resp in coverage_snapshot.latest_responses:
                        if resp.outcome in {"partial", "unresolved"}:
                            dissent_set.add(resp.case_id)
                        if resp.segment_hint and resp.outcome in {"partial", "unresolved"}:
                            if resp.segment_hint not in inc.failed_segments:
                                inc.failed_segments.append(resp.segment_hint)

                dissent_count = 0
                for lc in inc.linked_cases:
                    if lc.case_id in dissent_set and lc.link_status in {"LINKED", "DISPUTED"}:
                        lc.dissent_recorded = True
                        lc.link_status = "DISPUTED"
                        if failed_segments and lc.failure_segment is None:
                            lc.failure_segment = failed_segments[0]
                    if lc.dissent_recorded:
                        dissent_count += 1

                inc.localized_dissent_count = dissent_count
                if dissent_count > 0 or inc.failed_segments:
                    inc.projection_state = "PARTIAL"
                inc.scope_revision += 1
                return inc.model_copy(deep=True)

    @staticmethod
    def attempt_aggregate_case_status_mutation(incident_id: str, *, target_status: str) -> None:
        """Block aggregate events from closing or reopening all linked individual cases."""
        raise AggregateMutationBlockedError(
            f"Aggregate incident '{incident_id}' cannot bulk-transition linked individual cases "
            f"to '{target_status}'; each case transitions independently after its own decision."
        )

    def project_map_and_list(
        self,
        *,
        viewer_role: str = "officer",
        viewer_department_code: str | None = None,
    ) -> MapAndListProjection:
        """Export accessible map + list items while suppressing sensitive or small cohorts."""
        features: list[IncidentMapFeature] = []
        suppressed = 0
        is_public_or_external = viewer_role in {"citizen", "public"}

        with self._state_lock:
            incidents = sorted(self._incidents.values(), key=lambda i: i.incident_id)

        for inc in incidents:
            active_links = [
                lc
                for lc in inc.linked_cases
                if lc.link_status in {"LINKED", "PROPOSED_REVIEW", "DISPUTED"}
            ]
            has_sensitive = any(lc.is_sensitive or lc.identity_hiding for lc in active_links)
            small_identifying_group = len(active_links) < self._min_public_cohort_size

            # Suppress sensitive or small identifying cohorts on citizen/public views
            if is_public_or_external and (has_sensitive or small_identifying_group):
                suppressed += 1
                continue

            # Department officers from another department see only approved cross-dept metadata
            cross_dept = bool(
                viewer_department_code
                and viewer_department_code != inc.lead_department_code
                and viewer_role != "supervisor"
                and viewer_role != "admin"
            )
            if cross_dept and not any(t.supervisor_approved_metadata for t in inc.tasks):
                suppressed += 1
                continue

            task_summaries = [
                {
                    "task_id": t.task_id,
                    "department_code": t.department_code,
                    "status": t.task_status,
                    "affected_segment": t.affected_segment,
                }
                for t in inc.tasks
                if (
                    not cross_dept
                    or t.department_code == viewer_department_code
                    or t.supervisor_approved_metadata
                )
            ]
            actions = ["inspect_list"]
            if viewer_role in {"officer", "supervisor", "admin"} and not cross_dept:
                actions.extend(["link_case", "split_case"])
                if inc.review_required:
                    actions.append("review_ambiguous_match")

            coords_visible = not has_sensitive and not is_public_or_external
            features.append(
                IncidentMapFeature(
                    incident_id=inc.incident_id,
                    scope_revision=inc.scope_revision,
                    title=inc.merge_rationale,
                    department_code=inc.lead_department_code,
                    lead_owner_id="[SUPERVISOR_COORDINATED]" if cross_dept else inc.lead_owner_id,
                    projection_state=inc.projection_state,
                    lat=inc.lat if coords_visible else None,
                    lon=inc.lon if coords_visible else None,
                    coordinates_visible=coords_visible
                    and inc.lat is not None
                    and inc.lon is not None,
                    merge_rationale=inc.merge_rationale,
                    affected_scope_label=(
                        str(
                            inc.affected_scope.get("segment_key")
                            or inc.affected_scope.get("locality")
                            or inc.category_id
                        )
                    ),
                    linked_case_count=len(active_links),
                    failed_segments=list(inc.failed_segments),
                    per_task_statuses=task_summaries,
                    authorized_actions=actions,
                    suppressed_from_public=has_sensitive or small_identifying_group,
                )
            )

        notice = (
            f"{suppressed} sensitive or small identifying cohort(s) suppressed from this view."
            if suppressed > 0
            else None
        )
        return MapAndListProjection(
            viewer_role=viewer_role,
            viewer_department_code=viewer_department_code,
            map_features=features,
            list_items=features,
            suppressed_groups_count=suppressed,
            suppression_notice=notice,
        )
