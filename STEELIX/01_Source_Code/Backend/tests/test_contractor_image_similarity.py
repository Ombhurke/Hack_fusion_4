"""Officer-only BEFORE / AFTER photo assessment: scoring, access, cache, and contractor privacy."""

from __future__ import annotations

import io
import json
import math
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageEnhance

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.features.contractor_automation import image_similarity as sim
from app.features.contractor_automation import service
from app.features.contractor_automation.safety_helpers import evaluate_before_after_proximity
from app.main import create_app

SITE = (19.15, 77.30)


def _north(metres: float, base: tuple[float, float] = SITE) -> tuple[float, float]:
    return base[0] + metres / 111_195.0, base[1]


def _scene(seed: int, *, centre: str = "hole", size: tuple[int, int] = (800, 600)) -> Image.Image:
    """A street-like picture: fixed landmarks around the border and a repairable centre."""
    rng = np.random.default_rng(seed)
    w, h = size
    img = Image.new("RGB", size, (150, 150, 145))
    d = ImageDraw.Draw(img)
    for _ in range(46):
        x, y = int(rng.integers(0, w)), int(rng.integers(0, h))
        if w * 0.27 < x < w * 0.73 and h * 0.27 < y < h * 0.73:
            continue
        bw, bh = int(rng.integers(30, 120)), int(rng.integers(30, 120))
        colour = tuple(int(c) for c in rng.integers(20, 235, 3))
        d.rectangle([x, y, x + bw, y + bh], fill=colour, outline=(10, 10, 10), width=3)
    box = [w * 0.3, h * 0.3, w * 0.7, h * 0.7]
    d.rectangle(box, fill=(150, 150, 145))
    if centre == "hole":
        d.ellipse(box, fill=(25, 22, 20), outline=(90, 80, 70), width=8)
    elif centre == "repaired":
        d.rectangle(box, fill=(225, 225, 220), outline=(180, 180, 175), width=6)
    return img


def _jpeg(img: Image.Image, quality: int = 92) -> bytes:
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=quality)
    return out.getvalue()


def _assess(
    before: bytes | None,
    after: bytes | None,
    *,
    apart: float | None = 20.0,
    **over: Any,
) -> sim.ProofAssessment:
    a = _north(apart) if apart is not None else (None, None)
    proximity = evaluate_before_after_proximity(
        before_lat=SITE[0], before_lon=SITE[1], after_lat=a[0], after_lon=a[1]
    )
    return sim.assess_before_after(
        before_bytes=before,
        after_bytes=after,
        before_sha256=over.pop("before_sha256", None),
        after_sha256=over.pop("after_sha256", None),
        proximity=proximity,
        **over,
    )


# --- Scoring ------------------------------------------------------------------------------------


def test_identical_bytes_are_a_likely_duplicate() -> None:
    raw = _jpeg(_scene(1))
    r = _assess(raw, raw)
    assert r.verdict == "LIKELY_DUPLICATE_IMAGE"
    assert r.exact_sha256_match and "EXACT_SHA256_MATCH" in r.risk_flags
    assert r.combined_score <= sim.DUPLICATE_SCORE_CAP
    assert r.one_line_summary.startswith("Likely duplicate image (SHA-256 match / dHash 100%")


def test_resaved_or_resized_copy_is_a_likely_duplicate() -> None:
    img = _scene(2)
    for copy in (_jpeg(img, 45), _jpeg(img.resize((620, 465)), 80)):
        r = _assess(_jpeg(img), copy)
        assert not r.exact_sha256_match
        assert r.verdict == "LIKELY_DUPLICATE_IMAGE", r
        assert "PERCEPTUAL_DUPLICATE" in r.risk_flags


def test_repaired_centre_with_the_same_landmarks_shows_visible_change() -> None:
    r = _assess(_jpeg(_scene(3)), _jpeg(_scene(3, centre="repaired")))
    assert r.verdict == "SAME_SPOT_WORK_VISIBLE", r
    assert r.combined_score >= 70
    assert r.risk_flags == ()
    assert r.one_line_summary.startswith("Same spot, visible change (GPS 20.0 m · Scene ")


def test_brightness_alone_is_not_work() -> None:
    img = _scene(4)
    for factor in (0.6, 1.35):
        r = _assess(_jpeg(img), _jpeg(ImageEnhance.Brightness(img).enhance(factor)), apart=10)
        assert r.verdict != "SAME_SPOT_WORK_VISIBLE", (factor, r)


