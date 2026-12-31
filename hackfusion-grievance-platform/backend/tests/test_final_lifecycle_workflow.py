"""Deterministic end-to-end verification of the LokSuno final citizen/officer/worker lifecycle.

Verifies all 13 required scenarios without changing existing Email or WhatsApp formats.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.core.config import Settings
from app.features.communications.recipient_resolver import ResolvedDispatchDecision
from app.features.communications.schemas import ResolveDispatchRequest
from app.features.communications.service import CommunicationOrchestrationService
from app.features.contractor_automation.safety_helpers import evaluate_gps_proximity
from app.features.contractor_automation.service import (
    notify_officer_no_worker_in_tx,
    resolve_department_workers,
)

ROOT = Path(__file__).resolve().parents[2]
WF_DIR = ROOT / "n8n" / "workflows"


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "_env_file": None,
        "app_env": "development",
        "frontend_base_url": "http://127.0.0.1:5173",
        "communications_action_token_secret": "unit-test-secret-at-least-32-chars-long",
        "voice_webhook_secret": "unit-test-receipt-secret-at-least-32-chars",
        "meta_whatsapp_template_status_name": "loksuno_case_update",
        "meta_whatsapp_template_contractor_name": "loksuno_contracter_task",
        "meta_whatsapp_template_language": "en",
    }
    base.update(overrides)
    return Settings(**base)


class _StubResolver:
    def __init__(self, decision: ResolvedDispatchDecision) -> None:
        self._decision = decision

    def resolve_citizen(self, **_: object) -> ResolvedDispatchDecision:
        return self._decision

    def resolve_officer(self, **_: object) -> ResolvedDispatchDecision:
        return self._decision

    def resolve_field_delegate(self, **_: object) -> ResolvedDispatchDecision:
        return self._decision

    def resolve_contractor(self, **_: object) -> ResolvedDispatchDecision:
        return self._decision


def _citizen_decision(status: str) -> ResolvedDispatchDecision:
    return ResolvedDispatchDecision(
        allowed=True,
        audience="citizen",
        channel="whatsapp",
        recipient_id=str(uuid.uuid4()),
        recipient_name="Test Citizen",
        recipient_email="citizen@example.com",
        recipient_phone_e164="+919022434807",
        grievance_id=str(uuid.uuid4()),
        tracking_ref="LS-2026-LIFECYCLE-1",
        status=status,
        updated_at=datetime.now(UTC),
        department_name="Public Works Department",
        safe_summary="Update on your grievance.",
        # Deliberately populate internal fields to verify citizen redaction strips them!
        assignment_id="secret-assign-id",
        work_order_number="WO-INTERNAL-99",
        location_text="19.1383, 77.3210",
        map_url="https://www.google.com/maps?q=19.1383,77.3210",
        required_action="Internal contractor instruction",
        visit_window="10:00-12:00",
    )


# 1 & 2. Citizen registration & progress: NO feedback link, NO internal worker/GPS leak
def test_citizen_non_resolved_has_no_feedback_link_or_internal_leaks() -> None:
    for st in ("REPORTED", "SUBMITTED", "ASSIGNED", "IN_PROGRESS", "RESOLUTION_PENDING_REVIEW"):
        svc = CommunicationOrchestrationService(
            _settings(), resolver=_StubResolver(_citizen_decision(st))
        )
        res = svc.resolve_dispatch(
            ResolveDispatchRequest(
                audience="citizen",
                channel="whatsapp",
                grievance_id=str(uuid.uuid4()),
            )
        )
        assert res.allowed is True
        assert res.receipt_url is None, f"Feedback/receipt link MUST be hidden for status={st}"
        assert res.track_url is not None
        assert res.assignment_id is None
        assert res.work_order_number is None
        assert res.location_text is None
        assert res.map_url is None
        assert res.portal_url is None
        assert res.required_action is None
        assert res.visit_window is None


# 13. Citizen resolution: signed feedback link IS issued ONLY on RESOLVED/CLOSED
def test_citizen_resolved_receives_signed_feedback_link_without_internal_leaks() -> None:
    for st in ("RESOLVED", "CLOSED"):
        svc = CommunicationOrchestrationService(
            _settings(), resolver=_StubResolver(_citizen_decision(st))
        )
        res = svc.resolve_dispatch(
            ResolveDispatchRequest(
                audience="citizen",
                channel="whatsapp",
                grievance_id=str(uuid.uuid4()),
            )
        )
        assert res.allowed is True
        assert res.receipt_url is not None
        assert "/receipt?ref=LS-2026-LIFECYCLE-1&token=" in res.receipt_url
        assert res.assignment_id is None
        assert res.work_order_number is None
        assert res.map_url is None
        assert res.portal_url is None
        assert res.voice_case_ref is None
        assert res.voice_cycle_id is None


# 3 & 4. Dynamic department worker lookup strictly scoped to department_id (zero hardcoding)
def test_resolve_department_workers_scopes_strictly_by_department_id() -> None:
    dept_id = uuid.uuid4()
    jur_id = uuid.uuid4()
    worker_id = uuid.uuid4()
    seen_params: list[tuple] = []

    class _Conn:
        def execute(self, sql: str, params: tuple = ()) -> MagicMock:
            assert "FROM app.field_contacts" in sql
            assert "WHERE department_id = %s" in sql
            assert "is_active = true" in sql
            seen_params.append(params)
            cur = MagicMock()
            cur.fetchall.return_value = [
                (
                    worker_id,
                    "Dept Worker",
                    "worker@example.com",
                    True,
                    "+918806275531",
                    True,
                    "opted_in",
                    jur_id,
                    "Nanded Waghala",
                    "AVAILABLE",
                )
            ]
            return cur

    workers = resolve_department_workers(_Conn(), department_id=dept_id, jurisdiction_id=jur_id)  # type: ignore[arg-type]
    assert seen_params == [(dept_id, jur_id, jur_id)]
    assert len(workers) == 1
    assert workers[0]["id"] == worker_id
    assert workers[0]["whatsapp_opt_in_status"] == "opted_in"


# 5. No valid assigned worker -> alerts the department officer
def test_no_worker_alerts_department_officer() -> None:
    officer_id = uuid.uuid4()
    gid = uuid.uuid4()
    dept_id = uuid.uuid4()
    fake_conn = MagicMock()

    with (
        patch(
            "app.features.contractor_automation.service.emit_operational_notification_in_tx"
        ) as notif_mock,
        patch(
            "app.features.communications.outbox_publisher.try_emit_domain_event_in_tx"
        ) as outbox_mock,
    ):
        notify_officer_no_worker_in_tx(
            fake_conn,
            officer_user_id=officer_id,
            grievance_id=gid,
            tracking_ref="LS-2026-NOWORKER",
            department_id=dept_id,
            department_name="Test Department",
        )
        notif_mock.assert_called_once()
        kwargs = notif_mock.call_args.kwargs
        assert kwargs["recipient_user_id"] == officer_id
        assert kwargs["template_key"] == "no_department_worker_configured"
        assert "No active available field worker" in kwargs["safe_message"]
        outbox_mock.assert_called_once()
        payload = outbox_mock.call_args.kwargs["safe_payload"]
        assert payload["reason"] == "NO_ACTIVE_DEPARTMENT_WORKER"


# 8, 9, 10, 11. 150-metre Haversine EXIF GPS verification matrix
def test_gps_150m_haversine_matrix() -> None:
    case_lat, case_lon = 19.1383, 77.3210
    # ~100 m north -> PASS
    within = evaluate_gps_proximity(
        photo_lat=19.1392,
        photo_lon=77.3210,
        case_lat=case_lat,
        case_lon=case_lon,
        max_radius_meters=150.0,
    )
    assert within.status == "WITHIN_RADIUS"
    assert within.flag_for_review is False
    assert within.distance_meters is not None and within.distance_meters <= 150.0

    # ~222 m north -> FLAGGED
    outside = evaluate_gps_proximity(
        photo_lat=19.1403,
        photo_lon=77.3210,
        case_lat=case_lat,
        case_lon=case_lon,
        max_radius_meters=150.0,
    )
    assert outside.status == "OUTSIDE_RADIUS"
    assert outside.flag_for_review is True
    assert outside.distance_meters is not None and outside.distance_meters > 150.0

    # Missing GPS metadata -> FLAGGED
    missing = evaluate_gps_proximity(
        photo_lat=None,
        photo_lon=None,
        case_lat=case_lat,
        case_lon=case_lon,
        max_radius_meters=150.0,
    )
    assert missing.status == "GPS_MISSING"
    assert missing.flag_for_review is True


# Freeze check: approved Email & WhatsApp templates remain intact in n8n workflow JSONs
def test_existing_email_and_whatsapp_formats_remain_frozen() -> None:
    wf02 = json.loads((WF_DIR / "02_citizen_email_notifications.json").read_text(encoding="utf-8"))
    wf03 = json.loads((WF_DIR / "03_worker_assignment_email.json").read_text(encoding="utf-8"))
    wf04 = json.loads(
        (WF_DIR / "04_contractor_communication_orchestrator.json").read_text(encoding="utf-8")
    )
    def _js(wf: dict, name: str) -> str:
        return next(n["parameters"]["jsCode"] for n in wf["nodes"] if n["name"] == name)

    wa02 = _js(wf02, "Shape Citizen WhatsApp Payload")
    em02 = _js(wf02, "Render Citizen Template (EN/HI/MR)")
    em03 = _js(wf03, "Compose Assignment Email")
    wa04 = _js(wf04, "Shape Contractor WhatsApp Payload")

    assert "*LOKSUNO | GRIEVANCE UPDATE*" in wa02
    assert "*LOKSUNO | GRIEVANCE RESOLVED*" in wa02
    assert "VIEW RESOLUTION &amp; CONFIRM" in em02
    assert "OPEN CONTRACTOR PORTAL" in em03
    assert "*LOKSUNO | NEW WORK ASSIGNMENT*" in wa04
    assert len([n for n in wf04["nodes"] if n.get("disabled")]) == 8


# --- Generalization: ALL real citizens & ALL departments' workers (zero hardcoding) ---


def _fake_db_ctx(conn: object):
    from contextlib import contextmanager

    @contextmanager
    def _ctx(*_a: object, **_kw: object):
        yield conn

    return _ctx


def test_is_blocked_placeholder_email_matrix() -> None:
    from app.features.communications.live_local_dispatch import _is_blocked_placeholder_email

    for blocked in (
        None,
        "",
        "not-an-email",
        "citizen@example.com",
        "worker@example.org",
        "foo@example.net",
        "demo@demo.local",
        "qa@test.local",
        "x@nanded.local",
        "x@bad.invalid",
        "x@unit.test",
        "x@sample.example",
        "x@nodot",
    ):
        assert _is_blocked_placeholder_email(blocked) is True, f"Should block {blocked!r}"

    for allowed in (
        "ananya.sharma@gmail.com",
        "kaushikkhodke.24@stvincentngp.edu.in",
        "officer@maharashtra.gov.in",
        "citizen.123@outlook.com",
    ):
        assert _is_blocked_placeholder_email(allowed) is False, f"Should allow {allowed!r}"


def test_bridge_guards_and_bounded_dedupe_keys() -> None:
    from app.features.communications import live_local_dispatch as lld

    assert lld._should_run_bridge(_settings(app_env="test")) is False
    assert lld._should_run_bridge(_settings(communication_orchestrator_mode="n8n")) is False

    orig_keys = dict(lld._SENT_KEYS)
    orig_max = lld._MAX_SENT_KEYS
    try:
        lld._SENT_KEYS.clear()
        lld._MAX_SENT_KEYS = 3
        assert lld._claim_once("k1") is True
        assert lld._claim_once("k1") is False
        assert lld._claim_once("k2") is True
        assert lld._claim_once("k3") is True
        assert lld._claim_once("k4") is True
        assert len(lld._SENT_KEYS) == 3
        assert "k1" not in lld._SENT_KEYS
        assert lld._claim_once("k1") is True
    finally:
        lld._SENT_KEYS.clear()
        lld._SENT_KEYS.update(orig_keys)
        lld._MAX_SENT_KEYS = orig_max


def _make_citizen_conn(
    *,
    citizen_uid: uuid.UUID,
    profile_phone: str | None = "+919822001122",
    wa_pref: tuple | None = None,
    suppressed: bool = False,
    revoked: bool = False,
):
    class _Cur:
        def __init__(self, row: object) -> None:
            self._row = row

        def fetchone(self) -> object:
            return self._row

    class _Conn:
        def execute(self, sql: str, _params: tuple = ()) -> _Cur:
            s = " ".join(sql.split())
            if s.startswith(("SAVEPOINT", "RELEASE SAVEPOINT", "ROLLBACK TO SAVEPOINT")):
                return _Cur(None)
            if "FROM app.grievances g" in s:
                return _Cur(
                    (
                        "LS-2026-ANY-001",
                        "Broken street drain",
                        "Drain cover damaged near market lane.",
                        "SUBMITTED",
                        datetime.now(UTC),
                        False,
                        False,
                        "Sanitation Department",
                        citizen_uid,
                        "Ananya Sharma",
                        profile_phone,
                    )
                )
            if "FROM app.consent_records" in s:
                return _Cur((1,) if revoked else None)
            if "FROM app.citizen_notification_preferences" in s:
                return _Cur(wa_pref)
            if "FROM app.resolve_notification_contact" in s:
                return _Cur(None)
            if "FROM app.notification_suppressions" in s:
                return _Cur((1,) if suppressed else None)
            raise AssertionError(f"Unexpected SQL: {s}")

    return _Conn()


def test_live_mode_dispatches_any_real_citizen_without_allowlist_restriction() -> None:
    from app.features.communications import live_local_dispatch as lld

    cid = uuid.uuid4()
    gid = uuid.uuid4()
    sent_calls: list[tuple[str, dict]] = []

    class _Runner:
        def __init__(self, _u: str, _a: str) -> None:
            pass

        def execute_subworkflow(self, wf_id: str, inputs: dict) -> str:
            sent_calls.append((wf_id, inputs))
            return f"eid-{len(sent_calls)}"

    st = _settings(
        email_delivery_mode="live",
        email_sandbox_allowlist="only-tester@gmail.com",
        whatsapp_enabled=True,
        whatsapp_send_enabled=True,
        whatsapp_recipient_allowlist="+919822001122",
    )
    conn = _make_citizen_conn(citizen_uid=cid, profile_phone="+919822001122")
    with (
        patch.object(lld, "_load_n8n_mcp_credentials", return_value=("https://mcp.example", "B")),
        patch.object(lld, "open_backend_service_transaction", _fake_db_ctx(conn)),
        patch.object(lld, "_N8nMcpRunner", _Runner),
        patch.object(
            lld,
            "_render_n8n_js_node",
            side_effect=lambda _f, node, inp, _t: (
                {
                    "to": inp["recipient_email"],
                    "subject": "LokSuno Update",
                    "html": "<p>ok</p>",
                    "text": "ok",
                    "event_id": "e1",
                    "correlation_id": "c1",
                }
                if "Template" in node
                else {"to": inp["recipient_phone_e164"], "text": "ok"}
            ),
        ),
    ):
        res = lld._dispatch_citizen_sync(
            st,
            grievance_id=gid,
            status_label="REPORTED",
            event_type="grievance.submitted",
            known_citizen_email="ananya.sharma@gmail.com",
        )

    assert res["email_execution_id"] == "eid-1"
    assert res["whatsapp_execution_id"] == "eid-2"
    assert sent_calls[0] == (lld.GMAIL_WF_ID, {**sent_calls[0][1], "to": "ananya.sharma@gmail.com"})
    assert sent_calls[0][1]["delivery_mode"] == "live"
    assert sent_calls[1][0] == lld.META_WA_WF_ID
    assert sent_calls[1][1]["to"] == "+919822001122"


def test_email_disabled_and_suppression_block_citizen_email() -> None:
    from app.features.communications import live_local_dispatch as lld

    cid = uuid.uuid4()
    gid = uuid.uuid4()

    class _Runner:
        def __init__(self, _u: str, _a: str) -> None:
            pass

        def execute_subworkflow(self, _wf_id: str, _inputs: dict) -> str:
            raise AssertionError("No workflow should be executed when email is blocked/disabled")

    for mode, suppressed, expected_skip in (
        ("disabled", False, "email_delivery_disabled"),
        ("live", True, "suppressed"),
    ):
        st = _settings(
            email_delivery_mode=mode,
            whatsapp_enabled=False,
            whatsapp_send_enabled=False,
        )
        conn = _make_citizen_conn(citizen_uid=cid, suppressed=suppressed)
        with (
            patch.object(
                lld, "_load_n8n_mcp_credentials", return_value=("https://mcp.example", "B")
            ),
            patch.object(lld, "open_backend_service_transaction", _fake_db_ctx(conn)),
            patch.object(lld, "_N8nMcpRunner", _Runner),
        ):
            res = lld._dispatch_citizen_sync(
                st,
                grievance_id=gid,
                status_label="REPORTED",
                event_type="grievance.submitted",
                known_citizen_email="ananya.sharma@gmail.com",
            )
        assert res["email_skipped"] == expected_skip
        assert "email_execution_id" not in res


def test_citizen_whatsapp_preference_opt_out_and_override() -> None:
    from app.features.communications import live_local_dispatch as lld

    cid = uuid.uuid4()
    gid = uuid.uuid4()
    sent_phones: list[str] = []

    class _Runner:
        def __init__(self, _u: str, _a: str) -> None:
            pass

        def execute_subworkflow(self, _wf_id: str, inputs: dict) -> str:
            sent_phones.append(inputs["to"])
            return "eid-wa"

    st = _settings(
        email_delivery_mode="disabled",
        whatsapp_enabled=True,
        whatsapp_send_enabled=True,
        whatsapp_recipient_allowlist="+919900112233,+919822001122",
    )

    # Opt-out, opted_out_at set, or milestone disabled MUST block WA even with profile phone
    for pref in (
        ("+919900112233", False, None, True),
        ("+919900112233", True, datetime.now(UTC), True),
        ("+919900112233", True, None, False),
    ):
        sent_phones.clear()
        conn = _make_citizen_conn(citizen_uid=cid, profile_phone="+919822001122", wa_pref=pref)
        with (
            patch.object(
                lld, "_load_n8n_mcp_credentials", return_value=("https://mcp.example", "B")
            ),
            patch.object(lld, "open_backend_service_transaction", _fake_db_ctx(conn)),
            patch.object(lld, "_N8nMcpRunner", _Runner),
        ):
            res = lld._dispatch_citizen_sync(
                st,
                grievance_id=gid,
                status_label="IN_PROGRESS",
                event_type="grievance.status_changed",
                known_citizen_email="ananya.sharma@gmail.com",
            )
        assert res["whatsapp_skipped"] == "opted_out"
        assert sent_phones == []

    # Opted-in whatsapp_e164 overrides user_profiles.contact_phone
    conn = _make_citizen_conn(
        citizen_uid=cid,
        profile_phone="+919822001122",
        wa_pref=("+919900112233", True, None, True),
    )
    with (
        patch.object(lld, "_load_n8n_mcp_credentials", return_value=("https://mcp.example", "B")),
        patch.object(lld, "open_backend_service_transaction", _fake_db_ctx(conn)),
        patch.object(lld, "_N8nMcpRunner", _Runner),
        patch.object(
            lld,
            "_render_n8n_js_node",
            side_effect=lambda _f, _n, inp, _t: {"to": inp["recipient_phone_e164"]},
        ),
    ):
        res = lld._dispatch_citizen_sync(
            st,
            grievance_id=gid,
            status_label="IN_PROGRESS",
            event_type="grievance.status_changed",
            known_citizen_email="ananya.sharma@gmail.com",
        )
    assert res["whatsapp_execution_id"] == "eid-wa"
    assert sent_phones == ["+919900112233"]


def test_arbitrary_department_worker_dispatch_and_suppression() -> None:
    from app.features.communications import live_local_dispatch as lld

    gid = uuid.uuid4()
    oid = uuid.uuid4()
    dept_id = uuid.uuid4()
    jur_id = uuid.uuid4()
    real_aid = uuid.uuid4()
    w_ok = {
        "id": uuid.uuid4(),
        "full_name": "Fifth Dept Worker",
        "email": "worker.d999@maharashtra.gov.in",
        "email_valid": True,
        "whatsapp_phone": "+919111222333",
        "whatsapp_phone_valid": True,
        "whatsapp_opt_in_status": "opted_in",
    }
    w_suppressed = {
        "id": uuid.uuid4(),
        "full_name": "Suppressed Worker",
        "email": "blocked.worker@maharashtra.gov.in",
        "email_valid": True,
        "whatsapp_phone": "+919111222444",
        "whatsapp_phone_valid": True,
        "whatsapp_opt_in_status": "unknown",
    }

    class _Cur:
        def __init__(self, row: object) -> None:
            self._row = row

        def fetchone(self) -> object:
            return self._row

    wa_disp_inserts: list[tuple] = []
    comm_claims: dict[str, str] = {}

    class _Conn:
        def execute(self, sql: str, params: tuple = ()) -> _Cur:
            s = " ".join(sql.split())
            if s.startswith(("SAVEPOINT", "RELEASE SAVEPOINT", "ROLLBACK TO SAVEPOINT")):
                return _Cur(None)
            if "pg_try_advisory_xact_lock" in s:
                return _Cur((True,))
            if "FROM app.whatsapp_service_windows" in s:
                return _Cur((True, "active"))
            if "FROM app.grievances g" in s:
                return _Cur(
                    (
                        "LS-2026-D999-1",
                        "Tree branch blocking lane",
                        "Fallen branch obstructing traffic.",
                        dept_id,
                        jur_id,
                        False,
                        False,
                        "Parks and Gardens Department",
                        "Main Road, Nanded",
                        datetime.now(UTC),
                    )
                )
            if "FROM app.notification_suppressions" in s:
                return _Cur((1,) if params[0] == "blocked.worker@maharashtra.gov.in" else None)
            if "FROM app.contractor_communication_logs" in s:
                return _Cur(None)
            if "INSERT INTO app.contractor_communication_logs" in s:
                ck = str(params[-1])
                if ck in comm_claims:
                    return _Cur(None)
                comm_claims[ck] = "QUEUED"
                return _Cur((uuid.uuid4(),))
            if "UPDATE app.contractor_communication_logs" in s:
                ck = str(params[-1])
                comm_claims[ck] = str(params[0])
                return _Cur(None)
            if "INSERT INTO app.whatsapp_dispatches" in s:
                wa_disp_inserts.append(params)
                return _Cur(None)
            raise AssertionError(f"Unexpected SQL: {s}")

    calls: list[tuple[str, dict]] = []

    class _Runner:
        def __init__(self, _u: str, _a: str) -> None:
            pass

        def execute_subworkflow(self, wf_id: str, inputs: dict) -> str:
            calls.append((wf_id, inputs))
            return f"eid-w-{len(calls)}"

    st = _settings(
        email_delivery_mode="live",
        email_sandbox_allowlist="only-tester@gmail.com",
        whatsapp_enabled=True,
        whatsapp_send_enabled=True,
        whatsapp_recipient_allowlist="+919111222333",
    )
    fake_conn = _Conn()
    with (
        patch.object(lld, "_load_n8n_mcp_credentials", return_value=("https://mcp.example", "B")),
        patch.object(lld, "open_backend_service_transaction", _fake_db_ctx(fake_conn)),
        patch.object(lld, "_N8nMcpRunner", _Runner),
        patch(
            "app.features.contractor_automation.service.resolve_department_workers",
            return_value=[w_ok, w_suppressed],
        ),
        patch(
            "app.features.contractor_automation.service.ensure_department_worker_assignment_in_tx",
            return_value=(real_aid, w_ok["id"], True),
        ),
        patch(
            "app.features.contractor_automation.service._lookup_grievance_coords",
            return_value=(19.1383, 77.3210, False),
        ),
        patch(
            "app.features.contractor_automation.service.issue_contractor_portal_link",
            side_effect=lambda _s, assignment_id: (
                f"http://127.0.0.1:5173/contractor/respond?assignment={assignment_id}&token=t"
            ),
        ),
        patch.object(
            lld,
            "_render_n8n_js_node",
            side_effect=lambda _f, node, inp, _t: (
                {
                    "to": inp["recipient_email"],
                    "subject": "LokSuno Work Assignment",
                    "html": "<p>ok</p>",
                    "text": "ok",
                    "event_id": "e",
                    "correlation_id": "c",
                }
                if "Email" in node
                else {"to": inp["recipient_phone_e164"]}
            ),
        ),
    ):
        out = lld._dispatch_worker_sync(st, grievance_id=gid, officer_user_id=oid)
        # Re-running dispatch for same assignment MUST skip both already-claimed channels!
        out_dup = lld._dispatch_worker_sync(st, grievance_id=gid, officer_user_id=oid)

    # One active assignment per grievance (`uq_contractor_assignment_active_grievance`).
    assert len(out["dispatched"]) == 1
    first = out["dispatched"][0]
    assert first["assignment_id"] == str(real_aid)
    assert first["assignment_created"] is True
    assert first["email_execution_id"] == "eid-w-1"
    assert first["whatsapp_execution_id"] == "eid-w-2"
    assert first["department"] == "Parks and Gardens Department"
    assert len(comm_claims) == 2
    assert len(wa_disp_inserts) == 1
    assert wa_disp_inserts[0][4] == str(real_aid)
    assert wa_disp_inserts[0][3] == w_ok["id"]
    # Duplicate call performed zero extra n8n calls.
    assert out_dup["dispatched"][0]["email_skipped"] == "already_dispatched"
    assert out_dup["dispatched"][0]["whatsapp_skipped"] == "already_dispatched"
    assert len(calls) == 2

    # When the active assignment already points to the suppressed worker, skips stay intact.
    calls.clear()
    wa_disp_inserts.clear()
    comm_claims.clear()
    with (
        patch.object(lld, "_load_n8n_mcp_credentials", return_value=("https://mcp.example", "B")),
        patch.object(lld, "open_backend_service_transaction", _fake_db_ctx(fake_conn)),
        patch.object(lld, "_N8nMcpRunner", _Runner),
        patch(
            "app.features.contractor_automation.service.resolve_department_workers",
            return_value=[w_ok, w_suppressed],
        ),
        patch(
            "app.features.contractor_automation.service.ensure_department_worker_assignment_in_tx",
            return_value=(real_aid, w_suppressed["id"], False),
        ),
        patch(
            "app.features.contractor_automation.service._lookup_grievance_coords",
            return_value=(19.1383, 77.3210, False),
        ),
        patch(
            "app.features.contractor_automation.service.issue_contractor_portal_link",
            return_value=f"http://127.0.0.1:5173/contractor/respond?assignment={real_aid}&token=t",
        ),
    ):
        out2 = lld._dispatch_worker_sync(st, grievance_id=gid, officer_user_id=oid)

    second = out2["dispatched"][0]
    assert second["assignment_created"] is False
    assert second["email_skipped"] == "suppressed"
    assert second["whatsapp_skipped"] == "not_opted_in"
    assert wa_disp_inserts == []


def test_assigned_to_in_progress_does_not_resend_worker_assignment() -> None:
    from app.core.auth import AuthenticatedCitizen
    from app.features.status_transitions.schemas import TransitionRequest, TransitionResponse
    from app.features.status_transitions.service import transition_grievance_status

    gid = uuid.uuid4()
    uid = uuid.uuid4()
    actor = AuthenticatedCitizen(
        user_id=uid,
        email="officer@maharashtra.gov.in",
    )
    now = datetime.now(UTC)

    def _resp(from_st: str, to_st: str, ver: int) -> TransitionResponse:
        return TransitionResponse(
            grievance_id=gid,
            tracking_ref="LS-2026-DUP-CHK",
            from_status=from_st,  # type: ignore[arg-type]
            to_status=to_st,  # type: ignore[arg-type]
            status_label=to_st,
            version=ver,
            status_history_id=uuid.uuid4(),
            resolved_at=None,
            closed_at=None,
            updated_at=now,
        )

    fake_conn = MagicMock()
    with (
        patch(
            "app.features.status_transitions.service.open_rls_transaction",
            _fake_db_ctx(fake_conn),
        ),
        patch(
            "app.features.status_transitions.service._fetch_actor_assignments",
            return_value=[],
        ),
        patch(
            "app.features.status_transitions.service.apply_status_transition_in_tx",
            return_value=_resp("ASSIGNED", "IN_PROGRESS", 3),
        ),
        patch(
            "app.features.communications.live_local_dispatch.schedule_citizen_lifecycle_notification"
        ) as cit_mock,
        patch(
            "app.features.communications.live_local_dispatch.schedule_department_worker_dispatch"
        ) as wrk_mock,
    ):
        transition_grievance_status(
            actor,
            "LS-2026-DUP-CHK",
            TransitionRequest(
                to_status="IN_PROGRESS",
                reason_code="OFFICER_ACCEPTED_FOR_PROCESSING",
                safe_note="Work started.",
            ),
            _settings(),
        )
        cit_mock.assert_called_once()
        wrk_mock.assert_not_called()

    with (
        patch(
            "app.features.status_transitions.service.open_rls_transaction",
            _fake_db_ctx(fake_conn),
        ),
        patch(
            "app.features.status_transitions.service._fetch_actor_assignments",
            return_value=[],
        ),
        patch(
            "app.features.status_transitions.service.apply_status_transition_in_tx",
            return_value=_resp("SUBMITTED", "ASSIGNED", 2),
        ),
        patch(
            "app.features.communications.live_local_dispatch.schedule_citizen_lifecycle_notification"
        ) as cit_mock,
        patch(
            "app.features.communications.live_local_dispatch.schedule_department_worker_dispatch"
        ) as wrk_mock,
    ):
        transition_grievance_status(
            actor,
            "LS-2026-DUP-CHK",
            TransitionRequest(
                to_status="ASSIGNED",
                reason_code="OFFICER_ACCEPTED_FOR_PROCESSING",
                safe_note="Accepted for processing.",
            ),
            _settings(),
        )
        cit_mock.assert_called_once()
        wrk_mock.assert_called_once()
        assert wrk_mock.call_args.kwargs["dedupe_key"] == f"wrk:assign:{gid}:v2"


# --- Gaps 1, 2, 3: Real assignment persistence, citizen privacy, email/WA reply sync ---


def test_ensure_department_worker_assignment_creates_and_reuses() -> None:
    from app.features.contractor_automation.service import (
        ensure_department_worker_assignment_in_tx,
    )

    gid = uuid.uuid4()
    dept_id = uuid.uuid4()
    worker_id = uuid.uuid4()
    officer_id = uuid.uuid4()
    created_aid = uuid.uuid4()
    sched_id = uuid.uuid4()
    existing_aid = uuid.uuid4()
    other_worker_id = uuid.uuid4()

    class _Cur:
        def __init__(self, row: object) -> None:
            self._row = row

        def fetchone(self) -> object:
            return self._row

    sql_log: list[str] = []

    class _CreateConn:
        def execute(self, sql: str, _params: tuple = ()) -> _Cur:
            s = " ".join(sql.split())
            sql_log.append(s)
            if "SELECT id, contractor_contact_id" in s:
                return _Cur(None)
            if "INSERT INTO app.field_visit_schedules" in s:
                return _Cur((sched_id,))
            if "INSERT INTO app.contractor_assignments" in s:
                return _Cur((created_aid,))
            return _Cur(None)

    aid, wid, created = ensure_department_worker_assignment_in_tx(
        _CreateConn(),  # type: ignore[arg-type]
        settings=_settings(),
        grievance_id=gid,
        department_id=dept_id,
        worker_id=worker_id,
        officer_user_id=officer_id,
        work_instructions="Repair footpath.",
    )
    assert (aid, wid, created) == (created_aid, worker_id, True)
    assert any("INSERT INTO app.field_visit_schedules" in s for s in sql_log)
    assert any("INSERT INTO app.contractor_assignments" in s for s in sql_log)

    class _ReuseConn:
        def execute(self, sql: str, _params: tuple = ()) -> _Cur:
            s = " ".join(sql.split())
            assert "INSERT INTO" not in s
            return _Cur((existing_aid, other_worker_id))

    aid2, wid2, created2 = ensure_department_worker_assignment_in_tx(
        _ReuseConn(),  # type: ignore[arg-type]
        settings=_settings(),
        grievance_id=gid,
        department_id=dept_id,
        worker_id=worker_id,
        officer_user_id=officer_id,
        work_instructions="Repair footpath.",
    )
    assert (aid2, wid2, created2) == (existing_aid, other_worker_id, False)


def test_citizen_accept_notice_hides_worker_name_and_other_leaks() -> None:
    from datetime import date, time

    from app.features.contractor_automation.service import _apply_contractor_decision_in_tx

    aid = uuid.uuid4()
    gid = uuid.uuid4()
    cid = uuid.uuid4()
    dept_id = uuid.uuid4()
    officer_id = uuid.uuid4()
    captured_body: list[str] = []

    class _Cur:
        def __init__(self, row: object) -> None:
            self._row = row

        def fetchone(self) -> object:
            return self._row

        def fetchall(self) -> list:
            return []

    class _Conn:
        def execute(self, sql: str, _params: tuple = ()) -> _Cur:
            s = " ".join(sql.split())
            if "FOR UPDATE OF a" in s:
                return _Cur(
                    (
                        aid,
                        gid,
                        "LS-2026-PRIV-1",
                        cid,
                        dept_id,
                        "Public Works Department",
                        "ASSIGNED",
                        "PENDING_CONFIRMATION",
                        date(2027, 1, 2),
                        time(10, 0),
                        time(12, 0),
                        datetime(2027, 1, 4, 10, 0, tzinfo=UTC),
                        officer_id,
                        None,
                        "Secret Worker Name",
                    )
                )
            return _Cur(None)

    fake_item = MagicMock()
    with (
        patch(
            "app.features.contractor_automation.service._dispatch_citizen_stage_notifications",
            side_effect=lambda **kw: captured_body.append(kw["body_text"]),
        ),
        patch(
            "app.features.contractor_automation.service._hydrate_assignments",
            return_value=[fake_item],
        ),
    ):
        _apply_contractor_decision_in_tx(
            _Conn(),  # type: ignore[arg-type]
            settings=_settings(),
            assignment_id=aid,
            decision="ACCEPT",
            note="Accepted",
            actor_user_id=None,
            actor_kind="system",
            source_channel="contractor_portal",
        )
    assert len(captured_body) == 1
    assert "Secret Worker Name" not in captured_body[0]
    assert "Public Works Department field team" in captured_body[0]

    # Also verify source-level guard against worker name / GPS leaks in reassign & complete msgs.
    src = (
        ROOT / "backend" / "app" / "features" / "contractor_automation" / "service.py"
    ).read_text(encoding="utf-8")
    assert "reassigned to {new_con_name" not in src
    assert "f\"GPS ({gps_lat}, {gps_lon}" not in src
    assert "Completion evidence photo ({orig_name}" not in src


def test_signed_email_action_syncs_contractor_assignment_safely() -> None:
    from app.features.communications.n8n_client import InMemoryCommunicationRepository
    from app.features.communications.schemas import RecordWorkerAckRequest
    from app.features.communications.security import issue_action_token

    aid = uuid.uuid4()
    st = _settings(
        database_url="postgresql://unit:test@127.0.0.1:5432/test",
        communications_action_token_secret="unit-test-secret-at-least-32-chars-long",
    )
    svc = CommunicationOrchestrationService(st, repository=InMemoryCommunicationRepository())
    synced: list[dict] = []

    class _Cur:
        def __init__(self, row: object) -> None:
            self._row = row

        def fetchone(self) -> object:
            return self._row

    class _Conn:
        def execute(self, _sql: str, _params: tuple = ()) -> _Cur:
            return _Cur(("PENDING_CONFIRMATION",))

    with (
        patch(
            "app.core.database.open_backend_service_transaction",
            _fake_db_ctx(_Conn()),
        ),
        patch(
            "app.features.contractor_automation.service._apply_contractor_decision_in_tx",
            side_effect=lambda *_a, **kw: synced.append(kw),
        ),
    ):
        tok = issue_action_token(
            secret="unit-test-secret-at-least-32-chars-long",
            assignment_id=str(aid),
            worker_id=str(uuid.uuid4()),
            action="ACCEPT",
        )
        res = svc.handle_signed_worker_action(tok)
        assert res.acknowledgement_status == "ACCEPTED"
        assert res.should_stop_escalation is True
        assert len(synced) == 1
        assert synced[0]["assignment_id"] == aid
        assert synced[0]["decision"] == "ACCEPT"
        assert synced[0]["source_channel"] == "signed_email_link"

        # Voice call without explicit confirmation escalates and MUST NOT sync ACCEPTED.
        synced.clear()
        aid2 = uuid.uuid4()
        res_v = svc.record_worker_acknowledgement(
            str(aid2),
            RecordWorkerAckRequest(
                decision="ACCEPTED",
                channel="voice_call",
                idempotency_key="voice-no-confirm",
                explicit_confirmation=False,
            ),
        )
        assert res_v.acknowledgement_status == "ESCALATED"
        assert synced == []

        # Clarification request alerts officer and MUST NOT mutate contractor_assignments.
        aid3 = uuid.uuid4()
        res_c = svc.record_worker_acknowledgement(
            str(aid3),
            RecordWorkerAckRequest(
                decision="CLARIFICATION_REQUESTED",
                channel="email",
                idempotency_key="clarify-1",
                explicit_confirmation=True,
            ),
        )
        assert res_c.acknowledgement_status == "CLARIFICATION_REQUESTED"
        assert synced == []

        # Signed email DECLINE link maps cleanly to REJECT on contractor_assignments.
        aid4 = uuid.uuid4()
        tok_dec = issue_action_token(
            secret="unit-test-secret-at-least-32-chars-long",
            assignment_id=str(aid4),
            worker_id=str(uuid.uuid4()),
            action="DECLINE",
        )
        res_d = svc.handle_signed_worker_action(tok_dec)
        assert res_d.acknowledgement_status == "DECLINED"
        assert res_d.reassignment_required is True
        assert len(synced) == 1
        assert synced[0]["assignment_id"] == aid4
        assert synced[0]["decision"] == "REJECT"


def test_workflow_05_includes_meta_whatsapp_cloud_webhooks_and_stays_inactive() -> None:
    wf05 = json.loads(
        (WF_DIR / "05_inbound_communication_handler.json").read_text(encoding="utf-8")
    )
    assert wf05["active"] is False
    by_name = {n["name"]: n for n in wf05["nodes"]}
    assert by_name["Meta WhatsApp Verify Webhook"]["parameters"]["httpMethod"] == "GET"
    assert by_name["Meta WhatsApp Verify Webhook"]["parameters"]["path"] == "loksuno-meta-whatsapp"
    assert by_name["Meta WhatsApp Verify Webhook"]["parameters"]["responseMode"] == "responseNode"
    assert by_name["Respond Meta Challenge"]["parameters"]["respondWith"] == "text"
    meta_in = by_name["Meta WhatsApp Inbound Webhook"]
    assert meta_in["parameters"]["httpMethod"] == "POST"
    assert meta_in["parameters"]["path"] == "loksuno-meta-whatsapp"
    assert meta_in["parameters"]["options"]["rawBody"] is True
    sig_cond = by_name["Has Meta Hub Signature?"]["parameters"]["conditions"]["conditions"][0]
    assert "x-hub-signature-256" in sig_cond["leftValue"]
    conns = wf05["connections"]["Has Meta Hub Signature?"]["main"]
    assert conns[0][0]["node"] == "Forward Meta WA With Signature"
    assert conns[1][0]["node"] == "Reject Missing Provider Signature"
    fwd = by_name["Forward Meta WA With Signature"]["parameters"]
    assert "/api/v1/whatsapp/webhooks/meta" in fwd["url"]
    assert fwd["contentType"] == "raw"


# --- Citizen live status link, local dev URL injection, and post-ACCEPT worker confirmation ---


def test_citizen_track_link_and_privacy_redaction() -> None:
    from fastapi import HTTPException

    from app.features.contractor_automation.service import (
        get_citizen_track_status,
        issue_citizen_track_link,
    )

    st_dev = _settings(app_env="development", frontend_base_url="http://127.0.0.1:5173")
    st_prod = _settings(app_env="production", frontend_base_url="http://127.0.0.1:5173")
    assert issue_citizen_track_link(st_prod, tracking_ref="LS-2026-TRK1") is None

    link = issue_citizen_track_link(st_dev, tracking_ref="LS-2026-TRK1")
    assert link is not None and link.startswith("http://127.0.0.1:5173/track?ref=LS-2026-TRK1&token=")
    token = link.split("token=", 1)[1]

    class _Cur:
        def __init__(self, row: object = None, rows: list | None = None) -> None:
            self._row = row
            self._rows = rows or []

        def fetchone(self) -> object:
            return self._row

        def fetchall(self) -> list:
            return self._rows

    def _make_conn(is_sens: bool, status_val: str = "ASSIGNED"):
        gid = uuid.uuid4()
        now = datetime.now(UTC)

        class _C:
            def execute(self, sql: str, _params: tuple = ()) -> _Cur:
                s = " ".join(sql.split())
                if "FROM app.grievances g" in s:
                    return _Cur(
                        (
                            gid,
                            "LS-2026-TRK1",
                            "Footpath damaged",
                            "Broken slabs near chowk.",
                            status_val,
                            "Nanded",
                            now,
                            now,
                            now,
                            now if status_val == "RESOLVED" else None,
                            "Public Works Department",
                            is_sens,
                            False,
                        )
                    )
                if "FROM app.grievance_status_history" in s:
                    return _Cur(rows=[(status_val, "Internal note detail", now)])
                raise AssertionError(f"Unexpected SQL: {s}")

        return _C()

    with patch(
        "app.features.contractor_automation.service.open_backend_service_transaction",
        _fake_db_ctx(_make_conn(False, "ASSIGNED")),
    ):
        out = get_citizen_track_status(
            tracking_ref="LS-2026-TRK1", token=token, settings=st_dev
        )
    assert out["public_reference"] == "LS-2026-TRK1"
    assert out["canonical_status"] == "ASSIGNED"
    assert out["receipt_available"] is False
    assert out["title"] == "Footpath damaged"
    assert len(out["timeline"]) == 1

    # Sensitive case redacts title, summary, taluka, and timeline note
    with patch(
        "app.features.contractor_automation.service.open_backend_service_transaction",
        _fake_db_ctx(_make_conn(True, "RESOLVED")),
    ):
        sens = get_citizen_track_status(
            tracking_ref="LS-2026-TRK1", token=token, settings=st_dev
        )
    assert sens["protected"] is True
    assert sens["receipt_available"] is True
    assert "Footpath damaged" not in sens["title"]
    assert sens["broad_taluka"] is None
    assert "Internal note detail" not in sens["timeline"][0]["note"]

    # Wrong token is rejected with 403
    try:
        get_citizen_track_status(tracking_ref="LS-2026-TRK1", token="bad.token.val", settings=st_dev)
        raise AssertionError("Expected 403 for invalid token")
    except HTTPException as exc:
        assert exc.status_code == 403


def test_local_dev_url_injection_is_strictly_gated() -> None:
    from app.features.communications.live_local_dispatch import (
        _ensure_citizen_wa_links_local,
        _ensure_contractor_wa_links_local,
        _format_verify_url,
    )

    cit_base = (
        "*LOKSUNO | GRIEVANCE UPDATE*\n\n"
        "*Grievance ID:* LS-2026-X1\n\n"
        "Thank you for helping us improve civic services.\n\n"
        "_LokSuno Grievance Redressal Cell_"
    )
    track = "http://127.0.0.1:5173/track?ref=LS-2026-X1&token=abc"
    assert track not in _ensure_citizen_wa_links_local(
        cit_base, is_local_dev=False, is_resolved=False, track_url=track, receipt_url=None
    )
    injected_cit = _ensure_citizen_wa_links_local(
        cit_base, is_local_dev=True, is_resolved=False, track_url=track, receipt_url=None
    )
    assert f"*Track Your Grievance:*\n{track}" in injected_cit

    con_base = (
        "*LOKSUNO | NEW WORK ASSIGNMENT*\n\n"
        "*OPEN YOUR CONTRACTOR PORTAL*\n"
        "Check your official assignment email for your authenticated portal link.\n\n"
        "_LokSuno Operations & Works Cell_"
    )
    portal = "http://127.0.0.1:5173/contractor/respond?assignment=a1&token=t1"
    verify = _format_verify_url(portal)
    assert verify == f"{portal}&step=verify#verify-work"
    assert portal not in _ensure_contractor_wa_links_local(
        con_base, is_local_dev=False, portal_url=portal, verify_url=verify
    )
    injected_con = _ensure_contractor_wa_links_local(
        con_base, is_local_dev=True, portal_url=portal, verify_url=verify
    )
    assert portal in injected_con
    assert verify in injected_con
    assert "Check your official assignment email" not in injected_con


def test_worker_accepted_confirmation_dispatches_email_and_wa_with_verify_link() -> None:
    from datetime import date, time

    from app.features.communications import live_local_dispatch as lld

    aid = uuid.uuid4()
    gid = uuid.uuid4()
    dept_id = uuid.uuid4()
    sent: list[tuple[str, dict]] = []

    class _Cur:
        def __init__(self, row: object) -> None:
            self._row = row

        def fetchone(self) -> object:
            return self._row

    class _Conn:
        def execute(self, sql: str, _params: tuple = ()) -> _Cur:
            s = " ".join(sql.split())
            if "FROM app.contractor_assignments a" in s:
                return _Cur(
                    (
                        aid,
                        gid,
                        "LS-2026-ACC-1",
                        dept_id,
                        "Public Works Department",
                        "Replace damaged footpath slab.",
                        "Main Chowk, Nanded",
                        False,
                        False,
                        date(2026, 12, 31),
                        time(10, 0),
                        time(12, 0),
                        datetime(2026, 12, 31, 17, 0, tzinfo=UTC),
                        "Om Bhurke",
                        "ombhurke.24@stvincentngp.edu.in",
                        True,
                        "+919022434807",
                        "opted_in",
                    )
                )
            if "FROM app.notification_suppressions" in s:
                return _Cur(None)
            raise AssertionError(f"Unexpected SQL: {s}")

    class _Runner:
        def __init__(self, _u: str, _a: str) -> None:
            pass

        def execute_subworkflow(self, wf_id: str, inputs: dict) -> str:
            sent.append((wf_id, inputs))
            return f"eid-acc-{len(sent)}"

    st = _settings(
        app_env="development",
        frontend_base_url="http://127.0.0.1:5173",
        email_delivery_mode="live",
        whatsapp_enabled=True,
        whatsapp_send_enabled=True,
        whatsapp_recipient_allowlist="+919022434807",
    )
    with (
        patch.object(lld, "_load_n8n_mcp_credentials", return_value=("https://mcp.example", "B")),
        patch.object(lld, "open_backend_service_transaction", _fake_db_ctx(_Conn())),
        patch.object(lld, "_N8nMcpRunner", _Runner),
        patch(
            "app.features.contractor_automation.service._lookup_grievance_coords",
            return_value=(19.1383, 77.3210, False),
        ),
        patch("app.features.contractor_automation.service._record_comm_log") as log_mock,
    ):
        res = lld._dispatch_worker_accepted_sync(st, assignment_id=aid)

    assert res["email_execution_id"] == "eid-acc-1"
    assert res["whatsapp_execution_id"] == "eid-acc-2"
    assert res["portal_url_present"] is True
    assert res["verify_url_present"] is True
    assert log_mock.call_count == 2

    em_in = sent[0][1]
    wa_in = sent[1][1]
    assert em_in["subject"] == "LokSuno Assignment Confirmed – WO-LS-2026-ACC-1"
    assert "OPEN CONTRACTOR PORTAL" in em_in["html"]
    assert "VERIFY WORK &amp; UPLOAD PROOF" in em_in["html"]
    assert f"assignment={aid}" in em_in["html"]
    assert "step=verify#verify-work" in em_in["html"]
    assert wa_in["allowed"] is True
    assert wa_in["channel"] == "whatsapp"
    assert wa_in["whatsapp_opt_in"] is True
    assert wa_in["recipient_phone_e164"] == "+919022434807"
    assert "*LOKSUNO | WORK ASSIGNMENT CONFIRMED*" in wa_in["text_body"]
    assert "Status: ACCEPTED" in wa_in["text_body"]
    assert "https://www.google.com/maps?q=19.138300,77.321000" in wa_in["text_body"]
    assert "*VERIFY WORK & UPLOAD PROOF*" in wa_in["text_body"]
    assert "step=verify#verify-work" in wa_in["text_body"]
    assert "150-metre EXIF GPS" in wa_in["text_body"]


def test_reconciliation_sweep_catches_missed_approval_without_historical_spam() -> None:
    from app.features.communications import live_local_dispatch as lld

    gid = uuid.uuid4()
    oid = uuid.uuid4()
    since = datetime(2026, 12, 30, 23, 45, 0, tzinfo=UTC)
    seen_sql: list[tuple[str, tuple]] = []

    class _Cur:
        def fetchall(self) -> list:
            return [(gid, oid, "Missed on older laptop")]

    class _Conn:
        def execute(self, sql: str, params: tuple = ()) -> _Cur:
            seen_sql.append((" ".join(sql.split()), params))
            return _Cur()

    with (
        patch.object(lld, "_should_run_bridge", return_value=True),
        patch.object(lld, "open_backend_service_transaction", _fake_db_ctx(_Conn())),
        patch.object(
            lld,
            "_dispatch_worker_sync",
            return_value={"dispatched": [{"assignment_id": "a1"}]},
        ) as disp_mock,
    ):
        count = lld.sweep_missing_worker_dispatches(_settings(), since_utc=since, limit=10)

    assert count == 1
    assert len(seen_sql) == 1
    sql_txt, params = seen_sql[0]
    assert "COALESCE(g.assigned_officer_id, h.changed_by_user_id)" in sql_txt
    assert "h.created_at >= %s" in sql_txt
    assert "NOT EXISTS" in sql_txt
    assert params[0] == since
    disp_mock.assert_called_once()
    assert disp_mock.call_args.kwargs["grievance_id"] == gid
    assert disp_mock.call_args.kwargs["officer_user_id"] == oid


def test_wa_24h_window_and_opt_out_gates_for_all_workers() -> None:
    from app.features.communications import live_local_dispatch as lld

    gid = uuid.uuid4()
    oid = uuid.uuid4()
    aid = uuid.uuid4()
    worker = {
        "id": uuid.uuid4(),
        "full_name": "Dept Worker",
        "email": "worker.test@stvincentngp.edu.in",
        "email_valid": True,
        "whatsapp_phone": "+919665486040",
        "whatsapp_phone_valid": True,
        "whatsapp_opt_in_status": "opted_in",
    }

    def _make_conn(wa_row: object):
        logs: list[tuple] = []

        class _Cur:
            def __init__(self, row: object = None) -> None:
                self._row = row

            def fetchone(self) -> object:
                return self._row

        class _C:
            def execute(self, sql: str, params: tuple = ()) -> _Cur:
                s = " ".join(sql.split())
                if s.startswith(("SAVEPOINT", "RELEASE SAVEPOINT", "ROLLBACK TO SAVEPOINT")):
                    return _Cur(None)
                if "pg_try_advisory_xact_lock" in s:
                    return _Cur((True,))
                if "FROM app.whatsapp_service_windows" in s:
                    return _Cur(wa_row)
                if "FROM app.grievances g" in s:
                    return _Cur(
                        (
                            "LS-2026-WIN-1",
                            "Blocked line",
                            "Sewer blocked.",
                            uuid.uuid4(),
                            uuid.uuid4(),
                            False,
                            False,
                            "Sewer Maintenance Cell",
                            "Nanded",
                            datetime.now(UTC),
                        )
                    )
                if "FROM app.notification_suppressions" in s:
                    return _Cur(None)
                if "FROM app.contractor_communication_logs" in s:
                    return _Cur(None)
                if "INSERT INTO app.contractor_communication_logs" in s:
                    logs.append(params)
                    return _Cur((uuid.uuid4(),))
                if "UPDATE app.contractor_communication_logs" in s:
                    return _Cur(None)
                if "INSERT INTO app.whatsapp_dispatches" in s:
                    return _Cur(None)
                raise AssertionError(f"Unexpected SQL: {s}")

        return _C(), logs

    class _Runner:
        def __init__(self, _u: str, _a: str) -> None:
            pass

        def execute_subworkflow(self, _wf: str, _inp: dict) -> str:
            return "eid-wa"

    base_kw = dict(
        email_delivery_mode="disabled",
        whatsapp_enabled=True,
        whatsapp_send_enabled=True,
        whatsapp_recipient_allowlist="+919665486040",
    )
    # 1. Explicit DB opt-out ALWAYS blocks WhatsApp even in local dev.
    c_opt, _ = _make_conn((True, "opted_out"))
    with (
        patch.object(lld, "_load_n8n_mcp_credentials", return_value=("https://mcp.example", "B")),
        patch.object(lld, "open_backend_service_transaction", _fake_db_ctx(c_opt)),
        patch.object(lld, "_N8nMcpRunner", _Runner),
        patch(
            "app.features.contractor_automation.service.resolve_department_workers",
            return_value=[worker],
        ),
        patch(
            "app.features.contractor_automation.service.ensure_department_worker_assignment_in_tx",
            return_value=(aid, worker["id"], False),
        ),
        patch(
            "app.features.contractor_automation.service._lookup_grievance_coords",
            return_value=(19.1, 77.3, False),
        ),
        patch(
            "app.features.contractor_automation.service.issue_contractor_portal_link",
            return_value="http://127.0.0.1:5173/contractor/respond?assignment=a&token=t",
        ),
    ):
        res_opt = lld._dispatch_worker_sync(
            _settings(app_env="development", **base_kw), grievance_id=gid, officer_user_id=oid
        )
    assert res_opt["dispatched"][0]["whatsapp_skipped"] == "opted_out"

    # 2. Missing 24h window + pending template in dev attempts send WITH honest warning code.
    c_dev, dev_logs = _make_conn(None)
    with (
        patch.object(lld, "_load_n8n_mcp_credentials", return_value=("https://mcp.example", "B")),
        patch.object(lld, "open_backend_service_transaction", _fake_db_ctx(c_dev)),
        patch.object(lld, "_N8nMcpRunner", _Runner),
        patch.object(lld, "_get_meta_template_approved_cached", return_value=False),
        patch(
            "app.features.contractor_automation.service.resolve_department_workers",
            return_value=[worker],
        ),
        patch(
            "app.features.contractor_automation.service.ensure_department_worker_assignment_in_tx",
            return_value=(aid, worker["id"], False),
        ),
        patch(
            "app.features.contractor_automation.service._lookup_grievance_coords",
            return_value=(19.1, 77.3, False),
        ),
        patch(
            "app.features.contractor_automation.service.issue_contractor_portal_link",
            return_value="http://127.0.0.1:5173/contractor/respond?assignment=a&token=t",
        ),
        patch.object(lld, "_render_n8n_js_node", return_value={"text_body": "hi"}),
    ):
        res_dev = lld._dispatch_worker_sync(
            _settings(app_env="development", **base_kw), grievance_id=gid, officer_user_id=oid
        )
    assert res_dev["dispatched"][0]["whatsapp_warning"] == "WA_24H_WINDOW_UNCONFIRMED"
    assert dev_logs and dev_logs[0][7] == "WA_24H_WINDOW_UNCONFIRMED"

    # 3. In production, missing 24h window + pending template strictly suppresses free-form send.
    c_prod, _ = _make_conn(None)
    with (
        patch.object(lld, "_load_n8n_mcp_credentials", return_value=("https://mcp.example", "B")),
        patch.object(lld, "open_backend_service_transaction", _fake_db_ctx(c_prod)),
        patch.object(lld, "_N8nMcpRunner", _Runner),
        patch.object(lld, "_get_meta_template_approved_cached", return_value=False),
        patch(
            "app.features.contractor_automation.service.resolve_department_workers",
            return_value=[worker],
        ),
        patch(
            "app.features.contractor_automation.service.ensure_department_worker_assignment_in_tx",
            return_value=(aid, worker["id"], False),
        ),
        patch(
            "app.features.contractor_automation.service._lookup_grievance_coords",
            return_value=(19.1, 77.3, False),
        ),
        patch(
            "app.features.contractor_automation.service.issue_contractor_portal_link",
            return_value="https://app.example.in/contractor/respond?assignment=a&token=t",
        ),
    ):
        res_prod = lld._dispatch_worker_sync(
            _settings(app_env="production", **base_kw), grievance_id=gid, officer_user_id=oid
        )
    assert res_prod["dispatched"][0]["whatsapp_skipped"] == "outside_24h_window_template_pending"


def test_short_officer_note_satisfies_work_instructions_check_constraint() -> None:
    from app.features.communications.live_local_dispatch import _build_work_instructions
    from app.features.contractor_automation.service import (
        ensure_department_worker_assignment_in_tx,
    )

    built = _build_work_instructions(
        "hmmm",
        "Blocked sewer line causing overflow in Waghala.",
        "Sewer issue",
        "LS-2026-95E739F8",
    )
    assert "Blocked sewer line causing overflow in Waghala." in built
    assert "hmmm" in built
    assert len(built.strip()) >= 5

    long_note = "Clear blocked chamber near main junction and inspect downstream pipe."
    assert _build_work_instructions(long_note, "Summary", "Title", "LS-2026-X") == long_note

    sens = _build_work_instructions(
        "ok",
        "Confidential complaint summary",
        "Confidential title",
        "LS-2026-SENS-1",
        is_sensitive=True,
    )
    assert "Confidential" not in sens
    assert "LS-2026-SENS-1" in sens
    assert "ok" in sens
    assert len(sens.strip()) >= 5

    class _Cur:
        def __init__(self, row: object) -> None:
            self._row = row

        def fetchone(self) -> object:
            return self._row

    class _Conn:
        def __init__(self, out: list[str]) -> None:
            self._out = out

        def execute(self, sql: str, params: tuple = ()) -> _Cur:
            s = " ".join(sql.split())
            if "SELECT id, contractor_contact_id" in s:
                return _Cur(None)
            if "INSERT INTO app.field_visit_schedules" in s:
                self._out.append(str(params[7]))
                return _Cur((uuid.uuid4(),))
            if "INSERT INTO app.contractor_assignments" in s:
                self._out.append(str(params[5]))
                return _Cur((uuid.uuid4(),))
            return _Cur(None)

    for raw_note in ("hmmm", "ok", "a", "", "   "):
        captured_inst: list[str] = []
        gid = uuid.uuid4()
        ensure_department_worker_assignment_in_tx(
            _Conn(captured_inst),  # type: ignore[arg-type]
            settings=_settings(),
            grievance_id=gid,
            department_id=uuid.uuid4(),
            worker_id=uuid.uuid4(),
            officer_user_id=uuid.uuid4(),
            work_instructions=raw_note,
        )
        assert len(captured_inst) == 2
        for val in captured_inst:
            assert len(val.strip()) >= 5, f"Constraint violation for {raw_note!r}: {val!r}"
            assert len(val) <= 600


def test_citizen_receipt_only_serves_approved_after_photo_and_uses_expires_in_seconds() -> None:
    from fastapi import HTTPException

    from app.features.contractor_automation.service import (
        get_citizen_completion_receipt,
        issue_citizen_receipt_link,
    )

    gid = uuid.uuid4()
    cit_id = uuid.uuid4()
    ev_id = uuid.uuid4()
    now = datetime.now(UTC)
    seen_sql: list[str] = []
    seen_sign_kwargs: list[dict] = []

    def _make_receipt_conn(is_sensitive: bool, ev_row: object | None):
        class _Cur:
            def __init__(self, row: object) -> None:
                self._row = row

            def fetchone(self) -> object:
                return self._row

        class _C:
            def execute(self, sql: str, _params: tuple = ()) -> _Cur:
                s = " ".join(sql.split())
                seen_sql.append(s)
                if "FROM app.grievances g" in s:
                    return _Cur(
                        (
                            gid,
                            "LS-2026-RCPT-1",
                            cit_id,
                            "Streetlight repaired",
                            "RESOLVED",
                            "Nanded",
                            "Waghala",
                            now,
                            now,
                            now,
                            "Electricity Distribution Department",
                            "Street Lighting",
                            is_sensitive,
                            False,
                            False,
                        )
                    )
                if "FROM app.contractor_completion_evidence" in s:
                    return _Cur(ev_row)
                raise AssertionError(f"Unexpected SQL: {s}")

        return _C()

    ev_tuple = (
        str(ev_id),
        "Greviance_uploads",
        "contractor-completion/a1/after.jpg",
        "after_fixed.jpg",
        19.1383,
        77.3210,
        "exif",
        "APPROVED",
        "Verified",
        now,
        now,
    )

    st = _settings(evidence_signed_url_ttl_seconds=60)
    rlink = issue_citizen_receipt_link(st, tracking_ref="LS-2026-RCPT-1")
    assert rlink is not None
    rcpt_token = rlink.split("token=", 1)[1]

    # Missing/bad token rejected cleanly.
    try:
        get_citizen_completion_receipt(tracking_ref="LS-2026-RCPT-1", token=None, settings=st)
        raise AssertionError("Expected 401 for missing token")
    except HTTPException as exc:
        assert exc.status_code == 401

    try:
        get_citizen_completion_receipt(tracking_ref="LS-2026-RCPT-1", token="bad.tok", settings=st)
        raise AssertionError("Expected 403 for invalid token")
    except HTTPException as exc:
        assert exc.status_code == 403

    with (
        patch(
            "app.features.contractor_automation.service.open_backend_service_transaction",
            _fake_db_ctx(_make_receipt_conn(False, ev_tuple)),
        ),
        patch(
            "app.features.contractor_automation.service.create_signed_url_server_side",
            side_effect=lambda **kw: (
                seen_sign_kwargs.append(kw) or "https://signed.example/after.jpg"
            ),
        ),
    ):
        out = get_citizen_completion_receipt(
            tracking_ref="LS-2026-RCPT-1", token=rcpt_token, actor=None, settings=st
        )

    ev_sql = next(s for s in seen_sql if "FROM app.contractor_completion_evidence" in s)
    assert "verification_status = 'APPROVED'" in ev_sql
    assert "NOT LIKE '[BEFORE]%%'" in ev_sql
    assert len(seen_sign_kwargs) == 1
    assert seen_sign_kwargs[0]["expires_in_seconds"] == 60
    assert out["evidence"]["after_image_url"] == "https://signed.example/after.jpg"
    assert "gps_latitude" not in out["evidence"]
    assert "gps_longitude" not in out["evidence"]

    with patch(
        "app.features.contractor_automation.service.open_backend_service_transaction",
        _fake_db_ctx(_make_receipt_conn(True, ev_tuple)),
    ):
        sens = get_citizen_completion_receipt(
            tracking_ref="LS-2026-RCPT-1", token=rcpt_token, actor=None, settings=st
        )
    assert sens["evidence"]["after_image_url"] is None
    assert sens["evidence"]["image_redacted_for_privacy"] is True
    assert sens["evidence"]["filename"] == "Protected evidence"

    with patch(
        "app.features.contractor_automation.service.open_backend_service_transaction",
        _fake_db_ctx(_make_receipt_conn(False, None)),
    ):
        none_out = get_citizen_completion_receipt(
            tracking_ref="LS-2026-RCPT-1", token=rcpt_token, actor=None, settings=st
        )
    assert none_out["evidence"] is None


def test_verify_before_photo_does_not_resolve_and_rejects_already_decided_and_bad_gps() -> None:
    from fastapi import HTTPException

    from app.core.auth import AuthenticatedCitizen
    from app.features.contractor_automation.schemas import OfficerVerifyEvidenceRequest
    from app.features.contractor_automation.service import (
        upload_completion_evidence,
        verify_completion_evidence,
    )

    ev_id = uuid.uuid4()
    aid = uuid.uuid4()
    gid = uuid.uuid4()
    dept_id = uuid.uuid4()
    off_id = uuid.uuid4()
    cit_id = uuid.uuid4()
    now = datetime.now(UTC)
    actor = AuthenticatedCitizen(user_id=off_id, email="officer@nanded.gov.in")

    class _Cur:
        def __init__(self, row: object = None, rows: list | None = None, owner: object = None) -> None:
            self._row = row
            self._rows = rows or []
            self._owner = owner

        def __enter__(self) -> object:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def execute(self, sql: str, params: tuple = ()) -> object:
            assert self._owner is not None
            res = self._owner.execute(sql, params)  # type: ignore[attr-defined]
            self._row = res._row
            self._rows = res._rows
            return self

        def fetchone(self) -> object:
            return self._row

        def fetchall(self) -> list:
            return self._rows

    executed_sql: list[str] = []

    class _BeforeApproveConn:
        def cursor(self) -> _Cur:
            return _Cur(owner=self)

        def transaction(self) -> _Cur:
            return _Cur(owner=self)

        def execute(self, sql: str, _params: tuple = ()) -> _Cur:
            s = " ".join(sql.split())
            executed_sql.append(s)
            if "FROM app.contractor_completion_evidence e" in s:
                return _Cur(
                    (
                        ev_id,
                        aid,
                        gid,
                        "LS-2026-BEF-1",
                        dept_id,
                        None,
                        "IN_PROGRESS",
                        cit_id,
                        "Electricity Distribution Department",
                        "before.jpg",
                        19.1383,
                        77.3210,
                        "exif",
                        None,
                        "con@nanded.in",
                        "+919022434807",
                        "[BEFORE] Damaged lamp",
                        "PENDING_REVIEW",
                    )
                )
            if "FROM app.staff_assignments" in s:
                return _Cur(
                    rows=[(uuid.uuid4(), "officer", dept_id, "D005", "Electricity", None, None, True)]
                )
            if "UPDATE app.contractor_completion_evidence" in s:
                return _Cur(
                    (
                        ev_id,
                        aid,
                        gid,
                        "before.jpg",
                        "image/jpeg",
                        1024,
                        "abc",
                        19.1383,
                        77.3210,
                        "exif",
                        "[BEFORE] Damaged lamp",
                        "APPROVED",
                        "BEFORE photo verified",
                        now,
                        now,
                    )
                )
            if "INSERT INTO app.audit_events" in s or "append_audit_event" in s:
                return _Cur((uuid.uuid4(),))
            return _Cur(None)

    with (
        patch(
            "app.features.contractor_automation.service.open_rls_transaction",
            _fake_db_ctx(_BeforeApproveConn()),
        ),
        patch(
            "app.features.contractor_automation.service._dispatch_citizen_stage_notifications"
        ) as cit_stage,
        patch(
            "app.features.communications.live_local_dispatch.schedule_citizen_lifecycle_notification"
        ) as cit_live,
    ):
        res = verify_completion_evidence(
            actor,
            ev_id,
            OfficerVerifyEvidenceRequest(decision="APPROVE", reason="Clear before shot"),
            _settings(),
        )
    assert res.evidence_role == "BEFORE"
    assert res.verification_status == "APPROVED"
    assert not any("UPDATE app.grievances" in s for s in executed_sql)
    cit_stage.assert_not_called()
    cit_live.assert_not_called()

    class _AlreadyApprovedConn:
        def cursor(self) -> _Cur:
            return _Cur(owner=self)

        def execute(self, sql: str, _params: tuple = ()) -> _Cur:
            s = " ".join(sql.split())
            if "FROM app.contractor_completion_evidence e" in s:
                return _Cur(
                    (
                        ev_id,
                        aid,
                        gid,
                        "LS-2026-DUP-1",
                        dept_id,
                        None,
                        "RESOLVED",
                        cit_id,
                        "Electricity Distribution Department",
                        "after.jpg",
                        19.1383,
                        77.3210,
                        "exif",
                        None,
                        "con@nanded.in",
                        "+919022434807",
                        "[AFTER] Fixed lamp",
                        "APPROVED",
                    )
                )
            if "FROM app.staff_assignments" in s:
                return _Cur(
                    rows=[(uuid.uuid4(), "officer", dept_id, "D005", "Electricity", None, None, True)]
                )
            return _Cur(None)

    with patch(
        "app.features.contractor_automation.service.open_rls_transaction",
        _fake_db_ctx(_AlreadyApprovedConn()),
    ):
        try:
            verify_completion_evidence(
                actor,
                ev_id,
                OfficerVerifyEvidenceRequest(decision="REJECT", reason="Too late reject"),
                _settings(),
            )
            raise AssertionError("Expected 409 Conflict for already-decided evidence")
        except HTTPException as exc:
            assert exc.status_code == 409

    for lat, lon in ((19.1, None), (None, 77.3), (95.0, 77.3), (19.1, 185.0), (float("nan"), 77.3)):
        try:
            upload_completion_evidence(
                assignment_id=aid,
                filename="photo.jpg",
                content_type="image/jpeg",
                raw_bytes=b"abc",
                completion_notes="test",
                device_latitude=lat,
                device_longitude=lon,
                settings=_settings(),
                evidence_role="BEFORE",
                token="valid_token_1234",
            )
            raise AssertionError(f"Expected 422 for GPS ({lat}, {lon})")
        except HTTPException as exc:
            assert exc.status_code == 422
