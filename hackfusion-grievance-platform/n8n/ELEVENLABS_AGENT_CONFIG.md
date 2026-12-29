# ElevenLabs Conversational AI + Twilio Outbound Calling Configuration

This guide configures the **LokSuno Contractor Acknowledgement Voice Agent** invoked by workflow `04_contractor_communication_orchestrator.json` via:

```http
POST https://api.elevenlabs.io/v1/convai/twilio/outbound-call
```

> **Safety Rule:** Answering a phone call or reaching voicemail **never** marks a work assignment as `ACCEPTED`. The backend requires `explicit_confirmation: true` submitted via the authenticated decision webhook tool (or a follow-up signed confirmation link / WhatsApp reply). Any ambiguous or unconfirmed call outcome is escalated to the responsible officer.

---

## 1. Create the ElevenLabs Conversational Agent

1. Open ElevenLabs → **Conversational AI** → **Agents** → **Create Agent**.
2. Name: `LokSuno Contractor Acknowledgement Agent`.
3. Recommended language support: English / Hindi / Marathi (match the worker's preferred language where supported).
4. **First message / Voice script:**

```text
Namaste {{worker_name}}.
This is an automated call from the LokSuno Municipal Work Coordination System.
A new work assignment, reference number {{work_order_id}}, has been assigned to you.
The work concerns {{work_description}} at {{location}}.
The scheduled visit is {{scheduled_visit}}, and the expected completion deadline is {{completion_deadline}}.
We need your confirmation regarding this assignment.
Are you available to undertake this work? Please say clearly: I accept, I decline, or I need clarification.
```

5. **System prompt:**

```text
You are the LokSuno Municipal Work Coordination voice assistant.
Your ONLY job is to explain work order {{work_order_id}} (assignment {{assignment_id}})
and collect an explicit decision from worker {{worker_name}}.

Mandatory rules:
1. Never assume acceptance just because someone answered the call.
2. If you reach voicemail, an IVR, background noise, or a different person, DO NOT call record_worker_decision with ACCEPTED. Instead record NO_RESPONSE or UNCERTAIN_RESPONSE with explicit_confirmation=false.
3. Only set explicit_confirmation=true when {{worker_name}} clearly and unambiguously states ACCEPT / I accept this work assignment (or DECLINE / I decline).
4. If the worker asks questions about scope, payment, safety, or location, record REQUEST_CLARIFICATION with their concise question in clarification_note so the officer can follow up.
5. Do not share citizen names, phone numbers, emails, or confidential complaint text.
6. After recording the decision, confirm the recorded outcome politely and end the call.
```

---

## 2. Dynamic Variables

Configure these exact dynamic variable names (populated dynamically by `04_contractor_communication_orchestrator.json`):

| Variable | Description |
|---|---|
| `worker_name` | Assigned contractor / worker display name |
| `assignment_id` | Authoritative backend assignment ID |
| `work_order_id` | Work order reference ID |
| `work_description` | Sanitized work summary (no citizen PII) |
| `location` | Ward / street / landmark label |
| `scheduled_visit` | ISO/formatted scheduled visit timestamp (`Asia/Kolkata`) |
| `completion_deadline` | Expected completion timestamp (`Asia/Kolkata`) |
| `confirm_url` | Expiring HMAC-signed fallback link (only if worker requests text link) |

---

## 3. Link Twilio Phone Number

1. In ElevenLabs → **Conversational AI** → **Phone Numbers** → **Import from Twilio**.
2. Provide your Twilio E.164 voice-enabled number (`TWILIO_PHONE_NUMBER`), `TWILIO_ACCOUNT_SID`, and `TWILIO_AUTH_TOKEN`.
3. Assign the imported phone number to `LokSuno Contractor Acknowledgement Agent`.
4. Copy the resulting **Agent ID** → `ELEVENLABS_AGENT_ID` and **Phone Number ID** → `ELEVENLABS_AGENT_PHONE_NUMBER_ID`.

---

## 4. Webhook Tool: `record_worker_decision`

Add a server webhook tool in the ElevenLabs agent pointing to your HTTPS n8n endpoint (which forwards raw body + `ElevenLabs-Signature` to FastAPI) or directly to FastAPI HTTPS endpoint:

- **URL:** `https://<YOUR_PUBLIC_HOST>/api/v1/communications/webhooks/elevenlabs/decision` (or n8n `https://grievance.app.n8n.cloud/webhook/loksuno-elevenlabs-decision`)
- **Method:** `POST`
- **Signing secret:** Store in `ELEVENLABS_WEBHOOK_SECRET` (FastAPI validates `ElevenLabs-Signature: t=<unix>,v0=<hmac_sha256>` with a 300s replay window).
- **JSON schema:**

```json
{
  "type": "object",
  "required": ["assignment_id", "conversation_id", "result", "explicit_confirmation"],
  "properties": {
    "assignment_id": { "type": "string" },
    "conversation_id": { "type": "string" },
    "call_sid": { "type": "string" },
    "result": {
      "type": "string",
      "enum": [
        "ACCEPTED",
        "DECLINED",
        "REQUEST_CLARIFICATION",
        "NO_RESPONSE",
        "CALL_NOT_ANSWERED",
        "CALL_FAILED",
        "UNCERTAIN_RESPONSE"
      ]
    },
    "explicit_confirmation": { "type": "boolean" },
    "clarification_note": { "type": "string" },
    "transcript_summary": { "type": "string" },
    "failure_reason": { "type": "string" }
  }
}
```

---

## 5. Post-Call Audit Webhook

Configure the agent's post-call webhook to:

- **URL:** `https://<YOUR_PUBLIC_HOST>/api/v1/communications/webhooks/elevenlabs/post-call` (or n8n `https://grievance.app.n8n.cloud/webhook/loksuno-elevenlabs-post-call`)
- **Signing secret:** Same `ELEVENLABS_WEBHOOK_SECRET`.
- Records `call_sid`, `conversation_id`, result, and PII-scrubbed `transcript_summary` in `app.communication_delivery_logs`. Terminal decisions (`ACCEPTED`/`DECLINED`) already recorded by the tool callback are preserved idempotently.

---

## 6. Outbound Request Payload Sent by n8n

```json
{
  "agent_id": "<ELEVENLABS_AGENT_ID>",
  "agent_phone_number_id": "<ELEVENLABS_AGENT_PHONE_NUMBER_ID>",
  "to_number": "+91XXXXXXXXXX",
  "conversation_initiation_client_data": {
    "dynamic_variables": {
      "worker_name": "...",
      "assignment_id": "...",
      "work_order_id": "...",
      "work_description": "...",
      "location": "...",
      "scheduled_visit": "...",
      "completion_deadline": "...",
      "confirm_url": "..."
    }
  }
}
```

Note: Outbound calls are only attempted inside `WORKER_CONTACT_TZ=Asia/Kolkata` permitted hours (`WORKER_CONTACT_START_HOUR=8` to `WORKER_CONTACT_END_HOUR=20`) enforced deterministically by Python before n8n calls ElevenLabs.
