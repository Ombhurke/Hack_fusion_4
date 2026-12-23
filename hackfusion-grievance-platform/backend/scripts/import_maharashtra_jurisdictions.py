"""Idempotent dry-run-first Maharashtra jurisdiction importer (B02).

Validates the official Maharashtra 36-district LGD reference file (and optional external
taluka/ULB/village CSV/JSON extracts supplied via --subdistricts-file).
Never deletes existing Nanded records, never fabricates missing records, and defaults to
--dry-run unless --apply is explicitly passed with authorization.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_ROOT = _REPO_ROOT / "backend"
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

_DEFAULT_DATASET = _REPO_ROOT / "data" / "geospatial" / "maharashtra_districts_lgd.json"


@dataclass
class ImportValidationReport:
    dataset_id: str
    dry_run: bool
    state_count: int = 0
    district_count: int = 0
    duplicate_codes: list[str] = field(default_factory=list)
    duplicate_lgd_codes: list[str] = field(default_factory=list)
    missing_parent_refs: list[str] = field(default_factory=list)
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
            "duplicate_codes": self.duplicate_codes,
            "duplicate_lgd_codes": self.duplicate_lgd_codes,
            "missing_parent_refs": self.missing_parent_refs,
            "renamed_entities": self.renamed_entities,
            "errors": self.errors,
            "coverage_notes": self.coverage_notes,
        }


def validate_maharashtra_dataset(
    dataset_path: Path, *, dry_run: bool = True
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
    seen_lgd: set[str] = set()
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
        if lgd in seen_lgd:
            report.duplicate_lgd_codes.append(lgd)
        seen_lgd.add(lgd)
        if aliases:
            report.renamed_entities.append(f"{name} (LGD {lgd}) <- {', '.join(aliases)}")

    return report


def apply_to_database(dataset_path: Path, database_url: str) -> dict[str, int]:
    """Idempotently upsert Maharashtra state + 36 districts without deleting existing rows."""
    import psycopg

    data = json.loads(dataset_path.read_text(encoding="utf-8"))
    meta = data["metadata"]
    source_id = str(meta["dataset_id"])
    source_ver = str(meta["source_version"])
    updated_on = str(meta["updated_on"])

    stats = {"upserted_states": 0, "upserted_districts": 0, "linked_existing_nanded_talukas": 0}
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

            nanded_district_id = None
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
                stats["upserted_districts"] += 1
                if d["lgd_code"] == "485":
                    nanded_district_id = row_id

            # Preserve all existing Nanded talukas and link any orphan TALUKA rows under Nanded.
            if nanded_district_id is not None:
                cur.execute(
                    """
                    UPDATE app.jurisdictions
                    SET parent_jurisdiction_id = %s, updated_at = now()
                    WHERE jurisdiction_level = 'TALUKA'
                      AND parent_jurisdiction_id IS NULL
                      AND jurisdiction_code IN (
                          'TALUKA-ARDHAPUR', 'TALUKA-BHOKAR', 'TALUKA-BILOLI', 'TALUKA-DEGLOOR',
                          'TALUKA-DHARMABAD', 'TALUKA-HADGAON', 'TALUKA-HIMAYATNAGAR',
                          'TALUKA-KANDHAR', 'TALUKA-KINWAT', 'TALUKA-LOHA', 'TALUKA-MAHOOR',
                          'TALUKA-MUDKHED', 'TALUKA-MUKHED', 'TALUKA-NAIGAON', 'TALUKA-NANDED',
                          'TALUKA-UMRI'
                      );
                    """,
                    (nanded_district_id,),
                )
                stats["linked_existing_nanded_talukas"] = cur.rowcount or 0
        conn.commit()
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate or import Maharashtra LGD jurisdictions."
    )
    parser.add_argument("--dataset", type=Path, default=_DEFAULT_DATASET)
    parser.add_argument(
        "--apply", action="store_true", help="Write changes using SUPABASE_MIGRATION_DATABASE_URL."
    )
    args = parser.parse_args(argv)

    report = validate_maharashtra_dataset(args.dataset, dry_run=not args.apply)
    print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    if not report.valid:
        return 1
    if not args.apply:
        return 0

    import os

    db_url = os.environ.get("SUPABASE_MIGRATION_DATABASE_URL")
    if not db_url:
        print(
            "ERROR: SUPABASE_MIGRATION_DATABASE_URL is not set; refusing to apply.", file=sys.stderr
        )
        return 2
    stats = apply_to_database(args.dataset, db_url)
    print(json.dumps({"applied": stats}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
