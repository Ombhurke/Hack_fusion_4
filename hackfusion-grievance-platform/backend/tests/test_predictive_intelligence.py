"""Tests for Predictive Intelligence ML pipeline, service, API guards, and agent tools."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.features.department_ai.agent_runtime import build_pinned_system_prompt
from app.features.department_ai.catalog import TOOL_CATALOG
from app.features.department_ai.tools import (
    PHASE2_READ_TOOLS,
    Phase2ToolExecutor,
    PinnedToolExecutionContext,
    list_permitted_tool_schemas,
)
from app.features.predictive_intelligence.router import router as predictive_router
from app.features.predictive_intelligence.service import PredictiveIntelligenceService

PREDICTIVE_TOOL_NAMES = (
    "predictive.case_risk",
    "predictive.hotspots",
    "predictive.department_demand",
    "predictive.preventive_recommendations",
    "predictive.model_health",
)

REPO_ROOT = Path(__file__).resolve().parents[2]
ARTIFACT_DIR = REPO_ROOT / "data" / "processed" / "ml_artifacts" / "sla_breach_demo_v2"


class _StubReader:
    def get_scoped_grievance(self, ctx: PinnedToolExecutionContext, ref_or_id: str) -> Any:
        return None

    def search_scoped_grievances(self, ctx: PinnedToolExecutionContext, **kwargs: Any) -> list:
        return []

    def get_department_sops(self, ctx: PinnedToolExecutionContext, topic: str | None) -> list:
        return []

    def evaluate_scoped_sla(self, ctx: PinnedToolExecutionContext, ref_or_id: str) -> Any:
        return None


def _make_ctx(*, dept_code: str = "D002") -> PinnedToolExecutionContext:
    return PinnedToolExecutionContext(
        actor_user_id=uuid.uuid4(),
        department_id=uuid.uuid4(),
        source_department_id=dept_code,
        scope_mode="department_all",
        allowed_jurisdiction_ids=(),
        employee_status="active",
        granted_tools={name: "allow" for name in PREDICTIVE_TOOL_NAMES},
        tool_scope_patterns={},
    )


def test_predictive_tools_only_in_officer_registry_not_citizen() -> None:
    citizen_src = (
        REPO_ROOT / "backend" / "app" / "features" / "ai_support" / "tool_registry.py"
    ).read_text(encoding="utf-8")
    for name in PREDICTIVE_TOOL_NAMES:
        assert name in PHASE2_READ_TOOLS
        assert name in TOOL_CATALOG
        assert TOOL_CATALOG[name].is_read_only is True
        assert TOOL_CATALOG[name].requires_human_approval is False
        assert name not in citizen_src


def test_system_prompt_includes_predictive_policy_when_tools_granted() -> None:
    ctx = _make_ctx()
    schemas = list_permitted_tool_schemas(ctx)
    prompt = build_pinned_system_prompt(
        {
            "employee_name": "Water Supply Department AI Coordinator",
            "department_name": "Water Supply Department",
            "source_department_id": "D002",
            "purpose": "Assist officers",
            "scope_mode": "department_all",
        },
        permitted_tools=schemas,
    )
    assert "Predictive Intelligence Policy:" in prompt
    assert "SYNTHETIC_DEMO" in prompt
    assert "INSUFFICIENT_DATA" in prompt
    assert "read-only" in prompt.lower()


def test_model_health_loads_verified_demo_artifact() -> None:
    svc = PredictiveIntelligenceService(artifact_dir=ARTIFACT_DIR)
    health = svc.get_model_health()
    assert health.active_release_gate == "DEMO_ONLY_PRODUCTION_DISABLED"
    sla_ml = next(m for m in health.models if m.model_name == "sla_breach_classifier")
    assert sla_ml.source_kind == "SYNTHETIC_DEMO"
    assert sla_ml.checksum_verified is True
    assert sla_ml.enabled_in_demo is True
    assert sla_ml.enabled_for_production is False
    assert sla_ml.sample_size_completed_total == 496
    assert sla_ml.sample_size_open_excluded == 304
    cat_ml = next(m for m in health.models if m.model_name == "category_department_classifier")
    assert cat_ml.checksum_verified is True
    assert cat_ml.enabled_in_demo is True
    assert cat_ml.enabled_for_production is False
    assert cat_ml.sample_size_completed_total == 24800
    dur_ml = next(m for m in health.models if m.model_name == "resolution_duration_regressor")
    assert dur_ml.checksum_verified is True
    assert dur_ml.enabled_in_demo is True
    assert dur_ml.enabled_for_production is False
    det = next(m for m in health.models if m.model_name == "deterministic_sla_risk")
    assert det.is_ml_model is False
    assert det.enabled_for_production is True


def test_corrupted_artifact_fails_closed(tmp_path: Path) -> None:
    (tmp_path / "model.joblib").write_bytes(b"corrupted-bytes")
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "model_name": "sla_breach_classifier",
                "model_version": "tampered-v1",
                "enabled_in_demo": True,
                "artifact_file": "model.joblib",
                "artifact_sha256": "0" * 64,
            }
        ),
        encoding="utf-8",
    )
    svc = PredictiveIntelligenceService(artifact_dir=tmp_path)
    health = svc.get_model_health(model_name="sla_breach")
    assert health.models[0].status == "DISABLED_INVALID_ARTIFACT"
    assert health.models[0].checksum_verified is False
    assert health.models[0].enabled_in_demo is False


def test_hotspots_exclude_sensitive_and_suppress_small_groups() -> None:
    svc = PredictiveIntelligenceService(artifact_dir=ARTIFACT_DIR)
    res_d002 = svc.get_hotspots(
        department_code="D002",
        window_days=1825,
        source_kind="SYNTHETIC_DEMO",
        min_cell_threshold=3,
        limit=10,
    )
    assert res_d002.source_kind == "SYNTHETIC_DEMO"
    assert res_d002.min_cell_threshold == 3
    for h in res_d002.hotspots:
        assert h.department_code == "D002"
        assert h.reported_count >= 3
        assert h.advisory_only is True

    # Sensitive-only department (D017 Women Support Cell) must exclude all sensitive rows
    res_sens = svc.get_hotspots(
        department_code="D017",
        window_days=1825,
        source_kind="SYNTHETIC_DEMO",
        min_cell_threshold=3,
        limit=10,
    )
    assert res_sens.total_records_considered == 0
    assert res_sens.sensitive_records_excluded > 0
    assert res_sens.hotspots == []


def test_demand_forecast_returns_insufficient_data_for_nanded() -> None:
    svc = PredictiveIntelligenceService(artifact_dir=ARTIFACT_DIR)
    res = svc.get_department_demand(
        department_code="D002",
        geography_scope="Nanded",
        source_kind="SYNTHETIC_DEMO",
    )
    assert res.status == "INSUFFICIENT_DATA"
    assert res.forecast_supported is False
    assert res.observed_record_count < 35


def test_tool_executor_runs_predictive_tools_scoped_to_department() -> None:
    executor = Phase2ToolExecutor(_StubReader())
    ctx = _make_ctx(dept_code="D002")

    out_health = executor.execute_gated_call(ctx, "predictive.model_health", {})
    assert out_health.allowed is True
    assert out_health.policy_outcome == "SUCCEEDED"

    out_hot = executor.execute_gated_call(
        ctx, "predictive.hotspots", {"window_days": 1095, "limit": 5}
    )
    assert out_hot.allowed is True
    assert out_hot.policy_outcome == "SUCCEEDED"
    for item in out_hot.result_payload.get("hotspots", []):
        assert item["department_code"] == "D002"

    out_dem = executor.execute_gated_call(
        ctx, "predictive.department_demand", {"geography_scope": "Nanded"}
    )
    assert out_dem.allowed is True
    assert out_dem.result_payload["status"] == "INSUFFICIENT_DATA"

    out_rec = executor.execute_gated_call(
        ctx, "predictive.preventive_recommendations", {"limit": 3}
    )
    assert out_rec.allowed is True
    assert all(
        r["human_review_required"] is True and r["auto_action_executed"] is False
        for r in out_rec.result_payload.get("recommendations", [])
    )

    # Extra/injected arguments must be rejected by strict Pydantic extra="forbid"
    out_inj = executor.execute_gated_call(
        ctx, "predictive.hotspots", {"department_id": "D001", "auto_close": True}
    )
    assert out_inj.allowed is False
    assert out_inj.policy_outcome == "ERROR"


def test_predictive_endpoints_require_auth() -> None:
    app = FastAPI()
    app.include_router(predictive_router, prefix="/api/v1")
    client = TestClient(app)
    for path in (
        "/api/v1/officer/predictive/cases/GRV-00001/risk",
        "/api/v1/officer/predictive/hotspots",
        "/api/v1/officer/predictive/departments/D002/demand",
        "/api/v1/officer/predictive/recommendations",
        "/api/v1/officer/predictive/models",
    ):
        resp = client.get(path)
        assert resp.status_code in {401, 403}, f"{path} returned {resp.status_code}"


def test_ml_splits_have_zero_text_overlap_and_no_leakage_fields() -> None:
    splits_path = REPO_ROOT / "data" / "processed" / "ml_splits" / "sla_breach_demo_v1_splits.json"
    splits = json.loads(splits_path.read_text(encoding="utf-8"))
    assert splits["split_summary"]["group_overlap_count"] == 0
    manifest = json.loads((ARTIFACT_DIR / "manifest.json").read_text(encoding="utf-8"))
    forbidden = {
        "resolution_date",
        "resolution_text",
        "citizen_feedback",
        "status",
        "resolution_actor",
        "ai_auto_closed",
        "data_origin",
        "sensitive",
        "identity_hiding",
    }
    used = set(manifest["allowed_features"])
    assert not (forbidden & used)
    assert manifest["enabled_for_production"] is False
