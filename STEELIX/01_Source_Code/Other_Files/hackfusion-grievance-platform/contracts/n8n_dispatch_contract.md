# LokSuno → n8n Outbound Dispatch Webhook Contract

Status: **Draft contract — delivery DISABLED by default (`N8N_DISPATCH_ENABLED=false`)**  
Owner of n8n workflow: **SOUL** (`n8n-local-runtime/LokSuno_Department_Action_Dispatch.json`)  
Owner of backend emitter: **LokSuno backend / durable `workflow_worker`**

> [!IMPORTANT]
> n8n is the **external automation transport** only. It is **not** policy authority and does **not** replace LokSuno's canonical case state machine, `category_master` gatekeeper, `v4_workflow_threads`, or `AI_SYSTEM` audit trail.

## 1. Endpoint

- **Method:** `POST`
- **URL:** `http://127.0.0.1:5678/webhook/loksuno-dispatch`
- **Content-Type:** `application/json`
- **Local-only guard:** Must pass `backend/scripts/check_local_target.py` (loopback host only) in local compliance mode.

## 2. Outbound Request Payload

```json
{
  "event_id": "evt-a7f4c210-9c31-4f88-90b5-0f7b12345678",
  "event_type": "GRIEVANCE_ROUTED",
  "tracking_ref": "LS-2026-ABCDEF12",
  "department_id": "D002",
  "mock_webhook_id": "MOCK-WEBHOOK-D002",
  "case_version": 3,
  "work_order_id": "wo-internal-LS-2026-ABCDEF12-e1"
}
```

### Field specification

| Field | Type | Required | Description |
| :--- | :--- | :--- | :--- |
| `event_id` | string (UUID or stable key) | Yes | Deterministic idempotency key for this dispatch attempt. Replays carry the same `event_id`. |
| `event_type` | enum string | Yes | One of: `GRIEVANCE_ROUTED`, `WORK_ORDER_DISPATCHED`, `SLA_ESCALATION_ALERT`, `CASE_AUTO_RESOLVED`, `CASE_RESOLVED`, `CASE_DISPUTED_REOPENED`. |
| `tracking_ref` | string | Yes | Citizen-facing grievance reference (unique per grievance, never merged). |
| `department_id` | string (`D001`–`D020`) | Yes | Canonical department ID from `department_directory.csv`. |
| `mock_webhook_id` | string (`MOCK-WEBHOOK-Dxxx`) | Yes | Exact placeholder webhook ID from `department_directory.csv` (never a real external endpoint). |
| `case_version` | integer (`>= 1`) | Yes | Canonical grievance row version at emission time (prevents stale/out-of-order overwrites). |
| `work_order_id` | string | Optional | Included when event is tied to a specific work order (e.g., `WORK_ORDER_DISPATCHED`). |

### Privacy & Security Constraints

- **No PII:** Never include citizen name, email, phone number, auth user ID, exact GPS coordinates, raw attachment bytes, or full sensitive complaint narratives.
- **Idempotency Header:** Also send `X-LokSuno-Event-Id: <event_id>` and `X-LokSuno-Case-Version: <case_version>`.
- **Optional HMAC (Phase 7):** When agreed with SOUL, sign raw body with `X-LokSuno-Signature: sha256=<hex>` using a local shared secret (`N8N_DISPATCH_SIGNING_SECRET`).
- **Sensitive cases:** For `sensitive=true` or `identity_hiding=true` categories, only emit minimal routing/escalation metadata (`event_type` never `CASE_AUTO_RESOLVED`).

## 3. Proposed Synchronous Response Contract (to verify with SOUL)

### Accepted (`200 OK` or `202 Accepted`)

```json
{
  "ok": true,
  "event_id": "evt-a7f4c210-9c31-4f88-90b5-0f7b12345678",
  "receipt_id": "n8n-exec-12345",
  "status": "ACCEPTED",
  "mock_webhook_id": "MOCK-WEBHOOK-D002",
  "received_at": "2026-12-28T06:45:00Z"
}
```

### Duplicate replay (`200 OK` or `409 Conflict` with idempotent ack)

```json
{
  "ok": true,
  "event_id": "evt-a7f4c210-9c31-4f88-90b5-0f7b12345678",
  "receipt_id": "n8n-exec-12345",
  "status": "DUPLICATE_IGNORED"
}
```

### Retryable failure (`429`, `5xx`, or timeout)

Backend worker records attempt receipt, increments backoff retry (bounded `N8N_DISPATCH_MAX_RETRIES=3`), and preserves canonical case state unaffected. Exhausted retries surface as a durable `FAILED` dispatch record for operator visibility.

### Non-retryable failure (`400`, `404`, `422`)

Backend does not blind-retry; records `REJECTED` receipt with HTTP status and sanitized error summary, and marks webhook dispatch as requiring configuration review.

## 4. Verification Gate Before Enabling

Keep `N8N_DISPATCH_ENABLED=false` until SOUL confirms:
1. Exact webhook path (`POST http://127.0.0.1:5678/webhook/loksuno-dispatch`) is active in `n8n-local-runtime`.
2. Required vs optional fields match the workflow's validator node.
3. Exact response JSON fields (`ok`, `receipt_id`, `status`) and duplicate-handling status code.
4. Whether HMAC signature header validation is required.
