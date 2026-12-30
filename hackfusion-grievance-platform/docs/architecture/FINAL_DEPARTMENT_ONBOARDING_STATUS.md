# LokSuno Stage 4 — Final Department Contact Onboarding Status

Date: `2026-12-29`

## Current Verified Status: **`Waiting for user action` (0 / 20 Real Contacts Onboarded)**

- **Hosted production baseline (prior read-only audit):** `20` departments flagged `is_real_contact = false` (demo contacts — **NOT modified**).
- **Local isolated DB (`127.0.0.1:54322`):** `0` rows in `app.departments`.
- **Policy honored:** Zero government emails invented; zero demo contacts flipped to `is_real_contact = true`.

## Ready Onboarding Tooling
- Template: `docs/architecture/department_contact_onboarding_template.csv`
- Read-only validator: `scripts/validate_department_onboarding.py` (tested in `test_phase4a_hmac_and_onboarding.py`; rejects `.example`/`.local`/`.invalid`/`.test`, `demo`/`placeholder`, duplicate IDs/emails, missing evidence/approver refs, `is_real_contact != true`, invalid `mailbox_mode`).

## Readiness Summary Table

| Category | Count | Status | Required Action |
|---|---:|---|---|
| Ready for live department email | `0` | **Blocked** | Collect verified official email + ownership evidence per department |
| Demo / unverified (`is_real_contact = false`) | `20` | **Waiting for user action** | Populate CSV, run validator, connect `gmail_oauth` or verified Resend domain, apply under audited admin approval |
