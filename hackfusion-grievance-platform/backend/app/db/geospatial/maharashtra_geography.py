"""Statewide Maharashtra district/LGD reference loader and coverage checks (B02).

Loads official 36 Maharashtra district records (with historical aliases and Devanagari names)
from data/geospatial/maharashtra_districts_lgd.json without fabricating subdistrict/village data.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[4]
_DISTRICTS_JSON = _REPO_ROOT / "data" / "geospatial" / "maharashtra_districts_lgd.json"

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


def get_maharashtra_coverage_status() -> dict[str, Any]:
    raw = load_maharashtra_districts_dataset()
    return dict(raw.get("metadata", {}).get("coverage_status", {}))


def is_coordinates_in_maharashtra_envelope(lat: float, lng: float) -> bool:
    """Return True if coordinates fall inside Maharashtra's EPSG:4326 bounding envelope."""
    return (
        MAHARASHTRA_LAT_MIN <= lat <= MAHARASHTRA_LAT_MAX
        and MAHARASHTRA_LON_MIN <= lng <= MAHARASHTRA_LON_MAX
    )


def resolve_maharashtra_districts(text: str) -> list[MaharashtraDistrict]:
    """Return all matching Maharashtra districts (supporting historical & Devanagari aliases).

    Avoids picking the first option silently when multiple districts match (e.g., 'Mumbai'
    matches both Mumbai City and Mumbai Suburban so the caller can clarify!).
    """
    if not text or not text.strip():
        return []
    road_suffix_re = r"(?!\s+(?:road|street|rd|lane|chowk|colony|रोड|मार्ग))"
    hits: list[MaharashtraDistrict] = []
    seen_codes: set[str] = set()
    for district in load_maharashtra_districts():
        # Match longer terms first for specificity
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
