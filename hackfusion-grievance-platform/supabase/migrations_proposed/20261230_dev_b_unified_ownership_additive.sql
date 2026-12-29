-- PROPOSED ADDITIVE MIGRATION ONLY — FOR DEV A (MIGRATION OWNER) REVIEW.
-- DO NOT APPLY TO HOSTED SUPABASE WITHOUT EXPLICIT APPROVAL.
-- Phase 3 Dev B: explicit operational ownership binding, confirmation waiver columns,
-- and explicit WhatsApp dispatch origin binding (preserving all existing rows & checks).

-- 1. Group 4 work orders: explicit incident root + V4 task + policy + waiver metadata
ALTER TABLE app.work_orders
    ADD COLUMN IF NOT EXISTS incident_id text NULL,
    ADD COLUMN IF NOT EXISTS v4_task_id text NULL,
    ADD COLUMN IF NOT EXISTS policy_version text NULL,
    ADD COLUMN IF NOT EXISTS confirmation_waived boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS waiver_reason text NULL,
    ADD COLUMN IF NOT EXISTS waiver_actor_id uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS waiver_at timestamptz NULL;

-- Enforce at most ONE active physical work order per confirmed shared incident
CREATE UNIQUE INDEX IF NOT EXISTS uq_work_order_active_incident
    ON app.work_orders (incident_id)
    WHERE incident_id IS NOT NULL
      AND status NOT IN ('COMPLETED', 'CANCELLED', 'REASSIGNED');

-- 2. Group 3 contractor assignments: confirmation waiver + planner intent link
ALTER TABLE app.contractor_assignments
    ADD COLUMN IF NOT EXISTS confirmation_waived boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS waiver_reason text NULL,
    ADD COLUMN IF NOT EXISTS waiver_actor_id uuid NULL REFERENCES auth.users(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS waiver_at timestamptz NULL,
    ADD COLUMN IF NOT EXISTS phone_fallback_intent_id text NULL;

-- Optional CHECK note: keeping 'PENDING_CONFIRMATION' / 'ASSIGNED' valid until team approves
-- adding 'CONFIRMATION_WAIVED' to existing status CHECK constraints.

-- 3. Shared WhatsApp outbox: explicit typed dispatch origin (eliminates UUID-collision guessing)
ALTER TABLE app.whatsapp_dispatches
    ADD COLUMN IF NOT EXISTS dispatch_origin_kind text NULL CHECK (
        dispatch_origin_kind IS NULL OR dispatch_origin_kind IN (
            'contractor_assignment',
            'v4_work_order_task',
            'citizen_verification',
            'grievance_notification',
            'unverified_legacy'
        )
    ),
    ADD COLUMN IF NOT EXISTS contractor_assignment_id uuid NULL
        REFERENCES app.contractor_assignments(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_whatsapp_dispatches_explicit_assignment
    ON app.whatsapp_dispatches (contractor_assignment_id)
    WHERE contractor_assignment_id IS NOT NULL;
