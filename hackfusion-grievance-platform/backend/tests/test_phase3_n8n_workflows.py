"""Phase 3 deterministic & JS-executed sandbox tests for cloud-synced n8n workflows.

Verifies all 12 exported cloud workflows in ``n8n/workflows/`` without contacting
any real external email, WhatsApp, voice, or Supabase service.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WF_DIR = ROOT / "n8n" / "workflows"

EXPECTED_FILES = [
    "00_hackfusion_communications_dispatcher.json",
    "01_central_notification_router.json",
    "02_citizen_email_notifications.json",
    "03_worker_assignment_email.json",
    "04_contractor_communication_orchestrator.json",
    "05_inbound_communication_handler.json",
    "06_communication_error_handler.json",
    "07_resend_email_delivery.json",
    "09_phone_ai_voice_delivery.json",
    "10_officer_staff_communication.json",
    "11_field_personnel_communication.json",
    "12_gmail_oauth2_delivery.json",
    "13_meta_whatsapp_cloud_delivery.json",
]


def _load_wf(filename: str) -> dict:
    path = WF_DIR / filename
    assert path.exists(), f"Missing cloud-synced workflow export: {filename}"
    return json.loads(path.read_text(encoding="utf-8"))


def _get_code(filename: str, node_name: str) -> str:
    wf = _load_wf(filename)
    for node in wf["nodes"]:
        if node["name"] == node_name:
            return node["parameters"]["jsCode"]
    raise AssertionError(f"Node {node_name!r} not found in {filename}")


def _run_js_node(js_code: str, input_json: dict, static_data: dict | None = None) -> dict:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js runtime not available")
    harness = f"""
const _in = {json.dumps(input_json)};
const _static = {json.dumps(static_data or {})};
const $input = {{ first: () => ({{ json: _in }}) }};
const $getWorkflowStaticData = () => _static;
const fn = () => {{
{js_code}
}};
const out = fn();
console.log(JSON.stringify({{ out: out[0].json, static: _static }}));
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, f"JS execution failed: {proc.stderr}\n{proc.stdout}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


# ---------------------------------------------------------------------------
# 1. Global privacy, safety, trigger-compatibility & hygiene invariants
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("filename", EXPECTED_FILES)
def test_workflow_is_inactive_private_and_secret_free(filename: str) -> None:
    wf = _load_wf(filename)
    raw = json.dumps(wf)
    # Only the passive error-trigger workflow (06) may be published so n8n accepts errorWorkflow.
    if filename != "06_communication_error_handler.json":
        assert wf["active"] is False, f"{filename} must remain inactive"
    settings = wf.get("settings") or {}
    assert settings.get("saveDataSuccessExecution") == "none"
    assert settings.get("saveDataErrorExecution") == "none"
    assert settings.get("saveManualExecutions") is False
    assert wf.get("pinData") == {}
    assert "$env." not in raw, f"{filename} contains unsupported $env. reference"
    assert "SET_WF" not in raw, f"{filename} contains placeholder workflow ID"
    assert "CRED_LOKSUNO_" not in raw, f"{filename} contains placeholder credential ID"
    assert "emailSend" not in raw, f"{filename} must not contain legacy SMTP emailSend node"
    assert not re.search(r"127\.0\.0\.1|localhost", raw), f"{filename} contains localhost URL"
    assert not re.search(r"re_[A-Za-z0-9_]{20,}", raw), f"{filename} leaks Resend API key"
    assert not re.search(r"eyJ[A-Za-z0-9_-]{20,}\.", raw), f"{filename} leaks JWT"
    assert not re.search(r"AC[a-f0-9]{32}", raw), f"{filename} leaks Twilio Account SID"


def test_all_subworkflow_references_resolve_to_executable_child_triggers() -> None:
    wfs = {wf["id"]: wf for wf in (_load_wf(f) for f in EXPECTED_FILES)}
    assert len(wfs) == 13
    link_count = 0
    for wf in wfs.values():
        for node in wf["nodes"]:
            if node["type"] != "n8n-nodes-base.executeWorkflow":
                continue
            link_count += 1
            wid = node["parameters"]["workflowId"]["value"]
            assert wid in wfs, f"Broken sub-workflow ref {wid} in {wf['name']} / {node['name']}"
            child_triggers = [
                n["type"]
                for n in wfs[wid]["nodes"]
                if "trigger" in n["type"].lower() or n["type"] == "n8n-nodes-base.webhook"
            ]
            assert "n8n-nodes-base.executeWorkflowTrigger" in child_triggers, (
                f"{wf['name']} -> {wfs[wid]['name']} missing executeWorkflowTrigger"
            )
    assert link_count >= 10


