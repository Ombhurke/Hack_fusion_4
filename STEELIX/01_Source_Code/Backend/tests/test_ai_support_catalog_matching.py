"""Regression tests for BOM-safe Category Master loading and whole-word dynamic matching."""

from __future__ import annotations

from app.features.ai_support.catalog_drafting import (
    load_category_master_rows,
    lookup_grievance_categories,
    match_category_for_issue,
)
from app.features.ai_support.catalog_grounding import (
    CatalogCategoryEntry,
    CatalogSnapshot,
    ground_grievance_draft,
    matches_keyword_boundary,
    score_catalog_text_match,
)
from app.features.ai_support.schemas import PrefilledGrievanceDraft


def test_load_category_master_rows_handles_utf8_bom_and_loads_all_categories() -> None:
    load_category_master_rows.cache_clear()
    rows = load_category_master_rows()
    ids = {r["category_id"] for r in rows}
    assert len(rows) == 30
    assert "C021" in ids
    assert "C030" in ids


def test_transport_complaint_with_city_does_not_match_electricity() -> None:
    text = (
        "Lack of proper public transport facility from village to city. "
        "There has never been a proper public transport facility or bus service "
        "connecting our village to the city, causing severe daily commuting "
        "difficulties for villagers. The issue is ongoing. We request the "
        "Transport Department to introduce scheduled bus services on this route "
        "to ensure proper connectivity."
    )
    matched = match_category_for_issue(text)
    assert matched is not None
    assert matched["category_id"] == "C021"
    assert matched["department_name"] == "Transport Department"


def test_whole_word_matching_prevents_substring_false_positives() -> None:
    # "city" must never match inside "electricity"
    assert (
        score_catalog_text_match(
            "village to city route",
            category_name="Street Lighting and Electricity",
            subcategory="Exposed wire / electrical hazard",
            department_name="Electricity Distribution Department",
        )
        == 0
    )
    # Ordinary words containing keyword substrings must not fire
    assert matches_keyword_boundary("Please deliver ration promptly", "live") is False
    assert matches_keyword_boundary("We need to combine two complaints", "bin") is False
    assert matches_keyword_boundary("Automatic door is jammed", "auto") is False
    assert matches_keyword_boundary("No bus service in our village", "bus") is True
    assert matches_keyword_boundary("Live exposed wire hanging", "live") is True


def test_zero_overlap_returns_empty_instead_of_arbitrary_default() -> None:
    assert lookup_grievance_categories("zzzzqx unrelated token") == []

    snap = CatalogSnapshot(
        categories=(
            CatalogCategoryEntry(
                category_id="C010",
                category_name="Street Lighting and Electricity",
                subcategory="Exposed wire / electrical hazard",
                department_code="D005",
                department_name="Electricity Distribution Department",
                sla_days=1,
                default_priority="CRITICAL",
            ),
            CatalogCategoryEntry(
                category_id="C021",
                category_name="Transport",
                subcategory="Bus stop / public transport facility issue",
                department_code="D012",
                department_name="Transport Department",
                sla_days=5,
                default_priority="MEDIUM",
            ),
        )
    )
    draft = PrefilledGrievanceDraft(
        title="No transport from village to city",
        description="Need bus connectivity from village to city.",
        category_hint="Transport from village to city",
    )
    grounded = ground_grievance_draft(draft, snap)
    assert grounded.category_id == "C021"
    assert grounded.department_name == "Transport Department"
