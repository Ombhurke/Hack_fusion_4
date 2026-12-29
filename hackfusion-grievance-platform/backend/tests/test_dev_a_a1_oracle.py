"""Dev A / A1 tests: V1-V4 policy progression, guards, and 24,000-row offline oracle."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from app.features.versioned_policy import (
    DEFAULT_DEMO_DATE,
    evaluate_effective_policy,
    evaluate_policy_cases_csv,
    load_policy_snapshot,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_DIR = REPO_ROOT / "HackFusion_Policy_Updates"


def test_c001_nanded_progression_v1_through_v4() -> None:
    sub = date(2026, 12, 29)

    v1 = evaluate_effective_policy(
        load_policy_snapshot("V1", repo_root=REPO_ROOT),
        category_id="C001",
        taluka_name="Nanded",
        submitted_date=sub,
    )
    assert v1.decision_status == "RESOLVED"
    assert v1.responsible_department_id == "D001"
    assert v1.sla_days == 5
    assert v1.due_date == date(2027, 1, 3)

    v2 = evaluate_effective_policy(
        load_policy_snapshot("V2", repo_root=REPO_ROOT),
        category_id="C001",
        taluka_name="Nanded",
        submitted_date=sub,
    )
    assert v2.responsible_department_id == "D021"
    assert v2.sla_days == 4
    assert v2.required_fields == ("landmark",)
    assert v2.evidence_mode is None

    v3 = evaluate_effective_policy(
        load_policy_snapshot("V3", repo_root=REPO_ROOT),
        category_id="C001",
        taluka_name="Nanded",
        submitted_date=sub,
    )
    assert v3.responsible_department_id == "D021"
    assert v3.sla_days == 2
    assert v3.required_fields == ("landmark", "access_blocked")
    assert v3.evidence_mode == "before_after"

    v4 = evaluate_effective_policy(
        load_policy_snapshot("V4", repo_root=REPO_ROOT),
        category_id="C001",
        taluka_name="Nanded",
        submitted_date=sub,
    )
    assert v4.responsible_department_id == "D021"
    assert v4.sla_days == 3
    assert v4.required_fields == ("landmark", "access_blocked", "days_seen")
    assert v4.evidence_mode == "before_after"
    assert v4.escalation_supervisor_hours == 12
    assert v4.escalation_senior_hours == 6


def test_evaluator_never_guesses_and_preserves_protections() -> None:
    v4 = load_policy_snapshot("V4", repo_root=REPO_ROOT)

    bad_cat = evaluate_effective_policy(v4, category_id="C999", taluka_name="Nanded")
    assert bad_cat.decision_status == "INVALID_CATEGORY"
    assert bad_cat.responsible_department_id is None
    assert bad_cat.requires_human_review is True

    missing_taluka = evaluate_effective_policy(v4, category_id="C001", taluka_name="  ")
    assert missing_taluka.decision_status == "NEEDS_CLARIFICATION"
    assert missing_taluka.responsible_department_id is None

    outside = evaluate_effective_policy(v4, category_id="C001", taluka_name="Pune")
    assert outside.decision_status == "OUT_OF_SCOPE"
    assert outside.responsible_department_id is None

    # Local rule C001 + Mudkhed forces require_review=True and routes D001/2d
    lr_hit = evaluate_effective_policy(
        v4,
        category_id="C001",
        taluka_name="Mudkhed",
        submitted_date=date(2026, 12, 20),
        answers={"landmark": "Bus Stand", "access_blocked": "maybe", "days_seen": -1},
    )
    assert lr_hit.local_rule_applied is True
    assert lr_hit.responsible_department_id == "D001"
    assert lr_hit.sla_days == 2
    assert lr_hit.due_date == date(2026, 12, 22)
    assert lr_hit.auto_resolution_allowed is False
    assert lr_hit.requires_human_review is True
    assert len(lr_hit.missing_or_invalid_fields) == 2

    # Sensitive category never allows auto-resolution regardless of local rules
    sens = evaluate_effective_policy(v4, category_id="C005", taluka_name="Nanded")
    assert sens.sensitive is True
    assert sens.auto_resolution_allowed is False
    assert sens.requires_human_review is True


def test_offline_oracle_evaluates_all_24000_policy_cases_cleanly() -> None:
    total = 0
    for ver in ("V2", "V3", "V4"):
        snap = load_policy_snapshot(ver, repo_root=REPO_ROOT)
        run = evaluate_policy_cases_csv(
            snap,
            POLICY_DIR / ver / "policy_cases.csv",
            demo_date=DEFAULT_DEMO_DATE,
        )
        assert run.total_rows == 8000
        assert run.resolved_count == 8000
        assert run.parse_errors == []
        assert run.invalid_category_count == 0
        assert run.out_of_scope_count == 0
        assert run.local_rule_hit_count > 0
        total += run.total_rows

    assert total == 24000
