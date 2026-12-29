-- Fix SQLSTATE 42501 on app.contractor_communication_logs during contractor assignment
-- and milestone notification logging.
--
-- Root cause:
-- _record_comm_log() executes:
--   INSERT INTO app.contractor_communication_logs (...)
--   ON CONFLICT (idempotency_key) DO UPDATE
--       SET retry_count = app.contractor_communication_logs.retry_count
-- PostgreSQL requires UPDATE privilege on the updated column(s) whenever
-- ON CONFLICT ... DO UPDATE is used, even on initial non-conflicting inserts.
-- Migration 20261228000700 granted only SELECT, INSERT to `authenticated`.
--
-- Least-privilege fix:
-- Grant column-scoped UPDATE (retry_count) to `authenticated` so idempotent log
-- upserts succeed under existing RLS policy `contractor_comm_logs_staff_access`
-- (which restricts rows to authorized active department officers/admins and
-- platform admins), while preventing modification of immutable delivery log
-- fields (delivery_status, body_preview, recipient_masked, idempotency_key, etc.).

BEGIN;

GRANT UPDATE (retry_count) ON TABLE app.contractor_communication_logs TO authenticated;

COMMIT;

