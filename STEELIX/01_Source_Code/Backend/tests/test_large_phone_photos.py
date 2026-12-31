"""Photos straight from a phone camera: very large, rotated, multi-picture, and with GPS."""

from __future__ import annotations

import io
import tracemalloc
import uuid
from functools import cache

import pytest
from PIL import Image

from app.features.contractor_automation.transports import extract_exif_metadata_from_image_bytes
from app.services.evidence_validation import (
    EvidenceValidationError,
    ValidatedLifecycleMediaPayload,
    validate_evidence_payload,
    validate_lifecycle_media_payload,
)

LONG_SIDE = 4000
RED, BLUE = (220, 30, 30), (30, 30, 220)


@cache
def _photo(
    size: tuple[int, int], *, rotate: int = 1, kind: str = "JPEG", progressive: bool = False
) -> bytes:
    """Red in the stored top-left corner, blue elsewhere, taken in Nanded."""
    image = Image.new("RGB", size, BLUE)
    image.paste(RED, (0, 0, size[0] // 2, size[1] // 2))
    exif = Image.Exif()
    exif[0x0112] = rotate
    exif[0x0132] = "2026:12:31 17:01:00"
    exif.get_ifd(0x8825).update({1: "N", 2: (19.0, 9.0, 0.0), 3: "E", 4: (77.0, 18.0, 0.0)})
    out = io.BytesIO()
    options = (
        {"save_all": True, "append_images": [image.resize((320, 240))]} if kind == "MPO" else {}
    )
    if kind == "JPEG":
        options["progressive"] = progressive
    image.save(out, format=kind, exif=exif, **options)
    return out.getvalue()


def _check(raw: bytes, name: str = "IMG_1701.jpg", **over: int) -> ValidatedLifecycleMediaPayload:
    limits = {"max_image_size_mb": 10, "max_image_dimension_px": 8000} | over
    return validate_lifecycle_media_payload(
        raw_bytes=raw,
        raw_filename=name,
        declared_mime_type="image/png" if name.endswith("png") else "image/jpeg",
        purpose="RESOLUTION_EVIDENCE",
        grievance_id=uuid.UUID(int=1),
        scope_id=uuid.UUID(int=2),
        video_enabled=False,
        max_video_size_mb=1,
        **limits,
    )


def _open(result: ValidatedLifecycleMediaPayload) -> Image.Image:
    image = Image.open(io.BytesIO(result.sanitized_bytes))
    assert image.format == "JPEG" and len(image.getexif()) == 0
    return image.convert("RGB")


def _is_red(image: Image.Image, x: float, y: float) -> bool:
    red, _, blue = image.getpixel((int(image.width * x), int(image.height * y)))
    return red > blue


@pytest.mark.parametrize("size", [(9248, 6936), (8160, 6120), (12000, 9000)])
def test_a_large_camera_photo_is_made_smaller_not_refused(size: tuple[int, int]) -> None:
    raw = _photo(size)
    image = _open(_check(raw))
    assert max(image.size) == LONG_SIDE
    assert image.width / image.height == pytest.approx(size[0] / size[1], abs=0.002)
    assert _is_red(image, 0.25, 0.25) and not _is_red(image, 0.75, 0.75)
    # The server reads the place from the original, before it is cleaned.
    assert extract_exif_metadata_from_image_bytes(raw)[:3] == (19.15, 77.3, "exif")


def test_a_large_photo_held_upright_stays_upright() -> None:
    image = _open(_check(_photo((9248, 6936), rotate=6)))
    assert image.size == (3000, LONG_SIDE)
    assert _is_red(image, 0.75, 0.25) and not _is_red(image, 0.25, 0.75)


def test_an_ordinary_photo_keeps_its_size() -> None:
    assert _open(_check(_photo((4000, 3000)))).size == (4000, 3000)
    assert _open(_check(_photo((5000, 3000)))).size == (5000, 3000)


def test_a_multi_picture_phone_photo_is_accepted() -> None:
    raw = _photo((4000, 3000), kind="MPO")
    assert Image.open(io.BytesIO(raw)).format == "MPO"
    assert _open(_check(raw)).size == (4000, 3000)
    assert extract_exif_metadata_from_image_bytes(raw)[:3] == (19.15, 77.3, "exif")


def test_a_photo_does_not_become_millions_of_python_objects() -> None:
    raw = _photo((4000, 3000))
    tracemalloc.start()
    try:
        _check(raw)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 120_000_000, f"{peak / 1e6:.0f} MB for a 12 MP photo"


def test_a_heavy_file_is_accepted_only_where_the_upload_allows_it() -> None:
    noisy = Image.effect_noise((4000, 3000), 90).convert("RGB")
    out = io.BytesIO()
    noisy.save(out, format="JPEG", quality=98, subsampling=0)
    heavy = out.getvalue()
    assert 10 * 1024 * 1024 < len(heavy) < 25 * 1024 * 1024
    with pytest.raises(EvidenceValidationError, match="maximum allowed size of 10 MB"):
        _check(heavy)
    result = _check(heavy, max_upload_size_mb=25)
    assert result.file_size_bytes <= 10 * 1024 * 1024
    with pytest.raises(EvidenceValidationError, match="maximum allowed size of 1 MB"):
        _check(heavy, max_image_size_mb=1, max_upload_size_mb=1)


def _claiming(size: tuple[int, int], *, progressive: bool = False) -> bytes:
    """A small JPEG whose header claims another size, so the test needs no huge picture."""
    raw = bytearray(_photo((64, 48), progressive=progressive))
    at = raw.index(b"\xff\xc2" if progressive else b"\xff\xc0") + 5
    raw[at : at + 4] = size[1].to_bytes(2, "big") + size[0].to_bytes(2, "big")
    return bytes(raw)


def test_large_files_that_need_full_memory_are_still_refused() -> None:
    with pytest.raises(EvidenceValidationError, match="exceed 8000px limit"):
        _check(_photo((8200, 100), kind="PNG"), "shot.png")
    with pytest.raises(EvidenceValidationError, match="exceed 8000px limit"):
        _check(_claiming((9248, 6936), progressive=True))
    with pytest.raises(EvidenceValidationError, match="exceed 8000px limit"):
        _check(_claiming((12900, 9675)))
    with pytest.raises(EvidenceValidationError, match="safe pixel limit"):
        _check(_claiming((16320, 12240)))


def _check_citizen(raw: bytes) -> bytes:
    return validate_evidence_payload(
        raw_bytes=raw,
        raw_filename="IMG_1701.jpg",
        declared_mime_type="image/jpeg",
        user_id=uuid.UUID(int=1),
        grievance_id=uuid.UUID(int=2),
        allowed_mime_types=["image/jpeg"],
        max_file_size_mb=10,
    ).sanitized_bytes


def test_a_citizen_photo_from_the_same_phone_is_made_smaller_too() -> None:
    assert Image.open(io.BytesIO(_check_citizen(_photo((9248, 6936))))).size == (4000, 3000)
    with pytest.raises(EvidenceValidationError, match="safe pixel limit"):
        _check_citizen(_claiming((16320, 12240)))