# ---------------------------------------------------------------------------
# 2. Dispatcher ingress (00) — signature format, replay window, schema & PII
# ---------------------------------------------------------------------------
def test_dispatcher_ingress_validation_and_pii_stripping() -> None:
    js = _get_code("00_hackfusion_communications_dispatcher.json", "Validate HMAC Header & Schema")
    now = int(time.time())
    good_sig = f"t={now},v1=" + ("a" * 64)

    # Missing signature -> 401
    r1 = _run_js_node(js, {"headers": {}, "body": {}})["out"]
    assert r1["valid"] is False and r1["status_code"] == 401

    # Malformed signature -> 401
    r2 = _run_js_node(js, {"headers": {"x-loksuno-signature": "bad"}, "body": {}})["out"]
    assert r2["valid"] is False and r2["status_code"] == 401

    # Stale timestamp (replay >300s) -> 401
    stale_sig = f"t={now - 600},v1=" + ("a" * 64)
    r3 = _run_js_node(js, {"headers": {"x-loksuno-signature": stale_sig}, "body": {}})["out"]
    assert r3["valid"] is False and r3["status_code"] == 401

    # Missing required schema fields -> 422
    r4 = _run_js_node(
        js, {"headers": {"x-loksuno-signature": good_sig}, "body": {"event_id": "e1"}}
    )["out"]
    assert r4["valid"] is False and r4["status_code"] == 422

    # Valid event strips caller-supplied recipient PII
    r5 = _run_js_node(
        js,
        {
            "headers": {"x-loksuno-signature": good_sig},
            "body": {
                "event_id": "evt-1",
                "event_type": "citizen.acknowledgement",
                "recipient_type": "citizen",
                "correlation_id": "corr-1",
                "grievance": {"id": "grv-1", "description": "private details"},
                "recipient": {"email": "attacker@example.com", "phone": "+919999999999"},
            },
        },
    )["out"]
    assert r5["valid"] is True
    assert "recipient" not in r5["body"]
    assert "description" not in r5["body"]["grievance"]
    assert r5["body"]["grievance"] == {"id": "grv-1"}


# ---------------------------------------------------------------------------
# 3. Central Router (01) — routing, dedupe, citizen+voice rejection
# ---------------------------------------------------------------------------
def test_router_routes_dedupes_and_blocks_cross_audience_voice() -> None:
    js = _get_code("01_central_notification_router.json", "Validate, Normalize & Dedupe")
    sig = f"t={int(time.time())},v1=" + ("b" * 64)
    base = {"headers": {"x-loksuno-signature": sig}}

    # Citizen + voice forbidden -> 422
    bad = _run_js_node(
        js,
        {
            **base,
            "body": {
                "event_id": "e-v",
                "event_type": "voice.call",
                "recipient_type": "citizen",
                "correlation_id": "c1",
                "grievance": {"id": "g1"},
            },
        },
    )["out"]
    assert bad["valid"] is False and bad["status_code"] == 422

    # Citizen email + duplicate replay check
    ev = {
        **base,
        "body": {
            "event_id": "e-c1",
            "event_type": "citizen.acknowledgement",
            "recipient_type": "citizen",
            "correlation_id": "c2",
            "grievance": {"id": "g2"},
        },
    }
    first = _run_js_node(js, ev, {})
    assert first["out"]["valid"] is True and first["out"]["duplicate"] is False
    assert first["out"]["route"] == "citizen_email"
    second = _run_js_node(js, ev, first["static"])
    assert second["out"]["valid"] is True and second["out"]["duplicate"] is True

    # Contractor / Officer / Field / Unsupported routing
    assert (
        _run_js_node(
            js,
            {
                **base,
                "body": {
                    "event_id": "e-w",
                    "event_type": "worker.assignment.created",
                    "recipient_type": "contractor",
                    "correlation_id": "c3",
                    "grievance": {"id": "g3"},
                },
            },
        )["out"]["route"]
        == "worker_orchestrator"
    )
    assert (
        _run_js_node(
            js,
            {
                **base,
                "body": {
                    "event_id": "e-o",
                    "event_type": "sla.escalated",
                    "recipient_type": "officer",
                    "correlation_id": "c4",
                    "grievance": {"id": "g4"},
                },
            },
        )["out"]["route"]
        == "officer_alert"
    )
    assert (
        _run_js_node(
            js,
            {
                **base,
                "body": {
                    "event_id": "e-f",
                    "event_type": "field.delegation_created",
                    "recipient_type": "field_delegate",
                    "correlation_id": "c5",
                    "grievance": {"id": "g5"},
                },
            },
        )["out"]["route"]
        == "field_personnel_alert"
    )
    assert (
        _run_js_node(
            js,
            {
                **base,
                "body": {
                    "event_id": "e-u",
                    "event_type": "unknown.event",
                    "recipient_type": "citizen",
                    "correlation_id": "c6",
                    "grievance": {"id": "g6"},
                },
            },
        )["out"]["route"]
        == "unsupported"
    )


