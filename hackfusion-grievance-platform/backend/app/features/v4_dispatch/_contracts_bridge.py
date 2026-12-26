"""Path-safe bridge to ``contracts.v4`` for A07 Dispatch & Reply Processing."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[4]
if importlib.util.find_spec("contracts") is None and str(_REPO_ROOT) not in sys.path:
    sys.path.append(str(_REPO_ROOT))

from contracts.v4 import (  # noqa: E402
    PILOT_FREEZE_INSTANT,
    C1EventEnvelope,
    C7NotificationReceipt,
    VirtualClock,
)

__all__ = [
    "C1EventEnvelope",
    "C7NotificationReceipt",
    "PILOT_FREEZE_INSTANT",
    "VirtualClock",
]
