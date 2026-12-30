# Final Local Deployment Report

Date: `2026-12-29`

## Live Running Local Stack (Verified Healthy)

| Service | Local URL / Port | Verified Status |
|---|---|---|
| **Local Supabase PostgreSQL 17** | `127.0.0.1:54322` (`postgres`) | **Running & Healthy** (`147/147` `app.*` tables with `FORCE RLS`, `80` local migrations) |
| **Supabase Studio** | `http://127.0.0.1:54323` | **Running & Healthy** |
| **Supabase Kong API** | `http://127.0.0.1:54321` | **Running & Healthy** |
| **Supabase Inbucket (Email sink)** | `http://127.0.0.1:54324` | **Running & Healthy** |
| **FastAPI Backend** (`uvicorn`) | `http://127.0.0.1:8000` | **Running & Healthy** (`GET /health` `200 OK`, `GET /api/v1/health` `200 OK`, `GET /api/v1/communications/readiness` `200 OK`, `CORS` `200` for `http://127.0.0.1:5173`) |
| **Vite React Frontend** | `http://127.0.0.1:5173` | **Running & Healthy** (`GET /` `200 OK`) |
| **Outbound Communication Mode** | `COMMUNICATION_ORCHESTRATOR_MODE=python`, `EMAIL_DELIVERY_MODE=disabled` | **Safe local sandbox** (zero real emails, WhatsApp, or calls) |

## Restart & Shutdown Commands (Windows PowerShell 5.1)

**Start Backend (`:8000`):**
```powershell
$env:APP_ENV='development'; $env:DATABASE_URL='postgresql://postgres:postgres@127.0.0.1:54322/postgres'; $env:COMMUNICATION_ORCHESTRATOR_MODE='python'; $env:EMAIL_DELIVERY_MODE='disabled'; $env:PUBLIC_API_BASE_URL='http://127.0.0.1:8000'; $env:PUBLIC_APP_BASE_URL='http://127.0.0.1:5173'; $env:CORS_ORIGINS='["http://127.0.0.1:5173","http://localhost:5173"]'; .\backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

**Start Frontend (`:5173`):**
```powershell
$env:VITE_API_BASE_URL='http://127.0.0.1:8000'; Push-Location frontend; npx vite --host 127.0.0.1 --port 5173
```

**Stop Local Supabase (optional):** `supabase stop` (leave running while developing). Stop background FastAPI/Vite with `Ctrl+C`.

*(Note: Local `.env` duplicates `LLM_API_KEY` (2 distinct values, len 53) and `TWILIO_PHONE_NUMBER` (2 distinct non-E.164 values, len 10 & 12) remain intentionally preserved pending user selection; no real external provider calls are made locally.)*
