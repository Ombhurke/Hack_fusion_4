"""LokSuno v4 Shared Incident Coordination package (Ticket A04)."""

from .matching import compute_canonical_incident_key, evaluate_candidate_match
from .schemas import (
    AggregateMutationBlockedError,
    AudienceScope,
    CandidateLinkClassification,
    CandidateMatchExplanation,
    CrossDepartmentVisibilityError,
    DepartmentalIncidentTask,
    IncidentLinkStatus,
    IncidentMapFeature,
    IncidentProjectionState,
    IncidentRecordView,
    IncidentReportCandidate,
    LinkedCaseProjection,
    MapAndListProjection,
    TaskExecutionState,
)
from .service import SharedIncidentCoordinator

__all__ = [
    "AggregateMutationBlockedError",
    "AudienceScope",
    "CandidateLinkClassification",
    "CandidateMatchExplanation",
    "CrossDepartmentVisibilityError",
    "DepartmentalIncidentTask",
    "IncidentLinkStatus",
    "IncidentMapFeature",
    "IncidentProjectionState",
    "IncidentRecordView",
    "IncidentReportCandidate",
    "LinkedCaseProjection",
    "MapAndListProjection",
    "SharedIncidentCoordinator",
    "TaskExecutionState",
    "compute_canonical_incident_key",
    "evaluate_candidate_match",
]
