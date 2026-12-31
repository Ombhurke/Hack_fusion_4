# LokSuno Stage 4 — Final Monitoring & Alerting Readiness

Date: `2026-12-29`

## Readiness Classification
- **Structured SQL Queries (`app.outbox_events` & `app.webhook_hmac_replays`):** **Verified ready** (columns verified on local `127.0.0.1:54322`).
- **Health & Readiness Probes (`/health`, `/api/v1/health`, `/api/v1/communications/readiness`):** **Verified ready** locally (`200 OK`, boolean-only, zero secrets).
- **Per-channel Dashboard Queries (`app.contractor_communication_logs`):** **Blocked on hosted staging** (table belongs to the 11 missing historical hosted migrations; absent locally).
- **External Alerting / Paging Sink (Slack / PagerDuty / Cloud Monitoring):** **Waiting for user action** (no hosted monitoring sink provisioned yet).

## Verified Core Queries (Zero PII / Zero Secrets)
- Outbox queue depth & oldest pending age: see `PHASE_5_MONITORING_AND_ALERTING.md` (`app.outbox_events` grouped by `delivery_status`).
- HMAC replay ledger growth: `SELECT count(*), count(*) FILTER (WHERE expires_at <= now()) AS expired FROM app.webhook_hmac_replays;`
- Alerts with minimum counts/windows: `PENDING > 50` / `>5m` (warn), `>200` / `>15m` (page); `FAILED >= 2%` over 15m (warn), `>= 5%` (page + rollback); HMAC `401`/`409` `>= 5` in 5m (warn), `>= 20` (page); callback `401 >= 3` in 10m (warn), `>= 10` (page); Error Handler escalations `>= 3` in 15m (warn), `>= 10` (page).
