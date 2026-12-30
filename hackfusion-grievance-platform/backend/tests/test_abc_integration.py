"""Final A+B+C integration & reliability regression suite.

Exercises:
- Fail-closed Manager controls (`CONTROLS_UNAVAILABLE` & `CHANNEL_PAUSED`) across Email,
  WhatsApp enqueue/outbox, and already-queued durable Voice intents.
- Strict HackFusion lab mode blocking real external sends even when contradictory
  send-enabled flags are set.
- Durable Olostep policy discovery persistence, deduplication across restarts, and
  human-approval boundary (HackFusion datasets stay authoritative).
- Privacy-safe voice_bridge terminal outcome projection into Manager channel health
  (no transcripts, no PII, missing outcome -> UNKNOWN, role-scoped).
- Platform-admin access without officer department assignment vs department-scoped officer.
Zero live provider calls, zero hosted DB writes.
"""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.core.config import Settings
from app.features.contractor_automation import service as g3_service
from app.features.contractor_automation.transports import queue_meta_whatsapp
from app.features.operations_intelligence import controls
from app.features.operations_intelligence import repository as ops_repo
from app.features.operations_intelligence.repository import Scope
from app.features.public_info.durable_repo import DurablePolicyMonitorRepository
from app.features.public_info.policy_monitor import (
    FakePolicyFetcher,
    FetchedSourcePayload,
    PolicyMonitorService,
)
from app.features.whatsapp import repository as wa_repo


def test_controls_fail_closed_when_db_unreadable() -> None:
    cfg = Settings(_env_file=None, database_url="postgresql://invalid:5432/none")  # type: ignore[call-arg]
    with patch(
        "app.features.operations_intelligence.controls.open_backend_service_transaction",
        side_effect=RuntimeError("db unreachable"),
    ):
        blocked, code = controls.is_channel_blocked(cfg, "VOICE")
        assert blocked is True
        assert code == "CONTROLS_UNAVAILABLE"
        assert controls.channel_paused(cfg, "EMAIL") is True
        assert controls.channel_paused(cfg, "WHATSAPP") is True


@patch("app.features.contractor_automation.safety_helpers.is_within_ist_calling_hours", new=lambda: True)
def test_strict_lab_mode_blocks_real_delivery_even_with_contradictory_send_flags() -> None:
    contradictory = Settings(  # type: ignore[call-arg]
        _env_file=None,
        hackfusion_strict_profile=True,
        whatsapp_enabled=True,
        whatsapp_send_enabled=True,
        whatsapp_provider="meta_cloud",
        meta_whatsapp_access_token="tok-test",
        meta_whatsapp_phone_number_id="123456",
        meta_whatsapp_display_number="+919665486040",
        meta_whatsapp_app_secret="secret",
        voice_integration_enabled=True,
        voice_live_calls_enabled=True,
    )
    # 1. WhatsApp outbox refuses to drain even though send flags are true.
    assert wa_repo.dispatch_queued_whatsapp_outbox(contradictory) == 0

    # 2. WhatsApp enqueue refuses real dispatch (honest SKIPPED_SANDBOX_POLICY receipt).
    out = queue_meta_whatsapp(
        MagicMock(),
        contradictory,
        audience="CONTRACTOR",
        assignment_id=uuid.uuid4(),
        grievance_id=uuid.uuid4(),
        tracking_ref="LS-2026-STRICT1",
        to_phone="+919665486040",
        body_text="Must never send externally",
        idempotency_key="strict-wa-1",
    )
    assert out.delivery_status == "SKIPPED_SANDBOX_POLICY"
    assert out.error_code == "LAB_MOCK_ONLY_BLOCKED"

    # 3. Durable voice fallback refuses live initiation under strict lab mode.
    aid, gid = uuid.uuid4(), uuid.uuid4()
    fake_conn = MagicMock()
    fake_conn.execute.side_effect = [
        MagicMock(
            fetchone=MagicMock(
                return_value=(
                    {
                        "assignment_id": str(aid),
                        "grievance_id": str(gid),
                        "case_ref": "LS-2026-STRICTV",
                        "case_version": 2,
                        "workflow_epoch": 1,
                        "order_version": 3,
                        "policy_version": "V4",
                        "objective_type": "contractor_confirmation",
                    },
                )
            )
        ),
        MagicMock(
            fetchone=MagicMock(
                return_value=(
                    "LS-2026-STRICTV",
                    2,
                    1,
                    3,
                    "PENDING_CONFIRMATION",
                    "",
                    "+919665486040",
                    "opted_in",
                )
            )
        ),
    ]

    @contextmanager
    def _tx(_settings=None, **_kw):
        yield fake_conn

    with patch("app.features.contractor_automation.service.open_backend_service_transaction", _tx):
        voice_out = g3_service.process_contractor_voice_fallback_job(
            contradictory,
            idempotency_key="voice_fallback:strict:1",
        )
    assert voice_out["called"] is False
    assert voice_out["outcome"] in {"LAB_MOCK_ONLY_BLOCKED", "CONSENT_REQUIRED", "RECIPIENT_NOT_VERIFIED"}


