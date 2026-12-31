"""G1 contract v1 compatibility tests & D1 independent AI/RAG/policy verification."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.features.ai_case.contracts import (
    HUMAN_REVIEW_CONFIDENCE_THRESHOLD,
    RelatedIncidentMatchType,
    requires_human_review,
)
from app.features.department_ai.action_policy_and_execution import (
    PHASE4_OPERATIONAL_TOOLS,
    compute_action_digest,
)
from app.features.department_ai.classification_schemas import (
    DispatchStatus,
    GrievanceClassificationInput,
    ValidationOutcome,
)
from app.features.department_ai.classification_service import (
    CONFIDENCE_REVIEW_THRESHOLD,
    POLICY_VERSION,
    sanitize_safe_summary,
)
from app.features.department_ai.embedding_client import EmbeddingVector
from app.features.department_ai.knowledge_and_incident_schemas import (
    DepartmentKnowledgeSourceRecord,
    KnowledgeChunkRecord,
)
from app.features.department_ai.knowledge_service import (
    DepartmentKnowledgeService,
    clear_knowledge_query_cache_for_tests,
)
from app.features.department_ai.model_client import ModelRuntimeError
from app.features.department_ai.phase4_schemas import ApprovalActionType, ApprovalStatus

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_JSON_PATH = REPO_ROOT / "contracts" / "schemas" / "g1_boundaries_v1.json"


def _load_contract() -> dict[str, Any]:
    return json.loads(CONTRACT_JSON_PATH.read_text(encoding="utf-8"))


def test_g1_contract_v1_metadata_and_single_publisher_status() -> None:
    contract = _load_contract()
    assert contract["contract_version"] == "1.0.0"
    assert contract["publication_status"] == "PUBLISHED_SINGLE_SOURCE"
    assert contract["team_approval_claimed"] is False
    assert contract["owner"] == "D1"
    ids = [b["id"] for b in contract["boundaries"]]
    assert ids == ["B1", "B2", "B3", "B4", "B5", "B6"]


def test_b1_confirmed_intake_matches_grievance_classification_input() -> None:
    contract = _load_contract()
    b1 = next(b for b in contract["boundaries"] if b["id"] == "B1")
    sample = {
        "grievance_id": "00000000-0000-4000-8000-000000000101",
        "tracking_ref": "LS-2026-DEMO0001",
        "grievance_version": 1,
        "title": "No water supply in Ward 4",
        "description": "Piped water supply stopped near the main tank since morning.",
        "broad_taluka": "Nanded",
        "broad_locality": "Ward 4",
        "submitted_category_id": "water-supply",
        "submitted_department_id": None,
        "submitted_jurisdiction_id": None,
        "is_sensitive": False,
        "identity_hiding": False,
        "preferred_language": "mr",
    }
    parsed = GrievanceClassificationInput.model_validate(sample)
    assert parsed.grievance_version == 1
    assert parsed.preferred_language == "mr"
    for field_name in b1["required_fields"]:
        assert field_name in GrievanceClassificationInput.model_fields


def test_b2_incident_match_types_match_canonical_enum() -> None:
    contract = _load_contract()
    b2 = next(b for b in contract["boundaries"] if b["id"] == "B2")
    assert b2["auto_merge_permitted"] is False
    expected = {m.value for m in RelatedIncidentMatchType}
    assert set(b2["match_type_enum"]) == expected


def test_b3_b4_b6_enums_and_thresholds_match_live_backend() -> None:
    contract = _load_contract()
    b3 = next(b for b in contract["boundaries"] if b["id"] == "B3")
    assert b3["policy_version"] == POLICY_VERSION
    assert b3["confidence_review_threshold"] == CONFIDENCE_REVIEW_THRESHOLD
    assert CONFIDENCE_REVIEW_THRESHOLD == HUMAN_REVIEW_CONFIDENCE_THRESHOLD
    assert set(b3["validation_outcomes"]) == set(ValidationOutcome.__args__)
    assert set(b3["dispatch_statuses"]) == set(DispatchStatus.__args__)

    b4 = next(b for b in contract["boundaries"] if b["id"] == "B4")
    assert set(b4["tools"]) == set(PHASE4_OPERATIONAL_TOOLS)
    assert set(b4["action_types"]) == set(ApprovalActionType.__args__)
    assert set(b4["approval_statuses"]) == set(ApprovalStatus.__args__)

    # Policy invariants: sensitive or low-confidence cases always require human review
    assert requires_human_review(0.99, is_sensitive=True) is True
    assert requires_human_review(0.65, is_sensitive=False) is True
    assert requires_human_review(None, is_sensitive=False) is True
    assert requires_human_review(0.85, is_sensitive=False) is False

    # Action digest determinism for replay protection
    dept_id = uuid.uuid4()
    payload_a = {"ref_or_id": "LS-1", "to_status": "IN_PROGRESS", "rationale": "ok"}
    payload_b = {"rationale": "ok", "to_status": "IN_PROGRESS", "ref_or_id": "LS-1"}
    d1 = compute_action_digest(
        action_type="PROPOSE_STATUS_TRANSITION",
        target_id="LS-1",
        action_payload=payload_a,
        department_id=dept_id,
    )
    d2 = compute_action_digest(
        action_type="PROPOSE_STATUS_TRANSITION",
        target_id="LS-1",
        action_payload=payload_b,
        department_id=dept_id,
    )
    assert d1 == d2

    # B6 redaction excludes PII/secrets from safe_summary
    redacted = sanitize_safe_summary("Call 9876543210 or mail user@example.com about LS-1.")
    assert "9876543210" not in redacted
    assert "user@example.com" not in redacted
    assert "[REDACTED_PHONE]" in redacted
    assert "[REDACTED_EMAIL]" in redacted


class _InMemoryKnowledgeRepo:
    def __init__(
        self,
        sources: list[DepartmentKnowledgeSourceRecord],
        chunks: list[KnowledgeChunkRecord],
    ) -> None:
        self._sources = sources
        self._chunks = chunks

    def list_permitted_indexed_sources_for_staff(self, *_args: Any, **_kwargs: Any):
        return list(self._sources)

    def list_permitted_indexed_chunks_for_staff(self, *_args: Any, **_kwargs: Any):
        return list(self._sources), list(self._chunks)


class _FakeEmbedder:
    provider_name = "google_gemini"
    model_name = "gemini-embedding-001"
    model_version = "v1beta"
    dimensions = 4

    def __init__(self, *, fail: bool = False) -> None:
        self._fail = fail

    def is_configured(self) -> bool:
        return True

    def embed_texts(self, texts: list[str], *, task_type: str = "RETRIEVAL_QUERY"):
        if self._fail:
            raise ModelRuntimeError(
                "PROVIDER_UNAVAILABLE",
                "Embedding provider rate limited (HTTP 429).",
                retryable=True,
            )
        return [
            EmbeddingVector(
                values=[1.0, 0.0, 0.0, 0.0],
                provider=self.provider_name,
                model_name=self.model_name,
                model_version=self.model_version,
                dimensions=4,
            )
            for _ in texts
        ]


def test_d1_knowledge_rag_retrieval_and_honest_unavailable_state() -> None:
    clear_knowledge_query_cache_for_tests()
    dept_id = uuid.uuid4()
    actor_id = uuid.uuid4()
    now = datetime.now(UTC)
    src = DepartmentKnowledgeSourceRecord(
        id=uuid.uuid4(),
        department_id=dept_id,
        department_code="WATER",
        department_name="Water Supply",
        source_key="water-sla",
        title="Water Supply SLA Policy",
        source_type="sla_rule",
        content_body="Mainline water outages must be inspected within 24 hours.",
        content_sha256="a" * 64,
        version=1,
        access_classification="public_policy",
        ingestion_status="indexed",
        embedding_model="gemini-embedding-001",
        embedding_version="v1beta",
        embedding_dimensions=4,
        chunk_count=1,
        created_at=now,
        updated_at=now,
    )
    chunk = KnowledgeChunkRecord(
        id=uuid.uuid4(),
        source_id=src.id,
        department_id=dept_id,
        chunk_index=0,
        chunk_text=src.content_body,
        content_sha256=src.content_sha256,
        embedding_values=[1.0, 0.0, 0.0, 0.0],
        embedding_model="gemini-embedding-001",
        embedding_version="v1beta",
        embedding_dimensions=4,
    )
    repo = _InMemoryKnowledgeRepo([src], [chunk])

    # 1. Honest unavailable state when embedding provider is rate-limited
    svc_unavailable = DepartmentKnowledgeService(repo, _FakeEmbedder(fail=True))  # type: ignore[arg-type]
    unavail = svc_unavailable.retrieve_for_department(
        actor_id,
        department_id=dept_id,
        query="water outage SLA",
    )
    assert unavail.citations == []
    assert unavail.reliable is False
    assert unavail.retrieval_mode != "semantic_vector"

    # 2. Successful semantic retrieval with citation provenance
    clear_knowledge_query_cache_for_tests()
    svc_ok = DepartmentKnowledgeService(repo, _FakeEmbedder(fail=False))  # type: ignore[arg-type]
    ok_res = svc_ok.retrieve_for_department(
        actor_id,
        department_id=dept_id,
        query="water outage SLA",
    )
    assert ok_res.reliable is True
    assert len(ok_res.citations) == 1
    assert ok_res.citations[0].source_key == "water-sla"
    assert ok_res.citations[0].similarity_score == 1.0
