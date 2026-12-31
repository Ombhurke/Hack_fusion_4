"""Authoritative read-only loader for the three official HackFusion 4.0 CSV datasets.

Single source of truth for the local compliance prototype:
- 30 categories (`grievance_category_master.csv`)
- 20 department directory entries (`department_directory.csv`)
- 800 synthetic historical records (`mock_grievance_history.csv`)
- Exact 16 Nanded talukas discovered from `department_directory.csv` / `mock_grievance_history.csv`

Preserves original IDs, never fabricates official records, never uses statewide fallbacks,
and never mistakes `sla_days` for actual historical resolution duration.
"""

from __future__ import annotations

import csv
import hashlib
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from statistics import mean, median
from typing import Literal

from app.core.paths import resolve_repo_root

REPO_ROOT = resolve_repo_root()
SOURCE_DATA_DIR = REPO_ROOT / "data" / "source"

CATEGORY_MASTER_CSV = SOURCE_DATA_DIR / "grievance_category_master.csv"
DEPARTMENT_DIRECTORY_CSV = SOURCE_DATA_DIR / "department_directory.csv"
MOCK_HISTORY_CSV = SOURCE_DATA_DIR / "mock_grievance_history.csv"

# Four existing configured demo AI employees (from backend/scripts/configure_four_demo_employees.py).
CONFIGURED_EMPLOYEE_DEPARTMENTS: frozenset[str] = frozenset({"D001", "D002", "D003", "D005"})

PriorityLevel = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]


def _parse_bool(value: str | None) -> bool:
    return (value or "").strip().lower() in {"true", "1", "yes"}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _normalize_taluka(name: str | None) -> str:
    return (name or "").strip().lower()


@dataclass(frozen=True)
class CanonicalCategoryPolicy:
    """Immutable policy row from `grievance_category_master.csv`."""

    category_id: str
    category: str
    subcategory: str
    responsible_department_id: str
    responsible_department: str
    default_assignee: str
    sla_days: int
    sensitive: bool
    identity_hiding: bool
    default_priority: PriorityLevel
    auto_resolution_allowed: bool
    policy_note: str


@dataclass(frozen=True)
class CanonicalDepartmentEntry:
    """Immutable routing row from `department_directory.csv`."""

    department_id: str
    department_name: str
    service_scope: str
    jurisdiction_type: str
    allowed_talukas: tuple[str, ...]
    contact_email_demo: str
    contact_channel: str
    mock_webhook_id: str
    is_real_contact: bool
    notes: str


@dataclass(frozen=True)
class CanonicalHistoricalRecord:
    """Immutable synthetic record from `mock_grievance_history.csv`."""

    grievance_id: str
    complaint_text: str
    category_id: str
    category: str
    subcategory: str
    department_id: str
    broad_location_taluka: str
    broad_location_locality: str
    submission_date: date
    resolution_date: date | None
    actual_resolution_days: float | None
    status: str
    resolution_text: str
    citizen_feedback: str
    priority: PriorityLevel
    sla_days: int
    sensitive: bool
    identity_hiding: bool
    resolution_actor: str
    ai_auto_closed: bool
    data_origin: str


@dataclass(frozen=True)
class ActualResolutionStats:
    """Actual resolution durations derived strictly from `resolution_date - submission_date`."""

    scope_key: str
    sample_size: int
    min_days: float
    median_days: float
    mean_days: float
    p75_days: float
    p90_days: float
    max_days: float
    configured_sla_days: int | None
    historical_breach_rate: float | None
    duration_basis: str = "calendar_days"


