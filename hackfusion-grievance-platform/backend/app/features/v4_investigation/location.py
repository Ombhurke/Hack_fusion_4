"""Permitted coordinate, landmark, asset, and jurisdiction resolver for A03."""

from __future__ import annotations

from .schemas import (
    ContradictionRecord,
    InvestigationIntakeInput,
    PermittedGeoResolution,
    ServiceZoneRecord,
    UnknownRecord,
)


def _coords_in_zone(lat: float, lon: float, zone: ServiceZoneRecord) -> bool:
    if None in (zone.min_lat, zone.max_lat, zone.min_lon, zone.max_lon):
        return False
    return (
        float(zone.min_lat) <= lat <= float(zone.max_lat)  # type: ignore[arg-type]
        and float(zone.min_lon) <= lon <= float(zone.max_lon)  # type: ignore[arg-type]
    )


def resolve_permitted_location(
    intake: InvestigationIntakeInput,
    *,
    service_zones: list[ServiceZoneRecord],
) -> tuple[PermittedGeoResolution, list[ContradictionRecord], list[UnknownRecord]]:
    """Resolve location & ownership without silent GPS assumptions."""
    contradictions: list[ContradictionRecord] = []
    unknowns: list[UnknownRecord] = []

    has_coords = intake.permitted_lat is not None and intake.permitted_lon is not None
    gps_permitted = bool(intake.gps_consent and not intake.identity_hiding and has_coords)

    gps_zones: list[ServiceZoneRecord] = []
    usable_gps = False
    if gps_permitted and intake.permitted_lat is not None and intake.permitted_lon is not None:
        max_acc = 150.0
        acc = intake.gps_accuracy_meters
        if acc is not None and acc > max_acc:
            unknowns.append(
                UnknownRecord(
                    code="GPS_LOW_ACCURACY_IGNORED",
                    field="location",
                    summary=(
                        f"Permitted GPS accuracy {acc:.1f}m exceeds {max_acc:.0f}m threshold; "
                        "refusing silent GPS snapping."
                    ),
                    question="Please confirm the nearest street landmark or ward/locality.",
                    blocking=False,
                )
            )
        elif acc is None:
            unknowns.append(
                UnknownRecord(
                    code="GPS_ACCURACY_UNSPECIFIED",
                    field="location",
                    summary=(
                        "GPS coordinates omitted accuracy metadata; refusing silent pin snap."
                    ),
                    question="Please provide GPS accuracy or confirm locality/landmark.",
                    blocking=False,
                )
            )
        else:
            usable_gps = True
            gps_zones = [
                z
                for z in service_zones
                if _coords_in_zone(intake.permitted_lat, intake.permitted_lon, z)
            ]

    text_zones: list[ServiceZoneRecord] = []
    for zone in service_zones:
        asset_hit = bool(intake.asset_id and intake.asset_id in zone.asset_ids)
        landmark_hit = bool(
            intake.landmark and any(intake.landmark.lower() in lm.lower() for lm in zone.landmarks)
        )
        locality_hit = bool(
            intake.locality and intake.locality.lower() == zone.ward_or_locality.lower()
        )
        jur_hit = bool(
            intake.jurisdiction_code
            and intake.jurisdiction_code.lower() == zone.jurisdiction_code.lower()
        )
        if asset_hit or landmark_hit or locality_hit:
            text_zones.append(zone)
        elif jur_hit and not (intake.locality or intake.landmark or intake.asset_id):
            text_zones.append(zone)

    combined = {z.zone_id: z for z in [*gps_zones, *text_zones]}
    matched = list(combined.values())

    # Check if GPS-matched zone disagrees with reporter locality/jurisdiction zone
    if gps_zones and text_zones:
        gps_ids = {z.zone_id for z in gps_zones}
        txt_ids = {z.zone_id for z in text_zones}
        if gps_ids.isdisjoint(txt_ids):
            contradictions.append(
                ContradictionRecord(
                    code="LOCATION_GPS_TEXT_CONFLICT",
                    field="jurisdiction_or_zone",
                    summary=(
                        f"Permitted GPS zone ({','.join(sorted(gps_ids))}) conflicts with "
                        f"reported locality/asset zone ({','.join(sorted(txt_ids))})."
                    ),
                    sources=["gps_fix", "intake_locality_or_asset"],
                    blocking=True,
                )
            )

    dept_matched = [z for z in matched if z.department_code == intake.department_code]
    effective_zones = dept_matched or matched
    owner_ids = sorted({z.owner_id for z in effective_zones})

    if not effective_zones and not any(
        [intake.locality, intake.taluka, intake.landmark, intake.asset_id, usable_gps]
    ):
        prompt = (
            "Please share the ward/locality, nearest landmark, or pole/asset ID so ownership "
            "and service zone can be verified without guessing GPS."
        )
        unknowns.append(
            UnknownRecord(
                code="MISSING_LOCATION_CONTEXT",
                field="location",
                summary="No locality, landmark, asset ID, or usable GPS coordinates supplied.",
                question=prompt,
                blocking=True,
            )
        )
        return (
            PermittedGeoResolution(
                status="MISSING",
                jurisdiction_code=intake.jurisdiction_code,
                taluka=intake.taluka,
                locality=intake.locality,
                landmark=intake.landmark,
                asset_id=intake.asset_id,
                gps_permitted=usable_gps,
                gps_lat=intake.permitted_lat if usable_gps else None,
                gps_lon=intake.permitted_lon if usable_gps else None,
                gps_accuracy_meters=intake.gps_accuracy_meters if usable_gps else None,
                assumed_gps_avoided=True,
                matched_owner_ids=[],
                missing_context_prompt=prompt,
            ),
            contradictions,
            unknowns,
        )

    if len(owner_ids) > 1 or contradictions:
        prompt = (
            "Ownership spans multiple candidate service zones or conflicts with GPS/locality; "
            "confirm exact landmark, ward, or asset ID."
        )
        if not contradictions:
            contradictions.append(
                ContradictionRecord(
                    code="AMBIGUOUS_ZONE_OWNERSHIP",
                    field="owner_id",
                    summary=(
                        f"Multiple candidate owners matched ({', '.join(owner_ids)}); "
                        "explicit context check required."
                    ),
                    sources=[z.zone_id for z in effective_zones],
                    blocking=True,
                )
            )
        return (
            PermittedGeoResolution(
                status="CONTRADICTORY",
                jurisdiction_code=(
                    effective_zones[0].jurisdiction_code
                    if effective_zones
                    else intake.jurisdiction_code
                ),
                taluka=intake.taluka,
                locality=intake.locality,
                ward_or_zone=effective_zones[0].zone_id if effective_zones else None,
                landmark=intake.landmark,
                asset_id=intake.asset_id,
                gps_permitted=usable_gps,
                gps_lat=intake.permitted_lat if usable_gps else None,
                gps_lon=intake.permitted_lon if usable_gps else None,
                gps_accuracy_meters=intake.gps_accuracy_meters if usable_gps else None,
                assumed_gps_avoided=True,
                matched_owner_ids=owner_ids,
                missing_context_prompt=prompt,
            ),
            contradictions,
            unknowns,
        )

    resolved_zone = effective_zones[0] if effective_zones else None
    status = "RESOLVED" if resolved_zone is not None else "COARSE_ONLY"
    prompt = None
    if status == "COARSE_ONLY":
        prompt = (
            "Only coarse locality/taluka provided; confirm asset or landmark if zone lookup fails."
        )
        unknowns.append(
            UnknownRecord(
                code="SERVICE_ZONE_UNMATCHED",
                field="service_zone",
                summary="Coarse locality did not match an approved service-zone master polygon.",
                question=prompt,
                blocking=True,
            )
        )

    return (
        PermittedGeoResolution(
            status=status,
            jurisdiction_code=(
                resolved_zone.jurisdiction_code if resolved_zone else intake.jurisdiction_code
            ),
            taluka=intake.taluka,
            locality=intake.locality or (resolved_zone.ward_or_locality if resolved_zone else None),
            ward_or_zone=resolved_zone.zone_id if resolved_zone else None,
            landmark=intake.landmark,
            asset_id=intake.asset_id,
            gps_permitted=usable_gps,
            gps_lat=intake.permitted_lat if usable_gps else None,
            gps_lon=intake.permitted_lon if usable_gps else None,
            gps_accuracy_meters=intake.gps_accuracy_meters if usable_gps else None,
            assumed_gps_avoided=True,
            matched_owner_ids=owner_ids,
            missing_context_prompt=prompt,
        ),
        contradictions,
        unknowns,
    )
