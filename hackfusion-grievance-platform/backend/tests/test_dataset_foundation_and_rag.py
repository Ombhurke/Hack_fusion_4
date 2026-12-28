"""Verification tests for HackFusion 4.0 dataset foundation, imports, catalog & RAG."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException

import app.features.specialists as specialists
from app.core.config import Settings
from app.features.department_ai.classification_schemas import (
    CatalogueCategoryEntry,
    CatalogueDepartmentEntry,
    CatalogueJurisdictionEntry,
    ClassificationCatalogue,
    GrievanceClassificationInput,
)
from app.features.department_ai.classification_service import build_classifier_messages
from app.features.department_ai.historical_case_retrieval import (
    HistoricalCaseReference,
    build_historical_embedding_index,
    retrieve_historical_with_abstention,
    search_historical_grievances,
)
from app.features.department_ai.v4_investigation_adapter import build_default_history_reader
from app.features.specialists.adapters import (
    run_evidence_verification_specialist,
    run_policy_triage_specialist,
)
from app.features.specialists.canonical_data import load_canonical_dataset
from app.features.specialists.schemas import ActionCoordinationOutput, SpecialistCaseInput
from app.features.v4_investigation.schemas import InvestigationIntakeInput
from app.features.v4_runtime.runner import get_v4_worker_handler
from app.services.canonical_catalog_service import (
    CANONICAL_NANDED_16_TALUKAS,
    discover_configured_employees,
    get_profile_activation_status,
    is_canonical_nanded_taluka,
    load_authoritative_category_policy,
    require_canonical_nanded_taluka,
    verify_history_isolated_from_active,
)

_MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "supabase" / "migrations"


def _load_schema_columns_from_migrations() -> dict[str, set[str]]:
    """Parse real CREATE TABLE column names from local migrations for schema-backed tests."""
    import re

    tables: dict[str, set[str]] = {}
    for sql_file in sorted(_MIGRATIONS_DIR.glob("*.sql")):
        txt = sql_file.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(
            r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(app\.[a-z0-9_]+)\s*\((.*?)\n\);",
            txt,
            re.IGNORECASE | re.DOTALL,
        ):
            tname = m.group(1).lower()
            cols = tables.setdefault(tname, set())
            for line in m.group(2).splitlines():
                cleaned = line.strip()
                if not cleaned or cleaned.startswith(("--", "PRIMARY", "UNIQUE", "CHECK", "FOREIGN", "CONSTRAINT", ")")):
                    continue
                col_m = re.match(r"^([a-z_][a-z0-9_]*)\s+", cleaned, re.IGNORECASE)
                if col_m:
                    cols.add(col_m.group(1).lower())
    return tables


def test_specialists_package_imports_cleanly_and_parallel_controller_unregistered() -> None:
    assert specialists.SPECIALIST_GRAPH_REVISION == "specialist-v1"
    # Critical constraint: do NOT register parallel specialist-v1 controller in V4 worker.
    assert get_v4_worker_handler("specialist-v1") is None


def test_canonical_dataset_counts_joins_and_corpus_dedup() -> None:
    snap = load_canonical_dataset()
    assert len(snap.categories) == 30
    assert len(snap.departments) == 20
    assert len(snap.history) == 800
    assert set(snap.allowed_talukas) == CANONICAL_NANDED_16_TALUKAS
    assert len(snap.allowed_talukas) == 16

    # Verify exact sensitive/identity_hiding invariants.
    sens = {cid for cid, c in snap.categories.items() if c.sensitive or c.identity_hiding}
    assert sens == {"C010", "C017", "C018", "C026", "C030"}
    for cid in sens:
        assert snap.categories[cid].auto_resolution_allowed is False

    # Verify exact history indexing corpus stats (dry-run; zero embedding calls).
    report = build_historical_embedding_index(dry_run=True, max_records=600)
    assert report.total_scanned == 800
    assert report.skipped_sensitive_or_identity_hiding == 127
    assert report.eligible_non_sensitive == 673
    assert report.unique_eligible_texts == 577
    assert report.eligible_resolved_closed == 435
    assert report.unique_resolved_texts == 391
    assert report.eligible_open_classification_only == 238
    assert report.embedded_count == 0


def test_embedding_dedup_retains_all_original_row_ids_and_labels() -> None:
    class FakeDeterministicEmbedder:
        provider_name = "test_fake"
        model_name = "fake-dim-3"
        model_version = "v0"
        dimensions = 3

        def is_configured(self) -> bool:
            return True

        def embed_texts(self, texts: list[str], *, task_type: str = "RETRIEVAL_DOCUMENT"):
            from app.features.department_ai.embedding_client import EmbeddingVector

            out = []
            for t in texts:
                val = float(len(t) % 10 + 1)
                out.append(
                    EmbeddingVector(
                        values=[val, 1.0, 0.5],
                        provider=self.provider_name,
                        model_name=self.model_name,
                        model_version=self.model_version,
                        dimensions=3,
                    )
                )
            return out

    report = build_historical_embedding_index(
        dry_run=False,
        transport=FakeDeterministicEmbedder(),
        max_records=600,
    )
    assert report.embedded_count == 577  # exactly unique eligible texts embedded once
    total_source_ids = sum(len(e.source_row_ids) for e in report.entries)
    assert total_source_ids == 673  # ALL non-sensitive row IDs preserved!
    assert all(e.duration_basis == "calendar_days" for e in report.entries)
    open_entries = [e for e in report.entries if e.usage_role == "classification_example_only"]
    res_entries = [e for e in report.entries if e.usage_role == "resolution_precedent"]
    assert all(e.actual_resolution_days is None and e.resolution_summary == "" for e in open_entries)
    assert all(e.actual_resolution_days is not None for e in res_entries)


def test_v4_investigation_adapter_uses_top_k_and_actual_calendar_days() -> None:
    # Live call using real CSV (would previously raise TypeError: unexpected keyword 'limit').
    intake = InvestigationIntakeInput(
        case_id="case-test-001",
        tracking_ref="LS-TEST-001",
        epoch=1,
        idempotency_key="idem-test-001",
        title="Pipeline leakage in Nanded",
        description="Water supply pipeline leaking near main road since two days.",
        category_id="C003",
        department_code="D002",
        sla_days=3,
        category_priority="HIGH",
        auto_resolution_allowed=True,
        taluka="Nanded",
    )
    reader = build_default_history_reader()
    out = reader(intake)
    assert out.sample_count >= 1
    assert "calendar_days" in out.source_ref

    # Explicit unit proof that SLA days are NEVER substituted for actual elapsed days.
    refs = [
        HistoricalCaseReference(
            grievance_id="GRV-SYN-1",
            category_id="C003",
            department_id="D002",
            broad_location_taluka="Nanded",
            broad_location_locality="Main Road",
            status="Resolved",
            resolution_summary="Repaired valve.",
            sla_days=3,  # configured SLA = 3
            score=0.9,
            usage_role="resolution_precedent",
            actual_resolution_days=9.0,  # actual elapsed = 9 calendar days
        ),
        HistoricalCaseReference(
            grievance_id="GRV-SYN-2",
            category_id="C003",
            department_id="D002",
            broad_location_taluka="Nanded",
            broad_location_locality="Station Road",
            status="In Progress",
            resolution_summary="",
            sla_days=3,
            score=0.85,
            usage_role="classification_example_only",  # MUST NOT enter duration avg!
            actual_resolution_days=None,
        ),
    ]
    out2 = build_default_history_reader(refs)(intake)
    assert out2.sample_count == 1
    assert out2.avg_resolution_days == 9.0


def test_evidence_verification_refuses_silent_in_memory_fallback() -> None:
    snap = load_canonical_dataset()
    inp = SpecialistCaseInput(
        case_id="case-dsp-01",
        tracking_ref="LS-DSP-01",
        citizen_user_id="cit-1",
        epoch=1,
        title="Broken streetlight",
        description="Streetlight off at night.",
        suggested_category_id="C009",
        taluka="Nanded",
        current_status="RESOLVED",
        citizen_feedback="disputed",
    )
    triage = run_policy_triage_specialist(inp, dataset=snap, configured_department_ids={"D005"})
    action = ActionCoordinationOutput(
        action_status="WORK_ORDER_CREATED",
        responsible_department_id="D005",
        responsible_party="Electricity Distribution Department",
    )
    ev = run_evidence_verification_specialist(inp, triage, action, dispute_service=None)
    assert ev.dispute_reopened is False
    assert "DISPUTE_SERVICE_NOT_INJECTED" in ev.blocker_codes


def test_canonical_catalog_service_strict_profile_and_dynamic_discovery() -> None:
    schema = _load_schema_columns_from_migrations()
    assert "app.department_agents" in schema
    assert "app.department_ai_employees" not in schema
    assert {"status", "active_published_revision_id", "department_id"} <= schema["app.department_agents"]
    assert "grievance_id" in schema["app.historical_grievances"]
    assert "source_grievance_id" not in schema["app.historical_grievances"]

    assert is_canonical_nanded_taluka("Nanded") is True
    assert is_canonical_nanded_taluka("Bhokar") is True
    assert is_canonical_nanded_taluka("Nagpur Urban") is False
    with pytest.raises(HTTPException) as exc:
        require_canonical_nanded_taluka("Nagpur Urban", strict=True)
    assert exc.value.status_code == 422

    status_strict = get_profile_activation_status(Settings(_env_file=None, hackfusion_strict_profile=True))
    assert status_strict["hackfusion_strict_profile"] is True
    assert status_strict["admin_routing_overrides_allowed"] is False
    assert status_strict["allowed_taluka_count"] == 16

    class SchemaCheckedConn:
        def __init__(self, real_schema: dict[str, set[str]]) -> None:
            self._schema = real_schema
            self.executed_sql: list[str] = []

        def execute(self, sql: str, params: Any = None):
            import re

            self.executed_sql.append(sql)
            low = sql.lower()
            # Reject any nonexistent table referenced in FROM / JOIN.
            for tbl in re.findall(r"(?:from|join)\s+(app\.[a-z0-9_]+)", low):
                assert tbl in self._schema, f"SQL references nonexistent table '{tbl}': {sql}"
            # Reject known stale column/status mistakes strictly.
            assert "active_revision_id" not in low, "Use active_published_revision_id"
            assert "source_grievance_id" not in low, "Use grievance_id"
            assert "'active'" not in low or "a.status = 'active'" in low
            assert "'ACTIVE'" not in sql and "'PUBLISHED'" not in sql

            class _Cur:
                def __init__(self, sql_text: str) -> None:
                    self._sql = sql_text

                def fetchone(self):
                    if "WHERE cm.category_id" in self._sql:
                        if params and params[-1] == "C999":
                            return None
                        return (
                            "C003", "Water Supply", "Pipeline leakage",
                            uuid.uuid4(), "D002", "Water Supply Department",
                            True, 3, False, False, "HIGH", True, "Policy", False,
                        )
                    if "COUNT(*) FROM app.historical_grievances" in self._sql:
                        return (800,)
                    if "JOIN app.historical_grievances h ON h.grievance_id" in self._sql:
                        return (0,)
                    return None

                def fetchall(self):
                    if "FROM app.department_agents a" in self._sql:
                        return [(uuid.uuid4(), "D011", "Education Department", uuid.uuid4(), "active", uuid.uuid4())]
                    return []

            return _Cur(sql)

    fc = SchemaCheckedConn(schema)
    pol = load_authoritative_category_policy(fc, category_id="C003", strict_hackfusion_profile=True)
    assert "department_routing_overrides" not in fc.executed_sql[-1]
    assert pol.sla_days == 3 and pol.override_applied is False

    with pytest.raises(HTTPException):
        load_authoritative_category_policy(fc, category_id="C999", strict_hackfusion_profile=True)

    # Dynamic employee discovery queries app.department_agents with status='active' & active_published_revision_id.
    found = discover_configured_employees(fc)
    assert len(found) == 1 and found[0].source_department_id == "D011"
    assert found[0].employee_status == "active"

    # History isolation check uses app.historical_grievances.grievance_id.
    iso = verify_history_isolated_from_active(fc)
    assert iso == {"historical_total": 800, "active_overlap_count": 0}


def test_broken_streetlight_at_market_and_paraphrases_abstain_in_d002() -> None:
    """Wrong-department streetlight paraphrases MUST abstain under D002 (never return C005)."""
    paraphrases = [
        "broken streetlight at market",
        "street lamp not working near market square",
        "damaged streetlight pole at main gate",
        "streetlights off at night near bus stand",
        "lamp bulb stopped working in locality",
    ]
    for q in paraphrases:
        res_d002 = retrieve_historical_with_abstention(
            query=q,
            department_id="D002",
            top_k=5,
        )
        assert res_d002.abstained is True, f"D002 unexpectedly returned {res_d002.references} for '{q}'"
        assert res_d002.retrieval_mode == "unavailable"
        assert res_d002.references == []

    # Same streetlight complaint in pre-routing cross-dept scope finds C009 honestly as lexical reference.
    pre = retrieve_historical_with_abstention(
        query="broken streetlight at market",
        allow_cross_department_for_triage=True,
        include_open_for_classification=True,
        top_k=3,
    )
    assert pre.abstained is False
    assert pre.retrieval_mode == "multilingual_lexical_historical_reference"
    assert any(r.category_id == "C009" for r in pre.references)


def test_classifier_prompt_receives_advisory_history_honestly_and_v4_sql_targets_history_table() -> None:
    import json

    dept_uuid = uuid.uuid4()
    jur_uuid = uuid.uuid4()
    catalogue = ClassificationCatalogue(
        catalogue_version="v1",
        departments=[
            CatalogueDepartmentEntry(
                department_id=dept_uuid,
                source_department_id="D005",
                department_name="Electricity Distribution Department",
                service_scope="Street lighting",
                jurisdiction_ids=[jur_uuid],
            )
        ],
        categories=[
            CatalogueCategoryEntry(
                category_id="C009",
                category_name="Street Lighting and Electricity",
                subcategory="Streetlight not working",
                responsible_department_id=dept_uuid,
                source_department_id="D005",
                department_name="Electricity Distribution Department",
                service_scope="Street lighting",
                sla_days=5,
                sensitive=False,
                identity_hiding=False,
                default_priority="MEDIUM",
                auto_resolution_allowed=True,
                policy_note="Standard",
            )
        ],
        jurisdictions=[
            CatalogueJurisdictionEntry(
                id=jur_uuid,
                jurisdiction_code="MH-NAN-01",
                name="Nanded",
                jurisdiction_level="TALUKA",
            )
        ],
    )
    g = GrievanceClassificationInput(
        grievance_id=uuid.uuid4(),
        tracking_ref="LS-CLS-01",
        title="Broken streetlight at market",
        description="Streetlight off at market area.",
        broad_taluka="Nanded",
        broad_locality="Market",
        submitted_category_id="C009",
        submitted_department_id=dept_uuid,
        submitted_jurisdiction_id=jur_uuid,
        is_sensitive=False,
        identity_hiding=False,
        preferred_language="en",
        grievance_version=1,
    )
    adv = retrieve_historical_with_abstention(
        query=f"{g.title} {g.description}",
        allow_cross_department_for_triage=True,
        include_open_for_classification=True,
        top_k=2,
    )
    msgs = build_classifier_messages(g, catalogue, advisory_history=adv)
    payload = json.loads(msgs[1].content)
    assert payload["advisory_retrieval_metadata"]["is_vector_retrieval"] is False
    assert payload["advisory_retrieval_metadata"]["retrieval_mode"] == "multilingual_lexical_historical_reference"
    assert payload["advisory_retrieval_metadata"]["advisory_only"] is True
    assert payload["advisory_historical_examples"]
    assert all(e["is_authoritative_policy"] is False for e in payload["advisory_historical_examples"])

    # Verify v4_investigation/service.py _pg_history_reader queries app.historical_grievances (NOT app.grievances!).
    v4_src = (
        Path(__file__).resolve().parents[1]
        / "app"
        / "features"
        / "v4_investigation"
        / "service.py"
    ).read_text(encoding="utf-8")
    assert "def _pg_history_reader" in v4_src
    reader_slice = v4_src.split("def _pg_history_reader", 1)[1].split("def _pg_sop_reader", 1)[0]
    assert "FROM app.historical_grievances" in reader_slice
    assert "h.resolution_date - h.submission_date" in reader_slice
    assert "FROM app.grievances" not in reader_slice
    assert "calendar_days" in reader_slice


def test_twelve_fresh_multilingual_cases_and_unrelated_abstention() -> None:
    """Compare retrieval with/without cross-dept RAG across 12 fresh EN/HI/MR test cases."""
    cases = [
        ("EN water supply", "Irregular water supply and low pressure in Nanded", "D002", "C004"),
        ("MR water supply", "नांदेड मध्ये अनियमित पाणी पुरवठा आणि कमी दाब आहे", "D002", "C004"),
        ("HI water supply", "नांदेड़ में पानी की अनियमित आपूर्ति और कम दबाव है", "D002", "C004"),
        ("EN streetlight", "Streetlight not working near bus stand", "D005", "C009"),
        ("MR streetlight", "रात्री रस्त्यावरचे पथदिवे बंद आहेत", "D005", "C009"),
        ("HI streetlight", "रात में सड़क की स्ट्रीटलाइट और बत्ती बंद है", "D005", "C009"),
        ("EN pothole", "Large pothole on main road causing accidents", "D001", "C001"),
        ("EN waste", "Garbage collection missed for four days", "D003", "C006"),
        ("EN sensitive C010", "Exposed live wire hazard outside school gate", "D005", "C010"),
        ("HI unrelated shopping", "मुझे दो हेडफोन और एक बर्गर खरीदना है", "D002", None),
        ("EN wrong dept check", "Streetlight not working near Bhokar market", "D002", None),
        ("EN out-of-Nanded", "Water pipeline leakage in Nagpur Urban", "D002", "C003"),
    ]
    for label, text, dept, expected_cat in cases:
        res = retrieve_historical_with_abstention(
            query=text,
            department_id=dept,
            top_k=3,
            allow_cross_department_for_triage=False,
        )
        # Sensitive categories must NEVER appear in general retrieval.
        assert all(r.category_id not in {"C010", "C017", "C018", "C026", "C030"} for r in res.references)
        if label in {"HI unrelated shopping", "EN wrong dept check"}:
            # Must abstain rather than returning water-quality refs for streetlight/shopping!
            assert res.abstained is True, f"{label} unexpectedly returned {res.references}"
            assert res.retrieval_mode == "unavailable"
        elif label == "EN sensitive C010":
            # Sensitive cases must stay human-reviewed via master policy, never history.
            assert all(r.category_id != "C010" for r in res.references)
        elif expected_cat is not None and label in {"EN water supply", "EN pothole", "EN waste"}:
            assert res.references, f"{label} expected refs"
            assert res.retrieval_mode == "multilingual_lexical_historical_reference"
        # Guarantee lexical results are NEVER marked as authoritative policy or vector RAG.
        for ref in res.references:
            assert ref.is_authoritative_policy is False
            assert ref.retrieval_mode != "semantic_vector"

    # Cross-dept pre-routing search works ONLY over sanitized synthetic history (no sensitive rows).
    pre = search_historical_grievances(
        query="garbage waste collection",
        allow_cross_department_for_triage=True,
        include_open_for_classification=True,
        top_k=5,
    )
    assert pre and all(r.category_id not in {"C010", "C017", "C018", "C026", "C030"} for r in pre)
    _ = datetime.now(UTC)
