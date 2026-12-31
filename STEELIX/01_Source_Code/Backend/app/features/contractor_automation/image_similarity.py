"""Advisory comparison of a contractor's BEFORE and AFTER photo, for officers only.

- Pure and offline: Pillow and numpy, no network and no database.
- It never approves, rejects or blocks anything. An officer reads one line and decides.
- It must never reach a contractor response, or the thresholds could be learned and gamed.
- "Visible change" means that the pictures differ at the same spot. It does not prove a repair.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import numpy as np
from PIL import Image, ImageFilter

from app.features.contractor_automation.safety_helpers import BeforeAfterProximityResult

# --- Thresholds, tuned on synthetic pictures. Review them with real field photos. ---
DUPLICATE_MAX_HAMMING = 5
DUPLICATE_MAX_CHANGE_PCT = 4.0
# A copy differs a little everywhere. One small part that differs clearly is a real change.
DUPLICATE_MAX_LOCAL_CHANGE_PCT = 8.0
SAME_SCENE_MIN_PCT = 55.0
VISIBLE_CHANGE_MIN_PCT = 5.0
FULL_CHANGE_CREDIT_PCT = 15.0
# Below this spread of grey levels (0-255) a picture has nothing to compare.
MIN_DETAIL_STD = 4.0

GPS_POINTS, SCENE_POINTS, CHANGE_POINTS = 35.0, 40.0, 25.0
DUPLICATE_SCORE_CAP = 15
LOCATION_MISMATCH_SCORE_CAP = 25
LOW_CHANGE_SCORE_CAP = 50
DIFFERENT_SCENE_SCORE_CAP = 45
GPS_MISSING_SCORE_CAP = 55

_SIZE = 128
_MAX_SHIFT = 12  # pixels of 128: the movement of a hand-held camera that is lined up again
_BORDER_WEIGHT, _CENTRE_WEIGHT = 1.0, 0.3
_HASH_BITS = 64

ProofVerdict = Literal[
    "LIKELY_DUPLICATE_IMAGE",
    "SAME_SPOT_WORK_VISIBLE",
    "SAME_SPOT_LOW_CHANGE",
    "SAME_GPS_DIFFERENT_SCENE",
    "LOCATION_MISMATCH",
    "GPS_MISSING_REVIEW",
    "INSUFFICIENT_DATA",
]


@dataclass(frozen=True)
class ProofAssessment:
    verdict: ProofVerdict
    combined_score: int
    one_line_summary: str
    risk_flags: tuple[str, ...] = ()
    exact_sha256_match: bool = False
    dhash_hamming_distance: int | None = None
    dhash_similarity_pct: float | None = None
    scene_edge_similarity_pct: float | None = None
    visual_change_pct: float | None = None
    gps_distance_meters: float | None = None


@dataclass(frozen=True)
class _Visual:
    hamming: int
    scene_pct: float
    change_pct: float
    local_change_pct: float

    @property
    def dhash_pct(self) -> float:
        return round(100.0 * (1 - self.hamming / _HASH_BITS), 1)


def _load_grey(raw: bytes | None) -> Image.Image | None:
    if not raw:
        return None
    try:
        with Image.open(io.BytesIO(raw)) as image:
            image.draft(
                "L", (_SIZE * 4, _SIZE * 4)
            )  # decodes a large JPEG at a fraction of its size
            return image.convert("L")
    except OSError, SyntaxError, ValueError, Image.DecompressionBombError:
        return None


def _pixels(image: Image.Image, size: tuple[int, int]) -> np.ndarray:
    return np.asarray(image.resize(size, Image.Resampling.BOX), dtype=np.float64)


def _dhash(image: Image.Image) -> np.ndarray:
    small = _pixels(image, (9, 8))
    return small[:, 1:] > small[:, :-1]


def _edges(image: Image.Image) -> np.ndarray:
    smooth = image.resize((_SIZE, _SIZE), Image.Resampling.BOX).filter(
        ImageFilter.GaussianBlur(1.2)
    )
    down, across = np.gradient(np.asarray(smooth, dtype=np.float64))
    strength = np.hypot(down, across)
    return (strength - strength.mean()) / max(float(strength.std()), 1e-6)


def _overlap(length: int, shift: int) -> tuple[slice, slice]:
    return (
        slice(max(0, shift), length + min(0, shift)),
        slice(max(0, -shift), length + min(0, -shift)),
    )


def _line_up(a: np.ndarray, b: np.ndarray) -> tuple[tuple[slice, slice], tuple[slice, slice]]:
    """The parts of two pictures that show the same place after a small camera movement."""
    match = np.fft.irfft2(np.fft.rfft2(a) * np.conj(np.fft.rfft2(b)), s=a.shape)
    steps = np.arange(-_MAX_SHIFT, _MAX_SHIFT + 1)
    near = match[np.ix_(steps, steps)]
    row, column = np.unravel_index(int(np.argmax(near)), near.shape)
    (a_rows, b_rows), (a_cols, b_cols) = (
        _overlap(_SIZE, int(steps[row])),
        _overlap(_SIZE, int(steps[column])),
    )
    return (a_rows, a_cols), (b_rows, b_cols)


def _tiles(values: np.ndarray, count: int) -> list[np.ndarray]:
    return [
        t for band in np.array_split(values, count) for t in np.array_split(band, count, axis=1)
    ]


def _scene_similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Likeness of the outlines. The border counts most, because the centre gets repaired."""
    total = weights = 0.0
    for i, (ta, tb) in enumerate(zip(_tiles(a, 3), _tiles(b, 3), strict=True)):
        da, db = ta - ta.mean(), tb - tb.mean()
        size_a, size_b = float(np.linalg.norm(da)), float(np.linalg.norm(db))
        if max(size_a, size_b) < 1e-3:
            continue  # nothing to see here in either picture
        weight = _CENTRE_WEIGHT if i == 4 else _BORDER_WEIGHT
        total += weight * max(0.0, float((da * db).sum()) / max(size_a * size_b, 1e-9))
        weights += weight
    return 100.0 * total / weights if weights else 0.0


