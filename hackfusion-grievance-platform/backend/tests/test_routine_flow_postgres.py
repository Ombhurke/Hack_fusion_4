"""Optional PostgreSQL integration test for V4 routing, dispatch and feedback.

Run against a dedicated migrated HackFusion test database with the V4
catalog. Only reference data is read. Writes target temporary tables in a
transaction forced to roll back. No message leaves the process.
"""

import os
import re
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psycopg
import pytest
from fastapi import HTTPException

from app.core.config import Settings
from app.features.status_transitions import service as transitions
from app.features.status_transitions.schemas import TransitionRequest
from app.features.v4_consultation.postgres_repository import PostgresConsultationRepository
from app.features.v4_consultation.service import ConsultationCycleService
from app.features.v4_investigation.autonomous_execution import (
    execute_policy_authorized_autonomous_flow,
)
from app.features.v4_runtime.store import PostgresV4RuntimeStore
from app.features.v4_workspace.automatic_feedback import request_completion_feedback
from app.features.v4_workspace.consultation_lifecycle import reconcile_citizen_reply_effect
from app.features.v4_workspace.lifecycle_service import evaluate_final_resolution_gate
from app.services import grievance_intake_service as intake


def test_routine_water_grievance():
    dsn = os.getenv("LOKSUNO_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Requires a dedicated V4 test database")
    db = psycopg.connect(dsn, prepare_threshold=None, connect_timeout=10)
    tables = "workflow_jobs grievance_locations work_orders contractor_assignments field_visit_schedules grievance_private_details grievances v4_workflow_threads staff_assignments v4_work_order_tasks field_work_tasks department_email_outbound field_work_communications v4_dispatch_records v4_work_order_events v4_workflow_waits v4_consultation_cycles v4_consultation_replies v4_proof_packages notifications v4_event_inbox grievance_status_history whatsapp_dispatches whatsapp_budget_ledger whatsapp_dispatch_attempts whatsapp_service_windows".split()

    class Temp:
        def cursor(self):
            return nullcontext(self)

        def fetchone(self):
            return self.last.fetchone()

        def execute(self, q, p=None):
            q = q.replace("app.", "pg_temp.")
            for name in [
                "category_master",
                "policy_snapshots",
                "policy_local_rules",
                "jurisdictions",
                "departments",
                "v4_acquire_ordered_locks",
            ]:
                q = q.replace("pg_temp." + name, "app." + name)
            if re.search(r"(?:INTO|UPDATE|DELETE FROM) app\.", q, re.I):
                raise ValueError("unsafe target")
            self.last = db.execute(q, p)
            return self.last

    c = Temp()

    def new_id():
        return str(uuid.uuid4())

    cit, off, fc, mb, tid = [new_id() for _ in range(5)]
    s = Settings(
        _env_file=None,
        whatsapp_enabled=False,
        email_delivery_mode="sandbox",
        email_sandbox_allowlist="test@example.org",
        hackfusion_strict_profile=False,
    )

    class Email:
        def execute_policy_authorized_email_send(self, oid, policy_version):
            assert policy_version == "V4"
            c.execute(
                "update app.department_email_outbound set send_status='SENT',provider_message_id='msg1',provider_thread_id='thread1' where id=%s",
                (oid,),
            )
            return SimpleNamespace(
                send_status="SENT",
                provider_message_id="msg1",
                provider_thread_id="thread1",
                error_code=None,
                error_detail=None,
            )

    try:
        with db.transaction(force_rollback=True):
            db.execute("set local statement_timeout='10s'")
            db.execute(
                ";".join(
                    "CREATE TEMP TABLE "
                    + n
                    + " (LIKE app."
                    + n
                    + " INCLUDING DEFAULTS INCLUDING CONSTRAINTS INCLUDING INDEXES)"
                    for n in tables
                )
            )
            db.execute("""
   CREATE TEMP TABLE queued_steps (job_key text PRIMARY KEY);
   CREATE FUNCTION pg_temp.enqueue_grievance_classification_job(text,text)
   RETURNS void LANGUAGE sql AS $$ INSERT INTO pg_temp.queued_steps VALUES ($2) $$;
   CREATE FUNCTION pg_temp.enqueue_v4_workflow_step(uuid,text)
   RETURNS TABLE(thread_id uuid, workflow_job_id uuid, workflow_epoch int,
                 department_code text, pinned_graph_revision text, published_revision_id uuid, was_enqueued bool)
   LANGUAGE sql AS $$
       INSERT INTO pg_temp.queued_steps VALUES ($2);
       SELECT gen_random_uuid(), gen_random_uuid(), 1, 'D002'::text, 'test'::text, gen_random_uuid(), true
   $$;
   CREATE TEMP TABLE ai_action_approvals (status text,decision_note text,updated_at timestamptz,grievance_id uuid,action_type text);
   CREATE TEMP TABLE field_contacts AS SELECT * FROM app.field_contacts WITH NO DATA;
   CREATE TEMP TABLE department_mailbox_connections(id uuid,department_id uuid,status text,email_address text, updated_at timestamptz);
   CREATE FUNCTION pg_temp.append_system_audit_event(uuid,text,text,text,text,text,text,jsonb) RETURNS TABLE(event_id uuid,was_inserted bool) LANGUAGE sql AS $$ SELECT gen_random_uuid(),true $$""")
            migration = (
                Path(__file__).resolve().parents[2]
                / "supabase/migrations/20261231000100_effective_taluka_intake.sql"
            ).read_text(encoding="utf8")
            migration = migration.replace("app.grievances", "pg_temp.grievances").replace(
                "app.set_grievance_local_policy", "pg_temp.set_grievance_local_policy"
            )
            db.execute(
                "CREATE POLICY grievances_citizen_insert ON pg_temp.grievances FOR INSERT WITH CHECK(false)"
            )
            db.execute(migration)
            for taluka, expected, review in [
                ("Nanded", "D002", False),
                ("Kinwat", "D022", True),
                ("Mukhed", "D022", False),
            ]:
                with db.transaction(force_rollback=True):
                    row = c.execute(
                        """insert into app.grievances(tracking_ref,citizen_user_id,category_id,department_id,jurisdiction_id,status,priority,is_sensitive,identity_hiding,auto_resolution_allowed,title,public_summary)
      select 'LS-2026-ABCDEF01',gen_random_uuid(),'C004',gen_random_uuid(),jurisdiction_id,'SUBMITTED','MEDIUM',false,false,true,'Irregular water supply','Water pressure drops every evening' from app.policy_local_rules where taluka_name=%s limit 1
      returning (select source_department_id from app.departments where id=grievances.department_id),requires_human_review""",
                        (taluka,),
                    ).fetchone()

                    assert row == (expected, review)
            dept, jur = c.execute(
                "select cm.responsible_department_id,j.id from app.category_master cm cross join app.jurisdictions j where cm.category_id='C004' and j.name='Nanded' and cm.policy_version='V4' order by j.jurisdiction_level desc limit 1"
            ).fetchone()

            policy = intake.CategoryPolicySnapshot(
                "C004",
                "Water Supply",
                "Irregular water supply",
                dept,
                "Water Supply Department",
                False,
                2,
                False,
                False,
                "MEDIUM",
                True,
                evidence_mode="officer_note",
                policy_version="V4",
            )
            with (
                patch.object(
                    intake,
                    "compute_intake_sla",
                    return_value=SimpleNamespace(
                        sla_due_at=datetime.now(UTC) + timedelta(days=2),
                        critical_ack_due_at=None,
                        calendar_version="v1-standard",
                    ),
                ),
                patch.object(intake, "record_audit_event"),
                patch.object(intake, "try_emit_domain_event_in_tx"),
            ):
                rec = intake.create_grievance_record_in_tx(
                    c,
                    citizen_user_id=uuid.UUID(cit),
                    actor_user_id=uuid.UUID(cit),
                    actor_kind="citizen",
                    category=policy,
                    jurisdiction_id=jur,
                    taluka_name="Nanded",
                    title="Irregular water supply",
                    description="We have had low pressure every evening for three days.",
                    locality="Test area",
                    latitude=19.15,
                    longitude=77.32,
                    location_source="MANUAL_MAP_PIN_CONFIRMED",
                    location_consent_granted=False,
                    policy_answers={"impact": "intermittent", "landmark": "near school"},
                )
            gid = str(rec.grievance_id)
            assert set(c.execute("SELECT job_key FROM pg_temp.queued_steps").fetchall()) == {
                (f"classify:{gid}:v1",),
                (f"v4:intake:{gid}:e1",),
            }
            assert c.execute(
                "select status,policy_version,version from app.grievances"
            ).fetchone() == ("SUBMITTED", "V4", 1)
            c.execute(
                "insert into app.staff_assignments(user_id,department_id,jurisdiction_id,role,is_active,availability_status) values (%s,%s,%s,'officer',true,'AVAILABLE')",
                (off, dept, jur),
            )
            c.execute(
                "insert into app.v4_workflow_threads(id,case_id,grievance_id,pinned_graph_revision,checkpoint_cursor) values(%s,%s,%s,'v4-a04-a05-plan-v1','a03:INVESTIGATED_READY')",
                (tid, gid, gid),
            )
            c.execute(
                "insert into app.v4_work_order_tasks(plan_id,task_id,case_id,attempt_reference,work_code,title,owning_officer_id,rubric_id,due_at,status) values(gen_random_uuid(),'task1',%s,'attempt1','C004','Inspect','UNASSIGNED','rubric',now()+interval '2 days','PLANNED')",
                (gid,),
            )
            c.execute(
                "insert into app.department_mailbox_connections values(%s,%s,'connected','mail@example.org',now())",
                (mb, dept),
            )
            c.execute(
                """INSERT INTO app.field_contacts
                   (id,full_name,email,email_valid,whatsapp_phone_valid,whatsapp_opt_in_status,
                    allowed_channels,preferred_channel,is_active,department_id,jurisdiction_id,
                    verification_status,availability_status,service_categories,created_at)
                   VALUES (%s,'Test','test@example.org',true,false,'unknown',to_jsonb(array['email']),
                           'email',true,%s,%s,'VERIFIED','AVAILABLE',array['C004'],now())""",
                (fc, dept, jur),
            )
            # An officer taking an unassigned case should need one decision.
            # Run the actual approval path and its durable dispatch handler.
            with db.transaction(force_rollback=True):
                from app.features.v4_investigation.service import (
                    register_default_v4_a07_dispatch_prep_handler,
                )
                from app.features.v4_runtime import get_v4_worker_handler
                from app.features.v4_workspace.live_integration import PostgresWorkspaceDataProvider
                from app.features.v4_workspace.router import WorkOrderDecisionRequest

                c.execute("""UPDATE app.v4_workflow_threads SET department_code='D002',
                        status='WAITING', checkpoint_cursor='a06:AWAITING_OFFICER_APPROVAL'""")
                provider = PostgresWorkspaceDataProvider(c, settings=s)
                request = WorkOrderDecisionRequest(
                    taskId="task1",
                    expectedTaskRevision=1,
                    expectedEpoch=1,
                    decision="APPROVE",
                    rationale="Approve field inspection and coordination.",
                )
                c.execute(
                    """INSERT INTO app.ai_action_approvals (status, grievance_id, action_type)
                        VALUES ('PENDING', %s::uuid, 'PROPOSE_ASSIGNMENT')""",
                    (gid,),
                )
                decision = provider.decide_work_order(
                    case_id=gid, role="officer", actor_id=off, request=request
                )
                assert decision.resumeJobId and decision.owningOfficerId == off
                with pytest.raises(HTTPException) as stale:
                    provider.decide_work_order(
                        case_id=gid, role="officer", actor_id=off, request=request
                    )
                assert stale.value.status_code == 409
                assert c.execute("select count(*) from app.workflow_jobs").fetchone() == (1,)
                cursor, payload = c.execute(
                    "select checkpoint_cursor,checkpoint_payload from app.v4_workflow_threads"
                ).fetchone()
                ctx = SimpleNamespace(
                    job=SimpleNamespace(checkpoint_cursor=cursor, payload={}),
                    thread=SimpleNamespace(grievance_id=gid, epoch=1, checkpoint_payload=payload),
                )
                revision = "test-approval-dispatch"
                register_default_v4_a07_dispatch_prep_handler(
                    s,
                    graph_revision=revision,
                    force_replace=True,
                    tx_factory=lambda: nullcontext(c),
                )
                run = get_v4_worker_handler(revision)
                with patch(
                    "app.features.department_ai.email_service.build_department_email_service",
                    return_value=Email(),
                ) as factory:
                    with db.transaction(force_rollback=True):
                        c.execute(
                            "UPDATE app.grievances SET is_sensitive=true, auto_resolution_allowed=false, requires_human_review=true"
                        )
                        protected = run(ctx)
                        assert protected.next_cursor == "a07:DISPATCH_BLOCKED"
                        factory.assert_not_called()
                    with db.transaction(force_rollback=True):
                        c.execute(
                            "UPDATE app.v4_work_order_tasks SET task_revision=task_revision+1"
                        )
                        changed = run(ctx)
                        assert changed.next_cursor == "a07:DISPATCH_BLOCKED"
                        factory.assert_not_called()
                    step = run(ctx)
                    assert step.next_cursor == "a07:AWAITING_FIELD_RESPONSE", (
                        step.checkpoint_payload
                    )
                    assert step.resume_event_kind == "contractor.reply_correlated"
                    assert step.checkpoint_payload["officer_reviewed"]
                    assert step.checkpoint_payload["autonomous_policy_version"] == "V4"
                    assert c.execute(
                        "select status,officer_reviewed,task_revision from app.v4_work_order_tasks"
                    ).fetchone() == ("DISPATCHED", True, 2)
                    assert c.execute(
                        "select action_type,status from app.ai_action_approvals"
                    ).fetchall() == [("PROPOSE_ASSIGNMENT", "EXPIRED")]
                    assert c.execute(
                        "select count(*) from app.department_email_outbound"
                    ).fetchone() == (1,)
                    run(ctx)
                    factory.assert_called_once()
            # Exercise the alternate channel independently, rolling it back
            # before continuing with the simulated Gmail acceptance.
            with db.transaction(force_rollback=True):
                c.execute("""UPDATE app.field_contacts SET preferred_channel='whatsapp',
                 whatsapp_phone='+12025550123', whatsapp_phone_valid=true,
                 whatsapp_opt_in_status='opted_in', allowed_channels=to_jsonb(ARRAY['whatsapp'])""")
                wa = Settings(
                    _env_file=None,
                    hackfusion_strict_profile=False,
                    whatsapp_enabled=True,
                    whatsapp_provider="meta_cloud",
                    whatsapp_send_enabled=True,
                    whatsapp_recipient_allowlist="+12025550123",
                    meta_whatsapp_phone_number_id="123456789012345",
                    meta_whatsapp_display_number="+12025550124",
                    meta_whatsapp_access_token="unit-test-only",
                    meta_whatsapp_template_contractor_name="inspection",
                )
                reservation = execute_policy_authorized_autonomous_flow(
                    wa,
                    grievance_id=gid,
                    expected_epoch=1,
                    email_service=Email(),
                    tx_factory=lambda: nullcontext(c),
                )
                assert reservation.channel == "whatsapp", reservation.blockers
                assert reservation.send_status == "QUEUED"
                message, variables = c.execute(
                    "SELECT body_text, template_variables_json FROM app.whatsapp_dispatches"
                ).fetchone()
                assert "19.150000, 77.320000" in message and "google.com/maps/search/?api=1&query=19.150000%2C77.320000" in message
                assert "19.150000, 77.320000" in variables["3"]
                assert variables["3"].endswith("google.com/maps/search/?api=1&query=19.150000%2C77.320000")
                assert c.execute("""SELECT w.status, w.work_order_id, d.task_id
                    FROM app.whatsapp_dispatches w JOIN app.v4_dispatch_records d
                    ON d.whatsapp_dispatch_id=w.id
                    AND w.field_work_task_id IS NOT NULL""").fetchall() == [
                    ("QUEUED", "task1", "task1")
                ]
                assert c.execute(
                    "SELECT count(*) FROM app.department_email_outbound"
                ).fetchone() == (0,)
            res = execute_policy_authorized_autonomous_flow(
                s,
                grievance_id=gid,
                expected_epoch=1,
                email_service=Email(),
                tx_factory=lambda: nullcontext(c),
            )
            assert res.send_status == "SENT", res.blockers
            assert res.executed
            assert str(res.selected_contact_id) == fc
            message = c.execute("SELECT body_text FROM app.department_email_outbound").fetchone()[0]
            assert "19.150000, 77.320000" in message and "google.com/maps/search/?api=1&query=19.150000%2C77.320000" in message
            cp = dict(autonomous_policy_version="V4", dispatch_id=res.dispatch_id)
            with patch(
                "app.features.v4_runtime.store.open_backend_service_transaction",
                return_value=nullcontext(c),
            ):
                PostgresV4RuntimeStore(s).persist_wait_and_release_lease(
                    thread_id=uuid.UUID(tid),
                    case_id=gid,
                    incident_id=None,
                    epoch=1,
                    pinned_graph_revision="v4-a04-a05-plan-v1",
                    wait_kind="EVENT_OR_TIMER",
                    resume_event_kind="contractor.reply_correlated",
                    wake_at=res.wake_at,
                    cycle_id=None,
                    checkpoint_cursor=res.thread_cursor,
                    checkpoint_payload=cp,
                )
            c.execute(
                "update app.v4_workflow_waits set status='WOKEN_BY_EVENT' where dispatch_id=%s",
                (res.dispatch_id,),
            )
            cycle = request_completion_feedback(
                c, s, case_id=gid, epoch=1, task_id="task1", channel="email", has_attachment=False
            )
            assert cycle
            assert c.execute("select count(*) from app.notifications").fetchone() == (1,)
            for outcome in ["confirm", "partial", "unresolved", "unsure", None]:
                with db.transaction(force_rollback=True):
                    if outcome:
                        receipt = ConsultationCycleService(
                            repository=PostgresConsultationRepository(c)
                        ).submit_reply(
                            cycle_id=cycle,
                            case_id=gid,
                            owner_user_id=cit,
                            expected_case_owner_id=cit,
                            epoch=1,
                            outcome=outcome,
                        )
                        assert receipt.reply.is_effective
                        reply = receipt.reply.reply_id
                        with patch(
                            "app.features.v4_workspace.consultation_lifecycle.open_backend_service_transaction",
                            return_value=nullcontext(c),
                        ):
                            reconcile_citizen_reply_effect(
                                cycle_id=cycle,
                                case_id=gid,
                                reply_id=reply,
                                epoch=1,
                                outcome=outcome,
                                is_late=False,
                                settings=s,
                            )
                    current = c.execute("select status from app.grievances").fetchone()[0]

                    assert current == (
                        "IN_PROGRESS"
                        if outcome in ("partial", "unresolved")
                        else "RESOLUTION_PENDING_REVIEW"
                    )
                    gate = evaluate_final_resolution_gate(
                        requires_citizen_feedback=True,
                        official_status=current,
                        photo_required=False,
                        is_sensitive=False,
                        rubric_version="water",
                        current_epoch=1,
                        current_cycle_id=cycle,
                        current_cycle_status="ACTIVE",
                        effective_citizen_outcome=outcome,
                        has_late_or_conflicting_reply=outcome
                        in ("unresolved", "partial", "unsure"),
                        finalized_evidence_count=1,
                        adequate_inbound_evidence_count=0,
                    )

                    assert gate.canResolve == (outcome == "confirm")

                    # Exercise the same canonical status writer the officer uses.
                    with (
                        patch(
                            "app.features.v4_workspace.evidence_verification.count_verified_relevant_evidence",
                            return_value=(1, 0),
                        ),
                        patch(
                            "app.services.lifecycle_evidence_service.finalize_resolution_attempt_in_tx",
                            return_value=None,
                        ),
                        patch.object(transitions, "record_audit_event"),
                        patch.object(transitions, "try_emit_domain_event_in_tx"),
                        nullcontext()
                        if outcome == "confirm"
                        else pytest.raises(HTTPException) as blocked,
                    ):
                        transitions.apply_status_transition_in_tx(
                            c,
                            grievance_lookup_sql="g.id = %s",
                            grievance_lookup_val=uuid.UUID(gid),
                            actor_user_id=uuid.UUID(off),
                            actor_kind="officer",
                            payload=TransitionRequest(
                                to_status="RESOLVED", reason_code="WORK_COMPLETE"
                            ),
                        )
                    if outcome != "confirm":
                        assert blocked.value.status_code in {409, 422}
                    final = c.execute("SELECT status FROM app.grievances").fetchone()[0]
                    assert final == ("RESOLVED" if outcome == "confirm" else current)
                    assert c.execute("""SELECT count(*) FROM app.grievance_status_history
                        WHERE to_status='RESOLVED' AND actor_kind='officer'""").fetchone() == (
                        int(outcome == "confirm"),
                    )
    finally:
        db.close()
