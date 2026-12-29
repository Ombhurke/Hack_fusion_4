"""Dev A / A2 tests: diff engine, read-only impact simulator, and version-fenced activation."""

from __future__ import annotations

import shutil
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from app.features.versioned_policy import (
    DEFAULT_DEMO_DATE,
    PolicyVersionConflictError,
    activate_staged_policy_in_tx,
    build_activation_event,
    diff_policy_snapshots,
    load_fixture_cases_from_csv,
    load_policy_snapshot,
    simulate_policy_change,
    stage_policy_proposal,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_DIR = REPO_ROOT / "HackFusion_Policy_Updates"


def test_diff_policy_snapshots_detects_v1_v2_v3_v4_evolution() -> None:
    v1 = load_policy_snapshot("V1", repo_root=REPO_ROOT)
    v2 = load_policy_snapshot("V2", repo_root=REPO_ROOT)
    v3 = load_policy_snapshot("V3", repo_root=REPO_ROOT)
    v4 = load_policy_snapshot("V4", repo_root=REPO_ROOT)

    d12 = diff_policy_snapshots(v1, v2)
    added_12 = {e.category_id for e in d12 if e.taluka_name is None and e.change_type == "ADDED"}
    assert len(added_12) == 10  # C031..C040
    assert "C031" in added_12
    assert any(
        e.category_id == "C001" and e.taluka_name is None and e.change_type == "MODIFIED"
        for e in d12
    )
    assert sum(1 for e in d12 if e.taluka_name is not None and e.change_type == "ADDED") == 160

    d23 = diff_policy_snapshots(v2, v3)
    added_23 = {e.category_id for e in d23 if e.taluka_name is None and e.change_type == "ADDED"}
    assert len(added_23) == 10  # C041..C050
    c001_23 = next(e for e in d23 if e.category_id == "C001" and e.taluka_name is None)
    assert "evidence_mode" in c001_23.changed_fields
    assert c001_23.after["sla_days"] == 2

    d34 = diff_policy_snapshots(v3, v4)
    added_34 = {e.category_id for e in d34 if e.taluka_name is None and e.change_type == "ADDED"}
    assert len(added_34) == 10  # C051..C060
    c001_34 = next(e for e in d34 if e.category_id == "C001" and e.taluka_name is None)
    assert "escalation_supervisor_hours" in c001_34.changed_fields
    assert c001_34.after["sla_days"] == 3


def test_simulate_policy_change_is_read_only_and_exact_on_open_fixtures() -> None:
    v1 = load_policy_snapshot("V1", repo_root=REPO_ROOT)
    v2 = load_policy_snapshot("V2", repo_root=REPO_ROOT)
    v3 = load_policy_snapshot("V3", repo_root=REPO_ROOT)
    v4 = load_policy_snapshot("V4", repo_root=REPO_ROOT)

    sim_single = simulate_policy_change(
        v1,
        v2,
        [
            {
                "case_ref": "OPEN-1",
                "category_id": "C001",
                "taluka_name": "Nanded",
                "submitted_date": date(2026, 12, 24),
                "answers": {},
            }
        ],
        demo_date=DEFAULT_DEMO_DATE,
    )
    assert sim_single.dry_run is True
    assert sim_single.cases_evaluated == 1
    assert sim_single.routes_changed == 1
    assert sim_single.deadlines_changed == 1
    assert sim_single.required_fields_changed == 1
    assert sim_single.sample_impacts[0]["before_department"] == "D001"
    assert sim_single.sample_impacts[0]["after_department"] == "D021"
    assert sim_single.sample_impacts[0]["missing_or_invalid_fields_after"] == [
        "Missing required field 'landmark'."
    ]

    open_v4 = load_fixture_cases_from_csv(POLICY_DIR / "V4" / "policy_cases.csv", states=("OPEN",))
    assert len(open_v4) == 1340
    sim_34 = simulate_policy_change(v3, v4, open_v4, demo_date=DEFAULT_DEMO_DATE)
    assert sim_34.cases_evaluated == 1340
    assert sim_34.dry_run is True
    assert len(sim_34.warnings) >= 1

    # Regression: datetime submitted_date must normalize cleanly to date without ValidationError
    sim_dt = simulate_policy_change(
        v3,
        v4,
        [
            {
                "case_ref": "DT-1",
                "category_id": "C001",
                "taluka_name": "Nanded",
                "submitted_date": datetime(2026, 12, 20, 14, 30, tzinfo=UTC),
                "answers": {"landmark": "Gate"},
            }
        ],
        demo_date=DEFAULT_DEMO_DATE,
    )
    assert sim_dt.sample_impacts[0]["submitted_date"] == "2026-12-20"
    assert sim_dt.sample_impacts[0]["after_due_date"] == "2026-12-23"


@pytest.mark.parametrize(
    "bad_filename",
    ["duplicate_id.csv", "unknown_department.csv", "unknown_field.csv", "unsafe_closure.csv"],
)
def test_stage_policy_proposal_rejects_invalid_v3_atomically(
    tmp_path: Path,
    bad_filename: str,
) -> None:
    v2 = load_policy_snapshot("V2", repo_root=REPO_ROOT)
    copy_dir = tmp_path / "V3_bad"
    copy_dir.mkdir(parents=True)
    for fname in ("department_directory.csv", "fields.csv", "local_rules.csv"):
        shutil.copy2(POLICY_DIR / "V3" / fname, copy_dir / fname)
    shutil.copy2(
        POLICY_DIR / "invalid_V3" / bad_filename,
        copy_dir / "grievance_category_master.csv",
    )

    with pytest.raises(ValueError, match="rejected atomically"):
        stage_policy_proposal(v2, copy_dir, version_tag="V3")


def test_version_fence_and_idempotent_activation_contract() -> None:
    v3 = load_policy_snapshot("V3", repo_root=REPO_ROOT)
    proposal = stage_policy_proposal(v3, POLICY_DIR / "V4", version_tag="V4")

    # Missing approver rejected
    with pytest.raises(ValueError, match="approved_by_actor_id"):
        build_activation_event(
            proposal,
            actual_active_snapshot_id=v3.snapshot_id,
            approved_by_actor_id="  ",
        )

    # Stale/mismatched active snapshot rejected by optimistic version fence
    with pytest.raises(PolicyVersionConflictError):
        build_activation_event(
            proposal,
            actual_active_snapshot_id="pol_V2_000000000000",
            approved_by_actor_id="admin-uuid-1",
        )

    # Happy path emits valid PolicyActivatedEvent envelope
    evt = build_activation_event(
        proposal,
        actual_active_snapshot_id=v3.snapshot_id,
        approved_by_actor_id="admin-uuid-1",
    )
    assert evt.event_type == "PolicyActivated"
    assert evt.policy_version == "V4"
    assert evt.previous_policy_version == "V3"
    assert evt.snapshot_id == proposal.target_snapshot_id

    # Repeat activation when target already active is an idempotent noop (zero apply calls)
    class _Res:
        def fetchone(self):
            return (
                "V4",
                proposal.validated_snapshot.report.manifest_sha256,
                str(POLICY_DIR / "V4"),
                28,
                60,
                8,
                240,
                True,
                datetime.now(UTC),
            )

    class _Conn:
        def execute(self, _sql: str):
            return _Res()

    with patch(
        "app.features.versioned_policy.activation.apply_policy_snapshot"
    ) as mock_apply:
        res, noop_evt = activate_staged_policy_in_tx(
            _Conn(),  # type: ignore[arg-type]
            proposal,
            approved_by_actor_id="admin-uuid-1",
        )
        assert res["idempotent_noop"] is True
        assert noop_evt.permitted_next_action == "none"
        mock_apply.assert_not_called()
