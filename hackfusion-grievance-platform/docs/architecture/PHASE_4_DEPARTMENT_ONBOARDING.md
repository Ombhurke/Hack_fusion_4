# Phase 4A — Real Department & Recipient Contact Onboarding

Date: `2026-12-29`

## 1. Current State & Blocker

- Earlier hosted database audit identified **20 departments** using demo contacts (`is_real_contact = false`).
- Local isolated Supabase PostgreSQL (`127.0.0.1:54322`) has `0` rows in `app.departments`, with verified columns including:
  - `id`, `source_department_id`, `department_name`, `service_scope`, `jurisdiction_type`
  - `contact_email_demo`, `contact_channel_demo`, `mock_webhook_id`, `is_real_contact`
  - `is_active`, `lifecycle_status`, `retired_at`, `default_intake_category_id`
- **No government department emails or contacts were invented.** Hosted Supabase was NOT modified.

## 2. Onboarding Artifacts Created

1. **Template:** [department_contact_onboarding_template.csv](department_contact_onboarding_template.csv)
   - Required columns: `source_department_id`, `department_name`, `jurisdiction_code`, `official_email`, `contact_owner_name`, `verification_evidence_ref`, `mailbox_mode`, `notification_policy_approved`, `is_real_contact`, `approved_by_admin_ref`, `approved_at_iso`.
2. **Dry-run validator:** `scripts/validate_department_onboarding.py`
   - Read-only validation (never modifies Supabase or sends email).
   - Rejects missing fields, duplicate `source_department_id` or `official_email`, invalid syntax, `.example`/`.local`/`.invalid`/`.test` domains, `demo`/`placeholder` local parts, invalid `mailbox_mode`, and unapproved (`!= true`) rows.
   - Allowed `mailbox_mode`: `gmail_oauth`, `resend_verified_domain`, `portal_only`.

## 3. Approval Workflow Before Updating Production Contacts

1. Collect official verified department contact sheet (signed/ticketed ownership evidence) and fill `department_contact_onboarding_template.csv` (removing `#` comment lines).
2. Run: `backend\.venv\Scripts\python.exe scripts\validate_department_onboarding.py <path/to/filled.csv>`
3. Verify zero errors and review department/jurisdiction mappings against `app.department_jurisdictions` and `app.staff_assignments`.
4. For `gmail_oauth` departments, connect the authorized mailbox via OAuth (`app.department_mailbox_connections` + `app.department_mailbox_secrets`).
5. Apply approved updates ONLY via a reviewed admin transaction recording `audit_events` (actor, target department, verification evidence reference, timestamp) — never bulk-flip `is_real_contact = true` without verification evidence.
