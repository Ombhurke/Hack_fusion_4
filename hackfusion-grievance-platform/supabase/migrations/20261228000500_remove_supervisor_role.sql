-- Remove the 'supervisor' role across app.* data, constraints, RLS policies, and RPCs
-- Enforces strictly 3 roles platform-wide: 'citizen', 'officer', and 'admin'.

BEGIN;

-- ============================================================================
-- 1. Normalize any existing 'supervisor' rows safely (respecting partial unique indexes)
-- ============================================================================

UPDATE app.staff_assignments sa
SET is_active = false,
    updated_at = now()
WHERE sa.role = 'supervisor'
  AND sa.is_active = true
  AND EXISTS (
      SELECT 1
      FROM app.staff_assignments o
      WHERE o.user_id = sa.user_id
        AND o.department_id = sa.department_id
        AND o.role = 'officer'
        AND o.is_active = true
        AND o.jurisdiction_id IS NOT DISTINCT FROM sa.jurisdiction_id
  );

UPDATE app.staff_assignments
SET role = 'officer',
    updated_at = now()
WHERE role = 'supervisor';

DELETE FROM app.role_permissions
WHERE role = 'supervisor';

UPDATE app.agent_memory_receipts SET actor_kind = 'officer' WHERE actor_kind = 'supervisor';
UPDATE app.ai_task_assignments SET assignment_kind = 'department_work' WHERE assignment_kind = 'supervisor_root';
UPDATE app.ai_task_assignments SET requester_role = 'officer' WHERE requester_role = 'supervisor';
UPDATE app.audit_events SET actor_kind = 'officer' WHERE actor_kind = 'supervisor';
UPDATE app.department_ai_runs SET run_kind = 'delegated_task' WHERE run_kind = 'supervisor_root';
UPDATE app.execution_events SET actor_kind = 'officer' WHERE actor_kind = 'supervisor';
UPDATE app.field_work_tasks SET owner_role = 'officer' WHERE owner_role = 'supervisor';
UPDATE app.grievance_internal_notes SET author_role = 'officer' WHERE author_role = 'supervisor';
UPDATE app.grievance_internal_notes SET note_type = 'ESCALATION' WHERE note_type = 'SUPERVISOR_GUIDANCE';
UPDATE app.grievance_lifecycle_evidence SET actor_role = 'officer' WHERE actor_role = 'supervisor';
UPDATE app.grievance_status_history SET actor_kind = 'officer' WHERE actor_kind = 'supervisor';
UPDATE app.operational_action_receipts SET outcome = 'UNCERTAIN_NEEDS_REVIEW' WHERE outcome = 'REQUIRES_SUPERVISOR_REVIEW';
UPDATE app.operational_policy_decisions SET outcome = 'UNCERTAIN_NEEDS_REVIEW' WHERE outcome = 'REQUIRES_SUPERVISOR_REVIEW';
UPDATE app.outbox_events SET actor_kind = 'officer' WHERE actor_kind = 'supervisor';
UPDATE app.policy_decisions SET decided_by_kind = 'officer' WHERE decided_by_kind = 'supervisor';
UPDATE app.staff_provisioning_audit SET assigned_role = 'officer' WHERE assigned_role = 'supervisor';
UPDATE app.v4_decision_commits SET actor_kind = 'OFFICER' WHERE actor_kind = 'SUPERVISOR';
UPDATE app.v4_evidence_verifications SET reviewer_role = 'officer' WHERE reviewer_role = 'supervisor';
UPDATE app.v4_incident_case_links SET audience_scope = 'department_staff' WHERE audience_scope = 'supervisor_metadata_only';
UPDATE app.v4_independent_review_receipts SET reviewer_role = 'independent_reviewer' WHERE reviewer_role = 'supervisor';
UPDATE app.v4_proof_derivatives SET role_scope = 'officer' WHERE role_scope = 'supervisor';
UPDATE app.v4_proof_evidence SET source_role = 'officer' WHERE source_role = 'supervisor';
UPDATE app.v4_reopen_receipts SET outcome = 'ESCALATED_UNSTAFFED_QUEUE' WHERE outcome = 'ROUTED_TO_SUPERVISOR_REVIEW';

-- ============================================================================
-- 2. Tighten all CHECK constraints to exclude 'supervisor' values
-- ============================================================================

ALTER TABLE app.agent_memory_receipts DROP CONSTRAINT IF EXISTS agent_memory_receipts_actor_kind_check;
ALTER TABLE app.agent_memory_receipts ADD CONSTRAINT agent_memory_receipts_actor_kind_check
    CHECK (actor_kind = ANY (ARRAY['ai_employee'::text, 'officer'::text, 'admin'::text, 'system_worker'::text]));

ALTER TABLE app.ai_task_assignments DROP CONSTRAINT IF EXISTS ai_task_assignments_assignment_kind_check;
ALTER TABLE app.ai_task_assignments ADD CONSTRAINT ai_task_assignments_assignment_kind_check
    CHECK (assignment_kind = ANY (ARRAY['department_work'::text, 'consult'::text]));

ALTER TABLE app.ai_task_assignments DROP CONSTRAINT IF EXISTS ai_task_assignments_requester_role_check;
ALTER TABLE app.ai_task_assignments ADD CONSTRAINT ai_task_assignments_requester_role_check
    CHECK (requester_role = ANY (ARRAY['admin'::text, 'officer'::text, 'agent'::text, 'system'::text]));

ALTER TABLE app.audit_events DROP CONSTRAINT IF EXISTS audit_events_actor_kind_check;
ALTER TABLE app.audit_events ADD CONSTRAINT audit_events_actor_kind_check
    CHECK (actor_kind = ANY (ARRAY['citizen'::text, 'officer'::text, 'admin'::text, 'agent'::text, 'system'::text]));

ALTER TABLE app.department_ai_runs DROP CONSTRAINT IF EXISTS department_ai_runs_run_kind_check;
ALTER TABLE app.department_ai_runs ADD CONSTRAINT department_ai_runs_run_kind_check
    CHECK (run_kind = ANY (ARRAY['officer_chat'::text, 'work_item_execution'::text, 'delegated_task'::text]));

ALTER TABLE app.execution_events DROP CONSTRAINT IF EXISTS execution_events_actor_kind_check;
ALTER TABLE app.execution_events ADD CONSTRAINT execution_events_actor_kind_check
    CHECK (actor_kind = ANY (ARRAY['citizen'::text, 'officer'::text, 'admin'::text, 'agent'::text, 'system'::text]));

ALTER TABLE app.field_work_tasks DROP CONSTRAINT IF EXISTS field_work_tasks_owner_role_check;
ALTER TABLE app.field_work_tasks ADD CONSTRAINT field_work_tasks_owner_role_check
    CHECK (owner_role = ANY (ARRAY['officer'::text, 'field_team'::text, 'contractor'::text]));

ALTER TABLE app.grievance_internal_notes DROP CONSTRAINT IF EXISTS grievance_internal_notes_author_role_check;
ALTER TABLE app.grievance_internal_notes ADD CONSTRAINT grievance_internal_notes_author_role_check
    CHECK (author_role = ANY (ARRAY['officer'::text, 'admin'::text]));

ALTER TABLE app.grievance_internal_notes DROP CONSTRAINT IF EXISTS grievance_internal_notes_note_type_check;
ALTER TABLE app.grievance_internal_notes ADD CONSTRAINT grievance_internal_notes_note_type_check
    CHECK (note_type = ANY (ARRAY['INVESTIGATION'::text, 'ESCALATION'::text, 'HANDOFF'::text]));

ALTER TABLE app.grievance_lifecycle_evidence DROP CONSTRAINT IF EXISTS grievance_lifecycle_evidence_actor_role_check;
ALTER TABLE app.grievance_lifecycle_evidence ADD CONSTRAINT grievance_lifecycle_evidence_actor_role_check
    CHECK (actor_role = ANY (ARRAY['officer'::text, 'admin'::text, 'citizen'::text]));

ALTER TABLE app.grievance_status_history DROP CONSTRAINT IF EXISTS grievance_status_history_actor_kind_check;
ALTER TABLE app.grievance_status_history ADD CONSTRAINT grievance_status_history_actor_kind_check
    CHECK (actor_kind = ANY (ARRAY['citizen'::text, 'officer'::text, 'admin'::text, 'agent'::text, 'system'::text]));

ALTER TABLE app.operational_action_receipts DROP CONSTRAINT IF EXISTS operational_action_receipts_outcome_check;
ALTER TABLE app.operational_action_receipts ADD CONSTRAINT operational_action_receipts_outcome_check
    CHECK (outcome = ANY (ARRAY['ELIGIBLE'::text, 'DENIED'::text, 'OUT_OF_SCOPE'::text, 'UNCERTAIN_NEEDS_REVIEW'::text]));

ALTER TABLE app.operational_policy_decisions DROP CONSTRAINT IF EXISTS operational_policy_decisions_outcome_check;
ALTER TABLE app.operational_policy_decisions ADD CONSTRAINT operational_policy_decisions_outcome_check
    CHECK (outcome = ANY (ARRAY['ELIGIBLE'::text, 'DENIED'::text, 'OUT_OF_SCOPE'::text, 'UNCERTAIN_NEEDS_REVIEW'::text]));

ALTER TABLE app.outbox_events DROP CONSTRAINT IF EXISTS outbox_events_actor_kind_check;
ALTER TABLE app.outbox_events ADD CONSTRAINT outbox_events_actor_kind_check
    CHECK (actor_kind = ANY (ARRAY['citizen'::text, 'officer'::text, 'admin'::text, 'agent'::text, 'system'::text]));

ALTER TABLE app.policy_decisions DROP CONSTRAINT IF EXISTS policy_decisions_decided_by_kind_check;
ALTER TABLE app.policy_decisions ADD CONSTRAINT policy_decisions_decided_by_kind_check
    CHECK (decided_by_kind = ANY (ARRAY['policy_engine'::text, 'officer'::text, 'admin'::text]));

ALTER TABLE app.role_permissions DROP CONSTRAINT IF EXISTS role_permissions_role_check;
ALTER TABLE app.role_permissions ADD CONSTRAINT role_permissions_role_check
    CHECK (role = ANY (ARRAY['citizen'::text, 'officer'::text, 'admin'::text]));

ALTER TABLE app.staff_assignments DROP CONSTRAINT IF EXISTS staff_assignments_role_check;
ALTER TABLE app.staff_assignments ADD CONSTRAINT staff_assignments_role_check
    CHECK (role = ANY (ARRAY['officer'::text, 'admin'::text]));

ALTER TABLE app.staff_provisioning_audit DROP CONSTRAINT IF EXISTS staff_provisioning_audit_assigned_role_check;
ALTER TABLE app.staff_provisioning_audit ADD CONSTRAINT staff_provisioning_audit_assigned_role_check
    CHECK (assigned_role = ANY (ARRAY['officer'::text, 'admin'::text]));

ALTER TABLE app.v4_decision_commits DROP CONSTRAINT IF EXISTS v4_decision_commits_actor_kind_check;
ALTER TABLE app.v4_decision_commits ADD CONSTRAINT v4_decision_commits_actor_kind_check
    CHECK (actor_kind = ANY (ARRAY['AI_SYSTEM'::text, 'OFFICER'::text, 'ADMIN'::text]));

ALTER TABLE app.v4_evidence_verifications DROP CONSTRAINT IF EXISTS v4_evidence_verifications_reviewer_role_check;
ALTER TABLE app.v4_evidence_verifications ADD CONSTRAINT v4_evidence_verifications_reviewer_role_check
    CHECK (reviewer_role = ANY (ARRAY['officer'::text, 'admin'::text]));

ALTER TABLE app.v4_incident_case_links DROP CONSTRAINT IF EXISTS v4_incident_case_links_audience_scope_check;
ALTER TABLE app.v4_incident_case_links ADD CONSTRAINT v4_incident_case_links_audience_scope_check
    CHECK (audience_scope = ANY (ARRAY['citizen_owner'::text, 'department_staff'::text, 'restricted'::text]));

ALTER TABLE app.v4_independent_review_receipts DROP CONSTRAINT IF EXISTS v4_independent_review_receipts_reviewer_role_check;
ALTER TABLE app.v4_independent_review_receipts ADD CONSTRAINT v4_independent_review_receipts_reviewer_role_check
    CHECK (reviewer_role = ANY (ARRAY['independent_reviewer'::text, 'platform_admin'::text]));

ALTER TABLE app.v4_proof_derivatives DROP CONSTRAINT IF EXISTS v4_proof_derivatives_role_scope_check;
ALTER TABLE app.v4_proof_derivatives ADD CONSTRAINT v4_proof_derivatives_role_scope_check
    CHECK (role_scope = ANY (ARRAY['citizen_owner'::text, 'officer'::text, 'admin'::text, 'public_safe'::text]));

ALTER TABLE app.v4_proof_evidence DROP CONSTRAINT IF EXISTS v4_proof_evidence_source_role_check;
ALTER TABLE app.v4_proof_evidence ADD CONSTRAINT v4_proof_evidence_source_role_check
    CHECK (source_role = ANY (ARRAY['citizen_owner'::text, 'officer'::text, 'contractor_email'::text, 'field_inspector'::text]));

ALTER TABLE app.v4_reopen_receipts DROP CONSTRAINT IF EXISTS v4_reopen_receipts_outcome_check;
ALTER TABLE app.v4_reopen_receipts ADD CONSTRAINT v4_reopen_receipts_outcome_check
    CHECK (outcome = ANY (ARRAY['REOPENED_NEW_EPOCH'::text, 'REJECTED_STALE_OR_DUPLICATE'::text, 'ESCALATED_UNSTAFFED_QUEUE'::text]));

-- ============================================================================
-- 3. Drop supervisor-only policies and rewrite all RLS policies for 3-role model
-- ============================================================================

DROP POLICY IF EXISTS agent_memory_staff_select ON app.agent_memory_records;
CREATE POLICY agent_memory_staff_select ON app.agent_memory_records
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.department_id = agent_memory_records.department_id
              AND (agent_memory_records.is_sensitive = false OR sa.role = 'admin'::text)
        )
    );

DROP POLICY IF EXISTS ai_action_approvals_staff_select ON app.ai_action_approvals;
CREATE POLICY ai_action_approvals_staff_select ON app.ai_action_approvals
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
             AND sa.department_id = ai_action_approvals.department_id
            WHERE g.id = ai_action_approvals.grievance_id
              AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              AND (g.is_sensitive = false OR sa.role = 'admin'::text OR g.assigned_officer_id = sa.user_id)
        )
    );

DROP POLICY IF EXISTS ai_action_approvals_supervisor_update ON app.ai_action_approvals;
DROP POLICY IF EXISTS ai_action_approvals_staff_update ON app.ai_action_approvals;
CREATE POLICY ai_action_approvals_staff_update ON app.ai_action_approvals
    FOR UPDATE TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
             AND sa.department_id = ai_action_approvals.department_id
            WHERE g.id = ai_action_approvals.grievance_id
              AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              AND (g.is_sensitive = false OR sa.role = 'admin'::text OR g.assigned_officer_id = sa.user_id)
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
             AND sa.department_id = ai_action_approvals.department_id
            WHERE g.id = ai_action_approvals.grievance_id
              AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              AND (g.is_sensitive = false OR sa.role = 'admin'::text OR g.assigned_officer_id = sa.user_id)
        )
    );

DROP POLICY IF EXISTS ai_task_assignments_staff_select ON app.ai_task_assignments;
CREATE POLICY ai_task_assignments_staff_select ON app.ai_task_assignments
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            LEFT JOIN app.grievances g ON g.id = ai_task_assignments.grievance_id
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
              AND (sa.department_id = ai_task_assignments.target_department_id OR sa.department_id = ai_task_assignments.requester_department_id)
              AND (sa.jurisdiction_id IS NULL OR ai_task_assignments.target_jurisdiction_id IS NULL OR sa.jurisdiction_id = ai_task_assignments.target_jurisdiction_id)
              AND (g.id IS NULL OR g.is_sensitive = false OR sa.role = 'admin'::text OR g.assigned_officer_id = sa.user_id)
        )
    );

DROP POLICY IF EXISTS dept_ai_runs_dept_work_item_select ON app.department_ai_runs;
CREATE POLICY dept_ai_runs_dept_work_item_select ON app.department_ai_runs
    FOR SELECT TO authenticated
    USING (
        run_kind = 'work_item_execution'::text
        AND work_item_id IS NOT NULL
        AND EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
              AND sa.department_id = department_ai_runs.department_id
        )
    );

DROP POLICY IF EXISTS dept_ai_runs_owner_select ON app.department_ai_runs;
CREATE POLICY dept_ai_runs_owner_select ON app.department_ai_runs
    FOR SELECT TO authenticated
    USING (
        actor_user_id = app.current_actor_id()
        AND EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
              AND sa.department_id = department_ai_runs.department_id
        )
    );

DROP POLICY IF EXISTS dept_ai_threads_owner_all ON app.department_ai_threads;
CREATE POLICY dept_ai_threads_owner_all ON app.department_ai_threads
    FOR ALL TO authenticated
    USING (
        owner_user_id = app.current_actor_id()
        AND EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
              AND sa.department_id = department_ai_threads.department_id
        )
    )
    WITH CHECK (
        owner_user_id = app.current_actor_id()
        AND EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
              AND sa.department_id = department_ai_threads.department_id
        )
    );

DROP POLICY IF EXISTS dept_work_items_staff_select ON app.department_ai_work_items;
CREATE POLICY dept_work_items_staff_select ON app.department_ai_work_items
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
             AND sa.department_id = department_ai_work_items.department_id
            WHERE g.id = department_ai_work_items.grievance_id
              AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              AND (g.is_sensitive = false OR sa.role = 'admin'::text OR g.assigned_officer_id = sa.user_id)
        )
    );

DROP POLICY IF EXISTS dept_email_intake_attachments_staff_select ON app.department_email_intake_attachments;
CREATE POLICY dept_email_intake_attachments_staff_select ON app.department_email_intake_attachments
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.department_email_intake_items i
            WHERE i.id = department_email_intake_attachments.intake_item_id
              AND (
                  app.is_platform_admin(app.current_actor_id())
                  OR i.claimed_by_user_id = app.current_actor_id()
                  OR EXISTS (
                      SELECT 1 FROM app.staff_assignments sa
                      WHERE sa.user_id = app.current_actor_id()
                        AND sa.is_active = true
                        AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
                        AND sa.department_id = i.department_id
                  )
              )
        )
    );

DROP POLICY IF EXISTS dept_email_intake_staff_select ON app.department_email_intake_items;
CREATE POLICY dept_email_intake_staff_select ON app.department_email_intake_items
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR claimed_by_user_id = app.current_actor_id()
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
              AND sa.department_id = department_email_intake_items.department_id
        )
    );

DROP POLICY IF EXISTS dept_email_outbound_staff_select ON app.department_email_outbound;
CREATE POLICY dept_email_outbound_staff_select ON app.department_email_outbound
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
              AND sa.department_id = department_email_outbound.department_id
        )
    );

DROP POLICY IF EXISTS dept_knowledge_chunks_staff_select ON app.department_knowledge_chunks;
CREATE POLICY dept_knowledge_chunks_staff_select ON app.department_knowledge_chunks
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.department_knowledge_sources s
            WHERE s.id = department_knowledge_chunks.source_id
              AND (
                  app.is_platform_admin(app.current_actor_id())
                  OR (
                      s.is_active = true
                      AND s.deleted_at IS NULL
                      AND s.revoked_at IS NULL
                      AND (
                          s.access_classification = 'public_policy'::text
                          OR s.cross_department_readable = true
                          OR EXISTS (
                              SELECT 1 FROM app.staff_assignments sa
                              WHERE sa.user_id = app.current_actor_id()
                                AND sa.is_active = true
                                AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
                                AND sa.department_id = s.department_id
                                AND (sa.jurisdiction_id IS NULL OR s.jurisdiction_id IS NULL OR sa.jurisdiction_id = s.jurisdiction_id)
                          )
                      )
                  )
              )
        )
    );

