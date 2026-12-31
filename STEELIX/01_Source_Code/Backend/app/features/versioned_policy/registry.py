"""Thin versioned snapshot registry delegating to existing V1 and V2-V4 loaders.

Zero duplicated CSV parsing or policy validation logic:
- V1 delegates to `app.db.seeds.import_source_data.load_and_validate_sources`
- V2/V3/V4 delegate to `app.services.policy_update_service.validate_policy_snapshot_dir`
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from app.db.seeds.import_source_data import load_and_validate_sources
from app.features.versioned_policy.contracts import (
    PolicyProvenance,
    PolicySnapshotDescriptor,
    compute_snapshot_id,
)
from app.services.policy_update_service import validate_policy_snapshot_dir

from app.core.paths import resolve_repo_root

REPO_ROOT = resolve_repo_root()
DEFAULT_POLICY_UPDATES_DIR = REPO_ROOT / "HackFusion_Policy_Updates"


def load_immutable_snapshot_descriptor(
    version_tag: str,
    *,
    repo_root: Path = REPO_ROOT,
    policy_updates_dir: Path | None = None,
) -> PolicySnapshotDescriptor:
    """Build an immutable validated descriptor for V1, V2, V3, or V4 without DB writes."""
    tag = version_tag.strip().upper()
    if tag == "V1":
        summary, _parsed = load_and_validate_sources(repo_root=repo_root)
        file_shas = {
            name: report.sha256 for name, report in sorted(summary.datasets.items())
        }
        combined = "|".join(f"{k}:{v}" for k, v in file_shas.items())
        manifest_sha = hashlib.sha256(combined.encode("utf-8")).hexdigest()
        return PolicySnapshotDescriptor(
            snapshot_id=compute_snapshot_id("V1", manifest_sha),
            version_tag="V1",
            manifest_sha256=manifest_sha,
            department_count=summary.datasets["department_directory"].actual_rows,
            category_count=summary.datasets["category_master"].actual_rows,
            field_count=0,
            local_rule_count=0,
            historical_count=summary.datasets["grievance_history"].actual_rows,
            provenance=PolicyProvenance(
                source_dir=str((repo_root / "data" / "source").resolve()),
                manifest_sha256=manifest_sha,
                file_sha256s=file_shas,
                source_kind="baseline_v1_csv",
            ),
        )

    base_dir = policy_updates_dir or (repo_root / "HackFusion_Policy_Updates")
    snap = validate_policy_snapshot_dir(base_dir / tag, version_tag=tag, dry_run=True)
    if not snap.report.valid:
        raise ValueError(
            f"Policy snapshot '{tag}' failed validation: {'; '.join(snap.report.errors)}"
        )
    return PolicySnapshotDescriptor(
        snapshot_id=compute_snapshot_id(tag, snap.report.manifest_sha256),
        version_tag=tag,
        manifest_sha256=snap.report.manifest_sha256,
        department_count=snap.report.department_count,
        category_count=snap.report.category_count,
        field_count=snap.report.field_count,
        local_rule_count=snap.report.local_rule_count,
        historical_count=0,
        provenance=PolicyProvenance(
            source_dir=snap.report.source_dir,
            manifest_sha256=snap.report.manifest_sha256,
            file_sha256s=dict(snap.file_sha256s),
            source_kind="policy_update_snapshot",
        ),
    )


def list_available_snapshot_descriptors(
    *,
    repo_root: Path = REPO_ROOT,
    policy_updates_dir: Path | None = None,
) -> list[PolicySnapshotDescriptor]:
    """Return immutable descriptors for V1 and all present V2/V3/V4 folders."""
    base_dir = policy_updates_dir or (repo_root / "HackFusion_Policy_Updates")
    descriptors = [load_immutable_snapshot_descriptor("V1", repo_root=repo_root)]
    for tag in ("V2", "V3", "V4"):
        if (base_dir / tag).is_dir():
            descriptors.append(
                load_immutable_snapshot_descriptor(
                    tag,
                    repo_root=repo_root,
                    policy_updates_dir=base_dir,
                )
            )
    return descriptors


def load_active_db_policy_pointer(conn: Any) -> PolicySnapshotDescriptor | None:
    """Read the currently active snapshot pointer from `app.policy_snapshots` (read-only)."""
    row = conn.execute(
        """
        SELECT
            version_tag,
            manifest_sha256,
            source_dir,
            department_count,
            category_count,
            field_count,
            local_rule_count,
            is_active,
            activated_at
        FROM app.policy_snapshots
        WHERE is_active = true
        LIMIT 1;
        """
    ).fetchone()
    if row is None:
        return None
    ver = str(row[0])
    sha = str(row[1])
    return PolicySnapshotDescriptor(
        snapshot_id=compute_snapshot_id(ver, sha),
        version_tag=ver,
        manifest_sha256=sha,
        department_count=int(row[3]),
        category_count=int(row[4]),
        field_count=int(row[5]),
        local_rule_count=int(row[6]),
        is_active=bool(row[7]),
        provenance=PolicyProvenance(
            source_dir=str(row[2]),
            manifest_sha256=sha,
            source_kind="policy_update_snapshot",
            recorded_at=row[8],
        ),
    )
