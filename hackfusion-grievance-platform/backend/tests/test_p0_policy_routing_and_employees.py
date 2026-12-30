"""P0 regressions: canonical V4 effective-policy routing (C001 Degloor/Kandhar/Mudkhed -> D001/2d),
Sahayak catalog context + cache invalidation, strict fail-closed on V4 read failure,
sensitive/identity-hiding protection, and 28-department employee provisioning preview.
"""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.features.ai_support import catalog_grounding as cg
from app.features.department_ai.classification_schemas import (
    CatalogueCategoryEntry,
    CatalogueDepartmentEntry,
    CatalogueJurisdictionEntry,
    CatalogueLocalRuleEntry,
    ClassificationCatalogue,
    ClassifierModelOutput,
    GrievanceClassificationInput,
)
from app.features.department_ai.classification_service import (
    build_classifier_messages,
    try_deterministic_intake_classification,
    validate_classifier_output,
)
from app.features.versioned_policy.evaluator import (
    evaluate_effective_policy,
    load_policy_snapshot,
)
from app.services import canonical_catalog_service as ccs
from scripts.preview_department_employee_provisioning import build_provisioning_preview

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_DIR = REPO_ROOT / "HackFusion_Policy_Updates"


def test_p0_c001_degloor_kandhar_mudkhed_identical_across_dev_a_classifier_sahayak_and_intake() -> None:
    v4 = load_policy_snapshot("V4", repo_root=REPO_ROOT, policy_updates_dir=POLICY_DIR)
    target_talukas = ("Degloor", "Kandhar", "Mudkhed")

    # Confirm actual V4 snapshot ground truth first.
    dev_a_results = {
        t: evaluate_effective_policy(v4, category_id="C001", taluka_name=t, submitted_date=date(2026, 12, 1))
        for t in target_talukas
    }
    for t, dec in dev_a_results.items():
        assert dec.decision_status == "RESOLVED"
        assert dec.responsible_department_id == "D001", f"expected D001 for C001@{t}, got {dec.responsible_department_id}"
        assert dec.sla_days == 2, f"expected 2d SLA for C001@{t}, got {dec.sla_days}"
        assert dec.local_rule_applied is True

    # Build ClassificationCatalogue & Sahayak CatalogSnapshot from real V4 snapshot entries.
    dept_uuids = {code: uuid.uuid4() for code in v4.departments}
    jur_uuids = {t: uuid.uuid4() for t in target_talukas}
    base_cat = v4.categories["C001"]
    base_dept_code = base_cat.responsible_department_id
    assert base_dept_code != "D001"  # base is D021, NOT D001!

    catalogue = ClassificationCatalogue(
        catalogue_version="v4-test",
        policy_version="V4",
        departments=[
            CatalogueDepartmentEntry(
                department_id=dept_uuids[code],
                source_department_id=code,
                department_name=str(info["department_name"]),
                jurisdiction_ids=list(jur_uuids.values()),
            )
            for code, info in v4.departments.items()
        ],
        categories=[
            CatalogueCategoryEntry(
                category_id="C001",
                category_name=base_cat.category,
                subcategory=base_cat.subcategory,
                responsible_department_id=dept_uuids[base_dept_code],
                source_department_id=base_dept_code,
                department_name=base_cat.responsible_department,
                sla_days=base_cat.sla_days,
                sensitive=base_cat.sensitive,
                identity_hiding=base_cat.identity_hiding,
                default_priority=base_cat.default_priority,  # type: ignore[arg-type]
                auto_resolution_allowed=True,
                required_fields=list(base_cat.required_fields),
                evidence_mode=base_cat.evidence_mode,
                policy_version="V4",
            )
        ],
        jurisdictions=[
            CatalogueJurisdictionEntry(
                id=jur_uuids[t],
                jurisdiction_code=f"TALUKA-{t.upper()}",
                name=t,
                jurisdiction_level="TALUKA",
            )
            for t in target_talukas
        ],
        local_rules=[
            CatalogueLocalRuleEntry(
                category_id="C001",
                taluka_name=t,
                jurisdiction_id=jur_uuids[t],
                department_id=dept_uuids["D001"],
                source_department_id="D001",
                department_name=str(v4.departments["D001"]["department_name"]),
                sla_days=2,
                require_review=bool(v4.local_rules[("C001", t.lower())].require_review),
                policy_version="V4",
            )
            for t in target_talukas
        ],
    )

    sahayak_snap = cg.CatalogSnapshot(
        policy_version="V4",
        categories=(
            cg.CatalogCategoryEntry(
                category_id="C001",
                category_name=base_cat.category,
                subcategory=base_cat.subcategory,
                department_code=base_dept_code,
                department_name=base_cat.responsible_department,
                sla_days=base_cat.sla_days,
                default_priority=base_cat.default_priority,
                required_fields=base_cat.required_fields,
                evidence_mode=base_cat.evidence_mode,
                sensitive=base_cat.sensitive,
                identity_hiding=base_cat.identity_hiding,
                auto_resolution_allowed=True,
                policy_version="V4",
            ),
        ),
        jurisdictions=tuple(
            cg.CatalogJurisdictionEntry(
                id=str(jur_uuids[t]),
                jurisdiction_code=f"TALUKA-{t.upper()}",
                name=t,
                jurisdiction_level="TALUKA",
            )
            for t in target_talukas
        ),
        local_rules=tuple(
            cg.CatalogLocalRuleEntry(
                category_id="C001",
                taluka_name=t,
                jurisdiction_id=str(jur_uuids[t]),
                department_code="D001",
                department_name=str(v4.departments["D001"]["department_name"]),
                sla_days=2,
                require_review=bool(v4.local_rules[("C001", t.lower())].require_review),
                policy_version="V4",
            )
            for t in target_talukas
        ),
    )

    prompt_ctx = cg.format_catalog_prompt_context(sahayak_snap)
    assert "active policy=V4" in prompt_ctx
    assert "LOCAL TALUKA OVERRIDES" in prompt_ctx

    for t in target_talukas:
        # 1. ClassificationCatalogue.resolve_department_id (was returning D021 — now D001!)
        assert catalogue.resolve_department_id("C001", jur_uuids[t]) == dept_uuids["D001"]
        eff_cls = catalogue.resolve_effective_policy("C001", jur_uuids[t])
        assert eff_cls is not None
        assert eff_cls["source_department_id"] == "D001"
        assert eff_cls["sla_days"] == 2
        assert eff_cls["local_rule_applied"] is True

        # 2. Deterministic intake fast-path & subsequent review path
        g_in = GrievanceClassificationInput(
            grievance_id=uuid.uuid4(),
            tracking_ref=f"LS-2026-{t.upper()}",
            title="Deep pothole on main road",
            description="Severe road pothole causing traffic hazard near bus stand.",
            submitted_category_id="C001",
            submitted_jurisdiction_id=jur_uuids[t],
            broad_taluka=t,
        )
        intake_out = try_deterministic_intake_classification(g_in, catalogue)
        if v4.local_rules[("C001", t.lower())].require_review:
            # C001@Mudkhed has require_review=True -> fast-path MUST abstain!
            assert intake_out is None, f"Fast-path must abstain for review-required C001@{t}"
            # Subsequent classifier prompt MUST expose the local override to the LLM.
            msgs = build_classifier_messages(g_in, catalogue)
            assert '"department_code": "D001"' in msgs[1].content
            assert '"require_review": true' in msgs[1].content
            # If the model tries base D021, validator MUST reject the mapping.
            bad_val = validate_classifier_output(
                model_output=ClassifierModelOutput(
                    recommended_category_id="C001",
                    recommended_subcategory=base_cat.subcategory,
                    recommended_department_code=base_dept_code,
                    recommended_jurisdiction_code=f"TALUKA-{t.upper()}",
                    recommended_priority="HIGH",
                    rationale="Test base fallback rejection",
                    confidence=0.95,
                ),
                grievance=g_in,
                catalogue=catalogue,
            )
            assert bad_val.classification_status == "NEEDS_REVIEW"
            assert bad_val.eligible_for_dispatch is False
            assert "INVALID_DEPARTMENT_MAPPING" in bad_val.review_reasons
            # When the model proposes local override D001, it routes to D001 under human review.
            good_val = validate_classifier_output(
                model_output=ClassifierModelOutput(
                    recommended_category_id="C001",
                    recommended_subcategory=base_cat.subcategory,
                    recommended_department_code="D001",
                    recommended_jurisdiction_code=f"TALUKA-{t.upper()}",
                    recommended_priority="HIGH",
                    rationale="Routed per V4 local override with mandatory human review.",
                    confidence=0.95,
                ),
                grievance=g_in,
                catalogue=catalogue,
            )
            assert good_val.recommended_department_code == "D001"
            assert good_val.classification_status == "NEEDS_REVIEW"
            assert good_val.requires_human_review is True
            assert good_val.eligible_for_dispatch is False
            assert "LOCAL_POLICY_REVIEW_REQUIRED" in good_val.review_reasons
        else:
            assert intake_out is not None
            assert intake_out.recommended_department_code == "D001"

        # 3. Sahayak effective-policy lookup & prompt context
        eff_sah = cg.resolve_effective_catalog_policy(sahayak_snap, "C001", taluka_name=t)
        assert eff_sah is not None
        assert eff_sah["department_code"] == "D001"
        assert eff_sah["sla_days"] == 2
        assert eff_sah["local_rule_applied"] is True
        assert f"C001 @ {t} -> D001:" in prompt_ctx

    # Base-rule case (no local rule for unknown taluka) still resolves to base D021.
    assert catalogue.resolve_department_id("C001", None) == dept_uuids[base_dept_code]


