-- Additive migration: Explicit dispatch epoch/task bindings, scoped wait identity,
-- reply disposition provenance, and durable fair mailbox polling cursors.
--
-- Goals:
-- 1. Bind every outbound dispatch to its authoritative epoch, task_revision, and
--    supersession lifecycle so stale/reassigned/reopened replies can never mutate
--    active work orders, waits, or thread cursors.
-- 2. Bind workflow waits to explicit task_id and dispatch_id columns so wakes never
--    spill across multiple work orders sharing a thread.
-- 3. Record reply_evaluated_at on intake items and last_polled_at on dispatches/comms
--    plus durable poll cursors on mailbox connections so polling never starves older
--    threads or gets stuck on the oldest 100 intake items across worker restarts.

BEGIN;

-- 1. Explicit epoch/revision/supersession bindings + fair polling timestamp on dispatches
ALTER TABLE app.v4_dispatch_records
    ADD COLUMN IF NOT EXISTS pinned_epoch integer NULL CHECK (pinned_epoch IS NULL OR pinned_epoch >= 1),
    ADD COLUMN IF NOT EXISTS pinned_task_revision integer NULL CHECK (pinned_task_revision IS NULL OR pinned_task_revision >= 1),
    ADD COLUMN IF NOT EXISTS is_superseded boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS superseded_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS superseded_reason text NULL,
    ADD COLUMN IF NOT EXISTS last_reply_polled_at timestamptz NULL;

CREATE INDEX IF NOT EXISTS idx_v4_dispatch_poll_fair
    ON app.v4_dispatch_records (department_id, last_reply_polled_at ASC NULLS FIRST, commitment_due_at ASC NULLS LAST)
    WHERE send_status IN ('SENT', 'RECONCILED_ALREADY_SENT')
      AND is_superseded = false
      AND provider_thread_id IS NOT NULL;

-- Safe one-time backfill strictly for single-epoch active records (leaves multi-epoch NULL/fail-closed)
UPDATE app.v4_dispatch_records d
SET pinned_epoch = t.epoch
FROM app.v4_workflow_threads t
WHERE d.pinned_epoch IS NULL
  AND (t.grievance_id::text = d.case_id OR t.case_id = d.case_id)
  AND t.epoch = 1;

UPDATE app.v4_dispatch_records d
SET pinned_task_revision = w.task_revision
FROM app.v4_work_order_tasks w
WHERE d.pinned_task_revision IS NULL
  AND d.is_superseded = false
  AND w.case_id = d.case_id
  AND w.task_id = d.task_id;

-- 2. Explicit task_id & dispatch_id scope columns on workflow waits
ALTER TABLE app.v4_workflow_waits
    ADD COLUMN IF NOT EXISTS task_id text NULL,
    ADD COLUMN IF NOT EXISTS dispatch_id uuid NULL REFERENCES app.v4_dispatch_records(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_v4_waits_active_dispatch
    ON app.v4_workflow_waits (thread_id, task_id, pinned_epoch, status)
    WHERE status = 'WAITING';

-- Safe one-time backfill by exact join to unsuperseded dispatch records (no runtime ID parsing)
UPDATE app.v4_workflow_waits w
SET task_id = d.task_id,
    dispatch_id = d.id
FROM app.v4_dispatch_records d
WHERE w.task_id IS NULL
  AND w.resume_event_kind = 'contractor.reply_correlated'
  AND w.case_id = d.case_id
  AND d.is_superseded = false
  AND (w.cycle_id = 'ack:' || d.task_id OR w.cycle_id = 'commit:' || d.task_id);

-- 3. Disposition provenance on reply classifications
ALTER TABLE app.v4_reply_classifications
    ADD COLUMN IF NOT EXISTS correlation_epoch integer NULL CHECK (correlation_epoch IS NULL OR correlation_epoch >= 1),
    ADD COLUMN IF NOT EXISTS expected_task_id text NULL,
    ADD COLUMN IF NOT EXISTS expected_task_revision integer NULL CHECK (expected_task_revision IS NULL OR expected_task_revision >= 1),
    ADD COLUMN IF NOT EXISTS disposition_reason text NULL,
    ADD COLUMN IF NOT EXISTS match_basis text NULL;

-- 4. Durable poll progress cursors on mailbox connections
ALTER TABLE app.department_mailbox_connections
    ADD COLUMN IF NOT EXISTS reply_poll_thread_cursor_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS reply_poll_intake_cursor_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS reply_poll_intake_cursor_id uuid NULL;

-- 5. Direct dispatch FK & fair poll timestamp on outbound communications
ALTER TABLE app.field_work_communications
    ADD COLUMN IF NOT EXISTS dispatch_id uuid NULL REFERENCES app.v4_dispatch_records(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS last_polled_at timestamptz NULL;

CREATE INDEX IF NOT EXISTS idx_fwc_outbound_poll_fair
    ON app.field_work_communications (department_id, last_polled_at ASC NULLS FIRST, created_at ASC)
    WHERE direction = 'outbound'
      AND delivery_status IN ('SENT', 'RECONCILED_ALREADY_SENT')
      AND provider_thread_id IS NOT NULL;

UPDATE app.field_work_communications c
SET dispatch_id = d.id
FROM app.v4_dispatch_records d
WHERE c.direction = 'outbound'
  AND c.dispatch_id IS NULL
  AND c.rfc822_message_id IS NOT NULL
  AND d.rfc822_message_id = c.rfc822_message_id;

-- 6. Durable intake evaluation watermark so ignored/repeated/late replies never starve new mail
ALTER TABLE app.department_email_intake_items
    ADD COLUMN IF NOT EXISTS reply_evaluated_at timestamptz NULL;

CREATE INDEX IF NOT EXISTS idx_intake_pending_reply_eval
    ON app.department_email_intake_items (mailbox_connection_id, received_at ASC, id ASC)
    WHERE reply_evaluated_at IS NULL;

COMMIT;
