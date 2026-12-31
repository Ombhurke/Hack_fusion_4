# GROUP 4: Deterministic Contractor Eligibility & Discovery

## 1. Multi-Factor Eligibility Policy (Never Distance-Only)
`GET /api/v1/officer/work-orders/discover` evaluates every department contractor deterministically across 8 explicit factors:
1. **`verification_and_active`**: Requires `is_active = true` and `verification_status = 'VERIFIED'`.
2. **`department_scope`**: Contractor must belong to the grievance's authorized department.
3. **`skill_category`**: When work-order `required_skills` or grievance `service_category` is known, contractor `skills` / `service_categories` must match. A nearby contractor lacking the required skill is strictly marked `INELIGIBLE` (`skill_match = MISMATCH`).
4. **`distance`**: Uses verified `app.grievance_locations.exact_point` (`extensions.ST_Y` / `ST_X`) and contractor `base_latitude`/`base_longitude` to compute exact WGS84 Haversine distance (`_haversine_km`). Missing coordinates on either side set `distance_status = UNAVAILABLE`, `distance_km = null`, and add `distance_km` to `unavailable_fields`.
5. **`service_area`**: Validates `jurisdiction_id` match, `service_areas`/`zone_or_ward` match, and `distance_km <= service_radius_km` (when both coordinates and radius exist). Out-of-radius contractors are marked `OUT_OF_AREA` (`INELIGIBLE`).
6. **`availability_and_schedule`**: Requires `availability_status = 'AVAILABLE'` and zero overlapping visits in `app.field_visit_schedules` for the requested window.
7. **`workload_capacity`**: Requires `active_work_orders + active_assignments < max_concurrent_work_orders`.
8. **`performance_history`**: Advisory reliability score included only when `data_status = SUFFICIENT_DATA`.

## 2. Handling Missing Data & Zero Candidates
- Missing grievance coordinates set `location_available = false`, `location_unavailable_reason`, and disable map marker rendering in `ContractorDiscoveryPanel.tsx` so no misleading map location is displayed.
- When zero candidates satisfy all criteria, `eligible_count = 0` and `recommended_contractor_id = null`.

## 3. Auditability & Non-Binding Recommendation
Every discovery call persists a snapshot in `app.work_order_discovery_logs` and writes an immutable `work_order.contractor_discovery` record in `app.audit_events`.