DROP POLICY IF EXISTS dept_knowledge_sources_staff_select ON app.department_knowledge_sources;
CREATE POLICY dept_knowledge_sources_staff_select ON app.department_knowledge_sources
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR (
            is_active = true
            AND deleted_at IS NULL
            AND revoked_at IS NULL
            AND (
                access_classification = 'public_policy'::text
                OR cross_department_readable = true
                OR EXISTS (
                    SELECT 1 FROM app.staff_assignments sa
                    WHERE sa.user_id = app.current_actor_id()
                      AND sa.is_active = true
                      AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
                      AND sa.department_id = department_knowledge_sources.department_id
                      AND (sa.jurisdiction_id IS NULL OR department_knowledge_sources.jurisdiction_id IS NULL OR sa.jurisdiction_id = department_knowledge_sources.jurisdiction_id)
                )
            )
        )
    );

DROP POLICY IF EXISTS dept_mailbox_connections_staff_select ON app.department_mailbox_connections;
CREATE POLICY dept_mailbox_connections_staff_select ON app.department_mailbox_connections
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
              AND sa.department_id = department_mailbox_connections.department_id
        )
    );

DROP POLICY IF EXISTS field_delegations_supervisor_insert ON app.field_delegations;
DROP POLICY IF EXISTS field_delegations_staff_insert ON app.field_delegations;
CREATE POLICY field_delegations_staff_insert ON app.field_delegations
    FOR INSERT TO authenticated
    WITH CHECK (
        delegated_by_user_id = app.current_actor_id()
        AND EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
        )
    );

DROP POLICY IF EXISTS grievance_assignments_staff_update ON app.grievance_assignments;
CREATE POLICY grievance_assignments_staff_update ON app.grievance_assignments
    FOR UPDATE TO authenticated
    USING (
        effective_to IS NULL
        AND EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.department_id = g.department_id
             AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
             AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
            WHERE g.id = grievance_assignments.grievance_id
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.department_id = g.department_id
             AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
             AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
            WHERE g.id = grievance_assignments.grievance_id
        )
    );

DROP POLICY IF EXISTS correction_requests_staff_review ON app.grievance_correction_requests;
CREATE POLICY correction_requests_staff_review ON app.grievance_correction_requests
    FOR UPDATE TO authenticated
    USING (
        status = 'PENDING'::text
        AND requested_by_user_id IS DISTINCT FROM app.current_actor_id()
        AND EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.department_id = g.department_id
             AND sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
            WHERE g.id = grievance_correction_requests.grievance_id
        )
    )
    WITH CHECK (
        status = ANY (ARRAY['APPROVED'::text, 'REJECTED'::text])
        AND reviewed_by_user_id = app.current_actor_id()
        AND requested_by_user_id IS DISTINCT FROM app.current_actor_id()
    );

DROP POLICY IF EXISTS grievance_disputes_select ON app.grievance_disputes;
CREATE POLICY grievance_disputes_select ON app.grievance_disputes
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = grievance_disputes.grievance_id
              AND (
                  g.citizen_user_id = app.current_actor_id()
                  OR EXISTS (
                      SELECT 1 FROM app.staff_assignments sa
                      WHERE sa.user_id = app.current_actor_id()
                        AND sa.is_active = true
                        AND g.department_id IS NOT NULL
                        AND sa.department_id = g.department_id
                        AND (
                            sa.role = 'admin'::text
                            OR (
                                sa.role = 'officer'::text
                                AND (
                                    g.assigned_officer_id = sa.user_id
                                    OR (
                                        g.is_sensitive = false
                                        AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id = sa.jurisdiction_id)
                                    )
                                )
                            )
                        )
                  )
              )
        )
    );

DROP POLICY IF EXISTS grievance_disputes_staff_review_update ON app.grievance_disputes;
CREATE POLICY grievance_disputes_staff_review_update ON app.grievance_disputes
    FOR UPDATE TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa ON sa.user_id = app.current_actor_id()
            WHERE g.id = grievance_disputes.grievance_id
              AND sa.is_active = true
              AND g.department_id IS NOT NULL
              AND sa.department_id = g.department_id
              AND (
                  sa.role = 'admin'::text
                  OR (
                      sa.role = 'officer'::text
                      AND (
                          g.assigned_officer_id = sa.user_id
                          OR (
                              g.is_sensitive = false
                              AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id = sa.jurisdiction_id)
                          )
                      )
                  )
              )
        )
    )
    WITH CHECK (
        reviewed_by_user_id = app.current_actor_id()
        AND EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa ON sa.user_id = app.current_actor_id()
            WHERE g.id = grievance_disputes.grievance_id
              AND sa.is_active = true
              AND g.department_id IS NOT NULL
              AND sa.department_id = g.department_id
        )
    );

DROP POLICY IF EXISTS grievance_internal_notes_staff_insert ON app.grievance_internal_notes;
CREATE POLICY grievance_internal_notes_staff_insert ON app.grievance_internal_notes
    FOR INSERT TO authenticated
    WITH CHECK (
        author_user_id = app.current_actor_id()
        AND EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
            WHERE g.id = grievance_internal_notes.grievance_id
              AND g.department_id IS NOT NULL
              AND sa.department_id = g.department_id
        )
    );

DROP POLICY IF EXISTS grievance_internal_notes_staff_select ON app.grievance_internal_notes;
CREATE POLICY grievance_internal_notes_staff_select ON app.grievance_internal_notes
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
            WHERE g.id = grievance_internal_notes.grievance_id
              AND g.department_id IS NOT NULL
              AND sa.department_id = g.department_id
              AND (
                  g.assigned_officer_id = sa.user_id
                  OR sa.role = 'admin'::text
                  OR (
                      g.is_sensitive = false
                      AND sa.role = 'officer'::text
                      AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id = sa.jurisdiction_id)
                  )
              )
        )
    );

DROP POLICY IF EXISTS grievance_messages_select ON app.grievance_messages;
CREATE POLICY grievance_messages_select ON app.grievance_messages
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = grievance_messages.grievance_id
              AND (
                  g.citizen_user_id = app.current_actor_id()
                  OR EXISTS (
                      SELECT 1 FROM app.staff_assignments sa
                      WHERE sa.user_id = app.current_actor_id()
                        AND sa.is_active = true
                        AND g.department_id IS NOT NULL
                        AND sa.department_id = g.department_id
                        AND (
                            sa.role = 'admin'::text
                            OR (
                                sa.role = 'officer'::text
                                AND (
                                    g.assigned_officer_id = sa.user_id
                                    OR (
                                        g.is_sensitive = false
                                        AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id = sa.jurisdiction_id)
                                    )
                                )
                            )
                        )
                  )
              )
        )
    );

DROP POLICY IF EXISTS grievance_feedback_select ON app.grievance_resolution_feedback;
CREATE POLICY grievance_feedback_select ON app.grievance_resolution_feedback
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = grievance_resolution_feedback.grievance_id
              AND (
                  g.citizen_user_id = app.current_actor_id()
                  OR EXISTS (
                      SELECT 1 FROM app.staff_assignments sa
                      WHERE sa.user_id = app.current_actor_id()
                        AND sa.is_active = true
                        AND g.department_id IS NOT NULL
                        AND sa.department_id = g.department_id
                        AND (
                            sa.role = 'admin'::text
                            OR (
                                sa.role = 'officer'::text
                                AND (
                                    g.assigned_officer_id = sa.user_id
                                    OR (
                                        g.is_sensitive = false
                                        AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id = sa.jurisdiction_id)
                                    )
                                )
                            )
                        )
                  )
              )
        )
    );

DROP POLICY IF EXISTS grievance_sim_features_staff_select ON app.grievance_similarity_features;
CREATE POLICY grievance_sim_features_staff_select ON app.grievance_similarity_features
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
              AND sa.department_id = grievance_similarity_features.department_id
              AND (sa.jurisdiction_id IS NULL OR grievance_similarity_features.jurisdiction_id IS NULL OR sa.jurisdiction_id = grievance_similarity_features.jurisdiction_id)
        )
    );

DROP POLICY IF EXISTS grievance_history_insert ON app.grievance_status_history;
CREATE POLICY grievance_history_insert ON app.grievance_status_history
    FOR INSERT TO authenticated
    WITH CHECK (
        changed_by_user_id = app.current_actor_id()
        AND (
            (
                actor_kind = 'citizen'::text
                AND from_status IS NULL
                AND to_status = ANY (ARRAY['DRAFT'::text, 'SUBMITTED'::text])
                AND EXISTS (
                    SELECT 1 FROM app.grievances g
                    WHERE g.id = grievance_status_history.grievance_id
                      AND g.citizen_user_id = app.current_actor_id()
                )
            )
            OR (
                actor_kind = ANY (ARRAY['officer'::text, 'admin'::text])
                AND EXISTS (
                    SELECT 1 FROM app.grievances g
                    JOIN app.staff_assignments sa
                      ON sa.department_id = g.department_id
                     AND sa.user_id = app.current_actor_id()
                     AND sa.is_active = true
                     AND sa.role = grievance_status_history.actor_kind
                    WHERE g.id = grievance_status_history.grievance_id
                )
            )
        )
    );

DROP POLICY IF EXISTS triage_runs_staff_select ON app.grievance_triage_runs;
CREATE POLICY triage_runs_staff_select ON app.grievance_triage_runs
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = grievance_triage_runs.grievance_id
              AND (
                  app.is_platform_admin(app.current_actor_id())
                  OR EXISTS (
                      SELECT 1 FROM app.staff_assignments sa
                      WHERE sa.user_id = app.current_actor_id()
                        AND sa.is_active = true
                        AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
                        AND sa.department_id = ANY (ARRAY[g.department_id, grievance_triage_runs.recommended_department_id])
                        AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
                        AND (g.is_sensitive = false OR sa.role = 'admin'::text OR g.assigned_officer_id = sa.user_id)
                  )
              )
        )
    );

DROP POLICY IF EXISTS grievances_supervisor_select ON app.grievances;
DROP POLICY IF EXISTS grievances_supervisor_update ON app.grievances;

DROP POLICY IF EXISTS grievances_officer_select ON app.grievances;
CREATE POLICY grievances_officer_select ON app.grievances
    FOR SELECT TO authenticated
    USING (
        department_id IS NOT NULL
        AND EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
              AND (
                  grievances.assigned_officer_id = sa.user_id
                  OR (
                      sa.department_id IS NOT NULL
                      AND sa.department_id = grievances.department_id
                      AND (sa.role = 'admin'::text OR grievances.is_sensitive = false)
                      AND (sa.jurisdiction_id IS NULL OR grievances.jurisdiction_id = sa.jurisdiction_id)
                  )
              )
        )
    );

DROP POLICY IF EXISTS grievances_officer_update ON app.grievances;
CREATE POLICY grievances_officer_update ON app.grievances
    FOR UPDATE TO authenticated
    USING (
        department_id IS NOT NULL
        AND EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
              AND (
                  grievances.assigned_officer_id = sa.user_id
                  OR (
                      sa.department_id IS NOT NULL
                      AND sa.department_id = grievances.department_id
                      AND (sa.role = 'admin'::text OR grievances.is_sensitive = false)
                      AND (sa.jurisdiction_id IS NULL OR grievances.jurisdiction_id = sa.jurisdiction_id)
                  )
              )
        )
    )
    WITH CHECK (
        department_id IS NOT NULL
        AND EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
              AND (
                  grievances.assigned_officer_id = sa.user_id
                  OR (sa.department_id IS NOT NULL AND sa.department_id = grievances.department_id)
              )
        )
    );

DROP POLICY IF EXISTS incident_links_staff_select ON app.incident_grievance_links;
CREATE POLICY incident_links_staff_select ON app.incident_grievance_links
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.incidents inc
            JOIN app.staff_assignments sa
              ON sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
             AND sa.department_id = inc.department_id
            WHERE inc.id = incident_grievance_links.incident_id
              AND (sa.jurisdiction_id IS NULL OR inc.jurisdiction_id IS NULL OR sa.jurisdiction_id = inc.jurisdiction_id)
        )
    );

DROP POLICY IF EXISTS incidents_staff_select ON app.incidents;
CREATE POLICY incidents_staff_select ON app.incidents
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
              AND sa.department_id = incidents.department_id
              AND (sa.jurisdiction_id IS NULL OR incidents.jurisdiction_id IS NULL OR sa.jurisdiction_id = incidents.jurisdiction_id)
        )
    );

DROP POLICY IF EXISTS notification_suppression_privileged_update ON app.notification_suppressions;
CREATE POLICY notification_suppression_privileged_update ON app.notification_suppressions
    FOR UPDATE TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
        )
    );

DROP POLICY IF EXISTS notification_suppression_privileged_write ON app.notification_suppressions;
CREATE POLICY notification_suppression_privileged_write ON app.notification_suppressions
    FOR INSERT TO authenticated
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
        )
    );

DROP POLICY IF EXISTS op_receipts_staff_insert ON app.operational_action_receipts;
CREATE POLICY op_receipts_staff_insert ON app.operational_action_receipts
    FOR INSERT TO authenticated
    WITH CHECK (
        actor_user_id = app.current_actor_id()
        AND EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
        )
    );

DROP POLICY IF EXISTS policy_decisions_staff_insert ON app.operational_policy_decisions;
CREATE POLICY policy_decisions_staff_insert ON app.operational_policy_decisions
    FOR INSERT TO authenticated
    WITH CHECK (
        actor_user_id = app.current_actor_id()
        AND EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
        )
    );

DROP POLICY IF EXISTS retention_execution_logs_staff ON app.retention_execution_logs;
CREATE POLICY retention_execution_logs_staff ON app.retention_execution_logs
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
        )
    )
    WITH CHECK (
        executed_by = app.current_actor_id()
        AND (
            app.is_platform_admin(app.current_actor_id())
            OR EXISTS (
                SELECT 1 FROM app.staff_assignments sa
                WHERE sa.user_id = app.current_actor_id()
                  AND sa.is_active = true
                  AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
            )
        )
    );

DROP POLICY IF EXISTS retention_holds_staff ON app.retention_holds;
CREATE POLICY retention_holds_staff ON app.retention_holds
    FOR ALL TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.department_id = g.department_id
             AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
             AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
            WHERE g.id = retention_holds.grievance_id
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.user_id = app.current_actor_id()
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.department_id = g.department_id
             AND (sa.jurisdiction_id IS NULL OR g.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
             AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
            WHERE g.id = retention_holds.grievance_id
        )
    );

DROP POLICY IF EXISTS v4_consultation_cycles_scoped_select ON app.v4_consultation_cycles;
CREATE POLICY v4_consultation_cycles_scoped_select ON app.v4_consultation_cycles
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = v4_consultation_cycles.grievance_id
              AND (
                  g.citizen_user_id = app.current_actor_id()
                  OR EXISTS (
                      SELECT 1 FROM app.staff_assignments sa
                      WHERE sa.user_id = app.current_actor_id()
                        AND sa.is_active = true
                        AND (sa.expires_at IS NULL OR sa.expires_at > now())
                        AND (
                            sa.role = 'admin'::text
                            OR (
                                sa.role = 'officer'::text
                                AND sa.department_id = g.department_id
                                AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
                            )
                        )
                  )
              )
        )
    );

DROP POLICY IF EXISTS v4_consultation_replies_scoped_select ON app.v4_consultation_replies;
CREATE POLICY v4_consultation_replies_scoped_select ON app.v4_consultation_replies
    FOR SELECT TO authenticated
    USING (
        owner_user_id = app.current_actor_id()
        OR EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'::text
              OR (
                  sa.role = 'officer'::text
                  AND sa.department_id = g.department_id
                  AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              )
            WHERE g.id = v4_consultation_replies.grievance_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_coverage_snapshots_staff_select ON app.v4_coverage_snapshots;
CREATE POLICY v4_coverage_snapshots_staff_select ON app.v4_coverage_snapshots
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.v4_consultation_cycles c
            JOIN app.grievances g ON g.id = c.grievance_id
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'::text
              OR (
                  sa.role = 'officer'::text
                  AND sa.department_id = g.department_id
                  AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              )
            WHERE c.cycle_id = v4_coverage_snapshots.cycle_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_decision_commits_staff_select ON app.v4_decision_commits;
CREATE POLICY v4_decision_commits_staff_select ON app.v4_decision_commits
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'::text
              OR (
                  sa.role = 'officer'::text
                  AND sa.department_id = g.department_id
                  AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              )
            WHERE g.id::text = v4_decision_commits.case_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_decision_packets_staff_select ON app.v4_decision_packets;
CREATE POLICY v4_decision_packets_staff_select ON app.v4_decision_packets
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'::text
              OR (
                  sa.role = 'officer'::text
                  AND sa.department_id = g.department_id
                  AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              )
            WHERE g.id::text = v4_decision_packets.case_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_digital_corrections_staff_select ON app.v4_digital_corrections;
CREATE POLICY v4_digital_corrections_staff_select ON app.v4_digital_corrections
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'::text
              OR (
                  sa.role = 'officer'::text
                  AND sa.department_id = g.department_id
                  AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              )
            WHERE g.id::text = v4_digital_corrections.case_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_dir_batches_staff_select ON app.v4_directory_import_batches;
CREATE POLICY v4_dir_batches_staff_select ON app.v4_directory_import_batches
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
        )
    );

DROP POLICY IF EXISTS v4_evidence_verif_scoped_select ON app.v4_evidence_verifications;
CREATE POLICY v4_evidence_verif_scoped_select ON app.v4_evidence_verifications
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = v4_evidence_verifications.case_id
              AND (
                  (v4_evidence_verifications.is_current = true AND g.citizen_user_id = app.current_actor_id())
                  OR EXISTS (
                      SELECT 1 FROM app.staff_assignments sa
                      WHERE sa.user_id = app.current_actor_id()
                        AND sa.is_active = true
                        AND (sa.expires_at IS NULL OR sa.expires_at > now())
                        AND (
                            sa.role = 'admin'::text
                            OR (
                                sa.role = 'officer'::text
                                AND sa.department_id = g.department_id
                                AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
                            )
                        )
                  )
              )
        )
    );

DROP POLICY IF EXISTS v4_review_entries_staff_select ON app.v4_independent_review_entries;
CREATE POLICY v4_review_entries_staff_select ON app.v4_independent_review_entries
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'::text
              OR (
                  sa.role = 'officer'::text
                  AND sa.department_id = g.department_id
                  AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              )
            WHERE g.id = v4_independent_review_entries.grievance_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_review_receipts_staff_select ON app.v4_independent_review_receipts;
CREATE POLICY v4_review_receipts_staff_select ON app.v4_independent_review_receipts
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.v4_independent_review_entries e
            JOIN app.grievances g ON g.id = e.grievance_id
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'::text
              OR (
                  sa.role = 'officer'::text
                  AND sa.department_id = g.department_id
                  AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              )
            WHERE e.packet_id = v4_independent_review_receipts.packet_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_notification_receipts_scoped_select ON app.v4_notification_receipts;
CREATE POLICY v4_notification_receipts_scoped_select ON app.v4_notification_receipts
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'::text
              OR (
                  sa.role = 'officer'::text
                  AND sa.department_id = g.department_id
                  AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              )
            WHERE g.id = v4_notification_receipts.grievance_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
        OR (visibility = 'citizen_owner'::text AND audience_key = app.current_actor_id()::text)
    );

DROP POLICY IF EXISTS v4_proof_derivatives_scoped_select ON app.v4_proof_derivatives;
CREATE POLICY v4_proof_derivatives_scoped_select ON app.v4_proof_derivatives
    FOR SELECT TO authenticated
    USING (
        (
            role_scope = ANY (ARRAY['officer'::text, 'admin'::text])
            AND EXISTS (
                SELECT 1 FROM app.grievances g
                JOIN app.staff_assignments sa
                  ON sa.role = 'admin'::text
                  OR (
                      sa.role = 'officer'::text
                      AND sa.department_id = g.department_id
                      AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
                  )
                WHERE g.id = v4_proof_derivatives.case_id
                  AND sa.user_id = app.current_actor_id()
                  AND sa.is_active = true
                  AND (sa.expires_at IS NULL OR sa.expires_at > now())
            )
        )
        OR (
            role_scope = 'citizen_owner'::text
            AND EXISTS (
                SELECT 1 FROM app.grievances g
                WHERE g.id = v4_proof_derivatives.case_id
                  AND g.citizen_user_id = app.current_actor_id()
            )
        )
    );

