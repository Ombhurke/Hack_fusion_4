# Phase 4A — Authoritative Backend-Assisted HMAC Verification Implementation

Date: `2026-12-29`

## 1. Problem & Signing Contract Preserved

n8n Cloud cannot bind an encrypted credential to the `Crypto` node's `secret` field (`n8n-skills` v`1.3.0` `CUSTOM_CREDENTIALS.md`), and the free trial does not expose `$env.*` or `$vars.*`. Static `X-HackFusion-Webhook-Secret` header auth is NOT equivalent to HMAC-SHA256.

**Exact backend signing contract preserved (`backend/app/features/communications/security.py`):**
- Header: `X-LokSuno-Signature: t=<unix_epoch>,v1=<64-hex-hmac-sha256>`
- Signed message: `f"{timestamp}.".encode("ascii") + exact_raw_body_bytes`
- Secret: `N8N_WEBHOOK_SECRET` (>=16 chars, held exclusively by FastAPI)
- Replay tolerance: `<= 300` seconds (`abs(now - ts) <= 300`)
- Comparison: constant-time `hmac.compare_digest`

## 2. Backend Implementation (Zero New Tables or Migrations)

| File | Change |
|---|---|
| `backend/app/features/communications/security.py` | Added `verify_n8n_webhook_signature()` returning `(timestamp, body_sha256_hex)` or raising `CommunicationAuthError` without exposing secret, signature, or body. |
| `backend/app/features/communications/schemas.py` | Added strict Pydantic v2 (`extra="forbid"`) `VerifyWebhookRequest` and `VerifyWebhookResponse`. |
| `backend/app/features/communications/n8n_client.py` | Added `EventPayloadConflictError` and `record_verified_webhook()` on `CommunicationRepository` and `InMemoryCommunicationRepository`. |
| `backend/app/features/communications/postgres_repository.py` | Implemented `record_verified_webhook()` atomically against existing live `app.outbox_events` (`UNIQUE idempotency_key`): `idempotency_key = "hmac-verify:<event_id>"`, `aggregate_type = 'webhook_hmac_verification'`, `safe_payload = {"body_sha256": ..., "verified_timestamp": ...}`. Same hash -> `duplicate=True`; different hash -> raises `EventPayloadConflictError` (`409 Conflict`). |
| `backend/app/features/communications/service.py` | Added `verify_inbound_webhook()` (logs only `event_id`, `duplicate`, `ts` — never secret, signature, raw body, or PII). |
| `backend/app/features/communications/router.py` | Added protected `POST /internal/communications/verify-webhook` (`_require_internal_auth`; `401` on invalid/missing/stale signature, `409` on payload mismatch, `200` on valid/idempotent replay). |

## 3. n8n Cloud Ingress Wiring

- Updated **`HackFusion Communications Dispatcher` (`qPvOXdIZInnHtfsI`, now 10 nodes, `active: false`, `not_published`)**:
  - Preserves defense-in-depth `headerAuth` (`KgznHmNPYz8qQfpf`) AND `Validate HMAC Header & Schema` format/replay check.
  - Added **`Verify HMAC With Backend`** (`POST https://REPLACE_WITH_PUBLIC_API_BASE_URL/internal/communications/verify-webhook`, credential **`LokSuno Backend API` `QCs0ddl5yoTKsHI2`**) passing `raw_body`, `signature_header`, `event_id`, `correlation_id`.
  - Added **`Is HMAC Verified & Non-Duplicate?`** -> **`Prepare Verified Router Payload`** (strips `raw_body` and caller PII) -> **`Forward To Central Notification Router`** (`2U55qHY1Tj05dw8Q`).
  - Valid duplicate replay returns `200 duplicate_ignored` cleanly.
- Synced 1:1 to `n8n/workflows/00_hackfusion_communications_dispatcher.json` (`COMPAT_ISSUES=[]`, `findings=[]`).

## 4. Verification Results

- `test_verify_webhook_accepts_valid_replays_same_hash_and_rejects_tamper_and_secrets_in_logs` — **Passed** (200 valid, 200 duplicate, 409 tampered payload with same `event_id`, 401 missing internal auth, 401/422 bad/malformed/stale signatures, zero secrets/signatures/bodies in logs).
- `test_postgres_record_verified_webhook_durable_idempotency_and_conflict` — **Passed** against isolated local Supabase PostgreSQL `127.0.0.1:54322` (rolled-back transaction).
- **Live Cloud -> Backend verification:** **Blocked** until `https://REPLACE_WITH_PUBLIC_API_BASE_URL` is replaced by a deployed HTTPS FastAPI URL.
