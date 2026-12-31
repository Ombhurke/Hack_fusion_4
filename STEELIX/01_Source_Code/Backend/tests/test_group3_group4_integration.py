"""Integration tests for Group 3 <-> Group 4 shared event envelope & bridge."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from app.features.department_ai.integration_bridge import (
    deduplicate_events_chronologically,
    normalize_work_order_domain_event,
)


def test_delivery_status_never_marks_assignment_accepted() -> None:
    ev = normalize_work_order_domain_event(
        event_id=uuid.uuid4(),
        event_type="contractor.assignment.created",
        occurred_at=datetime.now(UTC),
        correlation_id="corr-123",
        grievance_id=uuid.uuid4(),
        work_order_id=uuid.uuid4(),
        assignment_id=uuid.uuid4(),
        contractor_contact_id=uuid.uuid4(),
        delivery_status="SENT",
        contractor_response=None,
        payload={"channel": "WHATSAPP"},
    )
    assert ev.event_version == "1.0"
    assert ev.delivery_status == "SENT"
    assert ev.contractor_response is None
    assert ev.status == "SENT"
    assert ev.status != "ACCEPTED"
    assert ev.contractor_id is not None


def test_acknowledgement_sets_contractor_response_separately() -> None:
    ev = normalize_work_order_domain_event(
        event_id=uuid.uuid4(),
        event_type="contractor.assignment.acknowledged",
        occurred_at=datetime.now(UTC),
        correlation_id="corr-123",
        grievance_id=uuid.uuid4(),
        delivery_status="DELIVERED",
        contractor_response="ACCEPTED",
    )
    assert ev.delivery_status == "DELIVERED"
    assert ev.contractor_response == "ACCEPTED"
    assert ev.status == "ACCEPTED"


def test_duplicate_events_are_deduplicated_and_sorted() -> None:
    t0 = datetime(2026, 12, 29, 8, 0, tzinfo=UTC)
    ev_id = uuid.uuid4()
    gid = uuid.uuid4()
    ev_late = normalize_work_order_domain_event(
        event_id=uuid.uuid4(),
        event_type="work_order.created",
        occurred_at=t0 + timedelta(minutes=5),
        correlation_id="corr-1",
        grievance_id=gid,
    )
    ev_early_1 = normalize_work_order_domain_event(
        event_id=ev_id,
        event_type="contractor.assignment.created",
        occurred_at=t0,
        correlation_id="corr-1",
        grievance_id=gid,
    )
    ev_early_dup = normalize_work_order_domain_event(
        event_id=ev_id,
        event_type="contractor.assignment.created",
        occurred_at=t0,
        correlation_id="corr-1",
        grievance_id=gid,
    )

    out = deduplicate_events_chronologically([ev_late, ev_early_1, ev_early_dup])
    assert len(out) == 2
    assert out[0].event_id == str(ev_id)
    assert out[1].event_type == "work_order.created"
