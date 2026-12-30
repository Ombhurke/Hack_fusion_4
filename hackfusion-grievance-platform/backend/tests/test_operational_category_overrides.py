"""Verify operational category routing overrides never weaken confidential Bucket C gates."""

from __future__ import annotations

from app.services.policy_update_service import (
    OPERATIONAL_CATEGORY_POLICY_OVERRIDES,
    CategoryPolicyEntry,
    apply_operational_category_override,
)


def _entry(
    category_id: str,
    *,
    sensitive: bool = True,
    identity_hiding: bool = True,
    default_priority: str = "MEDIUM",
    sla_days: int = 4,
) -> CategoryPolicyEntry:
    return CategoryPolicyEntry(
        category_id=category_id,
        category="Test",
        subcategory="Sub",
        responsible_department_id="D002",
        responsible_department="Test Department",
        default_assignee="Duty Officer",
        sla_days=sla_days,
        sensitive=sensitive,
        identity_hiding=identity_hiding,
        default_priority=default_priority,
        auto_resolution_allowed=False,
        policy_note="Human review required",
        required_fields=(),
        evidence_mode="officer_note",
        escalation_supervisor_hours=12,
        escalation_senior_hours=6,
    )


def test_bucket_a_urgent_hazards_route_to_officers_with_short_sla() -> None:
    expected = {
        "C005": ("HIGH", 2),
        "C010": ("CRITICAL", 1),
        "C012": ("HIGH", 2),
        "C043": ("HIGH", 1),
        "C036": ("HIGH", 2),
        "C046": ("HIGH", 2),
        "C020": ("HIGH", 3),
        "C040": ("HIGH", 2),
    }
    for cid, (prio, sla) in expected.items():
        updated = apply_operational_category_override(_entry(cid))
        assert updated.sensitive is False
        assert updated.identity_hiding is False
        assert updated.auto_resolution_allowed is False
        assert updated.default_priority == prio
        assert updated.sla_days == sla


def test_bucket_b_personal_records_hide_identity_but_stay_officer_visible() -> None:
    for cid in ("C025", "C049"):
        updated = apply_operational_category_override(_entry(cid))
        assert updated.sensitive is False
        assert updated.identity_hiding is True
        assert updated.auto_resolution_allowed is False


def test_bucket_c_confidential_categories_remain_strictly_admin_gated() -> None:
    for cid in ("C017", "C018", "C026", "C030", "C037", "C060"):
        assert cid not in OPERATIONAL_CATEGORY_POLICY_OVERRIDES
        unchanged = apply_operational_category_override(_entry(cid, default_priority="CRITICAL", sla_days=1))
        assert unchanged.sensitive is True
        assert unchanged.identity_hiding is True
        assert unchanged.auto_resolution_allowed is False