DROP POLICY IF EXISTS v4_proof_evidence_scoped_select ON app.v4_proof_evidence;
CREATE POLICY v4_proof_evidence_scoped_select ON app.v4_proof_evidence
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = v4_proof_evidence.case_id
              AND (
                  (v4_proof_evidence.upload_state = 'FINALIZED'::text AND g.citizen_user_id = app.current_actor_id())
                  OR EXISTS (
                      SELECT 1 FROM app.staff_assignments sa
                      WHERE sa.user_id = app.current_actor_id()
                        AND sa.is_active = true
                        AND (sa.expires_at IS NULL OR sa.expires_at > now())
                        AND (
                            sa.role = 'admin'::text
                            OR (
                                sa.role = 'officer'::text
                                AND sa.department_id = g.department_id
                                AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
                            )
                        )
                  )
              )
        )
    );

DROP POLICY IF EXISTS v4_proof_packages_scoped_select ON app.v4_proof_packages;
CREATE POLICY v4_proof_packages_scoped_select ON app.v4_proof_packages
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = v4_proof_packages.case_id
              AND (
                  g.citizen_user_id = app.current_actor_id()
                  OR EXISTS (
                      SELECT 1 FROM app.staff_assignments sa
                      WHERE sa.user_id = app.current_actor_id()
                        AND sa.is_active = true
                        AND (sa.expires_at IS NULL OR sa.expires_at > now())
                        AND (
                            sa.role = 'admin'::text
                            OR (
                                sa.role = 'officer'::text
                                AND sa.department_id = g.department_id
                                AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
                            )
                        )
                  )
              )
        )
    );

DROP POLICY IF EXISTS v4_reassignment_decisions_staff_select ON app.v4_reassignment_decisions;
CREATE POLICY v4_reassignment_decisions_staff_select ON app.v4_reassignment_decisions
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'::text
              OR (
                  sa.role = 'officer'::text
                  AND sa.department_id = g.department_id
                  AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              )
            WHERE g.id::text = v4_reassignment_decisions.case_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_recurrence_candidates_staff_select ON app.v4_recurrence_candidates;
CREATE POLICY v4_recurrence_candidates_staff_select ON app.v4_recurrence_candidates
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.v4_recurrence_watches w
            JOIN app.grievances g ON g.id = w.grievance_id
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'::text
              OR (
                  sa.role = 'officer'::text
                  AND sa.department_id = g.department_id
                  AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              )
            WHERE w.watch_id = v4_recurrence_candidates.watch_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_recurrence_watches_staff_select ON app.v4_recurrence_watches;
CREATE POLICY v4_recurrence_watches_staff_select ON app.v4_recurrence_watches
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'::text
              OR (
                  sa.role = 'officer'::text
                  AND sa.department_id = g.department_id
                  AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              )
            WHERE g.id = v4_recurrence_watches.grievance_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_reopen_receipts_staff_select ON app.v4_reopen_receipts;
CREATE POLICY v4_reopen_receipts_staff_select ON app.v4_reopen_receipts
    FOR SELECT TO authenticated
    USING (
        EXISTS (
            SELECT 1 FROM app.grievances g
            JOIN app.staff_assignments sa
              ON sa.role = 'admin'::text
              OR (
                  sa.role = 'officer'::text
                  AND sa.department_id = g.department_id
                  AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              )
            WHERE g.id::text = v4_reopen_receipts.case_id
              AND sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
        )
    );

DROP POLICY IF EXISTS v4_trace_exports_admin_select ON app.v4_sanitized_trace_exports;
CREATE POLICY v4_trace_exports_admin_select ON app.v4_sanitized_trace_exports
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role = 'admin'::text
        )
    );

DROP POLICY IF EXISTS v4_telemetry_samples_admin_select ON app.v4_telemetry_samples;
CREATE POLICY v4_telemetry_samples_admin_select ON app.v4_telemetry_samples
    FOR SELECT TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role = 'admin'::text
        )
    );

DROP POLICY IF EXISTS v4_threads_staff_select ON app.v4_workflow_threads;
CREATE POLICY v4_threads_staff_select ON app.v4_workflow_threads
    FOR SELECT TO authenticated
    USING (
        (
            grievance_id IS NOT NULL
            AND EXISTS (
                SELECT 1 FROM app.grievances g
                WHERE g.id = v4_workflow_threads.grievance_id
                  AND (
                      g.citizen_user_id = app.current_actor_id()
                      OR EXISTS (
                          SELECT 1 FROM app.staff_assignments sa
                          WHERE sa.user_id = app.current_actor_id()
                            AND sa.is_active = true
                            AND (sa.expires_at IS NULL OR sa.expires_at > now())
                            AND (
                                sa.role = 'admin'::text
                                OR (
                                    sa.role = 'officer'::text
                                    AND sa.department_id = g.department_id
                                    AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
                                )
                            )
                      )
                  )
            )
        )
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role = 'admin'::text
        )
    );

DROP POLICY IF EXISTS whatsapp_dispatches_supervisor_update ON app.whatsapp_dispatches;
DROP POLICY IF EXISTS whatsapp_dispatches_staff_update ON app.whatsapp_dispatches;
CREATE POLICY whatsapp_dispatches_staff_update ON app.whatsapp_dispatches
    FOR UPDATE TO authenticated
    USING (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
              AND sa.department_id = whatsapp_dispatches.department_id
        )
    )
    WITH CHECK (
        app.is_platform_admin(app.current_actor_id())
        OR EXISTS (
            SELECT 1 FROM app.staff_assignments sa
            WHERE sa.user_id = app.current_actor_id()
              AND sa.is_active = true
              AND (sa.expires_at IS NULL OR sa.expires_at > now())
              AND sa.role = ANY (ARRAY['officer'::text, 'admin'::text])
              AND sa.department_id = whatsapp_dispatches.department_id
        )
    );

DROP POLICY IF EXISTS wa_inbound_att_staff_select ON app.whatsapp_inbound_attachments;
CREATE POLICY wa_inbound_att_staff_select ON app.whatsapp_inbound_attachments
    FOR SELECT TO authenticated
    USING (
        grievance_id IS NOT NULL
        AND EXISTS (
            SELECT 1 FROM app.grievances g
            WHERE g.id = whatsapp_inbound_attachments.grievance_id
              AND EXISTS (
                  SELECT 1 FROM app.staff_assignments sa
                  WHERE sa.user_id = app.current_actor_id()
                    AND sa.is_active = true
                    AND (sa.expires_at IS NULL OR sa.expires_at > now())
                    AND (
                        sa.role = 'admin'::text
                        OR (
                            sa.role = 'officer'::text
                            AND sa.department_id = g.department_id
                            AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
                        )
                    )
              )
        )
    );

-- ============================================================================
-- 4. Update all 20 app.* RPCs/functions to support strictly officer/admin
-- ============================================================================

CREATE OR REPLACE FUNCTION app.activate_field_contact_document_version(p_version_id uuid)
 RETURNS TABLE(document_id uuid, version_id uuid, version_number integer, active_contacts integer, superseded_versions integer, flagged_tasks integer)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_actor uuid := app.current_actor_id();
    v_ver app.field_contact_document_versions%ROWTYPE;
    v_doc app.field_contact_documents%ROWTYPE;
    v_superseded integer := 0;
    v_active_cnt integer := 0;
    v_flagged integer := 0;
BEGIN
    IF v_actor IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim required.' USING ERRCODE = '42501';
    END IF;

    SELECT ver.* INTO v_ver
    FROM app.field_contact_document_versions ver
    WHERE ver.id = p_version_id
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Contact document version not found.' USING ERRCODE = 'P0002';
    END IF;

    SELECT doc.* INTO v_doc
    FROM app.field_contact_documents doc
    WHERE doc.id = v_ver.document_id
    FOR UPDATE;

    IF NOT app.is_platform_admin(v_actor)
       AND NOT EXISTS (
           SELECT 1 FROM app.staff_assignments sa
           WHERE sa.user_id = v_actor
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.role IN ('officer', 'admin')
             AND sa.department_id = v_ver.department_id
       ) THEN
        RAISE EXCEPTION 'Not authorized to activate contacts for this department.' USING ERRCODE = '42501';
    END IF;

    IF v_ver.status = 'rejected' THEN
        RAISE EXCEPTION 'Cannot activate a rejected document version.' USING ERRCODE = '22023';
    END IF;

    SELECT COUNT(*)::int INTO v_active_cnt
    FROM app.field_contacts fc
    WHERE fc.document_version_id = p_version_id
      AND (fc.email_valid = true OR fc.whatsapp_phone_valid = true);
    IF v_active_cnt = 0 THEN
        RAISE EXCEPTION 'Cannot activate version with zero valid email or WhatsApp contacts.' USING ERRCODE = '22023';
    END IF;

    UPDATE app.field_contact_document_versions ver
    SET status = 'superseded'
    WHERE ver.document_id = v_ver.document_id
      AND ver.status = 'active'
      AND ver.id <> p_version_id;
    GET DIAGNOSTICS v_superseded = ROW_COUNT;

    UPDATE app.field_contacts fc
    SET is_active = false
    WHERE fc.document_id = v_ver.document_id
      AND fc.is_active = true
      AND fc.document_version_id <> p_version_id;

    UPDATE app.field_contact_document_versions ver
    SET status = 'active',
        approved_by = v_actor,
        approved_at = now()
    WHERE ver.id = p_version_id;

    UPDATE app.field_contacts fc
    SET is_active = (fc.email_valid = true OR fc.whatsapp_phone_valid = true)
    WHERE fc.document_version_id = p_version_id;

    UPDATE app.field_contact_documents doc
    SET active_version_id = p_version_id,
        updated_at = now()
    WHERE doc.id = v_ver.document_id;

    UPDATE app.field_work_tasks t
    SET needs_recipient_review = true,
        updated_at = now()
    WHERE t.department_id = v_ver.department_id
      AND t.workflow_state IN ('WAITING_HUMAN_ACTION', 'WAITING_APPROVAL', 'BLOCKED')
      AND (
          (
              t.contact_email_snapshot IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM app.field_contacts fc
                  WHERE fc.department_id = v_ver.department_id
                    AND fc.is_active = true
                    AND fc.email IS NOT NULL
                    AND lower(fc.email) = lower(t.contact_email_snapshot)
              )
          )
          OR (
              t.contact_whatsapp_snapshot IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM app.field_contacts fc
                  WHERE fc.department_id = v_ver.department_id
                    AND fc.is_active = true
                    AND fc.whatsapp_phone IS NOT NULL
                    AND fc.whatsapp_phone = t.contact_whatsapp_snapshot
              )
          )
      );
    GET DIAGNOSTICS v_flagged = ROW_COUNT;

    RETURN QUERY SELECT
        v_doc.id, p_version_id, v_ver.version_number, v_active_cnt, v_superseded, v_flagged;
END;
$function$;

CREATE OR REPLACE FUNCTION app.admin_get_person_detail(p_user_id uuid)
 RETURNS TABLE(user_id uuid, display_name text, email text, user_type text, is_platform_admin boolean, staff_roles text[], department_id uuid, department_name text, jurisdiction_id uuid, jurisdiction_name text, assigned_departments text[], assignment_count integer, status text, assignment_id uuid, assignments_json jsonb, audit_history_json jsonb, created_at timestamp with time zone)
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_now timestamptz := now();
BEGIN
    IF NOT app.admin_is_active() THEN
        RAISE EXCEPTION 'Active platform administrator access required.'
            USING ERRCODE = '42501';
    END IF;

    RETURN QUERY
    WITH annotated_assignments AS (
        SELECT
            sa.id,
            sa.user_id,
            sa.role,
            sa.department_id,
            d.department_name,
            sa.jurisdiction_id,
            j.name AS jurisdiction_name,
            sa.is_active,
            sa.expires_at,
            sa.created_at,
            sa.updated_at,
            CASE
                WHEN sa.is_active = true AND (sa.expires_at IS NULL OR sa.expires_at > v_now)
                    THEN 'active'
                WHEN sa.is_active = true AND sa.expires_at IS NOT NULL AND sa.expires_at <= v_now
                    THEN 'expired'
                ELSE 'revoked'
            END AS effective_status
        FROM app.staff_assignments sa
        JOIN app.departments d ON d.id = sa.department_id
        LEFT JOIN app.jurisdictions j ON j.id = sa.jurisdiction_id
        WHERE sa.user_id = p_user_id
          AND sa.role IN ('officer', 'admin')
    ),
    agg AS (
        SELECT
            ARRAY_AGG(DISTINCT aa.role ORDER BY aa.role)
                FILTER (WHERE aa.effective_status = 'active') AS active_roles,
            ARRAY_AGG(DISTINCT aa.department_name ORDER BY aa.department_name)
                FILTER (WHERE aa.effective_status = 'active') AS active_departments,
            COUNT(*) FILTER (WHERE aa.effective_status = 'active')::int AS active_count,
            COUNT(*) FILTER (WHERE aa.effective_status = 'expired')::int AS expired_count,
            COUNT(*)::int AS total_assign_count,
            COALESCE(
                JSONB_AGG(
                    JSONB_BUILD_OBJECT(
                        'id', aa.id,
                        'role', aa.role,
                        'department_id', aa.department_id,
                        'department_name', aa.department_name,
                        'jurisdiction_id', aa.jurisdiction_id,
                        'jurisdiction_name', aa.jurisdiction_name,
                        'is_active', aa.is_active,
                        'expires_at', aa.expires_at,
                        'effective_status', aa.effective_status,
                        'created_at', aa.created_at,
                        'updated_at', aa.updated_at
                    )
                    ORDER BY
                        CASE aa.effective_status WHEN 'active' THEN 0 WHEN 'expired' THEN 1 ELSE 2 END,
                        CASE aa.role WHEN 'admin' THEN 0 ELSE 1 END,
                        aa.department_name ASC
                ),
                '[]'::jsonb
            ) AS assignments_json
        FROM annotated_assignments aa
    ),
    primary_assign AS (
        SELECT
            aa.id AS assignment_id,
            aa.department_id,
            aa.department_name,
            aa.jurisdiction_id,
            aa.jurisdiction_name
        FROM annotated_assignments aa
        ORDER BY
            CASE aa.effective_status WHEN 'active' THEN 0 WHEN 'expired' THEN 1 ELSE 2 END,
            CASE aa.role WHEN 'admin' THEN 0 ELSE 1 END,
            aa.updated_at DESC,
            aa.created_at DESC
        LIMIT 1
    ),
    hist AS (
        SELECT COALESCE(
            JSONB_AGG(
                JSONB_BUILD_OBJECT(
                    'id', spa.id,
                    'admin_user_id', spa.admin_user_id,
                    'assigned_role', spa.assigned_role,
                    'department_id', spa.department_id,
                    'action', spa.action,
                    'reason', spa.reason,
                    'created_at', spa.created_at
                )
                ORDER BY spa.created_at DESC
            ),
            '[]'::jsonb
        ) AS audit_history_json
        FROM (
            SELECT *
            FROM app.staff_provisioning_audit
            WHERE target_user_id = p_user_id
            ORDER BY created_at DESC
            LIMIT 50
        ) spa
    )
    SELECT
        u.id AS user_id,
        COALESCE(
            NULLIF(btrim(up.display_name), ''),
            split_part(COALESCE(u.email::text, ''), '@', 1),
            u.id::text
        ) AS display_name,
        COALESCE(u.email::text, '') AS email,
        CASE
            WHEN pa.user_id IS NOT NULL THEN 'Admin'
            WHEN COALESCE(a.total_assign_count, 0) > 0 THEN 'Officer'
            ELSE 'Citizen'
        END AS user_type,
        (pa.user_id IS NOT NULL) AS is_platform_admin,
        COALESCE(a.active_roles, ARRAY[]::text[]) AS staff_roles,
        pr.department_id,
        pr.department_name,
        pr.jurisdiction_id,
        pr.jurisdiction_name,
        COALESCE(a.active_departments, ARRAY[]::text[]) AS assigned_departments,
        COALESCE(a.active_count, 0) AS assignment_count,
        CASE
            WHEN u.email_confirmed_at IS NULL AND u.invited_at IS NOT NULL THEN 'Pending'
            WHEN COALESCE(a.active_count, 0) > 0 THEN 'Active'
            WHEN pa.user_id IS NOT NULL THEN 'Active'
            WHEN COALESCE(a.expired_count, 0) > 0 THEN 'Expired'
            WHEN COALESCE(a.total_assign_count, 0) > 0 THEN 'Inactive'
            ELSE 'Active'
        END AS status,
        pr.assignment_id,
        COALESCE(a.assignments_json, '[]'::jsonb) AS assignments_json,
        COALESCE(h.audit_history_json, '[]'::jsonb) AS audit_history_json,
        u.created_at
    FROM auth.users u
    LEFT JOIN app.user_profiles up ON up.id = u.id
    LEFT JOIN app.platform_admins pa ON pa.user_id = u.id AND pa.is_active = true
    LEFT JOIN agg a ON true
    LEFT JOIN primary_assign pr ON true
    LEFT JOIN hist h ON true
    WHERE u.id = p_user_id
    LIMIT 1;
END;
$function$;

CREATE OR REPLACE FUNCTION app.admin_get_user_by_id(p_user_id uuid)
 RETURNS TABLE(user_id uuid, display_name text, email text, user_type text, department_id uuid, department_name text, jurisdiction_id uuid, jurisdiction_name text, status text, assignment_id uuid, created_at timestamp with time zone)
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $function$
BEGIN
    IF NOT app.admin_is_active() THEN
        RAISE EXCEPTION 'Active platform administrator access required.'
            USING ERRCODE = '42501';
    END IF;

    RETURN QUERY
    WITH staff_row AS (
        SELECT DISTINCT ON (sa.user_id)
            sa.id AS assignment_id,
            sa.user_id,
            sa.role,
            sa.department_id,
            sa.jurisdiction_id,
            sa.is_active AS staff_active,
            sa.updated_at AS assignment_updated_at
        FROM app.staff_assignments sa
        WHERE sa.user_id = p_user_id
          AND sa.role IN ('officer', 'admin')
        ORDER BY
            sa.user_id,
            sa.is_active DESC,
            CASE sa.role WHEN 'admin' THEN 2 ELSE 1 END DESC,
            sa.updated_at DESC,
            sa.created_at DESC
    )
    SELECT
        u.id AS user_id,
        COALESCE(
            NULLIF(btrim(up.display_name), ''),
            split_part(COALESCE(u.email::text, ''), '@', 1),
            u.id::text
        ) AS display_name,
        COALESCE(u.email::text, '') AS email,
        CASE
            WHEN pa.user_id IS NOT NULL THEN 'Admin'
            WHEN sr.assignment_id IS NOT NULL THEN 'Officer'
            ELSE 'Citizen'
        END AS user_type,
        sr.department_id,
        d.department_name,
        sr.jurisdiction_id,
        j.name AS jurisdiction_name,
        CASE
            WHEN u.email_confirmed_at IS NULL AND u.invited_at IS NOT NULL THEN 'Pending'
            WHEN sr.assignment_id IS NOT NULL AND sr.staff_active = true THEN 'Active'
            WHEN sr.assignment_id IS NOT NULL AND sr.staff_active = false THEN 'Inactive'
            ELSE 'Active'
        END AS status,
        sr.assignment_id,
        u.created_at
    FROM auth.users u
    LEFT JOIN app.user_profiles up ON up.id = u.id
    LEFT JOIN app.platform_admins pa ON pa.user_id = u.id AND pa.is_active = true
    LEFT JOIN staff_row sr ON sr.user_id = u.id
    LEFT JOIN app.departments d ON d.id = sr.department_id
    LEFT JOIN app.jurisdictions j ON j.id = sr.jurisdiction_id
    WHERE u.id = p_user_id
    LIMIT 1;
