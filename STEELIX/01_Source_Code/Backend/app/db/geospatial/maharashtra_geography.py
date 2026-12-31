"""Statewide Maharashtra district, subdistrict/taluka, and ULB LGD registry (B02).

Loads official Maharashtra administrative data from data/geospatial/:
- 36 districts (maharashtra_districts_lgd.json)
- 355 subdistricts/talukas across 34 districts (maharashtra_subdistricts_lgd.json)
- 406 urban local bodies (maharashtra_ulbs_lgd.json)

Never silently picks the first match when a name exists in multiple districts
(e.g., 'Mumbai', 'Akola', 'Ashti', 'Kalamb', 'Karanja', 'Karjat', 'Khed', 'Malegaon').
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.paths import resolve_repo_root

_REPO_ROOT = resolve_repo_root()
_GEO_DIR = _REPO_ROOT / "data" / "geospatial"
_DISTRICTS_JSON = _GEO_DIR / "maharashtra_districts_lgd.json"
_SUBDISTRICTS_JSON = _GEO_DIR / "maharashtra_subdistricts_lgd.json"
_ULBS_JSON = _GEO_DIR / "maharashtra_ulbs_lgd.json"

# Conservative Maharashtra EPSG:4326 bounding envelope (for screening, not legal adjudication)
MAHARASHTRA_LAT_MIN = 15.6
MAHARASHTRA_LAT_MAX = 22.1
MAHARASHTRA_LON_MIN = 72.6
MAHARASHTRA_LON_MAX = 80.95

_OUTSIDE_STATE_TOKENS = (
    "delhi",
    "new delhi",
    "bengaluru",
    "bangalore",
    "hyderabad",
    "chennai",
    "kolkata",
    "ahmedabad",
    "surat",
    "bhopal",
    "indore",
    "jaipur",
    "lucknow",
    "patna",
    "goa",
    "panaji",
    "gujarat",
    "karnataka",
    "telangana",
    "madhya pradesh",
    "rajasthan",
    "uttar pradesh",
    "दिल्ली",
    "हैदराबाद",
    "बेंगलुरु",
    "गुजरात",
    "कर्नाटक",
)


@dataclass(frozen=True)
class MaharashtraDistrict:
    lgd_code: str
    code: str
    name: str
    local_name_mr: str
    local_name_hi: str
    aliases: tuple[str, ...]

    def all_match_terms(self) -> tuple[str, ...]:
        terms = [self.name, self.local_name_mr, self.local_name_hi, *self.aliases]
        return tuple(t for t in terms if t and t.strip())


@dataclass(frozen=True)
class MaharashtraSubdistrict:
    lgd_code: str
    code: str
    name: str
    parent_district_lgd_code: str
    parent_district_code: str
    parent_district_name: str
    census_2011_code: str
    aliases: tuple[str, ...]

    def all_match_terms(self) -> tuple[str, ...]:
        return tuple(t for t in (self.name, *self.aliases) if t and t.strip())


@dataclass(frozen=True)
class MaharashtraULB:
    lgd_code: str
    code: str
    name: str
    local_name_mr: str
    jurisdiction_level: str
    parent_district_lgd_code: str | None
    parent_district_lgd_codes: tuple[str, ...]


@lru_cache(maxsize=1)
def load_maharashtra_districts_dataset() -> dict[str, Any]:
    return json.loads(_DISTRICTS_JSON.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_maharashtra_districts() -> tuple[MaharashtraDistrict, ...]:
    raw = load_maharashtra_districts_dataset()
    return tuple(
        MaharashtraDistrict(
            lgd_code=str(d["lgd_code"]),
            code=str(d["code"]),
            name=str(d["name"]),
            local_name_mr=str(d.get("local_name_mr") or ""),
            local_name_hi=str(d.get("local_name_hi") or ""),
            aliases=tuple(str(a) for a in (d.get("aliases") or [])),
        )
        for d in raw.get("districts", [])
    )


@lru_cache(maxsize=1)
def load_maharashtra_subdistricts() -> tuple[MaharashtraSubdistrict, ...]:
    if not _SUBDISTRICTS_JSON.exists():
        return ()
    raw = json.loads(_SUBDISTRICTS_JSON.read_text(encoding="utf-8"))
    return tuple(
        MaharashtraSubdistrict(
            lgd_code=str(s["lgd_code"]),
            code=str(s["code"]),
            name=str(s["name"]),
            parent_district_lgd_code=str(s["parent_district_lgd_code"]),
            parent_district_code=str(s["parent_district_code"]),
            parent_district_name=str(s["parent_district_name"]),
            census_2011_code=str(s.get("census_2011_code") or ""),
            aliases=tuple(str(a) for a in (s.get("aliases") or [])),
        )
        for s in raw.get("subdistricts", [])
    )


@lru_cache(maxsize=1)
def load_maharashtra_ulbs() -> tuple[MaharashtraULB, ...]:
    if not _ULBS_JSON.exists():
        return ()
    raw = json.loads(_ULBS_JSON.read_text(encoding="utf-8"))
    return tuple(
        MaharashtraULB(
            lgd_code=str(u["lgd_code"]),
            code=str(u["code"]),
            name=str(u["name"]),
            local_name_mr=str(u.get("local_name_mr") or ""),
            jurisdiction_level=str(u["jurisdiction_level"]),
            parent_district_lgd_code=(
                str(u["parent_district_lgd_code"]) if u.get("parent_district_lgd_code") else None
            ),
            parent_district_lgd_codes=tuple(
                str(c) for c in (u.get("parent_district_lgd_codes") or [])
            ),
        )
        for u in raw.get("ulbs", [])
    )


def get_maharashtra_coverage_status() -> dict[str, Any]:
    raw = load_maharashtra_districts_dataset()
    status = dict(raw.get("metadata", {}).get("coverage_status", {}))
    status["loaded_districts"] = len(load_maharashtra_districts())
    status["loaded_subdistricts"] = len(load_maharashtra_subdistricts())
    status["loaded_ulbs"] = len(load_maharashtra_ulbs())
    return status


def validate_maharashtra_hierarchy() -> dict[str, Any]:
    """Validate parent-child integrity, duplicate talukas, and coverage across Maharashtra."""
    districts = load_maharashtra_districts()
    subdistricts = load_maharashtra_subdistricts()
    ulbs = load_maharashtra_ulbs()

    district_codes = {d.lgd_code for d in districts}
    orphan_subdistricts = [
        s.name for s in subdistricts if s.parent_district_lgd_code not in district_codes
    ]
    orphan_ulbs = [
        u.name
        for u in ulbs
        if u.parent_district_lgd_code is not None
        and u.parent_district_lgd_code not in district_codes
    ]
    districts_with_sub = {s.parent_district_lgd_code for s in subdistricts}
    districts_without_rural_talukas = sorted(
        f"{d.name} ({d.lgd_code})" for d in districts if d.lgd_code not in districts_with_sub
    )

    from collections import Counter

    name_counts = Counter(s.name.strip().lower() for s in subdistricts)
    duplicate_subdistrict_names = sorted(k for k, v in name_counts.items() if v > 1)
    ulb_counts = dict(Counter(u.jurisdiction_level for u in ulbs))

    return {
        "valid": not orphan_subdistricts and not orphan_ulbs and len(districts) == 36,
        "district_count": len(districts),
        "subdistrict_count": len(subdistricts),
        "districts_with_subdistricts": len(districts_with_sub),
        "districts_without_rural_talukas": districts_without_rural_talukas,
        "ulb_count": len(ulbs),
        "ulb_by_level": ulb_counts,
        "orphan_subdistricts": orphan_subdistricts,
        "orphan_ulbs": orphan_ulbs,
        "duplicate_subdistrict_names": duplicate_subdistrict_names,
    }


def is_coordinates_in_maharashtra_envelope(lat: float, lng: float) -> bool:
    """Return True if coordinates fall inside Maharashtra's EPSG:4326 bounding envelope."""
    return (
        MAHARASHTRA_LAT_MIN <= lat <= MAHARASHTRA_LAT_MAX
        and MAHARASHTRA_LON_MIN <= lng <= MAHARASHTRA_LON_MAX
    )


