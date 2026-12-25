# LokSuno v4 Ticket A05 Handoff — Contractor Eligibility

## 1. Assignment & Branch Context
- **Owner:** Developer A (`Jaykrishna`)
- **Ticket:** `A05` — Contractor eligibility (`Phase 3 / CP07-08 / G04` + Playbook pp. 31–35)
- **Branch:** `jk-verified` (following A04 commit `df53ab2`)
- **Additive Migration:** `supabase/migrations/20261226000400_v4_a05_contractor_eligibility.sql` (strictly ordered after `20261226000300_v4_a04_shared_incidents.sql`)

## 2. Exported Contracts & Modules
- **`backend/app/features/department_ai/fieldwork_contacts.py`** (additive extensions preserving 7-field API):
  - `CONTRACTOR_22_FIELDS` (`full_name` through `workload_as_of`), `workbookPr/@date1904` detection + Excel `<f>` formula tagging, `parse_workbook_date` (`YYYY-MM-DD` and Excel 1900/1904 serial numbers), and `mask_email_for_display`.
- **`backend/app/features/v4_eligibility/`**:
  - `importer.py`: `parse_and_stage_contractor_batch` (full 22-column A–V validation, batch SHA idempotency, formula/negative-int/reversed-date/shared-email/mixed-department checks, version diff).
  - `service.py`: `ContractorEligibilityRegistry` (`stage_upload`, two-person `publish_staged_batch`, `find_eligible_contractors`, `revalidate_before_dispatch` blocking revoked/expired/changed recipients via `DispatchBlockedError`, explicit `NO_MATCH_MANUAL_TASK`, Page 34 `seed_synthetic_workbook` blocked in `production`, `rehearse_cutover`, and `rollback_department_version`).
  - Emits canonical `C2CaseTaskPacket` and `C2ContractorRecord` snapshots consumed by **A06 / A07**.
- **Scoped UI Export (`frontend/src/features/v4-directory/`):**
  - `V4DirectoryReviewAndEligibilityPanel.tsx`, `types.ts`, `index.ts`, `v4Directory.test.tsx`: directory upload review diff, missing-row decision alert, contract expiry cards, spare-slot hold badges, masked duty emails, exclusion reason list, and manual routing alert (`App.tsx` untouched).
