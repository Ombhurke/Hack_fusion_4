# Phase 4B — FastAPI Staging Backend Report

Date: `2026-12-29`

## 1. Hosted Deployment Status

- **Public HTTPS staging FastAPI endpoint:** **Not yet deployed** (blocked on user approval for hosting/project & domain).
- **Available CLI check:** `gcloud` is installed (account signed in, **no project configured**); `railway`, `flyctl`, `render`, `cloudflared`, and `ngrok` are not installed.
- **No paid resources were provisioned and no fabricated staging URLs were created.**

## 2. Deployment Artifacts Prepared

- [Dockerfile.staging](../../infrastructure/deployment/Dockerfile.staging): Python 3.12-slim container running `uvicorn app.main:app --proxy-headers --forwarded-allow-ips=*` (required behind TLS termination so `X-Twilio-Signature` validates the true `https://` URL).
- [staging.env.example](../../infrastructure/deployment/staging.env.example): Zero-secret staging environment template pointing strictly to `https://grievance.app.n8n.cloud/webhook/staging/loksuno/communications`, `COMMUNICATION_ORCHESTRATOR_MODE=shadow`, and `EMAIL_DELIVERY_MODE=sandbox`.

## 3. Verified Backend Endpoints (Tested Locally via FastAPI `TestClient` + Postgres `127.0.0.1:54322`)

| Endpoint | Auth | Verified Behavior |
|---|---|---|
| `POST /internal/communications/verify-webhook` | Internal Bearer (`COMMUNICATIONS_INTERNAL_TOKEN`) | `200 valid=True` on valid HMAC-SHA256, `200 duplicate=True` on identical replay, `409 Conflict` on tampered payload with same `event_id`, `401` on invalid/missing/stale signature |
| `POST /internal/communications/resolve-dispatch` | Internal Bearer | Resolves citizen/officer/field_delegate/contractor strictly from Postgres; fail-closed on revoked/missing consent and expired assignments |
| `POST /internal/communications/delivery-status` | Internal Bearer | Strict Pydantic `extra="forbid"` (`SENT`/`FAILED` enum); idempotent |
| `POST /internal/communications/escalation` | Internal Bearer | Idempotent officer escalation |
| `GET /internal/assignments/{id}/communication-state` | Internal Bearer | Returns authoritative ack state & calling-window flags |
| `POST /api/v1/communications/webhooks/twilio/status` | `X-Twilio-Signature` (HMAC-SHA1) | `401` unsigned, `200 DELIVERED` signed |
| `POST /api/v1/communications/webhooks/elevenlabs/decision` & `/post-call` | `ElevenLabs-Signature` (HMAC-SHA256) | `401` unsigned/stale, `200` signed |
| `GET /api/v1/communications/readiness` | Public | Boolean-only flags; zero secret values exposed |
