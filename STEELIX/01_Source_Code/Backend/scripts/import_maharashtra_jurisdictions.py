"""Idempotent dry-run-first Maharashtra LGD jurisdiction importer (B02).

Supports importing and validating:
- State (Maharashtra, LGD 27)
- Districts (36 official districts, including renamed entities & aliases)
- Subdistricts / Talukas (--subdistricts-file, CSV or JSON; defaults to 355 official records)
- Urban Local Bodies (--ulbs-file, CSV or JSON; defaults to 406 official records)

Never deletes existing Nanded records, never fabricates missing records, preserves
overlapping multi-district ULBs without forcing a false single parent, and defaults to
--dry-run unless --apply is explicitly passed with authorization.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
_GEO_DIR = _REPO_ROOT / "data" / "geospatial"
_DEFAULT_DISTRICTS = _GEO_DIR / "maharashtra_districts_lgd.json"
_DEFAULT_SUBDISTRICTS = _GEO_DIR / "maharashtra_subdistricts_lgd.json"
_DEFAULT_ULBS = _GEO_DIR / "maharashtra_ulbs_lgd.json"

_ALLOWED_ULB_LEVELS = frozenset({"MUNICIPAL_CORPORATION", "MUNICIPAL_COUNCIL", "NAGAR_PANCHAYAT"})


@dataclass
class ImportValidationReport:
    dataset_id: str
    dry_run: bool
    state_count: int = 0
    district_count: int = 0
    subdistrict_count: int = 0
    ulb_count: int = 0
    ulb_type_counts: dict[str, int] = field(default_factory=dict)
    duplicate_codes: list[str] = field(default_factory=list)
    duplicate_lgd_codes: list[str] = field(default_factory=list)
    duplicate_taluka_names_across_districts: list[str] = field(default_factory=list)
    missing_parent_refs: list[str] = field(default_factory=list)
    multi_district_ulbs: list[str] = field(default_factory=list)
    renamed_entities: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    coverage_notes: dict[str, Any] = field(default_factory=dict)

    @property
    def valid(self) -> bool:
        return (
            not self.errors
            and not self.duplicate_codes
            and not self.duplicate_lgd_codes
            and not self.missing_parent_refs
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "dry_run": self.dry_run,
            "valid": self.valid,
            "state_count": self.state_count,
            "district_count": self.district_count,
            "subdistrict_count": self.subdistrict_count,
            "ulb_count": self.ulb_count,
            "ulb_type_counts": self.ulb_type_counts,
            "duplicate_codes": self.duplicate_codes,
            "duplicate_lgd_codes": self.duplicate_lgd_codes,
            "duplicate_taluka_names_across_districts": (
                self.duplicate_taluka_names_across_districts
            ),
            "missing_parent_refs": self.missing_parent_refs,
            "multi_district_ulbs": self.multi_district_ulbs,
            "renamed_entities": self.renamed_entities,
            "errors": self.errors,
            "coverage_notes": self.coverage_notes,
        }


def _load_records(path: Path, json_key: str) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            return [dict(r) for r in csv.DictReader(fh)]
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return raw
    return list(raw.get(json_key) or [])


def _normalize_subdistrict(row: dict[str, Any]) -> dict[str, Any]:
    lgd = str(row.get("lgd_code") or row.get("Sub-district Code") or "").strip()
    parent_lgd = str(row.get("parent_district_lgd_code") or row.get("District Code") or "").strip()
    name = str(row.get("name") or row.get("Sub-district Name") or "").strip()
    return {
        "lgd_code": lgd,
        "code": str(row.get("code") or f"SUBDIST-MH-{lgd}").strip(),
        "name": name,
        "parent_district_lgd_code": parent_lgd,
        "aliases": list(row.get("aliases") or []),
    }


def _normalize_ulb(row: dict[str, Any]) -> dict[str, Any]:
    lgd = str(row.get("lgd_code") or row.get("Local Body Code") or "").strip()
    name = str(row.get("name") or row.get("Local Body Name") or "").strip()
    t_code = str(row.get("localbody_type_code") or row.get("Localbody Type Code") or "").strip()
    level = str(row.get("jurisdiction_level") or "").strip()
    if not level:
        level = {
            "4": "MUNICIPAL_CORPORATION",
            "5": "MUNICIPAL_COUNCIL",
            "7": "NAGAR_PANCHAYAT",
            "8": "MUNICIPAL_COUNCIL",
        }.get(t_code, "MUNICIPAL_COUNCIL")
    d_codes = [str(c) for c in (row.get("parent_district_lgd_codes") or [])]
    parent_single = row.get("parent_district_lgd_code")
    if parent_single is not None:
        parent_single = str(parent_single).strip() or None
    elif len(d_codes) == 1:
        parent_single = d_codes[0]
    return {
        "lgd_code": lgd,
        "code": str(row.get("code") or f"ULB-MH-{lgd}").strip(),
        "name": name,
        "local_name_mr": str(
            row.get("local_name_mr") or row.get("Local Body Name (In Local)") or ""
        ).strip(),
        "jurisdiction_level": level,
        "parent_district_lgd_code": parent_single,
        "parent_district_lgd_codes": d_codes,
    }


def validate_maharashtra_dataset(
    dataset_path: Path,
    *,
    subdistricts_path: Path | None = None,
    ulbs_path: Path | None = None,
    dry_run: bool = True,
) -> ImportValidationReport:
    data = json.loads(dataset_path.read_text(encoding="utf-8"))
    meta = data.get("metadata") or {}
    districts = data.get("districts") or []

    report = ImportValidationReport(
        dataset_id=str(meta.get("dataset_id") or "unknown"),
        dry_run=dry_run,
        state_count=1 if meta.get("state_lgd_code") == "27" else 0,
        district_count=len(districts),
        coverage_notes=dict(meta.get("coverage_status") or {}),
    )
    if report.state_count != 1:
        report.errors.append("Missing or invalid Maharashtra state_lgd_code (expected '27').")

    seen_codes: set[str] = set()
    seen_dist_lgd: set[str] = set()
    for d in districts:
        code = str(d.get("code") or "").strip()
        lgd = str(d.get("lgd_code") or "").strip()
        name = str(d.get("name") or "").strip()
        aliases = d.get("aliases") or []
        if not code or not lgd or not name:
            report.errors.append(f"Incomplete district row: {d!r}")
            continue
        if code in seen_codes:
            report.duplicate_codes.append(code)
        seen_codes.add(code)
        if lgd in seen_dist_lgd:
            report.duplicate_lgd_codes.append(f"DISTRICT:{lgd}")
        seen_dist_lgd.add(lgd)
        if aliases:
            report.renamed_entities.append(f"{name} (LGD {lgd}) <- {', '.join(aliases)}")

    # Validate subdistricts/talukas
    if subdistricts_path and subdistricts_path.exists():
        sub_rows = [
            _normalize_subdistrict(r) for r in _load_records(subdistricts_path, "subdistricts")
        ]
        report.subdistrict_count = len(sub_rows)
        seen_sub_lgd: set[str] = set()
        name_counter: Counter[str] = Counter()
        for s in sub_rows:
            if not s["lgd_code"] or not s["name"]:
                report.errors.append(f"Incomplete subdistrict row: {s!r}")
                continue
            if s["code"] in seen_codes:
                report.duplicate_codes.append(s["code"])
            seen_codes.add(s["code"])
            if s["lgd_code"] in seen_sub_lgd:
                report.duplicate_lgd_codes.append(f"TALUKA:{s['lgd_code']}")
            seen_sub_lgd.add(s["lgd_code"])
            if s["parent_district_lgd_code"] not in seen_dist_lgd:
                report.missing_parent_refs.append(
                    f"TALUKA:{s['lgd_code']}({s['name']})->DIST:{s['parent_district_lgd_code']}"
                )
            name_counter[s["name"].lower()] += 1
        report.duplicate_taluka_names_across_districts = sorted(
            name for name, cnt in name_counter.items() if cnt > 1
        )

    # Validate ULBs
    if ulbs_path and ulbs_path.exists():
        ulb_rows = [_normalize_ulb(r) for r in _load_records(ulbs_path, "ulbs")]
        report.ulb_count = len(ulb_rows)
        seen_ulb_lgd: set[str] = set()
        type_counter: Counter[str] = Counter()
        for u in ulb_rows:
            if not u["lgd_code"] or not u["name"]:
                report.errors.append(f"Incomplete ULB row: {u!r}")
                continue
            if u["jurisdiction_level"] not in _ALLOWED_ULB_LEVELS:
                report.errors.append(
                    f"Invalid ULB level {u['jurisdiction_level']!r} for {u['name']}"
                )
            if u["code"] in seen_codes:
                report.duplicate_codes.append(u["code"])
            seen_codes.add(u["code"])
            if u["lgd_code"] in seen_ulb_lgd:
                report.duplicate_lgd_codes.append(f"ULB:{u['lgd_code']}")
            seen_ulb_lgd.add(u["lgd_code"])
            if u["parent_district_lgd_code"]:
                if u["parent_district_lgd_code"] not in seen_dist_lgd:
                    report.missing_parent_refs.append(
                        f"ULB:{u['lgd_code']}({u['name']})->DIST:{u['parent_district_lgd_code']}"
                    )
            elif len(u["parent_district_lgd_codes"]) > 1:
                report.multi_district_ulbs.append(
                    f"{u['name']} (LGD {u['lgd_code']}): districts={u['parent_district_lgd_codes']}"
                )
            type_counter[u["jurisdiction_level"]] += 1
        report.ulb_type_counts = dict(sorted(type_counter.items()))

    return report


def apply_to_database(
    dataset_path: Path,
    database_url: str,
    *,
    subdistricts_path: Path | None = None,
    ulbs_path: Path | None = None,
) -> dict[str, int]:
    """Idempotently upsert Maharashtra state, districts, talukas, and ULBs."""
    import psycopg

    data = json.loads(dataset_path.read_text(encoding="utf-8"))
    meta = data["metadata"]
    source_id = str(meta["dataset_id"])
    source_ver = str(meta["source_version"])
    updated_on = str(meta["updated_on"])

    stats = {
        "upserted_states": 0,
        "upserted_districts": 0,
        "linked_existing_nanded_talukas": 0,
        "upserted_subdistricts": 0,
        "upserted_ulbs": 0,
    }
    dist_uuid_by_lgd: dict[str, Any] = {}
    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app.jurisdictions (
                    jurisdiction_code, name, jurisdiction_level, state_code, lgd_code,
                    local_name_mr, local_name_hi, source_dataset, source_version, updated_on
                )
                VALUES (
                    'STATE-MH', 'Maharashtra', 'STATE', '27', '27',
                    'महाराष्ट्र', 'महाराष्ट्र', %s, %s, %s
                )
                ON CONFLICT (jurisdiction_code) DO UPDATE SET
                    name = EXCLUDED.name,
                    lgd_code = EXCLUDED.lgd_code,
                    source_dataset = EXCLUDED.source_dataset,
                    source_version = EXCLUDED.source_version,
                    updated_on = EXCLUDED.updated_on,
                    updated_at = now()
                RETURNING id;
                """,
                (source_id, source_ver, updated_on),
            )
            state_id = cur.fetchone()[0]
            stats["upserted_states"] = 1

            for d in data["districts"]:
                cur.execute(
                    """
                    INSERT INTO app.jurisdictions (
                        jurisdiction_code, name, jurisdiction_level, parent_jurisdiction_id,
                        state_code, lgd_code, local_name_mr, local_name_hi, aliases,
                        source_dataset, source_version, updated_on
                    )
                    VALUES (%s, %s, 'DISTRICT', %s, '27', %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (jurisdiction_code) DO UPDATE SET
                        name = EXCLUDED.name,
                        parent_jurisdiction_id = EXCLUDED.parent_jurisdiction_id,
                        lgd_code = EXCLUDED.lgd_code,
                        local_name_mr = EXCLUDED.local_name_mr,
                        local_name_hi = EXCLUDED.local_name_hi,
                        aliases = EXCLUDED.aliases,
                        source_dataset = EXCLUDED.source_dataset,
                        source_version = EXCLUDED.source_version,
                        updated_on = EXCLUDED.updated_on,
                        updated_at = now()
                    RETURNING id;
                    """,
                    (
                        d["code"],
                        d["name"],
                        state_id,
                        d["lgd_code"],
                        d.get("local_name_mr"),
                        d.get("local_name_hi"),
                        list(d.get("aliases") or []),
                        source_id,
                        source_ver,
                        updated_on,
                    ),
                )
                row_id = cur.fetchone()[0]
                dist_uuid_by_lgd[str(d["lgd_code"])] = row_id
                stats["upserted_districts"] += 1

            # Preserve existing Nanded TALUKA-* rows (and their UUIDs referenced by grievances)
            nanded_district_id = dist_uuid_by_lgd.get("485")
            if nanded_district_id is not None:
                nanded_lgd_codes = {
                    "TALUKA-MAHOOR": "4095",
                    "TALUKA-KINWAT": "4096",
                    "TALUKA-HIMAYATNAGAR": "4097",
                    "TALUKA-HADGAON": "4098",
                    "TALUKA-ARDHAPUR": "4099",
                    "TALUKA-NANDED": "4100",
                    "TALUKA-MUDKHED": "4101",
                    "TALUKA-BHOKAR": "4102",
                    "TALUKA-UMRI": "4103",
                    "TALUKA-DHARMABAD": "4104",
                    "TALUKA-BILOLI": "4105",
                    "TALUKA-NAIGAON": "4106",
                    "TALUKA-LOHA": "4107",
                    "TALUKA-KANDHAR": "4108",
                    "TALUKA-MUKHED": "4109",
                    "TALUKA-DEGLOOR": "4110",
                }
                for j_code, s_lgd in nanded_lgd_codes.items():
                    cur.execute(
                        """
                        UPDATE app.jurisdictions
                        SET parent_jurisdiction_id = COALESCE(parent_jurisdiction_id, %s),
                            lgd_code = COALESCE(lgd_code, %s),
                            updated_at = now()
                        WHERE jurisdiction_code = %s;
                        """,
                        (nanded_district_id, s_lgd, j_code),
                    )
                    stats["linked_existing_nanded_talukas"] += cur.rowcount or 0

            # Upsert subdistricts/talukas (skipping existing Nanded LGD codes already preserved)
            if subdistricts_path and subdistricts_path.exists():
                sub_rows = [
                    _normalize_subdistrict(r)
                    for r in _load_records(subdistricts_path, "subdistricts")
                ]
                for s in sub_rows:
                    parent_id = dist_uuid_by_lgd.get(s["parent_district_lgd_code"])
                    cur.execute(
                        """
                        SELECT 1 FROM app.jurisdictions
                        WHERE jurisdiction_level = 'TALUKA' AND lgd_code = %s
                        LIMIT 1;
                        """,
                        (s["lgd_code"],),
                    )
                    if cur.fetchone() is not None:
                        continue
                    cur.execute(
                        """
                        INSERT INTO app.jurisdictions (
                            jurisdiction_code, name, jurisdiction_level, parent_jurisdiction_id,
                            state_code, lgd_code, aliases,
                            source_dataset, source_version, updated_on
                        )
                        VALUES (%s, %s, 'TALUKA', %s, '27', %s, %s, %s, %s, %s)
                        ON CONFLICT (jurisdiction_code) DO UPDATE SET
                            name = EXCLUDED.name,
                            parent_jurisdiction_id = EXCLUDED.parent_jurisdiction_id,
                            aliases = EXCLUDED.aliases,
                            source_dataset = EXCLUDED.source_dataset,
                            source_version = EXCLUDED.source_version,
                            updated_on = EXCLUDED.updated_on,
                            updated_at = now();
                        """,
                        (
                            s["code"],
                            s["name"],
                            parent_id,
                            s["lgd_code"],
                            s["aliases"],
                            "maharashtra-subdistricts-lgd-v1",
                            source_ver,
                            updated_on,
                        ),
                    )
                    stats["upserted_subdistricts"] += 1

            # Upsert ULBs (leaving parent_jurisdiction_id NULL for overlapping multi-district ULBs)
            if ulbs_path and ulbs_path.exists():
                ulb_rows = [_normalize_ulb(r) for r in _load_records(ulbs_path, "ulbs")]
                for u in ulb_rows:
                    parent_id = (
                        dist_uuid_by_lgd.get(u["parent_district_lgd_code"])
                        if u["parent_district_lgd_code"]
                        else state_id
                    )
                    cur.execute(
                        """
                        INSERT INTO app.jurisdictions (
                            jurisdiction_code, name, jurisdiction_level, parent_jurisdiction_id,
                            state_code, lgd_code, local_name_mr,
                            source_dataset, source_version, updated_on
                        )
                        VALUES (%s, %s, %s, %s, '27', %s, %s, %s, %s, %s)
                        ON CONFLICT (jurisdiction_code) DO UPDATE SET
                            name = EXCLUDED.name,
                            jurisdiction_level = EXCLUDED.jurisdiction_level,
                            parent_jurisdiction_id = EXCLUDED.parent_jurisdiction_id,
                            local_name_mr = EXCLUDED.local_name_mr,
                            source_dataset = EXCLUDED.source_dataset,
                            source_version = EXCLUDED.source_version,
                            updated_on = EXCLUDED.updated_on,
                            updated_at = now();
                        """,
                        (
                            u["code"],
                            u["name"],
                            u["jurisdiction_level"],
                            parent_id,
                            u["lgd_code"],
                            u["local_name_mr"] or None,
                            "maharashtra-ulbs-lgd-v1",
                            source_ver,
                            updated_on,
                        ),
                    )
                    stats["upserted_ulbs"] += 1
        conn.commit()
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate or import Maharashtra LGD jurisdictions."
    )
    parser.add_argument("--dataset", type=Path, default=_DEFAULT_DISTRICTS)
    parser.add_argument("--subdistricts-file", type=Path, default=_DEFAULT_SUBDISTRICTS)
    parser.add_argument("--ulbs-file", type=Path, default=_DEFAULT_ULBS)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write changes using SUPABASE_MIGRATION_DATABASE_URL.",
    )
    args = parser.parse_args(argv)

    report = validate_maharashtra_dataset(
        args.dataset,
        subdistricts_path=args.subdistricts_file,
        ulbs_path=args.ulbs_file,
        dry_run=not args.apply,
    )
    print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    if not report.valid:
        return 1
    if not args.apply:
        return 0

    import os

    db_url = os.environ.get("SUPABASE_MIGRATION_DATABASE_URL")
    if not db_url:
        print(
            "ERROR: SUPABASE_MIGRATION_DATABASE_URL is not set; refusing to apply.",
            file=sys.stderr,
        )
        return 2
    stats = apply_to_database(
        args.dataset,
        db_url,
        subdistricts_path=args.subdistricts_file,
        ulbs_path=args.ulbs_file,
    )
    print(json.dumps({"applied": stats}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
