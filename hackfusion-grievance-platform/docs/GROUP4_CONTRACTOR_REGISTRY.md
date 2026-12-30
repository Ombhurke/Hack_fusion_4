# GROUP 4: Contractor & Worker Registry

## 1. Unified Backing Table (`app.field_contacts`)
Instead of creating a duplicate contractor table, Group 4 extends `app.field_contacts` additively while keeping Group 2/3 references consistent.

### Fields Stored
- **Identity & Organization:** `id` (UUID), `full_name`, `organization_name`, `designation`, `field_team`.
- **Protected Contacts:** `email`, `email_valid`, `whatsapp_phone`, `whatsapp_phone_valid`.
- **Coverage & Skills:** `department_id`, `jurisdiction_id`, `jurisdiction_label`, `zone_or_ward`, `skills` (`text[]`), `service_categories` (`text[]`), `service_areas` (`text[]`).
- **Geolocation (Real/Optional):** `base_latitude`, `base_longitude`, `service_radius_km` (nullable; never fabricated when absent).
- **Operational State:** `verification_status` (`UNVERIFIED | PENDING | VERIFIED | REJECTED`), `availability_status` (`AVAILABLE | BUSY | ON_LEAVE | UNAVAILABLE`), `max_concurrent_work_orders` (`1..100`), `is_active` (`boolean`), `notes`, `created_at`, `updated_at`.

## 2. Live Workload & Performance Computation
- Active workload is computed in SQL across non-terminal `app.work_orders` (`NOT IN ('COMPLETED', 'CANCELLED', 'REASSIGNED')`) plus standalone active `app.contractor_assignments` and upcoming `app.field_visit_schedules`.
- Performance metrics (`total_assigned`, `accepted_count`, `rejected_count`, `completed_count`, `overdue_count`, `average_resolution_hours`, `on_time_completion_rate_pct`, `reassignment_frequency_pct`, `reliability_score`) are computed exclusively from persisted database records. Contractors with zero completed/decided outcomes report `INSUFFICIENT_HISTORY` (`reliability_score = null`).

## 3. Authorized Registry Operations
- `GET /api/v1/officer/contractors`: Scoped to officer's authorized departments.
- `GET /api/v1/officer/contractors/{contractor_id}`: Returns full profile, performance summary, and assignment history.
- `POST /api/v1/officer/contractors`: Registers contractor with phone/email validation and audit logging.
- `PATCH /api/v1/officer/contractors/{contractor_id}`: Updates availability, verification status, skills, service areas, capacity, and coordinates.
- `POST /api/v1/officer/contractors/{contractor_id}/status`: Activates/deactivates contractor with immutable audit event.
