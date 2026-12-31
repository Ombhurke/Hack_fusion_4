"""Dynamic loader for the official HackFusion department_directory.csv (zero hard-coding)."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from app.core.paths import resolve_repo_root

_DEFAULT_DIRECTORY_CSV = (
    resolve_repo_root() / "data" / "source" / "department_directory.csv"
)


@dataclass(frozen=True)
class OfficialDepartmentRecord:
    department_id: str
    department_name: str
    service_scope: str


def load_official_department_directory(
    csv_path: Path | None = None,
) -> list[OfficialDepartmentRecord]:
    """Load canonical departments dynamically from data/source/department_directory.csv."""
    target = csv_path or _DEFAULT_DIRECTORY_CSV
    if not target.exists():
        return []
    records: list[OfficialDepartmentRecord] = []
    with target.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            dept_id = str(row.get("department_id") or "").strip().upper()
            dept_name = str(row.get("department_name") or "").strip()
            service_scope = str(row.get("service_scope") or "").strip()
            if dept_id and dept_name:
                records.append(
                    OfficialDepartmentRecord(
                        department_id=dept_id,
                        department_name=dept_name,
                        service_scope=service_scope,
                    )
                )
    return records


def official_department_map(
    csv_path: Path | None = None,
) -> dict[str, OfficialDepartmentRecord]:
    """Return canonical department_id -> OfficialDepartmentRecord mapping."""
    return {rec.department_id: rec for rec in load_official_department_directory(csv_path)}
