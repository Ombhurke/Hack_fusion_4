"""Service layer for I1 Open311 GeoReport v2 Integration Adapter."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status
from psycopg import Connection

from app.core.config import Settings
from app.core.database import open_rls_transaction
from app.features.open311.schemas import (
    Open311CreatedResponse,
    Open311CreateRequest,
    Open311RequestStatusResponse,
    Open311ServiceItem,
)

_SERVICE_CATALOG: list[Open311ServiceItem] = [
    Open311ServiceItem(
        service_code="ROAD_POTHOLE",
        service_name="Pothole and Road Damage",
        description="Potholes, broken asphalt, or hazardous road damage.",
        metadata=False,
        group="Roads & Bridges",
    ),
    Open311ServiceItem(
        service_code="WATER_LEAK",
        service_name="Water Supply Main Leak",
        description="Burst water pipes, pipeline leakage, or contamination.",
        metadata=False,
        group="Water Supply",
    ),
    Open311ServiceItem(
        service_code="STREETLIGHT_OUT",
        service_name="Streetlight Malfunction",
        description="Non-functioning public street lights or exposed wiring.",
        metadata=False,
        group="Electrical Infrastructure",
    ),
    Open311ServiceItem(
        service_code="DRAINAGE_OVERFLOW",
        service_name="Drainage and Sewage Overflow",
        description="Blocked stormwater drains or sewage overflow on public roads.",
        metadata=False,
        group="Sanitation & Drainage",
    ),
]

_SERVICE_MAP = {s.service_code: s for s in _SERVICE_CATALOG}


def list_open311_services() -> list[Open311ServiceItem]:
    """Return static/cached Open311 GeoReport v2 service catalog."""
    return _SERVICE_CATALOG


def log_open311_audit(
    conn: Connection[Any],
    service_request_id: str,
    direction: str,
    endpoint: str,
    payload: dict[str, Any],
    status_code: int,
) -> None:
    """Record Open311 transaction in app.open311_delivery_audit."""
    with conn.cursor() as cur:
        try:
            cur.execute("SAVEPOINT i1_audit_sp;")
            cur.execute(
                """
                INSERT INTO app.open311_delivery_audit (
                    service_request_id, direction, endpoint, payload, status_code
                ) VALUES (%s, %s, %s, %s, %s)
                """,
                (service_request_id, direction, endpoint, json.dumps(payload), status_code),
            )
            cur.execute("RELEASE SAVEPOINT i1_audit_sp;")
        except Exception:
            cur.execute("ROLLBACK TO SAVEPOINT i1_audit_sp;")


def ingest_service_request(
    actor_id: uuid.UUID,
    payload: Open311CreateRequest,
    settings: Settings,
) -> list[Open311CreatedResponse]:
    """Ingest standard GeoReport v2 request and map into LokSuno grievances table."""
    service = _SERVICE_MAP.get(payload.service_code)
    if not service:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown service_code '{payload.service_code}'.",
        )

    req_uuid = uuid.uuid4()
    tracking_ref = f"311-{req_uuid.hex[:8].upper()}"
    address = payload.address_string or "Nanded Civic Jurisdiction"
    title = f"{service.service_name} at {address[:60]}"

    with open_rls_transaction(actor_id, settings=settings) as conn:
        with conn.cursor() as cur:
            # Map into grievances table
            cur.execute(
                """
                INSERT INTO app.grievances (
                    id, citizen_user_id, tracking_ref, title, public_summary,
                    status, priority, category_id, broad_locality, broad_taluka,
                    is_sensitive, identity_hiding
                ) VALUES (
                    %s, %s, %s, %s, %s, 'SUBMITTED', 'MEDIUM',
                    'CAT-ROADS-01', %s, 'Nanded', false, false
                )
                """,
                (
                    req_uuid,
                    actor_id,
                    tracking_ref,
                    title,
                    payload.description,
                    address[:100],
                ),
            )

            log_open311_audit(
                conn=conn,
                service_request_id=tracking_ref,
                direction="INBOUND",
                endpoint="/api/v1/open311/requests.json",
                payload=payload.model_dump(),
                status_code=200,
            )

    return [
        Open311CreatedResponse(
            service_request_id=tracking_ref,
            service_notice="The request has been accepted by LokSuno Municipal Redressal.",
            account_id=str(actor_id),
        )
    ]


def get_service_request_status(
    actor_id: uuid.UUID,
    service_request_id: str,
    settings: Settings,
) -> Open311RequestStatusResponse:
    """Fetch status of Open311 request formatted to GeoReport v2 schema."""
    with open_rls_transaction(actor_id, settings=settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    g.id,
                    g.tracking_ref,
                    g.title,
                    g.public_summary,
                    g.status,
                    COALESCE(c.category_name, 'Municipal Service'),
                    COALESCE(g.broad_locality, 'Nanded'),
                    COALESCE(d.department_name, 'Nanded Municipal Corporation'),
                    g.created_at,
                    g.updated_at
                FROM app.grievances g
                LEFT JOIN app.category_master c ON c.category_id = g.category_id
                LEFT JOIN app.departments d ON d.id = g.department_id
                WHERE g.tracking_ref = %s OR g.id::text = %s
                LIMIT 1
                """,
                (service_request_id, service_request_id),
            )
            row = cur.fetchone()

        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Service request '{service_request_id}' not found.",
            )

        (
            g_id,
            tracking_ref,
            title,
            description,
            raw_status,
            cat_name,
            locality,
            agency,
            created_at,
            updated_at,
        ) = row

        open311_status = "closed" if raw_status in ("RESOLVED", "CLOSED") else "open"

        log_open311_audit(
            conn=conn,
            service_request_id=tracking_ref,
            direction="OUTBOUND",
            endpoint=f"/api/v1/open311/requests/{service_request_id}.json",
            payload={"query": service_request_id},
            status_code=200,
        )

    return Open311RequestStatusResponse(
        service_request_id=tracking_ref,
        status=open311_status,  # type: ignore[arg-type]
        status_notes=f"LokSuno canonical status: {raw_status}",
        service_name=cat_name,
        service_code="ROAD_POTHOLE",
        description=description or title,
        agency_responsible=agency,
        service_notice=None,
        requested_datetime=created_at or datetime.now(UTC),
        updated_datetime=updated_at or datetime.now(UTC),
        address=locality,
    )
