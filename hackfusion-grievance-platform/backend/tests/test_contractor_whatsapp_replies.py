"""Contractor ACCEPT/REJECT replies on WhatsApp update the matching assignment."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.core.config import Settings
from app.features.contractor_automation import service
from app.features.whatsapp import repository as wa_repo
from app.features.whatsapp.correlation import OpenContractorDispatch

PHONE = "+919876543210"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ACCEPT", "ACCEPT"),
        ("accept.", "ACCEPT"),
        ("Yes, LS-2026-AB12", "ACCEPT"),
        ("Reject", "REJECT"),
        ("No", "REJECT"),
        ("No, I reject this", "REJECT"),
        ("REJECT, I can't come", "REJECT"),
        ("I cannot do this", "REJECT"),
        ("START", "START_WORK"),
        ("I cannot accept", None),
        ("I do not accept", None),
        ("I can\u2019t accept", None),
        ("I will not reject", None),
        ("accept or reject?", None),
        ("no problem", None),
        ("not started, will start later", None),
        ("unacceptable", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_contractor_decision(text: str | None, expected: str | None) -> None:
    assert service.parse_contractor_decision(text) == expected


@pytest.mark.parametrize(
    ("text", "status", "case_status", "applied"),
    [
        ("ACCEPT", "PENDING_CONFIRMATION", "ASSIGNED", "ACCEPT"),
        ("REJECT", "PENDING_CONFIRMATION", "ASSIGNED", "REJECT"),
        ("START", "ACCEPTED", "ASSIGNED", "START_WORK"),
        ("ACCEPT", "ACCEPTED", "ASSIGNED", None),  # repeated reply
        ("REJECT", "ACCEPTED", "ASSIGNED", None),
        ("ACCEPT", "EXPIRED", "ASSIGNED", None),
        ("ACCEPT", "REASSIGNED", "ASSIGNED", None),
        ("ACCEPT", "PENDING_CONFIRMATION", "CLOSED", None),
        ("On my way", "PENDING_CONFIRMATION", "ASSIGNED", None),
    ],
)
def test_reply_is_logged_and_applied_only_when_allowed(
    monkeypatch: pytest.MonkeyPatch, text: str, status: str, case_status: str, applied: str | None
) -> None:
    log, apply = MagicMock(), MagicMock()
    monkeypatch.setattr(service, "_record_comm_log", log)
    monkeypatch.setattr(service, "_apply_contractor_decision_in_tx", apply)
    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = (uuid.uuid4(), status, case_status)
    result = service.record_whatsapp_reply_in_tx(
        conn,
        settings=MagicMock(),
        assignment_id=uuid.uuid4(),
        from_e164=PHONE,
        body_text=text,
        message_sid="wamid.IN",
        provider_name="meta_whatsapp",
    )
    assert log.call_count == 1
    assert result["decision"] == applied
    assert [c.kwargs["decision"] for c in apply.call_args_list] == ([applied] if applied else [])


class _InboundConn:
    def __init__(self, body: str, reply_to: str | None, statuses: dict[str, str]) -> None:
        self.body, self.reply_to, self.statuses = body, reply_to, statuses
        self.event_status: str | None = None

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> MagicMock:
        q = " ".join(sql.split())
        rows: list[tuple[Any, ...]] = []
        if "FROM app.twilio_webhook_events" in q:
            payload = {"body_text": self.body}
            rows = [("ev-1", PHONE, self.reply_to, 0, payload, None, "RECEIVED")]
        elif q.startswith("UPDATE app.twilio_webhook_events"):
            self.event_status = params[0]
        elif "FROM app.contractor_assignments" in q:
            rows = [(i, s) for i, s in self.statuses.items() if i in params[0]]
        elif "COALESCE(d.source_department_id" in q:
            rows = [(str(uuid.uuid4()), "D002", "C001", None, "Blocked drain", "ASSIGNED")]
        return MagicMock(
            fetchall=MagicMock(return_value=rows),
            fetchone=MagicMock(return_value=rows[0] if rows else None),
        )


def _run_inbound(
    monkeypatch: pytest.MonkeyPatch,
    *,
    body: str,
    statuses: dict[str, str],
    other_orders: tuple[str, ...] = (),
    reply_to: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    dispatches = [
        OpenContractorDispatch(
            case_id=str(uuid.uuid4()),
            tracking_ref=f"LS-2026-CASE{n}",
            work_order_task_id=order,
            epoch=1,
            case_version=1,
            outbound_message_sids=frozenset({f"wamid.OUT{n}"}),
            contact_e164=PHONE,
        )
        for n, order in enumerate((*statuses, *other_orders))
    ]
    recorded: list[str] = []
    conn = _InboundConn(body, reply_to, statuses)

    def _record(_conn: Any, *, assignment_id: uuid.UUID, body_text: str, **_kw: Any) -> dict:
        recorded.append(str(assignment_id))
        return {"decision": service.parse_contractor_decision(body_text)}

    @contextmanager
    def _open(*_a: object, **_k: object) -> Iterator[_InboundConn]:
        yield conn

    monkeypatch.setattr(service, "record_whatsapp_reply_in_tx", _record)
    monkeypatch.setattr(wa_repo, "open_backend_service_transaction", _open)
    monkeypatch.setattr(wa_repo, "_load_pending_verification_cycles", lambda *_a: [])
    monkeypatch.setattr(
        wa_repo, "_load_open_contractor_dispatches", lambda *_a: (dispatches, {})
    )
    settings = Settings(_env_file=None, whatsapp_provider="meta_cloud")  # type: ignore[call-arg]
    result = wa_repo.process_inbound_whatsapp_job(
        settings, message_sid="wamid.IN", transport=MagicMock(), use_model_assessment=False
    )
    result["event_status"] = conn.event_status
    return result, recorded


A, B = str(uuid.uuid4()), str(uuid.uuid4())


def test_meta_accept_reaches_the_only_assignment(monkeypatch: pytest.MonkeyPatch) -> None:
    statuses = {A: "PENDING_CONFIRMATION"}
    result, recorded = _run_inbound(monkeypatch, body="ACCEPT", statuses=statuses)
    assert recorded == [A]
    assert result["event_status"] == "PROCESSED"
    assert result["assignment_decision"] == "ACCEPT"


def test_bare_accept_goes_to_the_only_waiting_assignment(monkeypatch: pytest.MonkeyPatch) -> None:
    statuses = {A: "COMPLETED", B: "PENDING_CONFIRMATION"}
    assert _run_inbound(monkeypatch, body="ACCEPT", statuses=statuses)[1] == [B]


@pytest.mark.parametrize(
    ("statuses", "others"),
    [
        ({A: "PENDING_CONFIRMATION", B: "PENDING_CONFIRMATION"}, ()),
        ({A: "PENDING_CONFIRMATION"}, (str(uuid.uuid4()),)),
        ({A: "PENDING_CONFIRMATION"}, ("wo-1",)),
    ],
)
def test_unclear_accept_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, statuses: dict[str, str], others: tuple[str, ...]
) -> None:
    result, recorded = _run_inbound(
        monkeypatch, body="ACCEPT", statuses=statuses, other_orders=others
    )
    assert recorded == []
    assert result["outcome"] == "ambiguous_ask_ref"


def test_quoted_message_or_reference_picks_the_assignment(monkeypatch: pytest.MonkeyPatch) -> None:
    both = {A: "PENDING_CONFIRMATION", B: "PENDING_CONFIRMATION"}
    quoted = _run_inbound(monkeypatch, body="ACCEPT", statuses=both, reply_to="wamid.OUT1")
    assert quoted[1] == [B]
    assert _run_inbound(monkeypatch, body="ACCEPT LS-2026-CASE0", statuses=both)[1] == [A]


def test_other_work_orders_are_untouched(monkeypatch: pytest.MonkeyPatch) -> None:
    result, recorded = _run_inbound(monkeypatch, body="ACCEPT", statuses={}, other_orders=("wo-1",))
    assert recorded == []
    assert "assignment_decision" not in result