# ---------------------------------------------------------------------------
# 4. Email (07), WhatsApp (08), Voice (09) — strict sandbox & policy gates
# ---------------------------------------------------------------------------
def test_resend_email_sandbox_allowlist_and_live_gate() -> None:
    js = _get_code("07_resend_email_delivery.json", "Validate & Sandbox Gate")
    assert _run_js_node(js, {"to": "invalid"})["out"]["status"] == "skipped"
    assert (
        _run_js_node(js, {"to": "test@example.com", "delivery_mode": "sandbox"})["out"]["status"]
        == "sandbox_suppressed"
    )
    assert (
        _run_js_node(
            js,
            {
                "to": "blocked@example.com",
                "delivery_mode": "sandbox",
                "sandbox_allowlist": ["ok@example.com"],
            },
        )["out"]["status"]
        == "blocked_sandbox"
    )
    assert (
        _run_js_node(js, {"to": "ok@example.com", "delivery_mode": "live", "from": ""})["out"][
            "status"
        ]
        == "ready"
    )  # defaults safe sender
    live = _run_js_node(
        js,
        {
            "to": "ok@example.com",
            "delivery_mode": "live",
            "from": "noreply@verified.example",
            "subject": "Hi",
            "text": "Body",
        },
    )["out"]
    assert live["status"] == "ready"
    assert live["resend_payload"]["to"] == ["ok@example.com"]


def test_whatsapp_policy_and_sandbox_gate() -> None:
    js = _get_code("08_whatsapp_delivery.json", "Validate Consent & Sandbox Gate")
    assert (
        _run_js_node(
            js, {"allowed": False, "channel": "whatsapp", "recipient_phone_e164": "+919876543210"}
        )["out"]["status"]
        == "blocked_policy"
    )
    assert (
        _run_js_node(
            js,
            {
                "allowed": True,
                "channel": "whatsapp",
                "whatsapp_opt_in": False,
                "recipient_phone_e164": "+919876543210",
            },
        )["out"]["reason"]
        == "whatsapp_opt_out"
    )
    assert (
        _run_js_node(
            js, {"allowed": True, "channel": "whatsapp", "recipient_phone_e164": "987654"}
        )["out"]["status"]
        == "skipped"
    )
    assert (
        _run_js_node(
            js,
            {
                "allowed": True,
                "channel": "whatsapp",
                "recipient_phone_e164": "+919876543210",
                "delivery_mode": "sandbox",
            },
        )["out"]["status"]
        == "sandbox_suppressed"
    )
    assert (
        _run_js_node(
            js,
            {
                "allowed": True,
                "channel": "whatsapp",
                "recipient_phone_e164": "+919876543210",
                "delivery_mode": "live",
            },
        )["out"]["status"]
        == "blocked_config"
    )


def test_voice_blocks_citizens_window_and_sandbox() -> None:
    js = _get_code("09_phone_ai_voice_delivery.json", "Validate Voice Policy & Sandbox Gate")
    assert (
        _run_js_node(
            js,
            {
                "audience": "citizen",
                "allowed": True,
                "channel": "voice_call",
                "recipient_phone_e164": "+919876543210",
                "delivery_mode": "live",
            },
        )["out"]["status"]
        == "blocked_citizen_voice_forbidden"
    )
    assert (
        _run_js_node(
            js,
            {
                "audience": "contractor",
                "allowed": False,
                "channel": "voice_call",
                "recipient_phone_e164": "+919876543210",
            },
        )["out"]["status"]
        == "blocked_policy"
    )
    assert (
        _run_js_node(
            js,
            {
                "audience": "contractor",
                "allowed": True,
                "can_initiate_voice_call": False,
                "channel": "voice_call",
                "recipient_phone_e164": "+919876543210",
            },
        )["out"]["status"]
        == "blocked_policy"
    )
    assert (
        _run_js_node(
            js,
            {
                "audience": "contractor",
                "allowed": True,
                "channel": "voice_call",
                "recipient_phone_e164": "+919876543210",
                "delivery_mode": "sandbox",
            },
        )["out"]["status"]
        == "sandbox_suppressed"
    )
    assert (
        _run_js_node(
            js,
            {
                "audience": "contractor",
                "allowed": True,
                "channel": "voice_call",
                "recipient_phone_e164": "+919876543210",
                "delivery_mode": "live",
            },
        )["out"]["status"]
        == "blocked_config"
    )


# ---------------------------------------------------------------------------
# 5. Error Handler (06) — classification & PII/secret redaction
# ---------------------------------------------------------------------------
def test_error_handler_scrubs_pii_and_classifies_errors() -> None:
    js = _get_code("06_communication_error_handler.json", "Classify Error & Redact PII")
    err_retry = _run_js_node(
        js,
        {
            "workflow": {"name": "WF07"},
            "execution": {
                "id": "ex-1",
                "lastNodeExecuted": "Send",
                "error": {
                    "message": (
                        "503 timeout sending to alice@example.com +919876543210 "
                        "Bearer secretTok123 ?token=abc re_1234567890abcdef"
                    )
                },
            },
        },
    )["out"]
    assert err_retry["error_class"] == "RETRYABLE"
    summary = err_retry["error_summary"]
    assert "alice@example.com" not in summary
    assert "9876543210" not in summary
    assert "secretTok123" not in summary
    assert "re_1234567890abcdef" not in summary
    assert "?token=[redacted]" in summary

    err_perm = _run_js_node(
        js,
        {
            "workflow": {"name": "WF08"},
            "execution": {"id": "ex-2", "error": {"message": "401 invalid signature"}},
        },
    )["out"]
    assert err_perm["error_class"] == "PERMANENT"