def resolve_maharashtra_districts(text: str) -> list[MaharashtraDistrict]:
    """Return all matching Maharashtra districts (supporting historical & Devanagari aliases)."""
    if not text or not text.strip():
        return []
    road_suffix_re = r"(?!\s+(?:road|street|rd|lane|chowk|colony|रोड|मार्ग))"
    hits: list[MaharashtraDistrict] = []
    seen_codes: set[str] = set()
    for district in load_maharashtra_districts():
        for term in sorted(district.all_match_terms(), key=len, reverse=True):
            is_ascii = term.isascii()
            pattern = (
                rf"(?:^|[\s,(]){re.escape(term)}{road_suffix_re}(?=$|[\s,.;:!?)])"
                if is_ascii
                else rf"(?:^|[\s,(]){re.escape(term)}(?=$|[\s,.;:!?)])"
            )
            if re.search(pattern, text, flags=re.IGNORECASE if is_ascii else 0):
                if district.code not in seen_codes:
                    seen_codes.add(district.code)
                    hits.append(district)
                break
    return hits


def resolve_maharashtra_subdistricts(
    text: str,
    *,
    district_lgd_code: str | None = None,
) -> list[MaharashtraSubdistrict]:
    """Return all matching Maharashtra subdistricts/talukas, optionally scoped by district.

    When a taluka name exists in multiple districts (e.g., 'Khed' in Pune & Ratnagiri),
    all matches are returned unless `district_lgd_code` disambiguates the request.
    """
    if not text or not text.strip():
        return []
    road_suffix_re = r"(?!\s+(?:road|street|rd|lane|chowk|nagar|colony|रोड|मार्ग|चौक|नगर|गल्ली))"
    pool = load_maharashtra_subdistricts()
    if district_lgd_code:
        pool = tuple(s for s in pool if s.parent_district_lgd_code == str(district_lgd_code))
    hits: list[MaharashtraSubdistrict] = []
    seen_codes: set[str] = set()
    for sub in pool:
        for term in sorted(sub.all_match_terms(), key=len, reverse=True):
            if len(term) < 3:
                continue
            pattern = rf"(?:^|[\s,(]){re.escape(term)}{road_suffix_re}(?=$|[\s,.;:!?)])"
            if re.search(pattern, text, flags=re.IGNORECASE if term.isascii() else 0):
                if sub.code not in seen_codes:
                    seen_codes.add(sub.code)
                    hits.append(sub)
                break
    return hits


