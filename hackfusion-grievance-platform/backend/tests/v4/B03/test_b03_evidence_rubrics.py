"""B03 tests covering G05, G06, and X27 across Roads, Water, Sanitation, and Electricity."""

from __future__ import annotations

from app.features.v4_rubrics import (
    ProofAssessmentRequest,
    ServiceEvidenceInput,
    VisionComparisonFinding,
    assess_service_and_visual_evidence,
)
from contracts.v4 import C3EvidenceRef


class _FakeVisionProvider:
    def __init__(self, finding: VisionComparisonFinding) -> None:
        self._finding = finding

    def compare_before_after(
        self,
        *,
        case_id: str,
        department_code: str,
        before_evidence_ids: list[str],
        after_evidence_ids: list[str],
        prompt_version: str,
    ) -> VisionComparisonFinding:
        return self._finding


def _ref(eid: str, *, reused: bool = False) -> C3EvidenceRef:
    return C3EvidenceRef(
        evidence_id=eid,
        role_scope="officer",
        content_sha256="a" * 32,
        captured_or_received_at="2026-12-25T10:00:00+05:30",
        flagged_reuse=reused,
    )


def test_x27_different_road_cropped_old_photo_poor_lighting_and_partial_repair() -> None:
    base_req = ProofAssessmentRequest(
        package_id="pkg-road-1",
        version=1,
        case_id="case-road-1",
        department_code="D001",
        before_evidence_refs=[_ref("ev-before-1")],
        after_evidence_refs=[_ref("ev-after-1")],
    )

    diff_road = assess_service_and_visual_evidence(
        base_req,
        vision_provider=_FakeVisionProvider(
            VisionComparisonFinding(
                status="completed",
                same_scene_and_landmarks=False,
                lighting_usable=True,
                visible_repair=["asphalt patch"],
                model_version="fake-vision-v1",
            )
        ),
    )
    assert diff_road.packet.verdict == "contradictory"
    assert diff_road.packet.authorized_for_consultation is False
    assert diff_road.citizen_satisfaction_inferred is False

    cropped = assess_service_and_visual_evidence(
        base_req,
        vision_provider=_FakeVisionProvider(
            VisionComparisonFinding(
                status="completed",
                same_scene_and_landmarks=True,
                lighting_usable=True,
                cropped_or_old_photo_suspected=True,
                model_version="fake-vision-v1",
            )
        ),
    )
    assert cropped.packet.verdict == "contradictory"

    dark = assess_service_and_visual_evidence(
        base_req,
        vision_provider=_FakeVisionProvider(
            VisionComparisonFinding(
                status="completed",
                same_scene_and_landmarks=True,
                lighting_usable=False,
                model_version="fake-vision-v1",
            )
        ),
    )
    assert dark.packet.verdict == "human_inspection_required"

    partial = assess_service_and_visual_evidence(
        base_req,
        vision_provider=_FakeVisionProvider(
            VisionComparisonFinding(
                status="completed",
                same_scene_and_landmarks=True,
                lighting_usable=True,
                visible_repair=["edge patched"],
                remaining_damage=["center depression 8cm"],
                model_version="fake-vision-v1",
            )
        ),
    )
    assert partial.packet.verdict == "insufficient"
    assert partial.packet.authorized_for_consultation is False


def test_correct_road_repair_never_infers_satisfaction_and_unavailable_fails_closed() -> None:
    req = ProofAssessmentRequest(
        package_id="pkg-road-ok",
        version=2,
        case_id="case-road-ok",
        department_code="D001",
        before_evidence_refs=[_ref("ev-before-ok")],
        after_evidence_refs=[_ref("ev-after-ok")],
    )
    ok = assess_service_and_visual_evidence(
        req,
        vision_provider=_FakeVisionProvider(
            VisionComparisonFinding(
                status="completed",
                same_scene_and_landmarks=True,
                lighting_usable=True,
                visible_repair=["full pothole cold-mix seal flush with curb"],
                model_version="fake-vision-v1",
            )
        ),
    )
    assert ok.packet.verdict == "sufficient"
    assert ok.packet.authorized_for_consultation is True
    assert ok.citizen_satisfaction_inferred is False
    # Fake test double must NEVER report operational vision verification!
    assert ok.operational_vision_verified is False
    assert ok.packet.rubric_version == "roads-rubric-v1.0.0"

    from app.features.v4_rubrics import resolve_configured_vision_provider

    unavail_provider = resolve_configured_vision_provider(enabled=False, adapter=None)
    unavail = assess_service_and_visual_evidence(req, vision_provider=unavail_provider)
    assert unavail.packet.verdict == "unavailable"
    assert unavail.packet.authorized_for_consultation is False
    assert unavail.operational_vision_verified is False


def test_no_photo_water_continuity_sanitation_and_electricity_outage_separation() -> None:
    water_ok = assess_service_and_visual_evidence(
        ProofAssessmentRequest(
            package_id="pkg-w-ok",
            version=1,
            case_id="case-w-ok",
            department_code="D002",
            photo_required=False,
            service_evidence=ServiceEvidenceInput(
                supply_interval_logged=True,
                operational_continuity_verified=True,
            ),
        )
    )
    assert water_ok.packet.verdict == "sufficient"
    assert water_ok.operational_continuity_verified is True

    water_branch_fail = assess_service_and_visual_evidence(
        ProofAssessmentRequest(
            package_id="pkg-w-fail",
            version=1,
            case_id="case-w-fail",
            department_code="D002",
            photo_required=False,
            service_evidence=ServiceEvidenceInput(
                supply_interval_logged=True,
                reported_branch_failure=True,
            ),
        )
    )
    assert water_branch_fail.packet.verdict == "contradictory"

    san_rec = assess_service_and_visual_evidence(
        ProofAssessmentRequest(
            package_id="pkg-s-rec",
            version=1,
            case_id="case-s-rec",
            department_code="D003",
            service_evidence=ServiceEvidenceInput(recent_recurrence_flagged=True),
        )
    )
    assert san_rec.packet.verdict == "contradictory"

    elec_outage = assess_service_and_visual_evidence(
        ProofAssessmentRequest(
            package_id="pkg-e-out",
            version=1,
            case_id="case-e-out",
            department_code="D005",
            service_evidence=ServiceEvidenceInput(
                pole_operation_verified=True,
                wider_utility_outage_active=True,
            ),
        )
    )
    assert elec_outage.packet.verdict == "contradictory"
