"""Real PostgreSQL transactional & concurrency integration tests for V4 reply lifecycle.

Runs against the configured PostgreSQL database using an isolated synthetic department,
mailbox, grievances, work orders, dispatches, waits, and intake rows prefixed with
`SYNTH-ISO-REPLY-`. All synthetic rows (and the temporary storage PDF object) are
deleted unconditionally in `finally`. Never modifies real grievances such as
`LS-2026-34B4FD2D`.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest

from app.core.auth import AuthenticatedCitizen
from app.core.config import get_settings
from app.features.department_ai.model_client import ModelTurnResponse
from app.features.v4_workspace.lifecycle_service import PostgresV4LifecycleCoordinator
from app.features.v4_workspace.reply_lifecycle import (
    correlate_and_process_mailbox_replies,
)
from app.services.evidence_service import (
    delete_storage_object_server_side,
    upload_storage_object_server_side,
)


class _StubModel:
    def __init__(self, payload: dict, *, on_call=None):
        self._payload = payload
        self._on_call = on_call
        self.calls = 0

    def complete_turn(self, **_kwargs):
        self.calls += 1
        if self._on_call is not None:
            self._on_call()
        return ModelTurnResponse(text=json.dumps(self._payload))


def _live_pg_ready():
    s = get_settings()
    if not s.database_url or not s.supabase_migration_database_url:
        pytest.skip("PostgreSQL database settings unavailable.")
    return s


def _capture_live_case_snapshot(conn, tracking_ref: str = "LS-2026-34B4FD2D") -> dict | None:
    g = conn.execute(
        "SELECT id::text, status, version FROM app.grievances WHERE tracking_ref = %s",
        (tracking_ref,),
    ).fetchone()
    if g is None:
        return None
    gid = g[0]
    t = conn.execute(
        "SELECT status, checkpoint_cursor, epoch, revision FROM app.v4_workflow_threads WHERE grievance_id = %s::uuid",
        (gid,),
    ).fetchone()
    c = conn.execute(
        "SELECT cycle_id, status, citizen_due_at::text FROM app.v4_consultation_cycles WHERE grievance_id = %s::uuid ORDER BY created_at DESC LIMIT 1",
        (gid,),
    ).fetchone()
    sent = conn.execute(
        "SELECT COUNT(*) FROM app.department_email_outbound WHERE grievance_id = %s::uuid AND send_status IN ('SENT','RECONCILED_ALREADY_SENT')",
        (gid,),
    ).fetchone()[0]
    return {
        "status": g[1],
        "version": g[2],
        "thread": list(t) if t else None,
        "cycle": list(c) if c else None,
        "sent_outbound": sent,
    }


def _create_isolated_fixture(conn):
    tag = uuid4().hex[:8]
    dept_id = str(uuid4())
    dept_code = f"T{tag[:6].upper()}"
    cat_id = f"CT{tag[:4].upper()}"
    mb_id = str(uuid4())
    jur_id = conn.execute("SELECT id::text FROM app.jurisdictions LIMIT 1").fetchone()[0]
    user_id = conn.execute("SELECT id::text FROM auth.users LIMIT 1").fetchone()[0]
    conn.execute(
        """
        INSERT INTO app.departments (id, source_department_id, department_name, service_scope, jurisdiction_type)
        VALUES (%s::uuid, %s, %s, 'Isolated test scope', 'urban')
        """,
        (dept_id, dept_code, f"Synth Test Dept {tag}"),
    )
    conn.execute(
        """
        INSERT INTO app.category_master (
            category_id, category_name, subcategory, responsible_department_id,
            source_department_id, default_assignee_label, sla_days, sensitive,
            identity_hiding, default_priority, auto_resolution_allowed, policy_note
        ) VALUES (
            %s, 'Synthetic Water Test', 'Irregular water supply', %s::uuid,
            %s, 'Synth Desk', 5, false,
            false, 'MEDIUM', false, 'Human confirmation required.'
        )
        """,
        (cat_id, dept_id, dept_code),
    )
    conn.execute(
        """
        INSERT INTO app.department_mailbox_connections (id, department_id, email_address, secret_ref, status)
        VALUES (%s::uuid, %s::uuid, %s, %s, 'connected')
        """,
        (mb_id, dept_id, f"desk-{tag}@synth.local", f"synth-secret-{tag}"),
    )
    return {
        "tag": tag,
        "dept_id": dept_id,
        "dept_code": dept_code,
        "cat_id": cat_id,
        "mb_id": mb_id,
        "jur_id": str(jur_id),
        "user_id": str(user_id),
        "gids": [],
        "disp_ids": [],
        "storage_keys": [],
    }


def _create_case_bundle(
    conn,
    fx: dict,
    *,
    label: str,
    g_status: str = "IN_PROGRESS",
    epoch: int = 1,
    cursor: str = "a07:AWAITING_FIELD_RESPONSE",
    wo_status: str = "DISPATCHED",
    wo_task_id: str | None = None,
    disp_epoch: int | None = 1,
    disp_superseded: bool = False,
    disp_resp: str = "WS-002",
    wo_resp: str = "WS-002",
    provider_thread_id: str | None = None,
    rfc822_id: str | None = None,
    recipient: str = "coord@synth.local",
    commitment_due_at: datetime | None = None,
    ack_due_at: datetime | None = None,
    create_wait: bool = True,
    existing_thread_id: str | None = None,
    existing_plan_id: str | None = None,
    existing_gid: str | None = None,
):
    tag = fx["tag"]
    gid = existing_gid or str(uuid4())
    if not existing_gid:
        fx["gids"].append(gid)
        conn.execute(
            """
            INSERT INTO app.grievances (
                id, tracking_ref, citizen_user_id, category_id, department_id,
                jurisdiction_id, priority, is_sensitive, identity_hiding,
                auto_resolution_allowed, status, title, public_summary
            ) VALUES (
                %s::uuid, %s, %s::uuid, %s, %s::uuid,
                %s::uuid, 'MEDIUM', false, false,
                false, %s, %s, 'Isolated synthetic grievance'
            )
            """,
            (gid, f"SYNTH-{tag}-{label}", fx["user_id"], fx["cat_id"], fx["dept_id"], fx["jur_id"], g_status, f"Synth {label}"),
        )

    tid = existing_thread_id
    if tid is None:
        tid = str(uuid4())
        conn.execute(
            """
            INSERT INTO app.v4_workflow_threads (
                id, grievance_id, case_id, epoch, revision, status,
                checkpoint_cursor, pinned_graph_revision, checkpoint_payload
            ) VALUES (
                %s::uuid, %s::uuid, %s, %s, 1, 'WAITING',
                %s, 'v4-a07-dispatch-prep-v1', '{}'::jsonb
            )
            """,
            (tid, gid, gid, epoch, cursor),
        )

    plan_id = existing_plan_id
    if plan_id is None:
        plan_id = str(uuid4())
        conn.execute(
            """
            INSERT INTO app.v4_task_plans (id, plan_key, case_id, lead_owner_id)
            VALUES (%s::uuid, %s, %s, %s)
            """,
            (plan_id, f"plan-{tag}-{label}-{uuid4().hex[:4]}", gid, fx["user_id"]),
        )

    t_id = wo_task_id or f"wo-{tag}-{label}"
    due = commitment_due_at or (datetime.now(UTC) + timedelta(days=2))
    ack_due = ack_due_at or (datetime.now(UTC) + timedelta(hours=12))
    wo_pk = str(uuid4())
    conn.execute(
        """
        INSERT INTO app.v4_work_order_tasks (
            id, plan_id, task_id, case_id, attempt_reference, work_code, title,
            owning_officer_id, responsible_party_id, rubric_id, due_at,
            task_revision, status
        ) VALUES (
            %s::uuid, %s::uuid, %s, %s, 'att-1', 'WC-WTR', %s,
            %s, %s, 'water-rubric-v1.0.0', %s,
            1, %s
        )
        """,
        (wo_pk, plan_id, t_id, gid, f"Task {label}", fx["user_id"], wo_resp, due, wo_status),
    )

    fwt_id = str(uuid4())
    conn.execute(
        """
        INSERT INTO app.field_work_tasks (id, grievance_id, department_id, action_required, workflow_state, provider_thread_id, due_at)
        VALUES (%s::uuid, %s::uuid, %s::uuid, 'Inspect water pressure', 'WAITING_FIELD_RESPONSE', %s, %s)
        """,
        (fwt_id, gid, fx["dept_id"], provider_thread_id, due),
    )

    disp_id = str(uuid4())
    fx["disp_ids"].append(disp_id)
    thr = provider_thread_id or f"thr-{tag}-{label}-{uuid4().hex[:4]}"
    rfc = rfc822_id or f"<{tag}-{label}-{uuid4().hex[:6]}@synth.local>"
    conn.execute(
        """
        INSERT INTO app.v4_dispatch_records (
            id, work_order_id, task_id, case_id, department_id,
            dispatch_dedup_key, responsible_party_id, recipient_email,
            contact_version, message_version, message_digest,
            send_mode, send_status, rfc822_message_id, provider_thread_id,
            ack_due_at, commitment_due_at, pinned_epoch, pinned_task_revision,
            is_superseded
        ) VALUES (
            %s::uuid, %s, %s, %s, %s,
            %s, %s, %s,
            'cv-1', 'v1', 'digest-1',
            'GMAIL_OAUTH', 'SENT', %s, %s,
            %s, %s, %s, 1,
            %s
        )
        """,
        (
            disp_id, t_id, t_id, gid, fx["dept_id"],
            f"dedup-{tag}-{label}-{uuid4().hex[:6]}", disp_resp, recipient,
            rfc, thr, ack_due, due, disp_epoch, disp_superseded,
        ),
    )

    comm_id = str(uuid4())
    conn.execute(
        """
        INSERT INTO app.field_work_communications (
            id, field_work_task_id, grievance_id, department_id, direction,
            delivery_status, recipient_email, subject, body_text,
            rfc822_message_id, provider_thread_id, dispatch_id,
            idempotency_key, sent_at
        ) VALUES (
            %s::uuid, %s::uuid, %s::uuid, %s::uuid, 'outbound',
            'SENT', %s, %s, 'Please inspect water pressure and share ETA.',
            %s, %s, %s::uuid,
            %s, now()
        )
        """,
        (
            comm_id, fwt_id, gid, fx["dept_id"], recipient,
            f"[SYNTH-{tag}-{label}] Inspect valve", rfc, thr, disp_id,
            f"out-{tag}-{label}-{uuid4().hex[:6]}",
        ),
    )

    wait_id = None
    if create_wait:
        wait_id = str(uuid4())
        conn.execute(
            """
            INSERT INTO app.v4_workflow_waits (
                id, thread_id, case_id, cycle_id, task_id, dispatch_id,
                wait_kind, resume_event_kind, pinned_epoch,
                pinned_graph_revision, wake_at, status
            ) VALUES (
                %s::uuid, %s::uuid, %s, %s, %s, %s::uuid,
                'EVENT_OR_TIMER', 'contractor.reply_correlated', %s,
                'v4-a07-dispatch-prep-v1', %s, 'WAITING'
            )
            """,
            (
                wait_id, tid, gid, f"ack:{disp_id}", t_id, disp_id,
                disp_epoch if disp_epoch is not None else epoch, ack_due,
            ),
        )

    return {
        "gid": gid, "tid": tid, "plan_id": plan_id, "wo_pk": wo_pk,
        "wo_task_id": t_id, "fwt_id": fwt_id, "disp_id": disp_id,
        "comm_id": comm_id, "thr": thr, "rfc": rfc, "wait_id": wait_id,
        "due": due,
    }


def _stage_intake(
    conn,
    fx: dict,
    *,
    msg_id: str,
    thr: str,
    in_reply_to: str | None,
    body: str,
    sender: str = "coord@synth.local",
    recv_at: datetime | None = None,
    evaluated: bool = False,
):
    iid = str(uuid4())
    conn.execute(
        """
        INSERT INTO app.department_email_intake_items (
            id, mailbox_connection_id, department_id, provider_message_id,
            provider_thread_id, rfc822_message_id, in_reply_to, sender_email,
            subject, raw_body_sanitized, received_at, reply_evaluated_at
        ) VALUES (
            %s::uuid, %s::uuid, %s::uuid, %s,
            %s, %s, %s, %s,
            'Re: synthetic', %s, %s, %s
        )
        """,
        (
            iid, fx["mb_id"], fx["dept_id"], msg_id, thr,
            f"<{msg_id}@gmail.com>", in_reply_to, sender,
            body, recv_at or datetime.now(UTC),
            datetime.now(UTC) if evaluated else None,
        ),
    )
    return iid


def _cleanup_fixture(conn, s, fx: dict):
    for key in fx.get("storage_keys", []):
        try:
            delete_storage_object_server_side(
                settings=s, bucket=s.evidence_storage_bucket, object_key=key
            )
        except Exception:
            pass
    gids = fx.get("gids", [])
    dept_id = fx["dept_id"]
    mb_id = fx["mb_id"]
    if gids:
        conn.execute("DELETE FROM app.v4_event_inbox WHERE case_id = ANY(%s::text[])", (gids,))
        conn.execute("DELETE FROM app.v4_workflow_waits WHERE case_id = ANY(%s::text[])", (gids,))
        conn.execute("DELETE FROM app.v4_reply_classifications WHERE dispatch_id = ANY(%s::uuid[])", (fx["disp_ids"] or [str(uuid4())],))
        conn.execute("DELETE FROM app.v4_work_order_tasks WHERE case_id = ANY(%s::text[])", (gids,))
        conn.execute("DELETE FROM app.v4_task_plans WHERE case_id = ANY(%s::text[])", (gids,))
        conn.execute("DELETE FROM app.v4_workflow_threads WHERE case_id = ANY(%s::text[]) OR grievance_id = ANY(%s::uuid[])", (gids, gids))
    conn.execute("DELETE FROM app.v4_reply_classifications WHERE webhook_idempotency_key LIKE %s", (f"gmail-in:%{fx['tag']}%",))
    conn.execute("DELETE FROM app.v4_dispatch_records WHERE department_id = %s", (dept_id,))
    conn.execute("DELETE FROM app.field_work_communications WHERE department_id = %s::uuid", (dept_id,))
    conn.execute("DELETE FROM app.field_work_tasks WHERE department_id = %s::uuid", (dept_id,))
    conn.execute("DELETE FROM app.department_email_intake_items WHERE mailbox_connection_id = %s::uuid", (mb_id,))
    conn.execute("DELETE FROM app.department_mailbox_connections WHERE id = %s::uuid", (mb_id,))
    if gids:
        conn.execute("DELETE FROM app.grievances WHERE id = ANY(%s::uuid[])", (gids,))
    if fx.get("cat_id"):
        conn.execute("DELETE FROM app.category_master WHERE category_id = %s", (fx["cat_id"],))
    conn.execute("DELETE FROM app.departments WHERE id = %s::uuid", (dept_id,))


def test_real_pg_reply_lifecycle_fencing_concurrency_starvation_and_preview() -> None:
    s = _live_pg_ready()
    with psycopg.connect(s.supabase_migration_database_url, autocommit=True) as admin_conn:
        before_live = _capture_live_case_snapshot(admin_conn)
        fx = _create_isolated_fixture(admin_conn)
        try:
            # --- 1. Old-epoch reply after reopen (thread epoch=2, dispatch pinned_epoch=1) ---
            c_old = _create_case_bundle(
                admin_conn, fx, label="old-epoch", epoch=2, disp_epoch=1, cursor="a07:AWAITING_FIELD_RESPONSE"
            )
            _stage_intake(
                admin_conn, fx, msg_id=f"msg-old-{fx['tag']}",
                thr=c_old["thr"], in_reply_to=c_old["rfc"],
                body="Valve inspected, all clear.",
            )
            ack_model = _StubModel({
                "category": "acknowledgment",
                "semantic_intent": "meaningful_acknowledgment",
                "meaningful_for_case": True,
                "answers_requested_question": True,
                "claims_completion": False,
                "summary": "Acknowledged inspection.",
                "confidence": 0.95,
            })
            r_old = correlate_and_process_mailbox_replies(
                mailbox_id=fx["mb_id"], department_id=fx["dept_id"],
                department_code=fx["dept_code"], mailbox_email=f"desk-{fx['tag']}@synth.local",
                settings=s, grievance_id=c_old["gid"], fetch_from_gmail=False,
                model_transport=ack_model,
            )
            assert r_old.correlated == 1
            assert r_old.stale_skipped == 1
            assert r_old.woken_threads == 0
            assert admin_conn.execute("SELECT status FROM app.v4_work_order_tasks WHERE id = %s::uuid", (c_old["wo_pk"],)).fetchone()[0] == "DISPATCHED"
            assert admin_conn.execute("SELECT status FROM app.v4_workflow_waits WHERE id = %s::uuid", (c_old["wait_id"],)).fetchone()[0] == "WAITING"
            disp_reason = admin_conn.execute(
                "SELECT disposition_reason, correlation_epoch FROM app.v4_reply_classifications WHERE webhook_idempotency_key = %s",
                (f"gmail-in:msg-old-{fx['tag']}",),
            ).fetchone()
            assert disp_reason == ("stale_epoch", 1)

            # --- 2. Superseded dispatch, cancelled task, reassigned party ---
            c_sup = _create_case_bundle(admin_conn, fx, label="sup", disp_superseded=True)
            _stage_intake(admin_conn, fx, msg_id=f"msg-sup-{fx['tag']}", thr=c_sup["thr"], in_reply_to=c_sup["rfc"], body="Received.")
            c_can = _create_case_bundle(admin_conn, fx, label="can", wo_status="CANCELLED")
            _stage_intake(admin_conn, fx, msg_id=f"msg-can-{fx['tag']}", thr=c_can["thr"], in_reply_to=c_can["rfc"], body="Received.")
            c_rea = _create_case_bundle(admin_conn, fx, label="rea", disp_resp="WS-001", wo_resp="WS-002")
            _stage_intake(admin_conn, fx, msg_id=f"msg-rea-{fx['tag']}", thr=c_rea["thr"], in_reply_to=c_rea["rfc"], body="Received.")

            r_guards = correlate_and_process_mailbox_replies(
                mailbox_id=fx["mb_id"], department_id=fx["dept_id"],
                department_code=fx["dept_code"], mailbox_email=f"desk-{fx['tag']}@synth.local",
                settings=s, fetch_from_gmail=False, model_transport=ack_model,
            )
            assert r_guards.stale_skipped == 3
            assert r_guards.woken_threads == 0
            reasons = {
                str(r[0]): str(r[1])
                for r in admin_conn.execute(
                    "SELECT webhook_idempotency_key, disposition_reason FROM app.v4_reply_classifications WHERE webhook_idempotency_key = ANY(%s::text[])",
                    ([f"gmail-in:msg-sup-{fx['tag']}", f"gmail-in:msg-can-{fx['tag']}", f"gmail-in:msg-rea-{fx['tag']}"],),
                ).fetchall()
            }
            assert reasons == {
                f"gmail-in:msg-sup-{fx['tag']}": "superseded_dispatch",
                f"gmail-in:msg-can-{fx['tag']}": "task_cancelled",
                f"gmail-in:msg-rea-{fx['tag']}": "reassigned_party",
            }

            # --- 3. Two work orders sharing ONE provider thread ---
            shared_thr = f"thr-shared-{fx['tag']}"
            c_a = _create_case_bundle(admin_conn, fx, label="sharedA", provider_thread_id=shared_thr)
            c_b = _create_case_bundle(
                admin_conn, fx, label="sharedB", provider_thread_id=shared_thr,
                existing_gid=c_a["gid"], existing_thread_id=c_a["tid"], existing_plan_id=c_a["plan_id"],
            )
            # Exact In-Reply-To matching A wakes ONLY A!
            _stage_intake(admin_conn, fx, msg_id=f"msg-shA-{fx['tag']}", thr=shared_thr, in_reply_to=c_a["rfc"], body="Received task A.")
            # Ambiguous message sharing thread without matching In-Reply-To must be quarantined!
            _stage_intake(admin_conn, fx, msg_id=f"msg-amb-{fx['tag']}", thr=shared_thr, in_reply_to="<unknown@gmail.com>", body="Received.")

            r_sh = correlate_and_process_mailbox_replies(
                mailbox_id=fx["mb_id"], department_id=fx["dept_id"],
                department_code=fx["dept_code"], mailbox_email=f"desk-{fx['tag']}@synth.local",
                settings=s, grievance_id=c_a["gid"], fetch_from_gmail=False,
                model_transport=ack_model,
            )
            assert r_sh.correlated == 1
            assert r_sh.quarantined == 1
            assert admin_conn.execute("SELECT status FROM app.v4_workflow_waits WHERE id = %s::uuid", (c_a["wait_id"],)).fetchone()[0] == "WOKEN_BY_EVENT"
            assert admin_conn.execute("SELECT status FROM app.v4_workflow_waits WHERE id = %s::uuid", (c_b["wait_id"],)).fetchone()[0] == "WAITING"
            amb_row = admin_conn.execute(
                "SELECT correlation_status, disposition_reason FROM app.v4_reply_classifications WHERE webhook_idempotency_key = %s",
                (f"gmail-in:msg-amb-{fx['tag']}",),
            ).fetchone()
            assert amb_row == ("QUARANTINED", "ambiguous_thread_dispatch")
            # Durable commit follow-up wait created for A at exact original deadline!
            fw_a = admin_conn.execute(
                "SELECT cycle_id, task_id, dispatch_id::text, wake_at, status FROM app.v4_workflow_waits WHERE thread_id = %s::uuid AND task_id = %s AND status = 'WAITING'",
                (c_a["tid"], c_a["wo_task_id"]),
            ).fetchone()
            assert fw_a is not None
            assert fw_a[0] == f"commit:{c_a['disp_id']}"
            assert fw_a[3] == c_a["due"]

            # Reassessment recovers a missing follow-up wait without duplicating event inbox!
            admin_conn.execute("DELETE FROM app.v4_workflow_waits WHERE cycle_id = %s", (f"commit:{c_a['disp_id']}",))
            admin_conn.execute("UPDATE app.department_email_intake_items SET reply_evaluated_at = NULL WHERE provider_message_id = %s", (f"msg-shA-{fx['tag']}",))
            admin_conn.execute("UPDATE app.field_work_communications SET interpretation_summary = '{}' WHERE provider_message_id = %s", (f"msg-shA-{fx['tag']}",))
            r_rec = correlate_and_process_mailbox_replies(
                mailbox_id=fx["mb_id"], department_id=fx["dept_id"],
                department_code=fx["dept_code"], mailbox_email=f"desk-{fx['tag']}@synth.local",
                settings=s, grievance_id=c_a["gid"], fetch_from_gmail=False,
                model_transport=ack_model,
            )
            assert r_rec.reassessed == 1
            assert admin_conn.execute(
                "SELECT COUNT(*) FROM app.v4_event_inbox WHERE event_id = %s", (f"reply:msg-shA-{fx['tag']}",)
            ).fetchone()[0] == 1
            assert admin_conn.execute(
                "SELECT COUNT(*) FROM app.v4_workflow_waits WHERE cycle_id = %s AND status = 'WAITING'",
                (f"commit:{c_a['disp_id']}",),
            ).fetchone()[0] == 1

            # --- 4. TRUE two-connection stale model assessment (concurrent officer/citizen decision mid-flight) ---
            c_race = _create_case_bundle(admin_conn, fx, label="race")
            _stage_intake(admin_conn, fx, msg_id=f"msg-race-{fx['tag']}", thr=c_race["thr"], in_reply_to=c_race["rfc"], body="Done, restored.")

            def _concurrent_citizen_gate():
                with psycopg.connect(s.supabase_migration_database_url, autocommit=True) as c2:
                    c2.execute(
                        "UPDATE app.v4_workflow_threads SET checkpoint_cursor = 'b05:AWAITING_CITIZEN_VERIFICATION', revision = revision + 1 WHERE id = %s::uuid",
                        (c_race["tid"],),
                    )

            comp_model = _StubModel(
                {
                    "category": "claimed_completion",
                    "semantic_intent": "claimed_completion",
                    "meaningful_for_case": True,
                    "claims_completion": True,
                    "summary": "Claimed fixed.",
                },
                on_call=_concurrent_citizen_gate,
            )
            r_race = correlate_and_process_mailbox_replies(
                mailbox_id=fx["mb_id"], department_id=fx["dept_id"],
                department_code=fx["dept_code"], mailbox_email=f"desk-{fx['tag']}@synth.local",
                settings=s, grievance_id=c_race["gid"], fetch_from_gmail=False,
                model_transport=comp_model,
            )
            assert r_race.stale_skipped == 1
            assert r_race.woken_threads == 0
            assert admin_conn.execute("SELECT checkpoint_cursor FROM app.v4_workflow_threads WHERE id = %s::uuid", (c_race["tid"],)).fetchone()[0] == "b05:AWAITING_CITIZEN_VERIFICATION"

            # --- 5. TRUE two-connection concurrent duplicate delivery ---
            c_dup = _create_case_bundle(admin_conn, fx, label="dup")
            _stage_intake(admin_conn, fx, msg_id=f"msg-dup-{fx['tag']}", thr=c_dup["thr"], in_reply_to=c_dup["rfc"], body="Will inspect tomorrow.")
            barrier = threading.Barrier(2)

            def _run_dup(_i: int):
                def _wait():
                    barrier.wait(timeout=5)
                m = _StubModel({
                    "category": "acknowledgment",
                    "semantic_intent": "meaningful_acknowledgment",
                    "meaningful_for_case": True,
                    "claims_completion": False,
                    "summary": "Acknowledged.",
                }, on_call=_wait)
                return correlate_and_process_mailbox_replies(
                    mailbox_id=fx["mb_id"], department_id=fx["dept_id"],
                    department_code=fx["dept_code"], mailbox_email=f"desk-{fx['tag']}@synth.local",
                    settings=s, grievance_id=c_dup["gid"], fetch_from_gmail=False,
                    model_transport=m,
                )

            with ThreadPoolExecutor(max_workers=2) as pool:
                res_dups = list(pool.map(_run_dup, [0, 1]))
            assert sum(r.correlated for r in res_dups) == 1
            assert admin_conn.execute(
                "SELECT COUNT(*) FROM app.field_work_communications WHERE idempotency_key = %s",
                (f"gmail-in:msg-dup-{fx['tag']}",),
            ).fetchone()[0] == 1
            assert admin_conn.execute(
                "SELECT COUNT(*) FROM app.v4_event_inbox WHERE event_id = %s",
                (f"reply:msg-dup-{fx['tag']}",),
            ).fetchone()[0] == 1

            # --- 6. Mailbox starvation: 26 threads (max_threads=10) + 115 intake items ---
            starv_fx = _create_isolated_fixture(admin_conn)
            try:
                created_threads = []
                last_bundle = None
                for idx in range(26):
                    b = _create_case_bundle(
                        admin_conn, starv_fx, label=f"t{idx:02d}",
                        provider_thread_id=f"thr-st-{starv_fx['tag']}-{idx:02d}",
                    )
                    created_threads.append(b["thr"])
                    last_bundle = b

                polled_seen: list[str] = []

                class _FakeGmail:
                    def __init__(self, *_a, **_kw):
                        pass

                    def get_thread_messages(self, *, access_token, thread_id):
                        polled_seen.append(thread_id)
                        return []

                with (
                    patch("app.features.v4_workspace.reply_lifecycle.HttpxGmailTransport", _FakeGmail),
                    patch("app.features.v4_workspace.reply_lifecycle._refresh_access_token", return_value="tok"),
                ):
                    for _cycle in range(3):
                        correlate_and_process_mailbox_replies(
                            mailbox_id=starv_fx["mb_id"], department_id=starv_fx["dept_id"],
                            department_code=starv_fx["dept_code"], mailbox_email=f"desk-{starv_fx['tag']}@synth.local",
                            settings=s, fetch_from_gmail=True, max_threads=10,
                            model_transport=ack_model,
                        )
                assert set(created_threads).issubset(set(polled_seen))
                assert len(set(polled_seen)) == 26

                # 110 already-evaluated old items + 5 brand-new replies at the tail (on thread #26)
                base_t = datetime.now(UTC) - timedelta(days=5)
                for j in range(110):
                    _stage_intake(
                        admin_conn, starv_fx,
                        msg_id=f"old-ig-{starv_fx['tag']}-{j:03d}",
                        thr=created_threads[0], in_reply_to=None,
                        body="Old ignored auto-reply.",
                        recv_at=base_t + timedelta(minutes=j),
                        evaluated=True,
                    )
                for k in range(5):
                    _stage_intake(
                        admin_conn, starv_fx,
                        msg_id=f"tail-new-{starv_fx['tag']}-{k}",
                        thr=last_bundle["thr"], in_reply_to=last_bundle["rfc"],
                        body="Acknowledged, inspecting tomorrow.",
                        recv_at=base_t + timedelta(minutes=200 + k),
                        evaluated=False,
                    )
                r_tail = correlate_and_process_mailbox_replies(
                    mailbox_id=starv_fx["mb_id"], department_id=starv_fx["dept_id"],
                    department_code=starv_fx["dept_code"], mailbox_email=f"desk-{starv_fx['tag']}@synth.local",
                    settings=s, fetch_from_gmail=False, max_intake_batch=20,
                    model_transport=ack_model,
                )
                assert r_tail.correlated == 5
            finally:
                _cleanup_fixture(admin_conn, s, starv_fx)

            # --- 7. Authorized stored Gmail attachment preview/download + cross-case denial ---
            pdf_bytes = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF\n"
            pdf_sha = hashlib.sha256(pdf_bytes).hexdigest()
            obj_key = f"synth-iso-reply/{fx['tag']}/pressure_log.pdf"
            upload_storage_object_server_side(
                settings=s, bucket=s.evidence_storage_bucket,
                object_key=obj_key, data=pdf_bytes, content_type="application/pdf",
            )
            fx["storage_keys"].append(obj_key)
            c_att_a = _create_case_bundle(admin_conn, fx, label="attA")
            c_att_b = _create_case_bundle(admin_conn, fx, label="attB")
            in_msg_id = f"msg-att-{fx['tag']}"
            iid_att = _stage_intake(
                admin_conn, fx, msg_id=in_msg_id, thr=c_att_a["thr"], in_reply_to=c_att_a["rfc"], body="Attached log."
            )
            att_pk = str(uuid4())
            admin_conn.execute(
                """
                INSERT INTO app.field_work_communications (
                    field_work_task_id, grievance_id, department_id, direction, delivery_status,
                    sender_email, subject, body_text, provider_thread_id, provider_message_id,
                    idempotency_key
                ) VALUES (
                    %s::uuid, %s::uuid, %s::uuid, 'inbound', 'RECEIVED',
                    'coord@synth.local', 'Re: att', 'Attached log.', %s, %s, %s
                )
                """,
                (c_att_a["fwt_id"], c_att_a["gid"], fx["dept_id"], c_att_a["thr"], in_msg_id, f"gmail-in:{in_msg_id}"),
            )
            admin_conn.execute(
                """
                INSERT INTO app.department_email_intake_attachments (
                    id, intake_item_id, provider_attachment_id, filename,
                    declared_mime_type, verified_mime_type, size_bytes, sha256,
                    storage_object_key, storage_bucket, validation_status
                ) VALUES (
                    %s::uuid, %s::uuid, 'pa-1', 'pressure_log.pdf',
                    'application/pdf', 'application/pdf', %s, %s,
                    %s, %s, 'VALIDATED'
                )
                """,
                (att_pk, iid_att, len(pdf_bytes), pdf_sha, obj_key, s.evidence_storage_bucket),
            )
            coord = PostgresV4LifecycleCoordinator(s)
            actor = AuthenticatedCitizen(user_id=UUID(fx["user_id"]), email="officer@synth.local")
            with patch.object(coord, "_authorize_staff_case", return_value={"id": c_att_a["gid"]}):
                signed = coord.sign_inbound_attachment_preview(actor, c_att_a["gid"], att_pk)
            assert "storage_object_key" not in signed
            dl = httpx.get(signed["signed_url"], timeout=15.0)
            assert dl.status_code == 200
            assert hashlib.sha256(dl.content).hexdigest() == pdf_sha
            # Cross-case denial -> 404
            from fastapi import HTTPException

            with patch.object(coord, "_authorize_staff_case", return_value={"id": c_att_b["gid"]}):
                with pytest.raises(HTTPException) as exc:
                    coord.sign_inbound_attachment_preview(actor, c_att_b["gid"], att_pk)
            assert exc.value.status_code == 404

            # Small sleep guard not needed; verify real live case untouched!
            _ = time.time()
        finally:
            _cleanup_fixture(admin_conn, s, fx)
            after_live = _capture_live_case_snapshot(admin_conn)
            assert after_live == before_live
