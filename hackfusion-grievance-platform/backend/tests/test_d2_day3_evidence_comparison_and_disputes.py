"""D2 Day 3: Image quality/vision gating, original-vs-completion comparison & B5 dispute guards."""

from __future__ import annotations

import contextlib
import io
import json
import uuid
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFilter

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.core.config import Settings
from app.features.ai_case.evidence_service import (
    assess_image_quality_from_bytes,
    inspect_stored_grievance_attachment,
)
from app.features.ai_case.provider import CaseProviderAdapter
from app.features.ai_case.runtime import (
    ActorScope,
    CaseExecutionContext,
    get_case_orchestrator,
    reset_case_orchestrator,
)
from app.main import create_app
from app.services.evidence_validation import EvidenceValidationError, validate_evidence_payload


class _VisionStubTransport:
    def complete(self, system_prompt: str, user_payload: str, timeout_seconds: float) -> str:
        payload = json.loads(user_payload)
        return json.dumps(
            {
                "evidence_id": payload["evidence_id"],
                "mime_type": payload["mime_type"],
                "visible_observations": [
                    {
                        "label": "Road damage visual",
                        "detail": "Visible damaged surface near curb.",
                        "confidence": 0.82,
                    }
                ],
                "issue_characteristics": ["road_surface_damage"],
                "relevance_hint": "Consistent with reported civic defect; pending review.",
                "quality_feedback": None,
                "confidence": 0.82,
                "uncertainty_notes": ["AI summary is advisory only."],
            }
        )


def _make_client(*, live_configured: bool = True) -> tuple[TestClient, uuid.UUID]:
    reset_case_orchestrator()
    settings = Settings(
        llm_provider="gemini" if live_configured else "",
        llm_api_key="test-key" if live_configured else None,
        _env_file=None,
    )
    app = create_app(settings)
    if live_configured:
        get_case_orchestrator(settings).provider = CaseProviderAdapter(
            settings, transport=_VisionStubTransport()
        )
    actor_id = uuid.uuid4()
    citizen = AuthenticatedCitizen(user_id=actor_id, email="d2day3@example.com")
    app.dependency_overrides[get_current_citizen] = lambda: citizen
    return TestClient(app), actor_id


def _make_sharp_png() -> bytes:
    img = Image.new("RGB", (640, 480), color=(210, 210, 210))
    draw = ImageDraw.Draw(img)
    for x in range(40, 600, 40):
        draw.rectangle([x, 60, x + 20, 420], fill=(30, 30, 30))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_blank_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), color=(240, 240, 240)).save(buf, format="PNG")
    return buf.getvalue()


def _make_low_res_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 90), color=(40, 90, 140)).save(buf, format="PNG")
    return buf.getvalue()