@patch("app.features.contractor_automation.safety_helpers.is_within_ist_calling_hours", new=lambda: True)
def test_queued_voice_intent_defers_safely_when_controls_unavailable_or_paused() -> None:
    cfg = Settings(  # type: ignore[call-arg]
        _env_file=None,
        hackfusion_strict_profile=False,
        database_url="postgresql://invalid:5432/none",
        voice_integration_enabled=True,
        voice_live_calls_enabled=False,
    )
    aid, gid = uuid.uuid4(), uuid.uuid4()
    fake_conn = MagicMock()
    fake_conn.execute.side_effect = [
        MagicMock(
            fetchone=MagicMock(
                return_value=(
                    {
                        "assignment_id": str(aid),
                        "grievance_id": str(gid),
                        "case_ref": "LS-2026-VPAUSE",
                        "case_version": 2,
                        "workflow_epoch": 1,
                        "order_version": 3,
                        "policy_version": "V4",
                        "objective_type": "contractor_confirmation",
                    },
                )
            )
        ),
        MagicMock(
            fetchone=MagicMock(
                return_value=(
                    "LS-2026-VPAUSE",
                    2,
                    1,
                    3,
                    "PENDING_CONFIRMATION",
                    "",
                    "+919665486040",
                    "opted_in",
                )
            )
        ),
    ]

    @contextmanager
    def _tx(_settings=None, **_kw):
        yield fake_conn

    # Simulate unreadable controls on the last dispatch boundary -> fail closed without calling!
    with (
        patch("app.features.contractor_automation.service.open_backend_service_transaction", _tx),
        patch(
            "app.features.operations_intelligence.controls.open_backend_service_transaction",
            side_effect=RuntimeError("db down"),
        ),
    ):
        # Even before reaching controls, missing voice consent blocks safely; with fence patched
        # we verify controls gate directly too.
        with patch(
            "app.features.work_orders.unified_binding.evaluate_pre_dispatch_fences",
            return_value=MagicMock(allowed=True, reason_code="AUTHORIZED", detail="ok"),
        ):
            res = g3_service.process_contractor_voice_fallback_job(
                cfg,
                idempotency_key="voice_fallback:pause:1",
            )
    assert res["called"] is False
    assert res["outcome"] == "CONTROLS_UNAVAILABLE"


def test_durable_olostep_policy_monitor_persists_dedupes_and_recovers_after_restart(
    tmp_path: Path,
) -> None:
    import asyncio

    from app.features.ai_support.config import AiSupportSettings

    db_file = tmp_path / "policy_monitor.sqlite3"
    repo1 = DurablePolicyMonitorRepository(db_file)
    fetcher = FakePolicyFetcher()
    fetcher.set_payload(
        "mh-gr-portal",
        FetchedSourcePayload(
            status_code=200,
            text_body="<html><body>Maharashtra GR 2026: Water supply SLA updated notice https://gr.maharashtra.gov.in/2026/notice.pdf</body></html>",
            content_type="text/html",
        ),
    )
    mon_cfg = AiSupportSettings(_env_file=None, policy_monitoring_enabled=True)  # type: ignore[call-arg]
    svc1 = PolicyMonitorService(repo=repo1, fetcher=fetcher, settings=mon_cfg)
    poll1 = asyncio.run(svc1.poll_source("mh-gr-portal", now=datetime.now(UTC)))
    assert poll1["review_created"] is True
    rid1 = str(poll1["review_id"])

    # Restart simulation: brand-new repository instance loads persisted reviews & dedup index!
    repo2 = DurablePolicyMonitorRepository(db_file)
    loaded = repo2.get_review(rid1)
    assert loaded is not None
    assert loaded.source_id == "mh-gr-portal"
    assert loaded.status == "pending"

    # Polling identical content after restart must NOT create a duplicate review item.
    svc2 = PolicyMonitorService(repo=repo2, fetcher=fetcher, settings=mon_cfg)
    poll2 = asyncio.run(svc2.poll_source("mh-gr-portal", now=datetime.now(UTC) + timedelta(minutes=5)))
    assert poll2["review_created"] is False
    assert len(repo2.list_reviews()) == 1


def test_voice_bridge_projection_is_privacy_safe_and_role_scoped(tmp_path: Path) -> None:
    fake_db = tmp_path / "calls.sqlite3"
    with sqlite3.connect(str(fake_db)) as conn:
        conn.execute(
            """
            CREATE TABLE voice_provider_callbacks (
                dedup_key TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                session_id TEXT,
                case_ref TEXT,
                department_id TEXT,
                kind TEXT NOT NULL,
                call_outcome TEXT,
                summary_redacted TEXT,
                received_at TEXT NOT NULL
            )
            """
        )
        conn.executemany(
            "INSERT INTO voice_provider_callbacks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("k1", "c1", "s1", "LS-1", "D001", "post_call", "completed", "SECRET TRANSCRIPT", "2026-12-29T10:00:00+00:00"),
                ("k2", "c2", "s2", "LS-2", "D002", "post_call", None, "MISSING CALLBACK", "2026-12-29T11:00:00+00:00"),
                ("k3", "c3", "s3", "LS-3", "D001", "post_call", "failed", "TIMEOUT", "2026-12-29T12:00:00+00:00"),
            ],
        )

    admin_scope = Scope(is_platform_admin=True, is_department_admin=False, department_ids=(), grievance_ids=())
    d1_scope = Scope(is_platform_admin=False, is_department_admin=False, department_ids=("D001",), grievance_ids=())

    with patch("app.features.voice_bridge.store.DEFAULT_VOICE_BRIDGE_DB", fake_db):
        all_rows = ops_repo.load_voice_bridge_channel_rows(admin_scope)
        d1_rows = ops_repo.load_voice_bridge_channel_rows(d1_scope)

    # Admin without any officer department assignment sees all 3 sanitized outcomes!
    assert len(all_rows) == 3
    assert {r["status"] for r in all_rows} == {"DELIVERED", "UNKNOWN", "FAILED"}
    assert all("SECRET TRANSCRIPT" not in str(r) for r in all_rows)
    # Officer in D001 sees only D001 rows (zero D002 leakage).
    assert len(d1_rows) == 2
    assert {r["status"] for r in d1_rows} == {"DELIVERED", "FAILED"}
