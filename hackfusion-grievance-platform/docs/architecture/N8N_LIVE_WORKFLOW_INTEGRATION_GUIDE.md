# LokSuno — Live n8n Cloud Workflow & Python Integration Guide

> **Branch:** `feat/phase0-comms-reconciliation`
> **n8n Cloud Instance:** `https://grievance.app.n8n.cloud`
> **Status:** All 3 live communication channels verified end-to-end (manual sandbox tests). All canonical workflows remain **`active: false` / `not_published`** with privacy-preserving execution settings (`saveDataSuccessExecution: "none"`, `saveDataErrorExecution: "none"`, `saveManualExecutions: false`).
> **Purpose:** Reference guide for integrating this n8n orchestration layer with the teammate's Python scripts on `origin/master` (`loksuno-voice/voice.py`, `inbound.py`, `whatsapp_handoff.py`, email utilities) during the later merge/integration phase.

---

## 1. End-to-End Architecture

Backend (`FastAPI` + `Supabase PostgreSQL`) remains the **single source of truth** for grievances, assignments, consent, recipient resolution, and delivery state. **n8n Cloud** is the communication orchestration and channel-delivery layer.

```mermaid
flowchart LR
    Backend["FastAPI Backend + Transactional Outbox"]
    Disp["00 Dispatcher (qPvOXdIZInnHtfsI)"]
    Router["01 Central Notification Router (2U55qHY1Tj05dw8Q)"]
    Orch["04 Contractor Orchestrator (yP3wkUHeHR6lwTst)"]
    Citizen["02 Citizen Email (T3mkfJjCxfAsRztG)"]
    Officer["10 Officer & Staff (6p1vRiT5kr47DLo2)"]
    Field["11 Field Personnel (D65s9hcN3Fzzcvlg)"]
    Gmail["Gmail OAuth2 Delivery (WsnEGsqvdS8xW9T4)"]
    Resend["07 Resend Email Delivery (Xue8jSqXcMZhxleY)"]
    MetaWA["Meta WhatsApp Cloud Delivery (VAXIJj8vHouny688)"]
    Voice["09 Phone & AI Voice Delivery (NtKJKYk8BwwpcFmr)"]
    Err["06 Error Handler (PC6tRjVuwOOkIwH8)"]

    Backend -->|"HMAC-SHA256 X-LokSuno-Signature"| Disp
    Disp -->|"POST /internal/communications/verify-webhook"| Backend
    Disp --> Router
    Router --> Citizen
    Router --> Officer
    Router --> Field
    Router --> Orch
    Citizen --> Gmail
    Citizen --> Resend
    Officer --> Gmail
    Orch -->|"Channel 1: Email"| Gmail
    Orch -->|"Channel 2: WhatsApp"| MetaWA
    Orch -->|"Channel 3: AI Voice (Contractors only)"| Voice
    Disp -.-> Err
```

---

## 2. Live n8n Cloud Inventory (Verified)

### Active Channel Sub-Workflows (All Tested Live)

| Channel | Workflow Name | Workflow ID | Credential Name / ID | Type | State |
|---|---|---|---|---|---|
| **Email (Gmail OAuth2)** | `LokSuno - Gmail OAuth2 Delivery` | `WsnEGsqvdS8xW9T4` | `LokSuno Gmail OAuth2` (`4rh6kgi4PgavE21T`) | `gmailOAuth2` | `inactive` / `not_published` |
| **Email (Resend — prod custom domain)** | `LokSuno - Resend Email Delivery` | `Xue8jSqXcMZhxleY` | `LokSuno Resend API` (`desoJ9wNgQumSiA7`) | `httpHeaderAuth` | `inactive` / `not_published` |
| **WhatsApp (Meta Cloud)** | `LokSuno - Meta WhatsApp Cloud Delivery` | `VAXIJj8vHouny688` | `LokSuno Meta WhatsApp` (`589ggrY4aakcWdPu`) | `whatsAppApi` | `inactive` / `not_published` |
| **AI Voice (ElevenLabs + Twilio)** | `LokSuno - Phone & AI Voice Delivery` | `NtKJKYk8BwwpcFmr` | `LokSuno ElevenLabs` (`tdoBQ5YUmdYUTJ7V`) | `httpHeaderAuth` | `inactive` / `not_published` |

### Archived / Superseded
- **`LokSuno - WhatsApp Delivery` (`dAZCcC4FkHL4fjeF`, Twilio WhatsApp)** — **archived** per project decision to use **Meta WhatsApp Business Cloud API only** for WhatsApp automation.
- `LokSuno - Contractor Communication Orchestrator` (`yP3wkUHeHR6lwTst`, node `Channel 2: WhatsApp Delivery`) has been **rewired** from `dAZCcC4FkHL4fjeF` → **`VAXIJj8vHouny688`**.
- Note: Local draft `n8n/workflows/04_contractor_communication_orchestrator.json` still references the old ID; update it when syncing local drafts with `master`.

---

## 3. Verified Live Smoke-Test Results