def get_subdistricts_for_district(district_lgd_code: str) -> list[MaharashtraSubdistrict]:
    return [
        s
        for s in load_maharashtra_subdistricts()
        if s.parent_district_lgd_code == str(district_lgd_code)
    ]


def resolve_maharashtra_ulbs(
    text: str,
    *,
    district_lgd_code: str | None = None,
) -> list[MaharashtraULB]:
    """Return matching Urban Local Bodies (English or Marathi local names)."""
    if not text or not text.strip():
        return []
    pool = load_maharashtra_ulbs()
    if district_lgd_code:
        code = str(district_lgd_code)
        pool = tuple(u for u in pool if code in u.parent_district_lgd_codes)
    hits: list[MaharashtraULB] = []
    seen: set[str] = set()
    for ulb in pool:
        for term in (ulb.name, ulb.local_name_mr):
            if not term or len(term.strip()) < 3:
                continue
            is_ascii = term.isascii()
            pattern = rf"(?:^|[\s,(]){re.escape(term.strip())}(?=$|[\s,.;:!?)])"
            if re.search(pattern, text, flags=re.IGNORECASE if is_ascii else 0):
                if ulb.code not in seen:
                    seen.add(ulb.code)
                    hits.append(ulb)
                break
    return hits


def detect_outside_maharashtra_mention(text: str) -> str | None:
    """Detect explicit mentions of major cities/states outside Maharashtra coverage."""
    lower = (text or "").lower()
    for token in _OUTSIDE_STATE_TOKENS:
        if token.isascii():
            if re.search(rf"(?:^|[\s,(]){re.escape(token)}(?=$|[\s,.;:!?)])", lower):
                return token
        elif token in text:
            return token
    return None
