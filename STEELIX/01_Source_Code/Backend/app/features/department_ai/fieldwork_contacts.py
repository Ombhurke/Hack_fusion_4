"""Pure, database-free helpers for fieldwork contact document parsing & reply classification.

Handles:
- Arbitrary-layout CSV (UTF-8-SIG / UTF-8 / cp1252, delimiter sniffing) and multi-sheet XLSX
  via Python stdlib (zipfile + xml.etree.ElementTree) with zip-bomb and XML entity guards.
- Multilingual EN / Marathi / Hindi column synonym recognition with confidence scoring.
- Formula-injection neutralization for safe CSV export/preview.
- Row validation, duplicate & conflict detection, and active-version diffing.
- Auto-reply / loop detection and field reply interpretation.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any
from xml.etree import ElementTree as ET

MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MiB (matches DB CHECK)
MAX_XLSX_UNCOMPRESSED_BYTES = 30 * 1024 * 1024
MAX_ROWS_PER_SHEET = 5000

CANONICAL_FIELDS: tuple[str, ...] = (
    "full_name",
    "email",
    "designation",
    "field_team",
    "responsibilities",
    "jurisdiction_label",
    "zone_or_ward",
)

_FIELD_SYNONYMS: dict[str, tuple[str, ...]] = {
    "full_name": (
        "full name",
        "fullname",
        "contact name",
        "name",
        "officer name",
        "officer",
        "engineer",
        "person",
        "staff name",
        "incharge",
        "in charge",
        "नाव",
        "संपर्क नाव",
        "अधिकारी नाव",
        "अधिकारी",
        "अभियंता",
        "नाम",
        "संपर्क नाम",
        "कर्मचारी",
    ),
    "email": (
        "email",
        "e mail",
        "email address",
        "email id",
        "official email",
        "work email",
        "mail id",
        "mail",
        "contact email",
        "ईमेल",
        "इमेल",
        "मेल",
        "ई मेल",
        "आधिकारिक ईमेल",
    ),
    "designation": (
        "designation",
        "role",
        "title",
        "post",
        "position",
        "rank",
        "पदनाम",
        "पद",
        "हुद्दा",
        "भूमिका",
    ),
    "field_team": (
        "field team",
        "team",
        "unit",
        "group",
        "squad",
        "section",
        "branch",
        "wing",
        "cell",
        "pathak",
        "पथक",
        "टीम",
        "शाखा",
        "विभाग",
        "दल",
        "समूह",
    ),
    "responsibilities": (
        "responsibilities",
        "responsibility",
        "duties",
        "duty",
        "scope",
        "work",
        "work scope",
        "handles",
        "issue types",
        "categories",
        "function",
        "जबाबदारी",
        "कामे",
        "कार्यक्षेत्र",
        "जिम्मेदारी",
        "कार्य",
    ),
    "jurisdiction_label": (
        "jurisdiction",
        "taluka",
        "tehsil",
        "tahsil",
        "block",
        "district",
        "city",
        "town",
        "municipality",
        "ulb",
        "तालुका",
        "जिल्हा",
        "तहसील",
        "जिला",
        "शहर",
        "अधिकारक्षेत्र",
    ),
    "zone_or_ward": (
        "zone",
        "ward",
        "zone ward",
        "prabhag",
        "area",
        "locality",
        "sector",
        "circle",
        "division",
        "region",
        "प्रभाग",
        "झोन",
        "क्षेत्र",
        "परिसर",
        "वार्ड",
        "जोन",
        "इलाका",
    ),
}

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}$")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_COL_LETTERS_RE = re.compile(r"^([A-Z]+)")

_XLSX_NS = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_REL_NS = {"rel": "http://schemas.openxmlformats.org/package/2006/relationships"}


def neutralize_csv_cell(value: str | None) -> str:
    """Neutralize spreadsheet formula-injection payloads on output."""
    if not value:
        return ""
    s = str(value)
    if s[0] in _FORMULA_PREFIXES:
        return "'" + s
    return s


def normalize_header(raw: str) -> str:
    """Normalize multilingual header text for fuzzy matching without stripping Devanagari."""
    cleaned = re.sub(r"[_\-/().,:;|\\]+", " ", (raw or "").strip().lower())
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned


def is_valid_email(raw: str | None) -> bool:
    if not raw:
        return False
    val = raw.strip().lower()
    if len(val) > 254 or ".." in val:
        return False
    return bool(_EMAIL_RE.match(val))


def suggest_column_mapping(headers: list[str]) -> tuple[dict[str, str], list[str]]:
    """Map arbitrary EN/MR/HI column headers to canonical fields.

    Returns `(mapping_canonical_to_header, uncertain_notes)`.
    """
    mapping: dict[str, str] = {}
    used_headers: set[str] = set()
    uncertain: list[str] = []

    normalized_pairs = [(h, normalize_header(h)) for h in headers if (h or "").strip()]

    # Pass 1: exact synonym match
    for canon in CANONICAL_FIELDS:
        syns = _FIELD_SYNONYMS[canon]
        matches = [
            orig for orig, norm in normalized_pairs if orig not in used_headers and norm in syns
        ]
        if matches:
            mapping[canon] = matches[0]
            used_headers.add(matches[0])
            if len(matches) > 1:
                uncertain.append(
                    f"Multiple columns match '{canon}': {', '.join(matches)}; selected '{matches[0]}'."
                )

    # Pass 2: substring synonym match for remaining canonical fields
    for canon in CANONICAL_FIELDS:
        if canon in mapping:
            continue
        syns = _FIELD_SYNONYMS[canon]
        best: str | None = None
        best_len = 0
        for orig, norm in normalized_pairs:
            if orig in used_headers or not norm:
                continue
            for syn in syns:
                if syn in norm and len(syn) > best_len:
                    best = orig
                    best_len = len(syn)
        if best is not None:
            mapping[canon] = best
            used_headers.add(best)
            uncertain.append(f"Inferred '{canon}' from column '{best}' (please confirm).")

    if "email" not in mapping:
        uncertain.append("No email column was automatically identified — please map it explicitly.")
    return mapping, uncertain


@dataclass(frozen=True)
class ParsedSheet:
    name: str
    headers: list[str]
    rows: list[tuple[int, dict[str, str]]]  # (1-based source row number, {header: value})
    date1904: bool = False
    formula_cells: dict[int, set[str]] = field(default_factory=dict)


@dataclass
class ParsedContactCandidate:
    sheet_name: str
    row_number: int
    full_name: str | None
    email: str | None
    email_valid: bool
    designation: str | None
    field_team: str | None
    responsibilities: str | None
    jurisdiction_label: str | None
    zone_or_ward: str | None
    extra_attributes: dict[str, str] = field(default_factory=dict)
    validation_issues: list[str] = field(default_factory=list)


def _decode_csv_bytes(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _parse_csv(data: bytes, filename: str) -> list[ParsedSheet]:
    text = _decode_csv_bytes(data)
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    raw_rows = list(reader)
    if not raw_rows:
        return []

    # Skip leading completely blank lines and pick the first row with ≥ 2 non-empty cells (or first non-empty)
    header_idx = 0
    for idx, row in enumerate(raw_rows[:20]):
        non_empty = sum(1 for c in row if (c or "").strip())
        if non_empty >= 2:
            header_idx = idx
            break
        if non_empty == 1 and header_idx == 0:
            header_idx = idx

    raw_headers = [str(h or "").strip() for h in raw_rows[header_idx]]
    # Ensure unique, non-empty column labels
    headers: list[str] = []
    seen: dict[str, int] = {}
    for i, h in enumerate(raw_headers):
        label = h or f"column_{i + 1}"
        count = seen.get(label, 0)
        seen[label] = count + 1
        headers.append(f"{label}_{count + 1}" if count else label)

    parsed_rows: list[tuple[int, dict[str, str]]] = []
    for offset, row in enumerate(raw_rows[header_idx + 1 :], start=header_idx + 2):
        if len(parsed_rows) >= MAX_ROWS_PER_SHEET:
            break
        if not any((c or "").strip() for c in row):
            continue
        row_dict = {
            headers[i]: (str(row[i]).strip() if i < len(row) and row[i] is not None else "")
            for i in range(len(headers))
        }
        parsed_rows.append((offset, row_dict))

    sheet_name = re.sub(r"\.[^.]+$", "", filename)[:60] or "Sheet1"
    return [ParsedSheet(name=sheet_name, headers=headers, rows=parsed_rows)]


def _col_ref_to_index(cell_ref: str) -> int:
    m = _COL_LETTERS_RE.match(cell_ref.upper())
    if not m:
        return 0
    idx = 0
    for ch in m.group(1):
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _safe_xml_from_bytes(xml_bytes: bytes) -> ET.Element:
    head = xml_bytes[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in head:
        raise ValueError("Unsafe XML entity declaration rejected in XLSX archive.")
    return ET.fromstring(xml_bytes)


def _parse_xlsx(data: bytes) -> list[ParsedSheet]:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid XLSX file archive.") from exc

    with zf:
        total_uncompressed = sum(info.file_size for info in zf.infolist())
        if total_uncompressed > MAX_XLSX_UNCOMPRESSED_BYTES:
            raise ValueError("XLSX uncompressed size exceeds safety limit.")
        names = set(zf.namelist())
        if "xl/workbook.xml" not in names:
            raise ValueError("XLSX missing xl/workbook.xml.")

        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = _safe_xml_from_bytes(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.findall("main:si", _XLSX_NS):
                parts = [t.text or "" for t in si.iterfind(".//main:t", _XLSX_NS)]
                shared_strings.append("".join(parts))

        rid_to_target: dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names:
            rels_root = _safe_xml_from_bytes(zf.read("xl/_rels/workbook.xml.rels"))
            for rel in rels_root.findall("rel:Relationship", _REL_NS):
                rid = rel.attrib.get("Id", "")
                target = rel.attrib.get("Target", "").lstrip("/")
                if target and not target.startswith("xl/"):
                    target = f"xl/{target}"
                rid_to_target[rid] = target

        wb_root = _safe_xml_from_bytes(zf.read("xl/workbook.xml"))
        wb_pr = wb_root.find(".//main:workbookPr", _XLSX_NS)
        is_date1904 = bool(
            wb_pr is not None and wb_pr.attrib.get("date1904", "").lower() in {"1", "true"}
        )
        sheets_out: list[ParsedSheet] = []
        for idx, sh in enumerate(wb_root.findall(".//main:sheets/main:sheet", _XLSX_NS), start=1):
            sh_name = (sh.attrib.get("name") or f"Sheet{idx}").strip()
            rid = sh.attrib.get(
                "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id", ""
            )
            target = rid_to_target.get(rid) or f"xl/worksheets/sheet{idx}.xml"
            if target not in names:
                continue
            ws_root = _safe_xml_from_bytes(zf.read(target))
            row_tuples: list[tuple[int, dict[int, str]]] = []
            row_formula_cols: dict[int, set[int]] = {}
            max_col = 0
            for row_el in ws_root.findall(".//main:sheetData/main:row", _XLSX_NS):
                row_num = int(row_el.attrib.get("r", len(row_tuples) + 1))
                cells: dict[int, str] = {}
                for c_el in row_el.findall("main:c", _XLSX_NS):
                    c_ref = c_el.attrib.get("r", "")
                    col_i = _col_ref_to_index(c_ref) if c_ref else len(cells)
                    c_type = c_el.attrib.get("t", "")
                    if c_el.find("main:f", _XLSX_NS) is not None:
                        row_formula_cols.setdefault(row_num, set()).add(col_i)
                    val = ""
                    if c_type == "inlineStr":
                        val = "".join(t.text or "" for t in c_el.iterfind(".//main:t", _XLSX_NS))
                    else:
                        v_el = c_el.find("main:v", _XLSX_NS)
                        raw_v = v_el.text if v_el is not None and v_el.text is not None else ""
                        if c_type == "s" and raw_v.isdigit():
                            si_idx = int(raw_v)
                            val = (
                                shared_strings[si_idx] if 0 <= si_idx < len(shared_strings) else ""
                            )
                        else:
                            val = raw_v
                    cells[col_i] = val.strip()
                    if col_i > max_col:
                        max_col = col_i
                if any(v for v in cells.values()):
                    row_tuples.append((row_num, cells))
                if len(row_tuples) > MAX_ROWS_PER_SHEET + 20:
                    break

            if not row_tuples:
                continue
            header_pos = 0
            for i, (_, cells) in enumerate(row_tuples[:15]):
                if sum(1 for v in cells.values() if v) >= 2:
                    header_pos = i
                    break
            header_row_map = row_tuples[header_pos][1]
            col_count = max(max_col + 1, max(header_row_map.keys(), default=0) + 1)
            headers: list[str] = []
            seen: dict[str, int] = {}
            for c_i in range(col_count):
                lbl = header_row_map.get(c_i) or f"column_{c_i + 1}"
                cnt = seen.get(lbl, 0)
                seen[lbl] = cnt + 1
                headers.append(f"{lbl}_{cnt + 1}" if cnt else lbl)

            parsed_rows: list[tuple[int, dict[str, str]]] = []
            formula_headers_by_row: dict[int, set[str]] = {}
            for row_num, cells in row_tuples[header_pos + 1 :]:
                if len(parsed_rows) >= MAX_ROWS_PER_SHEET:
                    break
                row_dict = {headers[c_i]: cells.get(c_i, "") for c_i in range(col_count)}
                if any(row_dict.values()):
                    parsed_rows.append((row_num, row_dict))
                    if row_num in row_formula_cols:
                        formula_headers_by_row[row_num] = {
                            headers[ci] for ci in row_formula_cols[row_num] if ci < len(headers)
                        }
            sheets_out.append(
                ParsedSheet(
                    name=sh_name,
                    headers=headers,
                    rows=parsed_rows,
                    date1904=is_date1904,
                    formula_cells=formula_headers_by_row,
                )
            )
        return sheets_out


def parse_contact_document(filename: str, data: bytes) -> tuple[str, str, list[ParsedSheet]]:
    """Parse CSV or XLSX bytes into sheets. Returns `(mime_type, sha256, sheets)`."""
    if not data:
        raise ValueError("Uploaded file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("Uploaded file exceeds the 15 MiB limit.")
    sha = hashlib.sha256(data).hexdigest()
    lower = (filename or "").lower()
    if lower.endswith(".xlsx") or data[:2] == b"PK":
        return (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            sha,
            _parse_xlsx(data),
        )
    if lower.endswith(".csv") or lower.endswith(".tsv") or lower.endswith(".txt"):
        return ("text/csv", sha, _parse_csv(data, filename))
    raise ValueError("Unsupported file format. Upload a .csv or .xlsx contact directory.")


def build_contact_candidates(
    sheets: list[ParsedSheet],
    *,
    mapping_override: dict[str, dict[str, str]] | None = None,
) -> tuple[list[ParsedContactCandidate], dict[str, Any]]:
    """Apply column mapping (auto + optional override) and validate rows across all sheets."""
    candidates: list[ParsedContactCandidate] = []
    sheet_summaries: list[dict[str, Any]] = []
    mapping_used: dict[str, Any] = {}
    email_occurrences: dict[str, list[ParsedContactCandidate]] = {}

    for sheet in sheets:
        auto_map, uncertain = suggest_column_mapping(sheet.headers)
        override = (
            (mapping_override or {}).get(sheet.name) or (mapping_override or {}).get("*") or {}
        )
        effective_map = dict(auto_map)
        for canon, col in override.items():
            if canon in CANONICAL_FIELDS:
                if col in sheet.headers:
                    effective_map[canon] = col
                elif col == "":
                    effective_map.pop(canon, None)

        mapped_headers = set(effective_map.values())
        mapping_used[sheet.name] = {
            "mapping": effective_map,
            "headers": sheet.headers,
            "uncertain": uncertain,
        }
        sheet_valid = 0
        sheet_invalid = 0

        for row_num, row_dict in sheet.rows:

            def _pick(
                canon_name: str, _rd: dict[str, str] = row_dict, _em: dict[str, str] = effective_map
            ) -> str | None:
                h = _em.get(canon_name)
                if not h:
                    return None
                v = (_rd.get(h) or "").strip()
                return v or None

            raw_email = _pick("email")
            clean_email = raw_email.lower() if raw_email else None
            valid_email = is_valid_email(clean_email)
            issues: list[str] = []
            if not clean_email:
                issues.append("missing_email")
            elif not valid_email:
                issues.append("invalid_email_format")

            full_name = _pick("full_name")
            if not full_name:
                issues.append("missing_name")

            extra = {
                k: neutralize_csv_cell(v)
                for k, v in row_dict.items()
                if k not in mapped_headers and v
            }
            cand = ParsedContactCandidate(
                sheet_name=sheet.name,
                row_number=row_num,
                full_name=neutralize_csv_cell(full_name) if full_name else None,
                email=clean_email,
                email_valid=valid_email,
                designation=neutralize_csv_cell(_pick("designation"))
                if _pick("designation")
                else None,
                field_team=neutralize_csv_cell(_pick("field_team"))
                if _pick("field_team")
                else None,
                responsibilities=(
                    neutralize_csv_cell(_pick("responsibilities"))
                    if _pick("responsibilities")
                    else None
                ),
                jurisdiction_label=(
                    neutralize_csv_cell(_pick("jurisdiction_label"))
                    if _pick("jurisdiction_label")
                    else None
                ),
                zone_or_ward=(
                    neutralize_csv_cell(_pick("zone_or_ward")) if _pick("zone_or_ward") else None
                ),
                extra_attributes=extra,
                validation_issues=issues,
            )
            candidates.append(cand)
            if valid_email:
                sheet_valid += 1
                assert clean_email is not None
                email_occurrences.setdefault(clean_email, []).append(cand)
            else:
                sheet_invalid += 1

        sheet_summaries.append(
            {
                "sheet_name": sheet.name,
                "row_count": len(sheet.rows),
                "valid_emails": sheet_valid,
                "invalid_rows": sheet_invalid,
                "headers": sheet.headers,
                "mapping": effective_map,
                "uncertain": uncertain,
            }
        )

    duplicate_count = 0
    conflict_count = 0
    for _email_addr, group in email_occurrences.items():
        if len(group) > 1:
            duplicate_count += len(group) - 1
            signatures = {
                (
                    (c.full_name or "").strip().lower(),
                    (c.field_team or "").strip().lower(),
                    (c.jurisdiction_label or "").strip().lower(),
                )
                for c in group
            }
            tag = "conflicting_duplicate_email" if len(signatures) > 1 else "duplicate_email"
            if len(signatures) > 1:
                conflict_count += 1
            for c in group:
                if tag not in c.validation_issues:
                    c.validation_issues.append(tag)

    stats = {
        "sheets": sheet_summaries,
        "mapping": mapping_used,
        "row_count": len(candidates),
        "valid_contact_count": sum(1 for c in candidates if c.email_valid),
        "invalid_row_count": sum(1 for c in candidates if not c.email_valid),
        "duplicate_count": duplicate_count,
        "conflict_count": conflict_count,
    }
    return candidates, stats


def compute_directory_diff(
    previous_active: list[dict[str, Any]],
    new_candidates: list[ParsedContactCandidate],
) -> dict[str, Any]:
    """Compute added/removed/changed/unchanged counts between active contacts and preview rows."""
    prev_by_email: dict[str, dict[str, Any]] = {}
    for row in previous_active:
        em = str(row.get("email") or "").strip().lower()
        if em:
            prev_by_email[em] = row

    new_by_email: dict[str, ParsedContactCandidate] = {}
    for c in new_candidates:
        if c.email_valid and c.email:
            new_by_email.setdefault(c.email, c)

    added = sorted(set(new_by_email) - set(prev_by_email))
    removed = sorted(set(prev_by_email) - set(new_by_email))
    changed: list[str] = []
    unchanged = 0
    for em in sorted(set(prev_by_email) & set(new_by_email)):
        p = prev_by_email[em]
        n = new_by_email[em]
        prev_sig = (
            (p.get("full_name") or "").strip().lower(),
            (p.get("designation") or "").strip().lower(),
            (p.get("field_team") or "").strip().lower(),
            (p.get("jurisdiction_label") or "").strip().lower(),
            (p.get("zone_or_ward") or "").strip().lower(),
        )
        new_sig = (
            (n.full_name or "").strip().lower(),
            (n.designation or "").strip().lower(),
            (n.field_team or "").strip().lower(),
            (n.jurisdiction_label or "").strip().lower(),
            (n.zone_or_ward or "").strip().lower(),
        )
        if prev_sig != new_sig:
            changed.append(em)
        else:
            unchanged += 1

    return {
        "added_count": len(added),
        "removed_count": len(removed),
        "changed_count": len(changed),
        "unchanged_count": unchanged,
        "added_sample": added[:15],
        "removed_sample": removed[:15],
        "changed_sample": changed[:15],
    }


def is_auto_reply_or_loop(
    *,
    sender_email: str,
    subject: str,
    body_text: str,
    auto_submitted_header: str | None = None,
    precedence_header: str | None = None,
    department_mailbox_email: str | None = None,
) -> bool:
    """Detect automated bounces, OOO responders, bulk mail, and self-sent loops."""
    sender = (sender_email or "").strip().lower()
    if department_mailbox_email and sender == department_mailbox_email.strip().lower():
        return True
    if any(tok in sender for tok in ("mailer-daemon@", "postmaster@", "noreply@", "no-reply@")):
        return True
    auto_hdr = (auto_submitted_header or "").strip().lower()
    if auto_hdr and auto_hdr != "no":
        return True
    prec = (precedence_header or "").strip().lower()
    if prec in {"bulk", "junk", "list", "auto_reply"}:
        return True
    low_subj = (subject or "").lower()
    if any(
        k in low_subj
        for k in ("out of office", "automatic reply", "auto-reply", "delivery status notification")
    ):
        return True
    low_body = (body_text or "")[:400].lower()
    if "this is an automated message" in low_body or "do not reply to this email" in low_body:
        return True
    return False


def extract_reply_eta_hint(body_text: str) -> str | None:
    """Extract a conservative, human-readable ETA/timeline hint from a reply body."""
    text = (body_text or "").strip()
    if not text:
        return None
    patterns = (
        r"\b(20\d{2}-\d{2}-\d{2})\b",
        r"\b(\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s*(?:20\d{2})?)\b",
        r"\b((?:by|within|in|before|eta[:\s]*)\s*(?:tomorrow|today|next\s+(?:day|week)|\d{1,2}\s+(?:hour|hr|day|week)s?))\b",
    )
    for pat in patterns:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            return m.group(1).strip()[:80]
    return None


def interpret_field_reply(
    *,
    subject: str,
    body_text: str,
    attachment_count: int = 0,
) -> tuple[str, str]:
    """Classify an authentic field team reply safely without ever closing the grievance."""
    text = f"{subject or ''} {body_text or ''}".lower()
    if any(
        k in text
        for k in (
            "wrong department",
            "wrong person",
            "not our area",
            "not our jurisdiction",
            "not assigned to me",
            "outside my scope",
            "please redirect",
            "cannot accept",
            "refuse",
            "declined",
            "आमच्या कार्यक्षेत्रात नाही",
            "चुकीचा विभाग",
            "गलत विभाग",
            "हमारे क्षेत्र में नहीं",
        )
    ):
        return (
            "refusal_or_wrong_person",
            "Contact indicated wrong person/department or declined the request; officer reassignment required.",
        )
    if any(
        k in text
        for k in (
            "unable to repair",
            "could not fix",
            "repair failed",
            "unsuccessful",
            "not possible",
            "cannot resolve",
            "पुनर्स्थापित होऊ शकले नाही",
            "दुरुस्ती अयशस्वी",
            "मरम्मत नहीं हो पाई",
        )
    ):
        return (
            "unsuccessful_repair",
            "Field team reported the repair/action could not be completed.",
        )
    if any(
        k in text
        for k in (
            "partially completed",
            "partial completion",
            "partly fixed",
            "temporary fix",
            "temporarily restored",
            "half done",
            "remaining work",
            "अंशतः पूर्ण",
            "तात्पुरती दुरुस्ती",
            "आंशिक रूप से पूरा",
            "अस्थायी मरम्मत",
        )
    ):
        return (
            "partial_completion",
            "Field team reported partial or temporary work; remaining action and verification are still required.",
        )
    if any(
        k in text
        for k in (
            "completed",
            "repaired",
            "restored",
            "fixed",
            "resolved",
            "work done",
            "cleared",
            "पूर्ण झाले",
            "दुरुस्ती पूर्ण",
            "पूरा हो गया",
            "ठीक कर दिया",
        )
    ):
        if attachment_count == 0 and any(
            w in text for w in ("photo", "image", "proof", "evidence", "attached", "attachment")
        ):
            return (
                "missing_evidence",
                "Field team claimed completion mentioning evidence, but no attachment was received.",
            )
        return (
            "claimed_completion",
            "Field team reported completion; human officer verification is still required before closing.",
        )
    if any(
        k in text
        for k in (
            "need more info",
            "please clarify",
            "exact location",
            "landmark",
            "unable to locate",
            "which pole",
            "clarification",
            "अधिक माहिती",
            "स्पष्ट करा",
            "जानकारी चाहिए",
        )
    ):
        return (
            "clarification_requested",
            "Field team requested clarification or more location details before proceeding.",
        )
    if any(
        k in text
        for k in (
            "in progress",
            "on site",
            "dispatched",
            "team sent",
            "working on",
            "will complete",
            "scheduled",
            "सुरू आहे",
            "प्रगतीपथावर",
            "काम चालू है",
        )
    ):
        return "work_in_progress", "Field team confirmed work is scheduled or in progress."
    return "acknowledgment", "Field team acknowledged receipt of the request."


CONTRACTOR_22_FIELDS: tuple[str, ...] = (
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
    "valid_from",
    "valid_to",
    "status",
    "availability",
    "max_jobs",
    "active_jobs",
    "equipment",
    "owner_id",
    "authority_ref",
    "contact_version",
    "source_ref",
    "workload_as_of",
)


def parse_workbook_date(raw_value: str, *, date1904: bool = False) -> date:
    """Parse YYYY-MM-DD CSV string or Excel serial number using the workbook date system."""
    txt = (raw_value or "").strip()
    if not txt:
        raise ValueError("Missing required date value.")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", txt):
        return date.fromisoformat(txt)
    if re.fullmatch(r"\d+(?:\.\d+)?", txt):
        serial = int(float(txt))
        if date1904:
            return date(1904, 1, 1) + timedelta(days=serial)
        # Excel 1900 date system includes fictitious 1900-02-29 at serial 60.
        base = date(1899, 12, 31) if serial < 60 else date(1899, 12, 30)
        return base + timedelta(days=serial)
    raise ValueError(f"Unsupported date format '{txt}'; expected YYYY-MM-DD or Excel serial.")


def mask_email_for_display(email: str) -> str:
    """Mask contact mailbox outside dispatch views per A05.6."""
    cleaned = (email or "").strip()
    if "@" not in cleaned:
        return "***"
    local, domain = cleaned.split("@", 1)
    if len(local) <= 2:
        masked_local = local[:1] + "*" * max(1, len(local) - 1)
    else:
        masked_local = local[:2] + "*" * min(6, len(local) - 2)
    return f"{masked_local}@{domain}"
