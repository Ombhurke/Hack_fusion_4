"""D2 Day 4: Sanitized D1 demo inputs, repeatable D3 dispute scenario & retry/tracking checks."""

from __future__ import annotations

import contextlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.features.ai_case.d2_handoff_scenarios import (
    build_repeatable_d3_dispute_scenario,
    build_sanitized_d1_demo_inputs,
)
from app.features.ai_case.drafting_service import sanitize_intake_locality
from app.features.ai_case.provider import CaseProviderAdapter
from app.features.ai_case.runtime import get_case_orchestrator, reset_case_orchestrator
from app.main import create_app


class _Day4DemoTransport:
    def complete(self, system_prompt: str, user_payload: str, timeout_seconds: float) -> str:
        payload = json.loads(user_payload)
        lang = payload.get("language_code", "en")
        msg = payload["citizen_message"]
        if lang == "mr":
            return json.dumps(
                {
                    "title": "देगलूर रोड येथे मुख्य वीज खांब कोसळल्याने गंभीर धोका",
                    "description": msg,
                    "suggested_category_id": "C010",
                    "suggested_subcategory": "Exposed wire / electrical hazard",
                    "suggested_department_code": "DEPT-ELEC",
                    "suggested_priority": "CRITICAL",
                }
            )
        if lang == "hi":
            return json.dumps(
                {
                    "title": "शिवाजी नगर में पानी की पाइपलाइन फूटने की समस्या",
                    "description": msg,
                    "suggested_category_id": "C003",
                    "suggested_subcategory": "Pipeline leakage",
                    "suggested_department_code": "DEPT-WATER",
                    "suggested_priority": "HIGH",
                }
            )
        if "very low" in msg.lower():
            return json.dumps(
                {
                    "title": "Low drinking water pressure inquiry",
                    "description": msg,
                    "suggested_category_id": "C004",
                    "suggested_subcategory": "Irregular water supply",
                    "suggested_department_code": "DEPT-WATER",
                    "suggested_priority": "MEDIUM",
                }
            )
        return json.dumps(
            {
                "title": "Deep pothole hazard on Station Road in Kinwat",
                "description": msg,
                "suggested_category_id": "C001",
                "suggested_subcategory": "Potholes / damaged roads",
                "suggested_department_code": "DEPT-ROADS",
                "suggested_priority": "HIGH",
            }
        )


def _make_client() -> tuple[TestClient, uuid.UUID]:
    reset_case_orchestrator()
    settings = Settings(llm_provider="gemini", llm_api_key="test-key", _env_file=None)
    app = create_app(settings)
    get_case_orchestrator(settings).provider = CaseProviderAdapter(
        settings, transport=_Day4DemoTransport()
    )
    uid = uuid.uuid4()
    citizen = AuthenticatedCitizen(user_id=uid, email="d2day4@example.com")
    app.dependency_overrides[get_current_citizen] = lambda: citizen
    return TestClient(app), uid


def test_d2_day4_sanitized_d1_demo_inputs_and_no_auto_ticket() -> None:
    client, _ = _make_client()
    scenarios = build_sanitized_d1_demo_inputs()
    assert len(scenarios) == 4

    for item in scenarios:
        assert item["pii_scrubbed"] is True
        assert item["handoff_version"] == "d2-g4-v1"
        assert "<" not in item["citizen_message"]
        assert sanitize_intake_locality(item["locality"]) == item["locality"]
        prep = client.post(
            "/api/v1/ai/case/drafts/prepare",
            json={
                "language_code": item["language_code"],
                "citizen_message": item["citizen_message"],
            },
        )
        assert prep.status_code == 200
        draft = prep.json()
        assert draft["language_code"] == item["language_code"]
        assert draft["suggested_priority"] == item["expected_priority"]
        expected_taluka = item["taluka_name"] or None
        assert draft["location"]["broad_taluka"] == expected_taluka
        assert draft["requires_explicit_submission"] is True
        assert draft["is_submitted"] is False

        if item.get("expected_submit_blocked_status") == 422:
            with patch(
                "app.features.ai_case.drafting_service.open_rls_transaction",
                side_effect=AssertionError("Incomplete demo draft must never open DB tx"),
            ):
                blocked = client.post(
                    f"/api/v1/ai/case/drafts/{draft['draft_id']}/submit",
                    json={"draft_id": draft["draft_id"], "explicit_user_confirmed": True},
                )
                assert blocked.status_code == 422


