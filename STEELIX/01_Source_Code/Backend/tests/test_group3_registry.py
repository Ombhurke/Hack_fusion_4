"""Unit tests for Group 3 AI Agent Registry, health derivation, and event contracts."""

from __future__ import annotations

from app.core.config import Settings
from app.features.department_ai.agent_registry_routes import (
    GROUP3_EVENT_CONTRACTS,
    _derive_agent_health,
    build_capability_matrix,
)


def test_derive_agent_health_statuses() -> None:
    assert (
        _derive_agent_health(
            enabled=False, status_value="active", total_executions=10, failed_executions=0
        )
        == "disabled"
    )
    assert (
        _derive_agent_health(
            enabled=True, status_value="paused", total_executions=10, failed_executions=0
        )
        == "disabled"
    )
    assert (
        _derive_agent_health(
            enabled=True, status_value="active", total_executions=0, failed_executions=0
        )
        == "idle"
    )
    assert (
        _derive_agent_health(
            enabled=True, status_value="active", total_executions=10, failed_executions=1
        )
        == "healthy"
    )
    assert (
        _derive_agent_health(
            enabled=True, status_value="active", total_executions=4, failed_executions=1
        )
        == "degraded"
    )


def test_capability_matrix_reports_all_seven_honestly() -> None:
    settings = Settings(database_url="", llm_api_key=None, gemini_api_key=None)
    caps = build_capability_matrix(settings)
    ids = {c.capability_id for c in caps}
    assert ids == {
        "grievance_classification",
        "priority_urgency_analysis",
        "duplicate_detection",
        "sla_monitoring",
        "department_coordination",
        "communication_intelligence",
        "resolution_verification",
    }
    by_id = {c.capability_id: c for c in caps}
    assert by_id["priority_urgency_analysis"].status == "unavailable_missing_config"


def test_event_contracts_include_all_five_required_events() -> None:
    names = {e.event_name for e in GROUP3_EVENT_CONTRACTS}
    assert names == {
        "agent.execution.started",
        "agent.execution.completed",
        "agent.execution.failed",
        "agent.approval.requested",
        "agent.approval.completed",
    }
    for contract in GROUP3_EVENT_CONTRACTS:
        assert "correlation_id" in contract.correlation_fields
