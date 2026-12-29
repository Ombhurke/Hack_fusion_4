# GROUP 4: Work Orders and Contractor Management — Architecture

## 1. Architectural Principle: Intelligence is Not Authority
Group 4 discovers and scores eligible contractors deterministically, and renders advisory top candidates with full multi-factor explanations. Recommendations never trigger automatic assignments or bypass officer approval policies.

## 2. System Boundaries & Reuse
Group 4 integrates cleanly across the existing LokSuno platform without duplicating infrastructure:
- **Reused Tables:** `app.field_contacts`, `app.departments`, `app.jurisdictions`, `app.grievances`, `app.grievance_locations` (PostGIS `exact_point`), `app.field_visit_schedules`, `app.field_visit_schedule_history`, `app.contractor_assignments`, `app.audit_events`.
- **Group 4 Tables:**
  - `app.work_orders`
  - `app.work_order_history`
  - `app.work_order_discovery_logs`
  - `app.work_order_domain_events`
- **External Orchestration & Comms Boundary:** Group 4 does not implement Email/WhatsApp/Voice transports or n8n workflows directly. It persists structured domain events (`app.work_order_domain_events`) and synchronizes Group 2 schedules + Group 3 `contractor_assignments`, keeping communication delivery status separate from contractor acknowledgement/acceptance.
- **No AI Agent Control Center Overlap:** Group 4 avoids Group 3 agent registry/dashboard duplication while exposing read/event endpoints for authorized consumers.

## 3. Component Overview
- **Backend Feature Module:** `backend/app/features/work_orders/` (`router.py`, `schemas.py`, `service.py`).
- **Frontend Workspace:** `frontend/src/features/work-orders/` (`WorkOrdersManagementPage.tsx`, `ContractorDiscoveryPanel.tsx`, `ContractorDetailDrawer.tsx`, `WorkOrderDetailDrawer.tsx`, `workOrdersApi.ts`).
- **Database Migrations:**
  - `supabase/migrations/20261228000800_group4_work_orders_and_contractors.sql`
  - `supabase/migrations/20261229000100_fix_contractor_communication_logs_update_grant.sql`
  - `supabase/migrations/20261229000200_group4_discovery_verification_events.sql`
