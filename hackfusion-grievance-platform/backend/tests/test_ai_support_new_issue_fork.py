"""Regression tests for issue-scoped draft isolation after a completed draft."""

from __future__ import annotations

from app.features.ai_support.langgraph_agent import (
    _looks_like_distinct_new_issue_after_ready_draft,
)
from app.features.ai_support.schemas import GrievanceDraftProgressState


def _ready_water_supply_draft() -> GrievanceDraftProgressState:
    return GrievanceDraftProgressState(
        draft_id="drf_water1",
        version=3,
        label="Irregular water supply in Waghala, Nanded",
        active=False,
        stage="ready_to_prefill",
        lifecycle_stage="ready_to_review",
        category_id="C004",
        category_name="Water Supply",
        subcategory="Irregular water supply",
        department_name="Water Supply Department",
        taluka_name="Nanded",
        locality="Waghala, Pangri Tarf Asadwan, Nanded",
        location_confirmed=True,
        location_source="live_gps_confirmed",
        incident_duration="today_new",
        known_facts={
            "title": "Irregular water supply in Waghala, Nanded",
            "description": "Residents in Waghala are facing irregular water supply starting today.",
        },
        source_message_ids=["msg-1", "msg-2", "msg-3"],
    )


def test_detects_sink_issue_as_new_draft_after_irregular_water_supply_ready() -> None:
    draft = _ready_water_supply_draft()
    assert _looks_like_distinct_new_issue_after_ready_draft(
        draft, "water is coming out of sink"
    ) is True


def test_detects_other_distinct_civic_symptoms_even_with_shared_umbrella_word() -> None:
    draft = _ready_water_supply_draft()
    assert _looks_like_distinct_new_issue_after_ready_draft(
        draft, "dirty foul smell in water pipeline"
    ) is True
    assert _looks_like_distinct_new_issue_after_ready_draft(
        draft, "big pothole near waghala road"
    ) is True


def test_does_not_fork_on_confirmations_edits_questions_or_same_issue() -> None:
    draft = _ready_water_supply_draft()
    for same_turn in [
        "yes",
        "ok submit it",
        "started today",
        "no photo, continue",
        "change the title to Severe irregular water supply",
        "irregular water supply is still happening",
        "how do I track this grievance?",
    ]:
        assert _looks_like_distinct_new_issue_after_ready_draft(draft, same_turn) is False


def test_does_not_fork_while_draft_is_still_gathering_info() -> None:
    gathering = _ready_water_supply_draft().model_copy(
        update={"stage": "gathering_info", "lifecycle_stage": "gathering_info"}
    )
    assert _looks_like_distinct_new_issue_after_ready_draft(
        gathering, "water is coming out of sink"
    ) is False
