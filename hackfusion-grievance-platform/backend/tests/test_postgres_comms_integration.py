"""Phase 2 isolated localhost PostgreSQL 17 tests for comms repository & recipient resolver.

SAFETY GUARANTEE:
- Executes ONLY when `ISOLATED_TEST_DATABASE_URL` points strictly to `127.0.0.1` or `localhost`.
- Runs inside a single rolled-back transaction (reusing the real connection via contextmanager)
  so all CHECK constraints, RLS policies, SAVEPOINT fallbacks, and RPCs are exercised verbatim with
  zero persistent mutations.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import psycopg
import pytest

from app.core.config import Settings
from app.features.communications import postgres_repository as pg_repo_mod
from app.features.communications import recipient_resolver as resolver_mod
from app.features.communications.n8n_client import StoredDeliveryLog
from app.features.communications.postgres_repository import PostgresCommunicationRepository
from app.features.communications.recipient_resolver import PostgresRecipientResolver

REPO_ROOT = Path(__file__).resolve().parents[2]
MIG_1A = (
    REPO_ROOT
    / "supabase/migrations/20261229000200_production_comms_rls_and_outbox_hardening.sql"
)
MIG_1B = REPO_ROOT / "supabase/migrations/20261229000300_force_rls_live_tables_hardening.sql"

_COMMS_BASELINE_DDL = """
ALTER TABLE app.field_contacts
    ADD COLUMN IF NOT EXISTS whatsapp_phone text,
    ADD COLUMN IF NOT EXISTS whatsapp_phone_valid boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS whatsapp_opt_in_status text NOT NULL DEFAULT 'unknown',
    ADD COLUMN IF NOT EXISTS availability_status text NOT NULL DEFAULT 'AVAILABLE';

CREATE TABLE IF NOT EXISTS app.contractor_assignments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE RESTRICT,
    contractor_contact_id uuid NOT NULL REFERENCES app.field_contacts(id) ON DELETE RESTRICT,
    field_visit_schedule_id uuid,
    assigned_by_officer_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    assignment_status text NOT NULL DEFAULT 'PENDING_CONFIRMATION'
        CHECK (assignment_status IN (
            'PENDING_CONFIRMATION','ACCEPTED','REJECTED','EXPIRED',
            'IN_PROGRESS','COMPLETED','REASSIGNED','CANCELLED'
        )),
    work_instructions text NOT NULL CHECK (char_length(btrim(work_instructions)) >= 5),
    visit_date date NOT NULL,
    visit_window_start time NOT NULL,
    visit_window_end time NOT NULL CHECK (visit_window_end > visit_window_start),
    resolution_deadline timestamptz NOT NULL,
    confirmation_deadline timestamptz NOT NULL,
    confirmation_token_hash text NOT NULL,
    confirmation_decision_note text,
    confirmed_at timestamptz,
    started_at timestamptz,
    completed_at timestamptz,
    reassigned_from_id uuid REFERENCES app.contractor_assignments(id) ON DELETE SET NULL,
    phone_fallback_attempts integer NOT NULL DEFAULT 0,
    phone_fallback_max_attempts integer NOT NULL DEFAULT 2,
    phone_fallback_next_at timestamptz,
    phone_fallback_last_status text,
    idempotency_key text UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE ON TABLE app.contractor_assignments TO loksuno_service_worker;
ALTER TABLE app.contractor_assignments ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS contractor_assignments_worker_access ON app.contractor_assignments;
CREATE POLICY contractor_assignments_worker_access ON app.contractor_assignments
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

CREATE TABLE IF NOT EXISTS app.contractor_communication_logs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    assignment_id uuid REFERENCES app.contractor_assignments(id) ON DELETE CASCADE,
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    audience text NOT NULL CHECK (audience IN ('CONTRACTOR', 'CITIZEN', 'OFFICER')),
    channel text NOT NULL CHECK (channel IN ('EMAIL', 'WHATSAPP', 'PHONE_CALL', 'IN_APP')),
    event_stage text NOT NULL,
    recipient_masked text NOT NULL,
    subject text,
    body_preview text NOT NULL,
    delivery_status text NOT NULL CHECK (delivery_status IN (
        'QUEUED','SENT','DELIVERED','FAILED',
        'PROVIDER_NOT_CONFIGURED','SKIPPED_SANDBOX_POLICY','RECEIVED'
    )),
    provider_name text,
    provider_message_sid text,
    error_code text,
    error_detail text,
    retry_count integer NOT NULL DEFAULT 0,
    idempotency_key text NOT NULL UNIQUE,
    attempted_at timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE ON TABLE app.contractor_communication_logs TO loksuno_service_worker;
