"""D2 Day 2: Single-job classification intake, replay idempotency, and B2/B05 incident ranking."""

from __future__ import annotations

import contextlib
import json
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.features.ai_case.contracts import (
    CaseEventOutcome,
    CaseGrievanceDraftDTO,
    CaseMetricsEvent,
    DraftLocationConfirmation,
    ExplicitSubmissionConfirmation,
    RelatedIncidentMatchType,
)
from app.features.ai_case.drafting_service import (
    _DRAFT_STORE,
    _DRAFT_STORE_LOCK,
    submit_draft_with_explicit_confirmation,
)
from app.features.department_ai.embedding_client import EmbeddingVector
from app.features.department_ai.incident_service import DepartmentIncidentMatchingService
from app.features.department_ai.knowledge_and_incident_schemas import ServerIncidentCandidate
from app.main import create_app
from app.schemas.citizen import CreateGrievanceRequest, GrievanceDetailResponse
from app.services.grievance_intake_service import create_manual_grievance_idempotent


class _FakeCursor:
    def __init__(self, staff_rows: list[tuple[Any, ...]], g_rows: list[tuple[Any, ...]]) -> None:
        self._batches = iter([staff_rows, g_rows])
        self._current: list[tuple[Any, ...]] = []

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def execute(self, _sql: str, _params: object = None) -> None:
        self._current = next(self._batches, [])

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self._current


class _FakeRlsCursorConn:
    def __init__(self, staff_rows: list[tuple[Any, ...]], g_rows: list[tuple[Any, ...]]) -> None:
        self._staff_rows = staff_rows
        self._g_rows = g_rows

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self._staff_rows, self._g_rows)


def _make_client(uid: uuid.UUID | None = None) -> tuple[TestClient, uuid.UUID]:
    actor_id = uid or uuid.uuid4()
    app = create_app(Settings())
    citizen = AuthenticatedCitizen(user_id=actor_id, email="d2day2@example.com")
    app.dependency_overrides[get_current_citizen] = lambda: citizen
    return TestClient(app), actor_id


