# Phase 5 — Monitoring, Observability & Alerting Specification

Date: `2026-12-29`
**Privacy invariant:** Zero secrets, raw signatures, raw webhook bodies, emails, phone numbers, signed action links, or complaint text may appear in metrics, logs, traces, or alerts.

## 1. Verified Live SQL Monitoring Queries (`app.outbox_events` — exists on both local & hosted)

```sql
-- Outbox queue depth & oldest pending event age
SELECT delivery_status,
       count(*) AS event_count,
       max(EXTRACT(EPOCH FROM (now() - created_at))) AS max_age_seconds
FROM app.outbox_events
GROUP BY delivery_status;

-- Retries & exhausted failures (redacted error summary only)
SELECT id, event_type, correlation_id,
       COALESCE((safe_payload->>'_publish_attempts')::int, 0) AS attempts,
       safe_payload->>'_next_retry_at' AS next_retry_at,
       left(safe_payload->>'_last_error', 120) AS redacted_error
FROM app.outbox_events
WHERE delivery_status IN ('PENDING', 'FAILED')
  AND COALESCE((safe_payload->>'_publish_attempts')::int, 0) > 1
ORDER BY created_at DESC
LIMIT 50;

-- Durable HMAC verification volume & duplicates (last 24h)
SELECT count(*) AS verified_events,
       count(*) FILTER (WHERE created_at >= now() - interval '1 hour') AS last_hour
FROM app.outbox_events
WHERE aggregate_type = 'webhook_hmac_verification'
  AND created_at >= now() - interval '24 hours';
```

*(Note: `app.contractor_communication_logs` is present on hosted Supabase baseline but absent on local `127.0.0.1:54322` due to the 11 missing historical migrations; confirm exact live columns on hosted staging before attaching dashboards for per-channel Resend/Twilio/ElevenLabs counts.)*

## 2. Alert Thresholds

| Signal | Warning | Critical / Page | Response |
|---|---|---|---|
| Outbox `PENDING` backlog | > 50 rows or oldest > 5 min | > 200 rows or oldest > 15 min | Check worker process, DB connectivity, n8n availability |
| Outbox `FAILED` rate | >= 2% over 15 min | >= 5% over 15 min | Trigger rollback assessment (`MODE=python`) |
| HMAC `401` / `409` spikes | >= 5 in 5 min | >= 20 in 5 min | Inspect secret mismatch, clock skew, or replay probe |
| Provider callback `401` | >= 3 in 10 min | >= 10 in 10 min | Verify Twilio `--proxy-headers` URL & `ELEVENLABS_WEBHOOK_SECRET` |
| Resend / Twilio / ElevenLabs 5xx | >= 3 consecutive | >= 10 in 10 min | Halt expansion; stay in retry backoff |
| Database / `/health` failure | 1 probe fail | 2 consecutive fails | Fail over / inspect Supabase health |
| n8n Error Handler (`PC6tRjVuwOOkIwH8`) escalations | >= 3 in 15 min | >= 10 in 15 min | Inspect redacted `error_class` (`RETRYABLE` vs `PERMANENT`) |
| Duplicate event attempts | > 5% of total | > 15% of total | Check worker restart / lease duration |

## 3. Correlation & Observability

- Propagate `correlation_id` and `event_id` across `app.outbox_events` -> `X-Correlation-Id` / `X-Event-Id` headers -> n8n workflows -> `resolve-dispatch` / `delivery-status` / `escalation`.
- Export only counts, status enums, latencies, `event_id`, and `correlation_id` to Langfuse / Arize / logs.
