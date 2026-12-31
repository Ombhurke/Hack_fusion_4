"""Tests for Dev A / A0 versioned_policy contracts, snapshot IDs, delegation, and invariants."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.features.versioned_policy import (
    POLICY_SCHEMA_VERSION,
    EffectivePolicyDecision,
    IncidentSnapshot,
    PolicyActivatedEvent,
    compute_snapshot_id,
    list_available_snapshot_descriptors,
    load_active_db_policy_pointer,
    load_immutable_snapshot_descriptor,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_compute_snapshot_id_is_deterministic_and_validated() -> None:
    sid1 = compute_snapshot_id("v4", "150690339d77d1c823913cd2589b427d")
    sid2 = compute_snapshot_id("V4", "150690339D77d1c823913cd2589b427d")
    assert sid1 == sid2 == "pol_V4_150690339d77"

    with pytest.raises(ValueError):
        compute_snapshot_id("", "150690339d77d1c8")
    with pytest.raises(ValueError):
        compute_snapshot_id("V4", "abc")


def test_snapshot_registry_delegates_to_v1_through_v4_loaders() -> None:
    descs = list_available_snapshot_descriptors(repo_root=REPO_ROOT)
    by_ver = {d.version_tag: d for d in descs}

    assert set(by_ver.keys()) == {"V1", "V2", "V3", "V4"}

    assert by_ver["V1"].department_count == 20
    assert by_ver["V1"].category_count == 30
    assert by_ver["V1"].historical_count == 800
    assert by_ver["V1"].provenance.source_kind == "baseline_v1_csv"

    assert by_ver["V2"].department_count == 28
    assert by_ver["V2"].category_count == 40
    assert by_ver["V2"].field_count == 4
    assert by_ver["V2"].local_rule_count == 160

    assert by_ver["V3"].department_count == 28
    assert by_ver["V3"].category_count == 50
    assert by_ver["V3"].field_count == 6
    assert by_ver["V3"].local_rule_count == 200

    assert by_ver["V4"].department_count == 28
    assert by_ver["V4"].category_count == 60
    assert by_ver["V4"].field_count == 8
    assert by_ver["V4"].local_rule_count == 240

    # Calling individually produces identical immutable snapshot IDs
    again = load_immutable_snapshot_descriptor("V4", repo_root=REPO_ROOT)
    assert again.snapshot_id == by_ver["V4"].snapshot_id
    assert again.manifest_sha256 == by_ver["V4"].manifest_sha256


def test_effective_policy_decision_enforces_protection_invariants() -> None:
    with pytest.raises(ValidationError):
        EffectivePolicyDecision(
            snapshot_id="pol_V4_150690339d77",
            policy_version="V4",
            decision_status="RESOLVED",
            category_id="C005",
            sensitive=True,
            auto_resolution_allowed=True,
            requires_human_review=True,
        )

    with pytest.raises(ValidationError):
        EffectivePolicyDecision(
            snapshot_id="pol_V4_150690339d77",
            policy_version="V4",
            decision_status="RESOLVED",
            category_id="C001",
            local_rule_applied=True,
            local_rule_require_review=True,
            auto_resolution_allowed=True,
            requires_human_review=False,
        )

    valid = EffectivePolicyDecision(
        snapshot_id="pol_V4_150690339d77",
        policy_version="V4",
        decision_status="RESOLVED",
        category_id="C005",
        sensitive=True,
        identity_hiding=True,
        auto_resolution_allowed=False,
        requires_human_review=True,
    )
    assert valid.requires_human_review is True


def test_event_and_incident_contracts_are_frozen_and_versioned() -> None:
    now = datetime.now(UTC)
    evt = PolicyActivatedEvent(
        event_id="evt_1",
        aggregate_id="policy:V4",
        snapshot_id="pol_V4_150690339d77",
        policy_version="V4",
        previous_policy_version="V3",
        occurred_at=now,
        recorded_at=now,
        correlation_key="corr_v4_activate",
    )
    assert evt.event_type == "PolicyActivated"
    assert evt.schema_version == POLICY_SCHEMA_VERSION

    inc = IncidentSnapshot(
        incident_id="inc_1",
        decision="CONFIRMED_SHARED",
        category_id="C001",
        department_id="D021",
        taluka_name="Nanded",
        member_case_refs=("LS-2026-A1", "LS-2026-A2"),
        member_count=2,
        policy_version="V4",
        updated_at=now,
    )
    assert inc.member_count == 2


def test_load_active_db_policy_pointer_reads_single_active_row() -> None:
    now = datetime.now(UTC)

    class _Res:
        def __init__(self, row):
            self._row = row

        def fetchone(self):
            return self._row

    class _Conn:
        def __init__(self, row):
            self._row = row

        def execute(self, _sql: str):
            return _Res(self._row)

    assert load_active_db_policy_pointer(_Conn(None)) is None

    row = ("V4", "150690339d77d1c823913cd2589b427d", "/path/V4", 28, 60, 8, 240, True, now)
    ptr = load_active_db_policy_pointer(_Conn(row))
    assert ptr is not None
    assert ptr.version_tag == "V4"
    assert ptr.snapshot_id == "pol_V4_150690339d77"
    assert ptr.is_active is True
    assert ptr.category_count == 60
