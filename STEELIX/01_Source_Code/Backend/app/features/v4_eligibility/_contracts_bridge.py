"""Path-safe bridge to ``contracts.v4`` for A05 Contractor Eligibility."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from app.core.paths import resolve_repo_root

_REPO_ROOT = resolve_repo_root()
if importlib.util.find_spec("contracts") is None and str(_REPO_ROOT) not in sys.path:
    sys.path.append(str(_REPO_ROOT))

from contracts.v4 import (  # noqa: E402
    PILOT_FREEZE_INSTANT,
    C2CaseTaskPacket,
    C2ContractorRecord,
    C2RequiredTaskSpec,
    VirtualClock,
    evaluate_contractor_eligibility,
)
from contracts.v4.c2_cases_and_tasks import (  # noqa: E402
    ContractorEligibilityOutcome,
    ContractRecordStatus,
    TeamAvailability,
)

__all__ = [
    "C2CaseTaskPacket",
    "C2ContractorRecord",
    "C2RequiredTaskSpec",
    "ContractRecordStatus",
    "ContractorEligibilityOutcome",
    "PILOT_FREEZE_INSTANT",
    "TeamAvailability",
    "VirtualClock",
    "evaluate_contractor_eligibility",
]
