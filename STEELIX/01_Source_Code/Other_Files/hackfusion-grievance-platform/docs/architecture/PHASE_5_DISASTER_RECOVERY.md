# Phase 5 — Disaster Recovery & Reliability Design

Date: `2026-12-29`

| Failure Scenario | Built-In Defense | Recovery Procedure |
|---|---|---|
| **Worker crash mid-dispatch** | Lease fencing (`_lease_owner`, `_lease_until=120s`, `FOR UPDATE SKIP LOCKED`) | Next healthy worker automatically reclaims once `_lease_until` elapses; wrong-owner completion writes are ignored |
| **Transient n8n / provider 429 or 5xx** | Exponential backoff (`min(3600, 2**n * 30)` s, `max_attempts=5`) | Remains `PENDING` until retry budget exhausted -> `FAILED` with redacted `_last_error`; operator can safely reset to `PENDING` after outage |
| **Webhook replay / tampered payload** | `X-LokSuno-Signature` 300s window + durable `app.outbox_events` `body_sha256` hash | Exact replay returns `200 duplicate=True` (no double send); mutated payload with same `event_id` returns `409 Conflict` |
| **Provider callback replay** | Deterministic `idempotency_key` (`twilio-cb:<sid>:<status>`, worker ack keys) | Duplicate callbacks safely ignored without overwriting terminal `ACCEPTED`/`DECLINED` state |
| **n8n Cloud outage / trial expiry** | Rollback flag `COMMUNICATION_ORCHESTRATOR_MODE=python` + all 12 workflow JSONs backed up in `n8n/workflows/` & `n8n/backups/phase3/` | Flip mode to `python` (outbox keeps pending events durable) or import backed-up JSONs into self-hosted Docker n8n |
| **Database outage / corruption** | Supabase PITR + pre-migration `pg_dump` snapshot | Restore PITR snapshot to isolated instance first, verify row counts & RLS, then promote |
| **Compromised credential** | All secrets stored outside source/workflow JSON (host env + encrypted n8n Credentials) | Rotate in provider dashboard -> update host env & n8n Credential UI -> verify `/api/v1/communications/readiness` |

## Targets (Post-Deployment)
- **RTO (comms cutover rollback):** `< 5 minutes` (switch `MODE=python` + unpublish `qPvOXdIZInnHtfsI`).
- **RPO (outbox durability):** `0` committed domain events lost (transactional `app.outbox_events` + PITR).