def test_a_small_hand_movement_without_repair_is_not_work() -> None:
    wide = _scene(5, size=(900, 700))
    r = _assess(_jpeg(wide.crop((40, 40, 840, 640))), _jpeg(wide.crop((66, 58, 866, 658))))
    assert r.verdict != "SAME_SPOT_WORK_VISIBLE", r


def test_a_repair_is_still_seen_after_a_small_hand_movement() -> None:
    before = _scene(5, size=(900, 700)).crop((40, 40, 840, 640))
    after = _scene(5, centre="repaired", size=(900, 700)).crop((66, 58, 866, 658))
    r = _assess(_jpeg(before), _jpeg(after))
    assert r.verdict == "SAME_SPOT_WORK_VISIBLE", r


def test_a_small_genuine_repair_is_not_called_a_duplicate() -> None:
    before = _scene(6, centre="none")
    after = before.copy()
    ImageDraw.Draw(before).ellipse([340, 260, 440, 330], fill=(20, 20, 20))
    r = _assess(_jpeg(before), _jpeg(after))
    assert r.verdict in {"SAME_SPOT_LOW_CHANGE", "SAME_SPOT_WORK_VISIBLE"}, r


def test_different_scene_in_gps_range_needs_a_manual_check() -> None:
    for seed in range(10, 16):
        r = _assess(_jpeg(_scene(seed)), _jpeg(_scene(seed + 50, centre="repaired")))
        assert r.verdict == "SAME_GPS_DIFFERENT_SCENE", (seed, r)
        assert "DIFFERENT_SCENE_ANGLE" in r.risk_flags
        assert r.combined_score <= sim.DIFFERENT_SCENE_SCORE_CAP


def test_photos_taken_far_apart_are_a_location_mismatch() -> None:
    r = _assess(_jpeg(_scene(7)), _jpeg(_scene(7, centre="repaired")), apart=450)
    assert r.verdict == "LOCATION_MISMATCH"
    assert "GPS_OUTSIDE_RANGE" in r.risk_flags
    assert r.combined_score <= sim.LOCATION_MISMATCH_SCORE_CAP


def test_two_matching_photos_away_from_the_grievance_are_a_location_mismatch() -> None:
    r = _assess(_jpeg(_scene(7)), _jpeg(_scene(7, centre="repaired")), site_distance_metres=5200.0)
    assert r.verdict == "LOCATION_MISMATCH"
    assert "SITE_OUTSIDE_RANGE" in r.risk_flags
    assert "5.2 km from the reported place" in r.one_line_summary


def test_missing_gps_keeps_the_visual_scores() -> None:
    r = _assess(_jpeg(_scene(8)), _jpeg(_scene(8, centre="repaired")), apart=None)
    assert r.verdict == "GPS_MISSING_REVIEW"
    assert "GPS_MISSING" in r.risk_flags
    assert r.scene_edge_similarity_pct is not None and r.scene_edge_similarity_pct > 50
    assert r.visual_change_pct is not None and r.visual_change_pct > 0


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (Image.new("RGB", (400, 300), (90, 90, 90)), Image.new("RGB", (400, 300), (90, 90, 90))),
        (Image.new("RGB", (400, 300), (0, 0, 0)), _scene(9)),
        (Image.new("RGB", (1, 1), (255, 255, 255)), Image.new("L", (3, 2), 7)),
    ],
)
def test_plain_or_tiny_images_never_break_the_maths(before: Any, after: Any) -> None:
    r = _assess(
        _jpeg(before), _jpeg(after.convert("RGB").rotate(0)), before_sha256="a", after_sha256="b"
    )
    assert r.verdict == "INSUFFICIENT_DATA"
    for value in (r.scene_edge_similarity_pct, r.visual_change_pct, r.dhash_similarity_pct):
        assert value is None or math.isfinite(value)
    assert 0 <= r.combined_score <= 100


@pytest.mark.parametrize("bad", [None, b"", b"not an image", _jpeg(_scene(1))[:400]])
def test_missing_or_corrupt_photo_is_insufficient(bad: bytes | None) -> None:
    good = _jpeg(_scene(1))
    for pair in ((bad, good), (good, bad)):
        r = _assess(*pair)
        assert (r.verdict, r.combined_score) == ("INSUFFICIENT_DATA", 0)