def test_d2_day2_manual_intake_enqueues_one_classification_job_and_replay_creates_none() -> None:
    uid = uuid.uuid4()
    dept_id = uuid.uuid4()
    jur_id = uuid.uuid4()
    grievance_id = uuid.uuid4()
    hist_id = uuid.uuid4()
    now = datetime.now(UTC)

    state: dict[str, Any] = {
        "grievance_inserts": 0,
        "classification_jobs": [],
        "idempotency": {},
    }

    class _FakeRes:
        def __init__(self, row=None, rows=None):
            self._row = row
            self._rows = rows or []

        def fetchone(self):
            return self._row

        def fetchall(self):
            return self._rows

    class _FakeIntakeConn:
        def execute(self, sql: str, params=None):
            if "FROM app.grievance_intake_idempotency" in sql:
                key = (str(params[0]), str(params[1]))
                return _FakeRes(state["idempotency"].get(key))
            if "INSERT INTO app.grievance_intake_idempotency" in sql:
                key = (str(params[0]), str(params[1]))
                state["idempotency"][key] = (str(params[2]), params[3], params[4])
                return _FakeRes(None)
            if "FROM app.user_profiles" in sql:
                if "p.phone_verified" in sql:
                    return _FakeRes(("Test Citizen", True, True, "+919876543210", "+919876543210",
                                    "IN", "Maharashtra", "Nanded", jur_id, uuid.uuid4(),
                                    "Test locality", "431601", True, None))
                return _FakeRes(("Sagar Deshpande", "mr"))
            if "FROM app.category_master" in sql:
                if "escalation_supervisor_hours" in sql:
                    return _FakeRes(([], "officer_note", 24, 12, "V4"))
                return _FakeRes(
                    (
                        "C003",
                        "Water Supply",
                        "Pipeline leakage",
                        dept_id,
                        "D002",
                        "Water Supply Department",
                        False,
                        3,
                        False,
                        False,
                        "HIGH",
                        True,
                        "Policy",
                        False,
                    )
                )
            if "FROM app.jurisdictions" in sql:
                return _FakeRes((jur_id, "Nanded"))
            if "FROM app.department_sla_calendars" in sql:
                return _FakeRes(("MAHARASHTRA-DEFAULT-V1", "Asia/Kolkata", [1, 2, 3, 4, 5], False))
            if "FROM app.holiday_calendars" in sql:
                return _FakeRes(rows=[])
            if "INSERT INTO app.grievances" in sql:
                state["grievance_inserts"] += 1
                return _FakeRes((grievance_id, str(params[0]), now, now))
            if "INSERT INTO app.grievance_status_history" in sql:
                return _FakeRes((hist_id, now))
            if "enqueue_grievance_classification_job" in sql:
                state["classification_jobs"].append((str(params[0]), str(params[1])))
                return _FakeRes((uuid.uuid4(),))
            return _FakeRes(None)

        @contextmanager
        def transaction(self):
            yield

    @contextmanager
    def _fake_rls(_uid, settings=None):
        yield _FakeIntakeConn()

    payload = CreateGrievanceRequest(
        title="Main drinking water pipe burst at Shivaji Nagar",
        category_id="C003",
        subcategory="Pipeline leakage",
        description="Continuous leakage on Shivaji Nagar main lane since morning.",
        jurisdiction_id=jur_id,
        locality="Shivaji Nagar",
    )
    settings = Settings()
    citizen = AuthenticatedCitizen(user_id=uid, email="sagar@example.com")

    first, created_first = create_manual_grievance_idempotent(
        citizen,
        payload,
        settings,
        idempotency_key="d2-day2-key-001",
        conn_factory=_fake_rls,
    )
    assert created_first is True
    assert state["grievance_inserts"] == 1
    assert len(state["classification_jobs"]) == 1
    assert state["classification_jobs"][0] == (str(grievance_id), f"classify:{grievance_id}:v1")

    fake_detail = GrievanceDetailResponse(
        id=grievance_id,
        tracking_ref=first.tracking_ref,
        title=payload.title,
        description=payload.description,
        category_id="C003",
        category_name="Water Supply",
        subcategory="Pipeline leakage",
        department_name="Water Supply Department",
        taluka_name="Nanded",
        locality=payload.locality,
        canonical_status="SUBMITTED",
        status_label="Submitted",
        priority="HIGH",
        is_sensitive=False,
        identity_hiding=False,
        sla_days=3,
        sla_due_at=first.sla_due_at,
        created_at=now,
        updated_at=now,
        status_history=first.status_history,
        location=first.location,
    )

    with patch(
        "app.services.citizen_service.get_citizen_grievance_detail",
        return_value=fake_detail,
    ):
        second, created_second = create_manual_grievance_idempotent(
            citizen,
            payload,
            settings,
            idempotency_key="d2-day2-key-001",
            conn_factory=_fake_rls,
        )

    assert created_second is False
    assert second.id == first.id
    assert second.tracking_ref == first.tracking_ref
    assert state["grievance_inserts"] == 1
    assert len(state["classification_jobs"]) == 1


