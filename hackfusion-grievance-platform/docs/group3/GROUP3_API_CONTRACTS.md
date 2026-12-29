# Group 3: API Contracts

All endpoints require authenticated staff or platform-admin credentials (`Authorization: Bearer <jwt>`). Citizens receive `403 Forbidden`.

## New Endpoints (Added in This Task)
- **`GET /api/v1/officer/ai/registry`**
  - Returns `AgentRegistryResponse`: `agents[]`, `total_registered`, `active_count`, `disabled_count`, `degraded_count`, `capabilities[]`, `event_contracts[]`, `data_available`, `unavailable_reason`.
- **`GET /api/v1/officer/ai/event-contracts`**
  - Returns canonical Group 3 ↔ Group 4 event schemas (`list[AgentEventContract]`).

## Existing Reused Endpoints (`agent_ops_routes.py` & `operations_routes.py`)
- `GET /api/v1/officer/ai/interventions` — pending approvals, failed/blocked investigations.
- `GET /api/v1/officer/ai/analytics` — live execution, tool-call, failure rate, and job counts.
- `GET /api/v1/officer/ai/intelligence` — predictive & district intelligence.
- `GET /api/v1/officer/ai/memory` / `POST .../revoke` — scoped agent memory controls.
- `POST /api/v1/officer/ai/feedback` / `GET .../analytics` / `POST .../promote` — officer feedback loop.
- `GET /api/v1/admin/department-ai/readiness` — readiness checks per department.
- `POST /api/v1/admin/traces/publish` / `GET /admin/traces/shares` / `DELETE /admin/traces/{share_token}` — sanitized trace sharing.
- `GET /api/v1/public/execution-trace/{share_token}` — public sanitized projection (PII removed).
- `POST /api/v1/admin/department-ai/playground` — safe sandbox evaluation.
