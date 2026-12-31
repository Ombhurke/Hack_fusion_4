"""D1 Batch B regression & integration tests (memory, continuation, hybrid RAG, feedback,
predictive intelligence, safe playground, proactive worker config)."""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.features.department_ai.agent_memory import (
    MemoryQueryScope,
    MemoryRecord,
    ScopedDepartmentMemoryStore,
    evaluate_investigation_continuation,
)
from app.features.department_ai.batch_b_services import (
    AgentFeedbackStore,
    compute_predictive_district_intelligence,
    run_safe_playground_preview,
)
from app.features.department_ai.embedding_client import EmbeddingVector
from app.features.department_ai.historical_case_retrieval import (
    build_historical_embedding_index,
    search_historical_grievances_hybrid,
)
from app.features.department_ai.proactive_monitoring import assess_sla_risk
from app.jobs.workflow_worker import PostgresWorkflowWorker


class _StubEmbedder:
    provider_name = "stub"
    model_name = "stub-embed"
    model_version = "v1"
    dimensions = 4

    def is_configured(self) -> bool:
        return True

    def embed_texts(self, texts: list[str], *, task_type: str = "RETRIEVAL_DOCUMENT"):
        _ = task_type
        out: list[EmbeddingVector] = []
        for t in texts:
            low = t.lower()
            vec = [
                1.0 if "water" in low or "pipeline" in low else 0.1,
                1.0 if "road" in low or "pothole" in low else 0.1,
                1.0 if "school" in low else 0.0,
                0.2,
            ]
            out.append(
                EmbeddingVector(
                    values=vec,
                    provider=self.provider_name,
                    model_name=self.model_name,
                    model_version=self.model_version,
                    dimensions=self.dimensions,
                )
            )
        return out


def test_proactive_worker_config_disabled_by_default_and_explicit_opt_in() -> None:
    default_worker = PostgresWorkflowWorker(settings=Settings())
    assert default_worker._proactive_interval_seconds is None

    disabled_with_interval = PostgresWorkflowWorker(
        settings=Settings(proactive_monitoring_enabled=False, proactive_interval_seconds=60.0)
    )
    assert disabled_with_interval._proactive_interval_seconds is None

    enabled_worker = PostgresWorkflowWorker(
        settings=Settings(proactive_monitoring_enabled=True, proactive_interval_seconds=120.0)
    )
    assert enabled_worker._proactive_interval_seconds == 120.0


def test_assess_sla_risk_uses_case_age_and_never_fabricates_low_for_missing() -> None:
    unknown = assess_sla_risk(
        department_id="D002",
        category_id="CAT_WATER_SUPPLY",
        remaining_hours=None,
        sla_total_hours=None,
        case_age_hours=12.0,
    )
    assert unknown.risk_level == "UNKNOWN"


def test_scoped_memory_isolation_sensitivity_and_promotion_gate() -> None:
    store = ScopedDepartmentMemoryStore()
    store.add(
        MemoryRecord(
            memory_id="m1",
            category="department_knowledge",
            trust_tier="authoritative_policy",
            department_id="D002",
            case_id=None,
            case_version=None,
            content="Check main valve pressure before excavation.",
            source_ref="sop:water-01",
        )
    )
    store.add(
        MemoryRecord(
            memory_id="m2",
            category="working_memory",
            trust_tier="unverified_feedback",
            department_id="D002",
            case_id=None,
            case_version=None,
            content="Unreviewed officer note",
            source_ref="feedback:m2",
        )
    )
    store.add(
        MemoryRecord(
            memory_id="m3",
            category="department_knowledge",
            trust_tier="authoritative_policy",
            department_id="D001",
            case_id=None,
            case_version=None,
            content="Public works only policy",
            source_ref="sop:pwd-01",
        )
    )
    d2_trusted = store.retrieve(
        MemoryQueryScope(department_id="D002", actor_role="officer"),
        trusted_only=True,
    )
    assert [r.memory_id for r in d2_trusted] == ["m1"]

    with pytest.raises(PermissionError):
        store.promote_approved_feedback(
            memory_id="m2",
            department_id="D002",
            approver_role="officer",
            source_ref="approved:m2",
        )
    with pytest.raises(PermissionError):
        store.promote_approved_feedback(
            memory_id="m2",
            department_id="D002",
            approver_role="supervisor",
            source_ref="approved:m2",
        )
    promoted = store.promote_approved_feedback(
        memory_id="m2",
        department_id="D002",
        approver_role="admin",
        source_ref="approved:m2",
    )
    assert promoted is not None
    assert promoted.is_trusted_knowledge is True


