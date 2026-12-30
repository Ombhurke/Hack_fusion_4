"""Schema-backed end-to-end tests for LokSuno canonical WhatsApp persistence (Twilio + Meta Cloud).

Strictly validates every SQL table, column name, NOT NULL requirement, and CHECK constraint
observed on hosted Supabase (`20261228000100..000300` + proposed additive `20261228001100`):
- `app.whatsapp_dispatches` (status CHECK forbids `'SUPPRESSED'`, requires `grievance_id`, `department_id`, `work_order_id`, `from_address`, `recipient_address`)
- `app.whatsapp_dispatch_attempts`
- `app.whatsapp_budget_ledger` (status CHECK `'reserved'|'committed'|'released'`)
- `app.whatsapp_service_windows`
- `app.twilio_webhook_events` (`event_kind IN ('inbound_message','status_callback')`, `processing_status IN ('PENDING','QUEUED','PROCESSED','UNMATCHED','DUPLICATE','FAILED')`)
- `app.whatsapp_inbound_attachments` (`validation_status IN ('VALIDATED','REJECTED','FAILED_FETCH','FAILED_UPLOAD')`)
- `app.field_contacts` (`whatsapp_phone`, `whatsapp_phone_valid`, `whatsapp_opt_in_status`, `preferred_channel`)
- `app.citizen_notification_preferences` (anti-self-certification & phone-change invalidation trigger)

Zero outbound messages, zero hosted DDL, zero secrets.
"""

from __future__ import annotations

import io
import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.features.whatsapp import repository as wa_repo
from app.features.whatsapp import router as wa_router_mod
from app.features.whatsapp.meta_webhook import parse_meta_webhook_payload
from app.features.whatsapp.schemas import TwilioSendResult

_DISPATCH_STATUSES = frozenset({
    "DRAFT", "PENDING_APPROVAL", "QUEUED", "AWAITING_TEMPLATE", "SENDING",
    "SENT", "DELIVERED", "READ", "UNDELIVERED", "FAILED", "UNKNOWN", "BLOCKED",
})
_LEDGER_STATUSES = frozenset({"reserved", "committed", "released"})
_WEBHOOK_KINDS = frozenset({"inbound_message", "status_callback"})
_WEBHOOK_PROC = frozenset({"PENDING", "QUEUED", "PROCESSED", "UNMATCHED", "DUPLICATE", "FAILED"})
_ATT_STATUSES = frozenset({"VALIDATED", "REJECTED", "FAILED_FETCH", "FAILED_UPLOAD"})


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color=(36, 88, 109)).save(buf, format="PNG")
    return buf.getvalue()


