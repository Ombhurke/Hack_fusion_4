"""Read-only Predictive Intelligence module for the Officer Portal and Officer Agents.

Reuses existing deterministic SLA (`features/sla/risk.py`), recurrence (`v4_recurrence/`),
and incident-matching engines without modifying case state, policy rules, or permissions.
Experimental ML outputs are strictly labeled `SYNTHETIC_DEMO` when derived from supplied
HackFusion demonstration CSVs and NEVER act as autonomous decisions.
"""

from app.features.predictive_intelligence.router import router
from app.features.predictive_intelligence.schemas import (
    CaseRiskResponse,
    DepartmentDemandResponse,
    HotspotsResponse,
    ModelsHealthResponse,
    PredictionRecord,
    PreventiveRecommendationsResponse,
)
from app.features.predictive_intelligence.service import (
    PredictiveIntelligenceService,
    build_predictive_intelligence_service,
)

__all__ = [
    "CaseRiskResponse",
    "DepartmentDemandResponse",
    "HotspotsResponse",
    "ModelsHealthResponse",
    "PredictionRecord",
    "PredictiveIntelligenceService",
    "PreventiveRecommendationsResponse",
    "build_predictive_intelligence_service",
    "router",
]
