"""Hardened security & race regression tests for inbound WhatsApp phone verification."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.whatsapp import phone_verification as pv
from app.features.whatsapp import repository as wa_repo
from app.features.whatsapp import router as wa_router_mod
from app.features.whatsapp.meta_webhook import parse_meta_webhook_payload


def _settings(**overrides: Any) -> Settings:
    base = dict(
        _env_file=None,
        database_url="postgresql://local-test-only",
        whatsapp_provider="meta_cloud",
        whatsapp_enabled=False,
        whatsapp_send_enabled=False,
        meta_whatsapp_phone_number_id="123456789012345",
        meta_whatsapp_display_number="+15551234567",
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


class _HardenedVerifyDB:
    def __init__(self, *, has_table: bool = True) -> None:
        self.has_table = has_table
        self.locks: list[str] = []
        self.challenges: list[dict[str, Any]] = []
        self.prefs: dict[str, dict[str, Any]] = {}
        self.webhooks: dict[str, dict[str, Any]] = {}
        self.jobs: list[dict[str, Any]] = []
        self.windows: dict[tuple[str, str], Any] = {}
        self.trusted_sync = False
        self.fail_next = False
        self.fail_on_revoke = False

    def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> _Res:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("Simulated DB outage")
        q = " ".join(sql.strip().split())
        p = params or ()

        if "SELECT pg_advisory_xact_lock" in q:
            kind = "user" if "wa-verify-user" in q else "phone"
            self.locks.append(f"{kind}:{p[0]}")
            return _Res([(None,)])
        if "SELECT to_regclass('app.whatsapp_verification_challenges')" in q:
            return _Res([("app.whatsapp_verification_challenges" if self.has_table else None,)])
        if q.startswith("SELECT set_config('loksuno.trusted_otp_sync'"):
            self.trusted_sync = "'1'" in q
            return _Res([("1" if self.trusted_sync else "0",)])

        # Preferences
        if "SELECT whatsapp_e164 FROM app.citizen_notification_preferences" in q:
            pr = self.prefs.get(str(p[0]))
            return _Res([(pr["whatsapp_e164"],)]) if pr else _Res([])
        if "SELECT whatsapp_e164, whatsapp_verified FROM app.citizen_notification_preferences" in q:
            pr = self.prefs.get(str(p[0]))
            return _Res([(pr["whatsapp_e164"], pr["whatsapp_verified"])]) if pr else _Res([])
        if "SELECT whatsapp_e164, whatsapp_verified, whatsapp_opt_in" in q:
            pr = self.prefs.get(str(p[0]))
            return _Res([(pr["whatsapp_e164"], pr["whatsapp_verified"], pr["whatsapp_opt_in"], None, "en", True, True)]) if pr else _Res([])
        if "UPDATE app.citizen_notification_preferences SET whatsapp_verified = true" in q:
            uid, e164 = str(p[0]), str(p[1])
            pr = self.prefs.get(uid)
            if not pr or pr["whatsapp_e164"] != e164:
                return _Res([])
            assert self.trusted_sync is True
            pr["whatsapp_verified"] = True
            self.trusted_sync = False
            return _Res([(uid,)])
        if "INSERT INTO app.citizen_notification_preferences" in q:
            uid, e164 = str(p[0]), p[1]
            ex = self.prefs.get(uid)
            changed = (ex["whatsapp_e164"] if ex else None) != e164
            if "preferred_language" in q:
                ver = False if changed else bool(ex["whatsapp_verified"] if ex else False)
                opt = False if changed else bool(p[2])
                self.prefs[uid] = {"whatsapp_e164": e164, "whatsapp_verified": ver, "whatsapp_opt_in": opt}
                return _Res([(e164, ver, opt, None, str(p[4]), bool(p[5]), bool(p[6]))])
            ver = False if changed else bool(ex["whatsapp_verified"] if ex else False)
            opt = False if changed else bool(ex["whatsapp_opt_in"] if ex else False)
            self.prefs[uid] = {"whatsapp_e164": e164, "whatsapp_verified": ver, "whatsapp_opt_in": opt}
            return _Res([])

        # Challenges
        if "SELECT MAX(created_at), COUNT(*)" in q:
            since, uid = p[0], str(p[1])
            rows = [c for c in self.challenges if c["user_id"] == uid]
            return _Res([(max((c["created_at"] for c in rows), default=None), sum(1 for c in rows if c["created_at"] >= since))])
        if "UPDATE app.whatsapp_verification_challenges SET status = CASE WHEN expires_at" in q:
            now_utc, uid = p[0], str(p[1])
            for c in self.challenges:
                if c["user_id"] == uid and c["status"] == "PENDING":
                    c["status"] = "EXPIRED" if c["expires_at"] <= now_utc else "REVOKED"
            return _Res([])
        if "UPDATE app.whatsapp_verification_challenges SET status = 'REVOKED' WHERE user_id" in q:
            if self.fail_on_revoke:
                raise RuntimeError("Revocation DB failure")
            revoked = []
            for c in self.challenges:
                if c["user_id"] == str(p[0]) and c["status"] == "PENDING":
                    c["status"] = "REVOKED"
                    revoked.append((c["id"],))
            return _Res(revoked)
        if "UPDATE app.whatsapp_verification_challenges SET status = 'EXPIRED' WHERE user_id" in q:
            uid, now_utc = str(p[0]), p[1]
            for c in self.challenges:
                if c["user_id"] == uid and c["status"] == "PENDING" and c["expires_at"] <= now_utc:
                    c["status"] = "EXPIRED"
            return _Res([])
        if "INSERT INTO app.whatsapp_verification_challenges" in q:
            self.challenges.append({
                "id": str(uuid4()),
                "user_id": str(p[0]),
                "whatsapp_e164": str(p[1]),
                "challenge_salt": str(p[2]),
                "challenge_hash": str(p[3]),
                "status": "PENDING",
                "expires_at": p[4],
                "consumed_at": None,
                "consumed_by_message_sid": None,
                "failed_attempts": 0,
                "created_at": datetime.now(UTC),
            })
            return _Res([])
        if "SELECT whatsapp_e164, status, expires_at, consumed_at FROM app.whatsapp_verification_challenges" in q:
            rows = sorted([c for c in self.challenges if c["user_id"] == str(p[0])], key=lambda x: x["created_at"], reverse=True)
            if not rows:
                return _Res([])
            c = rows[0]
            return _Res([(c["whatsapp_e164"], c["status"], c["expires_at"], c["consumed_at"])])
        if "SELECT DISTINCT user_id::text FROM app.whatsapp_verification_challenges" in q:
            sender, now_utc = str(p[0]), p[1]
            uids = sorted({c["user_id"] for c in self.challenges if c["whatsapp_e164"] == sender and c["status"] == "PENDING" and c["expires_at"] > now_utc})
            return _Res([(u,) for u in uids])
        if "FROM app.whatsapp_verification_challenges c JOIN app.citizen_notification_preferences p" in q:
            sender, now_utc = str(p[0]), p[1]
            rows = [
                (c["id"], c["user_id"], c["whatsapp_e164"], c["challenge_salt"], c["challenge_hash"], c["failed_attempts"])
                for c in self.challenges
                if c["whatsapp_e164"] == sender
                and c["status"] == "PENDING"
                and c["expires_at"] > now_utc
                and (self.prefs.get(c["user_id"]) or {}).get("whatsapp_e164") == c["whatsapp_e164"]
            ]
            return _Res(rows)
        if "UPDATE app.whatsapp_verification_challenges SET failed_attempts =" in q:
            nf, nst, cid = int(p[0]), str(p[1]), str(p[2])
            for c in self.challenges:
                if c["id"] == cid and c["status"] == "PENDING":
                    c["failed_attempts"] = nf
                    c["status"] = nst
            return _Res([])
        if "UPDATE app.whatsapp_verification_challenges SET status = 'CONSUMED'" in q:
            now_utc, sid, cid, _, sender = p
            for c in self.challenges:
                if c["id"] == str(cid) and c["status"] == "PENDING" and c["expires_at"] > now_utc and c["whatsapp_e164"] == str(sender):
                    c["status"] = "CONSUMED"
                    c["consumed_at"] = now_utc
                    c["consumed_by_message_sid"] = str(sid)
                    return _Res([(c["user_id"], c["whatsapp_e164"])])
            return _Res([])

        # Webhook persistence & jobs
        if "INSERT INTO app.twilio_webhook_events" in q:
            fp = str(p[2])
            if fp in self.webhooks:
                return _Res([])
            eid = str(uuid4())
            self.webhooks[fp] = {
                "id": eid,
                "message_sid": str(p[1]),
                "payload_json": json.loads(p[7]),
                "processing_status": str(p[8]),
                "error_code": p[9],
            }
            return _Res([(eid,)])
        if "INSERT INTO app.whatsapp_service_windows" in q:
            self.windows[(str(p[0]), str(p[1]))] = p[4]
            return _Res([])
        if "INSERT INTO app.workflow_jobs" in q:
            self.jobs.append({"type": p[0], "key": p[1]})
            return _Res([])

        raise AssertionError(f"Unexpected SQL: {q}")


def test_unavailable_status_when_migration_or_display_number_missing(monkeypatch: Any) -> None:
    uid = str(uuid4())
    db_no_tbl = _HardenedVerifyDB(has_table=False)
    app = FastAPI()
    app.include_router(wa_router_mod.router, prefix="/api/v1")
    app.dependency_overrides[get_settings] = lambda: _settings()
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(user_id=uid, email="a@test.local")  # type: ignore[arg-type]

    @contextmanager
    def _tx(_settings: Any = None, actor_user_id: Any = None):
        yield db_no_tbl

    monkeypatch.setattr(wa_router_mod, "open_backend_service_transaction", _tx)
    client = TestClient(app)

    st1 = client.get("/api/v1/whatsapp/verification/status")
    assert st1.status_code == 200
    assert st1.json()["status"] == "unavailable" and st1.json()["verification_available"] is False
    assert client.post("/api/v1/whatsapp/verification/start", json={"whatsapp_e164": "+919876543210"}).status_code == 503

    # With table present but display number unset -> still unavailable!
    db_no_tbl.has_table = True
    app.dependency_overrides[get_settings] = lambda: _settings(meta_whatsapp_display_number=None)
    st2 = client.get("/api/v1/whatsapp/verification/status")
    assert st2.json()["status"] == "unavailable" and st2.json()["verification_available"] is False
    assert client.post("/api/v1/whatsapp/verification/start", json={"whatsapp_e164": "+919876543210"}).status_code == 503


def test_lock_order_consume_before_scrub_shared_number_and_consent_reset(monkeypatch: Any) -> None:
    cfg = _settings()
    db = _HardenedVerifyDB(has_table=True)
    uid_a, uid_b = "00000000-0000-0000-0000-0000000000aa", "00000000-0000-0000-0000-0000000000bb"

    # Both users start pending challenges on the SAME shared number!
    out_a = pv.create_phone_verification_challenge_in_tx(db, user_id=uid_a, whatsapp_e164="+919876543210", business_display_number="+15551234567")
    assert db.locks[-2:] == [f"user:{uid_a}", "phone:+919876543210"]
    out_b = pv.create_phone_verification_challenge_in_tx(db, user_id=uid_b, whatsapp_e164="+919876543210", business_display_number="+15551234567")
    code_a, code_b = out_a["verification_code"], out_b["verification_code"]
    assert code_a != code_b

    # Typo on shared number MUST NOT increment failed_attempts on either user's challenge!
    bad_shared = pv.consume_phone_verification_challenge_in_tx(db, sender_e164="+919876543210", body_text="LS-WA-ZZZZZZZZZZ", message_sid="wamid.TYPO1")
    assert bad_shared is not None and bad_shared["matched"] is False
    assert all(c["failed_attempts"] == 0 for c in db.challenges)

    # Deadlock-free sorted lock order verified: user_a -> user_b -> phone!
    assert db.locks[-3:] == [f"user:{uid_a}", f"user:{uid_b}", "phone:+919876543210"]

    # Meta webhook intake consumes code_b BEFORE persisting ONLY redacted payload & ZERO workflow jobs!
    env = parse_meta_webhook_payload(
        {
            "object": "whatsapp_business_account",
            "entry": [{"changes": [{"field": "messages", "value": {
                "metadata": {"phone_number_id": "123456789012345"},
                "messages": [{"id": "wamid.VERB1", "from": "919876543210", "timestamp": "1766910000", "type": "text", "text": {"body": f"Verify code {code_b}"}}],
            }}]}],
        },
        expected_phone_number_id="123456789012345",
    )
    res = wa_repo.persist_meta_webhook_envelope_in_tx(db, cfg, envelope=env)
    assert res["verifications_processed"] == 1
    assert db.jobs == []  # NEVER enqueued for grievance routing!
    stored = db.webhooks["meta:in:wamid.VERB1"]
    assert code_b not in json.dumps(stored["payload_json"])
    assert "[REDACTED_VERIFICATION_CODE]" in stored["payload_json"]["body_text"]
    assert stored["processing_status"] == "PROCESSED"
    assert db.prefs[uid_b]["whatsapp_verified"] is True
    assert db.prefs[uid_b]["whatsapp_opt_in"] is False  # consent remains strictly separate!
    assert db.prefs[uid_a]["whatsapp_verified"] is False  # other user untouched!

    # If user_a changes phone, BOTH verified AND opt_in reset, and revocation error is NOT swallowed!
    db.prefs[uid_a]["whatsapp_opt_in"] = True
    app = FastAPI()
    app.include_router(wa_router_mod.router, prefix="/api/v1")
    app.dependency_overrides[get_settings] = lambda: cfg
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(user_id=uid_a, email="a@test.local")  # type: ignore[arg-type]

    @contextmanager
    def _tx(_settings: Any = None, actor_user_id: Any = None):
        import copy

        snap_prefs = copy.deepcopy(db.prefs)
        snap_ch = copy.deepcopy(db.challenges)
        try:
            yield db
        except Exception:
            db.prefs = snap_prefs
            db.challenges = snap_ch
            raise

    monkeypatch.setattr(wa_router_mod, "open_backend_service_transaction", _tx)
    client = TestClient(app)

    db.fail_on_revoke = True
    fail_put = client.put("/api/v1/whatsapp/preferences", json={"whatsapp_e164": "+919899998888", "whatsapp_opt_in": True, "preferred_language": "en", "milestone_events_enabled": True, "verification_requests_enabled": True})
    assert fail_put.status_code == 503  # revocation failure surfaced cleanly!

    db.fail_on_revoke = False
    ok_put = client.put("/api/v1/whatsapp/preferences", json={"whatsapp_e164": "+919899998888", "whatsapp_opt_in": True, "preferred_language": "en", "milestone_events_enabled": True, "verification_requests_enabled": True})
    assert ok_put.status_code == 200
    assert ok_put.json()["whatsapp_verified"] is False
    assert ok_put.json()["whatsapp_opt_in"] is False  # consent NEVER carries to new number!
    assert db.challenges[0]["status"] == "REVOKED"

    # Old code_a can never overwrite the newly changed phone!
    stale_res = pv.consume_phone_verification_challenge_in_tx(db, sender_e164="+919876543210", body_text=code_a, message_sid="wamid.STALE1")
    assert stale_res is not None and stale_res["matched"] is False
    assert db.prefs[uid_a]["whatsapp_e164"] == "+919899998888"


def test_intake_fails_closed_when_verification_table_missing() -> None:
    cfg = _settings()
    db = _HardenedVerifyDB(has_table=False)
    env = parse_meta_webhook_payload(
        {
            "object": "whatsapp_business_account",
            "entry": [{"changes": [{"field": "messages", "value": {
                "metadata": {"phone_number_id": "123456789012345"},
                "messages": [{"id": "wamid.NOMIG1", "from": "919876543210", "timestamp": "1766910000", "type": "text", "text": {"body": "LS-WA-ABCD234567"}}],
            }}]}],
        },
        expected_phone_number_id="123456789012345",
    )
    try:
        wa_repo.persist_meta_webhook_envelope_in_tx(db, cfg, envelope=env)
        raise AssertionError("Expected fail-closed error when 001200 table is absent")
    except RuntimeError as exc:
        assert "VERIFICATION_STORAGE_UNAVAILABLE" in str(exc)
    assert db.webhooks == {}  # zero plaintext code persisted!
    assert db.jobs == []  # zero grievance routing!