END;
$function$;

CREATE OR REPLACE FUNCTION app.admin_get_user_summary_v2()
 RETURNS TABLE(total_users bigint, total_staff bigint, active_staff bigint, total_officers bigint, active_officers bigint, platform_admins bigint, pending_invites bigint, unstaffed_scopes bigint)
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $function$
BEGIN
    IF NOT app.admin_is_active() THEN
        RAISE EXCEPTION 'Active platform administrator access required.'
            USING ERRCODE = '42501';
    END IF;

    RETURN QUERY
    SELECT
        (SELECT COUNT(*) FROM auth.users)::bigint AS total_users,
        (SELECT COUNT(DISTINCT sa.user_id)
         FROM app.staff_assignments sa
         WHERE sa.role IN ('officer', 'admin'))::bigint AS total_staff,
        (SELECT COUNT(DISTINCT sa.user_id)
         FROM app.staff_assignments sa
         WHERE sa.role IN ('officer', 'admin')
           AND sa.is_active = true
           AND (sa.expires_at IS NULL OR sa.expires_at > now()))::bigint AS active_staff,
        (SELECT COUNT(DISTINCT sa.user_id)
         FROM app.staff_assignments sa
         WHERE sa.role = 'officer')::bigint AS total_officers,
        (SELECT COUNT(DISTINCT sa.user_id)
         FROM app.staff_assignments sa
         WHERE sa.role = 'officer'
           AND sa.is_active = true
           AND (sa.expires_at IS NULL OR sa.expires_at > now()))::bigint AS active_officers,
        (SELECT COUNT(*)
         FROM app.platform_admins pa
         WHERE pa.is_active = true)::bigint AS platform_admins,
        (SELECT COUNT(*)
         FROM auth.users u
         WHERE u.email_confirmed_at IS NULL AND u.invited_at IS NOT NULL)::bigint AS pending_invites,
        (SELECT COUNT(*)
         FROM app.department_jurisdictions dj
         WHERE NOT EXISTS (
             SELECT 1
             FROM app.staff_assignments sa
             WHERE sa.department_id = dj.department_id
               AND sa.is_active = true
               AND (sa.expires_at IS NULL OR sa.expires_at > now())
               AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = dj.jurisdiction_id)
         ))::bigint AS unstaffed_scopes;
END;
$function$;

CREATE OR REPLACE FUNCTION app.admin_list_people(p_user_type text DEFAULT 'staff'::text, p_staff_status text DEFAULT 'all'::text, p_department_id uuid DEFAULT NULL::uuid, p_jurisdiction_id uuid DEFAULT NULL::uuid, p_search text DEFAULT NULL::text, p_limit integer DEFAULT 20, p_offset integer DEFAULT 0)
 RETURNS TABLE(user_id uuid, display_name text, email text, user_type text, is_platform_admin boolean, staff_roles text[], department_id uuid, department_name text, jurisdiction_id uuid, jurisdiction_name text, assigned_departments text[], assignment_count integer, status text, assignment_id uuid, assignments_json jsonb, created_at timestamp with time zone, total_count bigint)
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_search text := NULLIF(btrim(p_search), '');
    v_limit int := GREATEST(1, LEAST(COALESCE(p_limit, 20), 100));
    v_offset int := GREATEST(0, COALESCE(p_offset, 0));
    v_now timestamptz := now();
BEGIN
    IF NOT app.admin_is_active() THEN
        RAISE EXCEPTION 'Active platform administrator access required.'
            USING ERRCODE = '42501';
    END IF;

    RETURN QUERY
    WITH annotated_assignments AS (
        SELECT
            sa.id,
            sa.user_id,
            sa.role,
            sa.department_id,
            d.department_name,
            sa.jurisdiction_id,
            j.name AS jurisdiction_name,
            sa.is_active,
            sa.expires_at,
            sa.created_at,
            sa.updated_at,
            CASE
                WHEN sa.is_active = true AND (sa.expires_at IS NULL OR sa.expires_at > v_now)
                    THEN 'active'
                WHEN sa.is_active = true AND sa.expires_at IS NOT NULL AND sa.expires_at <= v_now
                    THEN 'expired'
                ELSE 'revoked'
            END AS effective_status
        FROM app.staff_assignments sa
        JOIN app.departments d ON d.id = sa.department_id
        LEFT JOIN app.jurisdictions j ON j.id = sa.jurisdiction_id
        WHERE sa.role IN ('officer', 'admin')
    ),
    per_user_agg AS (
        SELECT
            aa.user_id,
            ARRAY_AGG(DISTINCT aa.role ORDER BY aa.role)
                FILTER (WHERE aa.effective_status = 'active') AS active_roles,
            ARRAY_AGG(DISTINCT aa.department_name ORDER BY aa.department_name)
                FILTER (WHERE aa.effective_status = 'active') AS active_departments,
            COUNT(*) FILTER (WHERE aa.effective_status = 'active')::int AS active_count,
            COUNT(*) FILTER (WHERE aa.effective_status = 'expired')::int AS expired_count,
            COUNT(*)::int AS total_assign_count,
            COALESCE(
                JSONB_AGG(
                    JSONB_BUILD_OBJECT(
                        'id', aa.id,
                        'role', aa.role,
                        'department_id', aa.department_id,
                        'department_name', aa.department_name,
                        'jurisdiction_id', aa.jurisdiction_id,
                        'jurisdiction_name', aa.jurisdiction_name,
                        'is_active', aa.is_active,
                        'expires_at', aa.expires_at,
                        'effective_status', aa.effective_status,
                        'created_at', aa.created_at,
                        'updated_at', aa.updated_at
                    )
                    ORDER BY
                        CASE aa.effective_status WHEN 'active' THEN 0 WHEN 'expired' THEN 1 ELSE 2 END,
                        CASE aa.role WHEN 'admin' THEN 0 ELSE 1 END,
                        aa.department_name ASC
                ),
                '[]'::jsonb
            ) AS assignments_json
        FROM annotated_assignments aa
        GROUP BY aa.user_id
    ),
    primary_assign AS (
        SELECT DISTINCT ON (aa.user_id)
            aa.user_id,
            aa.id AS assignment_id,
            aa.department_id,
            aa.department_name,
            aa.jurisdiction_id,
            aa.jurisdiction_name
        FROM annotated_assignments aa
        ORDER BY
            aa.user_id,
            CASE aa.effective_status WHEN 'active' THEN 0 WHEN 'expired' THEN 1 ELSE 2 END,
            CASE aa.role WHEN 'admin' THEN 0 ELSE 1 END,
            aa.updated_at DESC,
            aa.created_at DESC
    ),
    joined AS (
        SELECT
            u.id AS user_id,
            COALESCE(
                NULLIF(btrim(up.display_name), ''),
                split_part(COALESCE(u.email::text, ''), '@', 1),
                u.id::text
            ) AS display_name,
            COALESCE(u.email::text, '') AS email,
            (pa.user_id IS NOT NULL) AS is_platform_admin,
            COALESCE(agg.active_roles, ARRAY[]::text[]) AS staff_roles,
            CASE
                WHEN pa.user_id IS NOT NULL THEN 'Admin'
                WHEN COALESCE(agg.total_assign_count, 0) > 0 THEN 'Officer'
                ELSE 'Citizen'
            END AS user_type,
            pr.department_id,
            pr.department_name,
            pr.jurisdiction_id,
            pr.jurisdiction_name,
            COALESCE(agg.active_departments, ARRAY[]::text[]) AS assigned_departments,
            COALESCE(agg.active_count, 0) AS assignment_count,
            CASE
                WHEN u.email_confirmed_at IS NULL AND u.invited_at IS NOT NULL THEN 'Pending'
                WHEN COALESCE(agg.active_count, 0) > 0 THEN 'Active'
                WHEN pa.user_id IS NOT NULL THEN 'Active'
                WHEN COALESCE(agg.expired_count, 0) > 0 THEN 'Expired'
                WHEN COALESCE(agg.total_assign_count, 0) > 0 THEN 'Inactive'
                ELSE 'Active'
            END AS status,
            pr.assignment_id,
            COALESCE(agg.assignments_json, '[]'::jsonb) AS assignments_json,
            u.created_at,
            COALESCE(agg.total_assign_count, 0) AS total_assign_count
        FROM auth.users u
        LEFT JOIN app.user_profiles up ON up.id = u.id
        LEFT JOIN app.platform_admins pa ON pa.user_id = u.id AND pa.is_active = true
        LEFT JOIN per_user_agg agg ON agg.user_id = u.id
        LEFT JOIN primary_assign pr ON pr.user_id = u.id
    ),
    filtered AS (
        SELECT j.*
        FROM joined j
        WHERE (
            p_user_type = 'all'
            OR (p_user_type = 'staff' AND (j.total_assign_count > 0 OR j.is_platform_admin))
            OR (p_user_type = 'citizen' AND NOT j.is_platform_admin AND j.total_assign_count = 0)
            OR (p_user_type = 'officer' AND (
                'officer' = ANY(j.staff_roles)
                OR EXISTS (
                    SELECT 1 FROM annotated_assignments ax
                    WHERE ax.user_id = j.user_id AND ax.role = 'officer'
                )
            ))
            OR (p_user_type = 'dept_admin' AND (
                'admin' = ANY(j.staff_roles)
                OR EXISTS (
                    SELECT 1 FROM annotated_assignments ax
                    WHERE ax.user_id = j.user_id AND ax.role = 'admin'
                )
            ))
            OR (p_user_type = 'admin' AND j.is_platform_admin)
        )
        AND (
            p_staff_status = 'all'
            OR (p_staff_status = 'active' AND j.status = 'Active')
            OR (p_staff_status = 'expired' AND j.status = 'Expired')
            OR (p_staff_status = 'inactive' AND j.status = 'Inactive')
            OR (p_staff_status = 'pending' AND j.status = 'Pending')
        )
        AND (
            (p_department_id IS NULL AND p_jurisdiction_id IS NULL)
            OR EXISTS (
                SELECT 1
                FROM annotated_assignments ax
                WHERE ax.user_id = j.user_id
                  AND (p_department_id IS NULL OR ax.department_id = p_department_id)
                  AND (
                      p_jurisdiction_id IS NULL
                      OR ax.jurisdiction_id = p_jurisdiction_id
                      OR ax.jurisdiction_id IS NULL
                  )
            )
        )
        AND (
            v_search IS NULL
            OR j.display_name ILIKE '%' || v_search || '%'
            OR j.email ILIKE '%' || v_search || '%'
        )
    )
    SELECT
        f.user_id,
        f.display_name,
        f.email,
        f.user_type,
        f.is_platform_admin,
        f.staff_roles,
        f.department_id,
        f.department_name,
        f.jurisdiction_id,
        f.jurisdiction_name,
        f.assigned_departments,
        f.assignment_count,
        f.status,
        f.assignment_id,
        f.assignments_json,
        f.created_at,
        COUNT(*) OVER() AS total_count
    FROM filtered f
    ORDER BY f.created_at DESC, f.email ASC
    LIMIT v_limit
    OFFSET v_offset;
END;
$function$;

CREATE OR REPLACE FUNCTION app.admin_provision_staff_role(p_target_user_id uuid, p_department_id uuid, p_jurisdiction_id uuid, p_role text, p_action text, p_expires_at timestamp with time zone)
 RETURNS uuid
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_actor_id uuid;
    v_is_plat_admin boolean;
    v_dept_code text;
    v_juris_code text;
    v_assignment_id uuid;
    v_target_rank int;
    v_max_rank int;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated administrator required.'
            USING ERRCODE = '42501';
    END IF;

    IF p_target_user_id IS NULL THEN
        RAISE EXCEPTION 'target_user_id is required.' USING ERRCODE = '22023';
    END IF;

    IF p_expires_at IS NOT NULL AND p_expires_at <= now() THEN
        RAISE EXCEPTION 'Expiration timestamp must be in the future.'
            USING ERRCODE = '22023';
    END IF;

    IF p_role NOT IN ('officer', 'admin') THEN
        RAISE EXCEPTION 'Invalid staff role: %', p_role USING ERRCODE = '22023';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM auth.users WHERE id = p_target_user_id) THEN
        RAISE EXCEPTION 'Target user does not exist.' USING ERRCODE = 'P0002';
    END IF;

    SELECT source_department_id INTO v_dept_code
    FROM app.departments
    WHERE id = p_department_id;
    IF v_dept_code IS NULL THEN
        RAISE EXCEPTION 'Unknown department_id: %', p_department_id USING ERRCODE = '22023';
    END IF;

    IF p_jurisdiction_id IS NOT NULL THEN
        SELECT j.jurisdiction_code INTO v_juris_code
        FROM app.jurisdictions j
        JOIN app.department_jurisdictions dj
          ON dj.jurisdiction_id = j.id
         AND dj.department_id = p_department_id
        WHERE j.id = p_jurisdiction_id;
        IF v_juris_code IS NULL THEN
            RAISE EXCEPTION 'Jurisdiction is not mapped to the target department.'
                USING ERRCODE = '22023';
        END IF;
    END IF;

    v_target_rank := CASE p_role
        WHEN 'officer' THEN 1
        WHEN 'admin' THEN 2
        ELSE 0
    END;

    PERFORM 1
    FROM app.staff_assignments sa
    WHERE sa.user_id = p_target_user_id
      AND sa.department_id = p_department_id
      AND sa.is_active = true
    FOR UPDATE;

    SELECT COALESCE(MAX(
        CASE sa.role
            WHEN 'officer' THEN 1
            WHEN 'admin' THEN 2
            ELSE 0
        END
    ), 0) INTO v_max_rank
    FROM app.staff_assignments sa
    WHERE sa.user_id = p_target_user_id
      AND sa.department_id = p_department_id
      AND sa.is_active = true
      AND (sa.expires_at IS NULL OR sa.expires_at > now());

    IF p_action = 'PROMOTE' THEN
        IF v_max_rank = 0 OR v_max_rank >= v_target_rank THEN
            RAISE EXCEPTION 'PROMOTE requires an existing active unexpired lower-tier assignment in the target department.'
                USING ERRCODE = '22023';
        END IF;

        UPDATE app.staff_assignments
        SET is_active = false,
            updated_at = now()
        WHERE user_id = p_target_user_id
          AND department_id = p_department_id
          AND is_active = true
          AND (
              (expires_at IS NOT NULL AND expires_at <= now())
              OR (
                  CASE role
                      WHEN 'officer' THEN 1
                      WHEN 'admin' THEN 2
                      ELSE 0
                  END
              ) < v_target_rank
          );

    ELSIF p_action = 'DEMOTE' THEN
        IF v_max_rank <= v_target_rank THEN
            RAISE EXCEPTION 'DEMOTE requires an existing active unexpired higher-tier assignment in the target department.'
                USING ERRCODE = '22023';
        END IF;

        UPDATE app.staff_assignments
        SET is_active = false,
            updated_at = now()
        WHERE user_id = p_target_user_id
          AND department_id = p_department_id
          AND is_active = true
          AND (
              (expires_at IS NOT NULL AND expires_at <= now())
              OR (
                  CASE role
                      WHEN 'officer' THEN 1
                      WHEN 'admin' THEN 2
                      ELSE 0
                  END
              ) > v_target_rank
          );

        SELECT sa.id INTO v_assignment_id
        FROM app.staff_assignments sa
        WHERE sa.user_id = p_target_user_id
          AND sa.department_id = p_department_id
          AND sa.role = p_role
          AND sa.is_active = true
          AND (sa.expires_at IS NULL OR sa.expires_at > now())
          AND sa.jurisdiction_id IS NOT DISTINCT FROM p_jurisdiction_id
        LIMIT 1;
        IF v_assignment_id IS NOT NULL THEN
            UPDATE app.staff_assignments
            SET expires_at = p_expires_at,
                updated_at = now()
            WHERE id = v_assignment_id;
            RETURN v_assignment_id;
        END IF;
    END IF;

    UPDATE app.staff_assignments
    SET is_active = false,
        updated_at = now()
    WHERE user_id = p_target_user_id
      AND department_id = p_department_id
      AND role = p_role
      AND jurisdiction_id IS NOT DISTINCT FROM p_jurisdiction_id
      AND is_active = true
      AND expires_at IS NOT NULL
      AND expires_at <= now();

    v_assignment_id := app.provision_staff_assignment(
        p_target_user_id,
        v_dept_code,
        v_juris_code,
        p_role,
        v_actor_id
    );

    IF p_expires_at IS NOT NULL THEN
        UPDATE app.staff_assignments
        SET expires_at = p_expires_at,
            updated_at = now()
        WHERE id = v_assignment_id;
    END IF;

    RETURN v_assignment_id;
END;
$function$;

CREATE OR REPLACE FUNCTION app.append_audit_event(p_grievance_id uuid, p_actor_kind text, p_action text, p_target_table text, p_target_id text, p_policy_version text DEFAULT NULL::text, p_outcome text DEFAULT 'SUCCEEDED'::text, p_safe_metadata jsonb DEFAULT '{}'::jsonb)
 RETURNS uuid
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_actor_id uuid;
    v_event_id uuid;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required for audit events.'
            USING ERRCODE = '42501';
    END IF;

    IF p_actor_kind NOT IN ('citizen', 'officer', 'admin', 'agent', 'system') THEN
        RAISE EXCEPTION 'Invalid actor_kind: %', p_actor_kind
            USING ERRCODE = '22023';
    END IF;

    IF p_actor_kind = 'officer' AND NOT EXISTS (
        SELECT 1 FROM app.staff_assignments sa
        WHERE sa.user_id = v_actor_id AND sa.is_active = true AND sa.role IN ('officer', 'admin')
    ) THEN
        RAISE EXCEPTION 'Caller is not authorized for officer audit attribution.'
            USING ERRCODE = '42501';
    END IF;

    IF p_actor_kind = 'admin' AND NOT app.is_platform_admin(v_actor_id) AND NOT EXISTS (
        SELECT 1 FROM app.staff_assignments sa
        WHERE sa.user_id = v_actor_id AND sa.is_active = true AND sa.role = 'admin'
    ) THEN
        RAISE EXCEPTION 'Caller is not authorized for admin audit attribution.'
            USING ERRCODE = '42501';
    END IF;

    IF p_grievance_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM app.grievances g
        WHERE g.id = p_grievance_id
          AND (
              g.citizen_user_id = v_actor_id
              OR g.assigned_officer_id = v_actor_id
              OR app.is_platform_admin(v_actor_id)
              OR EXISTS (
                  SELECT 1 FROM app.staff_assignments sa
                  WHERE sa.user_id = v_actor_id
                    AND sa.is_active = true
                    AND sa.department_id = g.department_id
                    AND (sa.jurisdiction_id IS NULL OR sa.jurisdiction_id = g.jurisdiction_id)
              )
          )
    ) THEN
        RAISE EXCEPTION 'Target grievance is outside caller audit scope.'
            USING ERRCODE = '42501';
    END IF;

    INSERT INTO app.audit_events (
        grievance_id, actor_user_id, actor_kind, action,
        target_table, target_id, policy_version, outcome, safe_metadata
    )
    VALUES (
        p_grievance_id, v_actor_id, p_actor_kind, p_action,
        p_target_table, p_target_id, p_policy_version, p_outcome,
        COALESCE(p_safe_metadata, '{}'::jsonb)
    )
    RETURNING id INTO v_event_id;

    RETURN v_event_id;
END;
$function$;