def _compare(before: Image.Image, after: Image.Image) -> _Visual | None:
    grey_a, grey_b = _pixels(before, (_SIZE, _SIZE)), _pixels(after, (_SIZE, _SIZE))
    if min(float(grey_a.std()), float(grey_b.std())) < MIN_DETAIL_STD:
        return None
    edges_a, edges_b = _edges(before), _edges(after)
    part_a, part_b = _line_up(edges_a, edges_b)
    a, b = grey_a[part_a], grey_b[part_b]
    # Bring the second picture to the light of the first, so that a cloud is not a change.
    gain = min(2.0, max(0.5, float(a.std()) / max(float(b.std()), 1e-6)))
    change = np.abs(a - ((b - b.mean()) * gain + a.mean()))
    visual = _Visual(
        hamming=int(np.count_nonzero(_dhash(before) != _dhash(after))),
        scene_pct=round(_scene_similarity(edges_a[part_a], edges_b[part_b]), 1),
        change_pct=round(min(100.0, float(change.mean()) / 2.55), 1),
        local_change_pct=round(max(float(t.mean()) for t in _tiles(change, 8)) / 2.55, 1),
    )
    return (
        visual
        if math.isfinite(visual.scene_pct + visual.change_pct + visual.local_change_pct)
        else None
    )


def _time_flags(before: str | None, after: str | None) -> list[str]:
    try:
        first, second = datetime.fromisoformat(before or ""), datetime.fromisoformat(after or "")
        if first == second:
            return ["TIMESTAMP_IDENTICAL"]
        return ["TIMESTAMP_ORDER_INVALID"] if first > second else []
    except TypeError, ValueError:
        return []


def _metres(value: float) -> str:
    return f"{value:.1f} m" if value < 1000 else f"{value / 1000:.1f} km"


