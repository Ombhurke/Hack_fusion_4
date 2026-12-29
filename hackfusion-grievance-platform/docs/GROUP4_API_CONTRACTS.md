# GROUP 4: API & Domain Event Contracts

## 1. Officer & System REST Endpoints (`/api/v1`)
- `GET /officer/contractors` — List department contractors with live workload & eligibility blockers.
- `GET /officer/contractors/{contractor_id}` — Detailed contractor profile, real performance & assignment history.
- `POST /officer/contractors` — Register contractor (`organization_name`, `verification_status`, `service_areas`, `base_latitude`, `base_longitude`, `service_radius_km`).
- `PATCH /officer/contractors/{contractor_id}` — Update contractor details & verification/availability.
- `POST /officer/contractors/{contractor_id}/status` — Activate/deactivate contractor.
- `GET /officer/contractors/performance` — Database-backed contractor KPIs.
- `GET /officer/work-orders` — Filtered workspace, KPIs, eligible grievances & contractor directory.
- `GET /officer/work-orders/discover` — Deterministic multi-factor eligibility & nearest contractor discovery.
- `GET /officer/work-orders/candidates` — Ranked contractor suitability list.
- `POST /officer/work-orders` — Generate structured work order from officer-approved grievance.
- `GET /officer/work-orders/{work_order_id}` — Detailed work order + immutable `work_order_history`.
- `POST /officer/work-orders/{work_order_id}/assign` — Assign eligible verified contractor + sync Group 2/3.
- `POST /officer/work-orders/{work_order_id}/transition` — Validated lifecycle transition (supports `ON_HOLD` and `expected_version`).
- `POST /officer/work-orders/{work_order_id}/reassign` — Reassign work order cleanly preserving audit history.
- `POST /officer/work-orders/{work_order_id}/acknowledgement` — Record contractor `ACCEPTED`/`DECLINED` separately from communication status.
- `GET /officer/work-orders/{work_order_id}/events` — List published domain events for a work order.
- `GET /officer/work-order-events` — Filtered domain event feed (`work_order_id`, `grievance_ref_or_id`, `correlation_id`, `event_type`).

## 2. Published Domain Event Contracts (`app.work_order_domain_events`)
For integration with n8n, the Python communication service, and Group 3:
- `contractor.assignment.created`
- `contractor.assignment.updated`
- `contractor.acknowledgement.requested`
- `contractor.acknowledgement.received`
- `contractor.assignment.accepted`
- `contractor.assignment.declined`
- `contractor.assignment.timeout`

Each event carries `id`, `event_type`, `work_order_id`, `work_order_number`, `assignment_id`, `grievance_id`, `department_id`, `contractor_contact_id`, `correlation_id`, `idempotency_key`, `delivery_status`, `contractor_response`, `payload`, and `occurred_at`.
