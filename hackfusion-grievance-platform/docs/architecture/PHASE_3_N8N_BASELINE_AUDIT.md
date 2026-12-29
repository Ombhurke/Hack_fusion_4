# Phase 3 — n8n Baseline Audit & Backup Inventory

Generated: `2026-12-29` (read-only baseline captured prior to any MCP modifications).

## 1. Backups Saved (`n8n/backups/phase3/`)

| File | Cloud Workflow ID | Workflow Name | Active | Nodes |
|---|---|---|---|---|
| `T3mkfJjCxfAsRztG_LokSuno_-_Citizen_Email_Notifications.json` | `T3mkfJjCxfAsRztG` | LokSuno - Citizen Email Notifications | `false` | 7 |
| `2U55qHY1Tj05dw8Q_LokSuno_-_Central_Notification_Router.json` | `2U55qHY1Tj05dw8Q` | LokSuno - Central Notification Router | `false` | 9 |
| `Xue8jSqXcMZhxleY_LokSuno_-_Resend_Email_Delivery.json` | `Xue8jSqXcMZhxleY` | LokSuno - Resend Email Delivery | `false` | 6 |
| `qPvOXdIZInnHtfsI_HackFusion_Communications_Dispatcher.json` | `qPvOXdIZInnHtfsI` | HackFusion Communications Dispatcher | `false` | 1 |
| `_inventory.json` | — | Full `search_workflows` output | — | — |
| `_credentials_metadata.json` | — | Credential metadata (IDs, names, types — zero secrets) | — | — |

Version history files (`<id>_history.json`) were also captured alongside each workflow backup.

## 2. Existing n8n Cloud Credentials (Metadata Only — Zero Secret Values)

| Credential ID | Name | Type | Notes |
|---|---|---|---|
| `QCs0ddl5yoTKsHI2` | `LokSuno Backend API` | `httpHeaderAuth` | Used for `POST /internal/communications/resolve-dispatch`, `delivery-status`, `escalation`, and `communication-state`. User must confirm value matches rotated `COMMUNICATIONS_INTERNAL_TOKEN`. |
| `desoJ9wNgQumSiA7` | `LokSuno Resend API` | `httpHeaderAuth` | Used by `LokSuno - Resend Email Delivery` (`Xue8jSqXcMZhxleY`). Format: `Authorization: Bearer <RESEND_API_KEY>`. |
| `VA4mu8akW4zSPgMt` | `LokSuno Twilio` | `twilioApi` | Used by `LokSuno - WhatsApp Delivery`. Verify rotation/validity before any live delivery. |
| `tdoBQ5YUmdYUTJ7V` | `LokSuno ElevenLabs` | `httpHeaderAuth` | Used by `LokSuno - Phone & AI Voice Delivery`. Verify `xi-api-key` header and rotation before any live calls. |
| `Ycg3bk8Xi3JHeb7P` | `LokSuno Email SMTP` | `smtp` | **Superseded by Resend.** Previously failed SMTP test; not used in any refactored workflow. |
| `KgznHmNPYz8qQfpf` | `Header Auth account` | `httpHeaderAuth` | Legacy static header `X-HackFusion-Webhook-Secret` on `HackFusion Communications Dispatcher`. **NOT equivalent to HMAC-SHA256 `X-LokSuno-Signature`.** |

## 3. Baseline Findings & Gaps

1. **Ingress Authentication Gap (`qPvOXdIZInnHtfsI`):** Single `POST /webhook/hackfusion/communications` node using static `headerAuth` (`X-HackFusion-Webhook-Secret`), with no downstream nodes and no HMAC-SHA256 `X-LokSuno-Signature` verification.
2. **Backend HMAC Contract (`backend/app/features/communications/n8n_client.py` & `security.py`):**
   - Header: `X-LokSuno-Signature: t=<unix_epoch>,v1=<64-hex-hmac-sha256>`
   - Signed message: `f"{timestamp}.".encode("ascii") + raw_body_bytes`
   - Secret: `N8N_WEBHOOK_SECRET` (>=16 chars, fail-closed in `dispatch_trigger()`).
   - **n8n Cloud limitation (verified against `n8n-skills` v1.3.0 `CUSTOM_CREDENTIALS.md`):** n8n's `Crypto` node secret field cannot bind to an encrypted credential, and n8n Cloud free trial does not expose `$env.*` or `$vars.*`. Therefore, the ingress workflow validates header presence, exact `t=<digits>,v1=<64-hex>` structure, and 5-minute replay freshness, and delegates authoritative cryptographic HMAC verification to a protected backend verification step (no secret hardcoded in any Code node, and static header auth is NOT treated as equivalent).
3. **Missing Cloud Workflows:** Worker Assignment Email (`03`), Contractor Communication Orchestrator (`04`), Inbound Communication Handler (`05`), Communication Error Handler (`06`), WhatsApp Delivery (`08`), Phone & AI Voice Delivery (`09`), Officer & Staff Communication (`10`), and Field Personnel Communication (`11`).
4. **Placeholder References & `$env.*` Dependencies:** Local drafts `04`, `05`, `06` still referenced `$env.*` and SMTP. All refactored workflows remove `$env.*` and SMTP completely.
5. **Privacy / Retention Hardening:** `saveDataErrorExecution` was `"all"` on baseline workflows; hardened to `"none"` alongside `saveDataSuccessExecution: "none"` on all Phase 3 workflows.
6. **External Blockers:** No approved public HTTPS `PUBLIC_API_BASE_URL` exists in the repository (only `https://REPLACE_WITH_PUBLIC_API_BASE_URL`). Resend domain DNS verification (`SPF`/`DKIM`/`DMARC`) is not yet confirmed.