CREATE OR REPLACE FUNCTION app.apply_grievance_routing_review(p_ref_or_id text, p_action text, p_category_id text, p_jurisdiction_id uuid, p_priority text, p_review_note text, p_expected_version integer DEFAULT NULL::integer)
 RETURNS TABLE(grievance_id uuid, tracking_ref text, category_id text, department_id uuid, jurisdiction_id uuid, priority text, is_sensitive boolean, identity_hiding boolean, status text, version integer, dispatch_status text, work_item_id uuid)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_actor_id uuid;
    v_g app.grievances%ROWTYPE;
    v_cat app.category_master%ROWTYPE;
    v_jur app.jurisdictions%ROWTYPE;
    v_role text;
    v_latest_triage app.grievance_triage_runs%ROWTYPE;
    v_disp RECORD;
    v_corr_id uuid := gen_random_uuid();
    v_wf_run_id uuid;
    v_final_cat_id text;
    v_final_jur_id uuid;
    v_final_priority text;
    v_updated app.grievances%ROWTYPE;
    v_dept_jur_restricted boolean;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.' USING ERRCODE = '42501';
    END IF;

    IF p_action NOT IN ('confirm', 'correct') THEN
        RAISE EXCEPTION 'Invalid routing action: %', p_action USING ERRCODE = '22023';
    END IF;

    BEGIN
        SELECT * INTO v_g FROM app.grievances g WHERE g.id = p_ref_or_id::uuid FOR UPDATE;
    EXCEPTION WHEN invalid_text_representation THEN
        SELECT * INTO v_g FROM app.grievances g WHERE upper(g.tracking_ref) = upper(trim(p_ref_or_id)) FOR UPDATE;
    END;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Grievance not found.' USING ERRCODE = 'P0002';
    END IF;

    IF p_expected_version IS NOT NULL AND v_g.version <> p_expected_version THEN
        RAISE EXCEPTION 'Version conflict: expected %, current is %.', p_expected_version, v_g.version
            USING ERRCODE = '40001';
    END IF;

    IF NOT app.is_platform_admin(v_actor_id) THEN
        SELECT sa.role INTO v_role
        FROM app.staff_assignments sa
        WHERE sa.user_id = v_actor_id
          AND sa.is_active = true
          AND sa.role IN ('officer', 'admin')
          AND sa.department_id = v_g.department_id
          AND (sa.jurisdiction_id IS NULL OR v_g.jurisdiction_id IS NULL OR sa.jurisdiction_id = v_g.jurisdiction_id)
        ORDER BY CASE sa.role WHEN 'admin' THEN 2 ELSE 1 END DESC
        LIMIT 1;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Not authorized to review routing for this grievance.' USING ERRCODE = '42501';
        END IF;

        IF v_g.is_sensitive AND v_role <> 'admin' AND v_g.assigned_officer_id IS DISTINCT FROM v_actor_id THEN
            RAISE EXCEPTION 'Sensitive grievances can only be re-routed by assigned officer or admin.'
                USING ERRCODE = '42501';
        END IF;
    ELSE
        v_role := 'admin';
    END IF;

    v_final_cat_id := COALESCE(NULLIF(trim(p_category_id), ''), v_g.category_id);
    v_final_jur_id := COALESCE(p_jurisdiction_id, v_g.jurisdiction_id);

    SELECT * INTO v_cat FROM app.category_master WHERE category_id = v_final_cat_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Unknown category_id: %', v_final_cat_id USING ERRCODE = '22023';
    END IF;

    IF v_final_jur_id IS NOT NULL THEN
        SELECT * INTO v_jur FROM app.jurisdictions WHERE id = v_final_jur_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Unknown jurisdiction_id: %', v_final_jur_id USING ERRCODE = '22023';
        END IF;
        SELECT EXISTS (
            SELECT 1 FROM app.department_jurisdictions dj WHERE dj.department_id = v_cat.responsible_department_id
        ) INTO v_dept_jur_restricted;
        IF v_dept_jur_restricted AND NOT EXISTS (
            SELECT 1 FROM app.department_jurisdictions dj
            WHERE dj.department_id = v_cat.responsible_department_id
              AND dj.jurisdiction_id = v_final_jur_id
        ) THEN
            RAISE EXCEPTION 'Jurisdiction % does not cover department %.', v_jur.jurisdiction_code, v_cat.source_department_id
                USING ERRCODE = '22023';
        END IF;
    END IF;

    v_final_priority := COALESCE(NULLIF(trim(p_priority), ''), v_g.priority);
    IF v_final_priority NOT IN ('CRITICAL', 'HIGH', 'MEDIUM', 'LOW') THEN
        RAISE EXCEPTION 'Invalid priority: %', v_final_priority USING ERRCODE = '22023';
    END IF;

    UPDATE app.grievances
    SET category_id = v_final_cat_id,
        jurisdiction_id = v_final_jur_id,
        priority = v_final_priority,
        version = version + 1,
        updated_at = now()
    WHERE id = v_g.id
    RETURNING * INTO v_updated;

    IF v_updated.category_id IS DISTINCT FROM v_g.category_id OR v_updated.department_id IS DISTINCT FROM v_g.department_id THEN
        INSERT INTO app.grievance_status_history (
            grievance_id, from_status, to_status, changed_by_user_id, actor_kind, reason_code, safe_note
        )
        VALUES (
            v_updated.id,
            v_g.status,
            v_updated.status,
            v_actor_id,
            CASE WHEN v_role = 'admin' THEN 'admin' ELSE 'officer' END,
            CASE WHEN p_action = 'confirm' THEN 'ROUTING_CONFIRMED' ELSE 'ROUTING_CORRECTED' END,
            left(trim(p_review_note), 300)
        );
    END IF;

    INSERT INTO app.policy_decisions (
        grievance_id, category_id, policy_version,
        sensitive, identity_hiding, auto_resolution_allowed,
        requires_human_review, decision_outcome, decided_by_kind, decided_by_user_id, reason_code
    )
    VALUES (
        v_updated.id,
        v_updated.category_id,
        'CATEGORY_MASTER_V1',
        v_updated.is_sensitive,
        v_updated.identity_hiding,
        v_updated.auto_resolution_allowed,
        false,
        CASE WHEN p_action = 'confirm' THEN 'STAFF_CONFIRMED_ROUTING' ELSE 'STAFF_CORRECTED_ROUTING' END,
        CASE WHEN v_role = 'admin' THEN 'admin' ELSE 'officer' END,
        v_actor_id,
        CASE WHEN p_action = 'confirm' THEN 'ROUTING_CONFIRMED' ELSE 'ROUTING_CORRECTED' END
    );

    SELECT * INTO v_latest_triage
    FROM app.grievance_triage_runs tr
    WHERE tr.grievance_id = v_updated.id
    ORDER BY tr.created_at DESC
    LIMIT 1;

    IF v_latest_triage.id IS NOT NULL THEN
        v_wf_run_id := v_latest_triage.workflow_run_id;
    ELSE
        INSERT INTO app.workflow_runs (
            grievance_id, workflow_name, status, correlation_id, started_at
        )
        VALUES (v_updated.id, 'grievance_manual_routing_review', 'RUNNING', v_corr_id, now())
        RETURNING id INTO v_wf_run_id;
    END IF;

    SELECT * INTO v_disp
    FROM app.dispatch_grievance_to_department_employee_in_tx(
        v_updated.id,
        v_latest_triage.id,
        v_updated.department_id,
        v_wf_run_id,
        v_corr_id,
        v_actor_id
    );

    IF v_latest_triage.id IS NOT NULL THEN
        UPDATE app.grievance_triage_runs
        SET human_review_status = CASE WHEN p_action = 'confirm' THEN 'CONFIRMED' ELSE 'CORRECTED' END,
            requires_human_review = (v_disp.dispatch_status <> 'DISPATCHED_TO_EMPLOYEE'),
            dispatch_status = v_disp.dispatch_status,
            target_department_agent_id = v_disp.target_agent_id,
            target_agent_revision_id = v_disp.target_revision_id,
            dispatched_work_item_id = v_disp.work_item_id,
            reviewed_by_user_id = v_actor_id,
            reviewed_at = now(),
            review_note = left(trim(p_review_note), 500)
        WHERE id = v_latest_triage.id;
    END IF;

    PERFORM app.append_audit_event(
        v_updated.id,
        CASE WHEN v_role = 'admin' THEN 'admin' ELSE 'officer' END,
        'grievance.routing_reviewed',
        'app.grievances',
        v_updated.id::text,
        'CATEGORY_MASTER_V1',
        'SUCCEEDED',
        jsonb_build_object(
            'action', p_action,
            'category_id', v_updated.category_id,
            'department_id', v_updated.department_id,
            'jurisdiction_id', v_updated.jurisdiction_id,
            'dispatch_status', COALESCE(v_disp.dispatch_status, 'NOT_ELIGIBLE')
        )
    );

    RETURN QUERY SELECT
        v_updated.id,
        v_updated.tracking_ref,
        v_updated.category_id,
        v_updated.department_id,
        v_updated.jurisdiction_id,
        v_updated.priority,
        v_updated.is_sensitive,
        v_updated.identity_hiding,
        v_updated.status,
        v_updated.version,
        COALESCE(v_disp.dispatch_status, 'NOT_ELIGIBLE'::text),
        v_disp.work_item_id;
END;
$function$;

CREATE OR REPLACE FUNCTION app.claim_department_work_item_run(p_work_item_id uuid, p_idempotency_key text)
 RETURNS TABLE(claimed boolean, block_reason text, work_item_id uuid, grievance_id uuid, department_id uuid, employee_run_id uuid, department_agent_id uuid, published_revision_id uuid, published_revision_number integer, workflow_run_id uuid, workflow_job_id uuid, correlation_id uuid, config_snapshot jsonb)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_actor_id uuid;
    v_wi app.department_ai_work_items%ROWTYPE;
    v_g app.grievances%ROWTYPE;
    v_agent app.department_agents%ROWTYPE;
    v_rev app.department_agent_revisions%ROWTYPE;
    v_wf_run app.workflow_runs%ROWTYPE;
    v_existing_run app.department_ai_runs%ROWTYPE;
    v_run_id uuid;
    v_corr_id uuid;
    v_provider text;
    v_model text;
    v_can_resume boolean := false;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.' USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_wi FROM app.department_ai_work_items wi WHERE wi.id = p_work_item_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Work item % not found.', p_work_item_id USING ERRCODE = 'P0002';
    END IF;

    SELECT * INTO v_g FROM app.grievances g WHERE g.id = v_wi.grievance_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Underlying grievance not found.' USING ERRCODE = 'P0002';
    END IF;

    IF v_g.citizen_user_id <> v_actor_id
       AND NOT app.is_platform_admin(v_actor_id)
       AND NOT EXISTS (
           SELECT 1 FROM app.staff_assignments sa
           WHERE sa.user_id = v_actor_id
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.role IN ('officer', 'admin')
             AND sa.department_id = v_wi.department_id
             AND (sa.jurisdiction_id IS NULL OR v_g.jurisdiction_id IS NULL OR sa.jurisdiction_id = v_g.jurisdiction_id)
       )
       AND NOT (
           v_g.is_sensitive = false
           AND v_g.identity_hiding = false
           AND EXISTS (
               SELECT 1
               FROM app.ai_task_assignments a
               JOIN app.staff_assignments sa
                 ON sa.user_id = v_actor_id
                AND sa.is_active = true
                AND (sa.expires_at IS NULL OR sa.expires_at > now())
                AND sa.role IN ('officer', 'admin')
                AND sa.department_id = a.requester_department_id
               WHERE a.work_item_id = v_wi.id
                 AND a.requester_user_id = v_actor_id
           )
       ) THEN
        RAISE EXCEPTION 'Not authorized to execute work item for this department.' USING ERRCODE = '42501';
    END IF;

    IF v_wi.employee_run_id IS NOT NULL THEN
        SELECT * INTO v_existing_run
        FROM app.department_ai_runs r
        WHERE r.id = v_wi.employee_run_id
        FOR UPDATE;
        IF FOUND THEN
            v_can_resume := (
                v_wi.status = 'QUEUED_FOR_EMPLOYEE'
                AND v_existing_run.status = 'waiting_for_input'
                AND COALESCE((v_existing_run.checkpoint_state->>'has_remaining_steps')::boolean, false) = true
            );
            IF NOT v_can_resume AND v_existing_run.status IN ('completed', 'running', 'waiting_for_input') THEN
                SELECT * INTO v_rev FROM app.department_agent_revisions rev WHERE rev.id = v_existing_run.published_revision_id;
                RETURN QUERY SELECT
                    false,
                    'Work item already bound to existing run (' || v_existing_run.status || ').',
                    v_wi.id,
                    v_wi.grievance_id,
                    v_wi.department_id,
                    v_existing_run.id,
                    v_existing_run.department_agent_id,
                    v_existing_run.published_revision_id,
                    v_existing_run.published_revision_number,
                    v_existing_run.workflow_run_id,
                    v_wi.workflow_job_id,
                    v_existing_run.correlation_id,
                    COALESCE(v_rev.config_snapshot, '{}'::jsonb);
                RETURN;
            END IF;
        END IF;
    END IF;

    SELECT * INTO v_agent FROM app.department_agents da WHERE da.department_id = v_wi.department_id FOR UPDATE;
    IF NOT FOUND THEN
        UPDATE app.department_ai_work_items
        SET status = 'BLOCKED_EMPLOYEE_UNAVAILABLE',
            blocked_reason = 'No department AI employee configured.'
        WHERE id = v_wi.id;
        RETURN QUERY SELECT false, 'EMPLOYEE_MISSING', v_wi.id, v_wi.grievance_id, v_wi.department_id,
            NULL::uuid, NULL::uuid, NULL::uuid, NULL::integer, v_wi.workflow_run_id, v_wi.workflow_job_id,
            gen_random_uuid(), '{}'::jsonb;
        RETURN;
    END IF;

    IF v_agent.status = 'paused' THEN
        UPDATE app.department_ai_work_items
        SET status = 'BLOCKED_EMPLOYEE_UNAVAILABLE',
            blocked_reason = 'Department AI employee is paused.'
        WHERE id = v_wi.id;
        RETURN QUERY SELECT false, 'EMPLOYEE_PAUSED', v_wi.id, v_wi.grievance_id, v_wi.department_id,
            NULL::uuid, v_agent.id, NULL::uuid, NULL::integer, v_wi.workflow_run_id, v_wi.workflow_job_id,
            gen_random_uuid(), '{}'::jsonb;
        RETURN;
    END IF;

    IF v_agent.active_published_revision_id IS NULL OR v_agent.status <> 'active' THEN
        UPDATE app.department_ai_work_items
        SET status = 'BLOCKED_EMPLOYEE_UNAVAILABLE',
            blocked_reason = 'Department AI employee has no active published revision.'
        WHERE id = v_wi.id;
        RETURN QUERY SELECT false, 'EMPLOYEE_UNPUBLISHED', v_wi.id, v_wi.grievance_id, v_wi.department_id,
            NULL::uuid, v_agent.id, NULL::uuid, NULL::integer, v_wi.workflow_run_id, v_wi.workflow_job_id,
            gen_random_uuid(), '{}'::jsonb;
        RETURN;
    END IF;

    IF v_agent.scope_mode = 'selected_jurisdictions'
       AND v_g.jurisdiction_id IS NOT NULL
       AND NOT (v_g.jurisdiction_id = ANY(v_agent.jurisdiction_ids)) THEN
        UPDATE app.department_ai_work_items
        SET status = 'BLOCKED_EMPLOYEE_UNAVAILABLE',
            blocked_reason = 'Grievance jurisdiction is outside published employee scope.'
        WHERE id = v_wi.id;
        RETURN QUERY SELECT false, 'EMPLOYEE_SCOPE_MISMATCH', v_wi.id, v_wi.grievance_id, v_wi.department_id,
            NULL::uuid, v_agent.id, v_agent.active_published_revision_id, NULL::integer, v_wi.workflow_run_id, v_wi.workflow_job_id,
            gen_random_uuid(), '{}'::jsonb;
        RETURN;
    END IF;

    IF v_can_resume THEN
        SELECT * INTO v_rev FROM app.department_agent_revisions r WHERE r.id = v_existing_run.published_revision_id;
        v_run_id := v_existing_run.id;
        v_corr_id := v_existing_run.correlation_id;

        UPDATE app.department_ai_runs
        SET status = 'running',
            workflow_job_id = COALESCE(v_wi.workflow_job_id, workflow_job_id),
            updated_at = now()
        WHERE id = v_run_id;

        UPDATE app.department_ai_work_items
        SET status = 'RUNNING',
            attempt_count = attempt_count + 1,
            blocked_reason = NULL,
            error_code = NULL,
            error_detail = NULL
        WHERE id = v_wi.id;

        IF v_wi.workflow_job_id IS NOT NULL THEN
            UPDATE app.workflow_jobs
            SET status = 'LEASED',
                lease_owner = COALESCE(NULLIF(lease_owner, ''), 'dept-employee-runtime'),
                lease_until = GREATEST(COALESCE(lease_until, now()), now() + interval '2 minutes'),
                attempt_count = CASE
                    WHEN lease_owner IS NOT NULL
                         AND lease_owner <> 'dept-employee-runtime'
                         AND lease_until > now()
                        THEN attempt_count
                    ELSE attempt_count + 1
                END,
                updated_at = now()
            WHERE id = v_wi.workflow_job_id;
        END IF;

        UPDATE app.workflow_runs
        SET status = 'RUNNING',
            updated_at = now()
        WHERE id = v_wi.workflow_run_id;

        INSERT INTO app.execution_events (
            workflow_run_id, grievance_id, event_type, actor_kind, actor_id, correlation_id, safe_payload
        )
        VALUES (
            v_wi.workflow_run_id,
            v_wi.grievance_id,
            'department_employee.work_resumed',
            'agent',
            v_agent.id::text,
            v_corr_id,
            jsonb_build_object(
                'work_item_id', v_wi.id,
                'employee_run_id', v_run_id,
                'pinned_revision_id', v_rev.id,
                'revision_number', v_rev.revision_number
            )
        );

        RETURN QUERY SELECT
            true,
            NULL::text,
            v_wi.id,
            v_wi.grievance_id,
            v_wi.department_id,
            v_run_id,
            v_agent.id,
            v_rev.id,
            v_rev.revision_number,
            v_wi.workflow_run_id,
            v_wi.workflow_job_id,
            v_corr_id,
            v_rev.config_snapshot;
        RETURN;
    END IF;

    SELECT * INTO v_rev FROM app.department_agent_revisions r WHERE r.id = v_agent.active_published_revision_id;
    SELECT * INTO v_wf_run FROM app.workflow_runs wr WHERE wr.id = v_wi.workflow_run_id;
    v_corr_id := COALESCE(v_wf_run.correlation_id, gen_random_uuid());
    v_provider := COALESCE(v_rev.config_snapshot->>'model_provider', v_agent.model_provider);
    v_model := COALESCE(v_rev.config_snapshot->>'model_name', v_agent.model_name);

    INSERT INTO app.department_ai_runs (
        thread_id, department_id, department_agent_id,
        published_revision_id, published_revision_number,
        workflow_run_id, workflow_job_id, correlation_id, actor_user_id,
        idempotency_key, status, model_provider, model_name,
        run_kind, work_item_id, started_at
    )
    VALUES (
        NULL, v_wi.department_id, v_agent.id,
        v_rev.id, v_rev.revision_number,
        v_wi.workflow_run_id, v_wi.workflow_job_id, v_corr_id, v_actor_id,
        p_idempotency_key, 'running', v_provider, v_model,
        'work_item_execution', v_wi.id, now()
    )
    RETURNING id INTO v_run_id;

    UPDATE app.department_ai_work_items
    SET status = 'RUNNING',
        department_agent_id = v_agent.id,
        pinned_revision_id = v_rev.id,
        employee_run_id = v_run_id,
        attempt_count = attempt_count + 1,
        blocked_reason = NULL,
        started_at = COALESCE(started_at, now()),
        error_code = NULL,
        error_detail = NULL
    WHERE id = v_wi.id;

    IF v_wi.workflow_job_id IS NOT NULL THEN
        UPDATE app.workflow_jobs
        SET status = 'LEASED',
            lease_owner = COALESCE(NULLIF(lease_owner, ''), 'dept-employee-runtime'),
            lease_until = GREATEST(COALESCE(lease_until, now()), now() + interval '2 minutes'),
            attempt_count = CASE
                WHEN lease_owner IS NOT NULL
                     AND lease_owner <> 'dept-employee-runtime'
                     AND lease_until > now()
                    THEN attempt_count
                ELSE attempt_count + 1
            END,
            updated_at = now()
        WHERE id = v_wi.workflow_job_id;
    END IF;

    UPDATE app.workflow_runs
    SET status = 'RUNNING',
        started_at = COALESCE(started_at, now()),
        updated_at = now()
    WHERE id = v_wi.workflow_run_id;

    INSERT INTO app.execution_events (
        workflow_run_id, grievance_id, event_type, actor_kind, actor_id, correlation_id, safe_payload
    )
    VALUES (
        v_wi.workflow_run_id,
        v_wi.grievance_id,
        'department_employee.work_started',
        'agent',
        v_agent.id::text,
        v_corr_id,
        jsonb_build_object(
            'work_item_id', v_wi.id,
            'employee_run_id', v_run_id,
            'pinned_revision_id', v_rev.id,
            'revision_number', v_rev.revision_number
        )
    );

    RETURN QUERY SELECT
        true,
        NULL::text,
        v_wi.id,
        v_wi.grievance_id,
        v_wi.department_id,
        v_run_id,
        v_agent.id,
        v_rev.id,
        v_rev.revision_number,
        v_wi.workflow_run_id,
        v_wi.workflow_job_id,
        v_corr_id,
        v_rev.config_snapshot;
