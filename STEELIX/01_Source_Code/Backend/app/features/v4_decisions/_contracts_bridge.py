"""Path-safe bridge to ``contracts.v4`` for A08 Canonical Decision Engine."""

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
    C3ProofAssessmentPacket,
    C4ConsultationCoverageSnapshot,
    C5DecisionPacket,
    C5ReviewDecisionReceipt,
    C7NotificationReceipt,
    ContractRejectionError,
    VirtualClock,
    compute_c5_packet_digest,
    verify_c5_review_against_packet,
)
from contracts.v4.common import DecisionRuleId  # noqa: E402

__all__ = [
    "C3ProofAssessmentPacket",
    "C4ConsultationCoverageSnapshot",
    "C5DecisionPacket",
    "C5ReviewDecisionReceipt",
    "C7NotificationReceipt",
    "ContractRejectionError",
    "DecisionRuleId",
    "PILOT_FREEZE_INSTANT",
    "VirtualClock",
    "compute_c5_packet_digest",
    "verify_c5_review_against_packet",
]
