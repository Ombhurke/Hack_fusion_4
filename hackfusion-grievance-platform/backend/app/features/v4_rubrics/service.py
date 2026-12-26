"""B03 Versioned Four-Department Evidence Rubrics & Safe Multimodal Assessment Adapter."""

from __future__ import annotations

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from contracts.v4 import C3EvidenceRef, C3ProofAssessmentPacket, ProofVerdict

DepartmentCode = Literal["D001", "D002", "D003", "D005"]

RUBRIC_VERSIONS: dict[DepartmentCode, str] = {
    "D001": "roads-rubric-v1.0.0",
    "D002": "water-rubric-v1.0.0",
    "D003": "sanitation-rubric-v1.0.0",
    "D005": "electricity-rubric-v1.0.0",
}

ASSESSMENT_PROMPT_VERSION = "proof-compare-prompt-v1.0.0"


class VisionComparisonFinding(BaseModel):
    """Structured output returned by a supported multimodal before/after vision provider."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["completed", "abstained", "unavailable"]
    same_scene_and_landmarks: bool | None = None
    lighting_usable: bool | None = None
    cropped_or_old_photo_suspected: bool = False
    observed_defects: list[str] = Field(default_factory=list)
    visible_repair: list[str] = Field(default_factory=list)
    remaining_damage: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    cited_evidence_ids: list[str] = Field(default_factory=list)
    model_version: str | None = None
    is_operational_provider: bool = False


class VisionComparisonPort(Protocol):
    """Pluggable multimodal comparison port (test doubles ONLY in automated tests)."""

    def compare_before_after(
        self,
        *,
        case_id: str,
        department_code: DepartmentCode,
        before_evidence_ids: list[str],
        after_evidence_ids: list[str],
        prompt_version: str,
    ) -> VisionComparisonFinding: ...


class UnavailableVisionProvider:
    """Honest production default until a real multimodal vision backend is explicitly enabled."""

    def compare_before_after(
        self,
        *,
        case_id: str,
        department_code: DepartmentCode,
        before_evidence_ids: list[str],
        after_evidence_ids: list[str],
        prompt_version: str,
    ) -> VisionComparisonFinding:
        return VisionComparisonFinding(
            status="unavailable",
            limitations=["Multimodal vision comparison provider is not enabled in this runtime."],
            model_version=None,
            is_operational_provider=False,
        )


def resolve_configured_vision_provider(
    *,
    enabled: bool = False,
    adapter: VisionComparisonPort | None = None,
) -> VisionComparisonPort:
    """Return a real configured adapter only when explicitly enabled; else fail-closed."""
    if not enabled or adapter is None:
        return UnavailableVisionProvider()
    return adapter


class ServiceEvidenceInput(BaseModel):
    """Non-photo operational evidence (logs, inspections, utility outage separation)."""

    model_config = ConfigDict(extra="forbid")

    supply_interval_logged: bool = False
    operational_continuity_verified: bool = False
    reported_branch_failure: bool = False
    collection_site_verified: bool = False
    recent_recurrence_flagged: bool = False
    pole_operation_verified: bool = False
    wider_utility_outage_active: bool = False
    human_site_inspection_completed: bool = False
    location_uncertainty_m: float | None = Field(default=None, ge=0.0)


class ProofAssessmentRequest(BaseModel):
    """Input to B03 rubric assessment producing a canonical C3ProofAssessmentPacket."""

    model_config = ConfigDict(extra="forbid")

    package_id: str = Field(min_length=4, max_length=128)
    version: int = Field(ge=1)
    case_id: str = Field(min_length=4, max_length=128)
    task_id: str | None = None
    department_code: DepartmentCode
    before_evidence_refs: list[C3EvidenceRef] = Field(default_factory=list)
    after_evidence_refs: list[C3EvidenceRef] = Field(default_factory=list)
    service_evidence: ServiceEvidenceInput = Field(default_factory=ServiceEvidenceInput)
    photo_required: bool = True
    is_metadata_only_check: bool = False


class ProofChecklistResult(BaseModel):
    """Explicit supported/missing/disputed facts alongside C3 packet for UI rendering."""

    model_config = ConfigDict(extra="forbid")

    packet: C3ProofAssessmentPacket
    supported_facts: list[str] = Field(default_factory=list)
    missing_facts: list[str] = Field(default_factory=list)
    disputed_facts: list[str] = Field(default_factory=list)
    citizen_satisfaction_inferred: Literal[False] = False
    metadata_only_check: bool = False
    operational_continuity_verified: bool = False
    operational_vision_verified: bool = False


def assess_service_and_visual_evidence(
    req: ProofAssessmentRequest,
    *,
    vision_provider: VisionComparisonPort | None = None,
) -> ProofChecklistResult:
    """Evaluate proof strictly under versioned four-department rubrics (fail-closed)."""
    provider = vision_provider or UnavailableVisionProvider()
    rubric_version = RUBRIC_VERSIONS[req.department_code]
    supported: list[str] = []
    missing: list[str] = []
    disputed: list[str] = []
    limitations: list[str] = []
    contradictions: list[str] = []
    verdict: ProofVerdict = "insufficient"
    model_version: str | None = None
    required_next_check: str | None = None
    op_continuity = False
    op_vision_verified = False

    all_refs = [*req.before_evidence_refs, *req.after_evidence_refs]
    reused_refs = [r for r in req.after_evidence_refs if r.flagged_reuse]
    if reused_refs:
        contradictions.append("After-repair evidence is flagged for unexplained cross-case reuse.")
        disputed.append("Reused image fingerprint requires human inspection.")

    if req.is_metadata_only_check:
        limitations.append(
            "Metadata-only check cannot establish physical repair or operational continuity."
        )

    svc = req.service_evidence
    if svc.location_uncertainty_m is not None and svc.location_uncertainty_m > 100.0:
        limitations.append(
            f"Location uncertainty ({svc.location_uncertainty_m:.0f}m) exceeds 100m threshold."
        )

    if req.department_code == "D002":
        if svc.reported_branch_failure:
            contradictions.append("Operational/branch report indicates remaining supply failure.")
            disputed.append("Localized branch failure persists.")
            verdict = "contradictory"
            required_next_check = "Inspect affected water branch and restore supply interval."
        elif svc.supply_interval_logged and svc.operational_continuity_verified:
            supported.append("Authorized water supply interval and continuity log verified.")
            op_continuity = True
            verdict = "contradictory" if reused_refs else "sufficient"
        elif svc.human_site_inspection_completed:
            supported.append("Authorized field inspection recorded for water supply.")
            op_continuity = svc.operational_continuity_verified
            verdict = "sufficient" if op_continuity else "human_inspection_required"
            if not op_continuity:
                missing.append("Actual supply interval continuity not yet confirmed.")
                required_next_check = "Verify actual supply interval via log or follow-up check."
        else:
            missing.append(
                "Authorized supply interval log or inspection required (photo optional)."
            )
            verdict = "insufficient"
            required_next_check = "Attach operational water supply log or conduct site inspection."

    elif req.department_code == "D003":
        if svc.recent_recurrence_flagged:
            disputed.append("Recent waste recurrence recorded at collection site.")
            contradictions.append("Collection site shows recurring waste buildup.")
            verdict = "contradictory"
            required_next_check = "Verify collection schedule adherence and site clearing."
        elif svc.collection_site_verified and (not req.photo_required or req.after_evidence_refs):
            supported.append("Collection site clearing verified without active recurrence.")
            verdict = "contradictory" if reused_refs else "sufficient"
        else:
            if not svc.collection_site_verified:
                missing.append("Collection site verification missing.")
            if req.photo_required and not req.after_evidence_refs:
                missing.append("Post-clearing site evidence missing.")
            verdict = "insufficient"
            required_next_check = "Verify collection site clearing and check recurrence history."

    elif req.department_code == "D005":
        if svc.wider_utility_outage_active:
            contradictions.append(
                "Wider utility outage active; pole repair alone cannot confirm service restoration."
            )
            disputed.append("Wider utility outage remains unresolved.")
            verdict = "contradictory"
            required_next_check = "Track wider utility feeder restoration separately."
        elif svc.pole_operation_verified:
            supported.append("Pole operation verified and no wider utility outage active.")
            op_continuity = True
            verdict = "contradictory" if reused_refs else "sufficient"
        else:
            missing.append("Pole operational test or feeder status verification missing.")
            verdict = "insufficient"
            required_next_check = "Verify pole operation and confirm no wider outage."

    else:
        if not req.after_evidence_refs:
            missing.append("After-repair road photograph missing.")
            verdict = "insufficient"
            required_next_check = "Upload after-repair photograph matching reported road segment."
        elif req.is_metadata_only_check:
            missing.append("Visual before/after verification not performed (metadata only).")
            verdict = "human_inspection_required"
            required_next_check = "Perform grounded visual comparison or field inspection."
        else:
            vis = provider.compare_before_after(
                case_id=req.case_id,
                department_code=req.department_code,
                before_evidence_ids=[r.evidence_id for r in req.before_evidence_refs],
                after_evidence_ids=[r.evidence_id for r in req.after_evidence_refs],
                prompt_version=ASSESSMENT_PROMPT_VERSION,
            )
            model_version = vis.model_version
            limitations.extend(vis.limitations)
            if vis.status == "unavailable":
                missing.append("Multimodal visual verification provider unavailable.")
                verdict = "unavailable"
                required_next_check = "Retry when provider recovers or perform human inspection."
            elif vis.status == "abstained":
                missing.append("Visual assessor abstained due to uncertainty.")
                verdict = "human_inspection_required"
                required_next_check = "Conduct human visual review or site inspection."
            elif vis.same_scene_and_landmarks is False:
                contradictions.append("After photo does not match reported road scene/landmarks.")
                disputed.append("Different road / mismatched landmarks detected.")
                verdict = "contradictory"
                required_next_check = "Reject photo and request proof from the reported segment."
            elif vis.cropped_or_old_photo_suspected:
                contradictions.append("After photo appears cropped or reused from prior imagery.")
                disputed.append("Suspected cropped or old photo.")
                verdict = "contradictory"
                required_next_check = "Capture fresh uncropped photo showing street landmarks."
            elif vis.lighting_usable is False:
                limitations.append("Poor illumination prevents reliable defect verification.")
                missing.append("Clear daylight or illuminated after-repair view needed.")
                verdict = "human_inspection_required"
                required_next_check = "Re-capture under adequate lighting or inspect on site."
            elif vis.remaining_damage:
                disputed.append(
                    f"Partial repair — remaining damage: {', '.join(vis.remaining_damage[:3])}."
                )
                contradictions.append("Visible remaining road damage prevents full verification.")
                verdict = "insufficient"
                required_next_check = "Complete remaining repair work and resubmit proof."
            elif reused_refs:
                verdict = "contradictory"
                required_next_check = "Human review required for flagged image reuse."
            elif vis.visible_repair:
                if not vis.is_operational_provider:
                    limitations.append(
                        "Non-operational test double used; do not treat as live vision."
                    )
                else:
                    op_vision_verified = True
                supported.append(f"Visible repair observed: {', '.join(vis.visible_repair[:3])}.")
                verdict = "sufficient"
            else:
                missing.append("No clear visible repair confirmed in comparison output.")
                verdict = "human_inspection_required"
                required_next_check = "Perform officer visual confirmation."

    if req.is_metadata_only_check and verdict == "sufficient":
        verdict = "human_inspection_required"
        required_next_check = "Metadata-only check cannot finalize proof; review visually."

    packet = C3ProofAssessmentPacket(
        package_id=req.package_id,
        version=req.version,
        case_id=req.case_id,
        task_id=req.task_id,
        evidence_refs=all_refs,
        verdict=verdict,
        limitations=limitations,
        contradictions=contradictions,
        rubric_version=rubric_version,
        model_version=model_version,
        prompt_version=ASSESSMENT_PROMPT_VERSION,
        required_next_check=required_next_check,
        authorized_for_consultation=(verdict == "sufficient"),
    )
    return ProofChecklistResult(
        packet=packet,
        supported_facts=supported,
        missing_facts=missing,
        disputed_facts=disputed,
        citizen_satisfaction_inferred=False,
        metadata_only_check=req.is_metadata_only_check,
        operational_continuity_verified=op_continuity,
        operational_vision_verified=op_vision_verified,
    )
