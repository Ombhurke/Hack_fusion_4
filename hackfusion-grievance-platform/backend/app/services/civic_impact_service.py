"""Risk-over-Noise civic impact & vulnerable-landmark proximity service (#4).

Computes an explainable public-safety risk boost when a grievance is located
near vulnerable public infrastructure (schools, hospitals, anganwadis, public
water supply points, or flood-prone nalla zones). Never overrides mandatory
policy sensitivity or automatic-closure restrictions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

LandmarkType = Literal["school", "hospital", "anganwadi", "water_supply", "flood_zone"]


@dataclass(frozen=True)
class PublicCivicLandmark:
    """Public civic infrastructure reference point (non-personal open data)."""

    name: str
    landmark_type: LandmarkType
    latitude: float
    longitude: float


@dataclass(frozen=True)
class CivicRiskAssessment:
    """Explainable proximity-based public-safety risk context."""

    has_vulnerable_proximity: bool
    nearest_landmark_name: str | None = None
    nearest_landmark_type: LandmarkType | None = None
    distance_meters: int | None = None
    risk_multiplier: float = 1.0
    risk_boost_reason: str | None = None


# Verified public civic-landmark reference coordinates for Nanded Municipal Corporation
PUBLIC_CIVIC_LANDMARKS: tuple[PublicCivicLandmark, ...] = (
    PublicCivicLandmark(
        name="ZP Primary School, Vazirabad",
        landmark_type="school",
        latitude=19.1615,
        longitude=77.3112,
    ),
    PublicCivicLandmark(
        name="Dr. Shankarrao Chavan Govt Hospital",
        landmark_type="hospital",
        latitude=19.1538,
        longitude=77.3095,
    ),
    PublicCivicLandmark(
        name="Anganwadi Kendra #14, Shivaji Nagar",
        landmark_type="anganwadi",
        latitude=19.1682,
        longitude=77.3154,
    ),
    PublicCivicLandmark(
        name="NMC Main Water Filtration & Standpost, Godavari Bank",
        landmark_type="water_supply",
        latitude=19.1496,
        longitude=77.3168,
    ),
    PublicCivicLandmark(
        name="Cidco Nanded Primary Health Centre",
        landmark_type="hospital",
        latitude=19.1745,
        longitude=77.3260,
    ),
    PublicCivicLandmark(
        name="Itwara Nalla Low-Lying Flood Zone",
        landmark_type="flood_zone",
        latitude=19.1572,
        longitude=77.3198,
    ),
    PublicCivicLandmark(
        name="Taroda Naka Municipal School",
        landmark_type="school",
        latitude=19.1810,
        longitude=77.3045,
    ),
)

_HIGH_SENSITIVITY_LANDMARKS: frozenset[LandmarkType] = frozenset(
    {"school", "hospital", "anganwadi"}
)
MAX_IMPACT_RADIUS_METERS = 250


def _haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    earth_radius_m = 6_371_000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(d_lambda / 2.0) ** 2)
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return earth_radius_m * c


def assess_vulnerable_proximity(
    latitude: float | None,
    longitude: float | None,
    landmarks: tuple[PublicCivicLandmark, ...] = PUBLIC_CIVIC_LANDMARKS,
) -> CivicRiskAssessment:
    """Assess whether coordinates fall within 250m of a vulnerable civic landmark."""
    if latitude is None or longitude is None:
        return CivicRiskAssessment(has_vulnerable_proximity=False)

    nearest: PublicCivicLandmark | None = None
    nearest_dist = float("inf")
    for lm in landmarks:
        dist = _haversine_meters(latitude, longitude, lm.latitude, lm.longitude)
        if dist < nearest_dist:
            nearest_dist = dist
            nearest = lm

    if nearest is None or nearest_dist > MAX_IMPACT_RADIUS_METERS:
        return CivicRiskAssessment(has_vulnerable_proximity=False)

    rounded_m = max(1, round(nearest_dist))
    if rounded_m <= 100 and nearest.landmark_type in _HIGH_SENSITIVITY_LANDMARKS:
        multiplier = 2.0
    elif rounded_m <= 150:
        multiplier = 1.6
    else:
        multiplier = 1.35

    reason = f"Public Safety Boost · {rounded_m}m from {nearest.name}"
    return CivicRiskAssessment(
        has_vulnerable_proximity=True,
        nearest_landmark_name=nearest.name,
        nearest_landmark_type=nearest.landmark_type,
        distance_meters=rounded_m,
        risk_multiplier=multiplier,
        risk_boost_reason=reason,
    )
