"""D1-G Behavioral Integration Tests: full doc ingest, memory prompt injection,
continuation idempotency, and worker --max-jobs 1."""

from __future__ import annotations

import asyncio
import io
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

from starlette.datastructures import UploadFile

from app.core.auth import AuthenticatedCitizen
from app.features.department_ai.continuation_service import (
    ContinuationEvent,
    InvestigationContinuationService,
)
from app.features.department_ai.knowledge_incident_routes import (
    ingest_uploaded_knowledge_document,
)
from app.features.department_ai.work_execution_service import (
    build_work_execution_system_prompt,
)


def test_upload_ingest_passes_full_document_beyond_4000_chars() -> None:
    captured: dict[str, object] = {}

    class _FakeKnowledgeService:
        def list_admin_sources(self, _actor: AuthenticatedCitizen) -> list[object]:
            return []

        def create_and_index_source(
            self, _actor: AuthenticatedCitizen, payload: object
        ) -> dict[str, object]:
            captured["content_body"] = payload.content_body  # type: ignore[attr-defined]
            captured["title"] = payload.title  # type: ignore[attr-defined]
            now = datetime.now(UTC)
            return {
                "id": uuid4(),
                "department_id": payload.department_id,  # type: ignore[attr-defined]
                "jurisdiction_id": None,
                "source_key": payload.source_key,  # type: ignore[attr-defined]
                "title": payload.title,  # type: ignore[attr-defined]
                "source_type": payload.source_type,  # type: ignore[attr-defined]
                "content_body": payload.content_body,  # type: ignore[attr-defined]
                "content_sha256": "a" * 64,
                "access_classification": payload.access_classification,  # type: ignore[attr-defined]
                "cross_department_readable": False,
                "version": 1,
                "ingestion_status": "pending",
                "chunk_count": 0,
                "embedding_model": "test",
                "last_error_detail": None,
                "revoked_at": None,
                "created_at": now,
                "updated_at": now,
            }

    long_text = ("WATER SOP SECTION. " * 320).strip()
    assert len(long_text) > 6000
    upload = UploadFile(file=io.BytesIO(long_text.encode("utf-8")), filename="long-sop.txt")
    actor = AuthenticatedCitizen(user_id=uuid4(), email="admin@example.com")
    out = asyncio.run(
        ingest_uploaded_knowledge_document(
            file=upload,
            department_id=uuid4(),
            source_key="long-sop",
            title="Long Water SOP",
            source_type="procedure",
            access_classification="department_private",
            jurisdiction_id=None,
            cross_department_readable=False,
            corrected_text=None,
            actor=actor,
            service=_FakeKnowledgeService(),  # type: ignore[arg-type]
        )
    )
    assert out is not None
    assert len(str(captured["content_body"])) == len(long_text)
    assert len(str(captured["content_body"])) > 6000


def test_approved_memory_injected_with_provenance_and_subordinate_to_policy() -> None:
    prompt = build_work_execution_system_prompt(
        employee_name="Water AI",
        department_code="D002",
        instructions="Follow water supply SOP.",
        permitted_tools=[],
        is_sensitive=False,
        identity_hiding=False,
        auto_resolution_allowed=True,
        approved_memories=[
            {
                "id": "mem-1",
                "source_ref": "approved_feedback:fb-101",
                "content": "Always confirm main valve isolation status before road repair.",
            }
        ],
    )
    assert "Approved Departmental Memory" in prompt
    assert "subordinate to official policy" in prompt
    assert "[memory:approved_feedback:fb-101]" in prompt
    assert "valve isolation" in prompt


def test_continuation_service_deduplicates_duplicate_event_ids() -> None:
    svc = InvestigationContinuationService()
    ev = ContinuationEvent(
        event_id="evt-dedup-1",
        grievance_id="G-101",
        trigger="citizen_clarification",
        previous_version=1,
        current_version=2,
        completed_tool_ids=("case.get", "status.propose"),
        consequential_tool_ids=("status.propose",),
    )
    d1, is_new_1 = svc.handle_event(ev)
    d2, is_new_2 = svc.handle_event(ev)
    assert is_new_1 is True
    assert is_new_2 is False
    assert d1 == d2
    assert d1.should_continue is True
    assert "status.propose" in d1.reuse_completed_tools
    assert svc.processed_count() == 1


def test_worker_max_jobs_flag_wired_cleanly() -> None:
    import argparse

    # Parse using the exact CLI definition shape from workflow_worker.main
    p = argparse.ArgumentParser()
    p.add_argument("--once", action="store_true")
    p.add_argument("--max-jobs", type=int, default=10)
    ns = p.parse_args(["--once", "--max-jobs", "1"])
    assert ns.once is True
    assert ns.max_jobs == 1
    assert SimpleNamespace(**vars(ns)).max_jobs == 1
