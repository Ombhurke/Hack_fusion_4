"""Pydantic schemas for I1 Open311 GeoReport v2 Adapter."""

from __future__ import annotations

import math
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class Open311ServiceItem(BaseModel):
    """Open311 GeoReport v2 Service Definition."""

    service_code: str
    service_name: str
    description: str
    metadata: bool = False
    type: str = "realtime"
    group: str = "Civic Infrastructure"


class Open311CreateRequest(BaseModel):
    """Open311 Service Request Ingestion Payload."""

    service_code: str = Field(..., min_length=2, max_length=64)
    description: str = Field(..., min_length=5, max_length=2000)
    lat: float | None = None
    long: float | None = None
    coordinate_provenance: Literal["explicit_coordinates", "map_pin", "address_only"] | None = None
    address_string: str | None = None
    email: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    phone: str | None = None
    api_key: str | None = None
    idempotency_token: str | None = None

    @model_validator(mode="after")
    def _validate_coordinates(self) -> Open311CreateRequest:
        has_lat = self.lat is not None
        has_long = self.long is not None
        if has_lat != has_long:
            raise ValueError("Both lat and long must be provided together as a coordinate pair.")
        if has_lat and has_long:
            assert self.lat is not None and self.long is not None
            if not math.isfinite(self.lat) or not math.isfinite(self.long):
                raise ValueError("Coordinates must be finite numbers.")
            if not (-90.0 <= self.lat <= 90.0):
                raise ValueError("Latitude must be between -90 and 90.")
            if not (-180.0 <= self.long <= 180.0):
                raise ValueError("Longitude must be between -180 and 180.")
            if self.coordinate_provenance == "address_only":
                raise ValueError("Coordinates cannot be supplied when provenance is address_only.")
        elif self.coordinate_provenance in ("explicit_coordinates", "map_pin"):
            raise ValueError(
                "Both lat and long are required when coordinate_provenance indicates coordinates."
            )
        return self


class Open311CreatedResponse(BaseModel):
    """Open311 Service Request Acknowledgment."""

    service_request_id: str
    service_notice: str
    account_id: str | None = None


class Open311RequestStatusResponse(BaseModel):
    """Open311 Request Inspection Result."""

    service_request_id: str
    status: Literal["open", "closed"]
    status_notes: str | None = None
    service_name: str
    service_code: str
    description: str
    agency_responsible: str
    service_notice: str | None = None
    requested_datetime: datetime
    updated_datetime: datetime
    lat: float | None = None
    long: float | None = None
    address: str | None = None


class Open311AuditItem(BaseModel):
    """Delivery and interchange audit log entry."""

    id: uuid.UUID
    service_request_id: str
    direction: Literal["INBOUND", "OUTBOUND"]
    endpoint: str
    payload: dict[str, Any]
    status_code: int
    created_at: datetime
