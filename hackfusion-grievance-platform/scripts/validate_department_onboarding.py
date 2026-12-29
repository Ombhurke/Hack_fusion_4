"""Dry-run validator for real department contact onboarding CSVs.

Read-only: validates schema, real-domain email hygiene, duplicate IDs/emails,
mailbox mode, and explicit verification/approval audit fields. NEVER modifies
Supabase or sends verification emails.
"""

from __future__ import annotations

import csv
import re
import sys
from pathlib import Path

REQUIRED_COLUMNS = (
    "source_department_id",
    "department_name",
    "jurisdiction_code",
    "official_email",
    "contact_owner_name",
    "verification_evidence_ref",
    "mailbox_mode",
    "notification_policy_approved",
    "is_real_contact",
    "approved_by_admin_ref",
    "approved_at_iso",
)

ALLOWED_MAILBOX_MODES = frozenset({"gmail_oauth", "resend_verified_domain", "portal_only"})
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_FORBIDDEN_DOMAINS = (".example", ".local", ".invalid", ".test")


def validate_rows(rows: list[dict[str, str]]) -> list[str]:
    """Return a list of structured validation error strings (empty = valid)."""
    errors: list[str] = []
    seen_ids: set[str] = set()
    seen_emails: set[str] = set()
    if not rows:
        return ["CSV contains zero data rows."]
    for idx, row in enumerate(rows, start=2):
        missing = [c for c in REQUIRED_COLUMNS if not (row.get(c) or "").strip()]
        if missing:
            errors.append(f"Row {idx}: missing required fields {missing}")
            continue
        dept_id = row["source_department_id"].strip()
        email = row["official_email"].strip().lower()
        if dept_id in seen_ids:
            errors.append(f"Row {idx}: duplicate source_department_id '{dept_id}'")
        seen_ids.add(dept_id)
        if not _EMAIL_RE.match(email):
            errors.append(f"Row {idx}: invalid official_email format")
        elif any(
            email.endswith(suffix) or f"@{suffix.lstrip('.')}" in email
            for suffix in _FORBIDDEN_DOMAINS
        ):
            errors.append(f"Row {idx}: forbidden demo/placeholder email domain")
        elif "example.com" in email or "placeholder" in email or "demo" in email.split("@")[0]:
            errors.append(f"Row {idx}: demo/placeholder email rejected")
        if email in seen_emails:
            errors.append(f"Row {idx}: duplicate official_email")
        seen_emails.add(email)
        mode = row["mailbox_mode"].strip().lower()
        if mode not in ALLOWED_MAILBOX_MODES:
            errors.append(f"Row {idx}: unsupported mailbox_mode '{mode}'")
        if row["notification_policy_approved"].strip().lower() != "true":
            errors.append(f"Row {idx}: notification_policy_approved must be 'true'")
        if row["is_real_contact"].strip().lower() != "true":
            errors.append(f"Row {idx}: is_real_contact must be 'true'")
    return errors


def validate_csv_file(path: Path) -> list[str]:
    if not path.is_file():
        return [f"File not found: {path}"]
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        filtered = [ln for ln in handle if ln.strip() and not ln.lstrip().startswith("#")]
    if not filtered:
        return ["CSV has no header or data rows."]
    reader = csv.DictReader(filtered)
    if tuple(reader.fieldnames or ()) != REQUIRED_COLUMNS:
        return [
            f"Invalid header columns. Expected {list(REQUIRED_COLUMNS)}, got {reader.fieldnames}"
        ]
    return validate_rows(list(reader))


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Usage: python scripts/validate_department_onboarding.py <path/to/departments.csv>")
        return 2
    errs = validate_csv_file(Path(argv[1]))
    if errs:
        for err in errs:
            print(f"ERROR: {err}")
        return 1
    print("OK: department onboarding CSV passed dry-run validation.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
