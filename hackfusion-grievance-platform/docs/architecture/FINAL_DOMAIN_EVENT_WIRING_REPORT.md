# Final Domain Event Wiring Report

Date: `2026-12-29`

## Architecture (`20261229000500_transactional_outbox_emit_rpc.sql`)

Direct `INSERT` on `app.outbox_events` is intentionally granted ONLY to `loksuno_service_worker` (RLS blocks `authenticated` citizen/officer sessions). To preserve least privilege while guaranteeing atomic same-transaction event emission:

- `app.emit_outbox_event_secure(...)` is a `SECURITY DEFINER` RPC (`SET search_path = app, pg_temp`).
- `EXECUTE` granted to `authenticated` and `loksuno_service_worker` ONLY (`anon`/`PUBLIC` revoked).
- Enforces strict allowlist of 15 canonical `event_type` values (blocks `webhook.hmac_verified` and arbitrary strings).
- Rejects forbidden sensitive keys in `safe_payload` (`email`, `recipient_email`, `phone`, `phone_e164`, `whatsapp_e164`, `raw_complaint_text`, `password`, `token`, `secret`, `api_key`, `signature`, `raw_body`).
- Uses `ON CONFLICT (idempotency_key) DO NOTHING` and runs inside the caller's DB transaction via `SAVEPOINT`.

## Integrated Core Write Handlers

| File | Event(s) Emitted | Idempotency Key Pattern |
|---|---|---|
| `backend/app/services/grievance_intake_service.py` | `grievance.submitted` | `grievance.submitted:<grievance_id>` |
| `backend/app/features/assignments/service.py` | `grievance.assigned`, `field.delegation_created` | `grievance.assigned:<grievance_id>:<assignment_id>`, `field.delegation_created:<delegation_id>` |
| `backend/app/features/reassignment/service.py` | `grievance.reassigned` | `grievance.reassigned:<grievance_id>:<assignment_id>` |
| `backend/app/features/status_transitions/service.py` | `grievance.status_changed`, `grievance.resolved`, `grievance.disputed`, `sla.escalated` | `<event_type>:<grievance_id>:v<next_version>` |
| `backend/app/features/sla_escalation/service.py` | `sla.escalated` | `sla.escalated:<idem_key>` |

Verified on `127.0.0.1:54322`: `EMIT_RPC_ACL(anon,auth,worker): (False, True, True)`, disallowed events raise, PII keys raise, idempotent duplicate returns `None`, and rollback leaves `0` rows in `app.outbox_events`.
*(Note: contractor acknowledgement/decision and work-order write tables belong partly to the hosted-only schema; those flows remain wired via `communications/service.py` and require hosted staging parity before final direct-table hookup.)*
