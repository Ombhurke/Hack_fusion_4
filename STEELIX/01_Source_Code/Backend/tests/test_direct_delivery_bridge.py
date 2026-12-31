"""Unit tests for the Render single-service Direct Delivery Bridge in live_local_dispatch."""

from __future__ import annotations

import json
import subprocess
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from app.core.config import Settings
from app.features.communications import live_local_dispatch as lld
from app.features.communications.security import verify_n8n_webhook_signature


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "_env_file": None,
        "app_env": "production",
        "communication_orchestrator_mode": "python",
        "n8n_base_url": "https://example.app.n8n.cloud",
        "n8n_dispatcher_header_secret": "hdr-secret-placeholder-1234",
        "n8n_webhook_secret": "hmac-secret-placeholder-at-least-32-bytes",
    }
    base.update(overrides)
    return Settings(**base)


def _run_js_node(wf_filename: str, node_name: str, inp: dict[str, Any], trig: dict[str, Any]) -> dict[str, Any]:
    wf = json.loads((lld.WF_DIR / wf_filename).read_text(encoding="utf-8"))
    js = next(n["parameters"]["jsCode"] for n in wf["nodes"] if n["name"] == node_name)
    harness = (
        f"const $input={{first:()=>({{json:{json.dumps(inp)}}})}};"
        f"const $=(_)=>({{first:()=>({{json:{json.dumps(trig)}}})}});"
        f"const res=(()=>{{{js}}})();"
        f"console.log(JSON.stringify(res[0].json));"
    )
    proc = subprocess.run(
        ["node", "-e", harness], capture_output=True, text=True, timeout=10, check=True
    )
    return json.loads(proc.stdout)


def test_python_renderers_match_frozen_js_nodes_exactly() -> None:
    if not lld._has_node():
        pytest.skip("Node.js binary not available in this environment")

    cit_inp_pub = {
        "allowed": True,
        "recipient_id": "u-1",
        "recipient_name": "Om <Test>",
        "recipient_email": "cit@example.com",
        "recipient_phone_e164": "+919022434807",
        "phone_number_id": "1376908328839984",
        "grievance_id": "g-1",
        "tracking_ref": "LS-2026-TEST1",
        "status": "SUBMITTED",
        "department_name": "Electricity Distribution Department",
        "issue_title": "Streetlight out",
        "safe_summary": "Pole #4 lamp dark & flickering",
        "progress_update": "Logged for review.",
        "updated_at": "2026-12-31T06:00:00Z",
        "track_url": "https://hack-fusion-4.vercel.app/portal/grievances/LS-2026-TEST1",
        "receipt_url": "",
        "template_name": "loksuno_case_update",
        "template_language": "en",
        "template_approved": False,
        "within_24h_window": True,
    }
    cit_trig = {
        "event": {
            "event_type": "grievance.submitted",
            "event_id": "ev-1",
            "correlation_id": "cor-1",
            "delivery_mode": "live",
        }
    }
    cit_res_inp = dict(
        cit_inp_pub,
        status="RESOLVED",
        receipt_url="https://hack-fusion-4.vercel.app/receipt?ref=LS-2026-TEST1&token=abc",
    )
    cit_res_trig = {
        "event": {
            "event_type": "grievance.resolved",
            "event_id": "ev-2",
            "correlation_id": "cor-2",
            "delivery_mode": "live",
        }
    }
    cit_local_inp = dict(
        cit_inp_pub,
        track_url="http://127.0.0.1:5173/portal/grievances/LS-2026-TEST1",
    )
    con_inp = {
        "allowed": True,
        "recipient_id": "w-1",
        "recipient_name": "Om Bhurke",
        "recipient_email": "om@example.com",
        "recipient_phone_e164": "+919022434807",
        "phone_number_id": "1376908328839984",
        "grievance_id": "g-1",
        "tracking_ref": "LS-2026-TEST1",
        "assignment_id": "a-1",
        "work_order_number": "WO-2026-01",
        "department_name": "Electricity Distribution Department",
        "safe_summary": "Replace streetlight slab near chowk.",
        "location_text": "Main Chowk, Nanded",
        "map_url": "https://www.google.com/maps?q=19.138300,77.321000",
        "visit_window": "31 Dec 2026, 10:00 AM",
        "deadline_at": "31 Dec 2026, 05:00 PM",
        "portal_url": "https://hack-fusion-4.vercel.app/contractor/respond?assignment=a-1&token=xyz",
        "action_links": {
            "accept": "https://hack-fusion-4.vercel.app/contractor/respond?assignment=a-1&token=xyz&action=ACCEPT",
            "decline": "https://hack-fusion-4.vercel.app/contractor/respond?assignment=a-1&token=xyz&action=DECLINE",
            "clarify": "https://hack-fusion-4.vercel.app/contractor/respond?assignment=a-1&token=xyz&action=CLARIFY",
        },
        "template_name": "loksuno_contracter_task",
        "template_language": "en",
        "template_approved": False,
        "within_24h_window": True,
    }
    con_trig = {
        "event": {
            "event_type": "contractor.assigned",
            "event_id": "ev-3",
            "correlation_id": "cor-3",
            "delivery_mode": "live",
        }
    }

    cases = [
        ("02_citizen_email_notifications.json", "Render Citizen Template (EN/HI/MR)", lld._render_citizen_email_py, cit_inp_pub, cit_trig),
        ("02_citizen_email_notifications.json", "Render Citizen Template (EN/HI/MR)", lld._render_citizen_email_py, cit_res_inp, cit_res_trig),
        ("02_citizen_email_notifications.json", "Shape Citizen WhatsApp Payload", lld._render_citizen_wa_py, cit_inp_pub, cit_trig),
        ("02_citizen_email_notifications.json", "Shape Citizen WhatsApp Payload", lld._render_citizen_wa_py, cit_res_inp, cit_res_trig),
        ("02_citizen_email_notifications.json", "Shape Citizen WhatsApp Payload", lld._render_citizen_wa_py, cit_local_inp, cit_trig),
        ("03_worker_assignment_email.json", "Compose Assignment Email", lld._render_contractor_email_py, con_inp, con_trig),
        ("04_contractor_communication_orchestrator.json", "Shape Contractor WhatsApp Payload", lld._render_contractor_wa_py, con_inp, con_trig),
    ]
    for wf_file, node_name, py_fn, inp, trig in cases:
        js_out = _run_js_node(wf_file, node_name, inp, trig)
        py_out = py_fn(inp, trig)
        assert py_out == js_out, f"Mismatch for {wf_file} :: {node_name}"
        with patch.object(lld, "_has_node", return_value=False):
            assert lld._render_n8n_js_node(wf_file, node_name, inp, trig) == js_out


