"""Unit tests for the local-only compliance target safety preflight."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "check_local_target.py"
_SPEC = importlib.util.spec_from_file_location("check_local_target", _SCRIPT_PATH)
assert _SPEC and _SPEC.loader
_MOD = importlib.util.module_from_spec(_SPEC)
sys.modules["check_local_target"] = _MOD
_SPEC.loader.exec_module(_MOD)


def _valid_local_env() -> dict[str, str]:
    return {
        "SUPABASE_PROJECT_REF": "hackfusion-grievance-platform",
        "DATABASE_URL": "postgresql://loksuno_app:local@127.0.0.1:54322/postgres",
        "SUPABASE_MIGRATION_DATABASE_URL": "postgresql://postgres:postgres@127.0.0.1:54322/postgres",
        "SUPABASE_URL": "http://127.0.0.1:54321",
        "VITE_SUPABASE_URL": "http://127.0.0.1:54321",
        "VITE_API_BASE_URL": "http://127.0.0.1:8010",
        "STORAGE_ENDPOINT_URL": "http://127.0.0.1:54321/storage/v1",
        "N8N_DISPATCH_WEBHOOK_URL": "http://127.0.0.1:5678/webhook/loksuno-dispatch",
        "N8N_DISPATCH_ENABLED": "false",
        "EMAIL_DELIVERY_MODE": "disabled",
        "PHONE_OTP_SEND_ENABLED": "false",
    }


def test_accepts_isolated_loopback_env() -> None:
    result = _MOD.evaluate_local_compliance_target(_valid_local_env(), source="test")
    assert result.ok is True
    assert result.errors == []


def test_rejects_hosted_supabase_url_and_project_ref() -> None:
    env = _valid_local_env()
    env["SUPABASE_URL"] = "https://derkqrxjvjwyhkpbugsf.supabase.co"
    env["SUPABASE_PROJECT_REF"] = "derkqrxjvjwyhkpbugsf"
    result = _MOD.evaluate_local_compliance_target(env, source="test")
    assert result.ok is False
    assert any("derkqrxjvjwyhkpbugsf" in e for e in result.errors)


def test_rejects_pooler_and_non_loopback_hosts() -> None:
    env = _valid_local_env()
    env["DATABASE_URL"] = "postgresql://user:pass@aws-0-ap-south-1.pooler.supabase.com:6543/postgres"
    env["VITE_API_BASE_URL"] = "https://api.example.org"
    result = _MOD.evaluate_local_compliance_target(env, source="test")
    assert result.ok is False
    assert any("pooler.supabase.com" in e for e in result.errors)
    assert any("api.example.org" in e for e in result.errors)


def test_rejects_live_email_or_otp_sending() -> None:
    env = _valid_local_env()
    env["EMAIL_DELIVERY_MODE"] = "live"
    env["PHONE_OTP_SEND_ENABLED"] = "true"
    result = _MOD.evaluate_local_compliance_target(env, source="test")
    assert result.ok is False
    assert any("EMAIL_DELIVERY_MODE" in e for e in result.errors)
    assert any("PHONE_OTP_SEND_ENABLED" in e for e in result.errors)


def test_warns_when_n8n_enabled_before_verification() -> None:
    env = _valid_local_env()
    env["N8N_DISPATCH_ENABLED"] = "true"
    result = _MOD.evaluate_local_compliance_target(env, source="test")
    assert result.ok is True
    assert any("N8N_DISPATCH_ENABLED" in w for w in result.warnings)


def test_rejects_missing_required_override_keys() -> None:
    env = _valid_local_env()
    env.pop("STORAGE_ENDPOINT_URL")
    result = _MOD.evaluate_local_compliance_target(env, source="test")
    assert result.ok is False
    assert any("STORAGE_ENDPOINT_URL" in e for e in result.errors)
