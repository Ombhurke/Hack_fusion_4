"""Adapter bridging existing Department AI incident candidates into v4 SharedIncidentCoordinator."""

from __future__ import annotations

from datetime import UTC, timedelta

from app.features.department_ai.knowledge_and_incident_schemas import ServerIncidentCandidate
from app.features.v4_incidents import (
    IncidentRecordView,
    IncidentReportCandidate,
    SharedIncidentCoordinator,
)


def candidate_from_server_incident(
    src: ServerIncidentCandidate,
    *,
    department_code: str,
    asset_id: str | None = None,
    segment_key: str | None = None,
    service_topology_key: str | None = None,
    is_sensitive: bool = False,
    identity_hiding: bool = False,
) -> IncidentReportCandidate:
    """Convert an existing ServerIncidentCandidate cleanly without mutating repository schemas."""
    created = (
        src.created_at.astimezone(UTC)
        if src.created_at.tzinfo
        else src.created_at.replace(tzinfo=UTC)
    )
    due = (
        src.sla_due_at.astimezone(UTC)
        if src.sla_due_at is not None and src.sla_due_at.tzinfo
        else (
            src.sla_due_at.replace(tzinfo=UTC)
            if src.sla_due_at is not None
            else created + timedelta(days=5)
        )
    )
    return IncidentReportCandidate(
        case_id=str(src.grievance_id),
        tracking_ref=src.tracking_ref,
        department_code=department_code,
        category_id=src.category_id,
        jurisdiction_code=src.jurisdiction_name,
        locality=src.broad_locality,
        asset_id=asset_id,
        segment_key=segment_key,
        service_topology_key=service_topology_key,
        title=src.title,
        description=src.description,
        lat=src.latitude,
        lon=src.longitude,
        occurred_at=created,
        case_due_at=due,
        is_sensitive=is_sensitive,
        identity_hiding=identity_hiding,
        independent_status=src.status,
    )


def coordinate_server_candidates(
    candidates: list[ServerIncidentCandidate],
    *,
    department_code: str,
    coordinator: SharedIncidentCoordinator | None = None,
    asset_id: str | None = None,
    segment_key: str | None = None,
    service_topology_key: str | None = None,
) -> list[IncidentRecordView]:
    """Coordinate legacy ServerIncidentCandidate records into locked v4 incidents."""
    coord = coordinator or SharedIncidentCoordinator()
    seen: dict[str, IncidentRecordView] = {}
    for item in candidates:
        converted = candidate_from_server_incident(
            item,
            department_code=department_code,
            asset_id=asset_id,
            segment_key=segment_key,
            service_topology_key=service_topology_key,
        )
        inc = coord.coordinate_report(converted)
        seen[inc.incident_id] = inc
    return list(seen.values())