END;
$function$;

CREATE OR REPLACE FUNCTION app.decide_ai_action_approval(p_approval_id uuid, p_decision text, p_decision_note text, p_expected_case_version integer DEFAULT NULL::integer)
 RETURNS TABLE(approval_id uuid, status text, grievance_id uuid, department_id uuid, action_type text, tool_name text, expected_case_version integer, current_case_version integer, action_digest text, action_payload jsonb, assignment_id uuid, work_item_id uuid, run_id uuid)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_actor_id uuid;
    v_app app.ai_action_approvals%ROWTYPE;
    v_g app.grievances%ROWTYPE;
    v_agent app.department_agents%ROWTYPE;
    v_role text;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.' USING ERRCODE = '42501';
    END IF;

    IF p_decision NOT IN ('approve', 'reject') THEN
        RAISE EXCEPTION 'Invalid approval decision: %', p_decision USING ERRCODE = '22023';
    END IF;

    SELECT * INTO v_app FROM app.ai_action_approvals a WHERE a.id = p_approval_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Approval request % not found.', p_approval_id USING ERRCODE = 'P0002';
    END IF;

    SELECT * INTO v_g FROM app.grievances g WHERE g.id = v_app.grievance_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Grievance not found.' USING ERRCODE = 'P0002';
    END IF;

    IF NOT app.is_platform_admin(v_actor_id) THEN
        SELECT sa.role INTO v_role
        FROM app.staff_assignments sa
        WHERE sa.user_id = v_actor_id
          AND sa.is_active = true
          AND (sa.expires_at IS NULL OR sa.expires_at > now())
          AND sa.role IN ('officer', 'admin')
          AND sa.department_id = v_app.department_id
          AND (sa.jurisdiction_id IS NULL OR v_g.jurisdiction_id IS NULL OR sa.jurisdiction_id = v_g.jurisdiction_id)
        ORDER BY CASE sa.role WHEN 'admin' THEN 2 ELSE 1 END DESC
        LIMIT 1;

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Unexpired officer or admin authority for this department/jurisdiction is required.'
                USING ERRCODE = '42501';
        END IF;

        IF (v_g.is_sensitive OR v_g.identity_hiding)
           AND v_role <> 'admin'
           AND v_g.assigned_officer_id IS DISTINCT FROM v_actor_id THEN
            RAISE EXCEPTION 'Sensitive or identity-hiding grievances require platform admin, department admin, or assigned officer approval.'
                USING ERRCODE = '42501';
        END IF;
    END IF;

    IF v_app.status <> 'PENDING' THEN
        RAISE EXCEPTION 'Approval already settled with status %; duplicate execution refused.', v_app.status
            USING ERRCODE = '40001';
    END IF;

    IF v_app.expires_at < now() THEN
        UPDATE app.ai_action_approvals
        SET status = 'EXPIRED', decided_by_user_id = v_actor_id, decided_at = now(),
            decision_note = COALESCE(NULLIF(trim(p_decision_note), ''), 'Approval expired before decision.')
        WHERE id = v_app.id;
        RAISE EXCEPTION 'Approval request has expired and cannot be executed.' USING ERRCODE = '40001';
    END IF;

    IF v_g.version <> v_app.expected_case_version
       OR (p_expected_case_version IS NOT NULL AND v_g.version <> p_expected_case_version) THEN
        UPDATE app.ai_action_approvals
        SET status = 'FAILED', decided_by_user_id = v_actor_id, decided_at = now(),
            decision_note = 'Case version changed since proposal.'
        WHERE id = v_app.id;
        RAISE EXCEPTION 'Stale case version: proposal expected %, current is %.',
            v_app.expected_case_version, v_g.version USING ERRCODE = '40001';
    END IF;

    IF v_app.action_type = 'PROPOSE_STATUS_TRANSITION' THEN
        IF (v_g.is_sensitive OR v_g.identity_hiding)
           AND COALESCE(v_app.action_payload->>'to_status', '') IN ('CLOSED', 'RESOLVED') THEN
            RAISE EXCEPTION 'Mandatory policy prohibits AI-initiated resolution/closure of sensitive or identity-hiding grievances.'
                USING ERRCODE = '42501';
        END IF;
        IF COALESCE(v_app.action_payload->>'to_status', '') = 'REJECTED' THEN
            RAISE EXCEPTION 'Mandatory policy prohibits AI-initiated rejection of grievances.'
                USING ERRCODE = '42501';
        END IF;
    END IF;

    IF p_decision = 'approve' AND v_app.requesting_agent_id IS NOT NULL THEN
        SELECT * INTO v_agent FROM app.department_agents da WHERE da.id = v_app.requesting_agent_id;
        IF NOT FOUND OR v_agent.status <> 'active' OR v_agent.active_published_revision_id IS DISTINCT FROM v_app.requesting_revision_id THEN
            RAISE EXCEPTION 'Requesting AI employee is paused or revision changed; re-evaluation required.'
                USING ERRCODE = '40001';
        END IF;
    END IF;

    UPDATE app.ai_action_approvals
    SET status = CASE WHEN p_decision = 'approve' THEN 'APPROVED' ELSE 'REJECTED' END,
        decided_by_user_id = v_actor_id,
        decided_at = now(),
        decision_note = left(trim(p_decision_note), 500)
    WHERE id = v_app.id
    RETURNING * INTO v_app;

    RETURN QUERY SELECT
        v_app.id,
        v_app.status,
        v_app.grievance_id,
        v_app.department_id,
        v_app.action_type,
        v_app.tool_name,
        v_app.expected_case_version,
        v_g.version,
        v_app.action_digest,
        v_app.action_payload,
        v_app.assignment_id,
        v_app.work_item_id,
        v_app.run_id;
END;
$function$;

CREATE OR REPLACE FUNCTION app.enqueue_grievance_classification_job(p_grievance_id uuid, p_idempotency_key text)
 RETURNS TABLE(workflow_run_id uuid, workflow_job_id uuid, correlation_id uuid)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_actor_id uuid;
    v_grievance app.grievances%ROWTYPE;
    v_existing_job app.workflow_jobs%ROWTYPE;
    v_wf_run app.workflow_runs%ROWTYPE;
    v_corr_id uuid;
    v_wf_run_id uuid;
    v_wf_job_id uuid;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.' USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_grievance FROM app.grievances g WHERE g.id = p_grievance_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Grievance % not found.', p_grievance_id USING ERRCODE = 'P0002';
    END IF;

    IF v_grievance.citizen_user_id <> v_actor_id
       AND NOT app.is_platform_admin(v_actor_id)
       AND NOT EXISTS (
           SELECT 1 FROM app.staff_assignments sa
           WHERE sa.user_id = v_actor_id
             AND sa.is_active = true
             AND sa.role IN ('officer', 'admin')
             AND sa.department_id = v_grievance.department_id
       ) THEN
        RAISE EXCEPTION 'Not authorized to enqueue classification for this grievance.'
            USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_existing_job
    FROM app.workflow_jobs wj
    WHERE wj.idempotency_key = p_idempotency_key;

    IF NOT FOUND THEN
        SELECT * INTO v_existing_job
        FROM app.workflow_jobs wj
        WHERE wj.grievance_id = p_grievance_id
          AND wj.job_type = 'classify_and_route_grievance'
          AND wj.status IN ('PENDING', 'LEASED', 'FAILED')
        ORDER BY wj.created_at DESC
        LIMIT 1;
    END IF;

    IF FOUND THEN
        SELECT * INTO v_wf_run FROM app.workflow_runs wr WHERE wr.id = v_existing_job.workflow_run_id;
        RETURN QUERY SELECT v_wf_run.id, v_existing_job.id, v_wf_run.correlation_id;
        RETURN;
    END IF;

    v_corr_id := gen_random_uuid();

    INSERT INTO app.workflow_runs (
        grievance_id, workflow_name, status, correlation_id, started_at
    )
    VALUES (
        p_grievance_id, 'grievance_classification_and_dispatch', 'QUEUED', v_corr_id, now()
    )
    RETURNING id INTO v_wf_run_id;

    INSERT INTO app.workflow_jobs (
        job_type, grievance_id, department_id, workflow_run_id, idempotency_key, status, attempt_count
    )
    VALUES (
        'classify_and_route_grievance', p_grievance_id, v_grievance.department_id, v_wf_run_id, p_idempotency_key, 'PENDING', 0
    )
    RETURNING id INTO v_wf_job_id;

    INSERT INTO app.execution_events (
        workflow_run_id, grievance_id, event_type, actor_kind, actor_id, correlation_id, safe_payload
    )
    VALUES (
        v_wf_run_id,
        p_grievance_id,
        'grievance.classification_enqueued',
        'system',
        v_actor_id::text,
        v_corr_id,
        jsonb_build_object(
            'grievance_id', p_grievance_id,
            'workflow_job_id', v_wf_job_id,
            'idempotency_key', p_idempotency_key
        )
    );

    RETURN QUERY SELECT v_wf_run_id, v_wf_job_id, v_corr_id;
END;
$function$;

CREATE OR REPLACE FUNCTION app.enqueue_v4_workflow_step(p_grievance_id uuid, p_idempotency_key text)
 RETURNS TABLE(thread_id uuid, workflow_job_id uuid, workflow_epoch integer, department_code text, pinned_graph_revision text, published_revision_id uuid, was_enqueued boolean)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_actor_id uuid;
    v_is_worker boolean := false;
    v_key text;
    v_grievance app.grievances%ROWTYPE;
    v_dept_code text;
    v_case_id text;
    v_graph_rev CONSTANT text := 'v4-a03-investigation-v1';
    v_pub_rev_id uuid;
    v_pub_rev_num integer;
    v_pub_rev_sha text;
    v_thread app.v4_workflow_threads%ROWTYPE;
    v_existing_job app.workflow_jobs%ROWTYPE;
    v_job_id uuid;
    v_corr_id uuid;
    v_actor_label text;
BEGIN
    v_key := pg_catalog.btrim(COALESCE(p_idempotency_key, ''));
    IF pg_catalog.char_length(v_key) < 1 OR pg_catalog.char_length(v_key) > 200 THEN
        RAISE EXCEPTION 'Idempotency key must be between 1 and 200 characters.'
            USING ERRCODE = '22023';
    END IF;

    v_is_worker := (
        pg_catalog.current_setting('app.execution_context', true) = 'backend_worker'
        AND pg_catalog.current_setting('role', true) = 'loksuno_service_worker'
        AND pg_catalog.current_setting('request.jwt.claim.role', true) IS DISTINCT FROM 'authenticated'
    );

    v_actor_id := app.current_actor_id();
    IF NOT v_is_worker AND v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.'
            USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_grievance
    FROM app.grievances g
    WHERE g.id = p_grievance_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Grievance % not found.', p_grievance_id
            USING ERRCODE = 'P0002';
    END IF;

    IF NOT v_is_worker
       AND v_grievance.citizen_user_id <> v_actor_id
       AND NOT app.is_platform_admin(v_actor_id)
       AND NOT EXISTS (
           SELECT 1
           FROM app.staff_assignments sa
           WHERE sa.user_id = v_actor_id
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > pg_catalog.now())
             AND sa.role IN ('officer', 'admin')
             AND sa.department_id = v_grievance.department_id
       ) THEN
        RAISE EXCEPTION 'Not authorized to enqueue V4 workflow for this grievance.'
            USING ERRCODE = '42501';
    END IF;

    SELECT COALESCE(d.source_department_id, 'UNASSIGNED')
    INTO v_dept_code
    FROM app.departments d
    WHERE d.id = v_grievance.department_id;
    v_dept_code := COALESCE(v_dept_code, 'UNASSIGNED');

    SELECT da.active_published_revision_id, dar.revision_number, dar.content_sha256
    INTO v_pub_rev_id, v_pub_rev_num, v_pub_rev_sha
    FROM app.department_agents da
    LEFT JOIN app.department_agent_revisions dar
      ON dar.id = da.active_published_revision_id
    WHERE da.department_id = v_grievance.department_id
      AND da.status = 'active'
    LIMIT 1;

    v_case_id := p_grievance_id::text;

    PERFORM app.v4_acquire_ordered_locks(v_case_id, NULL, NULL, NULL);

    INSERT INTO app.v4_workflow_threads (
        case_id,
        grievance_id,
        department_code,
        pinned_graph_revision,
        checkpoint_cursor,
        checkpoint_payload,
        status
    )
    VALUES (
        v_case_id,
        p_grievance_id,
        v_dept_code,
        v_graph_rev,
        'intake_submitted',
        pg_catalog.jsonb_strip_nulls(
            pg_catalog.jsonb_build_object(
                'department_code', v_dept_code,
                'pinned_revision_id', v_pub_rev_id,
                'pinned_revision_number', v_pub_rev_num,
                'pinned_revision_sha256', v_pub_rev_sha
            )
        ),
        'READY'
    )
    ON CONFLICT (case_id) DO NOTHING;

    SELECT * INTO v_thread
    FROM app.v4_workflow_threads t
    WHERE t.case_id = v_case_id
    FOR UPDATE;

    IF v_thread.status = 'READY' AND v_thread.revision = 0 THEN
        UPDATE app.v4_workflow_threads t
        SET department_code = v_dept_code,
            grievance_id = COALESCE(t.grievance_id, p_grievance_id),
            checkpoint_payload = COALESCE(t.checkpoint_payload, '{}'::jsonb) || pg_catalog.jsonb_strip_nulls(
                pg_catalog.jsonb_build_object(
                    'department_code', v_dept_code,
                    'pinned_revision_id', v_pub_rev_id,
                    'pinned_revision_number', v_pub_rev_num,
                    'pinned_revision_sha256', v_pub_rev_sha
                )
            ),
            updated_at = pg_catalog.now()
        WHERE t.id = v_thread.id
        RETURNING * INTO v_thread;
    END IF;

    SELECT * INTO v_existing_job
    FROM app.workflow_jobs wj
    WHERE wj.idempotency_key = v_key
    LIMIT 1;

    IF NOT FOUND THEN
        SELECT * INTO v_existing_job
        FROM app.workflow_jobs wj
        WHERE wj.grievance_id = p_grievance_id
          AND wj.job_type = 'v4_durable_workflow_step'
          AND wj.pinned_graph_revision = v_graph_rev
          AND wj.status IN ('PENDING', 'LEASED', 'COMPLETED')
        ORDER BY wj.created_at DESC
        LIMIT 1;
    END IF;

    IF FOUND THEN
        RETURN QUERY SELECT
            v_thread.id,
            v_existing_job.id,
            v_thread.epoch,
            v_thread.department_code,
            v_thread.pinned_graph_revision,
            v_pub_rev_id,
            false;
        RETURN;
    END IF;

    INSERT INTO app.workflow_jobs (
        job_type,
        grievance_id,
        department_id,
        workflow_thread_id,
        workflow_epoch,
        pinned_graph_revision,
        checkpoint_cursor,
        idempotency_key,
        status,
        attempt_count
    )
    VALUES (
        'v4_durable_workflow_step',
        p_grievance_id,
        v_grievance.department_id,
        v_thread.id,
        v_thread.epoch,
        v_graph_rev,
        'intake_submitted',
        v_key,
        'PENDING',
        0
    )
    RETURNING id INTO v_job_id;

    v_corr_id := pg_catalog.gen_random_uuid();
    v_actor_label := COALESCE(v_actor_id::text, 'backend_worker');

    INSERT INTO app.execution_events (
        grievance_id,
        event_type,
        actor_kind,
        actor_id,
        correlation_id,
        safe_payload
    )
    VALUES (
        p_grievance_id,
        'v4.workflow_step_enqueued',
        CASE WHEN v_is_worker THEN 'system' ELSE 'citizen' END,
        v_actor_label,
        v_corr_id,
        pg_catalog.jsonb_strip_nulls(
            pg_catalog.jsonb_build_object(
                'grievance_id', p_grievance_id,
                'thread_id', v_thread.id,
                'workflow_job_id', v_job_id,
                'workflow_epoch', v_thread.epoch,
                'department_code', v_dept_code,
                'pinned_graph_revision', v_graph_rev,
                'published_revision_id', v_pub_rev_id,
                'idempotency_key', v_key,
                'enqueued_via', CASE WHEN v_is_worker THEN 'worker_reconcile' ELSE 'intake_rpc' END
            )
        )
    );

    RETURN QUERY SELECT
        v_thread.id,
        v_job_id,
        v_thread.epoch,
        v_dept_code,
        v_graph_rev,
        v_pub_rev_id,
        true;
END;
$function$;