def test_d2_day3_clean_blurred_wrong_and_oversized_evidence_handling() -> None:
    uid = uuid.uuid4()
    gid = uuid.uuid4()
    sharp_bytes = _make_sharp_png()
    blank_bytes = _make_blank_png()
    low_res_bytes = _make_low_res_png()

    # 1. Clean sharp photo passes C1 EXIF validation and pixel sharpness diagnostics
    validated = validate_evidence_payload(
        raw_bytes=sharp_bytes,
        raw_filename="road_hole.png",
        declared_mime_type="image/png",
        user_id=uid,
        grievance_id=gid,
        allowed_mime_types=["image/jpeg", "image/png", "image/webp", "application/pdf"],
        max_file_size_mb=10,
    )
    assert validated.exif_stripped is True
    assert assess_image_quality_from_bytes(sharp_bytes).quality_hint is None

    # 2. Wrong file type disguised as .jpg -> rejected cleanly
    with pytest.raises(EvidenceValidationError, match="signature"):
        validate_evidence_payload(
            raw_bytes=b"MZ\x90\x00\x03\x00\x00\x00fake-exe-payload",
            raw_filename="wrong_photo.jpg",
            declared_mime_type="image/jpeg",
            user_id=uid,
            grievance_id=gid,
            allowed_mime_types=["image/jpeg", "image/png", "image/webp", "application/pdf"],
            max_file_size_mb=10,
        )

    # 3. Oversized (> 10 MB) -> rejected cleanly at both C1 validation & B02 analysis
    with pytest.raises(EvidenceValidationError, match="maximum allowed size"):
        validate_evidence_payload(
            raw_bytes=b"\xff\xd8\xff\xe0" + b"0" * (10 * 1024 * 1024 + 32),
            raw_filename="huge.jpg",
            declared_mime_type="image/jpeg",
            user_id=uid,
            grievance_id=gid,
            allowed_mime_types=["image/jpeg", "image/png", "image/webp", "application/pdf"],
            max_file_size_mb=10,
        )

    client, _ = _make_client(live_configured=True)
    oversized_api = client.post(
        "/api/v1/ai/case/evidence/analyse",
        json={
            "evidence_id": "ev-big",
            "mime_type": "image/jpeg",
            "file_size_bytes": 11 * 1024 * 1024,
            "citizen_description": "Large photo upload",
        },
    )
    assert oversized_api.status_code == 400

    # 4. Metadata-only check without pixels is labeled explicitly
    meta_only = client.post(
        "/api/v1/ai/case/evidence/analyse",
        json={
            "evidence_id": "ev-meta",
            "mime_type": "image/jpeg",
            "width_px": 1024,
            "height_px": 768,
            "citizen_description": "Road damage near bus stand",
        },
    )
    assert meta_only.status_code == 200
    assert any(
        "Metadata-only check" in note for note in meta_only.json()["uncertainty_notes"]
    )

    # 5. Blurred / blank & low-resolution stored images return clear quality hints
    settings = Settings(llm_provider="gemini", llm_api_key="test-key", _env_file=None)
    reset_case_orchestrator()
    orchestrator = get_case_orchestrator(settings)
    orchestrator.provider = CaseProviderAdapter(settings, transport=_VisionStubTransport())
    ctx = CaseExecutionContext(actor_user_id=str(uuid.uuid4()), actor_scope=ActorScope.OFFICER)

    blank_res = inspect_stored_grievance_attachment(
        orchestrator=orchestrator,
        context=ctx,
        attachment_id="ev-blank",
        mime_type="image/png",
        filename="blank.png",
        file_size_bytes=len(blank_bytes),
        citizen_description="Nighttime photo",
        raw_bytes=blank_bytes,
    )
    assert blank_res.quality_feedback is not None
    assert "blank" in blank_res.quality_feedback.lower()
    assert blank_res.confidence < 0.70

    lowres_res = inspect_stored_grievance_attachment(
        orchestrator=orchestrator,
        context=ctx,
        attachment_id="ev-small",
        mime_type="image/png",
        filename="tiny.png",
        file_size_bytes=len(low_res_bytes),
        citizen_description="Street pothole",
        raw_bytes=low_res_bytes,
    )
    assert lowres_res.quality_feedback is not None
    assert "resolution" in lowres_res.quality_feedback.lower()
    assert lowres_res.confidence < 0.70

    # 6. No live vision provider -> fails cleanly (503) rather than faking F04/F31/F32
    no_llm_client, _ = _make_client(live_configured=False)
    unavail = no_llm_client.post(
        "/api/v1/ai/case/evidence/analyse",
        json={
            "evidence_id": "ev-no-vision",
            "mime_type": "image/jpeg",
            "citizen_description": "Road damage",
        },
    )
    assert unavail.status_code == 503


