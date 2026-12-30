# LokSuno — Current n8n Communication Workflow

**Instance:** `https://grievance.app.n8n.cloud`
**Status:** All canonical workflows are **`inactive` / `not_published`** with privacy retention disabled (`saveDataSuccessExecution: "none"`, `saveDataErrorExecution: "none"`, `saveManualExecutions: false`).
**Live-tested channels:** Gmail OAuth2 Email, Meta WhatsApp Business Cloud, ElevenLabs + Twilio AI Voice.

---

## Workflow Diagram

```mermaid
flowchart LR
    Backend["FastAPI Backend (Outbox)"] -->|"HMAC-SHA256"| Disp["00 Dispatcher (qPvOXdIZInnHtfsI)"]
    Disp --> Router["01 Central Router (2U55qHY1Tj05dw8Q)"]
    Router --> Citizen["02 Citizen Email (T3mkfJjCxfAsRztG)"]
    Router --> Officer["10 Officer & Staff (6p1vRiT5kr47DLo2)"]
    Router --> Field["11 Field Personnel (D65s9hcN3Fzzcvlg)"]
    Router --> Contractor["04 Contractor Orchestrator (yP3wkUHeHR6lwTst)"]

    Citizen --> Gmail["Gmail OAuth2 Delivery (WsnEGsqvdS8xW9T4)"]
    Officer --> Gmail
    Contractor --> Gmail
    Contractor --> MetaWA["Meta WhatsApp Cloud (VAXIJj8vHouny688)"]
    Contractor --> Voice["09 AI Voice Call (NtKJKYk8BwwpcFmr)"]
    Disp -.-> Err["06 Error Handler (PC6tRjVuwOOkIwH8)"]
```

---

## Active Workflows & Credentials

| Role | Workflow Name | Workflow ID | Credential |
|---|---|---|---|
| **Ingress / HMAC Check** | `HackFusion Communications Dispatcher` | `qPvOXdIZInnHtfsI` | `LokSuno Backend API` (`QCs0ddl5yoTKsHI2`) |
| **Central Router** | `LokSuno - Central Notification Router` | `2U55qHY1Tj05dw8Q` | — |
| **Contractor Flow** | `LokSuno - Contractor Communication Orchestrator` | `yP3wkUHeHR6lwTst` | — |
| **Email (Active Test/Sandbox)** | `LokSuno - Gmail OAuth2 Delivery` | `WsnEGsqvdS8xW9T4` | `LokSuno Gmail OAuth2` (`4rh6kgi4PgavE21T`) |
| **Email (Custom Domain Prod)** | `LokSuno - Resend Email Delivery` | `Xue8jSqXcMZhxleY` | `LokSuno Resend API` (`desoJ9wNgQumSiA7`) |
| **WhatsApp (Meta Cloud)** | `LokSuno - Meta WhatsApp Cloud Delivery` | `VAXIJj8vHouny688` | `LokSuno Meta WhatsApp` (`589ggrY4aakcWdPu`) |
| **AI Voice Call (ElevenLabs)** | `LokSuno - Phone & AI Voice Delivery` | `NtKJKYk8BwwpcFmr` | `LokSuno ElevenLabs` (`tdoBQ5YUmdYUTJ7V`) |
| **Error Handler** | `LokSuno - Communication Error Handler` | `PC6tRjVuwOOkIwH8` | — |

**Archived:** `LokSuno - WhatsApp Delivery` (`dAZCcC4FkHL4fjeF`, Twilio WhatsApp — replaced by Meta Cloud `VAXIJj8vHouny688`).

---

## Channel Node Flows

### 1. Email — `WsnEGsqvdS8xW9T4`
`Execute Workflow Trigger` → `Validate & Allowlist Gate` → `Is Ready to Send?` → `Send via Gmail OAuth2` → `Redact Delivery Receipt` (or `Return Skipped Status`).
- **Inputs:** `to`, `subject`, `html`, `text`, `delivery_mode` (`sandbox`/`live`), `sandbox_allowlist`, `event_id`, `correlation_id`
- **Output:** `{ status, provider: "gmail_oauth2", provider_message_id, thread_id, event_id, correlation_id }`

### 2. WhatsApp — `VAXIJj8vHouny688`
`Execute Workflow Trigger` → `Validate Consent & Meta Gate` → `Is Live & Approved?` → `Send Meta WhatsApp Template` → `Redact WhatsApp Receipt` (or `Return Suppressed Receipt`).
- **Inputs:** `delivery_mode`, `allowed`, `channel`, `whatsapp_opt_in`, `recipient_phone_e164`, `phone_number_id`, `template` (`name|language`), `event_id`, `correlation_id`
- **Output:** `{ status, provider: "meta_whatsapp_cloud", provider_message_id, message_status, event_id, correlation_id }`

### 3. AI Voice Call — `NtKJKYk8BwwpcFmr`
`Execute Workflow Trigger` → `Validate Voice Policy & Sandbox Gate` → `Is Live & Voice Eligible?` → `Initiate ElevenLabs Outbound Call` → `Redact Voice Receipt` (or `Return Suppressed Voice Receipt`).
- **Hard Guard:** Blocks `audience === "citizen"` (`blocked_citizen_voice_forbidden`).
- **Inputs:** `audience`, `channel` (`voice_call`), `delivery_mode`, `allowed`, `can_initiate_voice_call`, `recipient_phone_e164`, `agent_id`, `agent_phone_number_id`, `voice_case_ref`, `voice_case_version`, `voice_cycle_id`, `voice_objective_type`, `voice_request_id`, `event_id`, `correlation_id`
- **Output:** `{ status, provider: "elevenlabs_twilio_voice", call_sid, conversation_id, event_id, correlation_id }`

---

## Verified Test Runs

| Channel | Execution ID | Status | Receipt ID |
|---|---|---|---|
| Email (Gmail OAuth2) | `2`, `5` | `sent` | `1a2c2faa4eb5f7d7`, `1a2c2ff3f9e099db` |
| WhatsApp (Meta Cloud) | `6` | `sent` | `wamid.HBgMOTE5MDIyNDM0ODA3FQIAERgSQ0EyQTAyNTdBRkIwQ0M4RDE2AA==` |
| AI Voice (ElevenLabs + Twilio) | `8` | `initiated` | `CAa0f31ee7fffd91500ac28cf9530cc594` / `conv_2901mb1jdsx4e7pvm39v38x0z8ch` |