CREATE OR REPLACE FUNCTION app.get_department_published_capabilities(p_department_id uuid DEFAULT NULL::uuid)
 RETURNS TABLE(department_id uuid, department_name text, source_department_id text, published boolean, employee_name text, purpose text, model_provider text, model_name text, scope_mode text, resolved_jurisdictions jsonb, enabled_capabilities text[], tool_grants jsonb, configured_connections jsonb, approval_requirements jsonb, published_revision_id uuid, published_revision_number integer, published_at timestamp with time zone)
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_actor_id uuid;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.'
            USING ERRCODE = '42501';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM app.staff_assignments sa
        WHERE sa.user_id = v_actor_id
          AND sa.is_active = true
          AND sa.role IN ('officer', 'admin')
          AND sa.department_id IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'Active department staff assignment is required.'
            USING ERRCODE = '42501';
    END IF;

    IF p_department_id IS NOT NULL AND NOT EXISTS (
        SELECT 1
        FROM app.staff_assignments sa
        WHERE sa.user_id = v_actor_id
          AND sa.is_active = true
          AND sa.role IN ('officer', 'admin')
          AND sa.department_id = p_department_id
    ) THEN
        RAISE EXCEPTION 'Access denied: caller does not hold an active assignment in requested department.'
            USING ERRCODE = '42501';
    END IF;

    IF p_department_id IS NOT NULL AND EXISTS (
        SELECT 1
        FROM app.department_agents da
        JOIN app.department_agent_revisions r
          ON r.id = da.active_published_revision_id
        WHERE da.department_id = p_department_id
          AND COALESCE(r.config_snapshot->>'scope_mode', 'department_all') = 'selected_jurisdictions'
          AND NOT EXISTS (
              SELECT 1
              FROM app.staff_assignments sa
              WHERE sa.user_id = v_actor_id
                AND sa.is_active = true
                AND sa.role IN ('officer', 'admin')
                AND sa.department_id = p_department_id
                AND (
                    sa.jurisdiction_id IS NULL
                    OR EXISTS (
                        SELECT 1
                        FROM jsonb_array_elements_text(COALESCE(r.config_snapshot->'jurisdiction_ids', '[]'::jsonb)) AS jid(val)
                        WHERE jid.val = sa.jurisdiction_id::text
                    )
                )
          )
    ) THEN
        RAISE EXCEPTION 'Access denied: published AI employee scope does not cover caller jurisdiction.'
            USING ERRCODE = '42501';
    END IF;

    RETURN QUERY
    WITH caller_depts AS (
        SELECT DISTINCT sa.department_id
        FROM app.staff_assignments sa
        WHERE sa.user_id = v_actor_id
          AND sa.is_active = true
          AND sa.role IN ('officer', 'admin')
          AND sa.department_id IS NOT NULL
          AND (p_department_id IS NULL OR sa.department_id = p_department_id)
    )
    SELECT
        d.id AS department_id,
        d.department_name,
        d.source_department_id,
        (r.id IS NOT NULL) AS published,
        CASE WHEN r.id IS NOT NULL THEN r.config_snapshot->>'employee_name' ELSE NULL END AS employee_name,
        CASE WHEN r.id IS NOT NULL THEN r.config_snapshot->>'purpose' ELSE NULL END AS purpose,
        CASE WHEN r.id IS NOT NULL THEN r.config_snapshot->>'model_provider' ELSE NULL END AS model_provider,
        CASE WHEN r.id IS NOT NULL THEN r.config_snapshot->>'model_name' ELSE NULL END AS model_name,
        CASE WHEN r.id IS NOT NULL THEN COALESCE(r.config_snapshot->>'scope_mode', 'department_all') ELSE NULL END AS scope_mode,
        CASE
            WHEN r.id IS NULL THEN '[]'::jsonb
            WHEN EXISTS (
                SELECT 1
                FROM app.staff_assignments sa
                WHERE sa.user_id = v_actor_id
                  AND sa.is_active = true
                  AND sa.role IN ('officer', 'admin')
                  AND sa.department_id = d.id
                  AND sa.jurisdiction_id IS NULL
            ) OR COALESCE(r.config_snapshot->>'scope_mode', 'department_all') = 'department_all'
            THEN COALESCE(r.config_snapshot->'resolved_jurisdictions', '[]'::jsonb)
            ELSE COALESCE(
                (
                    SELECT jsonb_agg(jur_obj)
                    FROM jsonb_array_elements(COALESCE(r.config_snapshot->'resolved_jurisdictions', '[]'::jsonb)) AS jur_obj
                    WHERE EXISTS (
                        SELECT 1
                        FROM app.staff_assignments sa
                        WHERE sa.user_id = v_actor_id
                          AND sa.is_active = true
                          AND sa.role IN ('officer', 'admin')
                          AND sa.department_id = d.id
                          AND sa.jurisdiction_id::text = jur_obj->>'id'
                    )
                ),
                '[]'::jsonb
            )
        END AS resolved_jurisdictions,
        CASE
            WHEN r.id IS NULL THEN '{}'::text[]
            ELSE COALESCE(
                (
                    SELECT array_agg(cap)
                    FROM jsonb_array_elements_text(COALESCE(r.config_snapshot->'enabled_capabilities', '[]'::jsonb)) AS cap
                ),
                '{}'::text[]
            )
        END AS enabled_capabilities,
        CASE
            WHEN r.id IS NULL THEN '[]'::jsonb
            ELSE COALESCE(
                (
                    SELECT jsonb_agg(
                        jsonb_build_object(
                            'tool_name', g->>'tool_name',
                            'permission_mode', g->>'permission_mode',
                            'scope_patterns', COALESCE(g->'scope_patterns', '[]'::jsonb)
                        )
                    )
                    FROM jsonb_array_elements(COALESCE(r.config_snapshot->'tool_grants', '[]'::jsonb)) AS g
                    WHERE COALESCE(g->>'permission_mode', 'require_approval') <> 'deny'
                ),
                '[]'::jsonb
            )
        END AS tool_grants,
        CASE
            WHEN r.id IS NULL THEN '[]'::jsonb
            ELSE COALESCE(
                (
                    SELECT jsonb_agg(
                        jsonb_build_object(
                            'connector_key', c->>'connector_key',
                            'connector_type', c->>'connector_type',
                            'display_name', c->>'display_name',
                            'scopes', COALESCE(c->'scopes', '[]'::jsonb),
                            'is_enabled', COALESCE((c->>'is_enabled')::boolean, true),
                            'verification_status', COALESCE(c->>'verification_status', 'unverified'),
                            'last_health_check_at', c->'last_health_check_at',
                            'last_health_detail', c->'last_health_detail'
                        )
                    )
                    FROM jsonb_array_elements(COALESCE(r.config_snapshot->'connector_bindings', '[]'::jsonb)) AS c
                ),
                '[]'::jsonb
            )
        END AS configured_connections,
        CASE WHEN r.id IS NOT NULL THEN r.config_snapshot->'escalation_policy' ELSE NULL END AS approval_requirements,
        r.id AS published_revision_id,
        r.revision_number AS published_revision_number,
        r.published_at
    FROM caller_depts cd
    JOIN app.departments d
      ON d.id = cd.department_id
    LEFT JOIN app.department_agents da
      ON da.department_id = d.id
    LEFT JOIN app.department_agent_revisions r
      ON r.id = da.active_published_revision_id
    WHERE r.id IS NULL
       OR COALESCE(r.config_snapshot->>'scope_mode', 'department_all') = 'department_all'
       OR EXISTS (
           SELECT 1
           FROM app.staff_assignments sa
           WHERE sa.user_id = v_actor_id
             AND sa.is_active = true
             AND sa.role IN ('officer', 'admin')
             AND sa.department_id = d.id
             AND (
                 sa.jurisdiction_id IS NULL
                 OR EXISTS (
                     SELECT 1
                     FROM jsonb_array_elements_text(COALESCE(r.config_snapshot->'jurisdiction_ids', '[]'::jsonb)) AS jid(val)
                     WHERE jid.val = sa.jurisdiction_id::text
                 )
             )
       )
    ORDER BY d.department_name ASC;
END;
$function$;

CREATE OR REPLACE FUNCTION app.list_department_staff(p_department_id uuid, p_jurisdiction_id uuid DEFAULT NULL::uuid)
 RETURNS TABLE(user_id uuid, display_name text, role text, department_id uuid, jurisdiction_id uuid, jurisdiction_name text)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'app', 'public'
AS $function$
BEGIN
    IF NOT app.is_platform_admin(app.current_actor_id())
       AND NOT EXISTS (
        SELECT 1
        FROM app.staff_assignments caller
        WHERE caller.user_id = app.current_actor_id()
          AND caller.is_active = true
          AND caller.role IN ('officer', 'admin')
    ) THEN
        RAISE EXCEPTION 'Unauthorized staff directory lookup' USING ERRCODE = '42501';
    END IF;

    RETURN QUERY
    SELECT
        sa.user_id,
        COALESCE(up.display_name, sa.user_id::text) AS display_name,
        sa.role,
        sa.department_id,
        sa.jurisdiction_id,
        j.name AS jurisdiction_name
    FROM app.staff_assignments sa
    LEFT JOIN app.user_profiles up ON up.id = sa.user_id
    LEFT JOIN app.jurisdictions j ON j.id = sa.jurisdiction_id
    WHERE sa.is_active = true
      AND sa.department_id = p_department_id
      AND sa.role IN ('officer', 'admin')
      AND (
          p_jurisdiction_id IS NULL
          OR sa.jurisdiction_id IS NULL
          OR sa.jurisdiction_id = p_jurisdiction_id
      )
    ORDER BY sa.role ASC, display_name ASC;
END;
$function$;

CREATE OR REPLACE FUNCTION app.provision_staff_assignment(p_user_id uuid, p_source_department_id text, p_jurisdiction_code text, p_role text, p_created_by uuid DEFAULT NULL::uuid)
 RETURNS uuid
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_dept_id uuid;
    v_juris_id uuid;
    v_assignment_id uuid;
BEGIN
    IF p_role NOT IN ('officer', 'admin') THEN
        RAISE EXCEPTION 'Invalid staff role: %', p_role;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM auth.users WHERE id = p_user_id) THEN
        RAISE EXCEPTION 'Target auth.users record % does not exist', p_user_id;
    END IF;

    INSERT INTO app.user_profiles (id)
    VALUES (p_user_id)
    ON CONFLICT (id) DO NOTHING;

    SELECT id INTO v_dept_id
    FROM app.departments
    WHERE source_department_id = p_source_department_id;

    IF v_dept_id IS NULL THEN
        RAISE EXCEPTION 'Unknown source_department_id: %', p_source_department_id;
    END IF;

    IF p_jurisdiction_code IS NOT NULL THEN
        SELECT j.id INTO v_juris_id
        FROM app.jurisdictions j
        JOIN app.department_jurisdictions dj
          ON dj.jurisdiction_id = j.id
         AND dj.department_id = v_dept_id
        WHERE j.jurisdiction_code = p_jurisdiction_code;

        IF v_juris_id IS NULL THEN
            RAISE EXCEPTION 'Jurisdiction % is not mapped to department %',
                p_jurisdiction_code, p_source_department_id;
        END IF;
    END IF;

    INSERT INTO app.staff_assignments (
        user_id, department_id, jurisdiction_id, role, is_active, created_by
    )
    VALUES (p_user_id, v_dept_id, v_juris_id, p_role, true, p_created_by)
    RETURNING id INTO v_assignment_id;

    RETURN v_assignment_id;
END;
$function$;

CREATE OR REPLACE FUNCTION app.record_grievance_triage_result(p_grievance_id uuid, p_idempotency_key text, p_classification_status text, p_provider_name text, p_model_name text, p_prompt_version text, p_catalogue_version text, p_recommended_category_id text, p_recommended_subcategory text, p_recommended_department_id uuid, p_recommended_department_code text, p_recommended_jurisdiction_id uuid, p_recommended_jurisdiction_code text, p_recommended_priority text, p_confidence numeric, p_confidence_band text, p_rationale text, p_uncertainty_reasons jsonb, p_missing_details jsonb, p_validation_outcome text, p_validation_errors jsonb, p_requires_human_review boolean, p_review_reasons jsonb, p_eligible_for_dispatch boolean, p_error_code text DEFAULT NULL::text, p_error_detail text DEFAULT NULL::text)
 RETURNS TABLE(triage_run_id uuid, dispatch_status text, work_item_id uuid, deduplicated boolean)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_actor_id uuid;
    v_g app.grievances%ROWTYPE;
    v_existing app.grievance_triage_runs%ROWTYPE;
    v_wf_run_id uuid;
    v_wf_job_id uuid;
    v_corr_id uuid;
    v_triage_id uuid;
    v_disp RECORD;
    v_final_dispatch text := 'NOT_ELIGIBLE';
    v_agent_id uuid := NULL;
    v_rev_id uuid := NULL;
    v_work_id uuid := NULL;
    v_review_required boolean := p_requires_human_review;
    v_review_reasons jsonb := COALESCE(p_review_reasons, '[]'::jsonb);
    v_human_status text := 'NONE';
    v_policy_cat_id text;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.' USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_g FROM app.grievances WHERE id = p_grievance_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Grievance % not found.', p_grievance_id USING ERRCODE = 'P0002';
    END IF;

    IF v_g.citizen_user_id <> v_actor_id
       AND NOT app.is_platform_admin(v_actor_id)
       AND NOT EXISTS (
           SELECT 1 FROM app.staff_assignments sa
           WHERE sa.user_id = v_actor_id
             AND sa.is_active = true
             AND sa.role IN ('officer', 'admin')
             AND sa.department_id = v_g.department_id
       ) THEN
        RAISE EXCEPTION 'Not authorized to classify this grievance.' USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_existing
    FROM app.grievance_triage_runs tr
    WHERE tr.idempotency_key = p_idempotency_key;

    IF FOUND THEN
        RETURN QUERY SELECT
            v_existing.id, v_existing.dispatch_status, v_existing.dispatched_work_item_id, true;
        RETURN;
    END IF;

    IF v_g.status IN ('CLOSED', 'REJECTED') THEN
        RETURN QUERY SELECT NULL::uuid, 'NOT_ELIGIBLE'::text, NULL::uuid, true;
        RETURN;
    END IF;

    SELECT eq.workflow_run_id, eq.workflow_job_id, eq.correlation_id
    INTO v_wf_run_id, v_wf_job_id, v_corr_id
    FROM app.enqueue_grievance_classification_job(p_grievance_id, p_idempotency_key) eq;

    IF v_g.is_sensitive OR v_g.identity_hiding THEN
        v_review_required := true;
    END IF;

    v_policy_cat_id := COALESCE(
        CASE WHEN EXISTS (
            SELECT 1 FROM app.category_master c WHERE c.category_id = p_recommended_category_id
        ) THEN p_recommended_category_id ELSE NULL END,
        v_g.category_id
    );

    INSERT INTO app.grievance_triage_runs (
        grievance_id, grievance_version, workflow_run_id, workflow_job_id,
        correlation_id, idempotency_key, classification_status,
        provider_name, model_name, prompt_version, catalogue_version, policy_version,
        recommended_category_id, recommended_subcategory,
        recommended_department_id, recommended_department_code,
        recommended_jurisdiction_id, recommended_jurisdiction_code,
        recommended_priority, confidence, confidence_band, rationale,
        uncertainty_reasons, missing_details, validation_outcome, validation_errors,
        requires_human_review, review_reasons, dispatch_status, human_review_status,
        error_code, error_detail
    )
    VALUES (
        p_grievance_id, v_g.version, v_wf_run_id, v_wf_job_id,
        v_corr_id, p_idempotency_key, p_classification_status,
        p_provider_name, p_model_name, p_prompt_version, p_catalogue_version, 'CATEGORY_MASTER_V1',
        CASE WHEN EXISTS (
            SELECT 1 FROM app.category_master c WHERE c.category_id = p_recommended_category_id
        ) THEN p_recommended_category_id ELSE NULL END,
        p_recommended_subcategory,
        p_recommended_department_id, p_recommended_department_code,
        p_recommended_jurisdiction_id, p_recommended_jurisdiction_code,
        p_recommended_priority, p_confidence, p_confidence_band, left(COALESCE(p_rationale, ''), 1200),
        COALESCE(p_uncertainty_reasons, '[]'::jsonb), COALESCE(p_missing_details, '[]'::jsonb),
        p_validation_outcome, COALESCE(p_validation_errors, '[]'::jsonb),
        v_review_required, v_review_reasons, 'NOT_ELIGIBLE',
        CASE WHEN v_review_required THEN 'PENDING' ELSE 'NONE' END,
        p_error_code, left(p_error_detail, 600)
    )
    RETURNING id INTO v_triage_id;

    INSERT INTO app.ai_assessments (
        grievance_id, workflow_run_id, assessment_kind, provider_name, model_name,
        suggested_category_id, suggested_priority, confidence, provenance_refs,
        safe_summary, redaction_verified
    )
    VALUES (
        p_grievance_id,
        v_wf_run_id,
        'department_classification_v3',
        COALESCE(p_provider_name, 'unconfigured'),
        COALESCE(p_model_name, 'unknown'),
        CASE WHEN EXISTS (
            SELECT 1 FROM app.category_master c WHERE c.category_id = p_recommended_category_id
        ) THEN p_recommended_category_id ELSE NULL END,
        p_recommended_priority,
        p_confidence,
        jsonb_build_array(
            jsonb_build_object(
                'prompt_version', p_prompt_version,
                'catalogue_version', p_catalogue_version
            )
        ),
        left(COALESCE(p_rationale, p_validation_outcome), 500),
        true
    );

    INSERT INTO app.policy_decisions (
        grievance_id, category_id, policy_version,
        sensitive, identity_hiding, auto_resolution_allowed,
        requires_human_review, decision_outcome, decided_by_kind, reason_code
    )
    VALUES (
        p_grievance_id,
        v_policy_cat_id,
        'CATEGORY_MASTER_V1',
        v_g.is_sensitive,
        v_g.identity_hiding,
        v_g.auto_resolution_allowed,
        v_review_required,
        CASE WHEN p_classification_status = 'FAILED' THEN 'CLASSIFICATION_FAILED_HUMAN_REVIEW'
             WHEN v_review_required THEN 'ROUTED_TO_HUMAN_REVIEW'
             ELSE 'VALIDATED_FOR_DEPARTMENT_DISPATCH'
        END,
        'policy_engine',
        p_validation_outcome
    );

    IF p_eligible_for_dispatch AND NOT v_review_required AND p_recommended_department_id IS NOT NULL THEN
        SELECT * INTO v_disp
        FROM app.dispatch_grievance_to_department_employee_in_tx(
            p_grievance_id,
            v_triage_id,
            p_recommended_department_id,
            v_wf_run_id,
            v_corr_id,
            v_actor_id
        );
        v_final_dispatch := v_disp.dispatch_status;
        v_agent_id := v_disp.target_agent_id;
        v_rev_id := v_disp.target_revision_id;
        v_work_id := v_disp.work_item_id;

        IF v_final_dispatch <> 'DISPATCHED_TO_EMPLOYEE' THEN
            v_review_required := true;
            v_human_status := 'PENDING';
            v_review_reasons := v_review_reasons || jsonb_build_array(v_final_dispatch);
        END IF;
    ELSIF p_classification_status = 'FAILED' THEN
        v_final_dispatch := 'FAILED';
        v_human_status := 'PENDING';
    ELSE
        v_final_dispatch := 'NOT_ELIGIBLE';
        v_human_status := CASE WHEN v_review_required THEN 'PENDING' ELSE 'NONE' END;
    END IF;

    UPDATE app.grievance_triage_runs
    SET requires_human_review = v_review_required,
        review_reasons = v_review_reasons,
        dispatch_status = v_final_dispatch,
        target_department_agent_id = v_agent_id,
        target_agent_revision_id = v_rev_id,
        dispatched_work_item_id = v_work_id,
        human_review_status = v_human_status
    WHERE id = v_triage_id;

    IF p_classification_status = 'VALIDATED'
       AND NOT v_review_required
       AND v_final_dispatch = 'DISPATCHED_TO_EMPLOYEE'
       AND v_g.status IN ('SUBMITTED', 'TRIAGE_PENDING') THEN
        UPDATE app.grievances
        SET status = 'ASSIGNED',
            version = version + 1,
            updated_at = now()
        WHERE id = p_grievance_id;

        INSERT INTO app.grievance_status_history (
            grievance_id, from_status, to_status, changed_by_user_id, actor_kind, reason_code, safe_note
        )
        VALUES (
            p_grievance_id,
            v_g.status,
            'ASSIGNED',
            v_actor_id,
            'agent',
            'VALIDATED_AND_DISPATCHED',
            'Validated routing completed and dispatched to department AI queue for officer review.'
        );
    ELSIF (v_review_required OR v_final_dispatch <> 'DISPATCHED_TO_EMPLOYEE') AND v_g.status = 'SUBMITTED' THEN
        UPDATE app.grievances
        SET status = 'TRIAGE_PENDING',
            version = version + 1,
            updated_at = now()
        WHERE id = p_grievance_id;

        INSERT INTO app.grievance_status_history (
            grievance_id, from_status, to_status, changed_by_user_id, actor_kind, reason_code, safe_note
        )
        VALUES (
            p_grievance_id,
            'SUBMITTED',
            'TRIAGE_PENDING',
            v_actor_id,
            'agent',
            CASE WHEN p_classification_status = 'FAILED' THEN 'CLASSIFICATION_FAILED'
                 WHEN v_final_dispatch <> 'DISPATCHED_TO_EMPLOYEE' THEN v_final_dispatch
                 ELSE p_validation_outcome
            END,
            'Grievance queued in triage pending human review or department employee availability.'
        );
    END IF;

    UPDATE app.workflow_runs
    SET status = CASE WHEN p_classification_status = 'FAILED' THEN 'FAILED'
                      WHEN v_review_required THEN 'WAITING_HUMAN'
                      ELSE 'SUCCEEDED'
                 END,
        completed_at = CASE WHEN p_classification_status IN ('FAILED', 'VALIDATED') THEN now() ELSE NULL END,
        updated_at = now()
    WHERE id = v_wf_run_id;

    IF v_wf_job_id IS NOT NULL THEN
        UPDATE app.workflow_jobs
        SET status = CASE WHEN p_classification_status = 'FAILED' THEN 'FAILED' ELSE 'COMPLETED' END,
            attempt_count = attempt_count + 1,
            last_error_code = p_error_code,
            updated_at = now()
        WHERE id = v_wf_job_id
          AND status <> 'LEASED';
    END IF;

    INSERT INTO app.execution_events (
        workflow_run_id, grievance_id, event_type, actor_kind, actor_id, correlation_id, safe_payload
    )
    VALUES (
        v_wf_run_id,
        p_grievance_id,
        CASE WHEN p_classification_status = 'FAILED' THEN 'grievance.classification_failed'
             WHEN v_review_required THEN 'grievance.classification_needs_review'
             ELSE 'grievance.classification_validated'
        END,
        'agent',
        COALESCE(p_model_name, 'classifier'),
        v_corr_id,
        jsonb_strip_nulls(jsonb_build_object(
            'triage_run_id', v_triage_id,
            'classification_status', p_classification_status,
            'validation_outcome', p_validation_outcome,
            'dispatch_status', v_final_dispatch,
            'catalogue_version', p_catalogue_version,
            'prompt_version', p_prompt_version,
            'requires_human_review', v_review_required,
            'error_code', p_error_code
        ))
    );

    PERFORM app.append_audit_event(
        p_grievance_id,
        'agent',
        'grievance.classified_and_evaluated',
        'app.grievance_triage_runs',
        v_triage_id::text,
        'CATEGORY_MASTER_V1',
        CASE WHEN p_classification_status = 'FAILED' THEN 'FAILED' ELSE 'SUCCEEDED' END,
        jsonb_strip_nulls(jsonb_build_object(
            'classification_status', p_classification_status,
            'validation_outcome', p_validation_outcome,
            'dispatch_status', v_final_dispatch,
            'recommended_category_id', p_recommended_category_id,
            'requires_human_review', v_review_required,
            'catalogue_version', p_catalogue_version
        ))
    );

    RETURN QUERY SELECT v_triage_id, v_final_dispatch, v_work_id, false;
