"""Regression tests for thread-scoped reply sync, AI reply assessment & idempotency."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from app.core.config import Settings
from app.features.department_ai.model_client import ModelRuntimeError, ModelTurnResponse
from app.features.v4_workspace.reply_lifecycle import (
    assess_inbound_reply_with_model,
    correlate_and_process_mailbox_replies,
    map_category_to_v4,
    strip_quoted_reply_text,
)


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


def test_completion_claim_without_proof_is_downgraded_to_missing_evidence() -> None:
    model = _StubModel(
        {
            "category": "claimed_completion",
            "summary": "Contact stated the issue is solved because the operator returned.",
            "eta_hint": None,
            "claims_completion": True,
            "requests_clarification": False,
            "recommended_next_action": "Request pressure proof before resolving.",
            "confidence": 0.94,
        }
    )
    res = assess_inbound_reply_with_model(
        subject="Re: [LS-2026-TEST] Low water pressure",
        body_text="Solved. Operator was ill.\n\nOn Sun wrote:\n> old text",
        case_title="Low water pressure",
        tracking_ref="LS-2026-TEST",
        department_code="D002",
        valid_attachment_count=0,
        settings=_settings(),
        model_transport=model,
    )
    assert model.calls == 1
    assert res.assessment_source == "department_ai_model"
    assert res.claims_completion is True
    assert res.has_completion_proof is False
    assert res.category == "missing_evidence"
    assert map_category_to_v4(res.category) == "blocked"
    assert "proof" in res.summary.lower()


def test_acknowledgment_is_never_completion_and_model_outage_is_honest() -> None:
    ack_model = _StubModel(
        {
            "category": "acknowledgment",
            "summary": "Received; inspection team scheduled tomorrow.",
            "eta_hint": "tomorrow",
            "claims_completion": False,
            "requests_clarification": False,
            "recommended_next_action": "Await field update.",
            "confidence": 0.89,
        }
    )
    ack = assess_inbound_reply_with_model(
        subject="Re: [LS-1]",
        body_text="Received. Will inspect tomorrow.",
        case_title="Low pressure",
        tracking_ref="LS-1",
        department_code="D002",
        valid_attachment_count=0,
        settings=_settings(),
        model_transport=ack_model,
    )
    assert ack.category == "acknowledgment"
    assert ack.claims_completion is False
    assert ack.has_completion_proof is False
    assert ack.eta_hint == "tomorrow"

    down = assess_inbound_reply_with_model(
        subject="Re: [LS-1]",
        body_text="Solved.",
        case_title="Low pressure",
        tracking_ref="LS-1",
        department_code="D002",
        valid_attachment_count=0,
        settings=_settings(),
        model_transport=_StubModel(ModelRuntimeError("PROVIDER_UNAVAILABLE", "down")),
    )
    assert down.assessment_source == "model_unavailable_pending_review"
    assert down.claims_completion is False
    assert down.category == "unrelated"


def test_staged_reply_correlates_by_thread_even_when_in_reply_to_differs_and_dedups() -> None:
    mb_id = str(uuid4())
    dept_id = str(uuid4())
    gid = str(uuid4())
    fwt_id = str(uuid4())
    disp_id = str(uuid4())
    intake_id = str(uuid4())

    state: dict = {"comms": {}, "waits_woken": 0, "events": set(), "thread_cursor": "a07:AWAITING_FIELD_RESPONSE"}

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
                        )
                    ]
                )
            if "FROM APP.DEPARTMENT_EMAIL_INTAKE_ITEMS" in u:
                return _FakeRes(
                    [
                        (
                            intake_id,
                            "msg-reply-1",
                            "thr-abc",
                            "<reply@mail.gmail.com>",
                            "<gmail-rewritten-different-id@mail.gmail.com>",  # differs!
                            "coord@example.org",
                            "Re: [LS-2026-TEST]",
                            "Solved. Operator returned.",
                            False,
                            False,
                            datetime.now(UTC),
                        )
                    ]
                )
            if "FROM APP.FIELD_WORK_COMMUNICATIONS" in u and "IDEMPOTENCY_KEY = ANY" in u:
                return _FakeRes(list(state["comms"].values()))
            if "FROM APP.DEPARTMENT_EMAIL_INTAKE_ATTACHMENTS" in u:
                return _FakeRes([])
            if "INSERT INTO APP.FIELD_WORK_COMMUNICATIONS" in u:
                idem = params[13]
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
                return _FakeRes([(str(uuid4()), 1, state["thread_cursor"], "{}")])
            if "UPDATE APP.V4_WORKFLOW_THREADS" in u:
                state["thread_cursor"] = params[0]
                return _FakeRes([])
            return _FakeRes([])

    @contextmanager
    def _fake_tx(_cfg):
        yield _FakeConn()

    model = _StubModel(
        {
            "category": "claimed_completion",
            "summary": "Operator returned and issue claimed solved.",
            "eta_hint": None,
            "claims_completion": True,
            "requests_clarification": False,
            "recommended_next_action": "Verify before resolving.",
            "confidence": 0.92,
        }
    )
    with patch(
        "app.features.v4_workspace.reply_lifecycle.open_backend_service_transaction",
        side_effect=_fake_tx,
    ):
        # 1st run: even with fetch_from_gmail=False, processes staged reply & wakes once!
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

        # 2nd run (duplicate poll): zero duplicate rows, zero extra wakes or LLM calls!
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
        assert r2.deduplicated == 1
        assert r2.woken_threads == 0
        assert state["waits_woken"] == 1
        assert model.calls == 1