def test_capture_times_only_add_flags() -> None:
    pair = (_jpeg(_scene(3)), _jpeg(_scene(3, centre="repaired")))
    early, late = "2026-12-30T09:00:00+00:00", "2026-12-30T12:00:00+00:00"

    def flags(b: str | None, a: str | None) -> tuple[str, ...]:
        r = _assess(*pair, before_captured_at=b, after_captured_at=a)
        assert r.verdict == "SAME_SPOT_WORK_VISIBLE"
        return r.risk_flags

    assert flags(early, late) == flags(None, late) == flags("nonsense", late) == ()
    assert flags(late, early) == ("TIMESTAMP_ORDER_INVALID",)
    assert flags(early, early) == ("TIMESTAMP_IDENTICAL",)


# --- Officer endpoint -----------------------------------------------------------------------------

ASSIGNMENT = uuid.UUID(int=77)
DEPARTMENT, OTHER_DEPARTMENT = uuid.UUID(int=2), uuid.UUID(int=3)
OFFICER = AuthenticatedCitizen(user_id=uuid.UUID(int=1), email="officer@example.invalid")
URL = f"/api/v1/officer/contractor-assignments/{ASSIGNMENT}/proof-assessment"
SIMILARITY_KEYS = {
    "verdict",
    "combined_score",
    "one_line_summary",
    "risk_flags",
    "dhash_similarity_pct",
    "dhash_hamming_distance",
    "scene_edge_similarity_pct",
    "visual_change_pct",
    "exact_sha256_match",
}


class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def fetchone(self) -> Any:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[Any]:
        return self._rows


class _World:
    """One assignment with its photos, a storage that counts downloads, and one officer."""

    def __init__(self) -> None:
        self.files = {"b": _jpeg(_scene(3)), "a": _jpeg(_scene(3, centre="repaired"))}
        self.evidence = [
            self.photo(21, "a", "[AFTER] done", *_north(20)),
            self.photo(20, "b", "[BEFORE] broken", *SITE),
        ]
        self.officer_department = DEPARTMENT
        self.downloads: list[str] = []
        self.storage_error: Exception | None = None

    @staticmethod
    def photo(
        n: int, key: str, notes: str, lat: float | None, lon: float | None
    ) -> tuple[Any, ...]:
        return (uuid.UUID(int=n), "bucket", key, f"sha-{key}-{n}", lat, lon, notes)

    def execute(self, sql: str, params: Any = None) -> _Rows:
        if "FROM app.contractor_completion_evidence" in sql:
            assert "<> 'REJECTED'" in sql
            return _Rows(self.evidence)
        if "FROM app.contractor_assignments" in sql:
            return _Rows([(uuid.UUID(int=9), DEPARTMENT, None)])
        raise AssertionError(sql)

    def download(self, *, object_key: str, **_: Any) -> bytes:
        self.downloads.append(object_key)
        if self.storage_error:
            raise self.storage_error
        return self.files[object_key]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> Iterator[_World]:
    w = _World()

    @contextmanager
    def transaction(*_: Any, **__: Any) -> Iterator[_World]:
        yield w

    monkeypatch.setattr(service, "open_rls_transaction", transaction)
    monkeypatch.setattr(service, "_lookup_grievance_coords", lambda *_: (*SITE, False))
    monkeypatch.setattr(service, "download_storage_object_server_side", w.download)
    monkeypatch.setattr(
        service,
        "resolve_staff_scopes",
        lambda *_: [
            SimpleNamespace(
                department_id=w.officer_department, jurisdiction_id=None, role="officer"
            )
        ],
    )
    service._PROOF_ASSESSMENTS.clear()
    yield w
    service._PROOF_ASSESSMENTS.clear()


def _client(signed_in: bool = True) -> TestClient:
    app = create_app(settings=Settings(_env_file=None, llm_provider="", supabase_url=None))
    if signed_in:
        app.dependency_overrides[get_current_citizen] = lambda: OFFICER
    return TestClient(app)


def test_officer_gets_the_score_and_repeats_do_not_download_again(world: _World) -> None:
    client = _client()
    first = client.get(URL)
    assert first.status_code == 200, first.text
    body = first.json()
    assert SIMILARITY_KEYS <= set(body)
    assert body["verdict"] == "SAME_SPOT_WORK_VISIBLE"
    assert body["gps_distance_meters"] == pytest.approx(20, abs=0.2)
    assert sorted(world.downloads) == ["a", "b"]
    assert client.get(URL).json() == body
    assert len(world.downloads) == 2
    world.evidence[0] = world.photo(30, "a", "[AFTER] new photo", *_north(20))
    client.get(URL)
    assert len(world.downloads) == 4