END;
$function$;

CREATE OR REPLACE FUNCTION app.requeue_work_item_after_approval(p_work_item_id uuid, p_approval_id uuid, p_grievance_id uuid, p_summary text)
 RETURNS uuid
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_actor_id uuid;
    v_wi app.department_ai_work_items%ROWTYPE;
    v_job_id uuid;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.' USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_wi
    FROM app.department_ai_work_items wi
    WHERE wi.id = p_work_item_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Work item % not found.', p_work_item_id USING ERRCODE = 'P0002';
    END IF;

    IF NOT app.is_platform_admin(v_actor_id)
       AND NOT EXISTS (
           SELECT 1
           FROM app.staff_assignments sa
           WHERE sa.user_id = v_actor_id
             AND sa.is_active = true
             AND (sa.expires_at IS NULL OR sa.expires_at > now())
             AND sa.department_id = v_wi.department_id
             AND sa.role IN ('officer', 'admin')
       ) THEN
        RAISE EXCEPTION 'Unexpired officer or admin authority required to requeue work item.'
            USING ERRCODE = '42501';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM app.ai_action_approvals other
        WHERE other.work_item_id = p_work_item_id
          AND other.id <> p_approval_id
          AND other.status IN ('PENDING', 'APPROVED')
    ) THEN
        RETURN v_wi.workflow_job_id;
    END IF;

    INSERT INTO app.workflow_jobs (
        job_type,
        grievance_id,
        workflow_run_id,
        idempotency_key,
        status,
        next_retry_at
    )
    VALUES (
        'execute_department_ai_work_item',
        COALESCE(p_grievance_id, v_wi.grievance_id),
        v_wi.workflow_run_id,
        'job:work-item-resume:' || p_work_item_id::text || ':' || p_approval_id::text,
        'PENDING',
        now()
    )
    ON CONFLICT (idempotency_key) DO UPDATE
    SET status = 'PENDING',
        lease_owner = NULL,
        lease_until = NULL,
        next_retry_at = now(),
        last_error_code = NULL,
        updated_at = now()
    RETURNING id INTO v_job_id;

    UPDATE app.department_ai_work_items
    SET status = 'QUEUED_FOR_EMPLOYEE',
        workflow_job_id = v_job_id,
        result_summary = left(COALESCE(p_summary, 'Approved; remaining steps queued.'), 1000),
        completed_at = NULL,
        updated_at = now()
    WHERE id = p_work_item_id;

    UPDATE app.workflow_runs
    SET status = 'QUEUED',
        updated_at = now()
    WHERE id = v_wi.workflow_run_id;

    RETURN v_job_id;
END;
$function$;

CREATE OR REPLACE FUNCTION app.resume_department_ai_run(p_run_id uuid)
 RETURNS TABLE(run_id uuid, thread_id uuid, workflow_run_id uuid, workflow_job_id uuid, correlation_id uuid, department_id uuid, department_agent_id uuid, published_revision_id uuid, published_revision_number integer, config_snapshot jsonb, employee_status text, elapsed_active_ms integer)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_actor_id uuid;
    v_run app.department_ai_runs%ROWTYPE;
    v_agent app.department_agents%ROWTYPE;
    v_rev app.department_agent_revisions%ROWTYPE;
    v_grievance_id uuid;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.' USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_run FROM app.department_ai_runs r WHERE r.id = p_run_id FOR UPDATE;
    IF NOT FOUND OR v_run.actor_user_id <> v_actor_id THEN
        RAISE EXCEPTION 'Run not found or unauthorized.' USING ERRCODE = '42501';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM app.staff_assignments sa
        WHERE sa.user_id = v_actor_id
          AND sa.is_active = true
          AND sa.role IN ('officer', 'admin')
          AND sa.department_id = v_run.department_id
    ) THEN
        RAISE EXCEPTION 'Officer access to this department has been revoked.' USING ERRCODE = '42501';
    END IF;

    IF v_run.status <> 'interrupted' OR v_run.resumable IS NOT TRUE THEN
        RAISE EXCEPTION 'Run % is in status % and cannot be resumed.', p_run_id, v_run.status
            USING ERRCODE = 'P0002';
    END IF;

    SELECT * INTO v_agent FROM app.department_agents da WHERE da.id = v_run.department_agent_id;
    IF NOT FOUND OR v_agent.status <> 'active' THEN
        RAISE EXCEPTION 'Department AI employee is disabled and cannot resume runs.'
            USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_rev FROM app.department_agent_revisions rev WHERE rev.id = v_run.published_revision_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Pinned revision not found for run.' USING ERRCODE = 'P0002';
    END IF;

    IF COALESCE(v_rev.config_snapshot->>'scope_mode', 'department_all') = 'selected_jurisdictions'
       AND NOT EXISTS (
           SELECT 1
           FROM app.staff_assignments sa
           WHERE sa.user_id = v_actor_id
             AND sa.is_active = true
             AND sa.role IN ('officer', 'admin')
             AND sa.department_id = v_run.department_id
             AND (
                 sa.jurisdiction_id IS NULL
                 OR EXISTS (
                     SELECT 1
                     FROM jsonb_array_elements_text(COALESCE(v_rev.config_snapshot->'jurisdiction_ids', '[]'::jsonb)) AS jid(val)
                     WHERE jid.val = sa.jurisdiction_id::text
                 )
             )
       ) THEN
        RAISE EXCEPTION 'Current jurisdiction assignment does not cover the pinned run scope.' USING ERRCODE = '42501';
    END IF;

    UPDATE app.department_ai_runs
    SET status = 'running',
        resumable = false,
        error_code = NULL,
        error_detail = NULL,
        started_at = now()
    WHERE id = p_run_id;

    UPDATE app.workflow_runs
    SET status = 'RUNNING', updated_at = now()
    WHERE id = v_run.workflow_run_id;

    IF v_run.workflow_job_id IS NOT NULL THEN
        UPDATE app.workflow_jobs
        SET status = 'LEASED',
            attempt_count = attempt_count + 1,
            lease_until = now() + interval '5 minutes',
            updated_at = now()
        WHERE id = v_run.workflow_job_id;
    END IF;

    SELECT t.grievance_id INTO v_grievance_id FROM app.department_ai_threads t WHERE t.id = v_run.thread_id;

    INSERT INTO app.execution_events (
        workflow_run_id, grievance_id, event_type, actor_kind, actor_id, correlation_id, safe_payload
    )
    VALUES (
        v_run.workflow_run_id,
        v_grievance_id,
        'department_ai.run_resumed',
        'agent',
        v_run.department_agent_id::text,
        v_run.correlation_id,
        jsonb_build_object(
            'run_id', p_run_id,
            'published_revision_id', v_run.published_revision_id,
            'published_revision_number', v_run.published_revision_number,
            'elapsed_active_ms', v_run.elapsed_active_ms
        )
    );

    RETURN QUERY SELECT
        v_run.id,
        v_run.thread_id,
        v_run.workflow_run_id,
        v_run.workflow_job_id,
        v_run.correlation_id,
        v_run.department_id,
        v_run.department_agent_id,
        v_run.published_revision_id,
        v_run.published_revision_number,
        v_rev.config_snapshot,
        v_agent.status,
        v_run.elapsed_active_ms;
END;
$function$;

CREATE OR REPLACE FUNCTION app.retry_grievance_employee_dispatch(p_ref_or_id text)
 RETURNS TABLE(grievance_id uuid, dispatch_status text, target_agent_id uuid, target_revision_id uuid, work_item_id uuid)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_actor_id uuid;
    v_g app.grievances%ROWTYPE;
    v_triage app.grievance_triage_runs%ROWTYPE;
    v_wi app.department_ai_work_items%ROWTYPE;
    v_disp RECORD;
    v_corr_id uuid := gen_random_uuid();
    v_wf_run_id uuid;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.' USING ERRCODE = '42501';
    END IF;

    BEGIN
        SELECT * INTO v_g FROM app.grievances g WHERE g.id = p_ref_or_id::uuid FOR UPDATE;
    EXCEPTION WHEN invalid_text_representation THEN
        SELECT * INTO v_g
        FROM app.grievances g
        WHERE upper(g.tracking_ref) = upper(trim(p_ref_or_id))
        FOR UPDATE;
    END;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Grievance not found.' USING ERRCODE = 'P0002';
    END IF;

    IF NOT app.is_platform_admin(v_actor_id) AND NOT EXISTS (
        SELECT 1 FROM app.staff_assignments sa
        WHERE sa.user_id = v_actor_id
          AND sa.is_active = true
          AND (sa.expires_at IS NULL OR sa.expires_at > now())
          AND sa.role IN ('officer', 'admin')
          AND sa.department_id = v_g.department_id
          AND (
              sa.jurisdiction_id IS NULL
              OR v_g.jurisdiction_id IS NULL
              OR sa.jurisdiction_id = v_g.jurisdiction_id
          )
    ) THEN
        RAISE EXCEPTION 'Not authorized to retry dispatch for this grievance.'
            USING ERRCODE = '42501';
    END IF;

    IF v_g.status IN ('CLOSED', 'REJECTED') THEN
        RAISE EXCEPTION 'Cannot retry dispatch for terminal grievance (%).', v_g.status
            USING ERRCODE = '22023';
    END IF;

    SELECT * INTO v_wi
    FROM app.department_ai_work_items wi
    WHERE wi.grievance_id = v_g.id
      AND wi.department_id = v_g.department_id
      AND wi.status IN ('COMPLETED', 'HANDLED', 'RUNNING', 'QUEUED_FOR_EMPLOYEE', 'WAITING_FOR_REVIEW')
    ORDER BY wi.updated_at DESC
    LIMIT 1;
    IF FOUND THEN
        RETURN QUERY SELECT
            v_g.id,
            'DISPATCHED_TO_EMPLOYEE'::text,
            v_wi.department_agent_id,
            v_wi.pinned_revision_id,
            v_wi.id;
        RETURN;
    END IF;

    SELECT * INTO v_triage
    FROM app.grievance_triage_runs tr
    WHERE tr.grievance_id = v_g.id
    ORDER BY tr.created_at DESC
    LIMIT 1;

    v_wf_run_id := v_triage.workflow_run_id;
    IF v_wf_run_id IS NULL THEN
        INSERT INTO app.workflow_runs (
            grievance_id, workflow_name, status, correlation_id, started_at
        )
        VALUES (v_g.id, 'grievance_dispatch_retry', 'RUNNING', v_corr_id, now())
        RETURNING id INTO v_wf_run_id;
    END IF;

    SELECT * INTO v_disp
    FROM app.dispatch_grievance_to_department_employee_in_tx(
        v_g.id,
        v_triage.id,
        v_g.department_id,
        v_wf_run_id,
        v_corr_id,
        v_actor_id
    );

    IF v_triage.id IS NOT NULL THEN
        UPDATE app.grievance_triage_runs
        SET dispatch_status = v_disp.dispatch_status,
            target_department_agent_id = v_disp.target_agent_id,
            target_agent_revision_id = v_disp.target_revision_id,
            dispatched_work_item_id = v_disp.work_item_id,
            requires_human_review = CASE
                WHEN v_disp.dispatch_status = 'DISPATCHED_TO_EMPLOYEE'
                     AND NOT v_g.is_sensitive
                     AND v_triage.validation_outcome = 'VALIDATED' THEN false
                ELSE v_triage.requires_human_review
            END
        WHERE id = v_triage.id;
    END IF;

    RETURN QUERY SELECT
        v_g.id,
        v_disp.dispatch_status,
        v_disp.target_agent_id,
        v_disp.target_revision_id,
        v_disp.work_item_id;
END;
$function$;

CREATE OR REPLACE FUNCTION app.start_department_ai_run(p_thread_id uuid, p_idempotency_key text DEFAULT NULL::text)
 RETURNS TABLE(run_id uuid, workflow_run_id uuid, workflow_job_id uuid, correlation_id uuid, department_id uuid, department_agent_id uuid, published_revision_id uuid, published_revision_number integer, config_snapshot jsonb, employee_status text, deduplicated boolean, existing_status text)
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
    v_actor_id uuid;
    v_thread app.department_ai_threads%ROWTYPE;
    v_agent app.department_agents%ROWTYPE;
    v_rev app.department_agent_revisions%ROWTYPE;
    v_existing app.department_ai_runs%ROWTYPE;
    v_wf_run_id uuid;
    v_wf_job_id uuid;
    v_corr_id uuid;
    v_run_id uuid;
BEGIN
    v_actor_id := app.current_actor_id();
    IF v_actor_id IS NULL THEN
        RAISE EXCEPTION 'Authenticated actor claim is required.' USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_thread
    FROM app.department_ai_threads t
    WHERE t.id = p_thread_id
    FOR UPDATE;

    IF NOT FOUND OR v_thread.owner_user_id <> v_actor_id THEN
        RAISE EXCEPTION 'Conversation thread not found or unauthorized.' USING ERRCODE = '42501';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM app.staff_assignments sa
        WHERE sa.user_id = v_actor_id
          AND sa.is_active = true
          AND sa.role IN ('officer', 'admin')
          AND sa.department_id = v_thread.department_id
    ) THEN
        RAISE EXCEPTION 'Active department staff assignment required.' USING ERRCODE = '42501';
    END IF;

    IF p_idempotency_key IS NOT NULL THEN
        SELECT * INTO v_existing
        FROM app.department_ai_runs r
        WHERE r.thread_id = p_thread_id
          AND r.idempotency_key = p_idempotency_key;
        IF FOUND THEN
            SELECT * INTO v_rev
            FROM app.department_agent_revisions rev
            WHERE rev.id = v_existing.published_revision_id;

            SELECT * INTO v_agent
            FROM app.department_agents da
            WHERE da.id = v_existing.department_agent_id;

            RETURN QUERY SELECT
                v_existing.id,
                v_existing.workflow_run_id,
                v_existing.workflow_job_id,
                v_existing.correlation_id,
                v_existing.department_id,
                v_existing.department_agent_id,
                v_existing.published_revision_id,
                v_existing.published_revision_number,
                v_rev.config_snapshot,
                v_agent.status,
                true,
                v_existing.status;
            RETURN;
        END IF;
    END IF;

    SELECT * INTO v_agent
    FROM app.department_agents da
    WHERE da.department_id = v_thread.department_id;

    IF NOT FOUND OR v_agent.active_published_revision_id IS NULL THEN
        RAISE EXCEPTION 'Department AI employee has no active published revision.' USING ERRCODE = 'P0002';
    END IF;

    IF v_agent.status <> 'active' THEN
        RAISE EXCEPTION 'Department AI employee is currently % and cannot accept runs.', v_agent.status
            USING ERRCODE = '42501';
    END IF;

    SELECT * INTO v_rev
    FROM app.department_agent_revisions rev
    WHERE rev.id = v_agent.active_published_revision_id;

    IF COALESCE(v_rev.config_snapshot->>'scope_mode', 'department_all') = 'selected_jurisdictions'
       AND NOT EXISTS (
           SELECT 1
           FROM app.staff_assignments sa
           WHERE sa.user_id = v_actor_id
             AND sa.is_active = true
             AND sa.role IN ('officer', 'admin')
             AND sa.department_id = v_thread.department_id
             AND (
                 sa.jurisdiction_id IS NULL
                 OR EXISTS (
                     SELECT 1
                     FROM jsonb_array_elements_text(COALESCE(v_rev.config_snapshot->'jurisdiction_ids', '[]'::jsonb)) AS jid(val)
                     WHERE jid.val = sa.jurisdiction_id::text
                 )
             )
       ) THEN
        RAISE EXCEPTION 'Published AI employee scope does not cover your jurisdiction.' USING ERRCODE = '42501';
    END IF;

    v_corr_id := gen_random_uuid();

    INSERT INTO app.workflow_runs (grievance_id, workflow_name, status, correlation_id, started_at)
    VALUES (v_thread.grievance_id, 'department_ai_turn', 'RUNNING', v_corr_id, now())
    RETURNING id INTO v_wf_run_id;

    INSERT INTO app.workflow_jobs (
        job_type, grievance_id, workflow_run_id, idempotency_key,
        status, attempt_count, lease_owner, lease_until
    )
    VALUES (
        'department_ai_turn',
        v_thread.grievance_id,
        v_wf_run_id,
        COALESCE(p_idempotency_key, v_corr_id::text),
        'LEASED',
        1,
        'department-ai-runtime',
        now() + interval '5 minutes'
    )
    RETURNING id INTO v_wf_job_id;

    INSERT INTO app.department_ai_runs (
        thread_id, department_id, department_agent_id,
        published_revision_id, published_revision_number,
        workflow_run_id, workflow_job_id, correlation_id,
        actor_user_id, idempotency_key, status,
        model_provider, model_name, started_at
    )
    VALUES (
        v_thread.id, v_thread.department_id, v_agent.id,
        v_rev.id, v_rev.revision_number,
        v_wf_run_id, v_wf_job_id, v_corr_id,
        v_actor_id, p_idempotency_key, 'running',
        COALESCE(v_rev.config_snapshot->>'model_provider', 'google_gemini'),
        COALESCE(v_rev.config_snapshot->>'model_name', 'gemini-2.5-flash'),
        now()
    )
    RETURNING id INTO v_run_id;

    INSERT INTO app.execution_events (
        workflow_run_id, grievance_id, event_type,
        actor_kind, actor_id, correlation_id, safe_payload
    )
    VALUES (
        v_wf_run_id,
        v_thread.grievance_id,
        'department_ai.run_started',
        'agent',
        v_agent.id::text,
        v_corr_id,
        jsonb_build_object(
            'run_id', v_run_id,
            'published_revision_id', v_rev.id,
            'published_revision_number', v_rev.revision_number,
            'model_provider', v_rev.config_snapshot->>'model_provider',
            'model_name', v_rev.config_snapshot->>'model_name'
        )
    );

    RETURN QUERY SELECT
        v_run_id,
        v_wf_run_id,
        v_wf_job_id,
        v_corr_id,
        v_thread.department_id,
        v_agent.id,
        v_rev.id,
        v_rev.revision_number,
        v_rev.config_snapshot,
        v_agent.status,
        false,
        'running'::text;
END;
$function$;

COMMIT;
