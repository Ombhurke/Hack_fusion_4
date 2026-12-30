"""Group 3 AI Agent Control Center: Agent Registry, Capabilities & Event Contracts.

Reads real registered agents, tool grants, and execution run counts from existing
tables (`app.department_agents`, `app.agent_tool_grants`, `app.department_ai_runs`).
Never fabricates agent activity, execution statuses, or capabilities.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

import psycopg.errors
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings, get_settings
from app.core.database import open_rls_transaction
from app.features.ai_support.config import get_ai_support_settings

registry_router = APIRouter()

CapabilityStatus = Literal["operational", "unavailable_missing_config", "planned"]
AgentHealthStatus = Literal["healthy", "degraded", "idle", "disabled", "unknown"]


class AgentRegistryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: str
    agent_name: str
    description: str
    category: str
    department_code: str | None = None
    department_name: str | None = None
    status: str
    enabled: bool
    health: AgentHealthStatus
    permissions: list[str] = Field(default_factory=list)
    total_executions: int = 0
    completed_executions: int = 0
    failed_executions: int = 0
    running_executions: int = 0
    waiting_approval_executions: int = 0
    last_execution_at: datetime | None = None


class AgentCapabilityEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capability_id: str
    name: str
    status: CapabilityStatus
    module_ref: str
    note: str


class AgentEventContract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_name: str
    producer: str
    correlation_fields: list[str]
    description: str


class AgentRegistryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agents: list[AgentRegistryEntry] = Field(default_factory=list)
    total_registered: int = 0
    active_count: int = 0
    disabled_count: int = 0
    degraded_count: int = 0
    capabilities: list[AgentCapabilityEntry] = Field(default_factory=list)
    event_contracts: list[AgentEventContract] = Field(default_factory=list)
    data_available: bool = True
    unavailable_reason: str | None = None


GROUP3_EVENT_CONTRACTS: list[AgentEventContract] = [
    AgentEventContract(
        event_name="agent.execution.started",
        producer="group3.department_ai",
        correlation_fields=[
            "correlation_id",
            "execution_id",
            "agent_id",
            "grievance_id",
            "work_order_id",
        ],
        description="Emitted when an authorized AI agent execution enters running state.",
    ),
    AgentEventContract(
        event_name="agent.execution.completed",
        producer="group3.department_ai",
        correlation_fields=[
            "correlation_id",
            "execution_id",
            "agent_id",
            "grievance_id",
            "work_order_id",
        ],
        description="Emitted when an agent run finishes cleanly with structured summary output.",
    ),
    AgentEventContract(
        event_name="agent.execution.failed",
        producer="group3.department_ai",
        correlation_fields=[
            "correlation_id",
            "execution_id",
            "agent_id",
            "grievance_id",
            "work_order_id",
        ],
        description="Emitted when an agent run fails or exhausts retries, preserving error code.",
    ),
    AgentEventContract(
        event_name="agent.approval.requested",
        producer="group3.approval_service",
        correlation_fields=["correlation_id", "approval_id", "execution_id", "grievance_id"],
        description="Emitted when an agent recommendation requires authorized human approval.",
    ),
    AgentEventContract(
        event_name="agent.approval.completed",
        producer="group3.approval_service",
        correlation_fields=[
            "correlation_id",
            "approval_id",
            "decision",
            "actor_user_id",
            "grievance_id",
        ],
        description="Emitted after an officer approves, rejects, or overrides a recommendation.",
    ),
]


def _derive_agent_health(
    *,
    enabled: bool,
    status_value: str,
    total_executions: int,
    failed_executions: int,
) -> AgentHealthStatus:
    if not enabled or status_value.lower() in {"disabled", "paused", "archived", "inactive"}:
        return "disabled"
    if total_executions == 0:
        return "idle"
    failure_ratio = failed_executions / max(1, total_executions)
    if failure_ratio >= 0.25:
        return "degraded"
    return "healthy"


def build_capability_matrix(settings: Settings) -> list[AgentCapabilityEntry]:
    ai_cfg = get_ai_support_settings()
    has_llm = bool(
        (ai_cfg.api_key and ai_cfg.provider in {"gemini", "openai_compatible"})
        or settings.llm_api_key
        or settings.gemini_api_key
    )
    has_db = bool(settings.database_url)
    llm_status: CapabilityStatus = "operational" if has_llm else "unavailable_missing_config"
    db_status: CapabilityStatus = "operational" if has_db else "unavailable_missing_config"
    llm_note = (
        "Configured with server-side LLM credentials."
        if has_llm
        else "Requires LLM_API_KEY or GEMINI_API_KEY in server environment."
    )
    return [
        AgentCapabilityEntry(
            capability_id="grievance_classification",
            name="Grievance Classification",
            status=llm_status,
            module_ref="app.features.department_ai.classification_service",
            note=llm_note,
        ),
        AgentCapabilityEntry(
            capability_id="priority_urgency_analysis",
            name="Priority & Urgency Analysis",
            status=db_status,
            module_ref="app.features.priority_intelligence",
            note="Deterministic policy rules backed by category master & SLA metadata.",
        ),
        AgentCapabilityEntry(
            capability_id="duplicate_detection",
            name="Duplicate Grievance Detection",
            status=db_status,
            module_ref="app.features.department_ai.historical_case_retrieval",
            note="Uses persisted grievance similarity features and historical records.",
        ),
        AgentCapabilityEntry(
            capability_id="sla_monitoring",
            name="SLA Monitoring Intelligence",
            status=db_status,
            module_ref="app.features.department_ai.proactive_monitoring",
            note="Evaluates live SLA deadlines from app.grievances and category policy.",
        ),
        AgentCapabilityEntry(
            capability_id="department_coordination",
            name="Department Coordination Recommendations",
            status=llm_status,
            module_ref="app.features.department_ai.supervisor_coordination_service",
            note=llm_note,
        ),
        AgentCapabilityEntry(
            capability_id="communication_intelligence",
            name="Communication Intelligence",
            status=llm_status,
            module_ref="app.features.ai_support.langgraph_agent",
            note=(
                "Drafts & triages messages; delivery is owned by the Python communication service."
            ),
        ),
        AgentCapabilityEntry(
            capability_id="resolution_verification",
            name="Resolution Verification Intelligence",
            status=llm_status,
            module_ref="app.features.department_ai.cnn_image_evaluator",
            note="Assists officers with evidence comparison; never auto-closes sensitive cases.",
        ),
    ]


def _require_staff_or_admin(actor: AuthenticatedCitizen, settings: Settings) -> None:
    from app.features.officer_dashboard import service as officer_dashboard_service
    from app.services import admin_service

    try:
        admin_service.verify_admin_session(actor, settings)
        return
    except HTTPException as exc:
        if exc.status_code != status.HTTP_403_FORBIDDEN:
            raise

    officer_dashboard_service.get_officer_context(actor, settings)


@registry_router.get(
    "/officer/ai/event-contracts",
    response_model=list[AgentEventContract],
)
def get_group3_event_contracts(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> list[AgentEventContract]:
    """Return canonical Group 3 <-> Group 4 event schemas for integration."""
    _require_staff_or_admin(actor, settings)
    return GROUP3_EVENT_CONTRACTS


@registry_router.get(
    "/officer/ai/registry",
    response_model=AgentRegistryResponse,
)
def get_agent_registry(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    settings: Settings = Depends(get_settings),
) -> AgentRegistryResponse:
    """Return real registered agents, tool permissions, run stats, health & capabilities."""
    _require_staff_or_admin(actor, settings)
    capabilities = build_capability_matrix(settings)

    if not settings.database_url:
        return AgentRegistryResponse(
            capabilities=capabilities,
            event_contracts=GROUP3_EVENT_CONTRACTS,
            data_available=False,
            unavailable_reason="DATABASE_URL is not configured.",
        )

    agents: list[AgentRegistryEntry] = []
    try:
        with open_rls_transaction(actor.user_id, settings=settings) as conn:
            rows = conn.execute(
                """
                SELECT
                    da.id,
                    da.employee_name AS agent_name,
                    da.purpose AS description,
                    COALESCE(da.status, 'inactive') AS status,
                    d.source_department_id AS dept_code,
                    d.department_name AS dept_name
                FROM app.department_agents da
                LEFT JOIN app.departments d ON d.id = da.department_id
                ORDER BY da.created_at ASC;
                """
            ).fetchall()

            grants_by_agent: dict[str, list[str]] = {}
            try:
                conn.execute("SAVEPOINT sp_grants;")
                grant_rows = conn.execute(
                    """
                    SELECT department_agent_id, tool_name, permission_mode
                    FROM app.agent_tool_grants
                    WHERE permission_mode IN ('allow', 'require_approval')
                    ORDER BY tool_name ASC;
                    """
                ).fetchall()
                conn.execute("RELEASE SAVEPOINT sp_grants;")
                for ag_id, tool_name, mode in grant_rows:
                    grants_by_agent.setdefault(str(ag_id), []).append(f"{tool_name} ({mode})")
            except psycopg.errors.Error:
                conn.execute("ROLLBACK TO SAVEPOINT sp_grants;")

            stats_by_agent: dict[str, dict[str, Any]] = {}
            try:
                conn.execute("SAVEPOINT sp_runs;")
                run_rows = conn.execute(
                    """
                    SELECT
                        department_agent_id,
                        COUNT(*)::int AS total,
                        COUNT(*) FILTER (WHERE LOWER(status) = 'completed')::int AS completed,
                        COUNT(*) FILTER (WHERE LOWER(status) = 'failed')::int AS failed,
                        COUNT(*) FILTER (WHERE LOWER(status) = 'running')::int AS running,
                        COUNT(*) FILTER (WHERE LOWER(status) LIKE '%approval%')::int AS waiting,
                        MAX(created_at) AS last_at
                    FROM app.department_ai_runs
                    GROUP BY department_agent_id;
                    """
                ).fetchall()
                conn.execute("RELEASE SAVEPOINT sp_runs;")
                for ag_id, total, completed, failed, running, waiting, last_at in run_rows:
                    stats_by_agent[str(ag_id)] = {
                        "total": int(total or 0),
                        "completed": int(completed or 0),
                        "failed": int(failed or 0),
                        "running": int(running or 0),
                        "waiting": int(waiting or 0),
                        "last_at": last_at,
                    }
            except psycopg.errors.Error:
                conn.execute("ROLLBACK TO SAVEPOINT sp_runs;")

        for ag_id, name, desc, status_val, dept_code, dept_name in rows:
            sid = str(ag_id)
            st = str(status_val or "inactive")
            enabled = st.lower() == "active"
            sdict = stats_by_agent.get(sid, {})
            total = int(sdict.get("total", 0))
            failed = int(sdict.get("failed", 0))
            agents.append(
                AgentRegistryEntry(
                    agent_id=sid,
                    agent_name=str(name),
                    description=str(desc) or "Department-scoped AI investigation & triage agent.",
                    category="department_ai",
                    department_code=str(dept_code) if dept_code else None,
                    department_name=str(dept_name) if dept_name else None,
                    status=st,
                    enabled=enabled,
                    health=_derive_agent_health(
                        enabled=enabled,
                        status_value=st,
                        total_executions=total,
                        failed_executions=failed,
                    ),
                    permissions=grants_by_agent.get(sid, []),
                    total_executions=total,
                    completed_executions=int(sdict.get("completed", 0)),
                    failed_executions=failed,
                    running_executions=int(sdict.get("running", 0)),
                    waiting_approval_executions=int(sdict.get("waiting", 0)),
                    last_execution_at=sdict.get("last_at"),
                )
            )
    except psycopg.errors.Error as exc:
        return AgentRegistryResponse(
            capabilities=capabilities,
            event_contracts=GROUP3_EVENT_CONTRACTS,
            data_available=False,
            unavailable_reason=f"Registry database query unavailable: {exc.__class__.__name__}",
        )

    active_count = sum(1 for a in agents if a.enabled)
    disabled_count = len(agents) - active_count
    degraded_count = sum(1 for a in agents if a.health == "degraded")

    return AgentRegistryResponse(
        agents=agents,
        total_registered=len(agents),
        active_count=active_count,
        disabled_count=disabled_count,
        degraded_count=degraded_count,
        capabilities=capabilities,
        event_contracts=GROUP3_EVENT_CONTRACTS,
        data_available=True,
    )