def test_only_signed_in_staff_of_the_department_may_read_it(world: _World) -> None:
    assert _client(signed_in=False).get(URL).status_code == 401
    world.officer_department = OTHER_DEPARTMENT
    assert _client().get(URL).status_code == 403
    assert world.downloads == []


@pytest.mark.parametrize("error", [HTTPException(503, "down"), RuntimeError("boom")])
def test_a_storage_failure_is_quiet_and_is_not_remembered(world: _World, error: Exception) -> None:
    client = _client()
    world.storage_error = error
    failed = client.get(URL)
    assert (failed.status_code, failed.json()["verdict"]) == (200, "INSUFFICIENT_DATA")
    world.storage_error = None
    assert client.get(URL).json()["verdict"] == "SAME_SPOT_WORK_VISIBLE"


def test_one_photo_alone_is_insufficient_without_a_download(world: _World) -> None:
    del world.evidence[1]
    body = _client().get(URL).json()
    assert (body["verdict"], body["before_evidence_id"]) == ("INSUFFICIENT_DATA", None)
    assert world.downloads == []


def test_the_memory_of_results_is_bounded(world: _World) -> None:
    client = _client()
    for n in range(service._PROOF_ASSESSMENT_LIMIT + 5):
        service._remember_proof_assessment((str(n),), None)  # type: ignore[arg-type]
    client.get(URL)
    assert len(service._PROOF_ASSESSMENTS) == service._PROOF_ASSESSMENT_LIMIT


# --- Contractors must never see it ----------------------------------------------------------------


def test_contractor_routes_carry_no_similarity_field(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 12, 31, tzinfo=UTC)
    aid, gid = uuid.UUID(int=5), uuid.UUID(int=6)
    assignment = (
        aid,
        "hash",
        "LS-1",
        "Pothole",
        "",
        "Nanded",
        "PWD",
        "Contractor",
        "IN_PROGRESS",
        "Fix it",
        date(2026, 12, 31),
        time(10),
        time(12),
        now,
        now,
        None,
        None,
        gid,
    )
    photo = (
        uuid.UUID(int=7),
        aid,
        gid,
        "a.jpg",
        "image/jpeg",
        10,
        "s",
        *SITE,
        "exif",
        "[AFTER] ok",
        "PENDING_REVIEW",
        None,
        None,
        now,
    )

    class Conn:
        def execute(self, sql: str, params: Any = None) -> _Rows:
            return _Rows([photo] if "contractor_completion_evidence" in sql else [assignment])

    @contextmanager
    def transaction(*_: Any, **__: Any) -> Iterator[Conn]:
        yield Conn()

    monkeypatch.setattr(service, "open_backend_service_transaction", transaction)
    monkeypatch.setattr(service, "_verify_contractor_assignment_token", lambda *_, **__: True)
    monkeypatch.setattr(service, "_lookup_grievance_coords", lambda *_: (*SITE, False))
    client = _client(signed_in=False)
    resp = client.get(f"/api/v1/contractor-portal/assignments/{aid}", params={"token": "x" * 12})
    assert resp.status_code == 200, resp.text
    assert not any(f'"{key}"' in json.dumps(resp.json()) for key in SIMILARITY_KEYS)

    # The published API description shows every field a contractor route could ever return.
    api = client.get("/openapi.json").json()
    schemas = api["components"]["schemas"]

    def fields(node: Any, seen: set[str]) -> set[str]:
        if isinstance(node, list):
            return set().union(*(fields(n, seen) for n in node)) if node else set()
        if not isinstance(node, dict):
            return set()
        ref = str(node.get("$ref", "")).rsplit("/", 1)[-1]
        found = set(node.get("properties", {}))
        if ref and ref not in seen:
            seen.add(ref)
            found |= fields(schemas[ref], seen)
        return found.union(*(fields(v, seen) for v in node.values()))

    portal = {p: v for p, v in api["paths"].items() if "/contractor-portal/" in p}
    assert portal
    assert not fields(list(portal.values()), set()) & SIMILARITY_KEYS
