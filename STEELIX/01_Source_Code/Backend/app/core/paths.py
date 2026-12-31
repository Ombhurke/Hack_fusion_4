"""Centralized path resolution for both the STEELIX submission layout and flat/Docker layouts."""

from __future__ import annotations

from pathlib import Path


def resolve_backend_dir() -> Path:
    """Return the Backend directory containing ``app/``."""
    return Path(__file__).resolve().parents[2]


def resolve_repo_root(backend_dir: Path | None = None) -> Path:
    """Return the directory containing ``data/``, ``contracts/``, policy packs, and ``.env``.

    - In ``STEELIX/01_Source_Code/``, ``Backend/`` sits alongside
      ``Other_Files/hackfusion-grievance-platform/``.
    - In Docker (``/app/backend``) or a workspace restored by ``assemble.py``, those folders
      are direct siblings of ``backend/``, so ``backend_dir.parent`` is returned.
    """
    base = (backend_dir or resolve_backend_dir()).resolve()
    parent = base.parent
    steelix_other = parent / "Other_Files" / "hackfusion-grievance-platform"
    if steelix_other.is_dir():
        return steelix_other
    return parent
