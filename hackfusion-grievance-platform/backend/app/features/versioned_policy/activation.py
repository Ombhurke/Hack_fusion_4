"""Stage -> validate -> diff -> simulate -> version-fenced activation contract (Dev A / A2).

Never mutates the database during staging or simulation. Enforces optimistic
version fencing against `expected_active_snapshot_id` before delegating atomic
writes to `app.services.policy_update_service.apply_policy_snapshot`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import psycopg

from app.features.versioned_policy.contracts import (
    PolicyActivatedEvent,
    PolicyImpactSimulationResult,
    compute_snapshot_id,
)
from app.features.versioned_policy.evaluator import (
    DEFAULT_DEMO_DATE,
    LoadedPolicySnapshot,
    load_policy_snapshot,
)
from app.features.versioned_policy.registry import load_active_db_policy_pointer
from app.features.versioned_policy.simulator import simulate_policy_change
from app.services.policy_update_service import (
    ValidatedPolicySnapshot,
    apply_policy_snapshot,
    validate_policy_snapshot_dir,
)


class PolicyVersionConflictError(RuntimeError):
    """Raised when the active snapshot changed between staging and activation."""


@dataclass(frozen=True)
class StagedPolicyProposal:
    """Immutable validated proposal ready for human admin approval and activation."""

    proposal_id: str
    expected_active_snapshot_id: str
    expected_active_version: str
    target_snapshot_id: str
    target_version: str
    target_dir: Path
    validated_snapshot: ValidatedPolicySnapshot
    simulation: PolicyImpactSimulationResult
    created_at: datetime


def stage_policy_proposal(
    current_snapshot: LoadedPolicySnapshot,
    target_snapshot_dir: Path,
    *,
    version_tag: str | None = None,
    sample_cases: Iterable[Mapping[str, Any]] = (),
    demo_date: date = DEFAULT_DEMO_DATE,
    max_samples: int = 25,
) -> StagedPolicyProposal:
    """Validate, diff, and dry-run simulate a candidate snapshot with zero side effects."""
    validated = validate_policy_snapshot_dir(
        target_snapshot_dir,
        version_tag=version_tag,
        dry_run=True,
    )
    if not validated.report.valid:
        raise ValueError(
            f"Candidate policy snapshot '{version_tag or target_snapshot_dir.name}' "
            f"rejected atomically: {'; '.join(validated.report.errors)}"
        )

    tag = validated.report.version_tag
    parent = target_snapshot_dir.resolve().parent
    loaded_target = load_policy_snapshot(
        tag,
        policy_updates_dir=parent,
    ) if target_snapshot_dir.resolve().name == tag else _loaded_from_validated(validated)

    simulation = simulate_policy_change(
        current_snapshot,
        loaded_target,
        sample_cases,
        demo_date=demo_date,
        max_samples=max_samples,
    )
    return StagedPolicyProposal(
        proposal_id=f"prop_{uuid.uuid4().hex[:12]}",
        expected_active_snapshot_id=current_snapshot.snapshot_id,
        expected_active_version=current_snapshot.version_tag,
        target_snapshot_id=compute_snapshot_id(tag, validated.report.manifest_sha256),
        target_version=tag,
        target_dir=target_snapshot_dir.resolve(),
        validated_snapshot=validated,
        simulation=simulation,
        created_at=datetime.now(UTC),
    )


def _loaded_from_validated(validated: ValidatedPolicySnapshot) -> LoadedPolicySnapshot:
    depts: dict[str, dict[str, Any]] = {}
    all_talukas: set[str] = set()
    for d in validated.departments:
        did = str(d["department_id"]).upper()
        tset = frozenset(t.lower() for t in d["talukas"])
        all_talukas.update(tset)
        depts[did] = {**d, "talukas_lower": tset}
    return LoadedPolicySnapshot(
        snapshot_id=compute_snapshot_id(
            validated.report.version_tag,
            validated.report.manifest_sha256,
        ),
        version_tag=validated.report.version_tag,
        manifest_sha256=validated.report.manifest_sha256,
        departments=depts,
        allowed_talukas_lower=frozenset(all_talukas),
        categories={c.category_id: c for c in validated.categories},
        fields={f.field_id: f for f in validated.fields},
        local_rules={(r.category_id, r.taluka.lower()): r for r in validated.local_rules},
    )


def build_activation_event(
    proposal: StagedPolicyProposal,
    *,
    actual_active_snapshot_id: str | None,
    approved_by_actor_id: str,
    re_evaluation_summary: dict[str, Any] | None = None,
    occurred_at: datetime | None = None,
) -> PolicyActivatedEvent:
    """Enforce admin approval + optimistic version fence and build `PolicyActivatedEvent`."""
    approver = (approved_by_actor_id or "").strip()
    if not approver:
        raise ValueError("approved_by_actor_id is required before policy activation.")

    if actual_active_snapshot_id != proposal.expected_active_snapshot_id:
        raise PolicyVersionConflictError(
            f"Version fence mismatch: proposal expected active snapshot "
            f"'{proposal.expected_active_snapshot_id}', but database is at "
            f"'{actual_active_snapshot_id}'."
        )

    now_ts = occurred_at or datetime.now(UTC)
    return PolicyActivatedEvent(
        event_id=f"evt_{uuid.uuid4().hex[:16]}",
        aggregate_id=f"policy:{proposal.target_version}",
        snapshot_id=proposal.target_snapshot_id,
        policy_version=proposal.target_version,
        previous_policy_version=proposal.expected_active_version,
        occurred_at=now_ts,
        recorded_at=datetime.now(UTC),
        correlation_key=f"{proposal.proposal_id}:{proposal.target_snapshot_id}",
        source_scope="dev_a.versioned_policy",
        sanitized_outcome={
            "proposal_id": proposal.proposal_id,
            "approved_by_actor_id": approver,
            "routes_changed": proposal.simulation.routes_changed,
            "deadlines_changed": proposal.simulation.deadlines_changed,
            "review_requirements_changed": proposal.simulation.review_requirements_changed,
            "required_fields_changed": proposal.simulation.required_fields_changed,
            "re_evaluation_summary": dict(re_evaluation_summary or {}),
        },
        permitted_next_action="reevaluate_open_cases",
    )


def activate_staged_policy_in_tx(
    conn: psycopg.Connection[Any],
    proposal: StagedPolicyProposal,
    *,
    approved_by_actor_id: str,
) -> tuple[dict[str, Any], PolicyActivatedEvent]:
    """Atomically activate an approved proposal inside an open DB transaction with version fence."""
    active_ptr = load_active_db_policy_pointer(conn)
    actual_id = active_ptr.snapshot_id if active_ptr is not None else None

    # Idempotent repeat activation: if exact target snapshot is already active, do not duplicate.
    if actual_id == proposal.target_snapshot_id:
        event = PolicyActivatedEvent(
            event_id=f"evt_{uuid.uuid4().hex[:16]}",
            aggregate_id=f"policy:{proposal.target_version}",
            snapshot_id=proposal.target_snapshot_id,
            policy_version=proposal.target_version,
            previous_policy_version=proposal.target_version,
            occurred_at=datetime.now(UTC),
            recorded_at=datetime.now(UTC),
            correlation_key=f"{proposal.proposal_id}:idempotent",
            source_scope="dev_a.versioned_policy",
            sanitized_outcome={
                "idempotent_noop": True,
                "approved_by_actor_id": approved_by_actor_id,
            },
            permitted_next_action="none",
        )
        return {"idempotent_noop": True, "snapshot_id": proposal.target_snapshot_id}, event

    # Verify version fence before applying any write.
    event = build_activation_event(
        proposal,
        actual_active_snapshot_id=actual_id,
        approved_by_actor_id=approved_by_actor_id,
    )
    apply_result = apply_policy_snapshot(conn, proposal.validated_snapshot)
    final_event = event.model_copy(
        update={
            "sanitized_outcome": {
                **event.sanitized_outcome,
                "re_evaluation_summary": apply_result.get("re_evaluation_summary", {}),
            }
        }
    )
    return apply_result, final_event
