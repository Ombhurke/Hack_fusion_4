# Group 3: AI Agent Control Center — Architecture

## Core Principle
**Intelligence is not Authority.** AI agents analyze, classify, recommend, and coordinate. Deterministic backend authorization, RLS, and human approval govern every restricted state change.

## Architecture Layers
- **Frontend (`frontend/src/features/agent-operations/`):**
  - `AgentOperationsCenterPage.tsx` — unified operational console (`Investigation Workspace`, `Agent Registry & Health`, `Intervention Inbox`, `Memory & Feedback`, `Analytics`, `Readiness`, `District Intelligence`, `Sandbox Playground`, `Sanitized Trace`).
  - `AdminExecutionExplorerPage.tsx` — execution explorer & replay.
  - `components/AgentRegistryPanel.tsx` — live registered agents, tool grants, run health, capability status matrix, and Group 3 ↔ Group 4 event contracts.
- **Backend (`backend/app/features/department_ai/`):**
  - `agent_ops_routes.py` — interventions, analytics, intelligence, readiness, traces, memory, playground.
  - `agent_registry_routes.py` — `GET /api/v1/officer/ai/registry` & `GET /api/v1/officer/ai/event-contracts`.
  - `operations_routes.py` — enable/disable/pause/publish agent lifecycle controls.
  - `approval_service.py` — human approval, rejection, override, and immutable audit logging.
  - `execution_explorer.py` — run & event exploration and durable trace sharing.
- **Persistence (PostgreSQL / Supabase):**
  - Existing authoritative tables: `app.department_agents`, `app.department_agent_revisions`, `app.agent_templates`, `app.agent_tool_grants`, `app.department_ai_runs`, `app.department_ai_tool_invocations`, `app.ai_action_approvals`, `app.execution_events`, `app.audit_events`, `app.workflow_jobs`.
  - **Zero duplicate tables created.**

## System Boundaries
- **Group 3 owns:** AI agent registry, execution monitoring, approval governance, capability status, and event contracts.
- **Group 4 owns:** Contractor registry, eligibility, nearest discovery, and work-order lifecycle.
- **n8n:** Workflow orchestration via published event contracts.
- **Python communication service:** Email, WhatsApp, and phone delivery.
- **Main LokSuno backend:** Single source of truth.