def test_d2_day3_original_vs_completion_missing_irrelevant_and_inconclusive_evidence() -> None:
    from unittest.mock import MagicMock

    from app.features.ai_case.resolution_service import (
        ResolutionVerifyRequest,
        _handle_verify_resolution,
    )

    # 1. Missing completion evidence
    m_data = _handle_verify_resolution(
        ResolutionVerifyRequest(
            grievance_id="grv-miss",
            original_title="Drinking water pipeline leakage on Main Road",
            original_description="Pipeline leaking continuously near Main Road chowk.",
            officer_resolution_notes="Pipeline inspected on Main Road.",
            resolution_evidence_attached=False,
        ),
        MagicMock(),
        MagicMock(),
    ).model_dump()
    assert m_data["evidence_comparison_status"] == "missing"
    assert m_data["official_status_changed"] is False
    assert m_data["check_mode"] == "metadata_and_text_only"

    # 2. Irrelevant completion evidence
    i_data = _handle_verify_resolution(
        ResolutionVerifyRequest(
            grievance_id="grv-irr",
            original_title="Water pipeline leakage on Main Road",
            original_description="Heavy water leak flooding lane.",
            officer_resolution_notes="Repaired water pipeline on Main Road.",
            resolution_evidence_attached=True,
            original_evidence_ids=["ev-orig-1"],
            completion_evidence_ids=["ev-comp-1"],
            original_evidence_tags=["pipeline_leak", "water_supply"],
            completion_evidence_tags=["selfie", "wrong_photo"],
        ),
        MagicMock(),
        MagicMock(),
    ).model_dump()
    assert i_data["evidence_comparison_status"] == "irrelevant"
    assert i_data["recommends_reopen_or_dispute"] is True
    assert i_data["official_status_changed"] is False
    assert i_data["confidence"] <= 0.35

    # 3. Inconclusive completion evidence (blurred/partial) + Marathi support
    inc_data = _handle_verify_resolution(
        ResolutionVerifyRequest(
            grievance_id="grv-inc",
            original_title="पाणी पाइपलाइन गळती शिवाजी नगर",
            original_description="शिवाजी नगर येथे पाणी गळती होत आहे.",
            officer_resolution_notes="शिवाजी नगर पाइपलाइन तपासणी केली.",
            resolution_evidence_attached=True,
            original_evidence_ids=["ev-orig-2"],
            completion_evidence_ids=["ev-comp-2"],
            original_evidence_tags=["water_leak"],
            completion_evidence_tags=["water_leak", "blurry"],
            completion_evidence_notes="After-repair photo is blurry and partial.",
        ),
        MagicMock(),
        MagicMock(),
    ).model_dump()
    assert inc_data["evidence_comparison_status"] == "inconclusive"
    assert inc_data["recommends_reopen_or_dispute"] is True
    assert inc_data["official_status_changed"] is False

    # 4. Matched Marathi evidence + citizen feedback review request never mutates status
    cr_data = _handle_verify_resolution(
        ResolutionVerifyRequest(
            grievance_id="grv-dispute-check",
            original_title="पाणी पाइपलाइन गळती",
            original_description="रस्त्यावर पाणी गळती होत आहे.",
            officer_resolution_notes="पाणी गळती दुरुस्त केली.",
            resolution_evidence_attached=True,
            original_evidence_ids=["ev-o3"],
            completion_evidence_ids=["ev-c3"],
            original_evidence_tags=["pipeline_leak"],
            completion_evidence_tags=["pipeline_leak", "repaired_pipe"],
            citizen_feedback_note="Pipe is still leaking, please reopen for review.",
        ),
        MagicMock(),
        MagicMock(),
    ).model_dump()
    assert cr_data["evidence_comparison_status"] == "matched"
    assert cr_data["recommends_reopen_or_dispute"] is True
    assert cr_data["official_status_changed"] is False


def test_d2_day3_b5_allowed_and_denied_sensitive_evidence_access_checks() -> None:
    client, actor_id = _make_client()
    dept_id = uuid.uuid4()
    jur_id = uuid.uuid4()
    other_officer = uuid.uuid4()

    class _FakeCursor:
        def __init__(
            self, staff_rows: list[tuple[Any, ...]], g_rows: list[tuple[Any, ...]]
        ) -> None:
            self._batches = iter([staff_rows, g_rows])
            self._current: list[tuple[Any, ...]] = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def execute(self, _sql: str, _params: object = None):
            self._current = next(self._batches, [])

        def fetchall(self):
            return self._current

    class _Conn:
        def __init__(
            self, staff_rows: list[tuple[Any, ...]], g_rows: list[tuple[Any, ...]]
        ) -> None:
            self._s = staff_rows
            self._g = g_rows

        def cursor(self):
            return _FakeCursor(self._s, self._g)

    # Allowed: citizen checks their own grievances via B5
    own_rows = [
        ("grv-c1", "LS-7001", actor_id, dept_id, jur_id, False, None),
        ("grv-c2", "LS-7002", actor_id, dept_id, jur_id, False, None),
    ]
    with patch(
        "app.features.ai_case.related_incidents_service.open_rls_transaction",
        lambda _u, settings=None: contextlib.nullcontext(_Conn([], own_rows)),
    ):
        allowed = client.post(
            "/api/v1/ai/case/related-incidents/detect",
            json={
                "source_grievance_id": "grv-c1",
                "source_citizen_user_id": str(actor_id),
                "category_id": "C003",
                "title": "Water leak outside Ward 5 school",
                "description": "Water pipeline leaking outside school gate.",
                "candidates": [
                    {
                        "grievance_id": "grv-c2",
                        "grievance_reference": "LS-7002",
                        "citizen_user_id": str(actor_id),
                        "category_id": "C003",
                        "title": "Water leak near Ward 5 school gate",
                        "description": "Pipeline still leaking near school gate.",
                    }
                ],
            },
        )
        assert allowed.status_code == 200

    # Denied: unassigned officer / supervisor accessing sensitive case candidate via B5 -> 403
    unassigned_officer_staff = [
        (uuid.uuid4(), "officer", dept_id, "D026", "Safety", jur_id, "Nanded", True)
    ]
    sensitive_rows = [
        ("grv-pub", "LS-7010", "cit-a", dept_id, jur_id, False, actor_id),
        ("grv-sens", "LS-7011", "cit-b", dept_id, jur_id, True, other_officer),
    ]
    with patch(
        "app.features.ai_case.related_incidents_service.open_rls_transaction",
        lambda _u, settings=None: contextlib.nullcontext(
            _Conn(unassigned_officer_staff, sensitive_rows)
        ),
    ):
        denied = client.post(
            "/api/v1/ai/case/related-incidents/detect",
            json={
                "source_grievance_id": "grv-pub",
                "source_citizen_user_id": "cit-a",
                "category_id": "C026",
                "title": "Sensitive safety complaint",
                "description": "Harassment complaint near market chowk.",
                "candidates": [
                    {
                        "grievance_id": "grv-sens",
                        "grievance_reference": "LS-7011",
                        "citizen_user_id": "cit-b",
                        "category_id": "C026",
                        "title": "Protected harassment case",
                        "description": "Restricted sensitive complaint record.",
                    }
                ],
            },
        )
        assert denied.status_code == 403