@dataclass(frozen=True)
class CanonicalDatasetSnapshot:
    """Complete immutable snapshot of all three official CSVs + SHA-256 provenance."""

    categories: dict[str, CanonicalCategoryPolicy]
    departments: dict[str, CanonicalDepartmentEntry]
    history: tuple[CanonicalHistoricalRecord, ...]
    allowed_talukas: tuple[str, ...]
    allowed_talukas_normalized: frozenset[str]
    source_hashes: dict[str, str]
    durations_by_category: dict[str, tuple[float, ...]]
    durations_by_department: dict[str, tuple[float, ...]]

    def is_valid_taluka(self, taluka: str | None) -> bool:
        """Return True only for the 16 supplied Nanded talukas (no statewide fallback)."""
        norm = _normalize_taluka(taluka)
        return bool(norm) and norm in self.allowed_talukas_normalized

    def get_category(self, category_id: str | None) -> CanonicalCategoryPolicy | None:
        if not category_id:
            return None
        return self.categories.get(category_id.strip().upper())

    def get_department(self, department_id: str | None) -> CanonicalDepartmentEntry | None:
        if not department_id:
            return None
        return self.departments.get(department_id.strip().upper())

    def is_configured_employee_department(
        self,
        department_id: str | None,
        *,
        discovered_configured_ids: frozenset[str] | set[str] | None = None,
    ) -> bool:
        """Check configured status from DB-discovered IDs (no hardcoded runtime authority)."""
        if not department_id or discovered_configured_ids is None:
            return False
        norm = {d.strip().upper() for d in discovered_configured_ids}
        return department_id.strip().upper() in norm

    def is_placeholder_email(self, email: str | None) -> bool:
        low = (email or "").strip().lower()
        return not low or low.endswith(".invalid") or low.startswith("demo-")

    def is_mock_webhook(self, webhook_id: str | None) -> bool:
        return (webhook_id or "").strip().upper().startswith("MOCK-WEBHOOK-")

    def actual_duration_stats(
        self,
        *,
        category_id: str | None = None,
        department_id: str | None = None,
    ) -> ActualResolutionStats | None:
        """Return actual historical resolution statistics (never substituting `sla_days`)."""
        configured_sla: int | None = None
        if category_id:
            cat = self.get_category(category_id)
            if cat is not None:
                configured_sla = cat.sla_days
            vals = self.durations_by_category.get(category_id.strip().upper(), ())
            scope = f"category:{category_id.strip().upper()}"
            if len(vals) < 3 and department_id:
                vals = self.durations_by_department.get(department_id.strip().upper(), ())
                scope = f"department:{department_id.strip().upper()}"
        elif department_id:
            vals = self.durations_by_department.get(department_id.strip().upper(), ())
            scope = f"department:{department_id.strip().upper()}"
        else:
            all_vals = [
                r.actual_resolution_days
                for r in self.history
                if r.actual_resolution_days is not None
            ]
            vals = tuple(all_vals)
            scope = "dataset:all"

        if not vals:
            return None
        s = sorted(vals)
        n = len(s)

        def _pct(p: float) -> float:
            if n == 1:
                return round(s[0], 2)
            idx = (n - 1) * p
            lo = int(idx)
            hi = min(n - 1, lo + 1)
            return round(s[lo] + (s[hi] - s[lo]) * (idx - lo), 2)

        breach_rate: float | None = None
        if configured_sla is not None:
            breach_rate = round(sum(1 for v in s if v > configured_sla) / n, 3)

        return ActualResolutionStats(
            scope_key=scope,
            sample_size=n,
            min_days=round(s[0], 2),
            median_days=round(float(median(s)), 2),
            mean_days=round(float(mean(s)), 2),
            p75_days=_pct(0.75),
            p90_days=_pct(0.90),
            max_days=round(s[-1], 2),
            configured_sla_days=configured_sla,
            historical_breach_rate=breach_rate,
        )


def _parse_talukas(mapping_text: str) -> tuple[str, ...]:
    payload = mapping_text.split(":", 1)[1] if ":" in mapping_text else mapping_text
    return tuple(item.strip() for item in payload.split(";") if item.strip())