def assess_before_after(
    *,
    before_bytes: bytes | None,
    after_bytes: bytes | None,
    before_sha256: str | None = None,
    after_sha256: str | None = None,
    proximity: BeforeAfterProximityResult,
    site_distance_metres: float | None = None,
    before_captured_at: str | None = None,
    after_captured_at: str | None = None,
) -> ProofAssessment:
    """Compare both photos. `site_distance_metres` is how far AFTER lies from the reported place."""
    same_bytes = bool(before_bytes) and before_bytes == after_bytes
    exact = same_bytes or bool(before_sha256 and before_sha256 == after_sha256)
    flags = _time_flags(before_captured_at, after_captured_at)
    distance = proximity.distance_meters

    if not before_bytes or not after_bytes:
        return ProofAssessment(
            "INSUFFICIENT_DATA",
            0,
            "Both photos are needed",
            tuple(flags),
            exact,
            gps_distance_meters=distance,
        )
    before, after = _load_grey(before_bytes), _load_grey(after_bytes)
    visual = _compare(before, after) if before is not None and after is not None else None
    if visual is None:
        reason = (
            "A photo could not be read"
            if before is None or after is None
            else "A photo has too little detail to compare"
        )
        return ProofAssessment(
            "INSUFFICIENT_DATA", 0, reason, tuple(flags), exact, gps_distance_meters=distance
        )

    looks = f"Scene {visual.scene_pct:.0f}% · Change {visual.change_pct:.0f}%"
    where = f"GPS {_metres(distance)}" if distance is not None else "No GPS"
    copied = (
        visual.hamming <= DUPLICATE_MAX_HAMMING
        and visual.change_pct < DUPLICATE_MAX_CHANGE_PCT
        and visual.local_change_pct < DUPLICATE_MAX_LOCAL_CHANGE_PCT
    )
    off_site = (
        site_distance_metres is not None and site_distance_metres > proximity.max_radius_meters
    )
    if visual.change_pct < VISIBLE_CHANGE_MIN_PCT:
        flags.append("VERY_LOW_VISUAL_CHANGE")
    if visual.scene_pct < SAME_SCENE_MIN_PCT:
        flags.append("DIFFERENT_SCENE_ANGLE")
    if proximity.status == "OUTSIDE_RANGE":
        flags.append("GPS_OUTSIDE_RANGE")
    gps_missing = proximity.status.startswith("MISSING_")
    if gps_missing:
        flags.append("GPS_MISSING")
    if off_site:
        flags.append("SITE_OUTSIDE_RANGE")

    verdict: ProofVerdict
    if exact or copied:
        flags.append("EXACT_SHA256_MATCH" if exact else "PERCEPTUAL_DUPLICATE")
        verdict, cap = "LIKELY_DUPLICATE_IMAGE", DUPLICATE_SCORE_CAP
        kind = "SHA-256 match / " if exact else ""
        text = (
            f"Likely duplicate image ({kind}dHash {visual.dhash_pct:.0f}%"
            f" · Change {visual.change_pct:.0f}%)"
        )
    elif proximity.status == "OUTSIDE_RANGE":
        verdict, cap = "LOCATION_MISMATCH", LOCATION_MISMATCH_SCORE_CAP
        text = f"Photos taken {_metres(distance or 0.0)} apart ({looks})"
    elif off_site:
        verdict, cap = "LOCATION_MISMATCH", LOCATION_MISMATCH_SCORE_CAP
        text = (
            f"Photo taken {_metres(site_distance_metres or 0.0)} from the reported place ({looks})"
        )
    elif gps_missing:
        verdict, cap = "GPS_MISSING_REVIEW", GPS_MISSING_SCORE_CAP
        text = f"GPS missing, check by eye ({looks})"
    elif visual.scene_pct < SAME_SCENE_MIN_PCT:
        verdict, cap = "SAME_GPS_DIFFERENT_SCENE", DIFFERENT_SCENE_SCORE_CAP
        text = f"Different scene or angle, check by eye ({where} · {looks})"
    elif visual.change_pct < VISIBLE_CHANGE_MIN_PCT:
        verdict, cap = "SAME_SPOT_LOW_CHANGE", LOW_CHANGE_SCORE_CAP
        text = f"Same spot, little visible change ({where} · {looks})"
    else:
        verdict, cap = "SAME_SPOT_WORK_VISIBLE", 100
        text = f"Same spot, visible change ({where} · {looks})"

    near = 0.0
    if proximity.status == "MATCHED" and distance is not None and not off_site:
        near = 1 - 0.3 * distance / max(proximity.max_radius_meters, 1.0)
    points = (
        GPS_POINTS * near
        + SCENE_POINTS * visual.scene_pct / 100
        + CHANGE_POINTS * min(1.0, visual.change_pct / FULL_CHANGE_CREDIT_PCT)
    )
    return ProofAssessment(
        verdict=verdict,
        combined_score=max(0, min(cap, round(points))),
        one_line_summary=text,
        risk_flags=tuple(flags),
        exact_sha256_match=exact,
        dhash_hamming_distance=visual.hamming,
        dhash_similarity_pct=visual.dhash_pct,
        scene_edge_similarity_pct=visual.scene_pct,
        visual_change_pct=visual.change_pct,
        gps_distance_meters=distance,
    )
