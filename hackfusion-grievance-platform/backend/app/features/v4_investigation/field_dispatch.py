"""Select available field workers and share only a confirmed service location."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.features.work_orders.schemas import ContractorDirectoryRecord
from app.features.work_orders.service import _haversine_km


@dataclass(frozen=True)
class ServicePin:
    lat: float
    lon: float
    accuracy: float | None

    @property
    def coordinates(self) -> str:
        return f"{self.lat:.6f}, {self.lon:.6f}"

    @property
    def url(self) -> str:
        return (
            f"https://www.openstreetmap.org/?mlat={self.lat:.6f}&mlon={self.lon:.6f}"
            f"#map=17/{self.lat:.6f}/{self.lon:.6f}"
        )

    @property
    def label(self) -> str:
        suffix = f" (accuracy ±{self.accuracy:.0f} m)" if self.accuracy is not None else ""
        return f"{self.coordinates}{suffix}\n{self.url}"


def service_pin(conn: Any, gid: str) -> ServicePin | None:
    row = conn.execute(
        """
        SELECT extensions.ST_Y(gl.exact_point::extensions.geometry),
               extensions.ST_X(gl.exact_point::extensions.geometry),
               gl.location_source, gl.accuracy_metres, gl.consent_granted_at IS NOT NULL
        FROM app.grievance_locations gl
        JOIN app.grievances g ON g.id = gl.grievance_id
        JOIN app.category_master cm ON cm.category_id = g.category_id
        WHERE gl.grievance_id = %s::uuid AND gl.exact_point IS NOT NULL
          AND gl.confirmed_by_citizen_at IS NOT NULL
          AND NOT (g.is_sensitive OR g.identity_hiding OR cm.sensitive OR cm.identity_hiding)
        """,
        (gid,),
    ).fetchone()
    if not row:
        return None
    lat, lon, source, accuracy, consent = row
    if source == "BROWSER_GPS_CONFIRMED":
        if not consent or accuracy is None or not 0 <= accuracy <= 150:
            return None
    elif source not in {"GEOCODED_SEARCH_CONFIRMED", "MANUAL_MAP_PIN_CONFIRMED"}:
        return None
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return ServicePin(lat, lon, accuracy if source == "BROWSER_GPS_CONFIRMED" else None)


def active_inspections(conn: Any, ids: list[UUID], gid: str) -> dict[UUID, int]:
    # V4 coordination uses field_work_tasks outside the legacy work-order ledger.
    return dict(
        conn.execute(
            """
        SELECT f.contact_id, count(*) FROM app.field_work_tasks f
        JOIN app.grievances g ON g.id = f.grievance_id
        WHERE f.contact_id = ANY(%s::uuid[]) AND f.grievance_id <> %s::uuid
          AND f.idempotency_key LIKE 'v4-wo:%%'
          AND f.workflow_state NOT IN ('CANCELLED','COMPLETED','BLOCKED')
          AND g.status NOT IN ('RESOLVED','CLOSED','WITHDRAWN','REJECTED')
        GROUP BY f.contact_id
        """,
            (ids, gid),
        ).fetchall()
    )


def at_capacity(worker: ContractorDirectoryRecord, inspections: int) -> bool:
    return (
        worker.active_work_orders_count + worker.active_assignments_count + inspections
        >= worker.max_concurrent_work_orders
    )


def rank_workers(
    workers: list[ContractorDirectoryRecord],
    pin: ServicePin | None,
    loads: dict[UUID, int],
) -> list[ContractorDirectoryRecord]:
    ranked = []
    for worker in workers:
        active = loads.get(worker.id, 0)
        if not worker.is_eligible_for_assignment or at_capacity(worker, active):
            continue
        distance = float("inf")
        if pin and worker.base_latitude is not None and worker.base_longitude is not None:
            distance = _haversine_km(pin.lat, pin.lon, worker.base_latitude, worker.base_longitude)
        if worker.service_radius_km is not None and distance > worker.service_radius_km:
            continue
        utilization = (
            worker.active_work_orders_count + worker.active_assignments_count + active
        ) / worker.max_concurrent_work_orders
        ranked.append(
            ((utilization, distance, len(worker.service_categories), str(worker.id)), worker)
        )
    return [worker for _, worker in sorted(ranked, key=lambda entry: entry[0])]