def test_d2_day4_repeatable_d3_dispute_scenario_and_separate_tracking() -> None:
    client, actor_id = _make_client()
    scenario = build_repeatable_d3_dispute_scenario()
    assert scenario["handoff_version"] == "d2-g4-v1"
    assert scenario["denied_b5_negative_check"]["expected_http_status"] == 403
    assert scenario["dispute_submission"]["expected_sla_preserved"] is True

    from unittest.mock import MagicMock

    from app.features.ai_case.resolution_service import (
        ResolutionVerifyRequest,
        _handle_verify_resolution,
    )

    v_data = _handle_verify_resolution(
        ResolutionVerifyRequest.model_validate(scenario["verify_payload"]),
        MagicMock(),
        MagicMock(),
    ).model_dump()
    assert v_data["evidence_comparison_status"] == "irrelevant"
    assert v_data["recommends_reopen_or_dispute"] is True
    assert (
        v_data["official_status_changed"]
        is scenario["dispute_submission"]["expected_official_status_changed"]
    )

    # Confirm separate tracking across duplicate reports (no auto-merge)
    dept_id = uuid.uuid4()
    jur_id = uuid.uuid4()
    now = datetime.now(UTC)

    class _FakeCursor:
        def __init__(self, staff_rows, g_rows) -> None:
            self._batches = iter([staff_rows, g_rows])
            self._cur = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def execute(self, _sql: str, _params=None):
            self._cur = next(self._batches, [])

        def fetchall(self):
            return self._cur

    class _Conn:
        def __init__(self, staff_rows, g_rows) -> None:
            self._s = staff_rows
            self._g = g_rows

        def cursor(self):
            return _FakeCursor(self._s, self._g)

    with patch(
        "app.features.ai_case.related_incidents_service.open_rls_transaction",
        lambda _u, settings=None: contextlib.nullcontext(
            _Conn(
                [],
                [
                    ("grv-dup-1", "LS-2026-D401", actor_id, dept_id, jur_id, False, None),
                    ("grv-dup-2", "LS-2026-D402", actor_id, dept_id, jur_id, False, None),
                ],
            )
        ),
    ):
        dup = client.post(
            "/api/v1/ai/case/related-incidents/detect",
            json={
                "source_grievance_id": "grv-dup-1",
                "source_citizen_user_id": str(actor_id),
                "category_id": "C003",
                "title": "Water pipeline leakage on Shivaji Nagar main lane",
                "description": "Drinking water pipeline leaking near Ward 4 junction.",
                "broad_locality": "Shivaji Nagar",
                "created_at": now.isoformat(),
                "candidates": [
                    {
                        "grievance_id": "grv-dup-2",
                        "grievance_reference": "LS-2026-D402",
                        "citizen_user_id": str(actor_id),
                        "category_id": "C003",
                        "title": "Drinking water pipeline leakage in Shivaji Nagar",
                        "description": "Main pipeline leaking heavily near Ward 4 junction.",
                        "broad_locality": "Shivaji Nagar",
                        "created_at": (now - timedelta(hours=1)).isoformat(),
                    }
                ],
            },
        )
    assert dup.status_code == 200
    d_json = dup.json()
    assert d_json["preserve_individual_references"] is True
    assert d_json["auto_merged"] is False
    assert d_json["suggestions"][0]["target_reference"] == "LS-2026-D402"
    assert d_json["suggestions"][0]["target_grievance_id"] == "grv-dup-2"