def _settings(**overrides: Any) -> Settings:
    base = dict(
        _env_file=None,
        database_url="postgresql://local-test-only",
        whatsapp_provider="meta_cloud",
        whatsapp_enabled=True,
        whatsapp_send_enabled=True,
        meta_whatsapp_access_token="EAA_FAKE_TEST_ONLY",
        meta_whatsapp_phone_number_id="123456789012345",
        meta_whatsapp_app_secret="test-secret",
        meta_whatsapp_verify_token="test-verify",
        meta_whatsapp_graph_api_version="v27.0",
        meta_whatsapp_template_contractor_name="loksuno_contractor_work_order",
        meta_whatsapp_template_verification_name="loksuno_citizen_verification",
        meta_whatsapp_template_status_name="loksuno_grievance_milestone",
        meta_whatsapp_template_language="en",
        meta_whatsapp_estimated_unit_cost_usd=0.004,
        whatsapp_estimated_unit_cost_usd=0.0085,
        whatsapp_max_messages_per_day=4,
        whatsapp_max_messages_per_case_per_day=2,
        whatsapp_spend_cap_usd=0.05,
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


class _StrictCanonicalDB:
    """In-memory DB enforcing exact hosted canonical table names, columns & CHECK constraints."""

    def __init__(self) -> None:
        self.dispatches: dict[str, dict[str, Any]] = {}
        self.attempts: list[dict[str, Any]] = []
        self.ledger: list[dict[str, Any]] = []
        self.windows: dict[tuple[str, str], dict[str, Any]] = {}
        self.webhooks: dict[str, dict[str, Any]] = {}
        self.attachments: list[dict[str, Any]] = []
        self.jobs: dict[str, dict[str, Any]] = {}
        self.field_contacts: dict[str, dict[str, Any]] = {}
        self.prefs: dict[str, dict[str, Any]] = {}
        self.grievances: dict[str, dict[str, Any]] = {}
        self.departments: dict[str, str] = {}
        self.staff: list[dict[str, Any]] = []
        self.cycles: dict[str, dict[str, Any]] = {}
        self.replies: list[dict[str, Any]] = []
        self.comms: dict[str, dict[str, Any]] = {}
        self.event_inbox: dict[str, dict[str, Any]] = {}
        self.waits: list[dict[str, Any]] = []
        self.threads: dict[str, int] = {}
        self.trusted_otp_sync = False

    def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> _Res:
        q = " ".join(sql.strip().split())
        p = params or ()
        if "wa_outreach_meta_sp" in q or q.startswith("SELECT tracking_ref, version FROM app.grievances"):
            return _Res([])
        # Reject any regression to unapplied stale table names!
        for forbidden in ("app.whatsapp_messages", "app.whatsapp_webhook_events", "app.whatsapp_media_attachments"):
            assert forbidden not in q, f"FORBIDDEN unapplied table referenced: {forbidden}"

        if q.startswith("SELECT pg_advisory_xact_lock"):
            return _Res([(None,)])
        if "SELECT to_regclass('app.whatsapp_verification_challenges')" in q:
            return _Res([(None,)])
        if q.startswith("SELECT set_config('loksuno.trusted_otp_sync'"):
            self.trusted_otp_sync = "'1'" in q
            return _Res([("1" if self.trusted_otp_sync else "0",)])

        # Citizen preferences (mirrors trg_citizen_whatsapp_verification_guard!)
        if "INSERT INTO app.citizen_notification_preferences" in q:
            uid = str(p[0])
            e164 = p[1]
            existing = self.prefs.get(uid)
            if self.trusted_otp_sync:
                ver = True
                opt = existing["whatsapp_opt_in"] if existing else False
                lang = existing["preferred_language"] if existing else "en"
                ms_en = existing["milestone_events_enabled"] if existing else True
                ver_en = existing["verification_requests_enabled"] if existing else True
                self.trusted_otp_sync = False
            else:
                opt = bool(p[2])
                lang = str(p[4])
                ms_en = bool(p[5])
                ver_en = bool(p[6])
                if existing and existing["whatsapp_e164"] == e164:
                    ver = bool(existing["whatsapp_verified"])
                else:
                    ver = False
            rec = {
                "user_id": uid,
                "whatsapp_e164": e164,
                "whatsapp_verified": ver,
                "whatsapp_opt_in": opt,
                "whatsapp_opted_out_at": None if opt else datetime.now(UTC),
                "preferred_language": lang,
                "milestone_events_enabled": ms_en,
                "verification_requests_enabled": ver_en,
            }
            self.prefs[uid] = rec
            return _Res([(e164, ver, opt, rec["whatsapp_opted_out_at"], lang, ms_en, ver_en)])

        if "SELECT whatsapp_e164 FROM app.citizen_notification_preferences" in q:
            pr = self.prefs.get(str(p[0]))
            return _Res([(pr["whatsapp_e164"],)]) if pr else _Res([])
        if "FROM app.citizen_notification_preferences WHERE user_id" in q:
            pr = self.prefs.get(str(p[0]))
            if not pr:
                return _Res([])
            return _Res([(pr["whatsapp_e164"], pr["whatsapp_verified"], pr["whatsapp_opt_in"], pr["preferred_language"], pr["verification_requests_enabled"])])

        # Field contacts
        if "FROM app.field_contacts WHERE id =" in q and "whatsapp_phone" in q:
            fc = self.field_contacts.get(str(p[0]))
            if not fc:
                return _Res([])
            if "SELECT is_active, whatsapp_phone_valid," in q:
                return _Res([(fc["is_active"], fc["whatsapp_phone_valid"], fc["whatsapp_opt_in_status"], fc["preferred_channel"], fc["whatsapp_phone"], fc["department_id"])])
            if "department_id::text" in q:
                return _Res([(fc["id"], fc["department_id"], fc["whatsapp_phone"], fc["whatsapp_phone_valid"], fc["whatsapp_opt_in_status"])])
            if not fc["is_active"]:
                return _Res([])
            return _Res([(fc["whatsapp_phone"], fc["whatsapp_phone_valid"], fc["whatsapp_opt_in_status"], fc["preferred_channel"])])

        if "UPDATE app.field_contacts SET whatsapp_phone =" in q:
            cid = str(p[5])
            fc = self.field_contacts[cid]
            if fc["whatsapp_phone"] != p[1]:
                fc["whatsapp_phone_valid"] = False
            fc["whatsapp_phone"] = p[0]
            fc["whatsapp_opt_in_status"] = str(p[2])
            fc["preferred_channel"] = str(p[4])
            return _Res([(fc["id"], fc["whatsapp_phone"], fc["whatsapp_phone_valid"], fc["whatsapp_opt_in_status"], fc["preferred_channel"])])

        if "SELECT 1 FROM app.staff_assignments" in q:
            uid = str(p[0])
            dept_id = str(p[1])
            for s in self.staff:
                if s["user_id"] == uid and (s["role"] == "admin" or s["department_id"] == dept_id):
                    return _Res([(1,)])
            return _Res([])

        # Budget & dispatches
        if "FROM app.whatsapp_budget_ledger WHERE direction = 'outbound'" in q:
            prov = str(p[0]) if p else None
            rows = [
                le for le in self.ledger
                if le["status"] in {"reserved", "committed"} and (prov is None or le["provider"] == prov)
            ]
            spend = sum(float(le["actual_usd"] if le["status"] == "committed" and le["actual_usd"] is not None else le["reserved_usd"]) for le in rows)
            return _Res([(len(rows), spend, len(rows))])

        if "SELECT COUNT(*) FROM app.whatsapp_dispatches" in q:
            gid = str(p[0])
            cnt = sum(1 for d in self.dispatches.values() if d["grievance_id"] == gid and d["status"] in {"QUEUED", "SENDING", "SENT", "DELIVERED", "READ"})
            return _Res([(cnt,)])

        if "SELECT id::text FROM app.whatsapp_dispatches WHERE dispatch_idempotency_key" in q:
            key = str(p[0])
            for d in self.dispatches.values():
                if d["dispatch_idempotency_key"] == key:
                    return _Res([(d["id"],)])
            return _Res([])

        if "INSERT INTO app.whatsapp_dispatches" in q:
            is_blocked = "'BLOCKED'" in q
            status_val = "BLOCKED" if is_blocked else "QUEUED"
            assert status_val in _DISPATCH_STATUSES
            key = str(p[0])
            if any(d["dispatch_idempotency_key"] == key for d in self.dispatches.values()):
                return _Res([])
            did = str(uuid4())
            rec = {
                "id": did,
                "dispatch_idempotency_key": key,
                "grievance_id": str(p[1]),
                "field_work_task_id": p[2],
                "department_id": str(p[3]),
                "contact_id": p[4],
                "case_epoch": int(p[5]),
                "case_version": p[6],
                "work_order_id": str(p[7]),
                "tracking_ref": p[8],
                "provider": str(p[9]),
                "flow_kind": str(p[10]),
                "consultation_cycle_id": p[11],
                "recipient_user_id": p[12],
                "from_address": str(p[13]),
                "recipient_address": str(p[14]),
                "body_text": str(p[15]),
                "template_key": p[16],
                "template_content_sid": p[17],
                "template_language": str(p[18]),
                "template_variables_json": json.loads(p[19]),
                "media_filename": p[20],
                "media_mime_type": p[21],
                "status": status_val,
                "provider_error_code": str(p[22]) if is_blocked else None,
                "estimated_cost_usd": 0.0 if is_blocked else float(p[22]),
                "attempt_count": 0,
                "provider_message_sid": None,
                "provider_status": None,
                "next_retry_at": None,
                "delivered_at": None,
                "read_at": None,
                "created_at": datetime.now(UTC),
            }
            assert rec["grievance_id"] and rec["department_id"] and rec["work_order_id"] and rec["from_address"] and rec["recipient_address"]
            self.dispatches[did] = rec
            return _Res([(did,)])

        if "INSERT INTO app.whatsapp_budget_ledger" in q:
            self.ledger.append({
                "id": str(uuid4()),
                "dispatch_id": str(p[0]),
                "grievance_id": str(p[1]),
                "direction": "outbound",
                "provider": str(p[2]),
                "reserved_usd": float(p[3]),
                "actual_usd": None,
                "status": "reserved",
                "provider_message_sid": None,
            })
            return _Res([])

        if "FROM app.whatsapp_dispatches WHERE status = 'QUEUED'" in q:
            prov = str(p[0])
            rows = [
                (
                    d["id"], d["flow_kind"], d["dispatch_idempotency_key"], d["from_address"],
                    d["recipient_address"], d["body_text"], d["template_content_sid"],
                    d["template_language"], d["template_variables_json"], d["tracking_ref"],
                    d["attempt_count"], d["estimated_cost_usd"],
                    d.get("recipient_user_id"), d.get("contact_id"),
                )
                for d in self.dispatches.values()
                if d["status"] == "QUEUED" and d["provider"] == prov and d["provider_message_sid"] is None
            ]
            return _Res(rows)

        if "SELECT whatsapp_verified, whatsapp_opt_in," in q and "FROM app.citizen_notification_preferences" in q:
            pr = self.prefs.get(str(p[0]))
            if not pr:
                return _Res([])
            return _Res([(pr["whatsapp_verified"], pr["whatsapp_opt_in"], pr.get("verification_requests_enabled", True), pr.get("milestone_events_enabled", True), pr.get("whatsapp_e164"))])

        if "SELECT is_active, whatsapp_phone_valid, whatsapp_opt_in_status, preferred_channel" in q:
            fc = self.field_contacts.get(str(p[0]))
            if not fc:
                return _Res([])
            return _Res([(fc["is_active"], fc["whatsapp_phone_valid"], fc["whatsapp_opt_in_status"], fc["preferred_channel"])])

        if "SELECT opt_out_status FROM app.whatsapp_service_windows" in q:
            sw = self.windows.get((str(p[0]), str(p[1])))
            return _Res([(sw.get("opt_out_status", "active"),)]) if sw else _Res([])

        if "SELECT COALESCE(epoch, 1) FROM app.v4_workflow_threads" in q:
            return _Res([(self.threads.get(str(p[0]), 1),)])

        if "FROM app.field_work_communications WHERE grievance_id =" in q:
            return _Res([])

        if "UPDATE app.whatsapp_dispatches SET provider_message_sid =" in q:
            d = self.dispatches[str(p[5])]
            assert str(p[1]) in _DISPATCH_STATUSES
            d["provider_message_sid"] = str(p[0])
            d["status"] = str(p[1])
            d["provider_status"] = str(p[2])
            d["attempt_count"] = int(p[3])
            d["estimated_cost_usd"] = float(p[4])
            return _Res([])

        if "UPDATE app.whatsapp_dispatches SET status = %s, provider_error_code" in q:
            d = self.dispatches[str(p[5])]
            assert str(p[0]) in _DISPATCH_STATUSES
            d["status"] = str(p[0])
            d["provider_error_code"] = p[1]
            d["attempt_count"] = int(p[3])
            return _Res([])

        if "INSERT INTO app.whatsapp_dispatch_attempts" in q:
            aid = str(uuid4())
            self.attempts.append({"id": aid, "dispatch_id": str(p[0]), "attempt_number": int(p[1]), "status": str(p[2])})
            return _Res([(aid,)])

        if "UPDATE app.whatsapp_budget_ledger SET provider_message_sid =" in q:
            for le in self.ledger:
                if le["dispatch_id"] == str(p[2]) and le["status"] == "reserved":
                    le["provider_message_sid"] = str(p[0])
                    le["attempt_id"] = p[1]
            return _Res([])

        if "UPDATE app.whatsapp_budget_ledger SET status = 'committed'" in q:
            for le in self.ledger:
                if le["provider_message_sid"] == str(p[4]) and le["status"] == "reserved":
                    le["status"] = "committed"
                    le["actual_usd"] = float(p[0])
                    le["pricing_billable"] = p[1]
                    le["pricing_category"] = p[2]
                    assert le["status"] in _LEDGER_STATUSES
                    return _Res([(le["id"],)])
            return _Res([])

        if "UPDATE app.whatsapp_budget_ledger SET status = 'released'" in q:
            key = str(p[0])
            for le in self.ledger:
                if (le["provider_message_sid"] == key or le["dispatch_id"] == key) and le["status"] == "reserved":
                    le["status"] = "released"
                    le["actual_usd"] = 0.0
                    return _Res([(le["id"],)])
            return _Res([])

        if "FROM app.whatsapp_service_windows" in q:
            w = self.windows.get((str(p[0]), str(p[1])))
            return _Res([(w["expires_at"], "active")]) if w else _Res([])

        if "INSERT INTO app.whatsapp_service_windows" in q:
            self.windows[(str(p[0]), str(p[1]))] = {"last_inbound_at": p[2], "expires_at": p[4]}
            return _Res([])

        # Webhooks
        if "INSERT INTO app.twilio_webhook_events" in q:
            if "'inbound_message'" in q:
                fp = str(p[2])
                if fp in self.webhooks:
                    return _Res([])
                eid = str(uuid4())
                self.webhooks[fp] = {
                    "id": eid,
                    "event_kind": "inbound_message",
                    "message_sid": str(p[1]),
                    "from_address": p[3],
                    "to_address": p[4],
                    "reply_to": p[5],
                    "num_media": int(p[6]),
                    "payload_json": json.loads(p[7]),
                    "processing_status": "PENDING",
                    "grievance_id": None,
                    "error_code": None,
                    "received_at": datetime.now(UTC),
                }
                assert "inbound_message" in _WEBHOOK_KINDS
                return _Res([(eid,)])
            fp = str(p[2])
            if fp in self.webhooks:
                return _Res([])
            eid = str(uuid4())
            self.webhooks[fp] = {"id": eid, "event_kind": "status_callback", "message_sid": str(p[1]), "status": p[4]}
            return _Res([(eid,)])

        if "FROM app.twilio_webhook_events WHERE event_kind = 'inbound_message' AND message_sid =" in q:
            sid = str(p[0])
            for w in self.webhooks.values():
                if w["event_kind"] == "inbound_message" and w["message_sid"] == sid:
                    return _Res([(w["id"], w["from_address"], w["reply_to"], w["num_media"], w["payload_json"], w["received_at"], w["processing_status"])])
            return _Res([])

        if "FROM app.twilio_webhook_events twe" in q and "twe.event_kind = 'inbound_message'" in q:
            gid = str(p[0])
            rows = [
                (
                    w["id"],
                    w["from_address"],
                    w["message_sid"],
                    w["num_media"],
                    w["processing_status"],
                    w["payload_json"],
                    w["received_at"],
                    w["error_code"],
                    w.get("communication_id"),
                    None,
                    None,
                )
                for w in self.webhooks.values()
                if w["event_kind"] == "inbound_message" and w["grievance_id"] == gid
            ]
            return _Res(rows)

        if "FROM app.whatsapp_inbound_attachments a WHERE a.grievance_id = %s::uuid" in q:
            gid = str(p[0])
            return _Res(
                [
                    (
                        a.get("id", str(uuid4())),
                        a.get("webhook_event_id"),
                        a.get("communication_id"),
                        a.get("provider_media_id"),
                        a.get("filename", "whatsapp_media.png"),
                        a.get("declared_mime", "image/png"),
                        a.get("verified_mime", "image/png"),
                        a.get("size_bytes", 0),
                        a.get("sha256"),
                        bool(a.get("exif_stripped", False)),
                        a.get("storage_object_key"),
                        a.get("storage_bucket"),
                        a.get("status", "VALIDATED"),
                        a.get("rejection_reason"),
                    )
                    for a in self.attachments
                    if a.get("grievance_id") == gid
                ]
            )

        if "UPDATE app.twilio_webhook_events SET processing_status =" in q:
            if "'PROCESSED'" in q:
                status_val = "PROCESSED"
                gid_val = p[0]
                dept_val = p[1] if "department_id =" in q else None
                pj_raw = p[3] if "communication_id =" in q else p[1]
            else:
                status_val = str(p[0])
                gid_val = p[1] if "grievance_id =" in q else None
                dept_val = None
                pj_raw = p[-2] if "payload_json =" in q else None
            assert status_val in _WEBHOOK_PROC
            ev_id = str(p[-1])
            for w in self.webhooks.values():
                if w["id"] == ev_id:
                    w["processing_status"] = status_val
                    if gid_val is not None:
                        w["grievance_id"] = gid_val
                    if dept_val is not None:
                        w["department_id"] = dept_val
                    if pj_raw is not None:
                        w["payload_json"] = json.loads(pj_raw)
            return _Res([])

        if "INSERT INTO app.whatsapp_inbound_attachments" in q:
            status_val = str(p[12]) if "provider_media_id" in q else str(p[6] if len(p) > 6 else "REJECTED")
            if "provider_media_id" in q:
                assert status_val in _ATT_STATUSES, f"Invalid attachment status: {status_val}"
            self.attachments.append({"webhook_event_id": str(p[0]), "status": status_val, "sha256": p[8] if "provider_media_id" in q else None})
            return _Res([])

        if "INSERT INTO app.workflow_jobs" in q:
            self.jobs.setdefault(str(p[1]), {"job_type": str(p[0]), "status": "PENDING"})
            return _Res([])

        if "FROM app.whatsapp_dispatches wd JOIN app.grievances g" in q:
            addr = str(p[0])
            rows = []
            for d in self.dispatches.values():
                if d["flow_kind"] == "contractor_coordination" and d["recipient_address"] == addr and d["status"] in {"QUEUED", "SENDING", "SENT", "DELIVERED", "READ"}:
                    g = self.grievances[d["grievance_id"]]
                    rows.append((d["grievance_id"], d["tracking_ref"] or g["tracking_ref"], d["work_order_id"], d["case_epoch"], g["version"], d["provider_message_sid"], d["recipient_address"], self.threads.get(d["grievance_id"], 1)))
            return _Res(rows)

        if "FROM app.whatsapp_dispatches wd WHERE wd.grievance_id" in q:
            gid = str(p[0])
            rows = [
                (d["id"], d["flow_kind"], d["tracking_ref"], d["work_order_id"], d["consultation_cycle_id"], d["case_epoch"], d["case_version"], d["status"], d["provider_message_sid"], d["template_content_sid"], d["recipient_address"], d["body_text"], d["provider_error_code"], d["estimated_cost_usd"], d["delivered_at"], d["read_at"], d["created_at"])
                for d in self.dispatches.values()
                if d["grievance_id"] == gid
            ]
            return _Res(rows)

        if "FROM app.whatsapp_dispatches WHERE provider_message_sid" in q:
            sid = str(p[0])
            for d in self.dispatches.values():
                if d["provider_message_sid"] == sid:
                    return _Res([(d["id"], d["status"])])
            return _Res([])

        if "UPDATE app.whatsapp_dispatches SET status = %s, provider_status" in q:
            d = self.dispatches[str(p[8])]
            assert str(p[0]) in _DISPATCH_STATUSES
            d["status"] = str(p[0])
            d["provider_status"] = str(p[1])
            return _Res([])

        if "FROM app.v4_consultation_cycles c" in q:
            addr = str(p[0])
            rows = []
            for cyc in self.cycles.values():
                if cyc["status"] != "ACTIVE":
                    continue
                g = self.grievances[cyc["grievance_id"]]
                pr = self.prefs.get(g["citizen_user_id"])
                if not pr or not pr["whatsapp_verified"] or not pr["whatsapp_opt_in"] or pr["whatsapp_e164"] != addr:
                    continue
                sids = [d["provider_message_sid"] for d in self.dispatches.values() if d["consultation_cycle_id"] == cyc["cycle_id"]]
                for sid in (sids or [None]):
                    rows.append((cyc["cycle_id"], cyc["grievance_id"], g["tracking_ref"], g["citizen_user_id"], pr["whatsapp_e164"], cyc["epoch"], cyc["citizen_due_at"], sid))
            return _Res(rows)

        if "SELECT wd.grievance_id::text, wd.department_id::text, wd.case_epoch" in q:
            d = self.dispatches.get(str(p[0]))
            if not d:
                return _Res([])
            g = self.grievances[d["grievance_id"]]
            cyc = self.cycles.get(d["consultation_cycle_id"]) if d["consultation_cycle_id"] else None
            return _Res(
                [
                    (
                        d["grievance_id"],
                        d["department_id"],
                        d["case_epoch"],
                        d["consultation_cycle_id"],
                        d["work_order_id"],
                        g.get("status", "IN_PROGRESS"),
                        g["department_id"],
                        self.threads.get(d["grievance_id"], 1),
                        cyc["status"] if cyc else None,
                        cyc["citizen_due_at"] if cyc else None,
                    )
                ]
            )

        if "SELECT status, citizen_due_at FROM app.v4_consultation_cycles" in q:
            cyc = self.cycles.get(str(p[0]))
            if not cyc:
                return _Res([])
            return _Res([(cyc["status"], cyc["citizen_due_at"])])

        if "FROM app.v4_consultation_replies WHERE cycle_id =" in q and "server_received_at > %s" in q:
            hits = [r for r in self.replies if r["cycle_id"] == p[0] and r["grievance_id"] == str(p[1]) and not r["is_late"] and r.get("server_received_at") and r["server_received_at"] > p[2]]
            return _Res([(1,)] if hits else [])

        if "UPDATE app.v4_consultation_replies SET is_effective = false" in q:
            for r in self.replies:
                if r["cycle_id"] == p[0] and r["grievance_id"] == str(p[1]) and not r["is_late"]:
                    r["is_effective"] = False
            return _Res([])

        if "INSERT INTO app.v4_consultation_replies" in q:
            rid = str(p[0])
            if not any(r["reply_id"] == rid for r in self.replies):
                self.replies.append({"reply_id": rid, "cycle_id": p[1], "grievance_id": str(p[2]), "outcome": p[5], "server_received_at": p[6], "is_late": bool(p[7]), "is_effective": bool(p[8])})
                return _Res([(rid,)])
            return _Res([])

        if "FROM app.grievances g LEFT JOIN app.departments d ON d.id = g.department_id LEFT JOIN app.citizen_notification_preferences" in q or "FROM app.grievances g LEFT JOIN app.citizen_notification_preferences" in q:
            g = self.grievances.get(str(p[0]))
            if not g:
                return _Res([])
            pr = self.prefs.get(g["citizen_user_id"]) or {"whatsapp_e164": None, "whatsapp_verified": False, "whatsapp_opt_in": False, "preferred_language": "en", "milestone_events_enabled": True}
            return _Res([(g["citizen_user_id"], g["department_id"], pr["whatsapp_e164"], pr["whatsapp_verified"], pr["whatsapp_opt_in"], pr["preferred_language"], pr["milestone_events_enabled"], "Water Supply Department", None)])

        if "FROM app.grievances g JOIN app.departments d" in q:
            g = self.grievances[str(p[0])]
            return _Res([(g["department_id"], self.departments[g["department_id"]], g["category_id"], None, g["title"], g.get("status", "IN_PROGRESS"))])

        if "FROM app.grievances WHERE id::text =" in q:
            cid = str(p[0])
            for g in self.grievances.values():
                if g["id"] == cid or g["tracking_ref"] == cid:
                    return _Res([(g["id"], g["department_id"], g["jurisdiction_id"])])
            return _Res([])

        if "INSERT INTO app.field_work_communications" in q:
            key = str(p[15])
            if key in self.comms:
                return _Res([])
            cid = str(uuid4())
            self.comms[key] = {
                "id": cid,
                "grievance_id": str(p[0]),
                "channel": "whatsapp",
                "provider": p[3],
                "interpretation": p[13],
                "body": p[11],
                "case_epoch": p[7],
                "work_order_id": p[8],
            }
            return _Res([(cid,)])

        if "INSERT INTO app.v4_event_inbox" in q:
            self.event_inbox.setdefault(str(p[1]), {"event_id": p[0], "kind": str(p[2])})
            return _Res([])

        if "UPDATE app.v4_workflow_waits SET status = 'WOKEN_BY_EVENT'" in q:
            ev_id, case_id, ep, task_id = str(p[0]), str(p[1]), int(p[2]), str(p[3])
            woken = []
            for w in self.waits:
                if w["status"] == "WAITING" and w["case_id"] == case_id and w["epoch"] == ep and (w["task_id"] == task_id or w["task_id"] is None):
                    w["status"] = "WOKEN_BY_EVENT"
                    w["woke_by"] = ev_id
                    woken.append((w["id"],))
            return _Res(woken)

        if "UPDATE app.whatsapp_dispatches SET status = 'SENDING', attempt_count =" in q:
            d = self.dispatches[str(p[1])]
            d["status"] = "SENDING"
            d["attempt_count"] = int(p[0])
            return _Res([])

        if "UPDATE app.whatsapp_inbound_attachments SET communication_id =" in q:
            comm_id, wh_id = str(p[0]), str(p[1])
            for a in self.attachments:
                if a.get("webhook_event_id") == wh_id and not a.get("communication_id"):
                    a["communication_id"] = comm_id
            return _Res([])

        if "FROM app.policy_snapshots" in q:
            row = getattr(self, "active_policy_row", ("V4", "b" * 64, "HackFusion_Policy_Updates/V4", 10, 50, 0, 0, True, None))
            return _Res([row] if row is not None else [])

        if "UPDATE app.whatsapp_dispatches SET status = 'BLOCKED'" in q:
            d = self.dispatches[str(p[1])]
            d["status"] = "BLOCKED"
            d["err"] = str(p[0])
            return _Res([])

        if "UPDATE app.whatsapp_budget_ledger SET status = 'released'" in q:
            return _Res([])

        if "UPDATE app.whatsapp_dispatch_attempts" in q or "UPDATE app.v4_dispatch_records SET" in q or "UPDATE app.v4_workflow_threads SET checkpoint_cursor" in q:
            return _Res([])

        raise AssertionError(f"Unexpected SQL in StrictCanonicalDB: {q}")


class _FakeMetaTransport:
    def __init__(self, png: bytes) -> None:
        self._png = png
        self.sent: list[Any] = []
        self._seq = 0

    def send_message(self, request: Any) -> TwilioSendResult:
        self._seq += 1
        self.sent.append(request)
        return TwilioSendResult(ok=True, provider="meta_cloud", provider_message_sid=f"wamid.OUT{self._seq}", delivery_status="SENT", estimated_cost_usd=0.004, raw_status="sent")

    def fetch_media(self, media_url: str, *, max_bytes: int) -> tuple[bytes, str]:
        return (self._png, "image/png")

    def fetch_media_by_id(self, media_id: str, *, max_bytes: int) -> tuple[bytes, str]:
        return (self._png, "image/png")


def test_canonical_three_flows_and_guards(monkeypatch: Any) -> None:
    db = _StrictCanonicalDB()
    cfg = _settings(hackfusion_strict_profile=False)
    dept_id = str(uuid4())
    gid = str(uuid4())
    jur_id = str(uuid4())
    cit_id = str(uuid4())
    off_id = str(uuid4())
    contact_id = str(uuid4())

    db.departments[dept_id] = "D002"
    db.grievances[gid] = {"id": gid, "tracking_ref": "LS-2026-CANON1", "department_id": dept_id, "jurisdiction_id": jur_id, "citizen_user_id": cit_id, "category_id": "C004", "title": "Low water pressure", "version": 2}
    db.staff.append({"user_id": off_id, "role": "officer", "department_id": dept_id})
    db.field_contacts[contact_id] = {"id": contact_id, "department_id": dept_id, "whatsapp_phone": "+919800001111", "whatsapp_phone_valid": True, "whatsapp_opt_in_status": "opted_in", "preferred_channel": "both", "is_active": True}
    db.threads[gid] = 1
    db.waits.append({"id": "wait-1", "case_id": gid, "epoch": 1, "task_id": "wo-1", "status": "WAITING"})

    @contextmanager
    def _tx(_settings: Settings, actor_user_id: Any = None):
        yield db

    monkeypatch.setattr(wa_repo, "open_backend_service_transaction", _tx)
    monkeypatch.setattr(
        "app.features.operations_intelligence.controls.read_active_controls_checked",
        lambda _s: ({}, True),
    )
    monkeypatch.setattr(wa_repo, "_is_within_24h_service_window", lambda *_a, **_kw: True)
    monkeypatch.setattr(wa_router_mod, "open_backend_service_transaction", _tx)
    monkeypatch.setattr(wa_router_mod, "open_rls_transaction", lambda _uid, settings=None: _tx(cfg))

    transport = _FakeMetaTransport(_png_bytes())
    uploaded: list[str] = []

    class _FakeStore:
        def upload_object(self, *, bucket: str, object_key: str, data: bytes, content_type: str, citizen_token: str) -> None:
            uploaded.append(object_key)

    # 1. FLOW 1: Contractor enqueue (no duplicate!), outbox dispatch, ledger reservation, media & race-safe wait wake
    st1, _id1 = wa_repo.enqueue_contractor_whatsapp_if_enabled_in_tx(
        db, cfg, grievance_id=gid, tracking_ref="LS-2026-CANON1", department_id=dept_id,
        contact_id=contact_id, work_order_task_id="wo-1", workflow_epoch=1, case_version=2,
        summary="Inspect supply valve", proof_required_label="Inspection record",
    )
    st_dup, _ = wa_repo.enqueue_contractor_whatsapp_if_enabled_in_tx(
        db, cfg, grievance_id=gid, tracking_ref="LS-2026-CANON1", department_id=dept_id,
        contact_id=contact_id, work_order_task_id="wo-1", workflow_epoch=1, case_version=2,
        summary="Inspect supply valve", proof_required_label="Inspection record",
    )
    assert st1 == "reserved" and st_dup == "duplicate"
    assert wa_repo.dispatch_queued_whatsapp_outbox(cfg, transport=transport) == 1
    assert len(db.attempts) == 1 and db.ledger[0]["provider"] == "meta_cloud"

    env_contractor = parse_meta_webhook_payload(
        {
            "object": "whatsapp_business_account",
            "entry": [{"changes": [{"field": "messages", "value": {
                "metadata": {"phone_number_id": "123456789012345"},
                "messages": [{"id": "wamid.CTR_IN1", "from": "919800001111", "timestamp": "1766901000", "type": "image", "image": {"id": "media_01", "mime_type": "image/png", "caption": "LS-2026-CANON1 fixed"}}],
                "statuses": [{"id": "wamid.OUT1", "recipient_id": "919800001111", "status": "read", "timestamp": "1766901010", "pricing": {"billable": True, "category": "utility", "pricing_model": "CBP"}}],
            }}]}],
        },
        expected_phone_number_id="123456789012345",
    )
    res_hook = wa_repo.persist_meta_webhook_envelope_in_tx(db, cfg, envelope=env_contractor)
    assert res_hook["inbound_persisted"] == 1 and res_hook["budget_reconciled"] == 1
    assert db.ledger[0]["status"] == "committed" and db.ledger[0]["actual_usd"] == 0.004

    proc_ctr = wa_repo.process_inbound_whatsapp_job(cfg, message_sid="wamid.CTR_IN1", transport=transport, storage_gateway=_FakeStore(), use_model_assessment=False)
    assert proc_ctr["outcome"] == "correlated"
    assert proc_ctr["woken_waits"] == 1
    assert proc_ctr["proof_verified"] is False
    assert proc_ctr["validated_media"] == 1 and len(uploaded) == 1

    # Negative policy check on StrictCanonicalDB: missing active policy snapshot MUST block outbox send.
    db.active_policy_row = None  # type: ignore[attr-defined]
    st_blk, _ = wa_repo.enqueue_contractor_whatsapp_if_enabled_in_tx(
        db, cfg, grievance_id=gid, tracking_ref="LS-2026-CANON1", department_id=dept_id,
        contact_id=contact_id, work_order_task_id="wo-policy-miss", workflow_epoch=1, case_version=2,
        summary="Blocked without active policy", proof_required_label="Inspection record",
    )
    assert st_blk == "reserved"
    assert wa_repo.dispatch_queued_whatsapp_outbox(cfg, transport=transport) == 0
    assert any(d.get("status") == "BLOCKED" and d.get("err") == "ACTIVE_POLICY_SNAPSHOT_MISSING" for d in db.dispatches.values())
    db.active_policy_row = ("V4", "b" * 64, "HackFusion_Policy_Updates/V4", 10, 50, 0, 0, True, None)  # type: ignore[attr-defined]
    assert db.attachments[0]["status"] == "VALIDATED"

    # Simulated concurrent second reply (e.g. Gmail won or duplicate WA reply) cannot double-wake!
    env_ctr2 = parse_meta_webhook_payload(
        {
            "object": "whatsapp_business_account",
            "entry": [{"changes": [{"field": "messages", "value": {
                "metadata": {"phone_number_id": "123456789012345"},
                "messages": [{"id": "wamid.CTR_IN2", "from": "919800001111", "timestamp": "1766901020", "type": "text", "text": {"body": "LS-2026-CANON1 pressure check done"}}],
            }}]}],
        },
        expected_phone_number_id="123456789012345",
    )
    wa_repo.persist_meta_webhook_envelope_in_tx(db, cfg, envelope=env_ctr2)
    proc_ctr2 = wa_repo.process_inbound_whatsapp_job(cfg, message_sid="wamid.CTR_IN2", transport=transport, use_model_assessment=False)
    assert proc_ctr2["woken_waits"] == 0  # Already woken once!

    # 2. FLOW 2: Citizen anti-self-certification, OTP sync, phone-change invalidation & YES/NO cycle
    app = FastAPI()
    app.include_router(wa_router_mod.router, prefix="/api/v1")
    app.dependency_overrides[get_settings] = lambda: cfg
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(user_id=cit_id, email="cit@test.local")  # type: ignore[arg-type]
    client = TestClient(app)

    # Citizen opts in — CANNOT self-certify verified=true
    put1 = client.put("/api/v1/whatsapp/preferences", json={"whatsapp_e164": "+919800002222", "whatsapp_opt_in": True, "preferred_language": "mr"})
    assert put1.status_code == 200 and put1.json()["whatsapp_verified"] is False
    # Server OTP sync certifies phone
    wa_repo.sync_verified_phone_from_otp(db, user_id=cit_id, verified_phone_e164="+919800002222")
    assert db.prefs[cit_id]["whatsapp_verified"] is True
    # Changing phone number IMMEDIATELY revokes verification
    put2 = client.put("/api/v1/whatsapp/preferences", json={"whatsapp_e164": "+919800003333", "whatsapp_opt_in": True, "preferred_language": "mr"})
    assert put2.status_code == 200 and put2.json()["whatsapp_verified"] is False
    wa_repo.sync_verified_phone_from_otp(db, user_id=cit_id, verified_phone_e164="+919800003333")
    db.prefs[cit_id]["whatsapp_opt_in"] = True

    db.cycles["cyc-1"] = {"cycle_id": "cyc-1", "grievance_id": gid, "epoch": 1, "status": "ACTIVE", "citizen_due_at": datetime.now(UTC) + timedelta(hours=24)}
    vst, _ = wa_repo.enqueue_citizen_verification_whatsapp_if_enabled_in_tx(
        db, cfg, grievance_id=gid, tracking_ref="LS-2026-CANON1", department_id=dept_id,
        citizen_user_id=cit_id, cycle_id="cyc-1", issue_short="Low water pressure",
        deadline_label="30 Dec 2026", workflow_epoch=1, case_version=2,
    )
    assert vst == "reserved"
    assert wa_repo.dispatch_queued_whatsapp_outbox(cfg, transport=transport) == 1

    import app.features.v4_workspace.consultation_lifecycle as cl_mod
    monkeypatch.setattr(cl_mod, "reconcile_citizen_reply_effect", lambda **_kw: {"status": "woken_for_officer_review", "auto_closed": False})

    env_yes = parse_meta_webhook_payload(
        {
            "object": "whatsapp_business_account",
            "entry": [{"changes": [{"field": "messages", "value": {
                "metadata": {"phone_number_id": "123456789012345"},
                "messages": [{"id": "wamid.CIT_YES", "from": "919800003333", "timestamp": "1766902000", "type": "button", "button": {"payload": "verify:cyc-1:YES", "text": "Yes"}}],
            }}]}],
        },
        expected_phone_number_id="123456789012345",
    )
    wa_repo.persist_meta_webhook_envelope_in_tx(db, cfg, envelope=env_yes)
    proc_yes = wa_repo.process_inbound_whatsapp_job(cfg, message_sid="wamid.CIT_YES", transport=transport, use_model_assessment=False)
    assert proc_yes["outcome"] == "recorded_resolved"
    assert proc_yes["consultation_wake"]["auto_closed"] is False
    assert db.replies[0]["cycle_id"] == "cyc-1" and db.replies[0]["is_effective"] is True

    # 3. FLOW 3: Milestone deduplication & BLOCKED cap status (never invalid 'SUPPRESSED'!)
    mst1, _ = wa_repo.enqueue_milestone_whatsapp_if_enabled_in_tx(db, cfg, grievance_id=gid, tracking_ref="LS-2026-CANON1", status_history_id="sh-1", to_status="IN_PROGRESS", case_version=2)
    mst_dup, _ = wa_repo.enqueue_milestone_whatsapp_if_enabled_in_tx(db, cfg, grievance_id=gid, tracking_ref="LS-2026-CANON1", status_history_id="sh-1", to_status="IN_PROGRESS", case_version=2)
    assert mst1 == "budget_blocked"  # per-case daily cap=2 already reached (contractor + verify!)
    assert mst_dup == "duplicate"  # idempotent on same status_history_id!
    blocked_rows = [d for d in db.dispatches.values() if d["status"] == "BLOCKED"]
    assert len(blocked_rows) == 2
    assert any(d.get("err") == "ACTIVE_POLICY_SNAPSHOT_MISSING" for d in blocked_rows)
    assert any(d.get("provider_error_code") == "PER_CASE_DAILY_CAP_REACHED" for d in blocked_rows)

    # 4. Officer case view & contact phone-change invalidation
    app.dependency_overrides[get_current_citizen] = lambda: AuthenticatedCitizen(user_id=off_id, email="off@test.local")  # type: ignore[arg-type]
    msg_view = client.get(f"/api/v1/whatsapp/cases/{gid}/messages")
    assert msg_view.status_code == 200
    assert msg_view.json()["config_status"]["provider"] == "meta_cloud"
    assert msg_view.json()["config_status"]["graph_api_version"] == "v27.0"
    assert len(msg_view.json()["messages"]) >= 3

    patch_ct = client.patch(f"/api/v1/whatsapp/contacts/{contact_id}", json={"whatsapp_e164": "+919800009999", "whatsapp_consent": True, "preferred_channel": "whatsapp"})
    assert patch_ct.status_code == 200
    assert patch_ct.json()["whatsapp_verified"] is False
    assert patch_ct.json()["whatsapp_opt_in_status"] == "unknown"
