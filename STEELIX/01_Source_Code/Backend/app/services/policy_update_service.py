"""Transactional validator and importer for HackFusion Policy Updates (V2, V3, V4).

Implements strict pre-write validation (never partially applies invalid snapshots),
preserves existing V1 history and open grievance references, rejects unsafe closure
rules, ignores `policy_cases.csv`, maintains `app.policy_snapshots` version logs, and
re-evaluates non-terminal grievances deterministically on snapshot activation.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg

from app.db.seeds.import_source_data import _slugify_taluka, parse_jurisdiction_mapping
from app.features.sla.service import compute_intake_sla

ALLOWED_PRIORITIES = frozenset({"CRITICAL", "HIGH", "MEDIUM", "LOW"})
ALLOWED_FIELD_TYPES = frozenset({"text", "integer", "boolean", "enum"})
ALLOWED_EVIDENCE_MODES = frozenset({"before_after", "officer_note"})
_INT_RANGE_RE = re.compile(r"^(\d+)\.\.(\d+)$")

# Owner-approved operational policy overrides applied during policy sync so
# official HackFusion_Policy_Updates/V2..V4 CSV manifests stay untouched while
# urgent field hazards route directly to department officers (never stuck behind
# admin-only sensitive RLS). Truly confidential / safety / retaliation categories
# (C017, C018, C026, C030, C037, C060) MUST remain sensitive=True, identity_hiding=True.
OPERATIONAL_CATEGORY_POLICY_OVERRIDES: dict[str, dict[str, Any]] = {
    # Bucket A: Urgent operational hazards -> officer-first, short SLA, no auto-close
    "C005": {"sensitive": False, "identity_hiding": False, "default_priority": "HIGH", "sla_days": 2},
    "C010": {"sensitive": False, "identity_hiding": False, "default_priority": "CRITICAL", "sla_days": 1},
    "C012": {"sensitive": False, "identity_hiding": False, "default_priority": "HIGH", "sla_days": 2},
    "C043": {"sensitive": False, "identity_hiding": False, "default_priority": "HIGH", "sla_days": 1},
    "C036": {"sensitive": False, "identity_hiding": False, "default_priority": "HIGH", "sla_days": 2},
    "C046": {"sensitive": False, "identity_hiding": False, "default_priority": "HIGH", "sla_days": 2},
    "C020": {"sensitive": False, "identity_hiding": False, "default_priority": "HIGH", "sla_days": 3},
    "C040": {"sensitive": False, "identity_hiding": False, "default_priority": "HIGH", "sla_days": 2},
    # Bucket B: Personal record / ration privacy -> officer fixes fast, citizen identity hidden
    "C025": {"sensitive": False, "identity_hiding": True},
    "C049": {"sensitive": False, "identity_hiding": True},
}


def apply_operational_category_override(entry: CategoryPolicyEntry) -> CategoryPolicyEntry:
    """Apply owner-approved operational routing overrides without enabling auto-closure."""
    override = OPERATIONAL_CATEGORY_POLICY_OVERRIDES.get(entry.category_id)
    if not override:
        return entry
    return CategoryPolicyEntry(
        category_id=entry.category_id,
        category=entry.category,
        subcategory=entry.subcategory,
        responsible_department_id=entry.responsible_department_id,
        responsible_department=entry.responsible_department,
        default_assignee=entry.default_assignee,
        sla_days=int(override.get("sla_days", entry.sla_days)),
        sensitive=bool(override.get("sensitive", entry.sensitive)),
        identity_hiding=bool(override.get("identity_hiding", entry.identity_hiding)),
        default_priority=str(override.get("default_priority", entry.default_priority)),
        auto_resolution_allowed=False if override.get("sensitive") is False else entry.auto_resolution_allowed,
        policy_note=entry.policy_note,
        required_fields=entry.required_fields,
        evidence_mode=entry.evidence_mode,
        escalation_supervisor_hours=entry.escalation_supervisor_hours,
        escalation_senior_hours=entry.escalation_senior_hours,
    )

EXPECTED_FILENAMES = (
    "department_directory.csv",
    "fields.csv",
    "grievance_category_master.csv",
    "local_rules.csv",
)


@dataclass(frozen=True)
class FieldDefinition:
    field_id: str
    prompt: str
    field_type: str
    constraint_spec: str


@dataclass(frozen=True)
class CategoryPolicyEntry:
    category_id: str
    category: str
    subcategory: str
    responsible_department_id: str
    responsible_department: str
    default_assignee: str
    sla_days: int
    sensitive: bool
    identity_hiding: bool
    default_priority: str
    auto_resolution_allowed: bool
    policy_note: str
    required_fields: tuple[str, ...]
    evidence_mode: str | None
    escalation_supervisor_hours: int
    escalation_senior_hours: int


@dataclass(frozen=True)
class LocalRuleEntry:
    category_id: str
    taluka: str
    department_id: str
    sla_days: int
    require_review: bool


@dataclass
class PolicySnapshotValidationReport:
    version_tag: str
    source_dir: str
    dry_run: bool
    manifest_sha256: str = ""
    department_count: int = 0
    category_count: int = 0
    field_count: int = 0
    local_rule_count: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return len(self.errors) == 0

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["valid"] = self.valid
        return payload


@dataclass(frozen=True)
class ValidatedPolicySnapshot:
    report: PolicySnapshotValidationReport
    departments: tuple[dict[str, Any], ...]
    fields: tuple[FieldDefinition, ...]
    categories: tuple[CategoryPolicyEntry, ...]
    local_rules: tuple[LocalRuleEntry, ...]
    file_sha256s: dict[str, str]


def _parse_bool_strict(raw: str | None, *, field_name: str, context: str) -> bool:
    val = (raw or "").strip()
    if val == "True":
        return True
    if val == "False":
        return False
    raise ValueError(f"{context}: invalid boolean '{val}' for {field_name} (expected True/False)")


def _parse_pos_int(raw: str | None, *, field_name: str, context: str) -> int:
    val = (raw or "").strip()
    try:
        parsed = int(val)
    except ValueError as exc:
        raise ValueError(f"{context}: non-integer '{val}' for {field_name}") from exc
    if parsed <= 0:
        raise ValueError(f"{context}: {field_name} must be > 0 (got {parsed})")
    return parsed


def _parse_escalation_hours(raw: str | None, *, context: str) -> tuple[int, int]:
    cleaned = (raw or "").strip()
    if not cleaned:
        return 24, 12
    parts = cleaned.split("|")
    if len(parts) != 2:
        raise ValueError(
            f"{context}: invalid escalation_hours '{cleaned}' (expected '<supervisor>|<senior>')"
        )
    sup_h = _parse_pos_int(parts[0], field_name="escalation_supervisor_hours", context=context)
    sen_h = _parse_pos_int(parts[1], field_name="escalation_senior_hours", context=context)
    return sup_h, sen_h


def _read_csv_bom(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        headers = [h.strip() for h in (reader.fieldnames or [])]
        rows: list[dict[str, str]] = []
        for raw_row in reader:
            cleaned = {
                (k.strip() if k is not None else ""): (v.strip() if v is not None else "")
                for k, v in raw_row.items()
            }
            rows.append(cleaned)
    return headers, rows


def validate_policy_answers(
    required_fields: tuple[str, ...] | list[str],
    field_defs: dict[str, FieldDefinition],
    answers: dict[str, Any] | None,
) -> list[str]:
    """Validate structured policy intake answers against active `fields.csv` rules."""
    errors: list[str] = []
    provided = answers if isinstance(answers, dict) else {}
    for fid in required_fields:
        defn = field_defs.get(fid)
        if defn is None:
            errors.append(f"Unknown required field '{fid}'.")
            continue
        if fid not in provided or provided[fid] is None:
            errors.append(f"Missing required field '{fid}'.")
            continue
        val = provided[fid]
        if defn.field_type == "text":
            if not isinstance(val, str) or not val.strip():
                errors.append(f"Field '{fid}' must be a non-empty string.")
        elif defn.field_type == "boolean":
            if not isinstance(val, bool):
                errors.append(f"Field '{fid}' must be a boolean.")
        elif defn.field_type == "integer":
            if isinstance(val, bool) or not isinstance(val, int):
                errors.append(f"Field '{fid}' must be a whole integer.")
                continue
            m = _INT_RANGE_RE.match(defn.constraint_spec.strip())
            if m:
                lo, hi = int(m.group(1)), int(m.group(2))
                if val < lo or val > hi:
                    errors.append(f"Field '{fid}' must be between {lo} and {hi} (got {val}).")
        elif defn.field_type == "enum":
            choices = [c.strip() for c in defn.constraint_spec.split("|") if c.strip()]
            if not isinstance(val, str) or val not in choices:
                errors.append(
                    f"Field '{fid}' must be one of [{', '.join(choices)}] (got {val!r})."
                )
    return errors


def validate_policy_snapshot_dir(
    snapshot_dir: Path,
    *,
    version_tag: str | None = None,
    dry_run: bool = True,
) -> ValidatedPolicySnapshot:
    """Parse and strictly validate all four policy CSV files in `snapshot_dir`."""
    resolved_dir = snapshot_dir.resolve()
    tag = (version_tag or resolved_dir.name).strip()
    report = PolicySnapshotValidationReport(
        version_tag=tag,
        source_dir=str(resolved_dir),
        dry_run=dry_run,
    )
    errors = report.errors

    for fname in EXPECTED_FILENAMES:
        if not (resolved_dir / fname).is_file():
            errors.append(f"Missing required policy file '{fname}' in {resolved_dir}.")
    if errors:
        return ValidatedPolicySnapshot(report, (), (), (), (), {})

    file_shas: dict[str, str] = {
        fname: hashlib.sha256((resolved_dir / fname).read_bytes()).hexdigest()
        for fname in EXPECTED_FILENAMES
    }
    combined = "|".join(f"{k}:{file_shas[k]}" for k in EXPECTED_FILENAMES)
    report.manifest_sha256 = hashlib.sha256(combined.encode("utf-8")).hexdigest()

    # 1. department_directory.csv
    dept_headers, dept_rows = _read_csv_bom(resolved_dir / "department_directory.csv")
    req_dept_cols = {
        "department_id",
        "department_name",
        "service_scope",
        "jurisdiction_type",
        "jurisdiction_mapping",
        "contact_email_demo",
        "contact_channel",
        "mock_webhook_id",
        "is_real_contact",
        "notes",
    }
    if not req_dept_cols.issubset(set(dept_headers)):
        errors.append(
            f"department_directory.csv missing columns: {sorted(req_dept_cols - set(dept_headers))}"
        )
    parsed_depts: list[dict[str, Any]] = []
    dept_talukas_by_id: dict[str, set[str]] = {}
    seen_dept_ids: set[str] = set()
    for idx, row in enumerate(dept_rows, start=2):
        ctx = f"department_directory.csv row {idx}"
        did = row.get("department_id", "").upper()
        dname = row.get("department_name", "")
        if not did or not dname:
            errors.append(f"{ctx}: empty department_id or department_name")
            continue
        if did in seen_dept_ids:
            errors.append(f"{ctx}: duplicate department_id '{did}'")
            continue
        seen_dept_ids.add(did)
        try:
            is_real = _parse_bool_strict(
                row.get("is_real_contact"), field_name="is_real_contact", context=ctx
            )
        except ValueError as exc:
            errors.append(str(exc))
            continue
        talukas = parse_jurisdiction_mapping(row.get("jurisdiction_mapping", ""))
        if not talukas:
            errors.append(f"{ctx} ({did}): empty jurisdiction_mapping")
            continue
        dept_talukas_by_id[did] = {t.lower() for t in talukas}
        parsed_depts.append(
            {
                "department_id": did,
                "department_name": dname,
                "service_scope": row.get("service_scope", ""),
                "jurisdiction_type": row.get("jurisdiction_type", ""),
                "talukas": talukas,
                "contact_email_demo": row.get("contact_email_demo", ""),
                "contact_channel": row.get("contact_channel", ""),
                "mock_webhook_id": row.get("mock_webhook_id", ""),
                "is_real_contact": is_real,
                "notes": row.get("notes", ""),
                "is_exempt_24x7": (
                    "24x7" in row.get("notes", "").lower()
                    or "critical" in row.get("notes", "").lower()
                ),
            }
        )
    report.department_count = len(parsed_depts)

    # 2. fields.csv
    field_headers, field_rows = _read_csv_bom(resolved_dir / "fields.csv")
    req_field_cols = {"field_id", "prompt", "type", "constraint"}
    if not req_field_cols.issubset(set(field_headers)):
        errors.append(
            f"fields.csv missing columns: {sorted(req_field_cols - set(field_headers))}"
        )
    parsed_fields: list[FieldDefinition] = []
    field_map: dict[str, FieldDefinition] = {}
    for idx, row in enumerate(field_rows, start=2):
        ctx = f"fields.csv row {idx}"
        fid = row.get("field_id", "")
        prompt = row.get("prompt", "")
        ftype = row.get("type", "")
        cspec = row.get("constraint", "")
        if not fid or not prompt:
            errors.append(f"{ctx}: empty field_id or prompt")
            continue
        if fid in field_map:
            errors.append(f"{ctx}: duplicate field_id '{fid}'")
            continue
        if ftype not in ALLOWED_FIELD_TYPES:
            errors.append(f"{ctx} ({fid}): invalid field type '{ftype}'")
            continue
        if ftype == "integer":
            m = _INT_RANGE_RE.match(cspec)
            if not m or int(m.group(1)) > int(m.group(2)):
                errors.append(f"{ctx} ({fid}): invalid integer constraint '{cspec}'")
                continue
        elif ftype == "enum":
            choices = [c.strip() for c in cspec.split("|") if c.strip()]
            if len(choices) < 2:
                errors.append(f"{ctx} ({fid}): enum constraint must define >= 2 choices")
                continue
        fdef = FieldDefinition(field_id=fid, prompt=prompt, field_type=ftype, constraint_spec=cspec)
        parsed_fields.append(fdef)
        field_map[fid] = fdef
    report.field_count = len(parsed_fields)

    # 3. grievance_category_master.csv
    cat_headers, cat_rows = _read_csv_bom(resolved_dir / "grievance_category_master.csv")
    req_cat_cols = {
        "category_id",
        "category",
        "subcategory",
        "responsible_department_id",
        "responsible_department",
        "default_assignee",
        "sla_days",
        "sensitive",
        "identity_hiding",
        "default_priority",
        "auto_resolution_allowed",
        "policy_note",
        "required_fields",
    }
    if not req_cat_cols.issubset(set(cat_headers)):
        errors.append(
            "grievance_category_master.csv missing columns: "
            f"{sorted(req_cat_cols - set(cat_headers))}"
        )
    has_evidence_mode = "evidence_mode" in cat_headers
    has_escalation_hours = "escalation_hours" in cat_headers

    parsed_cats: list[CategoryPolicyEntry] = []
    seen_cat_ids: set[str] = set()
    for idx, row in enumerate(cat_rows, start=2):
        ctx = f"grievance_category_master.csv row {idx}"
        cid = row.get("category_id", "").upper()
        cname = row.get("category", "")
        sub = row.get("subcategory", "")
        did = row.get("responsible_department_id", "").upper()
        dname = row.get("responsible_department", "")
        if not cid or not cname or not sub:
            errors.append(f"{ctx}: empty category_id, category, or subcategory")
            continue
        if cid in seen_cat_ids:
            errors.append(f"{ctx}: duplicate category_id '{cid}'")
            continue
        seen_cat_ids.add(cid)
        if did not in dept_talukas_by_id:
            errors.append(f"{ctx} ({cid}): unknown responsible_department_id '{did}'")
            continue
        try:
            sla_days = _parse_pos_int(row.get("sla_days"), field_name="sla_days", context=ctx)
            sensitive = _parse_bool_strict(
                row.get("sensitive"), field_name="sensitive", context=ctx
            )
            identity_hiding = _parse_bool_strict(
                row.get("identity_hiding"), field_name="identity_hiding", context=ctx
            )
            auto_allowed = _parse_bool_strict(
                row.get("auto_resolution_allowed"),
                field_name="auto_resolution_allowed",
                context=ctx,
            )
            sup_h, sen_h = (
                _parse_escalation_hours(row.get("escalation_hours"), context=ctx)
                if has_escalation_hours
                else (24, 12)
            )
        except ValueError as exc:
            errors.append(str(exc))
            continue

        prio = row.get("default_priority", "").upper()
        if prio not in ALLOWED_PRIORITIES:
            errors.append(f"{ctx} ({cid}): invalid default_priority '{prio}'")
            continue

        if (sensitive or identity_hiding) and auto_allowed:
            errors.append(
                f"{ctx} ({cid}): unsafe closure policy - protected category "
                f"(sensitive={sensitive}, identity_hiding={identity_hiding}) "
                "cannot allow auto_resolution_allowed=True"
            )
            continue

        req_field_tokens = tuple(
            tok.strip() for tok in row.get("required_fields", "").split("|") if tok.strip()
        )
        unknown_fields = [f for f in req_field_tokens if f not in field_map]
        if unknown_fields:
            errors.append(
                f"{ctx} ({cid}): required_fields references unknown field(s) {unknown_fields}"
            )
            continue

        ev_mode: str | None = None
        if has_evidence_mode:
            ev_raw = row.get("evidence_mode", "")
            if not ev_raw or ev_raw not in ALLOWED_EVIDENCE_MODES:
                errors.append(
                    f"{ctx} ({cid}): invalid evidence_mode '{ev_raw}' "
                    f"(expected one of {sorted(ALLOWED_EVIDENCE_MODES)})"
                )
                continue
            ev_mode = ev_raw

        parsed_cats.append(
            CategoryPolicyEntry(
                category_id=cid,
                category=cname,
                subcategory=sub,
                responsible_department_id=did,
                responsible_department=dname,
                default_assignee=row.get("default_assignee", ""),
                sla_days=sla_days,
                sensitive=sensitive,
                identity_hiding=identity_hiding,
                default_priority=prio,
                auto_resolution_allowed=auto_allowed,
                policy_note=row.get("policy_note", ""),
                required_fields=req_field_tokens,
                evidence_mode=ev_mode,
                escalation_supervisor_hours=sup_h,
                escalation_senior_hours=sen_h,
            )
        )
    report.category_count = len(parsed_cats)

    # 4. local_rules.csv
    lr_headers, lr_rows = _read_csv_bom(resolved_dir / "local_rules.csv")
    req_lr_cols = {"category_id", "taluka", "department_id", "sla_days", "require_review"}
    if not req_lr_cols.issubset(set(lr_headers)):
        errors.append(
            f"local_rules.csv missing columns: {sorted(req_lr_cols - set(lr_headers))}"
        )
    parsed_rules: list[LocalRuleEntry] = []
    seen_pairs: set[tuple[str, str]] = set()
    for idx, row in enumerate(lr_rows, start=2):
        ctx = f"local_rules.csv row {idx}"
        cid = row.get("category_id", "").upper()
        taluka = row.get("taluka", "")
        did = row.get("department_id", "").upper()
        if not cid or not taluka or not did:
            errors.append(f"{ctx}: empty category_id, taluka, or department_id")
            continue
        pair = (cid, taluka.lower())
        if pair in seen_pairs:
            errors.append(f"{ctx}: duplicate local rule for ({cid}, {taluka})")
            continue
        seen_pairs.add(pair)
        if cid not in seen_cat_ids:
            errors.append(f"{ctx}: unknown category_id '{cid}'")
            continue
        if did not in dept_talukas_by_id:
            errors.append(f"{ctx}: unknown department_id '{did}'")
            continue
        if taluka.lower() not in dept_talukas_by_id[did]:
            errors.append(f"{ctx}: taluka '{taluka}' is not mapped to department '{did}'")
            continue
        try:
            sla_days = _parse_pos_int(row.get("sla_days"), field_name="sla_days", context=ctx)
            req_rev = _parse_bool_strict(
                row.get("require_review"), field_name="require_review", context=ctx
            )
        except ValueError as exc:
            errors.append(str(exc))
            continue
        parsed_rules.append(
            LocalRuleEntry(
                category_id=cid,
                taluka=taluka,
                department_id=did,
                sla_days=sla_days,
                require_review=req_rev,
            )
        )
    report.local_rule_count = len(parsed_rules)

    return ValidatedPolicySnapshot(
        report=report,
        departments=tuple(parsed_depts),
        fields=tuple(parsed_fields),
        categories=tuple(parsed_cats),
        local_rules=tuple(parsed_rules),
        file_sha256s=file_shas,
    )


def apply_policy_snapshot(
    conn: psycopg.Connection[Any],
    snapshot: ValidatedPolicySnapshot,
    *,
    reevaluate_open_grievances: bool = True,
) -> dict[str, Any]:
    """Atomically apply a validated policy snapshot inside an open transaction."""
    if not snapshot.report.valid:
        raise ValueError(
            "Refusing to apply invalid policy snapshot: " + "; ".join(snapshot.report.errors)
        )

    ver = snapshot.report.version_tag
    dept_sha = snapshot.file_sha256s["department_directory.csv"]
    cat_sha = snapshot.file_sha256s["grievance_category_master.csv"]

    with conn.cursor() as cur:
        # 1. Upsert all departments (D001..D028)
        cur.executemany(
            """
            INSERT INTO app.departments (
                source_department_id,
                department_name,
                service_scope,
                jurisdiction_type,
                contact_email_demo,
                contact_channel_demo,
                mock_webhook_id,
                is_real_contact,
                notes,
                is_exempt_24x7,
                source_sha256,
                is_active,
                lifecycle_status
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true,'active')
            ON CONFLICT (source_department_id) DO UPDATE SET
                department_name = EXCLUDED.department_name,
                service_scope = EXCLUDED.service_scope,
                jurisdiction_type = EXCLUDED.jurisdiction_type,
                contact_email_demo = EXCLUDED.contact_email_demo,
                contact_channel_demo = EXCLUDED.contact_channel_demo,
                mock_webhook_id = EXCLUDED.mock_webhook_id,
                is_real_contact = EXCLUDED.is_real_contact,
                notes = EXCLUDED.notes,
                is_exempt_24x7 = EXCLUDED.is_exempt_24x7,
                source_sha256 = EXCLUDED.source_sha256,
                is_active = true,
                lifecycle_status = 'active',
                updated_at = now();
            """,
            [
                (
                    d["department_id"],
                    d["department_name"],
                    d["service_scope"],
                    d["jurisdiction_type"],
                    d["contact_email_demo"],
                    d["contact_channel"],
                    d["mock_webhook_id"],
                    d["is_real_contact"],
                    d["notes"],
                    d["is_exempt_24x7"],
                    dept_sha,
                )
                for d in snapshot.departments
            ],
        )

        # Ensure Nanded canonical TALUKA-* rows exist & link department_jurisdictions
        all_talukas = sorted(
            {t for d in snapshot.departments for t in d["talukas"]}
        )
        cur.executemany(
            """
            INSERT INTO app.jurisdictions (jurisdiction_code, name, jurisdiction_level)
            VALUES (%s, %s, 'TALUKA')
            ON CONFLICT (jurisdiction_code) DO NOTHING;
            """,
            [(_slugify_taluka(t), t) for t in all_talukas],
        )

        cur.execute("SELECT source_department_id, id, is_exempt_24x7 FROM app.departments;")
        dept_uuid_map: dict[str, uuid.UUID] = {}
        dept_exempt_map: dict[str, bool] = {}
        for code, did, exempt in cur.fetchall():
            dept_uuid_map[str(code)] = did
            dept_exempt_map[str(code)] = bool(exempt)

        cur.execute(
            """
            SELECT jurisdiction_code, id, name
            FROM app.jurisdictions
            WHERE jurisdiction_level = 'TALUKA' AND jurisdiction_code LIKE 'TALUKA-%';
            """
        )
        taluka_by_code: dict[str, uuid.UUID] = {}
        taluka_by_lower: dict[str, uuid.UUID] = {}
        for jcode, jid, jname in cur.fetchall():
            taluka_by_code[str(jcode)] = jid
            taluka_by_lower[str(jname).strip().lower()] = jid

        dj_pairs = []
        for d in snapshot.departments:
            duuid = dept_uuid_map[d["department_id"]]
            for t in d["talukas"]:
                j_id = taluka_by_code.get(_slugify_taluka(t)) or taluka_by_lower.get(t.lower())
                if j_id is not None:
                    dj_pairs.append((duuid, j_id))

        cur.executemany(
            """
            INSERT INTO app.department_jurisdictions (department_id, jurisdiction_id)
            VALUES (%s, %s)
            ON CONFLICT (department_id, jurisdiction_id) DO NOTHING;
            """,
            dj_pairs,
        )

        # 2. Upsert categories (C001..C040/C050/C060) with approved operational overrides
        effective_categories = tuple(
            apply_operational_category_override(c) for c in snapshot.categories
        )
        cur.executemany(
            """
            INSERT INTO app.category_master (
                category_id,
                category_name,
                subcategory,
                responsible_department_id,
                source_department_id,
                default_assignee_label,
                sla_days,
                sensitive,
                identity_hiding,
                default_priority,
                auto_resolution_allowed,
                policy_note,
                required_fields,
                evidence_mode,
                escalation_supervisor_hours,
                escalation_senior_hours,
                policy_version,
                source_sha256
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (category_id) DO UPDATE SET
                category_name = EXCLUDED.category_name,
                subcategory = EXCLUDED.subcategory,
                responsible_department_id = EXCLUDED.responsible_department_id,
                source_department_id = EXCLUDED.source_department_id,
                default_assignee_label = EXCLUDED.default_assignee_label,
                sla_days = EXCLUDED.sla_days,
                sensitive = EXCLUDED.sensitive,
                identity_hiding = EXCLUDED.identity_hiding,
                default_priority = EXCLUDED.default_priority,
                auto_resolution_allowed = EXCLUDED.auto_resolution_allowed,
                policy_note = EXCLUDED.policy_note,
                required_fields = EXCLUDED.required_fields,
                evidence_mode = EXCLUDED.evidence_mode,
                escalation_supervisor_hours = EXCLUDED.escalation_supervisor_hours,
                escalation_senior_hours = EXCLUDED.escalation_senior_hours,
                policy_version = EXCLUDED.policy_version,
                source_sha256 = EXCLUDED.source_sha256,
                updated_at = now();
            """,
            [
                (
                    c.category_id,
                    c.category,
                    c.subcategory,
                    dept_uuid_map[c.responsible_department_id],
                    c.responsible_department_id,
                    c.default_assignee,
                    c.sla_days,
                    c.sensitive,
                    c.identity_hiding,
                    c.default_priority,
                    c.auto_resolution_allowed,
                    c.policy_note,
                    list(c.required_fields),
                    c.evidence_mode,
                    c.escalation_supervisor_hours,
                    c.escalation_senior_hours,
                    ver,
                    cat_sha,
                )
                for c in effective_categories
            ],
        )

        # 3. Replace active intake field definitions & local rules atomically
        cur.execute("DELETE FROM app.policy_intake_fields;")
        cur.executemany(
            """
            INSERT INTO app.policy_intake_fields (
                field_id, prompt, field_type, constraint_spec, policy_version
            ) VALUES (%s, %s, %s, %s, %s);
            """,
            [
                (f.field_id, f.prompt, f.field_type, f.constraint_spec, ver)
                for f in snapshot.fields
            ],
        )

        cur.execute("DELETE FROM app.policy_local_rules;")
        cur.executemany(
            """
            INSERT INTO app.policy_local_rules (
                category_id,
                taluka_name,
                jurisdiction_id,
                department_id,
                source_department_id,
                sla_days,
                require_review,
                policy_version
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
            """,
            [
                (
                    r.category_id,
                    r.taluka,
                    taluka_by_code.get(_slugify_taluka(r.taluka))
                    or taluka_by_lower.get(r.taluka.lower()),
                    dept_uuid_map[r.department_id],
                    r.department_id,
                    r.sla_days,
                    r.require_review,
                    ver,
                )
                for r in snapshot.local_rules
            ],
        )

        # 4. Re-evaluate open non-terminal grievances if present
        re_eval = {"checked": 0, "updated": 0}
        if reevaluate_open_grievances:
            cat_by_id = {c.category_id: c for c in effective_categories}
            rule_by_pair = {(r.category_id, r.taluka.lower()): r for r in snapshot.local_rules}
            cur.execute(
                """
                SELECT
                    g.id,
                    g.category_id,
                    COALESCE(g.broad_taluka, j.name, '') AS taluka_name,
                    g.priority,
                    g.created_at,
                    g.is_sensitive,
                    g.identity_hiding,
                    g.department_id,
                    g.sla_due_at,
                    g.policy_version
                FROM app.grievances g
                LEFT JOIN app.jurisdictions j ON j.id = g.jurisdiction_id
                WHERE g.status NOT IN ('RESOLVED', 'CLOSED');
                """
            )
            open_rows = cur.fetchall()
            re_eval["checked"] = len(open_rows)
            for (
                gid,
                cid,
                tname,
                prio,
                created_at,
                g_sens,
                g_id_hide,
                old_dept,
                old_due,
                old_ver,
            ) in open_rows:
                c = cat_by_id.get(str(cid))
                if c is None:
                    continue
                lr = rule_by_pair.get((str(cid), str(tname).strip().lower()))
                eff_dept_code = lr.department_id if lr else c.responsible_department_id
                eff_dept_id = dept_uuid_map[eff_dept_code]
                eff_sla_days = lr.sla_days if lr else c.sla_days
                override = OPERATIONAL_CATEGORY_POLICY_OVERRIDES.get(str(cid))
                eff_sensitive = (
                    c.sensitive if override and "sensitive" in override else (bool(g_sens) or c.sensitive)
                )
                eff_id_hide = (
                    c.identity_hiding
                    if override and "identity_hiding" in override
                    else (bool(g_id_hide) or c.identity_hiding)
                )
                eff_auto = (
                    c.auto_resolution_allowed
                    and not eff_sensitive
                    and not eff_id_hide
                    and not (lr.require_review if lr else False)
                )
                eff_review = not eff_auto

                submitted_ts: datetime = created_at
                sla = compute_intake_sla(
                    conn,
                    department_id=eff_dept_id,
                    sla_days=eff_sla_days,
                    priority=str(prio or c.default_priority).upper(),
                    fallback_is_exempt_24x7=dept_exempt_map.get(eff_dept_code, False),
                    submitted_at=submitted_ts,
                )
                if (
                    eff_dept_id != old_dept
                    or sla.sla_due_at != old_due
                    or str(old_ver) != ver
                    or eff_sensitive != bool(g_sens)
                    or eff_id_hide != bool(g_id_hide)
                ):
                    cur.execute(
                        """
                        UPDATE app.grievances
                        SET department_id = %s,
                            sla_due_at = %s,
                            critical_ack_due_at = %s,
                            sla_calendar_version = %s,
                            is_sensitive = %s,
                            identity_hiding = %s,
                            auto_resolution_allowed = %s,
                            requires_human_review = %s,
                            evidence_mode = %s,
                            escalation_supervisor_hours = %s,
                            escalation_senior_hours = %s,
                            policy_version = %s,
                            updated_at = now()
                        WHERE id = %s;
                        """,
                        (
                            eff_dept_id,
                            sla.sla_due_at,
                            sla.critical_ack_due_at,
                            sla.calendar_version,
                            eff_sensitive,
                            eff_id_hide,
                            eff_auto,
                            eff_review,
                            c.evidence_mode,
                            c.escalation_supervisor_hours,
                            c.escalation_senior_hours,
                            ver,
                            gid,
                        ),
                    )
                    re_eval["updated"] += 1

        # 5. Record version snapshot log
        cur.execute("UPDATE app.policy_snapshots SET is_active = false WHERE is_active = true;")
        cur.execute(
            """
            INSERT INTO app.policy_snapshots (
                version_tag,
                is_active,
                source_dir,
                manifest_sha256,
                department_count,
                category_count,
                field_count,
                local_rule_count,
                validation_summary,
                re_evaluation_summary,
                activated_at
            ) VALUES (%s, true, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, now())
            ON CONFLICT (version_tag) DO UPDATE SET
                is_active = true,
                source_dir = EXCLUDED.source_dir,
                manifest_sha256 = EXCLUDED.manifest_sha256,
                department_count = EXCLUDED.department_count,
                category_count = EXCLUDED.category_count,
                field_count = EXCLUDED.field_count,
                local_rule_count = EXCLUDED.local_rule_count,
                validation_summary = EXCLUDED.validation_summary,
                re_evaluation_summary = EXCLUDED.re_evaluation_summary,
                activated_at = now();
            """,
            (
                ver,
                snapshot.report.source_dir,
                snapshot.report.manifest_sha256,
                snapshot.report.department_count,
                snapshot.report.category_count,
                snapshot.report.field_count,
                snapshot.report.local_rule_count,
                json.dumps(snapshot.report.to_dict()),
                json.dumps(re_eval),
            ),
        )

    # Invalidate cached Sahayak catalog/policy context immediately on activation.
    from app.features.ai_support.catalog_grounding import invalidate_catalog_cache

    invalidate_catalog_cache()

    return {
        "version_tag": ver,
        "manifest_sha256": snapshot.report.manifest_sha256,
        "department_count": snapshot.report.department_count,
        "category_count": snapshot.report.category_count,
        "field_count": snapshot.report.field_count,
        "local_rule_count": snapshot.report.local_rule_count,
        "department_jurisdiction_links": len(dj_pairs),
        "re_evaluation_summary": re_eval,
    }
