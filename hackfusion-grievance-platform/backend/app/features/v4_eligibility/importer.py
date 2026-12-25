"""22-column A-V contractor workbook validator, staging diff & cutover checks (A05)."""

from __future__ import annotations

import hashlib
import re
from datetime import date
from typing import Any

from app.features.department_ai.fieldwork_contacts import (
    CONTRACTOR_22_FIELDS,
    is_valid_email,
    parse_contact_document,
    parse_workbook_date,
)

from ._contracts_bridge import C2ContractorRecord
from .schemas import (
    DirectoryImportErrorDetail,
    DirectoryVersionDiff,
    EnvironmentScope,
    StagedDirectoryBatch,
)

_FORMULA_PREFIXES = ("=", "+", "-", "@")
_VALID_STATUSES = frozenset({"ACTIVE", "SUSPENDED", "INACTIVE"})
_VALID_AVAIL = frozenset({"AVAILABLE", "UNAVAILABLE", "UNKNOWN"})
_SYNTHETIC_DOMAIN_RE = re.compile(r"@example\.invalid$", re.IGNORECASE)


def _is_synthetic_record(rec: C2ContractorRecord) -> bool:
    return (
        rec.contractor_id.upper().startswith("SIM-")
        or rec.jurisdiction_label.upper().startswith("SIM-")
        or rec.owner_id.upper().startswith("SIM-")
        or bool(_SYNTHETIC_DOMAIN_RE.search(rec.email))
    )


def _parse_optional_nonneg_int(
    raw: str, *, field_name: str, sheet: str, row: int, errors: list[DirectoryImportErrorDetail]
) -> int | None:
    txt = (raw or "").strip()
    if txt == "":
        return None
    if not re.fullmatch(r"\d+", txt):
        errors.append(
            DirectoryImportErrorDetail(
                sheet=sheet,
                row=row,
                field=field_name,
                code="INVALID_INTEGER",
                correction=f"Enter a non-negative integer for {field_name} or leave blank.",
            )
        )
        return None
    return int(txt)


def compute_staged_diff(
    new_records: list[C2ContractorRecord],
    previous_records: list[C2ContractorRecord],
    *,
    as_of_date: date,
) -> DirectoryVersionDiff:
    """Summarize additions, coverage changes, contact changes, missing rows & upcoming expiry."""
    key_fn = lambda r: (  # noqa: E731
        r.jurisdiction_label,
        r.department_id,
        r.contractor_id,
        r.contract_id,
        r.responsibilities,
        r.zone_or_ward,
    )
    prev_by_key = {key_fn(r): r for r in previous_records}
    new_by_key = {key_fn(r): r for r in new_records}

    additions: list[str] = []
    coverage_changes: list[str] = []
    contact_changes: list[str] = []
    missing_rows: list[str] = []
    expiring_soon: list[str] = []

    for k, rec in new_by_key.items():
        label = f"{rec.contractor_id}/{rec.responsibilities}/{rec.zone_or_ward}"
        prev = prev_by_key.get(k)
        if prev is None:
            additions.append(label)
        else:
            if (
                (prev.valid_to != rec.valid_to)
                or (prev.status != rec.status)
                or (prev.authority_ref != rec.authority_ref)
            ):
                coverage_changes.append(label)
            if (prev.email != rec.email) or (prev.contact_version != rec.contact_version):
                contact_changes.append(label)
        days_left = (rec.valid_to - as_of_date).days
        if 0 <= days_left <= 30:
            expiring_soon.append(f"{label} (expires {rec.valid_to.isoformat()})")

    for k, old_rec in prev_by_key.items():
        if k not in new_by_key:
            missing_rows.append(
                f"{old_rec.contractor_id}/{old_rec.responsibilities}/{old_rec.zone_or_ward}"
            )

    return DirectoryVersionDiff(
        additions=sorted(additions),
        coverage_changes=sorted(coverage_changes),
        contact_changes=sorted(contact_changes),
        missing_rows=sorted(missing_rows),
        expiring_soon=sorted(expiring_soon),
        requires_missing_row_decision=len(missing_rows) > 0,
    )