def test_investigation_continuation_preserves_consequential_writes() -> None:
    decision = evaluate_investigation_continuation(
        grievance_id="g-1",
        previous_version=1,
        current_version=2,
        previous_revision=1,
        trigger="new_evidence",
        completed_tool_ids=("read:case", "write:propose_status"),
        consequential_tool_ids=("write:propose_status",),
    )
    assert decision.should_continue is True
    assert decision.next_revision == 2
    assert "write:propose_status" in decision.reuse_completed_tools
    assert "read:case" in decision.invalidate_completed_tools


def test_historical_embedding_dry_run_dedup_and_hybrid_search() -> None:
    dry = build_historical_embedding_index(
        department_id="D002",
        max_records=5,
        dry_run=True,
    )
    assert dry.dry_run is True
    assert dry.embedded_count == 0
    assert dry.total_scanned > 0

    built = build_historical_embedding_index(
        department_id="D002",
        transport=_StubEmbedder(),
        max_records=5,
        dry_run=False,
    )
    assert built.embedded_count > 0
    seen = {e.grievance_id: e.content_sha256 for e in built.entries}
    dedup = build_historical_embedding_index(
        department_id="D002",
        existing_fingerprints=seen,
        transport=_StubEmbedder(),
        max_records=5,
        dry_run=True,
    )
    assert dedup.deduplicated_unchanged >= len(seen)

    hits, mode = search_historical_grievances_hybrid(
        department_id="D002",
        query="water pipeline leak near school",
        index_entries=list(built.entries),
        transport=_StubEmbedder(),
        top_k=3,
    )
    assert hits
    assert mode in {"hybrid_semantic_lexical", "semantic_vector"}
    assert all(h.is_authoritative_policy is False for h in hits)


def test_feedback_store_intelligence_and_safe_playground() -> None:
    fb = AgentFeedbackStore()
    rec = fb.submit(
        department_id="D002",
        recommendation_id="rec-1",
        kind="incorrect_recommendation",
        comment="Wrong valve sector",
        submitted_by_user_id="u-1",
        suggested_correction="Inspect Sector 4 distribution valve.",
    )
    analytics = fb.analytics(department_id="D002")
    assert analytics["total_feedback"] == 1
    assert analytics["auto_training_enabled"] is False
    assert analytics["pending_review_count"] == 1

    with pytest.raises(PermissionError):
        fb.promote(feedback_id=rec.feedback_id, approver_role="officer", department_id="D002")
    with pytest.raises(PermissionError):
        fb.promote(feedback_id=rec.feedback_id, approver_role="supervisor", department_id="D002")
    with pytest.raises(PermissionError):
        fb.promote(feedback_id=rec.feedback_id, approver_role="admin", department_id="D001")
    promoted = fb.promote(
        feedback_id=rec.feedback_id, approver_role="admin", department_id="D002"
    )
    assert promoted.promoted_to_memory_id is not None

    intel = compute_predictive_district_intelligence(department_id="D002", min_cell_threshold=3)
    assert intel["data_available"] is True
    assert intel["sample_size"] > 0
    assert "Correlations do not establish causation" in intel["limitations"]

    preview = run_safe_playground_preview(
        department_code="D002",
        employee_name="Water Bot",
        synthetic_complaint="Low water pressure reported near school",
        language="en",
    )
    assert preview["sandbox_mode"] is True
    assert "grievance_mutation" in preview["side_effects_blocked"]
    assert "production_approval_creation" in preview["side_effects_blocked"]
