# LokSuno C1 — Manual Supabase Storage & Migration Setup Guide

**Target Owners:** Project / Database Migration Owner  
**Bucket ID:** `grievance-evidence` (**MUST be created manually in Supabase Dashboard — never via SQL/CLI/API code**)

---

## 1. Manual Bucket Creation (Supabase Dashboard)

1. Open your Supabase Project Dashboard -> **Storage** -> **New bucket**.
2. Configure the exact values below:
   - **Name / Bucket ID:** `grievance-evidence`
   - **Public bucket:** **OFF** (must remain **Private** — no public object URLs)
   - **Restrict file size:** **ON** -> `10 MB` (`10485760` bytes)
   - **Allowed MIME types:**
     - `image/jpeg`
     - `image/png`
     - `image/webp`
     - `application/pdf`
3. Click **Create bucket**.

---

## 2. Environment Variables Required

Verify these keys exist in your local `.env` (already appended as non-secret C1 keys; confirm values match your bucket setup):

```dotenv
EVIDENCE_STORAGE_BUCKET=grievance-evidence
EVIDENCE_MAX_FILE_SIZE_MB=10
EVIDENCE_ALLOWED_MIME_TYPES=image/jpeg,image/png,image/webp,application/pdf
EVIDENCE_SIGNED_URL_TTL_SECONDS=60
EVIDENCE_MAX_FILES_PER_GRIEVANCE=5
```

- Existing `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY`, `DATABASE_URL`, and `SUPABASE_MIGRATION_DATABASE_URL` are reused with **no extra service-role secret** needed for citizen uploads.

---

## 3. Required Database Migration & Storage RLS Policies (Owner Review & Approval)

### A. Database Schema & Grant Migration (Unapplied)
Review and apply via privileged migration connection (`SUPABASE_MIGRATION_DATABASE_URL`):
- File: [`supabase/migrations/20261129000100_c1_evidence_attachments.sql`](../../supabase/migrations/20261129000100_c1_evidence_attachments.sql)
- Adds:
  - `exif_stripped boolean NOT NULL DEFAULT false` column on `app.grievance_attachments`
  - 10 MiB max size & allowed `verified_mime_type` constraints
  - Active attachment index `idx_grievance_attachments_grievance_active`
  - `GRANT UPDATE (deleted_at) ON app.grievance_attachments TO authenticated`
  - Owner soft-delete RLS policy `grievance_attachments_citizen_soft_delete`

### B. Storage RLS Policies on `storage.objects` (Unapplied)
In **Supabase Dashboard -> SQL Editor** (or Storage -> Policies on `grievance-evidence`), review and run:
- File: [`supabase/policies/c1_grievance_evidence_storage_rls.sql`](../../supabase/policies/c1_grievance_evidence_storage_rls.sql)
- Every policy (`INSERT`, `SELECT`, `DELETE`) requires **ALL** of:
  1. `bucket_id = 'grievance-evidence'`
  2. First folder segment matches `auth.uid()::text` (`(storage.foldername(name))[1] = auth.uid()::text`)
  3. Second folder segment is a `grievance_id` owned by `auth.uid()` in `app.grievances` (`EXISTS (SELECT 1 FROM app.grievances g WHERE g.id::text = (storage.foldername(name))[2] AND g.citizen_user_id = auth.uid())`)

---

## 4. Verification Checklist After Manual Setup

1. Sign in via Magic Link in LokSuno frontend (`npm run dev` + `uvicorn app.main:app`).
2. Create a grievance and upload a valid JPEG/PNG/WebP/PDF under 10 MB -> confirm:
   - Object appears in Dashboard Storage under `grievance-evidence/<user_id>/<grievance_id>/<uuid>.<ext>` (never original filename).
   - Image EXIF GPS tags from smartphone photo are stripped when downloaded via signed URL.
   - A second authenticated citizen account receives `403`/`404` when attempting upload, signed-URL read, or delete on the first citizen's grievance.
   - Public unauthenticated GET to `/storage/v1/object/public/grievance-evidence/...` returns `400`/`404` denied.
3. Re-run DB/API checks and mark C1 live verification complete only after all live checks pass.