def parse_and_stage_contractor_batch(
    filename: str,
    data: bytes,
    *,
    environment_scope: EnvironmentScope = "staging",
    directory_version: str = "dir-v1",
    allowed_departments: set[str] | None = None,
    allow_multi_tab_split: bool = False,
    target_sheet: str | None = None,
    previous_records: list[C2ContractorRecord] | None = None,
    known_batch_shas: set[str] | None = None,
    as_of_date: date | None = None,
) -> StagedDirectoryBatch:
    """Validate 22-col XLSX/CSV contractor directory upload per Playbook pages 31-35."""
    _mime, raw_sha, sheets = parse_contact_document(filename, data)
    batch_sha = (
        raw_sha
        if target_sheet is None
        else hashlib.sha256(f"{raw_sha}:{target_sheet}".encode()).hexdigest()
    )
    ref_date = as_of_date or date(2026, 12, 25)

    if known_batch_shas is not None and batch_sha in known_batch_shas:
        return StagedDirectoryBatch(
            batch_sha256=batch_sha,
            department_scope=target_sheet or "REPLAY",
            environment_scope=environment_scope,
            directory_version=directory_version,
            status="STAGED",
            row_count=0,
            valid_count=0,
            error_count=0,
            replayed_duplicate_batch=True,
        )

    selected_sheets = [s for s in sheets if target_sheet is None or s.name == target_sheet]
    if target_sheet is not None and not selected_sheets:
        raise ValueError(f"Requested sheet '{target_sheet}' not found in '{filename}'.")
    if len(selected_sheets) > 1 and not allow_multi_tab_split:
        raise ValueError(
            "Multi-tab workbooks require one department per batch or explicit "
            "allow_multi_tab_split=True after permission and department mapping checks."
        )

    errors: list[DirectoryImportErrorDetail] = []
    valid_records: list[C2ContractorRecord] = []
    seen_tuples: set[tuple[str, str, str, str, str, str]] = set()
    emails_to_contractors: dict[str, set[str]] = {}
    departments_seen: set[str] = set()
    total_rows = 0

    for sheet in selected_sheets:
        missing_headers = [f for f in CONTRACTOR_22_FIELDS if f not in sheet.headers]
        if missing_headers:
            errors.append(
                DirectoryImportErrorDetail(
                    sheet=sheet.name,
                    row=1,
                    field=",".join(missing_headers),
                    code="MISSING_REQUIRED_COLUMNS",
                    correction="Keep all 22 columns (A-V) from LokSuno_Contractors_Template.xlsx.",
                )
            )
            continue

        for row_num, row in sheet.rows:
            if not any((row.get(k) or "").strip() for k in CONTRACTOR_22_FIELDS):
                continue
            total_rows += 1
            row_errors_before = len(errors)

            # Reject Excel formula cells or formula-prefixed values
            formula_cols = sheet.formula_cells.get(row_num, set())
            for col in CONTRACTOR_22_FIELDS:
                val = (row.get(col) or "").strip()
                if col in formula_cols or (val and val.startswith(_FORMULA_PREFIXES)):
                    errors.append(
                        DirectoryImportErrorDetail(
                            sheet=sheet.name,
                            row=row_num,
                            field=col,
                            code="FORMULA_NOT_ALLOWED",
                            correction=f"Replace formula in column '{col}' with plain text value.",
                        )
                    )

            required_text_fields = (
                "full_name",
                "email",
                "designation",
                "field_team",
                "responsibilities",
                "jurisdiction_label",
                "zone_or_ward",
                "contractor_id",
                "department_id",
                "contract_id",
                "equipment",
                "owner_id",
                "authority_ref",
                "contact_version",
                "source_ref",
            )
            for req in required_text_fields:
                if not (row.get(req) or "").strip():
                    errors.append(
                        DirectoryImportErrorDetail(
                            sheet=sheet.name,
                            row=row_num,
                            field=req,
                            code="MISSING_REQUIRED_FIELD",
                            correction=f"Provide a non-empty value for '{req}'.",
                        )
                    )

            email_val = (row.get("email") or "").strip().lower()
            if email_val and not is_valid_email(email_val):
                errors.append(
                    DirectoryImportErrorDetail(
                        sheet=sheet.name,
                        row=row_num,
                        field="email",
                        code="INVALID_EMAIL",
                        correction="Supply a valid duty contact email address.",
                    )
                )

            dept_val = (row.get("department_id") or "").strip()
            if dept_val:
                departments_seen.add(dept_val)
                if allowed_departments is not None and dept_val not in allowed_departments:
                    errors.append(
                        DirectoryImportErrorDetail(
                            sheet=sheet.name,
                            row=row_num,
                            field="department_id",
                            code="UNAUTHORIZED_DEPARTMENT_SCOPE",
                            correction=(
                                f"Department '{dept_val}' is outside authorized batch scope."
                            ),
                        )
                    )

            status_val = (row.get("status") or "").strip().upper()
            if status_val not in _VALID_STATUSES:
                errors.append(
                    DirectoryImportErrorDetail(
                        sheet=sheet.name,
                        row=row_num,
                        field="status",
                        code="INVALID_CONTRACT_STATUS",
                        correction="Use ACTIVE, SUSPENDED, or INACTIVE.",
                    )
                )

            avail_val = (row.get("availability") or "").strip().upper()
            if avail_val not in _VALID_AVAIL:
                errors.append(
                    DirectoryImportErrorDetail(
                        sheet=sheet.name,
                        row=row_num,
                        field="availability",
                        code="INVALID_AVAILABILITY",
                        correction="Use AVAILABLE, UNAVAILABLE, or UNKNOWN.",
                    )
                )

            valid_from = valid_to = workload_as_of = None
            for d_field in ("valid_from", "valid_to", "workload_as_of"):
                try:
                    parsed_d = parse_workbook_date(row.get(d_field, ""), date1904=sheet.date1904)
                    if d_field == "valid_from":
                        valid_from = parsed_d
                    elif d_field == "valid_to":
                        valid_to = parsed_d
                    else:
                        workload_as_of = parsed_d
                except ValueError as exc:
                    errors.append(
                        DirectoryImportErrorDetail(
                            sheet=sheet.name,
                            row=row_num,
                            field=d_field,
                            code="INVALID_DATE",
                            correction=str(exc),
                        )
                    )

            if valid_from and valid_to and valid_from > valid_to:
                errors.append(
                    DirectoryImportErrorDetail(
                        sheet=sheet.name,
                        row=row_num,
                        field="valid_from",
                        code="REVERSED_DATE_RANGE",
                        correction="Ensure valid_from is on or before valid_to.",
                    )
                )

            max_jobs = _parse_optional_nonneg_int(
                row.get("max_jobs", ""),
                field_name="max_jobs",
                sheet=sheet.name,
                row=row_num,
                errors=errors,
            )
            active_jobs = _parse_optional_nonneg_int(
                row.get("active_jobs", ""),
                field_name="active_jobs",
                sheet=sheet.name,
                row=row_num,
                errors=errors,
            )

            tup = (
                (row.get("jurisdiction_label") or "").strip(),
                dept_val,
                (row.get("contractor_id") or "").strip(),
                (row.get("contract_id") or "").strip(),
                (row.get("responsibilities") or "").strip(),
                (row.get("zone_or_ward") or "").strip(),
            )
            if all(tup):
                if tup in seen_tuples:
                    errors.append(
                        DirectoryImportErrorDetail(
                            sheet=sheet.name,
                            row=row_num,
                            field="contractor_id",
                            code="DUPLICATE_TUPLE_IN_VERSION",
                            correction=(
                                "Ensure (municipality, department, contractor, contract, work, "
                                "ward) is unique per version."
                            ),
                        )
                    )
                seen_tuples.add(tup)

            if len(errors) > row_errors_before:
                continue

            assert valid_from and valid_to and workload_as_of
            rec = C2ContractorRecord(
                full_name=(row["full_name"]).strip(),
                email=email_val,
                designation=(row["designation"]).strip(),
                field_team=(row["field_team"]).strip(),
                responsibilities=(row["responsibilities"]).strip(),
                jurisdiction_label=(row["jurisdiction_label"]).strip(),
                zone_or_ward=(row["zone_or_ward"]).strip(),
                contractor_id=(row["contractor_id"]).strip(),
                department_id=dept_val,
                contract_id=(row["contract_id"]).strip(),
                valid_from=valid_from,
                valid_to=valid_to,
                status=status_val,  # type: ignore[arg-type]
                availability=avail_val,  # type: ignore[arg-type]
                max_jobs=max_jobs,
                active_jobs=active_jobs,
                equipment=(row["equipment"]).strip(),
                owner_id=(row["owner_id"]).strip(),
                authority_ref=(row["authority_ref"]).strip(),
                contact_version=(row["contact_version"]).strip(),
                source_ref=(row["source_ref"]).strip(),
                workload_as_of=workload_as_of,
            )

            if environment_scope == "production" and _is_synthetic_record(rec):
                errors.append(
                    DirectoryImportErrorDetail(
                        sheet=sheet.name,
                        row=row_num,
                        field="contractor_id",
                        code="SYNTHETIC_FIXTURE_BLOCKED_IN_PRODUCTION",
                        correction=(
                            "Remove SIM-* / @example.invalid synthetic rows before prod import."
                        ),
                    )
                )
                continue

            emails_to_contractors.setdefault(rec.email, set()).add(rec.contractor_id)
            valid_records.append(rec)

    if len(departments_seen) > 1 and not allow_multi_tab_split:
        errors.append(
            DirectoryImportErrorDetail(
                sheet=selected_sheets[0].name if selected_sheets else filename,
                row=1,
                field="department_id",
                code="MIXED_DEPARTMENT_SCOPES_REJECTED",
                correction="Import one department per batch.",
            )
        )

    shared_email_warnings = sorted(
        f"Shared email '{em}' across contractors {sorted(cids)}; review before linking."
        for em, cids in emails_to_contractors.items()
        if len(cids) > 1
    )

    diff = compute_staged_diff(valid_records, previous_records or [], as_of_date=ref_date)
    dept_label = (
        ",".join(sorted(departments_seen)) if departments_seen else (target_sheet or "NONE")
    )
    batch_status = "REJECTED" if (len(errors) > 0 and len(valid_records) == 0) else "STAGED"

    return StagedDirectoryBatch(
        batch_sha256=batch_sha,
        department_scope=dept_label,
        environment_scope=environment_scope,
        directory_version=directory_version,
        status=batch_status,  # type: ignore[arg-type]
        row_count=total_rows,
        valid_count=len(valid_records),
        error_count=len(errors),
        errors=errors,
        shared_email_warnings=shared_email_warnings,
        diff=diff,
        records=valid_records,
    )


def summarize_batch_for_ui(batch: StagedDirectoryBatch) -> dict[str, Any]:
    """Produce a safe UI review payload summarizing batch diff, errors, and warnings."""
    return {
        "directory_version": batch.directory_version,
        "department_scope": batch.department_scope,
        "status": batch.status,
        "row_count": batch.row_count,
        "valid_count": batch.valid_count,
        "error_count": batch.error_count,
        "shared_email_warnings": list(batch.shared_email_warnings),
        "diff": batch.diff.model_dump(mode="json"),
    }
