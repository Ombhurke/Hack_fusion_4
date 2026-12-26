"""Versioned contractor eligibility, pre-dispatch revalidation & cutover service (A05)."""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import date, datetime
from pathlib import Path

from app.features.department_ai.fieldwork_contacts import mask_email_for_display

from ._contracts_bridge import (
    PILOT_FREEZE_INSTANT,
    C2CaseTaskPacket,
    C2ContractorRecord,
    C2RequiredTaskSpec,
    VirtualClock,
    evaluate_contractor_eligibility,
)
from .importer import _is_synthetic_record, parse_and_stage_contractor_batch
from .schemas import (
    CutoverRehearsalReport,
    DispatchBlockedError,
    EligibilityLookupResult,
    EligibleContractorCard,
    EnvironmentScope,
    ExclusionReasonRecord,
    ManualRoutingTaskSpec,
    PreDispatchRevalidationResult,
    StagedDirectoryBatch,
)


class ContractorEligibilityRegistry:
    """Thread-safe versioned contractor directory & eligibility service per Playbook pp. 31-35."""

    def __init__(
        self,
        *,
        environment_scope: EnvironmentScope = "staging",
        clock: VirtualClock | None = None,
    ) -> None:
        self._env: EnvironmentScope = environment_scope
        self._clock = clock or VirtualClock(PILOT_FREEZE_INSTANT)
        self._lock = threading.RLock()
        self._staged_batches: dict[str, StagedDirectoryBatch] = {}
        self._seen_batch_shas: set[str] = set()
        self._versions: dict[str, list[C2ContractorRecord]] = {}
        self._active_version_by_dept: dict[str, str] = {}
        self._version_history: list[dict[str, str]] = []
        self._revoked_contacts: set[tuple[str, str]] = set()
        self._revoked_authorities: set[str] = set()
        self._max_workload_age_days: int = 14

    def _today(self) -> date:
        return self._clock.now().date()

    def stage_upload(
        self,
        filename: str,
        data: bytes,
        *,
        directory_version: str,
        allowed_departments: set[str] | None = None,
        allow_multi_tab_split: bool = False,
        target_sheet: str | None = None,
    ) -> StagedDirectoryBatch:
        with self._lock:
            prev_recs: list[C2ContractorRecord] = []
            if target_sheet is None and len(self._active_version_by_dept) == 1:
                only_ver = next(iter(self._active_version_by_dept.values()))
                prev_recs = list(self._versions.get(only_ver, ()))
            batch = parse_and_stage_contractor_batch(
                filename,
                data,
                environment_scope=self._env,
                directory_version=directory_version,
                allowed_departments=allowed_departments,
                allow_multi_tab_split=allow_multi_tab_split,
                target_sheet=target_sheet,
                previous_records=prev_recs,
                known_batch_shas=self._seen_batch_shas,
                as_of_date=self._today(),
            )
            if not batch.replayed_duplicate_batch:
                self._staged_batches[batch.batch_sha256] = batch
                self._seen_batch_shas.add(batch.batch_sha256)
            return batch

    def publish_staged_batch(
        self,
        batch_sha256: str,
        *,
        first_reviewer_id: str,
        second_reviewer_id: str,
        reason: str,
        missing_row_decision: str | None = None,
    ) -> StagedDirectoryBatch:
        """Two-person review gate publishing a validated directory version atomically."""
        with self._lock:
            batch = self._staged_batches.get(batch_sha256)
            if batch is None:
                raise KeyError(f"Unknown staged batch '{batch_sha256}'.")
            if batch.error_count > 0:
                raise ValueError(
                    f"Cannot publish batch with {batch.error_count} validation error(s)."
                )
            if (
                not first_reviewer_id
                or not second_reviewer_id
                or first_reviewer_id == second_reviewer_id
            ):
                raise PermissionError(
                    "Two distinct authorized reviewers are required to publish a directory version."
                )
            if (
                batch.diff.requires_missing_row_decision
                and not (missing_row_decision or "").strip()
            ):
                raise ValueError("Missing rows detected in diff; explicit decision is required.")

            self._versions[batch.directory_version] = list(batch.records)
            for dept in {r.department_id for r in batch.records}:
                self._active_version_by_dept[dept] = batch.directory_version
            published = batch.model_copy(update={"status": "PUBLISHED"})
            self._staged_batches[batch_sha256] = published
            self._version_history.append(
                {
                    "action": "publish",
                    "directory_version": batch.directory_version,
                    "first_reviewer_id": first_reviewer_id,
                    "second_reviewer_id": second_reviewer_id,
                    "reason": reason,
                    "timestamp": self._clock.now().isoformat(),
                }
            )
            return published

    def seed_synthetic_workbook(
        self,
        workbook_path: Path,
        *,
        directory_version: str = "sim-dir-v1",
        first_reviewer_id: str = "sim-custodian-1",
        second_reviewer_id: str = "sim-supervisor-2",
    ) -> list[StagedDirectoryBatch]:
        """Explicitly load LokSuno_Contractors_Synthetic.xlsx into non-production stores."""
        if self._env == "production":
            raise PermissionError("Synthetic directory fixtures are blocked in production mode.")
        raw = workbook_path.read_bytes()
        batches: list[StagedDirectoryBatch] = []
        for sheet_name in ("Roads", "Water", "Sanitation", "Electricity"):
            ver = f"{directory_version}:{sheet_name.lower()}"
            batch = self.stage_upload(
                workbook_path.name,
                raw,
                directory_version=ver,
                target_sheet=sheet_name,
            )
            pub = self.publish_staged_batch(
                batch.batch_sha256,
                first_reviewer_id=first_reviewer_id,
                second_reviewer_id=second_reviewer_id,
                reason="Explicit Page 34 synthetic harness seed",
            )
            batches.append(pub)
        return batches

    def load_approved_records(
        self,
        records: list[C2ContractorRecord],
        *,
        directory_version: str,
        actor_id: str = "admin-cutover",
    ) -> None:
        """Load pre-validated authorized records directly (enforcing production isolation)."""
        with self._lock:
            if self._env == "production" and any(_is_synthetic_record(r) for r in records):
                raise PermissionError(
                    "Synthetic/demo SIM-* records cannot be activated in production scope."
                )
            self._versions[directory_version] = list(records)
            for dept in {r.department_id for r in records}:
                self._active_version_by_dept[dept] = directory_version
            self._version_history.append(
                {
                    "action": "activate_direct",
                    "directory_version": directory_version,
                    "actor_id": actor_id,
                    "timestamp": self._clock.now().isoformat(),
                }
            )

    def rollback_department_version(
        self,
        department_id: str,
        *,
        target_version: str,
        actor_id: str,
        reason: str,
    ) -> str:
        """Roll back department directory safely to a previously approved live version."""
        with self._lock:
            if target_version not in self._versions:
                raise KeyError(f"Unknown approved directory version '{target_version}'.")
            self._active_version_by_dept[department_id] = target_version
            self._version_history.append(
                {
                    "action": "rollback",
                    "department_id": department_id,
                    "directory_version": target_version,
                    "actor_id": actor_id,
                    "reason": reason,
                    "timestamp": self._clock.now().isoformat(),
                }
            )
            return target_version

    def revoke_contact(
        self, contractor_id: str, contact_version: str, *, actor_id: str = "admin"
    ) -> None:
        with self._lock:
            self._revoked_contacts.add((contractor_id, contact_version))
            self._version_history.append(
                {
                    "action": "revoke_contact",
                    "contractor_id": contractor_id,
                    "contact_version": contact_version,
                    "actor_id": actor_id,
                    "timestamp": self._clock.now().isoformat(),
                }
            )

    def revoke_authority(self, authority_ref: str) -> None:
        with self._lock:
            self._revoked_authorities.add(authority_ref)

    def _active_records_for_dept(self, department_id: str) -> tuple[str, list[C2ContractorRecord]]:
        ver = self._active_version_by_dept.get(department_id)
        if not ver:
            return ("UNAVAILABLE", [])
        return (ver, list(self._versions.get(ver, [])))

    def find_eligible_contractors(
        self,
        *,
        case_id: str,
        tracking_ref: str,
        municipality_code: str,
        department_id: str,
        zone_or_ward: str,
        work_code: str,
        epoch: int = 1,
        expected_owner_id: str | None = None,
        required_equipment: str | None = None,
        due_at: datetime | None = None,
        is_sensitive: bool = False,
        identity_hiding: bool = False,
    ) -> EligibilityLookupResult:
        """Strictly filter before deterministic ranking; open manual task when empty or blocked."""
        as_of = self._today()
        with self._lock:
            dir_version, pool = self._active_records_for_dept(department_id)
            revoked_contacts = set(self._revoked_contacts)
            revoked_auths = set(self._revoked_authorities)

        # Fail closed when live directory is missing or empty (never fall back to fixtures!).
        if dir_version == "UNAVAILABLE" or not pool:
            task = ManualRoutingTaskSpec(
                task_id=f"manual-route-{case_id}-{department_id}",
                case_id=case_id,
                department_id=department_id,
                zone_or_ward=zone_or_ward,
                work_code=work_code,
                reason_code="DIRECTORY_UNAVAILABLE_OR_EMPTY",
                reason_detail=(
                    f"No approved directory version active for department '{department_id}'; "
                    "created manual officer routing task."
                ),
                created_at=self._clock.now(),
            )
            c2_empty = self._build_c2_packet(
                case_id=case_id,
                tracking_ref=tracking_ref,
                epoch=epoch,
                department_id=department_id,
                asset_or_zone=zone_or_ward,
                municipality_code=municipality_code,
                owner_id=expected_owner_id or "UNASSIGNED_OFFICER",
                due_at=due_at or self._clock.now(),
                eligible_records=[],
                exclusions=["DIRECTORY_UNAVAILABLE_OR_EMPTY"],
                rejection_reasons=["DIRECTORY_UNAVAILABLE_OR_EMPTY"],
                outcome="NO_MATCH_MANUAL_TASK",
                is_sensitive=is_sensitive,
                identity_hiding=identity_hiding,
                work_code=work_code,
            )
            return EligibilityLookupResult(
                case_id=case_id,
                tracking_ref=tracking_ref,
                epoch=epoch,
                environment_scope=self._env,
                directory_version=dir_version,
                snapshot_token=self._snapshot_hash(dir_version, [], []),
                municipality_code=municipality_code,
                department_id=department_id,
                zone_or_ward=zone_or_ward,
                work_code=work_code,
                expected_owner_id=expected_owner_id,
                outcome="NO_MATCH_MANUAL_TASK",
                manual_routing_task=task,
                c2_packet=c2_empty,
                checked_as_of=as_of,
            )

        eligible: list[C2ContractorRecord] = []
        exclusions: list[ExclusionReasonRecord] = []

        for rec in pool:
            ok, reasons = evaluate_contractor_eligibility(
                rec,
                department_id=department_id,
                jurisdiction_label=municipality_code,
                zone_or_ward=zone_or_ward,
                work_code=work_code,
                as_of_date=as_of,
            )
            if expected_owner_id is not None and rec.owner_id != expected_owner_id:
                reasons.append("WRONG_ASSET_OWNER")
            if rec.authority_ref in revoked_auths:
                reasons.append("AUTHORITY_REVOKED")
            if (rec.contractor_id, rec.contact_version) in revoked_contacts:
                reasons.append("CONTACT_REVOKED")
            if (as_of - rec.workload_as_of).days > self._max_workload_age_days:
                reasons.append("STALE_WORKLOAD_SNAPSHOT")
            if required_equipment and required_equipment.lower() not in rec.equipment.lower():
                reasons.append("MISSING_REQUIRED_EQUIPMENT")
            if self._env == "production" and _is_synthetic_record(rec):
                reasons.append("SYNTHETIC_RECORD_BLOCKED_IN_PRODUCTION")

            if reasons or not ok:
                exclusions.append(
                    ExclusionReasonRecord(
                        contractor_id=rec.contractor_id,
                        contract_id=rec.contract_id,
                        contact_version=rec.contact_version,
                        source_ref=rec.source_ref,
                        directory_version=dir_version,
                        reason_codes=sorted(set(reasons)),
                    )
                )
            else:
                eligible.append(rec)

        # Deterministic municipal ordering: spare capacity descending, contractor_id ascending
        eligible.sort(
            key=lambda r: (
                -((r.max_jobs or 0) - (r.active_jobs or 0)),
                r.contractor_id,
                r.contract_id,
            )
        )

        cards = [
            EligibleContractorCard(
                contractor_id=r.contractor_id,
                contract_id=r.contract_id,
                full_name=r.full_name,
                designation=r.designation,
                field_team=r.field_team,
                equipment=r.equipment,
                owner_id=r.owner_id,
                authority_ref=r.authority_ref,
                contact_version=r.contact_version,
                source_ref=r.source_ref,
                directory_version=dir_version,
                valid_to=r.valid_to,
                availability=r.availability,
                max_jobs=r.max_jobs,
                active_jobs=r.active_jobs,
                spare_capacity=(
                    (r.max_jobs - r.active_jobs)
                    if r.max_jobs is not None and r.active_jobs is not None
                    else None
                ),
                workload_as_of=r.workload_as_of,
                masked_email=mask_email_for_display(r.email),
                is_internal_crew=(
                    "MUNICIPAL_CREW" in r.contract_id.upper() or "CREW" in r.contractor_id.upper()
                ),
                ranking_tie_break_note=(
                    f"spare={((r.max_jobs or 0) - (r.active_jobs or 0))} "
                    f"authority={r.authority_ref}"
                ),
            )
            for r in eligible
        ]

        outcome: str = "ELIGIBLE" if eligible else "NO_MATCH_MANUAL_TASK"
        manual_task = None
        if not eligible:
            dominant_reasons = sorted({rc for ex in exclusions for rc in ex.reason_codes})[:6]
            manual_task = ManualRoutingTaskSpec(
                task_id=f"manual-route-{case_id}-{department_id}",
                case_id=case_id,
                department_id=department_id,
                zone_or_ward=zone_or_ward,
                work_code=work_code,
                reason_code="NO_ELIGIBLE_ACTIVE_CONTRACTOR",
                reason_detail=(
                    f"Zero eligible teams for {municipality_code}/{department_id}/"
                    f"{zone_or_ward}/{work_code}; officer routing task opened "
                    f"(reasons={dominant_reasons})."
                ),
                created_at=self._clock.now(),
            )

        excl_summary = [f"{e.contractor_id}:{','.join(e.reason_codes)}" for e in exclusions]
        c2_packet = self._build_c2_packet(
            case_id=case_id,
            tracking_ref=tracking_ref,
            epoch=epoch,
            department_id=department_id,
            asset_or_zone=zone_or_ward,
            municipality_code=municipality_code,
            owner_id=expected_owner_id
            or (eligible[0].owner_id if eligible else "UNASSIGNED_OFFICER"),
            due_at=due_at or self._clock.now(),
            eligible_records=eligible,
            exclusions=excl_summary,
            rejection_reasons=sorted({rc for e in exclusions for rc in e.reason_codes})
            if not eligible
            else [],
            outcome=outcome,  # type: ignore[arg-type]
            is_sensitive=is_sensitive,
            identity_hiding=identity_hiding,
            work_code=work_code,
        )

        return EligibilityLookupResult(
            case_id=case_id,
            tracking_ref=tracking_ref,
            epoch=epoch,
            environment_scope=self._env,
            directory_version=dir_version,
            snapshot_token=self._snapshot_hash(dir_version, eligible, exclusions),
            municipality_code=municipality_code,
            department_id=department_id,
            zone_or_ward=zone_or_ward,
            work_code=work_code,
            expected_owner_id=expected_owner_id,
            outcome=outcome,  # type: ignore[arg-type]
            eligible_cards=cards,
            eligible_records=eligible,
            exclusions=exclusions,
            manual_routing_task=manual_task,
            selection_required_among_ties=len(eligible) > 1,
            c2_packet=c2_packet,
            checked_as_of=as_of,
        )

    def revalidate_before_dispatch(
        self,
        *,
        approved_lookup: EligibilityLookupResult,
        selected_contractor_id: str,
        selected_contact_version: str,
        raise_on_block: bool = True,
    ) -> PreDispatchRevalidationResult:
        """Immediate pre-send scope, contact, expiry & authority check."""
        fresh = self.find_eligible_contractors(
            case_id=approved_lookup.case_id,
            tracking_ref=approved_lookup.tracking_ref,
            municipality_code=approved_lookup.municipality_code,
            department_id=approved_lookup.department_id,
            zone_or_ward=approved_lookup.zone_or_ward,
            work_code=approved_lookup.work_code,
            epoch=approved_lookup.epoch,
            expected_owner_id=approved_lookup.expected_owner_id,
        )
        match = next(
            (
                r
                for r in fresh.eligible_records
                if r.contractor_id == selected_contractor_id
                and r.contact_version == selected_contact_version
            ),
            None,
        )
        if match is not None and fresh.directory_version == approved_lookup.directory_version:
            return PreDispatchRevalidationResult(
                valid=True,
                contractor_id=selected_contractor_id,
                directory_version=fresh.directory_version,
                contact_version=selected_contact_version,
            )

        reasons: list[str] = []
        if fresh.directory_version != approved_lookup.directory_version:
            reasons.append("DIRECTORY_VERSION_CHANGED")
        for ex in fresh.exclusions:
            if ex.contractor_id == selected_contractor_id:
                reasons.extend(ex.reason_codes)
        if not reasons:
            reasons.append("RECIPIENT_NO_LONGER_ELIGIBLE_OR_VERSION_CHANGED")

        if raise_on_block:
            raise DispatchBlockedError(
                f"Dispatch blocked for '{selected_contractor_id}' ({selected_contact_version}): "
                f"{sorted(set(reasons))}."
            )
        return PreDispatchRevalidationResult(
            valid=False,
            blocked_reasons=sorted(set(reasons)),
            contractor_id=selected_contractor_id,
            directory_version=fresh.directory_version,
            contact_version=selected_contact_version,
            must_reroute_manual=True,
        )

    def rehearse_cutover(
        self,
        *,
        department_id: str,
        required_wards: list[str],
        rollback_target_version: str | None = None,
    ) -> CutoverRehearsalReport:
        """Execute Page 35 data cutover reconciliation & rollback drill."""
        with self._lock:
            ver, records = self._active_records_for_dept(department_id)
            covered_wards = {r.zone_or_ward for r in records if r.status == "ACTIVE"}
            uncovered = sorted(w for w in required_wards if w not in covered_wards)
            demo_hits = sum(1 for r in records if _is_synthetic_record(r))
            history_copy = list(self._version_history)

        rollback_used = None
        if rollback_target_version is not None:
            rollback_used = self.rollback_department_version(
                department_id,
                target_version=rollback_target_version,
                actor_id="cutover-drill",
                reason="Page 35 cutover rollback drill",
            )
            with self._lock:
                history_copy = list(self._version_history)

        return CutoverRehearsalReport(
            environment_scope=self._env,
            directory_version=ver,
            total_records=len(records),
            valid_records=len([r for r in records if r.status == "ACTIVE"]),
            rejected_count=0,
            demo_contamination_blocked=demo_hits,
            uncovered_wards=uncovered,
            audit_entries=history_copy,
            rollback_tested_version=rollback_used,
        )

    @staticmethod
    def _snapshot_hash(
        dir_version: str,
        eligible: list[C2ContractorRecord],
        exclusions: list[ExclusionReasonRecord],
    ) -> str:
        raw = json.dumps(
            {
                "directory_version": dir_version,
                "eligible": [r.model_dump(mode="json") for r in eligible],
                "exclusions": [e.model_dump(mode="json") for e in exclusions],
            },
            sort_keys=True,
        ).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:24]

    @staticmethod
    def _build_c2_packet(
        *,
        case_id: str,
        tracking_ref: str,
        epoch: int,
        department_id: str,
        asset_or_zone: str,
        municipality_code: str,
        owner_id: str,
        due_at: datetime,
        eligible_records: list[C2ContractorRecord],
        exclusions: list[str],
        rejection_reasons: list[str],
        outcome: str,
        is_sensitive: bool,
        identity_hiding: bool,
        work_code: str,
    ) -> C2CaseTaskPacket:
        task_owner = owner_id if len(owner_id) >= 2 else "UNASSIGNED_OFFICER"
        task = C2RequiredTaskSpec(
            task_id=f"elig-task-{case_id}-{work_code}",
            title=f"Execute {work_code} in {asset_or_zone}",
            work_code=work_code,
            owning_officer_id=task_owner,
            responsible_party_id=eligible_records[0].contractor_id if eligible_records else None,
            rubric_id=f"rubric:{department_id.lower()}:v1",
            due_at=due_at,
            mandatory=True,
        )
        return C2CaseTaskPacket(
            packet_id=f"c2-elig-{case_id}-e{epoch}",
            case_id=case_id,
            tracking_ref=tracking_ref,
            epoch=epoch,
            department_id=department_id,
            asset_or_zone=asset_or_zone,
            scope_jurisdiction=municipality_code,
            risk_level="MEDIUM",
            owner_id=task_owner,
            required_tasks=[task],
            due_at=due_at,
            proof_requirements=["post_repair_verified_proof"],
            exclusions=exclusions[:30],
            is_sensitive=is_sensitive,
            identity_hiding=identity_hiding,
            eligible_contractors=eligible_records,
            eligibility_outcome=outcome,  # type: ignore[arg-type]
            rejection_reasons=rejection_reasons,
        )
