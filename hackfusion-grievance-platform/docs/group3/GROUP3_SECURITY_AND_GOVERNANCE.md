# Group 3: Security and Governance

## Authorization & Access Control
- All `/api/v1/officer/ai/*` endpoints enforce authenticated JWT (`get_current_citizen`) followed by `_require_staff_or_admin()` (checks `admin_service.verify_admin_session()` or `officer_dashboard_service.get_officer_context()`).
- Citizen tokens receive `403 Forbidden` on every Group 3 control endpoint.
- Admin-only actions (`playground`, `traces/publish`, memory review) additionally require active admin role.

## Governance Invariants
1. **Intelligence is not Authority:** AI agents never auto-close sensitive grievances, reject grievances, or determine legal liability.
2. **Immutable Audit Trail:** Consequential decisions persist actor, action, target record, timestamp, model identity, policy outcome, and concise explanation in `app.audit_events`.
3. **No Secret Exposure:** LLM API keys, DB URLs, and storage keys stay strictly server-side; the capability matrix exposes only boolean-derived status strings (`operational` / `unavailable_missing_config`).
4. **Sanitized Public Traces:** `project_public_trace_events` strips complainant identity, confidential text, and precise personal coordinates before publication.
5. **No Fabricated Telemetry:** Empty databases return `0` counts and honest empty states rather than mock agent activity.
