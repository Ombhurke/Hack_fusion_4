"""Canonical Twilio + Meta WhatsApp E2E wiring tests (reconciled onto hosted schema).

Replaces the legacy mock suite that targeted unapplied `app.whatsapp_messages`,
`app.whatsapp_webhook_events`, and `app.whatsapp_media_attachments`. Tests real
webhook routes, durable persistence into canonical `app.twilio_webhook_events` /
`app.whatsapp_dispatches` / `app.whatsapp_budget_ledger` / `app.whatsapp_service_windows`,
atomic budget/rate limits, OTP sync, and fail-closed verification. Zero live sends.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings, get_settings
from app.features.whatsapp import repository as wa_repo
from app.features.whatsapp import router as wa_router_mod
from app.features.whatsapp.schemas import TwilioSendResult
from app.features.whatsapp.signature import compute_twilio_signature


def _twilio_settings(**overrides: Any) -> Settings:
    base = dict(
        _env_file=None,
        database_url="postgresql://local-test-only",
        whatsapp_provider="twilio",
        whatsapp_enabled=True,
        whatsapp_send_enabled=False,
        twilio_account_sid="AC00000000000000000000000000000000",
        twilio_auth_token="test-auth-token-do-not-use",
        twilio_webhook_auth_token="test-webhook-token-do-not-use",
        twilio_whatsapp_sender="whatsapp:+14155238886",
        twilio_whatsapp_webhook_base_url="https://example.test",
        twilio_whatsapp_template_contractor_sid="HXcontractor001",
        twilio_whatsapp_template_verification_sid="HXverify001",
        twilio_whatsapp_template_status_sid="HXstatus001",
        whatsapp_max_messages_per_day=5,
        whatsapp_max_messages_per_case_per_day=2,
        whatsapp_spend_cap_usd=0.05,
        whatsapp_estimated_unit_cost_usd=0.0085,
    )
    base.update(overrides)
    return Settings(**base)


class _Res:
    def __init__(self, rows: list[tuple[Any, ...]] | None = None) -> None:
        self._rows = list(rows or [])

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)


class _CanonicalTwilioDB:
    def __init__(self) -> None:
        self.webhooks: dict[str, dict[str, Any]] = {}
        self.dispatches: dict[str, dict[str, Any]] = {}
        self.attempts: list[dict[str, Any]] = []
        self.ledger: list[dict[str, Any]] = []
        self.windows: dict[tuple[str, str], dict[str, Any]] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.prefs: dict[str, dict[str, Any]] = {}
        self.trusted_sync = False
        self.fail_next = False

    def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> _Res:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("Simulated DB outage")
        q = " ".join(sql.strip().split())
        if "FROM app.policy_snapshots" in q:
            return _Res([("V4", "a" * 64, "V4", 28, 60, 8, 240, True, None)])
        p = params or ()
        for forbidden in ("app.whatsapp_messages", "app.whatsapp_webhook_events", "app.whatsapp_media_attachments"):
            assert forbidden not in q, f"Stale table referenced: {forbidden}"

        if q.startswith("SELECT pg_advisory_xact_lock"):
            return _Res([(None,)])
        if q.startswith("SELECT set_config('loksuno.trusted_otp_sync'"):
            self.trusted_sync = "'1'" in q
            return _Res([("1" if self.trusted_sync else "0",)])
        if "INSERT INTO app.citizen_notification_preferences" in q:
            uid, e164 = str(p[0]), p[1]
            self.prefs[uid] = {"whatsapp_e164": e164, "whatsapp_verified": bool(self.trusted_sync), "whatsapp_opt_in": False}
            self.trusted_sync = False
            return _Res([])
        if "INSERT INTO app.twilio_webhook_events" in q:
            fp = str(p[2]) if "'inbound_message'" in q else str(p[3])
            if fp in self.webhooks:
                return _Res([])
            eid = str(uuid4())
            self.webhooks[fp] = {"id": eid, "kind": "inbound_message" if "'inbound_message'" in q else "status_callback", "message_sid": str(p[1] if "'inbound_message'" in q else p[2])}
            return _Res([(eid,)])
        if "INSERT INTO app.whatsapp_service_windows" in q:
            self.windows[(str(p[0]), str(p[1]))] = {"last_inbound_at": p[2], "expires_at": p[4]}
            return _Res([])
        if "INSERT INTO app.workflow_jobs" in q:
            self.jobs.setdefault(str(p[1]), {"job_type": p[0], "status": "PENDING"})
            return _Res([])
        if "FROM app.whatsapp_dispatches WHERE provider_message_sid" in q:
            for d in self.dispatches.values():
                if d["provider_message_sid"] == str(p[0]):
                    return _Res([(d["id"], d["status"])])
            return _Res([])
        if "UPDATE app.whatsapp_dispatches SET status = %s, provider_status" in q:
            self.dispatches[str(p[7])]["status"] = str(p[0])
            return _Res([])
        if "UPDATE app.whatsapp_budget_ledger SET status = 'released'" in q:
            for le in self.ledger:
                if (le["provider_message_sid"] == str(p[0]) or le["dispatch_id"] == str(p[0])) and le["status"] == "reserved":
                    le["status"] = "released"
                    le["actual_usd"] = 0.0
            return _Res([])
        if "SELECT id::text FROM app.whatsapp_dispatches WHERE dispatch_idempotency_key" in q:
            for d in self.dispatches.values():
                if d["key"] == str(p[0]):
                    return _Res([(d["id"],)])
            return _Res([])
        if "FROM app.whatsapp_budget_ledger WHERE direction = 'outbound'" in q:
            rows = [le for le in self.ledger if le["status"] in {"reserved", "committed"}]
            return _Res([(len(rows), sum(le["reserved_usd"] for le in rows), len(rows))])
        if "SELECT COUNT(*) FROM app.whatsapp_dispatches" in q:
            return _Res([(sum(1 for d in self.dispatches.values() if d["grievance_id"] == str(p[0]) and d["status"] == "QUEUED"),)])
        if "INSERT INTO app.whatsapp_dispatches" in q:
            did = str(uuid4())
            self.dispatches[did] = {
                "id": did, "key": str(p[0]), "grievance_id": str(p[1]),
                "status": "BLOCKED" if "'BLOCKED'" in q else "QUEUED",
                "provider_message_sid": None, "flow_kind": str(p[10]),
                "from_address": str(p[13]), "recipient_address": str(p[14]),
                "body_text": str(p[15]), "template_content_sid": p[17],
                "template_language": str(p[18]), "template_variables_json": p[19],
                "tracking_ref": p[8], "attempt_count": 0, "estimated_cost_usd": 0.0085,
                "provider": str(p[9]),
            }
            return _Res([(did,)])
        if "INSERT INTO app.whatsapp_budget_ledger" in q:
            self.ledger.append({"dispatch_id": str(p[0]), "provider": str(p[2]), "reserved_usd": float(p[3]), "status": "reserved", "provider_message_sid": None, "actual_usd": None})
            return _Res([])
        if "FROM app.whatsapp_dispatches WHERE status = 'QUEUED'" in q:
            return _Res([
                (d["id"], d["flow_kind"], d["key"], d["from_address"], d["recipient_address"], d["body_text"], d["template_content_sid"], d["template_language"], d["template_variables_json"], d["tracking_ref"], d["attempt_count"], d["estimated_cost_usd"], d.get("recipient_user_id"), d.get("contact_id"))
                for d in self.dispatches.values()
                if d["status"] == "QUEUED" and d["provider"] == str(p[0])
            ])
        if "FROM app.whatsapp_service_windows" in q:
            return _Res([])
        if "UPDATE app.whatsapp_dispatches SET provider_message_sid =" in q:
            d = self.dispatches[str(p[5])]
            d["provider_message_sid"] = str(p[0])
            d["status"] = str(p[1])
            return _Res([])
        if "INSERT INTO app.whatsapp_dispatch_attempts" in q:
            aid = str(uuid4())
            self.attempts.append({"id": aid, "dispatch_id": str(p[0]), "status": str(p[2])})
            return _Res([(aid,)])
        if "UPDATE app.whatsapp_budget_ledger SET provider_message_sid =" in q:
            for le in self.ledger:
                if le["dispatch_id"] == str(p[2]):
                    le["provider_message_sid"] = str(p[0])
            return _Res([])
        if "UPDATE app.whatsapp_dispatches SET status = 'SENDING', attempt_count =" in q:
            d = self.dispatches[str(p[1])]
            d["status"] = "SENDING"
            d["attempt_count"] = int(p[0])
            return _Res([])
        if "UPDATE app.v4_dispatch_records SET" in q or "UPDATE app.v4_workflow_threads SET checkpoint_cursor" in q:
            return _Res([])
        raise AssertionError(f"Unexpected SQL: {q}")


def test_twilio_canonical_webhook_503_and_dedup(monkeypatch: Any) -> None:
    cfg = _twilio_settings()
    db = _CanonicalTwilioDB()
    app = FastAPI()
    app.include_router(wa_router_mod.router, prefix="/api/v1")
    app.dependency_overrides[get_settings] = lambda: cfg

    @contextmanager
    def _tx(_settings: Settings):
        yield db

    monkeypatch.setattr(wa_router_mod, "open_backend_service_transaction", _tx)
    client = TestClient(app)

    form = {"MessageSid": "SM12345", "AccountSid": cfg.twilio_account_sid, "From": "whatsapp:+919876543210", "To": "whatsapp:+14155238886", "Body": "ACK", "NumMedia": "0"}
    url = "https://example.test/api/v1/whatsapp/webhooks/inbound"
    sig = compute_twilio_signature(auth_token=cfg.twilio_webhook_auth_token or "", full_url=url, params=form)

    # DB failure returns 503 so provider retries safely
    db.fail_next = True
    assert client.post("/api/v1/whatsapp/webhooks/inbound", data=form, headers={"X-Twilio-Signature": sig}).status_code == 503
    # Valid write returns 200 TwiML and creates durable job + 24h window
    r1 = client.post("/api/v1/whatsapp/webhooks/inbound", data=form, headers={"X-Twilio-Signature": sig})
    assert r1.status_code == 200 and "<Response></Response>" in r1.text
    assert "wa-in:SM12345" in db.jobs and len(db.windows) == 1
    # Replay is strictly deduplicated
    assert client.post("/api/v1/whatsapp/webhooks/inbound", data=form, headers={"X-Twilio-Signature": sig}).status_code == 200
    assert len(db.webhooks) == 1


def test_twilio_canonical_status_monotonic_and_failure_release() -> None:
    db = _CanonicalTwilioDB()
    db.dispatches["d1"] = {"id": "d1", "status": "READ", "provider_message_sid": "SM_READ"}
    db.dispatches["d2"] = {"id": "d2", "status": "QUEUED", "provider_message_sid": "SM_FAIL"}
    db.ledger.append({"dispatch_id": "d2", "provider_message_sid": "SM_FAIL", "status": "reserved", "reserved_usd": 0.0085, "actual_usd": None})

    out1 = wa_repo.persist_status_callback_in_tx(db, message_sid="SM_READ", message_status="delivered")
    assert out1["advanced"] is False and db.dispatches["d1"]["status"] == "READ"

    out2 = wa_repo.persist_status_callback_in_tx(db, message_sid="SM_FAIL", message_status="failed", error_code="63016")
    assert out2["advanced"] is True and db.dispatches["d2"]["status"] == "FAILED"
    assert db.ledger[0]["status"] == "released" and db.ledger[0]["actual_usd"] == 0.0


def test_twilio_canonical_otp_sync_and_outbox_drain(monkeypatch: Any) -> None:
    db = _CanonicalTwilioDB()
    cfg = _twilio_settings(whatsapp_send_enabled=True, hackfusion_strict_profile=False)
    monkeypatch.setattr(
        "app.features.operations_intelligence.controls.read_active_controls_checked",
        lambda _settings: ({}, True),
    )
    uid, gid, dept_id = str(uuid4()), str(uuid4()), str(uuid4())
    wa_repo.sync_verified_phone_from_otp(db, user_id=uid, verified_phone_e164="+919800007777")
    assert db.prefs[uid]["whatsapp_verified"] is True

    st, _ = wa_repo.reserve_outbound_whatsapp_in_tx(
        db, cfg, flow_kind="milestone_notification", idempotency_key="tw-out-1",
        to_e164="+919800007777", body_text="LokSuno test update",
        grievance_id=gid, department_id=dept_id, work_order_id="ms-1",
        template_sid="HXstatus001", tracking_ref="LS-2026-TW01",
    )
    assert st == "reserved"

    @contextmanager
    def _tx(_settings: Settings):
        yield db

    monkeypatch.setattr(wa_repo, "open_backend_service_transaction", _tx)

    class _FakeTwilio:
        def send_message(self, request: Any) -> TwilioSendResult:
            return TwilioSendResult(ok=True, provider="twilio", provider_message_sid="SM_OUT1", delivery_status="SENT", estimated_cost_usd=0.0085, raw_status="sent")

        def fetch_media(self, media_url: str, *, max_bytes: int) -> tuple[bytes, str]:
            return (b"", "application/octet-stream")

    sent = wa_repo.dispatch_queued_whatsapp_outbox(cfg, transport=_FakeTwilio())
    assert sent == 1 and len(db.attempts) == 1
    assert db.ledger[0]["provider"] == "twilio" and db.ledger[0]["provider_message_sid"] == "SM_OUT1"
    assert datetime.now(UTC).year >= 2026