def test_p0_strict_mode_never_silently_falls_back_to_v1_on_extension_error() -> None:
    conn = MagicMock()
    conn.execute.side_effect = [
        MagicMock(
            fetchone=MagicMock(
                return_value=(
                    "C001", "Roads", "Pothole", uuid.uuid4(), "D021", "Roads Base",
                    False, 7, False, False, "MEDIUM", True, "", False,
                )
            )
        ),
        MagicMock(),  # SAVEPOINT
        RuntimeError("policy_local_rules missing"),
        MagicMock(),  # ROLLBACK TO SAVEPOINT
    ]
    with pytest.raises(HTTPException) as exc:
        ccs.load_authoritative_category_policy(
            conn,
            category_id="C001",
            taluka_name="Degloor",
            strict_hackfusion_profile=True,
        )
    assert exc.value.status_code == 503
    assert "V1 fallback" in str(exc.value.detail)


def test_p0_sensitive_protection_and_outside_nanded_and_cache_invalidation() -> None:
    # Local rule with require_review=False must NEVER weaken sensitive/identity_hiding protection.
    dept_id, base_id, jur_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    cat = ClassificationCatalogue(
        catalogue_version="v4-sens",
        policy_version="V4",
        departments=[
            CatalogueDepartmentEntry(department_id=base_id, source_department_id="D020", department_name="Base"),
            CatalogueDepartmentEntry(department_id=dept_id, source_department_id="D001", department_name="Local"),
        ],
        categories=[
            CatalogueCategoryEntry(
                category_id="C099",
                category_name="Sensitive",
                subcategory="Protected",
                responsible_department_id=base_id,
                source_department_id="D020",
                department_name="Base",
                sla_days=5,
                sensitive=True,
                identity_hiding=True,
                default_priority="HIGH",
                auto_resolution_allowed=False,
                policy_version="V4",
            )
        ],
        jurisdictions=[
            CatalogueJurisdictionEntry(id=jur_id, jurisdiction_code="TALUKA-NANDED", name="Nanded", jurisdiction_level="TALUKA")
        ],
        local_rules=[
            CatalogueLocalRuleEntry(
                category_id="C099",
                taluka_name="Nanded",
                jurisdiction_id=jur_id,
                department_id=dept_id,
                source_department_id="D001",
                department_name="Local",
                sla_days=2,
                require_review=False,  # attempt to weaken!
                policy_version="V4",
            )
        ],
    )
    eff = cat.resolve_effective_policy("C099", jur_id)
    assert eff is not None
    assert eff["auto_resolution_allowed"] is False
    assert eff["requires_human_review"] is True

    # Outside-Nanded taluka rejected in strict mode.
    with pytest.raises(HTTPException) as exc:
        ccs.require_canonical_nanded_taluka("Pune", strict=True)
    assert exc.value.status_code == 422

    # Cache invalidation clears cached snapshot immediately.
    cg._CACHE_SNAPSHOT = cg.CatalogSnapshot(policy_version="V1")
    cg._CACHE_TS = 9999999999.0
    cg.invalidate_catalog_cache()
    assert cg._CACHE_SNAPSHOT is None
    assert cg._CACHE_TS == 0.0


def test_p0_employee_provisioning_preview_covers_all_28_official_departments() -> None:
    preview = build_provisioning_preview("V4", repo_root=REPO_ROOT)
    assert preview["dry_run"] is True
    assert preview["auto_publish"] is False
    assert preview["department_count"] == 28
    assert preview["summary"]["create"] == 28
    assert preview["summary"]["noop"] == 0

    # Idempotency check: passing identical config produces NOOP; drifted produces DIFF_REVIEW_REQUIRED.
    first_dept = preview["departments"][0]["proposed"]
    diff_preview = build_provisioning_preview(
        "V4",
        repo_root=REPO_ROOT,
        existing_employees={
            first_dept["department_id"]: dict(first_dept),
            preview["departments"][1]["proposed"]["department_id"]: {
                **preview["departments"][1]["proposed"],
                "policy_version": "V2",
            },
        },
    )
    assert diff_preview["summary"]["noop"] == 1
    assert diff_preview["summary"]["diff_review_required"] == 1
    assert diff_preview["summary"]["create"] == 26
