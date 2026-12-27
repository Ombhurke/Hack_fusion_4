"""Regression tests for thread-scoped reply sync, safe attachment ingestion & category-aware rubrics."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from app.core.config import Settings
from app.features.department_ai.email_attachment_ingest import (
    fetch_validate_and_store_single_attachment,
)
from app.features.department_ai.gmail_client import EmailError, GmailAttachmentMeta
from app.features.department_ai.model_client import ModelRuntimeError, ModelTurnResponse
from app.features.v4_workspace.reply_lifecycle import (
    AttachmentEvidenceDetail,
    assess_inbound_reply_with_model,
    correlate_and_process_mailbox_replies,
    map_category_to_v4,
    resolve_case_evidence_policy,
    strip_quoted_reply_text,
)

_ALLOWED_DB_ATT_STATUSES = {"VALIDATED", "REJECTED", "FAILED_FETCH", "FAILED_UPLOAD"}


class _StubModel:
    def __init__(self, payload: dict | Exception):
        self._payload = payload
        self.calls = 0

    def complete_turn(self, **_kwargs):
        self.calls += 1
        if isinstance(self._payload, Exception):
            raise self._payload
        return ModelTurnResponse(text=json.dumps(self._payload))


def _settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        app_env="development",
        llm_provider="gemini",
        gemini_api_key="test-key",
        mailbox_poll_interval_seconds=60.0,
    )


def test_strip_quoted_reply_text_extracts_new_reply_only() -> None:
    raw = (
        "Solved.\r\nThe issue occurred because the valve operator was ill.\r\n\r\n"
        "On Sun, 27 Dec 2026 at 01:55, <desk@example.org> wrote:\r\n"
        "> Dear Aditya Pawar,\r\n> Please inspect."
    )
    cleaned = strip_quoted_reply_text(raw)
    assert cleaned.startswith("Solved.")
    assert "On Sun, 27 Dec" not in cleaned
    assert "Dear Aditya Pawar" not in cleaned


def test_attachment_ingest_never_emits_invalid_status_and_preserves_failures() -> None:
    class _FailFetchGmail:
        def get_attachment(self, **_kwargs):
            raise EmailError("provider_unavailable", "timeout")

    out_fetch = fetch_validate_and_store_single_attachment(
        att=GmailAttachmentMeta(
            provider_attachment_id="att-1",
            filename="report.pdf",
            declared_mime_type="application/pdf",
            size_bytes=512,
        ),
        provider_message_id="msg-1",
        department_id=uuid4(),
        gmail=_FailFetchGmail(),  # type: ignore[arg-type]
        access_token="tok",
        storage_gateway=None,
        settings=_settings(),
    )
    assert out_fetch["validation_status"] == "FAILED_FETCH"
    assert out_fetch["validation_status"] in _ALLOWED_DB_ATT_STATUSES

    # Bad magic bytes disguised as JPEG must be REJECTED, never VALIDATED
    out_bad = fetch_validate_and_store_single_attachment(
        att=GmailAttachmentMeta(
            provider_attachment_id="att-2",
            filename="fake.jpg",
            declared_mime_type="image/jpeg",
            size_bytes=16,
            inline_bytes=b"not-a-real-jpeg!",
        ),
        provider_message_id="msg-1",
        department_id=uuid4(),
        gmail=_FailFetchGmail(),  # type: ignore[arg-type]
        access_token="tok",
        storage_gateway=None,
        settings=_settings(),
    )
    assert out_bad["validation_status"] == "REJECTED"
    assert out_bad["validation_status"] in _ALLOWED_DB_ATT_STATUSES


def test_category_aware_rubric_water_pressure_vs_physical_repair() -> None:
    water_policy = resolve_case_evidence_policy(
        department_code="D002",
        category_id="C004",
        subcategory="Irregular water supply",
        case_title="Very low water pressure in Dharampeth",
    )
    assert water_policy.photo_required is False
    assert water_policy.rubric_version == "water-rubric-v1.0.0"

    road_policy = resolve_case_evidence_policy(
        department_code="D001",
        category_id="C001",
        subcategory="Pothole",
        case_title="Deep pothole on Station Road",
    )
    assert road_policy.photo_required is True
    assert road_policy.rubric_version == "roads-rubric-v1.0.0"

    leak_policy = resolve_case_evidence_policy(
        department_code="D002",
        category_id="C005",
        subcategory="Pipeline leakage",
        case_title="Burst water pipeline leakage in Nandanvan",
    )
    assert leak_policy.photo_required is True

    claim_payload = {
        "category": "claimed_completion",
        "summary": "Contact stated the issue is solved.",
        "eta_hint": None,
        "claims_completion": True,
        "has_substantive_findings": False,
        "requests_clarification": False,
        "recommended_next_action": "Verify before closing.",
        "confidence": 0.94,
    }

    # 1. Bare text-only claim on D002 low pressure -> missing_evidence (pressure/inspection/citizen guidance)
    bare = assess_inbound_reply_with_model(
        subject="Re: [LS-1]",
        body_text="Solved.",
        case_title="Very low water pressure",
        tracking_ref="LS-1",
        department_code="D002",
        evidence_policy=water_policy,
        settings=_settings(),
        model_transport=_StubModel(claim_payload),
    )
    assert bare.category == "missing_evidence"
    assert bare.evidence_adequacy == "text_only_claim"
    assert bare.has_completion_proof is False
    assert "pressure" in bare.summary.lower() or "inspection" in bare.summary.lower()

    # 2. Validated PDF document (no photo!) on D002 low pressure -> claimed_completion (ready to verify!)
    doc_att = [
        AttachmentEvidenceDetail(
            filename="pressure_log.pdf",
            mime_type="application/pdf",
            size_bytes=4096,
            validation_status="VALIDATED",
            evidence_kind="document",
            sha256_prefix="abcdef123456",
        )
    ]
    water_doc = assess_inbound_reply_with_model(
        subject="Re: [LS-1]",
        body_text="Valve balanced and pressure restored.",
        case_title="Very low water pressure",
        tracking_ref="LS-1",
        department_code="D002",
        attachment_details=doc_att,
        evidence_policy=water_policy,
        settings=_settings(),
        model_transport=_StubModel(claim_payload),
    )
    assert water_doc.category == "claimed_completion"
    assert water_doc.has_completion_proof is True
    assert water_doc.evidence_adequacy == "document"

    # 3. Document-only PDF on D001 pothole (photo_required=True) -> STILL missing_evidence!
    road_doc = assess_inbound_reply_with_model(
        subject="Re: [LS-2]",
        body_text="Pothole patched.",
        case_title="Deep pothole",
        tracking_ref="LS-2",
        department_code="D001",
        attachment_details=doc_att,
        evidence_policy=road_policy,
        settings=_settings(),
        model_transport=_StubModel(claim_payload),
    )
    assert road_doc.category == "missing_evidence"
    assert road_doc.has_completion_proof is False
    assert map_category_to_v4(road_doc.category) == "blocked"


def test_acknowledgment_is_never_completion_and_model_outage_is_honest() -> None:
    ack = assess_inbound_reply_with_model(
        subject="Re: [LS-1]",
        body_text="Received. Will inspect tomorrow.",
        case_title="Low pressure",
        tracking_ref="LS-1",
        department_code="D002",
        settings=_settings(),
        model_transport=_StubModel(
            {
                "category": "acknowledgment",
                "summary": "Received; inspection team scheduled tomorrow.",
                "eta_hint": "tomorrow",
                "claims_completion": False,
                "has_substantive_findings": False,
                "requests_clarification": False,
                "recommended_next_action": "Await field update.",
                "confidence": 0.89,
            }
        ),
    )
    assert ack.category == "acknowledgment"
    assert ack.claims_completion is False
    assert ack.has_completion_proof is False

    down = assess_inbound_reply_with_model(
        subject="Re: [LS-1]",
        body_text="Solved.",
        case_title="Low pressure",
        tracking_ref="LS-1",
        department_code="D002",
        settings=_settings(),
        model_transport=_StubModel(ModelRuntimeError("PROVIDER_UNAVAILABLE", "down")),
    )
    assert down.assessment_source == "model_unavailable_pending_review"
    assert down.claims_completion is False
    assert down.category == "unrelated"

    # Every possible category maps to a DB CHECK-valid field_work_communications.interpretation
    from app.features.v4_workspace.reply_lifecycle import (
        _ALLOWED_CATEGORIES,
        _parse_model_json_lenient,
        map_category_to_comm_interpretation,
    )

    valid_db_interps = {
        "acknowledgment",
        "work_in_progress",
        "clarification_requested",
        "claimed_completion",
        "missing_evidence",
        "unsuccessful_repair",
        "auto_reply_ignored",
        "spoofed_or_ambiguous",
    }
    for cat in _ALLOWED_CATEGORIES:
        assert map_category_to_comm_interpretation(cat) in valid_db_interps

    # Lenient parser tolerates unescaped newline inside JSON string value
    parsed = _parse_model_json_lenient('{"summary": "Line 1\nLine 2", "claims_completion": true}')
    assert parsed["claims_completion"] is True


def test_staged_reply_correlates_by_thread_even_when_in_reply_to_differs_and_dedups() -> None:
    mb_id = str(uuid4())
    dept_id = str(uuid4())
    gid = str(uuid4())
    fwt_id = str(uuid4())
    disp_id = str(uuid4())
    intake_id = str(uuid4())

    state: dict = {
        "comms": {},
        "waits_woken": 0,
        "events": set(),
        "thread_cursor": "a07:AWAITING_FIELD_RESPONSE",
    }

    class _FakeRes:
        def __init__(self, rows=None):
            self._rows = rows or []

        def fetchall(self):
            return self._rows

        def fetchone(self):
            return self._rows[0] if self._rows else None

    class _FakeConn:
        def execute(self, sql: str, params=()):
            u = " ".join(sql.split()).upper()
            if "FROM APP.FIELD_WORK_COMMUNICATIONS C" in u and "OUTBOUND" in u:
                return _FakeRes(
                    [
                        (
                            fwt_id,
                            gid,
                            "coord@example.org",
                            "<our-generated-rfc822@loksuno.gov.in>",
                            "thr-abc",
                            disp_id,
                            "wo-1",
                            "WS-002",
                            "Low water pressure",
                            "LS-2026-TEST",
                            "C004",
                            "Irregular water supply",
                            "Human confirmation required.",
                            "[LS-2026-TEST] Water Supply Action Request",
                            "Please inspect low water pressure and share ETA.",
                            1,
                            1,
                            False,
                            None,
                        )
                    ]
                )
            if "FROM APP.DEPARTMENT_EMAIL_INTAKE_ITEMS" in u:
                if state.get("intake_evaluated"):
                    return _FakeRes([])
                return _FakeRes(
                    [
                        (
                            intake_id,
                            "msg-reply-1",
                            "thr-abc",
                            "<reply@mail.gmail.com>",
                            "<gmail-rewritten-different-id@mail.gmail.com>",
                            "coord@example.org",
                            "Re: [LS-2026-TEST]",
                            "Solved. Pressure restored.",
                            False,
                            False,
                            datetime.now(UTC),
                        )
                    ]
                )
            if "UPDATE APP.DEPARTMENT_EMAIL_INTAKE_ITEMS" in u:
                state["intake_evaluated"] = True
                return _FakeRes([])
            if "FROM APP.FIELD_WORK_COMMUNICATIONS" in u and "IDEMPOTENCY_KEY = ANY" in u:
                return _FakeRes(list(state["comms"].values()))
            if "FROM APP.DEPARTMENT_EMAIL_INTAKE_ATTACHMENTS" in u:
                return _FakeRes([])
            if "FROM APP.V4_CONSULTATION_CYCLES" in u:
                return _FakeRes([])
            if "FROM APP.GRIEVANCES" in u and "FOR UPDATE" in u:
                return _FakeRes([("IN_PROGRESS",)])
            if "FROM APP.V4_DISPATCH_RECORDS" in u and "FOR UPDATE" in u:
                return _FakeRes([(disp_id, 1, 1, False, "SENT", "WS-002", None)])
            if "FROM APP.V4_WORK_ORDER_TASKS" in u and "FOR UPDATE" in u:
                return _FakeRes([(str(uuid4()), "DISPATCHED", 1, "WS-002")])
            if "FROM APP.V4_WORK_ORDER_TASKS" in u:
                return _FakeRes([(gid, "wo-1", 1)])
            if "INSERT INTO APP.FIELD_WORK_COMMUNICATIONS" in u:
                idem = params[14]
                if idem in state["comms"]:
                    return _FakeRes([])
                cid = str(uuid4())
                state["comms"][idem] = (cid, idem, params[11])
                return _FakeRes([(cid,)])
            if "INSERT INTO APP.V4_EVENT_INBOX" in u:
                state["events"].add(params[0])
                return _FakeRes([])
            if "UPDATE APP.V4_WORKFLOW_WAITS" in u:
                state["waits_woken"] += 1
                return _FakeRes([])
            if "FROM APP.V4_WORKFLOW_THREADS" in u and "FOR UPDATE" in u:
                return _FakeRes([(str(uuid4()), 1, 1, "WAITING", state["thread_cursor"], "{}")])
            if "FROM APP.V4_WORKFLOW_THREADS" in u:
                return _FakeRes([(gid, state["thread_cursor"], 1, 1, "WAITING")])
            if "UPDATE APP.V4_WORKFLOW_THREADS" in u:
                state["thread_cursor"] = params[0]
                return _FakeRes([(2,)])
            return _FakeRes([])

    @contextmanager
    def _fake_tx(_cfg):
        yield _FakeConn()

    model = _StubModel(
        {
            "category": "claimed_completion",
            "summary": "Claimed solved without supporting record.",
            "eta_hint": None,
            "claims_completion": True,
            "has_substantive_findings": False,
            "requests_clarification": False,
            "recommended_next_action": "Request inspection record or citizen confirmation.",
            "confidence": 0.92,
        }
    )
    with patch(
        "app.features.v4_workspace.reply_lifecycle.open_backend_service_transaction",
        side_effect=_fake_tx,
    ):
        r1 = correlate_and_process_mailbox_replies(
            mailbox_id=mb_id,
            department_id=dept_id,
            department_code="D002",
            mailbox_email="desk@example.org",
            settings=_settings(),
            fetch_from_gmail=False,
            model_transport=model,
        )
        assert r1.correlated == 1
        assert r1.woken_threads == 1
        assert state["thread_cursor"] == "a07:REPLY_CLAIMS_COMPLETION_NO_PROOF"
        assert state["waits_woken"] == 1

        # Duplicate poll: zero duplicate rows, zero extra wakes or LLM calls!
        r2 = correlate_and_process_mailbox_replies(
            mailbox_id=mb_id,
            department_id=dept_id,
            department_code="D002",
            mailbox_email="desk@example.org",
            settings=_settings(),
            fetch_from_gmail=False,
            model_transport=model,
        )
        assert r2.correlated == 0
        assert r2.woken_threads == 0
        assert state["waits_woken"] == 1
        assert model.calls == 1
