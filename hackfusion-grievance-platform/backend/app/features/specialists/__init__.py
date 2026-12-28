"""LokSuno HackFusion 4.0 7-Specialist Governance, Contract & Telemetry Package.

Live durable execution stays owned exclusively by the existing pinned V4 revisions
inside `app.jobs.workflow_worker` (`specialist-v1` is NOT registered).
"""

from app.features.specialists.canonical_data import (
    ActualResolutionStats,
    CanonicalCategoryPolicy,
    CanonicalDatasetSnapshot,
    CanonicalDepartmentEntry,
    CanonicalHistoricalRecord,
    load_canonical_dataset,
)
from app.features.specialists.digital_resolution import (
    DigitalResolutionCheckResult,
    evaluate_and_verify_digital_resolution,
)
from app.features.specialists.memory_guard import (
    MemoryAccessRequest,
    SpecialistIsolationError,
    assert_tool_allowed,
    validate_memory_access,
)
from app.features.specialists.registry import (
    SPECIALIST_DEFINITIONS,
    SPECIALIST_ORDER,
    DepartmentEmployeeTemplate,
    get_specialist_definition,
    list_department_employee_templates,
)
from app.features.specialists.runtime_bridge import (
    SPECIALIST_GRAPH_REVISION,
    SPECIALIST_RUNTIME_OWNERS,
    ai_system_audit_to_event_input,
    assert_parallel_controller_disabled,
    build_specialist_handoff_receipt,
    observe_specialist_step,
)
from app.features.specialists.schemas import (
    AiSystemAuditRecord,
    SpecialistCaseInput,
    SpecialistCaseWorkflowResult,
    SpecialistDefinition,
    SpecialistHandoffReceipt,
    SpecialistId,
)

__all__ = [
    "SPECIALIST_DEFINITIONS",
    "SPECIALIST_GRAPH_REVISION",
    "SPECIALIST_ORDER",
    "SPECIALIST_RUNTIME_OWNERS",
    "ActualResolutionStats",
    "AiSystemAuditRecord",
    "CanonicalCategoryPolicy",
    "CanonicalDatasetSnapshot",
    "CanonicalDepartmentEntry",
    "CanonicalHistoricalRecord",
    "DepartmentEmployeeTemplate",
    "DigitalResolutionCheckResult",
    "MemoryAccessRequest",
    "SpecialistCaseInput",
    "SpecialistCaseWorkflowResult",
    "SpecialistDefinition",
    "SpecialistHandoffReceipt",
    "SpecialistId",
    "SpecialistIsolationError",
    "ai_system_audit_to_event_input",
    "assert_parallel_controller_disabled",
    "assert_tool_allowed",
    "build_specialist_handoff_receipt",
    "evaluate_and_verify_digital_resolution",
    "get_specialist_definition",
    "list_department_employee_templates",
    "load_canonical_dataset",
    "observe_specialist_step",
    "validate_memory_access",
]