| Channel | Execution ID | Recipient (test) | Result | Redacted Provider Reference |
|---|---|---|---|---|
| **Email (Gmail OAuth2)** | `2` | `ombhurke101@gmail.com` | `sent` (confirmed in inbox) | `1a2c2faa4eb5f7d7` |
| **Email (Gmail OAuth2)** | `5` | `omkarbachakwar01@gmail.com` | `sent` | `1a2c2ff3f9e099db` |
| **WhatsApp (Meta Cloud)** | `6` | `+919022434807` (`hello_world\|en_US`) | `sent` (confirmed received) | `wamid.HBgMOTE5MDIyNDM0ODA3FQIAERgSQ0EyQTAyNTdBRkIwQ0M4RDE2AA==` |
| **AI Voice (ElevenLabs + Twilio)** | `8` | `+918806275531` (`Sahayak`) | `initiated` (`error: null`) | `call_sid: CAa0f31ee7fffd91500ac28cf9530cc594` / `conv_2901mb1jdsx4e7pvm39v38x0z8ch` |

---

## 4. Exact Sub-Workflow Input / Output Contracts

### 4.1 Email — `LokSuno - Gmail OAuth2 Delivery` (`WsnEGsqvdS8xW9T4`)
- **Trigger:** `Execute Workflow Trigger` (Define Below, typed fields)
- **Inputs:**
  ```json
  {
    "to": "recipient@example.com",
    "subject": "LokSuno Notification",
    "html": "<p>HTML body</p>",
    "text": "Plain text fallback",
    "delivery_mode": "sandbox",
    "sandbox_allowlist": ["recipient@example.com"],
    "event_id": "evt-001",
    "correlation_id": "corr-001"
  }
  ```
- **Policy gate (`Validate & Allowlist Gate`):**
  - Validates email format.
  - `delivery_mode === "sandbox"` fails closed unless `sandbox_allowlist` is non-empty and contains `to`.
  - `delivery_mode === "live"` allows delivery.
  - Any other mode returns `sandbox_suppressed`.
- **Output (redacted receipt — no recipient email or body):**
  ```json
  {
    "status": "sent",
    "provider": "gmail_oauth2",
    "provider_message_id": "1a2c2ff3f9e099db",
    "thread_id": "1a2c2ff3f9e099db",
    "event_id": "evt-001",
    "correlation_id": "corr-001"
  }
  ```
- **Production note:** `LokSuno - Resend Email Delivery` (`Xue8jSqXcMZhxleY`) remains available once a custom sending domain is verified in Resend (`onboarding@resend.dev` can only send to the Resend account owner).

### 4.2 WhatsApp — `LokSuno - Meta WhatsApp Cloud Delivery` (`VAXIJj8vHouny688`)
- **Trigger:** `Execute Workflow Trigger` (Define Below, typed fields)
- **Inputs:**
  ```json
  {
    "delivery_mode": "live",
    "allowed": true,
    "channel": "whatsapp",
    "whatsapp_opt_in": true,
    "recipient_phone_e164": "+919022434807",
    "phone_number_id": "1376908328839984",
    "template": "hello_world|en_US",
    "event_id": "evt-wa-001",
    "correlation_id": "corr-001"
  }
  ```
- **Policy gate (`Validate Consent & Meta Gate`):**
  - Enforces `allowed === true`, `channel === "whatsapp"`, `whatsapp_opt_in !== false`.
  - Strips `whatsapp:` prefix, spaces, dashes, and leading `+` for Meta digits format.
  - Requires `delivery_mode === "live"`, non-empty `phone_number_id`, and `template` in `name|language` format.
- **Output (redacted receipt — no phone number or message body):**
  ```json
  {
    "status": "sent",
    "provider": "meta_whatsapp_cloud",
    "provider_message_id": "wamid....",
    "message_status": "accepted | held_for_quality_assessment",
    "event_id": "evt-wa-001",
    "correlation_id": "corr-001"
  }
  ```
- **Meta rules to remember:**
  - On Meta's free test number (`+1 555-669-3296`), recipients must be OTP-verified (max 5).
  - On a real production WhatsApp Business number, **no per-recipient verification** is needed — only opt-in consent and Meta-approved `UTILITY` templates for business-initiated messages.
  - Replace any temporary 24-hour Meta token with a permanent **System User** token (`whatsapp_business_messaging`, `whatsapp_business_management`) before production.

### 4.3 AI Voice Call — `LokSuno - Phone & AI Voice Delivery` (`NtKJKYk8BwwpcFmr`)
- **Trigger:** `Execute Workflow Trigger` (passthrough)
- **Inputs:**
  ```json
  {
    "audience": "contractor",
    "channel": "voice_call",
    "delivery_mode": "live",
    "allowed": true,
    "can_initiate_voice_call": true,
    "recipient_phone_e164": "+918806275531",
    "agent_id": "agent_0301mb0r51baex5v4yvsxc1kajw2",
    "agent_phone_number_id": "phnum_5001mb0rpe7fffdbevnt5qjrxfhv",
    "assignment_id": "TEST-ASSIGN-002",
    "work_order_number": "WO-TEST-002",
    "visit_window": "Today",
    "deadline_at": "TBD",
    "voice_case_ref": "WO-TEST-002",
    "voice_case_version": "1",
    "voice_cycle_id": "cycle-002",
    "voice_objective_type": "contractor_acknowledgement",
    "voice_request_id": "req-002",
    "event_id": "evt-voice-001",
    "correlation_id": "corr-001"
  }
  ```