ALTER TABLE app.contractor_communication_logs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS contractor_comm_logs_worker_access ON app.contractor_communication_logs;
CREATE POLICY contractor_comm_logs_worker_access ON app.contractor_communication_logs
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');

CREATE TABLE IF NOT EXISTS app.work_orders (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    work_order_number text NOT NULL UNIQUE,
    grievance_id uuid NOT NULL REFERENCES app.grievances(id) ON DELETE CASCADE,
    department_id uuid NOT NULL REFERENCES app.departments(id) ON DELETE RESTRICT,
    jurisdiction_id uuid REFERENCES app.jurisdictions(id) ON DELETE SET NULL,
    contractor_contact_id uuid REFERENCES app.field_contacts(id) ON DELETE SET NULL,
    contractor_assignment_id uuid REFERENCES app.contractor_assignments(id) ON DELETE SET NULL,
    created_by_officer_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE RESTRICT,
    status text NOT NULL DEFAULT 'DRAFT',
    priority text NOT NULL DEFAULT 'MEDIUM',
    title text NOT NULL,
    issue_description text NOT NULL,
    work_instructions text NOT NULL,
    version integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE ON TABLE app.work_orders TO loksuno_service_worker;
ALTER TABLE app.work_orders ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS work_orders_worker_access ON app.work_orders;
CREATE POLICY work_orders_worker_access ON app.work_orders
    FOR ALL TO loksuno_service_worker
    USING (current_setting('app.execution_context', true) = 'backend_worker')
    WITH CHECK (current_setting('app.execution_context', true) = 'backend_worker');
"""  # noqa: E501


def _isolated_localhost_dsn() -> str | None:
    dsn = (os.getenv("ISOLATED_TEST_DATABASE_URL") or "").strip()
    if not dsn:
        return None
    parsed = urlparse(dsn)
    if parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise RuntimeError(
            f"Refusing non-local ISOLATED_TEST_DATABASE_URL host={parsed.hostname!r}."
        )
    return dsn


def test_postgres_repo_and_resolver_end_to_end(monkeypatch: pytest.MonkeyPatch) -> None:
    dsn = _isolated_localhost_dsn()
    if not dsn:
        pytest.skip("ISOLATED_TEST_DATABASE_URL not set; skipping live Phase 2 integration test.")

    settings = Settings(
        app_env="test",
        database_url=dsn,
        worker_contact_tz="Asia/Kolkata",
        worker_contact_start_hour=8,
        worker_contact_end_hour=20,
    )
    ist_day = datetime(2026, 12, 29, 6, 0, tzinfo=UTC)  # 11:30 IST
    ist_night = datetime(2026, 12, 29, 18, 0, tzinfo=UTC)  # 23:30 IST

    with psycopg.connect(dsn, autocommit=False, connect_timeout=5) as conn:
        try:
            with conn.cursor() as cur:
                cur.execute(_COMMS_BASELINE_DDL)
                cur.execute(MIG_1A.read_text(encoding="utf-8"))
                cur.execute(MIG_1B.read_text(encoding="utf-8"))
                cur.execute(
                    "GRANT SELECT ON TABLE app.grievances, app.departments, app.field_contacts, "
                    "app.notification_suppressions, app.staff_assignments, app.platform_admins "
                    "TO loksuno_service_worker"
                )

                cit_id = uuid.uuid4()
                off_id = uuid.uuid4()
                dept_id = uuid.uuid4()
                src_dept = f"W{dept_id.hex[:6]}"
                jur_id = uuid.uuid4()
                cat_id = f"C{dept_id.hex[:6]}"
                grv_id = uuid.uuid4()
                doc_id = uuid.uuid4()
                ver_id = uuid.uuid4()
                fc_id = uuid.uuid4()
                ca_id = uuid.uuid4()
                wo_id = uuid.uuid4()

                for uid, email in (
                    (cit_id, f"cit-{cit_id.hex[:8]}@example.test"),
                    (off_id, f"off-{off_id.hex[:8]}@example.test"),
                ):
                    cur.execute(
                        """
                        INSERT INTO auth.users (
                            id, instance_id, aud, role, email, email_confirmed_at,
                            raw_app_meta_data, raw_user_meta_data, created_at, updated_at
                        )
                        VALUES (
                            %s, '00000000-0000-0000-0000-000000000000',
                            'authenticated', 'authenticated', %s, now(),
                            '{}'::jsonb, '{}'::jsonb, now(), now()
                        )
                        """,
                        (uid, email),
                    )
                cur.execute(
                    """
                    INSERT INTO app.departments (
                        id, source_department_id, department_name,
                        service_scope, jurisdiction_type, is_real_contact
                    )
                    VALUES (%s, %s, 'Water Supply Test', 'civic', 'DISTRICT', false)
                    """,
                    (dept_id, src_dept),
                )
                cur.execute(
                    """
                    INSERT INTO app.jurisdictions (
                        id, jurisdiction_code, name, jurisdiction_level
                    )
                    VALUES (%s, %s, 'Test Taluka', 'TALUKA')
                    """,
                    (jur_id, f"J{jur_id.hex[:6]}"),
                )
                cur.execute(
                    """
                    INSERT INTO app.category_master (
                        category_id, category_name, subcategory, responsible_department_id,
                        source_department_id, default_assignee_label, sla_days,
                        sensitive, identity_hiding, default_priority,
                        auto_resolution_allowed, policy_note
                    )
                    VALUES (
                        %s, 'Pipe Leak', 'Main', %s, %s, 'Officer',
                        2, false, false, 'MEDIUM', false, 'note'
                    )
                    """,
                    (cat_id, dept_id, src_dept),
                )
                cur.execute(
                    """
                    INSERT INTO app.grievances (
                        id, tracking_ref, citizen_user_id, category_id, department_id,
                        jurisdiction_id, status, priority, is_sensitive, identity_hiding,
                        auto_resolution_allowed, title, public_summary, preferred_language
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, 'SUBMITTED', 'MEDIUM',
                        false, false, false, 'Leak test', 'Broken pipe on main road', 'en'
                    )
                    """,
                    (grv_id, f"LS-P2-{grv_id.hex[:6]}", cit_id, cat_id, dept_id, jur_id),
                )
                cur.execute(
                    """
                    INSERT INTO app.field_contact_documents (
                        id, department_id, display_name, created_by
                    )
                    VALUES (%s, %s, 'Contractors', %s)
                    """,
                    (doc_id, dept_id, off_id),
                )
                cur.execute(
                    """
                    INSERT INTO app.field_contact_document_versions (
                        id, document_id, department_id, version_number, status,
                        original_filename, mime_type, file_size_bytes,
                        sha256_checksum, uploaded_by
                    )
                    VALUES (%s, %s, %s, 1, 'active', 'k.csv', 'text/csv', 10, repeat('b', 64), %s)
                    """,
                    (ver_id, doc_id, dept_id, off_id),
                )
                cur.execute(
                    """
                    INSERT INTO app.field_contacts (
                        id, document_id, document_version_id, department_id, row_number,
                        full_name, email, email_valid, whatsapp_phone,
                        whatsapp_phone_valid, whatsapp_opt_in_status,
                        is_active, availability_status
                    )
                    VALUES (
                        %s, %s, %s, %s, 1, 'Ramesh Field', 'ramesh.field@example.test', true,
                        '9876543210', true, 'opted_in', true, 'AVAILABLE'
                    )
                    """,
                    (fc_id, doc_id, ver_id, dept_id),
                )
                cur.execute(
                    """
                    INSERT INTO app.contractor_assignments (
                        id, grievance_id, department_id, contractor_contact_id,
                        assigned_by_officer_id, work_instructions, visit_date,
                        visit_window_start, visit_window_end, resolution_deadline,
                        confirmation_deadline, confirmation_token_hash
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, 'Repair main valve', current_date, '09:00', '12:00',
                        now() + interval '2 days', now() + interval '4 hours', 'tok-p2'
                    )
                    """,
                    (ca_id, grv_id, dept_id, fc_id, off_id),
                )
                cur.execute(
                    """
                    INSERT INTO app.work_orders (
                        id, work_order_number, grievance_id, department_id,
                        contractor_contact_id, contractor_assignment_id,
                        created_by_officer_id, title, issue_description, work_instructions
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, %s, 'Main valve', 'Leak fix', 'Replace gasket'
                    )
                    """,
                    (wo_id, f"WO-P2-{wo_id.hex[:6]}", grv_id, dept_id, fc_id, ca_id, off_id),
                )
                cur.execute(
                    """
                    INSERT INTO app.consent_records (
                        actor_user_id, grievance_id, purpose, consent_version, status
                    )
                    VALUES (%s, %s, 'NOTIFICATION_UPDATES', '1.0', 'GRANTED')
                    """,
                    (cit_id, grv_id),
                )
                cur.execute(
                    "SELECT set_config('app.execution_context', 'backend_worker', true)"
                )

            @contextmanager
            def _fake_worker_tx(_settings: Settings) -> Iterator[psycopg.Connection[Any]]:
                yield conn

            monkeypatch.setattr(pg_repo_mod, "open_backend_service_transaction", _fake_worker_tx)
            monkeypatch.setattr(resolver_mod, "open_backend_service_transaction", _fake_worker_tx)

            repo = PostgresCommunicationRepository(settings)
            resolver = PostgresRecipientResolver(settings)

            # 1. Event save/get idempotency in real app.outbox_events
            evt_id = f"p2-evt-{uuid.uuid4().hex[:8]}"
            repo.save_event(
                evt_id,
                {
                    "event_type": "worker.assignment.created",
                    "grievance_id": str(grv_id),
                    "correlation_id": str(uuid.uuid4()),
                    "assignment_id": str(ca_id),
                    "dispatch_status": "DISPATCHED",
                },
            )
            loaded = repo.get_event(evt_id)
            assert loaded is not None
            assert loaded["dispatch_status"] == "DISPATCHED"

            # 2. Delivery logs enforce real CHECKs (uppercase CONTRACTOR, channel, READ->DELIVERED)
            for idx, (ch, ds, prov_mid, call_sid, conv_id) in enumerate(
                [
                    ("email", "READ", "<m1@test>", None, None),
                    ("whatsapp", "SENT", "SM001", None, None),
                    ("voice_call", "DELIVERED", None, "CA001", "conv-001"),
                    ("in_app", "FAILED", None, None, None),
                ]
            ):
                repo.append_delivery_log(
                    StoredDeliveryLog(
                        id=uuid.uuid4(),
                        idempotency_key=f"p2-log-{idx}-{uuid.uuid4().hex[:8]}",
                        event_id=evt_id,
                        assignment_id=str(ca_id),
                        work_order_id=str(wo_id),
                        grievance_id=str(grv_id),
                        recipient_id="ramesh.field@example.test",
                        communication_channel=ch,  # type: ignore[arg-type]
                        delivery_status=ds,  # type: ignore[arg-type]
                        acknowledgement_status=None,
                        provider_message_id=prov_mid,
                        call_sid=call_sid,
                        conversation_id=conv_id,
                        error_code=None,
                        error_summary="ok",
                        correlation_id=evt_id,
                        created_at=datetime.now(UTC),
                    )
                )
            logs = repo.list_delivery_logs(str(ca_id))
            assert len(logs) == 4
            assert {item.communication_channel for item in logs} == {
                "email",
                "whatsapp",
                "voice_call",
                "in_app",
            }

            # 3. Worker state save/get round-trip preserves Phase 1A ext cols & work_order_id
            st = repo.get_worker_state(str(ca_id))
            assert st is not None
            assert st.work_order_id == str(wo_id)
            st.acknowledgement_status = "ESCALATED"
            st.elevenlabs_conversation_id = "conv-roundtrip"
            st.twilio_call_sid = "CA-ROUNDTRIP"
            st.escalation_reason = "VOICE_ACCEPT_MISSING_EXPLICIT_CONFIRMATION"
            st.decision_source = "elevenlabs_voice_call"
            repo.save_worker_state(st)
            reloaded = repo.get_worker_state(str(ca_id))
            assert reloaded is not None
            assert reloaded.acknowledgement_status == "ESCALATED"
            assert reloaded.elevenlabs_conversation_id == "conv-roundtrip"
            assert reloaded.twilio_call_sid == "CA-ROUNDTRIP"
            assert reloaded.escalation_reason == "VOICE_ACCEPT_MISSING_EXPLICIT_CONFIRMATION"
            assert reloaded.decision_source == "elevenlabs_voice_call"

            # 4. Phone lookup matches 10-digit stored phone when given E.164
            matched = repo.find_latest_assignment_for_phone("+919876543210")
            assert matched is not None and matched.assignment_id == str(ca_id)

            # 5. Live PostgresRecipientResolver checks (contractor + citizen + officer)
            res_email = resolver.resolve_contractor(
                contractor_assignment_id=ca_id, channel="email", at_time=ist_day
            )
            assert res_email.allowed is True
            assert res_email.recipient_email == "ramesh.field@example.test"

            res_wa_day = resolver.resolve_contractor(
                contractor_assignment_id=ca_id, channel="whatsapp", at_time=ist_day
            )
            assert res_wa_day.allowed is True and res_wa_day.recipient_phone_e164 == "+919876543210"

            res_call_night = resolver.resolve_contractor(
                contractor_assignment_id=ca_id, channel="voice_call", at_time=ist_night
            )
            assert (
                res_call_night.allowed is False
                and res_call_night.skip_reason == "OUTSIDE_CONTACT_HOURS"
            )

            assert (
                resolver.resolve_citizen(
                    grievance_id=grv_id, channel="voice_call", at_time=ist_day
                ).skip_reason
                == "CITIZEN_VOICE_FORBIDDEN"
            )
            assert (
                resolver.resolve_officer(
                    grievance_id=grv_id, channel="email", at_time=ist_day
                ).skip_reason
                == "SKIPPED_STALE_ASSIGNMENT"
            )
        finally:
            conn.rollback()