def test_d2_day2_ai_draft_submit_replay_returns_same_ticket_without_extra_job() -> None:
    uid = uuid.uuid4()
    draft_id = f"draft-replay-{uuid.uuid4().hex[:8]}"
    grievance_id = uuid.uuid4()
    tracking_ref = "LS-2026-D2REPLAY"
    draft = CaseGrievanceDraftDTO(
        draft_id=draft_id,
        citizen_user_id=str(uid),
        language_code="mr",
        title="Drinking water pipeline burst in Degloor",
        description="Pipe burst flooding main road near bus stand.",
        suggested_category_id="C003",
        suggested_priority="HIGH",
        location=DraftLocationConfirmation(
            address_text="Main Road, Degloor",
            broad_locality="Main Road",
            broad_taluka="Degloor",
            citizen_confirmed=True,
        ),
    )
    with _DRAFT_STORE_LOCK:
        _DRAFT_STORE[draft_id] = draft

    class _ReplayConn:
        def execute(self, sql: str, _params=None):
            if "FROM app.grievance_intake_idempotency" in sql:
                class _Row:
                    def fetchone(self):
                        return ("already-checked", grievance_id, tracking_ref)

                return _Row()
            if (
                "SAVEPOINT" in sql
                or "pg_advisory_xact_lock" in sql
                or "RELEASE SAVEPOINT" in sql
            ):
                return None
            raise AssertionError(f"Unexpected DB write on replay: {sql}")

    @contextmanager
    def _replay_rls(_uid, settings=None):
        yield _ReplayConn()

    confirmation = ExplicitSubmissionConfirmation(
        draft_id=draft_id,
        explicit_user_confirmed=True,
    )
    with (
        patch("app.features.ai_case.drafting_service.open_rls_transaction", _replay_rls),
        patch(
            "app.features.ai_case.drafting_service.lookup_intake_idempotency",
            return_value=(grievance_id, tracking_ref),
        ),
    ):
        res = submit_draft_with_explicit_confirmation(draft_id, str(uid), confirmation)

    assert res.replayed is True
    assert res.grievance_id == grievance_id
    assert res.grievance_reference == tracking_ref
    assert res.classification_job_key == f"classify:{grievance_id}:v1"


