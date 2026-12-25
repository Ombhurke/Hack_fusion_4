"""C3 Proof & Service Evidence Package Contract (B02-B03 -> A08 / B05)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from contracts.v4.common import V4_CONTRACT_VERSION, ForwardCompatibleV4Model, StrictV4Model

ProofVerdict = Literal[
    "sufficient",
    "insufficient",
    "contradictory",
    "unavailable",
    "human_inspection_required",
]


class C3EvidenceRef(StrictV4Model):
    """Scoped, opaque reference to private evidence or authorized redacted derivative."""

    evidence_id: str = Field(min_length=4, max_length=128)
    derivative_id: str | None = Field(default=None, max_length=128)
    role_scope: Literal["citizen_owner", "officer", "supervisor", "public_safe"]
    content_sha256: str = Field(min_length=16, max_length=128)
    captured_or_received_at: str = Field(min_length=10, max_length=64)
    flagged_reuse: bool = False


class C3ProofAssessmentPacket(StrictV4Model):
    """Canonical C3 packet produced by B02/B03; A08 holds unknowns and fails closed."""

    contract_version: str = Field(default=V4_CONTRACT_VERSION)
    package_id: str = Field(min_length=4, max_length=128)
    version: int = Field(ge=1)
    case_id: str = Field(min_length=4, max_length=128)
    task_id: str | None = Field(default=None, max_length=128)
    evidence_refs: list[C3EvidenceRef] = Field(default_factory=list)
    verdict: ProofVerdict
    limitations: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    rubric_version: str = Field(min_length=2, max_length=64)
    model_version: str | None = Field(default=None, max_length=64)
    prompt_version: str | None = Field(default=None, max_length=64)
    required_next_check: str | None = Field(default=None, max_length=240)
    authorized_for_consultation: bool = False


class C3ProofConsumerCompat(ForwardCompatibleV4Model):
    """Old consumer model accepting additive C3 fields without loosening required verdict checks."""

    package_id: str
    version: int = Field(ge=1)
    case_id: str
    verdict: ProofVerdict
    rubric_version: str
    authorized_for_consultation: bool = False