def test_safe_public_https_url_blocks_localhost() -> None:
    assert lld._safe_public_https_url("https://hack-fusion-4.vercel.app/receipt?x=1") == (
        "https://hack-fusion-4.vercel.app/receipt?x=1"
    )
    assert lld._safe_public_https_url("http://hack-fusion-4.vercel.app/receipt") == ""
    assert lld._safe_public_https_url("https://127.0.0.1:5173/receipt") == ""
    assert lld._safe_public_https_url("https://localhost/receipt") == ""
    assert lld._safe_public_https_url("https://dev.local/receipt") == ""


def test_load_direct_webhook_config_and_should_run_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("N8N_BASE_URL", raising=False)
    monkeypatch.delenv("N8N_DISPATCHER_HEADER_SECRET", raising=False)
    monkeypatch.delenv("N8N_WEBHOOK_SECRET", raising=False)
    with patch.object(lld, "_load_n8n_mcp_credentials", return_value=("", "")):
        cfg = lld._load_direct_webhook_config(_settings())
        assert cfg == (
            "https://example.app.n8n.cloud/webhook/loksuno-direct-delivery",
            "hdr-secret-placeholder-1234",
            "hmac-secret-placeholder-at-least-32-bytes",
        )
        assert lld._should_run_bridge(_settings()) is True
        assert lld._should_run_bridge(_settings(app_env="test")) is False
        assert lld._should_run_bridge(_settings(communication_orchestrator_mode="n8n")) is False
        assert lld._load_direct_webhook_config(_settings(n8n_base_url="http://insecure.local")) is None
        assert lld._load_direct_webhook_config(_settings(n8n_webhook_secret="short")) is None
        assert lld._load_direct_webhook_config(_settings(n8n_dispatcher_header_secret="")) is None


def test_direct_webhook_runner_signs_payload_and_rejects_voice() -> None:
    secret = "hmac-secret-placeholder-at-least-32-bytes"
    hdr = "hdr-secret-placeholder-1234"
    runner = lld._N8nDirectWebhookRunner(
        "https://example.app.n8n.cloud/webhook/loksuno-direct-delivery",
        hdr,
        secret,
    )
    captured: list[Any] = []

    class _FakeResp:
        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *_: Any) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps({"status": "accepted", "execution_id": "exec-99"}).encode("utf-8")

    def _fake_urlopen(req: Any, timeout: int = 25) -> _FakeResp:
        captured.append((req, timeout))
        return _FakeResp()

    with patch.object(lld, "urlopen", side_effect=_fake_urlopen):
        eid_em = runner.execute_subworkflow(lld.GMAIL_WF_ID, {"to": "user@example.com"})
        eid_wa = runner.execute_subworkflow(lld.META_WA_WF_ID, {"recipient_phone_e164": "+919022434807"})

    assert eid_em == "exec-99"
    assert eid_wa == "exec-99"
    assert len(captured) == 2

    for (req, timeout), expected_channel in zip(captured, ("email", "whatsapp"), strict=True):
        assert timeout == 25
        assert req.full_url == "https://example.app.n8n.cloud/webhook/loksuno-direct-delivery"
        assert req.get_header("X-hackfusion-webhook-secret") == hdr
        sig = req.get_header("X-loksuno-signature")
        assert sig is not None
        assert verify_n8n_webhook_signature(
            secret=secret, raw_body=req.data, signature_header=sig
        )
        decoded = json.loads(req.data.decode("utf-8"))
        assert decoded["channel"] == expected_channel
        assert isinstance(decoded["payload"], dict)

    with pytest.raises(ValueError, match="Unsupported direct delivery workflow ID"):
        runner.execute_subworkflow("NtKJKYk8BwwpcFmr", {"call": "blocked"})


def test_create_n8n_runner_prefers_mcp_then_direct_webhook(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("N8N_BASE_URL", raising=False)
    monkeypatch.delenv("N8N_DISPATCHER_HEADER_SECRET", raising=False)
    monkeypatch.delenv("N8N_WEBHOOK_SECRET", raising=False)

    fake_mcp = MagicMock()
    with (
        patch.object(lld, "_load_n8n_mcp_credentials", return_value=("https://mcp.local", "Bearer x")),
        patch.object(lld, "_N8nMcpRunner", return_value=fake_mcp) as mcp_cls,
    ):
        assert lld._create_n8n_runner(_settings()) is fake_mcp
        mcp_cls.assert_called_once_with("https://mcp.local", "Bearer x")

    with patch.object(lld, "_load_n8n_mcp_credentials", return_value=("", "")):
        runner = lld._create_n8n_runner(_settings())
        assert isinstance(runner, lld._N8nDirectWebhookRunner)
        assert lld._create_n8n_runner(_settings(n8n_base_url="")) is None
