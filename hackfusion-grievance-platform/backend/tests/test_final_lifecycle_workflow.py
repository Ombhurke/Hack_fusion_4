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

    class _Conn:
        def execute(self, sql: str, params: tuple = ()) -> _Cur:
            s = " ".join(sql.split())
            if s.startswith(("SAVEPOINT", "RELEASE SAVEPOINT", "ROLLBACK TO SAVEPOINT")):
                return _Cur(None)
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
    with (
        patch.object(lld, "_load_n8n_mcp_credentials", return_value=("https://mcp.example", "B")),
        patch.object(lld, "open_backend_service_transaction", _fake_db_ctx(_Conn())),
        patch.object(lld, "_N8nMcpRunner", _Runner),
        patch(
            "app.features.contractor_automation.service.resolve_department_workers",
            return_value=[w_ok, w_suppressed],
        ),
        patch(
            "app.features.contractor_automation.service._lookup_grievance_coords",
            return_value=(19.1383, 77.3210, False),
        ),
        patch(
            "app.features.contractor_automation.service.issue_contractor_portal_link",
            return_value="http://127.0.0.1:5173/contractor/respond?assignment=a&token=t",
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

    assert len(out["dispatched"]) == 2
    first, second = out["dispatched"]
    assert first["email_execution_id"] == "eid-w-1"
    assert first["whatsapp_execution_id"] == "eid-w-2"
    assert first["department"] == "Parks and Gardens Department"
    assert second["email_skipped"] == "suppressed"
    assert second["whatsapp_skipped"] == "not_opted_in"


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
