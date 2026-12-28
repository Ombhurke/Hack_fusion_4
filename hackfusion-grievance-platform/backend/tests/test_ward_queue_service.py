"""Unit tests for Group 1 Live Ward Queue service."""

from __future__ import annotations

from app.services.ward_queue_service import (
    WardQueueStatusResponse,
    _derive_processing_stage,
)


def test_derive_processing_stage_covers_core_lifecycle() -> None:
    assert _derive_processing_stage("RECEIVED", None) == "Received and queued for triage"
    assert _derive_processing_stage("UNDER_REVIEW", None) == "Under officer review"
    assert _derive_processing_stage("ASSIGNED", None) == "Assigned to department officer"
    assert _derive_processing_stage("IN_PROGRESS", None) == "Department action in progress"
    assert (
        _derive_processing_stage("IN_PROGRESS", "Contractor confirmed availability")
        == "Contractor confirmed availability"
    )
    assert (
        _derive_processing_stage("IN_PROGRESS", "Work started")
        == "Field work in progress"
    )
    assert (
        _derive_processing_stage("RESOLVED", None)
        == "Resolution recorded — awaiting citizen review"
    )
    assert _derive_processing_stage("REOPENED", None) == "Reopened for further department review"
    assert _derive_processing_stage("CLOSED", None) == "Closed"


def test_queue_status_response_never_fabricates_defaults() -> None:
    resp = WardQueueStatusResponse(
        grievance_id="00000000-0000-0000-0000-000000000001",
        tracking_ref="LS-2026-TEST01",
        canonical_status="RECEIVED",
        status_label="Received",
        processing_stage="Received and queued for triage",
        department_name="Water Supply Department",
    )
    assert resp.queue_available is False
    assert resp.queue_position is None
    assert resp.total_in_ward_queue is None
    assert resp.contractor_status is None
    assert resp.expected_visit_window is None
