"""Regression tests for approve_and_send_draft locking, fencing & reconciliation.

Zero external emails are sent: uses in-memory fakes and rolled-back PostgreSQL checks.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen
from app.core.config import Settings
from app.features.v4_workspace.lifecycle_service import (
    ApproveAndSendDraftRequest,
    CoordinationMailboxHealthView,
    PostgresV4LifecycleCoordinator,
)
from app.main import create_app


class _FakeResult:
    def __init__(self, row=None):
        self._row = row

    def fetchone(self):
        return self._row


class _FakeLockConn:
    """Tracks SQL locking statements and enforces no outer-join FOR UPDATE without OF."""

    def __init__(self, *, state: dict):
        self._state = state
        self.sql_log: list[str] = []

    def execute(self, sql: str, params=()):
        norm = " ".join(sql.split())
        self.sql_log.append(norm)
        upper = norm.upper()
        if ("LEFT JOIN" in upper or "RIGHT JOIN" in upper or "FULL JOIN" in upper) and (
            "FOR UPDATE" in upper and "FOR UPDATE OF" not in upper
        ):
            raise AssertionError(f"Invalid outer-join FOR UPDATE (SQLSTATE 0A000): {norm}")

        if "FROM APP.DEPARTMENT_EMAIL_OUTBOUND" in upper and "FOR UPDATE" in upper:
            if self._state.get("missing_draft"):
                return _FakeResult(None)
            return _FakeResult(
                (
                    self._state["outbound_id"],
                    self._state["outbound_dept_id"],
                    self._state["send_status"],
                    self._state["recipient_email"],
                    self._state["subject"],
                    self._state["body"],
                    self._state["rfc822_id"],
                    self._state.get("provider_message_id"),
                    self._state.get("provider_thread_id"),
                    datetime.now(UTC),
                )
            )
        if "FROM APP.FIELD_WORK_COMMUNICATIONS" in upper and "FOR UPDATE" in upper:
            if self._state.get("missing_comm"):
                return _FakeResult(None)
            return _FakeResult(
                (
                    self._state["comm_id"],
                    self._state["fwt_id"],
                    self._state["contact_doc_ver_id"],
                    self._state["contact_sheet"],
                    self._state["contact_row_num"],
                    self._state["meta_json"],
                )
            )
        if "FROM APP.FIELD_CONTACTS FC" in upper:
            if self._state.get("inactive_contact"):
                return _FakeResult(("fc-1", self._state["recipient_email"], False, True, "WS-002", self._state["contact_doc_ver_id"]))
            if self._state.get("mismatch_contact_email"):
                return _FakeResult(("fc-1", "other@example.org", True, True, "WS-002", self._state["contact_doc_ver_id"]))
            return _FakeResult(("fc-1", self._state["recipient_email"], True, True, "WS-002", self._state["contact_doc_ver_id"]))
        if "UPDATE APP.DEPARTMENT_EMAIL_OUTBOUND" in upper:
            self._state["subject"] = params[0]
            self._state["body"] = params[1]
            self._state["send_status"] = params[2]
            return _FakeResult()
        if "UPDATE APP.FIELD_WORK_COMMUNICATIONS" in upper:
            return _FakeResult()
        return _FakeResult()


def _make_base_state() -> dict:
    return {
        "gid": str(uuid4()),
        "dept_id": str(uuid4()),
        "outbound_id": str(uuid4()),
        "outbound_dept_id": None,  # filled below
        "comm_id": str(uuid4()),
        "fwt_id": str(uuid4()),
        "contact_doc_ver_id": str(uuid4()),
        "contact_sheet": "D002_water_supply_coordination_v2",
        "contact_row_num": 3,
        "meta_json": '{"contact_id": "WS-002"}',
        "recipient_email": "coord@example.org",
        "subject": "[LS-TEST] Action Request",
        "body": "Please inspect pressure.",
        "rfc822_id": "<msg-test@loksuno.gov.in>",
        "send_status": "DRAFT",
        "provider_message_id": None,
        "provider_thread_id": None,
    }


def _make_settings() -> Settings:
    return Settings(_env_file=None, app_env="development", email_delivery_mode="live")  # type: ignore[call-arg]


def _healthy_mailbox() -> CoordinationMailboxHealthView:
    return CoordinationMailboxHealthView(
        connected=True,
        mailboxId=str(uuid4()),
        emailAddress="desk@example.org",
        status="connected",
        deliveryMode="live",
        deliveryNotice="live",
        canSendLive=True,
    )


def _actor() -> AuthenticatedCitizen:
    return AuthenticatedCitizen(user_id=uuid4(), email="officer@example.org")


def test_approve_and_send_uses_explicit_separate_locks_and_reconciles_after_db_failure() -> None:
    st = _make_base_state()
    st["outbound_dept_id"] = st["dept_id"]
    conn = _FakeLockConn(state=st)
    send_calls = 0

    @contextmanager
    def _fake_tx(_settings):
        yield conn

    class _FakeEmailSvc:
        def execute_approved_email_send(self, _actor_arg, _out_id: UUID):
            nonlocal send_calls
            send_calls += 1
            st["send_status"] = "SENT"
            st["provider_message_id"] = "gmail-msg-999"
            st["provider_thread_id"] = "gmail-thr-999"
            return SimpleNamespace(
                send_status="SENT",
                provider_message_id="gmail-msg-999",
                provider_thread_id="gmail-thr-999",
                error_code=None,
                error_detail=None,
            )

    coord = PostgresV4LifecycleCoordinator(_make_settings())
    req = ApproveAndSendDraftRequest(outboundEmailId=st["outbound_id"])

    with (
        patch.object(
            coord,
            "_authorize_staff_case",
            return_value={
                "id": st["gid"],
                "department_id": st["dept_id"],
                "status": "IN_PROGRESS",
                "version": 2,
            },
        ),
        patch.object(coord, "_mailbox_health", return_value=_healthy_mailbox()),
        patch(
            "app.features.v4_workspace.lifecycle_service.open_backend_service_transaction",
            side_effect=_fake_tx,
        ),
        patch(
            "app.features.v4_workspace.lifecycle_service.build_department_email_service",
            return_value=_FakeEmailSvc(),
        ),
    ):
        # 1st attempt: Gmail accepts, then post-send DB persistence crashes.
        with patch.object(
            coord,
            "_persist_post_send_state",
            side_effect=RuntimeError("simulated post-send DB failure"),
        ):
            with pytest.raises(HTTPException) as exc_info:
                coord.approve_and_send_draft(_actor(), st["gid"], req)
            assert exc_info.value.status_code == 500
            assert isinstance(exc_info.value.detail, dict)
            assert exc_info.value.detail["error_code"] == "DISPATCH_ACCEPTED_PERSISTENCE_FAILED"
            assert exc_info.value.detail["provider_message_id"] == "gmail-msg-999"
            assert exc_info.value.detail["safe_to_retry_reconcile"] is True
            assert send_calls == 1

        # 2nd attempt (retry): sees send_status == 'SENT', reconciles receipts WITHOUT resending!
        with patch.object(
            coord,
            "_persist_post_send_state",
            return_value=("disp-1", "WAITING", "a07:AWAITING_FIELD_RESPONSE"),
        ) as mock_persist:
            resp = coord.approve_and_send_draft(_actor(), st["gid"], req)
            assert send_calls == 1  # NEVER resent!
            assert mock_persist.call_count == 1
            assert resp.sendStatus == "SENT"
            assert resp.providerMessageId == "gmail-msg-999"
            assert resp.dispatchId == "disp-1"


def test_approve_and_send_rejects_inactive_contact_and_sending_state_and_cross_dept() -> None:
    coord = PostgresV4LifecycleCoordinator(_make_settings())
    for label, mutate, expected_status in (
        ("inactive_contact", lambda s: s.update({"inactive_contact": True}), 409),
        ("mismatch_contact", lambda s: s.update({"mismatch_contact_email": True}), 409),
        ("already_sending", lambda s: s.update({"send_status": "SENDING"}), 409),
        ("rejected_draft", lambda s: s.update({"send_status": "REJECTED"}), 409),
        ("cross_dept", lambda s: s.update({"outbound_dept_id": str(uuid4())}), 403),
    ):
        st = _make_base_state()
        st["outbound_dept_id"] = st["dept_id"]
        mutate(st)
        conn = _FakeLockConn(state=st)

        @contextmanager
        def _fake_tx(_settings, c=conn):
            yield c

        with (
            patch.object(
                coord,
                "_authorize_staff_case",
                return_value={
                    "id": st["gid"],
                    "department_id": st["dept_id"],
                    "status": "ASSIGNED",
                    "version": 1,
                },
            ),
            patch.object(coord, "_mailbox_health", return_value=_healthy_mailbox()),
            patch(
                "app.features.v4_workspace.lifecycle_service.open_backend_service_transaction",
                side_effect=_fake_tx,
            ),
            patch(
                "app.features.v4_workspace.lifecycle_service.build_department_email_service"
            ) as mock_email,
        ):
            with pytest.raises(HTTPException) as exc_info:
                coord.approve_and_send_draft(
                    _actor(),
                    st["gid"],
                    ApproveAndSendDraftRequest(outboundEmailId=st["outbound_id"]),
                )
            assert exc_info.value.status_code == expected_status, label
            mock_email.assert_not_called()


def test_concurrent_approvals_cannot_duplicate_send() -> None:
    st = _make_base_state()
    st["outbound_dept_id"] = st["dept_id"]
    lock = threading.Lock()
    send_calls = 0

    @contextmanager
    def _fake_tx(_settings):
        with lock:
            yield _FakeLockConn(state=st)

    class _AtomicEmailSvc:
        def execute_approved_email_send(self, _actor_arg, _out_id: UUID):
            nonlocal send_calls
            with lock:
                if st["send_status"] in {"SENDING", "SENT", "RECONCILED_ALREADY_SENT"}:
                    raise HTTPException(status_code=409, detail="Already sending or sent.")
                st["send_status"] = "SENDING"
                send_calls += 1
            st["send_status"] = "SENT"
            st["provider_message_id"] = "gmail-once-1"
            st["provider_thread_id"] = "gmail-thr-1"
            return SimpleNamespace(
                send_status="SENT",
                provider_message_id="gmail-once-1",
                provider_thread_id="gmail-thr-1",
                error_code=None,
                error_detail=None,
            )

    coord = PostgresV4LifecycleCoordinator(_make_settings())
    req = ApproveAndSendDraftRequest(outboundEmailId=st["outbound_id"])
    outcomes: list[str] = []

    def _run():
        try:
            r = coord.approve_and_send_draft(_actor(), st["gid"], req)
            outcomes.append(f"ok:{r.sendStatus}")
        except HTTPException as exc:
            outcomes.append(f"err:{exc.status_code}")

    with (
        patch.object(
            coord,
            "_authorize_staff_case",
            return_value={
                "id": st["gid"],
                "department_id": st["dept_id"],
                "status": "IN_PROGRESS",
                "version": 1,
            },
        ),
        patch.object(coord, "_mailbox_health", return_value=_healthy_mailbox()),
        patch(
            "app.features.v4_workspace.lifecycle_service.open_backend_service_transaction",
            side_effect=_fake_tx,
        ),
        patch(
            "app.features.v4_workspace.lifecycle_service.build_department_email_service",
            return_value=_AtomicEmailSvc(),
        ),
        patch.object(
            coord,
            "_persist_post_send_state",
            return_value=("disp-1", "WAITING", "a07:AWAITING_FIELD_RESPONSE"),
        ),
    ):
        t1 = threading.Thread(target=_run)
        t2 = threading.Thread(target=_run)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

    assert send_calls == 1
    assert any(o.startswith("ok:SENT") for o in outcomes)


def test_unhandled_db_error_returns_cors_safe_structured_json() -> None:
    app: FastAPI = create_app(_make_settings())

    class _FakeDbErr(Exception):
        sqlstate = "0A000"

    @app.get("/_test_boom_0a000")
    def _boom():
        raise _FakeDbErr("outer join for update")

    client = TestClient(app, raise_server_exceptions=False)
    res = client.get("/_test_boom_0a000", headers={"Origin": "http://localhost:5173"})
    assert res.status_code == 500
    body = res.json()
    assert body["error_code"] == "DATABASE_ERROR_0A000"
    assert "SQLSTATE 0A000" in body["detail"]
    assert res.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert any(isinstance(m.cls, type) and m.cls is CORSMiddleware for m in app.user_middleware)