@lru_cache(maxsize=1)
def load_canonical_dataset() -> CanonicalDatasetSnapshot:
    """Load and cache all three official CSV datasets with SHA-256 provenance."""
    categories: dict[str, CanonicalCategoryPolicy] = {}
    with CATEGORY_MASTER_CSV.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            cid = row["category_id"].strip().upper()
            categories[cid] = CanonicalCategoryPolicy(
                category_id=cid,
                category=row["category"].strip(),
                subcategory=row["subcategory"].strip(),
                responsible_department_id=row["responsible_department_id"].strip().upper(),
                responsible_department=row["responsible_department"].strip(),
                default_assignee=row["default_assignee"].strip(),
                sla_days=int(row["sla_days"].strip()),
                sensitive=_parse_bool(row["sensitive"]),
                identity_hiding=_parse_bool(row["identity_hiding"]),
                default_priority=row["default_priority"].strip().upper(),  # type: ignore[arg-type]
                auto_resolution_allowed=_parse_bool(row["auto_resolution_allowed"]),
                policy_note=row["policy_note"].strip(),
            )

    departments: dict[str, CanonicalDepartmentEntry] = {}
    taluka_set: set[str] = set()
    with DEPARTMENT_DIRECTORY_CSV.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            did = row["department_id"].strip().upper()
            talukas = _parse_talukas(row.get("jurisdiction_mapping", ""))
            taluka_set.update(talukas)
            departments[did] = CanonicalDepartmentEntry(
                department_id=did,
                department_name=row["department_name"].strip(),
                service_scope=row["service_scope"].strip(),
                jurisdiction_type=row["jurisdiction_type"].strip(),
                allowed_talukas=talukas,
                contact_email_demo=row["contact_email_demo"].strip(),
                contact_channel=row["contact_channel"].strip(),
                mock_webhook_id=row["mock_webhook_id"].strip(),
                is_real_contact=_parse_bool(row.get("is_real_contact")),
                notes=row.get("notes", "").strip(),
            )

    history_rows: list[CanonicalHistoricalRecord] = []
    dur_by_cat: dict[str, list[float]] = defaultdict(list)
    dur_by_dept: dict[str, list[float]] = defaultdict(list)

    with MOCK_HISTORY_CSV.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            sub_date = date.fromisoformat(row["submission_date"].strip())
            raw_res = (row.get("resolution_date") or "").strip()
            res_date = date.fromisoformat(raw_res) if raw_res else None
            actual_days: float | None = None
            if res_date is not None:
                delta = (res_date - sub_date).days
                if delta >= 0:
                    actual_days = float(delta)
            cid = row["category_id"].strip().upper()
            did = row["department_id"].strip().upper()
            taluka = row["broad_location_taluka"].strip()
            if taluka:
                taluka_set.add(taluka)
            if actual_days is not None:
                dur_by_cat[cid].append(actual_days)
                dur_by_dept[did].append(actual_days)
            history_rows.append(
                CanonicalHistoricalRecord(
                    grievance_id=row["grievance_id"].strip(),
                    complaint_text=row["complaint_text"].strip(),
                    category_id=cid,
                    category=row["category"].strip(),
                    subcategory=row["subcategory"].strip(),
                    department_id=did,
                    broad_location_taluka=taluka,
                    broad_location_locality=row["broad_location_locality"].strip(),
                    submission_date=sub_date,
                    resolution_date=res_date,
                    actual_resolution_days=actual_days,
                    status=row["status"].strip(),
                    resolution_text=(row.get("resolution_text") or "").strip(),
                    citizen_feedback=(row.get("citizen_feedback") or "").strip(),
                    priority=row["priority"].strip().upper(),  # type: ignore[arg-type]
                    sla_days=int(row["sla_days"].strip()),
                    sensitive=_parse_bool(row["sensitive"]),
                    identity_hiding=_parse_bool(row["identity_hiding"]),
                    resolution_actor=row["resolution_actor"].strip(),
                    ai_auto_closed=_parse_bool(row["ai_auto_closed"]),
                    data_origin=row.get("data_origin", "SYNTHETIC_DEMO").strip(),
                )
            )

    allowed_talukas = tuple(sorted(taluka_set))
    return CanonicalDatasetSnapshot(
        categories=categories,
        departments=departments,
        history=tuple(history_rows),
        allowed_talukas=allowed_talukas,
        allowed_talukas_normalized=frozenset(_normalize_taluka(t) for t in allowed_talukas),
        source_hashes={
            "grievance_category_master.csv": _sha256_file(CATEGORY_MASTER_CSV),
            "department_directory.csv": _sha256_file(DEPARTMENT_DIRECTORY_CSV),
            "mock_grievance_history.csv": _sha256_file(MOCK_HISTORY_CSV),
        },
        durations_by_category={k: tuple(v) for k, v in dur_by_cat.items()},
        durations_by_department={k: tuple(v) for k, v in dur_by_dept.items()},
    )
