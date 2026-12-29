"""Tests for HackFusion Policy Updates (V2-V4) validation, invalid_V3 rejection, and answers."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.services.policy_update_service import (
    FieldDefinition,
    validate_policy_answers,
    validate_policy_snapshot_dir,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_POLICY_DIR = _REPO_ROOT / "HackFusion_Policy_Updates"


def test_v2_v3_v4_snapshots_validate_cleanly() -> None:
    expected = {
        "V2": (28, 40, 4, 160),
        "V3": (28, 50, 6, 200),
        "V4": (28, 60, 8, 240),
    }
    for ver, (depts, cats, flds, rules) in expected.items():
        snap = validate_policy_snapshot_dir(_POLICY_DIR / ver, version_tag=ver, dry_run=True)
        assert snap.report.valid is True, f"{ver} failed validation: {snap.report.errors}"
        assert snap.report.department_count == depts
        assert snap.report.category_count == cats
        assert snap.report.field_count == flds
        assert snap.report.local_rule_count == rules
        # Ensure specialist departments D021-D028 exist
        dept_ids = {d["department_id"] for d in snap.departments}
        for code in ("D021", "D022", "D023", "D024", "D025", "D026", "D027", "D028"):
            assert code in dept_ids


@pytest.mark.parametrize(
    ("bad_filename", "expected_fragment"),
    [
        ("duplicate_id.csv", "duplicate category_id"),
        ("unknown_department.csv", "unknown responsible_department_id"),
        ("unknown_field.csv", "unknown field"),
        ("unsafe_closure.csv", "unsafe closure policy"),
    ],
)
def test_invalid_v3_snapshots_are_rejected(
    tmp_path: Path,
    bad_filename: str,
    expected_fragment: str,
) -> None:
    copy_dir = tmp_path / "V3_copy"
    copy_dir.mkdir(parents=True)
    for fname in ("department_directory.csv", "fields.csv", "local_rules.csv"):
        shutil.copy2(_POLICY_DIR / "V3" / fname, copy_dir / fname)
    shutil.copy2(
        _POLICY_DIR / "invalid_V3" / bad_filename,
        copy_dir / "grievance_category_master.csv",
    )

    snap = validate_policy_snapshot_dir(copy_dir, version_tag="V3-invalid-test", dry_run=True)
    assert snap.report.valid is False
    assert any(expected_fragment in err for err in snap.report.errors), snap.report.errors


def test_validate_policy_answers_enforces_types_ranges_and_choices() -> None:
    fdefs = {
        "landmark": FieldDefinition("landmark", "Nearest landmark", "text", ""),
        "affected_sites": FieldDefinition("affected_sites", "Sites affected", "integer", "1..100"),
        "recurring": FieldDefinition("recurring", "Recurring?", "boolean", ""),
        "impact": FieldDefinition("impact", "Impact", "enum", "single|street|area|district"),
    }
    ok_errors = validate_policy_answers(
        ("landmark", "affected_sites", "recurring", "impact"),
        fdefs,
        {
            "landmark": "Civil Hospital Gate",
            "affected_sites": 5,
            "recurring": True,
            "impact": "district",
        },
    )
    assert ok_errors == []

    bad_errors = validate_policy_answers(
        ("landmark", "affected_sites", "recurring", "impact"),
        fdefs,
        {
            "landmark": "   ",
            "affected_sites": 250,
            "recurring": "True",
            "impact": "nationwide",
        },
    )
    assert len(bad_errors) == 4
