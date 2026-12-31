"""Path-safe bridge to the shared ``contracts.v4`` contract package."""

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
    C1ConsumerGuard,
    C1EventEnvelope,
    C1EventKind,
    ContractRejectionError,
    VirtualClock,
)

__all__ = [
    "C1ConsumerGuard",
    "C1EventEnvelope",
    "C1EventKind",
    "ContractRejectionError",
    "PILOT_FREEZE_INSTANT",
    "VirtualClock",
]