def test_d2_day3_gaussian_blur_dark_photo_pdf_metadata_and_reused_id_guards() -> None:
    # 1. Gaussian blurred non-blank photo triggers blurry quality hint cleanly
    base_img = Image.new("RGB", (640, 480), color=(90, 120, 150))
    draw = ImageDraw.Draw(base_img)
    draw.rectangle([100, 100, 540, 380], fill=(160, 180, 200))
    blurred_buf = io.BytesIO()
    base_img.filter(ImageFilter.GaussianBlur(radius=18)).save(blurred_buf, format="PNG")
    blur_diag = assess_image_quality_from_bytes(blurred_buf.getvalue())
    assert blur_diag.is_blurry is True
    assert blur_diag.quality_hint is not None
    assert "blurry" in blur_diag.quality_hint.lower()

    # 2. Too-dark nighttime photo flagged honestly
    dark_img = Image.new("RGB", (640, 480), color=(10, 10, 12))
    ImageDraw.Draw(dark_img).rectangle([0, 0, 320, 480], fill=(28, 28, 30))
    dark_buf = io.BytesIO()
    dark_img.save(dark_buf, format="PNG")
    dark_diag = assess_image_quality_from_bytes(dark_buf.getvalue())
    assert dark_diag.quality_hint is not None

    # 3. Scanned PDF without extracted text gets honest metadata-only uncertainty note
    client, _ = _make_client(live_configured=True)
    pdf_meta = client.post(
        "/api/v1/ai/case/evidence/analyse",
        json={
            "evidence_id": "ev-pdf-empty",
            "mime_type": "application/pdf",
            "citizen_description": "Scanned notice",
        },
    )
    assert pdf_meta.status_code == 200
    assert any(
        "Metadata-only check (no extractable PDF text" in n
        for n in pdf_meta.json()["uncertainty_notes"]
    )

    # 4. Officer reusing original complaint photo ID as completion proof -> flagged inconclusive
    from unittest.mock import MagicMock

    from app.features.ai_case.resolution_service import (
        ResolutionVerifyRequest,
        _handle_verify_resolution,
    )

    reused_data = _handle_verify_resolution(
        ResolutionVerifyRequest(
            grievance_id="grv-reused-ev",
            original_title="Water pipeline leakage on Main Road",
            original_description="Pipeline leaking near Ward 4 junction.",
            officer_resolution_notes="Pipeline leakage repaired on Main Road.",
            resolution_evidence_attached=True,
            original_evidence_ids=["ev-orig-99"],
            completion_evidence_ids=["ev-orig-99"],
        ),
        MagicMock(),
        MagicMock(),
    ).model_dump()
    assert reused_data["evidence_comparison_status"] == "inconclusive"
    assert reused_data["recommends_reopen_or_dispute"] is True
    assert reused_data["official_status_changed"] is False

    # 5. Marathi citizen dispute note triggers reopen recommendation without changing status
    mr_data = _handle_verify_resolution(
        ResolutionVerifyRequest(
            grievance_id="grv-mr-dispute",
            original_title="पाणी पाइपलाइन गळती",
            original_description="रस्त्यावर पाणी गळती होत आहे.",
            officer_resolution_notes="पाणी गळती तपासली.",
            resolution_evidence_attached=True,
            original_evidence_ids=["ev-o1"],
            completion_evidence_ids=["ev-c1"],
            citizen_feedback_note="काम दुरुस्त झाले नाही, अजूनही पाणी वाहत आहे.",
        ),
        MagicMock(),
        MagicMock(),
    ).model_dump()
    assert mr_data["recommends_reopen_or_dispute"] is True
    assert mr_data["official_status_changed"] is False