def test_d2_day2_ranks_two_related_and_excludes_similar_unrelated_with_uncertainty() -> None:
    client, officer_id = _make_client()
    dept_id = uuid.uuid4()
    jur_id = uuid.uuid4()
    base_time = datetime.now(UTC)

    staff_rows = [
        (uuid.uuid4(), "officer", dept_id, "D002", "Water Supply", jur_id, "Nanded", True)
    ]
    g_rows = [
        ("grv-src-mr", "LS-4000", "cit-1", dept_id, jur_id, False, officer_id),
        ("grv-rel-1", "LS-4001", "cit-2", dept_id, jur_id, False, officer_id),
        ("grv-rel-2", "LS-4002", "cit-3", dept_id, jur_id, False, officer_id),
        ("grv-unrel", "LS-4003", "cit-4", dept_id, jur_id, False, officer_id),
    ]

    with patch(
        "app.features.ai_case.related_incidents_service.open_rls_transaction",
        lambda _uid, settings=None: contextlib.nullcontext(_FakeRlsCursorConn(staff_rows, g_rows)),
    ):
        resp = client.post(
            "/api/v1/ai/case/related-incidents/detect",
            json={
                "source_grievance_id": "grv-src-mr",
                "source_citizen_user_id": "cit-1",
                "category_id": "C003",
                "title": "शिवाजी नगर पाणी पाइपलाइन गळती समस्या",
                "description": "शिवाजी नगर मुख्य रस्त्यावर पिण्याच्या पाण्याची पाइपलाइन फुटली आहे.",
                "broad_locality": "Shivaji Nagar",
                "latitude": 19.1500,
                "longitude": 77.3100,
                "created_at": base_time.isoformat(),
                "candidates": [
                    {
                        "grievance_id": "grv-rel-1",
                        "grievance_reference": "LS-4001",
                        "citizen_user_id": "cit-2",
                        "category_id": "C003",
                        "title": "शिवाजी नगर पिण्याच्या पाण्याची पाइपलाइन गळती",
                        "description": (
                            "शिवाजी नगर रस्त्यावर पाण्याची पाइपलाइन फुटली असून "
                            "पाणी वाया जात आहे."
                        ),
                        "broad_locality": "Shivaji Nagar",
                        "latitude": 19.1505,
                        "longitude": 77.3104,
                        "created_at": (base_time - timedelta(hours=3)).isoformat(),
                    },
                    {
                        "grievance_id": "grv-rel-2",
                        "grievance_reference": "LS-4002",
                        "citizen_user_id": "cit-3",
                        "category_id": "C003",
                        "title": "पाणी पाइपलाइन गळती वजिराबाद परिसर",
                        "description": "पाण्याची पाइपलाइन फुटली आहे आणि रस्ता ओला झाला आहे.",
                        "broad_locality": "Vazirabad",
                        "latitude": 19.1850,
                        "longitude": 77.3450,
                        "created_at": (base_time - timedelta(hours=30)).isoformat(),
                    },
                    {
                        "grievance_id": "grv-unrel",
                        "grievance_reference": "LS-4003",
                        "citizen_user_id": "cit-4",
                        "category_id": "C003",
                        "title": "Monthly domestic meter billing receipt correction",
                        "description": "Duplicate invoice generated for quarterly tax audit fee.",
                        "broad_locality": "Shivaji Nagar",
                        "latitude": 19.1502,
                        "longitude": 77.3102,
                        "created_at": (base_time - timedelta(hours=1)).isoformat(),
                    },
                ],
            },
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["preserve_individual_references"] is True
    assert body["auto_merged"] is False
    assert len(body["limitations"]) >= 2

    ids = [s["target_grievance_id"] for s in body["suggestions"]]
    assert ids == ["grv-rel-1", "grv-rel-2"]
    assert "grv-unrel" not in ids

    first_match = body["suggestions"][0]
    assert first_match["target_reference"] == "LS-4001"
    assert first_match["match_type"] == RelatedIncidentMatchType.MULTI_CITIZEN_SAME_INCIDENT
    assert "geo_proximity_250m" in first_match["matched_signals"]
    assert "temporal_proximity_24h" in first_match["matched_signals"]
    assert first_match["uncertainty_notes"]
    assert first_match["score_meaning"]

    second_match = body["suggestions"][1]
    assert second_match["target_reference"] == "LS-4002"
    assert second_match["match_type"] == RelatedIncidentMatchType.SIMILAR_DIFFERENT_LOCATION
    assert first_match["similarity_score"] > second_match["similarity_score"]


def test_d2_day2_no_match_returns_empty_list_and_department_service_preserves_ids() -> None:
    client, officer_id = _make_client()
    dept_id = uuid.uuid4()
    jur_id = uuid.uuid4()
    now = datetime.now(UTC)

    with patch(
        "app.features.ai_case.related_incidents_service.open_rls_transaction",
        lambda _uid, settings=None: contextlib.nullcontext(
            _FakeRlsCursorConn(
                [(uuid.uuid4(), "officer", dept_id, "D002", "Water", jur_id, "Nanded", True)],
                [
                    ("src-empty", "LS-5000", "cit-1", dept_id, jur_id, False, officer_id),
                    ("cand-diff", "LS-5001", "cit-2", dept_id, jur_id, False, officer_id),
                ],
            )
        ),
    ):
        empty_resp = client.post(
            "/api/v1/ai/case/related-incidents/detect",
            json={
                "source_grievance_id": "src-empty",
                "source_citizen_user_id": "cit-1",
                "category_id": "C001",
                "title": "Deep pothole near airport gate",
                "description": "Large asphalt depression blocking buses near airport entrance.",
                "candidates": [
                    {
                        "grievance_id": "cand-diff",
                        "grievance_reference": "LS-5001",
                        "citizen_user_id": "cit-2",
                        "category_id": "C010",
                        "title": "Property tax portal password reset issue",
                        "description": "OTP delivery failed for online receipt download.",
                    }
                ],
            },
        )
    assert empty_resp.status_code == 200
    empty_data = empty_resp.json()
    assert empty_data["suggestions"] == []
    assert empty_data["preserve_individual_references"] is True
    assert empty_data["limitations"]

    # Also verify DepartmentIncidentMatchingService (D2-owned) signals and ranking
    src_id = uuid.uuid4()
    rel1_id = uuid.uuid4()
    rel2_id = uuid.uuid4()
    unrel_id = uuid.uuid4()

    src = ServerIncidentCandidate(
        grievance_id=src_id,
        tracking_ref="LS-6000",
        citizen_user_id=uuid.uuid4(),
        department_id=dept_id,
        jurisdiction_id=jur_id,
        jurisdiction_name="Nanded",
        category_id="C003",
        status="SUBMITTED",
        priority="HIGH",
        title="Drinking water pipe leakage at Station Road",
        description="Burst drinking water line at Station Road junction.",
        broad_locality="Station Road",
        latitude=19.1400,
        longitude=77.3200,
        created_at=now,
    )
    candidates = [
        ServerIncidentCandidate(
            grievance_id=rel1_id,
            tracking_ref="LS-6001",
            citizen_user_id=uuid.uuid4(),
            department_id=dept_id,
            jurisdiction_id=jur_id,
            jurisdiction_name="Nanded",
            category_id="C003",
            status="SUBMITTED",
            priority="HIGH",
            title="Water pipe leakage near Station Road junction",
            description="Burst drinking water pipe leaking heavily at Station Road.",
            broad_locality="Station Road",
            latitude=19.1404,
            longitude=77.3203,
            created_at=now - timedelta(hours=2),
        ),
        ServerIncidentCandidate(
            grievance_id=rel2_id,
            tracking_ref="LS-6002",
            citizen_user_id=uuid.uuid4(),
            department_id=dept_id,
            jurisdiction_id=jur_id,
            jurisdiction_name="Nanded",
            category_id="C003",
            status="UNDER_REVIEW",
            priority="MEDIUM",
            title="Drinking water pipe leakage in Vazirabad",
            description="Burst drinking water line leaking at Vazirabad crossroad.",
            broad_locality="Vazirabad",
            latitude=19.1700,
            longitude=77.3500,
            created_at=now - timedelta(hours=36),
        ),
        ServerIncidentCandidate(
            grievance_id=unrel_id,
            tracking_ref="LS-6003",
            citizen_user_id=uuid.uuid4(),
            department_id=dept_id,
            jurisdiction_id=jur_id,
            jurisdiction_name="Nanded",
            category_id="C003",
            status="SUBMITTED",
            priority="LOW",
            title="Customer portal bill printout incorrect",
            description="Quarterly meter fee discrepancy on statement.",
            broad_locality="Station Road",
            latitude=19.1401,
            longitude=77.3201,
            created_at=now - timedelta(minutes=20),
        ),
    ]

    class _StubRepo:
        def load_source_and_candidates(self, *_args, **_kwargs):
            return src, candidates

    class _NoEmbedder:
        provider_name = "disabled"
        model_name = "none"
        model_version = "0"
        dimensions = 0

        def is_configured(self) -> bool:
            return False

        def embed_texts(
            self, texts: list[str], task_type: str = "SEMANTIC_SIMILARITY"
        ) -> list[EmbeddingVector]:
            return []

    class _NoImageEmbedder:
        def is_configured(self) -> bool:
            return False

    svc = DepartmentIncidentMatchingService(
        repo=_StubRepo(),  # type: ignore[arg-type]
        embedder=_NoEmbedder(),  # type: ignore[arg-type]
        image_embedder=_NoImageEmbedder(),  # type: ignore[arg-type]
        settings=Settings(),
    )
    res = svc.find_related_incidents(
        AuthenticatedCitizen(user_id=officer_id, email="officer@example.com"),
        grievance_ref_or_id="LS-6000",
    )
    assert res.preserve_individual_references is True
    assert res.semantic_mode == "provider_unavailable"
    assert [s.target_tracking_ref for s in res.suggestions] == ["LS-6001", "LS-6002"]
    assert "temporal_proximity_24h" in res.suggestions[0].matched_signals
    assert "lexical_only_fallback" in res.suggestions[0].matched_signals

    # Verify B6 safe sample event shape carries no personal data
    b6_sample = CaseMetricsEvent(
        event_type="d2.day2.related_incidents.ranked",
        outcome=CaseEventOutcome.SUCCESS,
        trace_id="trace-d2-day2-001",
        latency_ms=42,
        safe_dimensions={"candidate_count": 3, "matched_count": 2},
    )
    dumped = json.dumps(b6_sample.model_dump(mode="json"))
    assert "email" not in dumped
    assert "citizen" not in dumped.lower()


def test_d2_day2_stopwords_naive_vs_aware_datetimes_tiebreak_and_idempotency_conflict() -> None:
    import pytest
    from fastapi import HTTPException

    client, actor_id = _make_client()
    dept_id = uuid.uuid4()
    jur_id = uuid.uuid4()
    aware_now = datetime.now(UTC)
    naive_now = aware_now.replace(tzinfo=None)

    staff_rows = [
        (uuid.uuid4(), "officer", dept_id, "D002", "Water Supply", jur_id, "Nanded", True)
    ]
    g_rows = [
        ("src-sw", "LS-8000", "cit-1", dept_id, jur_id, False, actor_id),
        ("cand-boilerplate", "LS-8001", "cit-2", dept_id, jur_id, False, actor_id),
        ("cand-b", "LS-8003", "cit-3", dept_id, jur_id, False, actor_id),
        ("cand-a", "LS-8002", "cit-4", dept_id, jur_id, False, actor_id),
    ]

    with patch(
        "app.features.ai_case.related_incidents_service.open_rls_transaction",
        lambda _u, settings=None: contextlib.nullcontext(_FakeRlsCursorConn(staff_rows, g_rows)),
    ):
        resp = client.post(
            "/api/v1/ai/case/related-incidents/detect",
            json={
                "source_grievance_id": "src-sw",
                "source_citizen_user_id": "cit-1",
                "category_id": "C003",
                "title": "Drinking water pipeline issue please help",
                "description": "Complaint please kindly resolve issue near Shivaji Nagar.",
                "broad_locality": "Shivaji Nagar",
                "created_at": aware_now.isoformat(),
                "candidates": [
                    {
                        # Only boilerplate stop-words overlap ("please", "help", "issue", "near")
                        "grievance_id": "cand-boilerplate",
                        "grievance_reference": "LS-8001",
                        "citizen_user_id": "cit-2",
                        "category_id": "C003",
                        "title": "Streetlight bulb fuse issue please help",
                        "description": "Complaint please kindly report issue near Shivaji Nagar.",
                        "broad_locality": "Shivaji Nagar",
                        "created_at": naive_now.isoformat(),
                    },
                    {
                        "grievance_id": "cand-b",
                        "grievance_reference": "LS-8003",
                        "citizen_user_id": "cit-3",
                        "category_id": "C003",
                        "title": "Drinking water pipeline burst issue",
                        "description": "Water pipeline burst near Shivaji Nagar school.",
                        "broad_locality": "Shivaji Nagar",
                        "created_at": naive_now.isoformat(),
                    },
                    {
                        "grievance_id": "cand-a",
                        "grievance_reference": "LS-8002",
                        "citizen_user_id": "cit-4",
                        "category_id": "C003",
                        "title": "Drinking water pipeline burst issue",
                        "description": "Water pipeline burst near Shivaji Nagar school.",
                        "broad_locality": "Shivaji Nagar",
                        "created_at": naive_now.isoformat(),
                    },
                ],
            },
        )
    assert resp.status_code == 200
    data = resp.json()
    refs = [s["target_reference"] for s in data["suggestions"]]
    assert "LS-8001" not in refs
    # Deterministic tie-break puts LS-8002 before LS-8003
    assert refs == ["LS-8002", "LS-8003"]
    assert "temporal_proximity_24h" in data["suggestions"][0]["matched_signals"]

    # Check Idempotency-Key conflict (409) when different payload reuses same key
    class _ConflictConn:
        def execute(self, sql: str, _params=None):
            if "FROM app.grievance_intake_idempotency" in sql:
                class _Row:
                    def fetchone(self):
                        return ("different-sha256-hash", uuid.uuid4(), "LS-2026-FIRST")

                return _Row()
            return None

    from app.services.grievance_intake_service import lookup_intake_idempotency

    with pytest.raises(HTTPException) as exc_info:
        lookup_intake_idempotency(
            _ConflictConn(),  # type: ignore[arg-type]
            actor_user_id=actor_id,
            idempotency_key="d2-conflict-key",
            payload_sha256="new-sha256-hash",
        )
    assert exc_info.value.status_code == 409
