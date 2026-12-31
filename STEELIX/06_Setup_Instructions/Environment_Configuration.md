# Environment configuration

The [application template](../01_Source_Code/Other_Files/hackfusion-grievance-platform/.env.example) supplies the variable names and defaults. Put the working `.env` beside `run_project.py`. If there is no `STEELIX/.env`, the launcher looks in the submission's application and backend folders, then in the sibling `hackfusion-grievance-platform/.env`. Use `--env-file` to select a specific file. The workflow worker requires a configured `DATABASE_URL`. The [mobile template](../01_Source_Code/Frontend/Mobile/.env.example) belongs in `loksuno-mobile/.env.local`. Only `VITE_` values are suitable for the browser or mobile bundle. Keep all credentials and database URLs off GitHub.

## Select a demonstration mode

| Mode | Configuration |
|---|---|
| Sample policy evaluation | Use the [quick start](Installation_Guide.md#offline-quick-start). No database, model, mailbox or telephone account is required. |
| Signed-in case journey | Configure Supabase, apply the data model and load synthetic reference data. Use separate citizen and staff accounts. |
| Provider demonstrations | Configure only the selected services below. Set allowlists and use test recipients under your control. The dataset contains fictional contacts. |

## Core application

| Key | Purpose |
|---|---|
| `APP_ENV`, `APP_LOG_LEVEL` | Local development mode and logging level. |
| `DATABASE_URL` | Restricted application role used for requests and workers. |
| `SUPABASE_MIGRATION_DATABASE_URL` | Owner connection for schema setup and imports only. |
| `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY`, `SUPABASE_PROJECT_REF` | Project identity, public client key, server credential and CLI project reference. |
| `VITE_API_BASE_URL` | API origin, typically `http://127.0.0.1:8000` on the development computer. Use a reachable host for a phone. |
| `VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY` | Public project URL and publishable client key, repeated in the mobile client. |
| `LOKSUNO_BOOTSTRAP_ADMIN_EMAIL`, `LOKSUNO_BOOTSTRAP_ADMIN_PASSWORD` | One-time administrator setup. Remove bootstrap credentials from routine runtime configuration. |
| `PUBLIC_APP_BASE_URL`, `PUBLIC_API_BASE_URL` | Frontend and backend origins for application links and callbacks. Use public HTTPS origins for external services. |

### Web, mobile and network binding

The launcher reads `LOKSUNO_BACKEND_BIND_HOST` from the shell. It defaults to `0.0.0.0`, which listens on all network interfaces. Set it to `127.0.0.1` for a laptop-only session. Use a trusted LAN and firewall rules when testing on a phone. A loopback address on a phone refers to the phone.

An explicit `CORS_ORIGINS` replaces the built-in defaults. When using both development clients, set it to the exact comma-separated origins below. Restrict it to your actual origins when deploying.

```dotenv
CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173,http://localhost:5174,http://127.0.0.1:5174,tauri://localhost,http://tauri.localhost,https://tauri.localhost
```

## Optional services

| Capability | Server settings and prerequisites |
|---|---|
| AI support and retrieval | `LLM_PROVIDER`, `LLM_MODEL` and the matching provider key, such as `GEMINI_API_KEY`. `LOKSUNO_AI_SUPPORT_PROVIDER`, `LOKSUNO_AI_SUPPORT_MODEL` and `LOKSUNO_AI_SUPPORT_API_KEY` override assistant settings. Index historical data with the configured embedding provider. |
| Public information | `OLOSTEP_API_KEY` and the policy lookup controls in the template. |
| Email | `GMAIL_OAUTH_CLIENT_ID`, `GMAIL_OAUTH_CLIENT_SECRET`, `GMAIL_OAUTH_REDIRECT_URI` and an authorized department mailbox, or the SMTP settings for notification mail. Keep `EMAIL_DELIVERY_MODE=disabled` until a sandbox allowlist is ready. |
| WhatsApp | `WHATSAPP_ENABLED`, `WHATSAPP_SEND_ENABLED`, `WHATSAPP_PROVIDER`, `META_WHATSAPP_PHONE_NUMBER_ID`, `META_WHATSAPP_ACCESS_TOKEN`, `META_WHATSAPP_APP_SECRET` and `META_WHATSAPP_VERIFY_TOKEN`. Use verified consent, approved templates and a callback endpoint. |
| Speech and calls | `SPEECH_PROVIDER`, `SPEECH_API_KEY`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `ELEVENLABS_API_KEY` and the configured agent, phone and webhook settings. The launcher supports optional restricted webhook relays with `--tunnel`. |
| n8n | `COMMUNICATION_ORCHESTRATOR_MODE`, `N8N_WEBHOOK_URL`, `N8N_WEBHOOK_SECRET`, `COMMUNICATIONS_INTERNAL_TOKEN` and `COMMUNICATIONS_ACTION_TOKEN_SECRET`. Configure matching credentials on both sides and use the workflows directory. |
| Tracing | Configure the chosen destination with `LANGSMITH_API_KEY` and project, Langfuse host and keys, or Arize endpoint and credentials. Share only redacted, access-appropriate traces. |

The [settings model](../01_Source_Code/Backend/app/core/config.py) lists the remaining service-specific limits and defaults. For the optional voice component, use its [separate template](../01_Source_Code/Other_Files/hackfusion-grievance-platform/loksuno-voice/.env.example).