- **Hard policy invariant:** `audience === "citizen"` is **always blocked** (`blocked_citizen_voice_forbidden`). Automated voice calls are strictly for eligible operational/contractor contacts.
- **ElevenLabs endpoint:** `POST https://api.elevenlabs.io/v1/convai/twilio/outbound-call` (`xi-api-key` via `LokSuno ElevenLabs` credential).
- **Output (redacted receipt):**
  ```json
  {
    "status": "initiated",
    "provider": "elevenlabs_twilio_voice",
    "call_sid": "CA...",
    "conversation_id": "conv_...",
    "event_id": "evt-voice-001",
    "correlation_id": "corr-001"
  }
  ```

---

## 5. Bugs Caught & Fixed During Live Testing

1. **Gmail OAuth2 workflow (`WsnEGsqvdS8xW9T4`):** `IF` node v1 required `operation: "equal"` instead of `"equals"`. Fixed and verified with zero validation warnings.
2. **Twilio WhatsApp workflow (`dAZCcC4FkHL4fjeF`, later archived):** `n8n-nodes-base.twilio` with `toWhatsapp: true` double-prepended `whatsapp:`. Fixed prefix stripping, then verified Twilio returned `error_code: 63015` (recipient had not joined sandbox). Superseded by Meta Cloud API (`VAXIJj8vHouny688`).
3. **ElevenLabs Voice workflow (`NtKJKYk8BwwpcFmr`):** First call (`conv_3401mb1j991rfcjsjxzvs9tbhtep`) failed after 1s with **`code: 1008`** (`Missing required dynamic variables in tools: {'voice_case_ref', 'voice_cycle_id', 'voice_case_version'}`). Patched `Validate Voice Policy & Sandbox Gate` to always forward `voice_case_ref`, `voice_case_version`, `voice_cycle_id`, `voice_objective_type`, and `voice_request_id` inside `conversation_initiation_client_data.dynamic_variables`. Retry call (`conv_2901mb1jdsx4e7pvm39v38x0z8ch`) initiated with `error: null`.

---

## 6. Integration Plan with `origin/master` Python Scripts

Inspection of `origin/master` (`feaa0b7`) shows the teammate pushed the following Python voice/WhatsApp modules and migrations:
- `loksuno-voice/voice.py` (outbound voice logic & ElevenLabs integration)
- `loksuno-voice/inbound.py` (inbound webhook handling)
- `loksuno-voice/whatsapp_handoff.py` (WhatsApp handoff orchestration)
- `loksuno-voice/planner.py`, `start.py`, `README.md`
- Key migrations on `origin/master` to reconcile **before** merging:
  - `20261228000700_reconcile_whatsapp_canonical.sql`
  - `20261228001100_meta_cloud_provider_reconciliation.sql`
  - `20261228001200_whatsapp_inbound_phone_verification.sql`
  - `20261229_voice_integration_additive.sql`
  - `20261228000500_remove_supervisor_role.sql` *(conflicts with the approved Phase 0/1A decision to retain `supervisor` — resolve explicitly during PR review)*

### Integration Checklist (When Ready to Connect)
1. **Pick one delivery owner per channel** — avoid split-brain sending between `loksuno-voice/*.py` and n8n Cloud:
   - Either keep `loksuno-voice/*.py` as the backend tool/policy provider called by FastAPI and let **n8n Cloud** own channel orchestration,
   - Or trigger n8n Cloud dispatcher (`POST /webhook/hackfusion/communications`) with HMAC-SHA256 `X-LokSuno-Signature` for outbound notifications while `loksuno-voice/inbound.py` handles real-time conversational tool callbacks (`get_grievance_context`, `save_grievance_clarification`, `save_resolution_verification`).
2. **Pass `phone_number_id` + approved `template`** (`name|language`) into `VAXIJj8vHouny688` from `yP3wkUHeHR6lwTst` and any Python caller.
3. **Pass required ElevenLabs dynamic variables** (`voice_case_ref`, `voice_case_version`, `voice_cycle_id`, `voice_objective_type`, `voice_request_id`) on every call to `NtKJKYk8BwwpcFmr`.
4. **Update `n8n/workflows/04_contractor_communication_orchestrator.json`** in Git to replace `dAZCcC4FkHL4fjeF` with `VAXIJj8vHouny688`.
5. **Rotate credentials** previously shared in chat and configure a permanent Meta System User token + verified custom Resend domain before production cutover.
6. **Keep `COMMUNICATION_ORCHESTRATOR_MODE=python`** until the PR into `master` is merged and staging end-to-end tests pass against the reconciled schema.
