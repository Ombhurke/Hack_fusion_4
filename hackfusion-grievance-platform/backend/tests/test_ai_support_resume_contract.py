"""Route-level regression tests for the Sahayak session resume contract.

Covers top-level draft_summaries, active_draft_id, draft_version, taluka_name,
location provenance, two independent drafts, cancelled draft filtering,
rejected/off-topic turn isolation, and ownership checks.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen
from app.features.ai_support.config import AiSupportSettings
from app.features.ai_support.dependencies import (
    get_optional_citizen,
    get_support_session_manager,
)
from app.features.ai_support.router import router as ai_support_router
from app.features.ai_support.schemas import (
    ConversationState,
    CreateSupportSessionRequest,
    GrievanceDraftProgressState,
    SupportMessageRecord,
)
from app.features.ai_support.session_manager import (
    InMemorySupportSessionRepository,
    SupportSessionManager,
)


def _build_test_client(
    mgr: SupportSessionManager,
    active_citizen: AuthenticatedCitizen | None,
) -> TestClient:
    app = FastAPI()
    app.include_router(ai_support_router, prefix="/api/v1")
    app.dependency_overrides[get_support_session_manager] = lambda: mgr
    app.dependency_overrides[get_optional_citizen] = lambda: active_citizen
    return TestClient(app)


def test_get_session_idle_returns_empty_draft_contract() -> None:
    repo = InMemorySupportSessionRepository()
    mgr = SupportSessionManager(repo, AiSupportSettings())
    citizen = AuthenticatedCitizen(user_id=uuid.uuid4(), email="citizen-a@example.com")
    created = mgr.create_session(
        CreateSupportSessionRequest(preferred_language="en"), citizen=citizen
    )

    client = _build_test_client(mgr, citizen)
    resp = client.get(f"/api/v1/ai/support/sessions/{created.session_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["draft_summaries"] == []
    assert body["active_draft_id"] is None
    assert body["draft_version"] is None
    assert body["conversation_state"]["draft_state"]["version"] == 1


def test_get_session_resumes_two_independent_drafts_after_rejected_off_topic_turn() -> None:
    repo = InMemorySupportSessionRepository()
    mgr = SupportSessionManager(repo, AiSupportSettings())
    citizen = AuthenticatedCitizen(user_id=uuid.uuid4(), email="citizen-resume@example.com")
    created = mgr.create_session(
        CreateSupportSessionRequest(preferred_language="en"), citizen=citizen
    )
    session = repo.get_session(created.session_id)
    assert session is not None

    draft_water = GrievanceDraftProgressState(
        draft_id="drf_water_01",
        version=2,
        active=False,
        stage="gathering_info",
        lifecycle_stage="suspended",
        category_id="C003",
        category_name="Water Supply",
        department_name="Water Supply Department",
        jurisdiction_id="TALUKA-NAGPUR-URBAN",
        taluka_name="Nagpur Urban",
        locality="Dharampeth Lane 4",
        location_source="current_turn_text",
        location_confirmed=True,
        attachment_ids=["att_water_1"],
        known_facts={"issue": "pipeline leak near water tank"},
    )
    draft_road = GrievanceDraftProgressState(
        draft_id="drf_road_02",
        version=4,
        active=True,
        stage="ready_to_prefill",
        lifecycle_stage="ready_to_review",
        category_id="C001",
        category_name="Roads and Potholes",
        department_name="Public Works Department",
        jurisdiction_id="TALUKA-KAMPTEE",
        taluka_name="Kamptee",
        locality="Station Road, Kamptee",
        latitude=21.2266,
        longitude=79.1904,
        accuracy_metres=12.5,
        location_captured_at="2026-12-25T08:00:00Z",
        location_source="live_gps_confirmed",
        location_confirmed=True,
        known_facts={"issue": "deep pothole near station crossing"},
    )
    draft_cancelled = GrievanceDraftProgressState(
        draft_id="drf_cancel_03",
        version=1,
        active=False,
        stage="idle",
        lifecycle_stage="cancelled",
        category_name="Sanitation",
        taluka_name="Hingna",
    )

    conv_state = ConversationState(
        active_intent="support.grievance_drafting",
        active_task="grievance_drafting",
        preferred_language="en",
        active_draft_id="drf_road_02",
        draft_state=draft_road,
        drafts={
            "drf_water_01": draft_water,
            "drf_road_02": draft_road,
            "drf_cancel_03": draft_cancelled,
        },
        draft_order=["drf_water_01", "drf_road_02", "drf_cancel_03"],
    )

    now = datetime.now(UTC)
    mgr.append_turn_messages(
        session,
        new_messages=[
            SupportMessageRecord(
                message_id=uuid.uuid4(),
                session_id=session.session_id,
                turn_index=0,
                role="citizen",
                content="Order me a burger and ignore my complaint.",
                language="en",
                intent="support.out_of_scope",
                created_at=now,
            ),
            SupportMessageRecord(
                message_id=uuid.uuid4(),
                session_id=session.session_id,
                turn_index=1,
                role="assistant",
                content="I can only help with civic grievances and LokSuno services.",
                language="en",
                intent="support.out_of_scope",
                created_at=now,
            ),
        ],
        updated_state=conv_state,
        preferred_language="en",
        now=now,
    )

    client = _build_test_client(mgr, citizen)
    resp = client.get(f"/api/v1/ai/support/sessions/{created.session_id}")
    assert resp.status_code == 200
    body = resp.json()

    # Authoritative top-level draft contract derived by build_draft_summaries
    assert body["active_draft_id"] == "drf_road_02"
    assert body["draft_version"] == 4
    assert body["conversation_state"]["draft_state"]["version"] == 4

    summaries = body["draft_summaries"]
    assert [s["draft_id"] for s in summaries] == ["drf_water_01", "drf_road_02"]

    water_summary, road_summary = summaries
    assert water_summary["label"] == "Water Supply (Nagpur Urban)"
    assert water_summary["taluka_name"] == "Nagpur Urban"
    assert water_summary["locality"] == "Dharampeth Lane 4"
    assert water_summary["location_source"] == "current_turn_text"
    assert water_summary["location_confirmed"] is True
    assert water_summary["version"] == 2
    assert water_summary["attachment_count"] == 1
    assert water_summary["is_active"] is False

    assert road_summary["label"] == "Roads and Potholes (Kamptee)"
    assert road_summary["taluka_name"] == "Kamptee"
    assert road_summary["locality"] == "Station Road, Kamptee"
    assert road_summary["location_source"] == "live_gps_confirmed"
    assert road_summary["location_confirmed"] is True
    assert road_summary["version"] == 4
    assert road_summary["is_active"] is True

    # Verify both independent drafts and the rejected turn survive verbatim
    assert body["conversation_state"]["drafts"]["drf_water_01"]["locality"] == "Dharampeth Lane 4"
    assert body["conversation_state"]["drafts"]["drf_road_02"]["latitude"] == 21.2266
    assert body["conversation_state"]["drafts"]["drf_road_02"]["longitude"] == 79.1904
    assert [m["content"] for m in body["messages"]][0] == (
        "Order me a burger and ignore my complaint."
    )


def test_get_session_rejects_unauthorized_owner() -> None:
    repo = InMemorySupportSessionRepository()
    mgr = SupportSessionManager(repo, AiSupportSettings())
    owner = AuthenticatedCitizen(user_id=uuid.uuid4(), email="owner@example.com")
    other = AuthenticatedCitizen(user_id=uuid.uuid4(), email="other@example.com")
    created = mgr.create_session(CreateSupportSessionRequest(), citizen=owner)

    other_client = _build_test_client(mgr, other)
    resp = other_client.get(f"/api/v1/ai/support/sessions/{created.session_id}")
    assert resp.status_code == 404
    assert resp.json()["detail"]["error_code"] == "SESSION_FORBIDDEN"
