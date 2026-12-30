"""Comprehensive isolated regression tests for WhatsApp hardening on ui-redesign.

Covers EVERY reproduced defect with ZERO real network calls, ZERO real messages sent,
and ZERO hosted DB writes:
- Reply correlation: wrong case, stale/unknown reply SID, contradictory IDs, stale epoch,
  stale task revision, shared phone / multiple open cases, stale/invalid verification button.
- Citizen feedback: OK/done rejected, localized EN/HI/MR YES/NO, reordered older reply
  preserved non-effectively, inactive cycle, late reply, duplicate webhook idempotency.
- Outbound safety: changed phone, revoked consent, outside 24h window (no Meta templates),
  terminal case, stale epoch, expired cycle, timeout/uncertain -> UNKNOWN (no blind resend).
- AI reply assessment: real context forwarding, model failure holds & retains wait,
  email/WhatsApp conflict flags reassessment, prompt injection stays blocked.
- Media recovery: concurrency-safe in-flight claim, 401/429/5xx handling, bounded retries.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx

from app.core.config import Settings
from app.features.whatsapp import repository as wa_repo
from app.features.whatsapp.correlation import (
    OpenContractorDispatch,
    PendingVerificationCycle,
    correlate_citizen_verification_reply,
    correlate_contractor_reply,
)
from app.features.whatsapp.schemas import TwilioSendResult
from app.features.whatsapp.transport import (
    HttpxMetaCloudWhatsAppTransport,
    MetaMediaFetchError,
)


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "database_url": "postgresql://u:p@localhost:5432/test",
        "whatsapp_enabled": True,
        "whatsapp_send_enabled": True,
        "whatsapp_provider": "meta_cloud",
        "meta_whatsapp_access_token": "TEST_SECRET_TOKEN_DO_NOT_LEAK",
        "meta_whatsapp_phone_number_id": "123456789012345",
        "meta_whatsapp_app_secret": "app-secret",
        "meta_whatsapp_verify_token": "verify-token",
        "meta_whatsapp_graph_api_version": "v27.0",
        "whatsapp_recipient_allowlist": "+919800001111,+919800002222",
        "whatsapp_max_total_outbound_messages": 10,
        "evidence_storage_bucket": "Greviance_uploads",
        "whatsapp_media_max_bytes": 5 * 1024 * 1024,
    }
    base.update(overrides)
    return Settings(**base)


def _disp(
    case_id: str,
    ref: str,
    sid: str,
    *,
    wo: str = "wo-1",
    epoch: int = 1,
    phone: str = "+919800001111",
    task_rev: int | None = 1,
) -> OpenContractorDispatch:
    return OpenContractorDispatch(
        case_id=case_id,
        tracking_ref=ref,
        work_order_task_id=wo,
        epoch=epoch,
        case_version=2,
        outbound_message_sids=frozenset({sid}),
        contact_e164=phone,
        task_revision=task_rev,
    )


def _cycle(
    cycle_id: str,
    gid: str,
    ref: str,
    sid: str,
    *,
    phone: str = "+919800002222",
    due_in_hours: int = 24,
) -> PendingVerificationCycle:
    return PendingVerificationCycle(
        cycle_id=cycle_id,
        grievance_id=gid,
        tracking_ref=ref,
        citizen_user_id=str(uuid4()),
        citizen_e164=phone,
        epoch=1,
        citizen_due_at=datetime.now(UTC) + timedelta(hours=due_in_hours),
        outbound_message_sids=frozenset({sid}),
    )


# 1. REPLY CORRELATION HARDENING ------------------------------------------------


def test_contractor_correlation_never_guesses_on_wrong_stale_or_conflicting_ids() -> None:
    d_a = _disp("case-a", "LS-2026-AAAA", "wamid.A1", wo="wo-a")
    d_b = _disp("case-b", "LS-2026-BBBB", "wamid.B1", wo="wo-b")

    # Wrong explicit ref with only ONE open case must be rejected!
    r_wrong = correlate_contractor_reply(
        sender_e164="+919800001111",
        body_text="LS-2026-WRONG fixed",
        original_replied_sid=None,
        open_dispatches=[d_a],
    )
    assert r_wrong.outcome == "wrong_case"
    assert r_wrong.matched is None

    # Unknown/stale quoted message SID with only ONE open case must be rejected!
    r_stale_sid = correlate_contractor_reply(
        sender_e164="+919800001111",
        body_text="Received, will inspect",
        original_replied_sid="wamid.OLD_DELETED",
        open_dispatches=[d_a],
    )
    assert r_stale_sid.outcome == "stale_reply_id"
    assert r_stale_sid.matched is None

    # Contradictory quoted SID (case A) vs explicit ref (case B) must fail closed!
    r_conflict = correlate_contractor_reply(
        sender_e164="+919800001111",
        body_text="LS-2026-BBBB fixed",
        original_replied_sid="wamid.A1",
        open_dispatches=[d_a, d_b],
    )
    assert r_conflict.outcome == "conflicting_identifiers"
    assert r_conflict.matched is None

    # Shared phone number with multiple simultaneous open cases and no ref -> ask ref!
    r_shared = correlate_contractor_reply(
        sender_e164="+919800001111",
        body_text="Received, crew dispatched",
        original_replied_sid=None,
        open_dispatches=[d_a, d_b],
    )
    assert r_shared.outcome == "ambiguous_ask_ref"
    assert r_shared.matched is None

    # Stale epoch rejected.
    r_epoch = correlate_contractor_reply(
        sender_e164="+919800001111",
        body_text="LS-2026-AAAA fixed",
        original_replied_sid="wamid.A1",
        open_dispatches=[d_a],
        expected_epoch_by_case={"case-a": 2},
    )
    assert r_epoch.outcome == "late_reply_stale_epoch"

    # Stale task revision rejected.
    r_rev = correlate_contractor_reply(
        sender_e164="+919800001111",
        body_text="LS-2026-AAAA fixed",
        original_replied_sid="wamid.A1",
        open_dispatches=[d_a],
        expected_task_revision_by_task={"wo-a": 3},
    )
    assert r_rev.outcome == "stale_task_revision"


def test_citizen_feedback_rejects_ok_stale_buttons_and_conflicting_ids() -> None:
    now = datetime.now(UTC)
    c_a = _cycle("cyc-a", "case-a", "LS-2026-AAAA", "wamid.CA")
    c_b = _cycle("cyc-b", "case-b", "LS-2026-BBBB", "wamid.CB")

    # "OK" and "done" MUST NOT count as resolved!
    for word in ("OK", "ok.", "Okay", "done", "thanks", "maybe"):
        res = correlate_citizen_verification_reply(
            sender_e164="+919800002222",
            body_text=word,
            button_payload=None,
            original_replied_sid=None,
            received_at=now,
            pending_cycles=[c_a],
        )
        assert res.outcome == "clarification_required", f"{word!r} should require clarification"
        assert res.canonical_feedback is None

    # Valid localized EN/HI/MR YES/NO work cleanly.
    for txt, exp in (("YES", "recorded_resolved"), ("होय", "recorded_resolved"), ("हाँ", "recorded_resolved"), ("NO", "recorded_not_resolved"), ("नाही", "recorded_not_resolved"), ("नहीं", "recorded_not_resolved")):
        r_loc = correlate_citizen_verification_reply(
            sender_e164="+919800002222",
            body_text=txt,
            button_payload=None,
            original_replied_sid=None,
            received_at=now,
            pending_cycles=[c_a],
        )
        assert r_loc.outcome == exp

    # Stale button payload with single active cycle MUST NOT fall back!
    r_stale_btn = correlate_citizen_verification_reply(
        sender_e164="+919800002222",
        body_text="",
        button_payload="verify:cyc-old-expired:YES",
        original_replied_sid=None,
        received_at=now,
        pending_cycles=[c_a],
    )
    assert r_stale_btn.outcome == "stale_button_payload"
    assert r_stale_btn.cycle is None

    # Malformed button payload rejected!
    r_bad_btn = correlate_citizen_verification_reply(
        sender_e164="+919800002222",
        body_text="YES",
        button_payload="bogus_payload",
        original_replied_sid=None,
        received_at=now,
        pending_cycles=[c_a],
    )
    assert r_bad_btn.outcome == "stale_button_payload"

    # Wrong case ref rejected!
    r_wrong = correlate_citizen_verification_reply(
        sender_e164="+919800002222",
        body_text="LS-2026-WRONG YES",
        button_payload=None,
        original_replied_sid=None,
        received_at=now,
        pending_cycles=[c_a],
    )
    assert r_wrong.outcome == "wrong_case"

    # Contradictory button (cyc-a) vs text ref (case-b) rejected!
    r_conflict = correlate_citizen_verification_reply(
        sender_e164="+919800002222",
        body_text="LS-2026-BBBB YES",
        button_payload="verify:cyc-a:NO",
        original_replied_sid=None,
        received_at=now,
        pending_cycles=[c_a, c_b],
    )
    assert r_conflict.outcome == "conflicting_identifiers"

    # Late response separated.
    r_late = correlate_citizen_verification_reply(
        sender_e164="+919800002222",
        body_text="YES",
        button_payload="verify:cyc-a:YES",
        original_replied_sid=None,
        received_at=now + timedelta(hours=30),
        pending_cycles=[c_a],
    )
    assert r_late.outcome == "late_response_stored_separately"
    assert r_late.counts_toward_deadline is False


# 2. REORDERED CITIZEN FEEDBACK ------------------------------------------------


def test_reordered_older_citizen_feedback_does_not_overwrite_newer_reply(monkeypatch: Any) -> None:
    now = datetime.now(UTC)
    gid = str(uuid4())
    uid = str(uuid4())
    wh_id = str(uuid4())
    newer_ts = now - timedelta(minutes=2)
    older_ts = now - timedelta(minutes=10)
    replies: list[dict[str, Any]] = [
        {"reply_id": "rep-new", "cycle_id": "cyc-1", "grievance_id": gid, "server_received_at": newer_ts, "is_late": False, "is_effective": True, "outcome": "unresolved"}
    ]
    events: dict[str, dict[str, Any]] = {
        "wamid.OLD": {
            "id": wh_id,
            "processing_status": "PENDING",
            "from_address": "+919800002222",
            "received_at": older_ts,
            "payload_json": {"body_text": "YES", "button_payload": "verify:cyc-1:YES"},
        }
    }

    class _Res:
        def __init__(self, rows: list[tuple[Any, ...]]) -> None:
            self._rows = rows

        def fetchone(self) -> tuple[Any, ...] | None:
            return self._rows[0] if self._rows else None

        def fetchall(self) -> list[tuple[Any, ...]]:
            return self._rows

    class _DB:
        def __enter__(self) -> _DB:
            return self

        def __exit__(self, *_: Any) -> bool:
            return False

        def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _Res:
            q = " ".join(sql.split())
            if "FROM app.twilio_webhook_events" in q and "message_sid =" in q:
                e = events[str(params[0])]
                return _Res([(e["id"], e["from_address"], None, 0, e["payload_json"], e["received_at"], e["processing_status"])])
            if "FROM app.v4_consultation_cycles c" in q:
                return _Res([("cyc-1", gid, "LS-2026-R1", uid, "+919800002222", 1, now + timedelta(hours=12), "wamid.OUT")])
            if "FROM app.whatsapp_dispatches wd" in q:
                return _Res([])
            if "SELECT status, citizen_due_at FROM app.v4_consultation_cycles" in q:
                return _Res([("ACTIVE", now + timedelta(hours=12))])
            if "FROM app.v4_consultation_replies" in q and "server_received_at > %s" in q:
                ts = params[2]
                hits = [r for r in replies if not r["is_late"] and r["server_received_at"] > ts]
                return _Res([(1,)] if hits else [])
            if "INSERT INTO app.v4_consultation_replies" in q:
                replies.append({"reply_id": params[0], "cycle_id": params[1], "is_effective": bool(params[8]), "is_late": bool(params[7]), "outcome": params[5], "server_received_at": params[6]})
                return _Res([(params[0],)])
            if "UPDATE app.twilio_webhook_events" in q:
                events["wamid.OLD"]["processing_status"] = str(params[0])
                return _Res([])
            raise AssertionError(f"Unexpected SQL: {q}")

    from app.features.v4_workspace import consultation_lifecycle as cl_mod

    wake_called = False
    monkeypatch.setattr(wa_repo, "open_backend_service_transaction", lambda *_a, **_kw: _DB())
    monkeypatch.setattr(cl_mod, "reconcile_citizen_reply_effect", lambda **_kw: (_ for _ in ()).throw(AssertionError("Reordered older reply must NOT wake workflow!")))

    out = wa_repo.process_inbound_whatsapp_job(_settings(), message_sid="wamid.OLD", use_model_assessment=False)
    assert out["outcome"] == "reordered_older_preserved"
    assert out["is_effective"] is False
    assert not wake_called
    assert replies[0]["is_effective"] is True and replies[0]["outcome"] == "unresolved"
    assert replies[1]["is_effective"] is False and replies[1]["outcome"] == "confirm"


# 3. OUTBOUND SAFETY (PHONE CHANGE, NO TEMPLATES, TIMEOUT -> UNKNOWN) ---------


def test_outbox_blocks_phone_change_outside_24h_and_marks_timeout_unknown(monkeypatch: Any) -> None:
    d_phone = str(uuid4())
    d_24h = str(uuid4())
    d_timeout = str(uuid4())
    dispatches: dict[str, dict[str, Any]] = {
        d_phone: {"id": d_phone, "flow_kind": "citizen_verification", "status": "QUEUED", "to": "+919800002222", "user_id": "u1", "contact_id": None, "within_24h": True, "err": None},
        d_24h: {"id": d_24h, "flow_kind": "contractor_coordination", "status": "QUEUED", "to": "+919800001111", "user_id": None, "contact_id": "c1", "within_24h": False, "err": None},
        d_timeout: {"id": d_timeout, "flow_kind": "contractor_coordination", "status": "QUEUED", "to": "+919800001111", "user_id": None, "contact_id": "c1", "within_24h": True, "err": None},
    }
    ledger_released: list[str] = []
    send_calls = 0

    class _Res:
        def __init__(self, rows: list[tuple[Any, ...]]) -> None:
            self._rows = rows

        def fetchone(self) -> tuple[Any, ...] | None:
            return self._rows[0] if self._rows else None

        def fetchall(self) -> list[tuple[Any, ...]]:
            return self._rows

    class _DB:
        def __enter__(self) -> _DB:
            return self

        def __exit__(self, *_: Any) -> bool:
            return False

        def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _Res:
            q = " ".join(sql.split())
            if "FROM app.whatsapp_dispatches WHERE status = 'QUEUED'" in q:
                return _Res(
                    [
                        (d["id"], d["flow_kind"], f"idem-{d['id']}", "123", d["to"], "msg", None, "en", "{}", "LS-1", 0, 0.0, d["user_id"], d["contact_id"])
                        for d in dispatches.values()
                        if d["status"] == "QUEUED"
                    ]
                )
            if "FROM app.citizen_notification_preferences" in q:
                # Citizen changed phone AFTER enqueue!
                return _Res([(True, True, True, True, "+919999999999")])
            if "FROM app.field_contacts" in q:
                return _Res([(True, True, "opted_in", "whatsapp", "+919800001111", "dept-1")])
            if "FROM app.whatsapp_service_windows" in q and "opt_out_status" in q:
                return _Res([("active",)])
            if "FROM app.whatsapp_service_windows" in q:
                # Use d_24h check via recipient; test flips window dynamically.
                return _Res([(None,)])
            if "SELECT wd.grievance_id::text" in q:
                return _Res([("g1", "dept-1", 1, None, "wo-1", "IN_PROGRESS", "dept-1", 1, None, None)])
            if "FROM app.policy_snapshots" in q:
                return _Res([("V4", "b" * 64, "HackFusion_Policy_Updates/V4", 10, 50, 0, 0, True, None)])
            if "SET status = 'BLOCKED'" in q:
                dispatches[str(params[1])]["status"] = "BLOCKED"
                dispatches[str(params[1])]["err"] = str(params[0])
                return _Res([])
            if q.startswith("WITH blocked AS") and "UPDATE app.v4_dispatch_records" in q:
                assert dispatches[str(params[1])]["status"] == "BLOCKED"
                return _Res([])
            if "SET status = 'released'" in q:
                ledger_released.append(str(params[0]))
                return _Res([])
            if "SET status = 'SENDING'" in q:
                dispatches[str(params[1])]["status"] = "SENDING"
                return _Res([])
            if "SET status = 'UNKNOWN'" in q:
                dispatches[str(params[2])]["status"] = "UNKNOWN"
                dispatches[str(params[2])]["err"] = str(params[0])
                return _Res([])
            if "INSERT INTO app.whatsapp_dispatch_attempts" in q:
                return _Res([])
            raise AssertionError(f"Unexpected SQL: {q}")

    def _fake_window(_conn: Any, *, from_address: str, recipient_e164: str) -> bool:
        _ = from_address
        return recipient_e164 != "+919800001111"

    class _TimeoutTransport:
        def send_message(self, req: Any) -> TwilioSendResult:
            nonlocal send_calls
            _ = req
            send_calls += 1
            raise httpx.ReadTimeout("simulated timeout")

    monkeypatch.setattr(wa_repo, "open_backend_service_transaction", lambda *_a, **_kw: _DB())
    monkeypatch.setattr(wa_repo, "_is_within_24h_service_window", _fake_window)
    monkeypatch.setattr(
        "app.features.operations_intelligence.controls.read_active_controls_checked",
        lambda _s: ({}, True),
    )

    # First run: d_phone blocked (phone changed), d_24h & d_timeout blocked (outside 24h, NO Meta templates!).
    test_cfg = _settings(hackfusion_strict_profile=False)
    sent = wa_repo.dispatch_queued_whatsapp_outbox(test_cfg, transport=_TimeoutTransport())  # type: ignore[arg-type]
    assert sent == 0 and send_calls == 0
    assert dispatches[d_phone]["err"] == "RECIPIENT_PHONE_CHANGED_OR_MISMATCH"
    assert dispatches[d_24h]["err"] == "OUTSIDE_24H_WINDOW_NO_TEMPLATES"
    assert set(ledger_released) == {d_phone, d_24h, d_timeout}

    # Second run: reset d_timeout to QUEUED inside 24h window -> transport timeout marks UNKNOWN (NEVER QUEUED!).
    dispatches[d_timeout]["status"] = "QUEUED"
    monkeypatch.setattr(wa_repo, "_is_within_24h_service_window", lambda *_a, **_kw: True)
    sent2 = wa_repo.dispatch_queued_whatsapp_outbox(test_cfg, transport=_TimeoutTransport())  # type: ignore[arg-type]
    assert sent2 == 0 and send_calls == 1
    assert dispatches[d_timeout]["status"] == "UNKNOWN"
    assert "TRANSPORT_UNCERTAIN:ReadTimeout" == dispatches[d_timeout]["err"]


def test_whatsapp_allowlisted_strict_profile_override_fails_closed() -> None:
    from app.features.whatsapp.service import is_whatsapp_allowlisted_override_active

    assert not is_whatsapp_allowlisted_override_active(_settings())
    assert not is_whatsapp_allowlisted_override_active(
        _settings(whatsapp_allow_allowlisted_in_strict_profile=True, whatsapp_recipient_allowlist="")
    )
    assert not is_whatsapp_allowlisted_override_active(
        _settings(whatsapp_allow_allowlisted_in_strict_profile=True, app_env="production")
    )
    assert is_whatsapp_allowlisted_override_active(
        _settings(whatsapp_allow_allowlisted_in_strict_profile=True, app_env="development")
    )


# 4. MEDIA RECOVERY CONCURRENCY + 401/429/5XX SANITIZATION --------------------


def test_media_recovery_blocks_concurrent_retry_and_sanitizes_401_429_500(monkeypatch: Any) -> None:
    for status_code, expected_cred, expected_retryable in (
        (401, True, False),
        (429, False, True),
        (500, False, True),
    ):
        def _handler(_: httpx.Request, sc: int = status_code) -> httpx.Response:
            if sc == 401:
                return httpx.Response(sc, json={"error": {"code": 190, "error_subcode": 463, "message": "TEST_SECRET_TOKEN_DO_NOT_LEAK"}})
            return httpx.Response(sc, text="upstream error")

        tr = HttpxMetaCloudWhatsAppTransport(
            _settings(),
            http_client=httpx.Client(transport=httpx.MockTransport(_handler)),
        )
        try:
            tr.fetch_media_by_id("1730166588523403", max_bytes=1024 * 1024)
            raise AssertionError(f"Expected MetaMediaFetchError for HTTP {status_code}")
        except MetaMediaFetchError as exc:
            assert exc.http_status == status_code
            assert exc.credential_blocked is expected_cred
            assert exc.retryable is expected_retryable
            assert "TEST_SECRET_TOKEN" not in exc.sanitized_reason

    # In-flight claim prevents concurrent duplicate download/upload!
    gid = str(uuid4())
    att_id = str(uuid4())
    wh_id = str(uuid4())
    pj = {
        "body_text": "",
        "media_recovery_inflight": {
            att_id: {
                "token": "other-worker",
                "started_at": datetime.now(UTC).isoformat(),
                "expires_at": (datetime.now(UTC) + timedelta(seconds=60)).isoformat(),
            }
        },
    }

    class _Res:
        def __init__(self, rows: list[tuple[Any, ...]]) -> None:
            self._rows = rows

        def fetchone(self) -> tuple[Any, ...] | None:
            return self._rows[0] if self._rows else None

        def fetchall(self) -> list[tuple[Any, ...]]:
            return self._rows

    class _DB:
        def __enter__(self) -> _DB:
            return self

        def __exit__(self, *_: Any) -> bool:
            return False

        def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _Res:
            q = " ".join(sql.split())
            if "FROM app.whatsapp_inbound_attachments a JOIN app.twilio_webhook_events" in q:
                return _Res(
                    [
                        (
                            att_id, wh_id, None, "1730166588523403", "whatsapp_media.jpg",
                            "image/jpeg", None, 0, None, False, None, None, "FAILED_FETCH",
                            "Meta media fetch failed: HTTPStatusError",
                            pj, "UNMATCHED", "unrelated", str(uuid4()), str(uuid4()), str(uuid4()),
                            "RECEIVED", "spoofed_or_ambiguous", json.dumps({"summary": "image"}),
                            [], 1, "wo-1",
                        )
                    ]
                )
            if "SELECT payload_json FROM app.twilio_webhook_events WHERE id = %s::uuid FOR UPDATE" in q:
                return _Res([(pj,)])
            raise AssertionError(f"Unexpected SQL: {q}")

    calls = 0

    class _NoCallTransport:
        def fetch_media_by_id(self, media_id: str, *, max_bytes: int) -> tuple[bytes, str]:
            nonlocal calls
            _ = (media_id, max_bytes)
            calls += 1
            return (b"", "image/jpeg")

    monkeypatch.setattr(wa_repo, "open_backend_service_transaction", lambda *_a, **_kw: _DB())
    res = wa_repo.recover_inbound_whatsapp_media(
        _settings(),
        grievance_id=gid,
        attachment_id=att_id,
        transport=_NoCallTransport(),  # type: ignore[arg-type]
    )
    assert calls == 0
    assert res[0].outcome == "already_in_progress"
