"""Facts about an official notice, read from its text by fixed rules. No model is involved."""

from __future__ import annotations

import re
from datetime import date, datetime

from app.features.public_info.authority_ranking import contains_source_instructions
from app.features.public_info.schemas import (
    PolicyCandidateFacts,
    PolicyChangeKind,
    PolicySourceRecord,
)

MIN_READABLE_CHARS = 200

_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            "january jan जानेवारी जनवरी",
            "february feb फेब्रुवारी फरवरी",
            "march mar मार्च",
            "april apr एप्रिल अप्रैल",
            "may मे मई",
            "june jun जून",
            "july jul जुलै जुलाई",
            "august aug ऑगस्ट अगस्त",
            "september sept sep सप्टेंबर सितंबर",
            "october oct ऑक्टोबर अक्टूबर",
            "november nov नोव्हेंबर नवंबर",
            "december dec डिसेंबर दिसंबर",
        ),
        start=1,
    )
    for name in names.split()
}
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATE = (
    r"(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4}"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{_MONTH})\.?,?\s+\d{{4}}"
    rf"|(?:{_MONTH})\.?\s+\d{{1,2}},?\s+\d{{4}})"
)
_EFFECTIVE = re.compile(
    rf"(?:effective\s+(?:from|date)|with\s+effect\s+from|w\.?\s?e\.?\s?f\.?|comes?\s+into\s+force"
    rf"(?:\s+on)?|लागू|प्रभावी)[^\d\n]{{0,30}}?({_DATE})|({_DATE})\s*(?:पासून|से)\s*(?:लागू|प्रभावी)",
    re.IGNORECASE,
)
_PUBLISHED = re.compile(
    rf"(?:dated?|published(?:\s+on)?|issued(?:\s+on)?|publication\s+date|दिनांक|तारीख|प्रकाशित)"
    rf"\s*[:\-–]?\s*({_DATE})",
    re.IGNORECASE,
)
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def parse_date(text: str) -> date | None:
    parts = re.findall(r"\d+|[^\W\d_]+(?:[\u0900-\u097F]*)", text.lower())
    numbers = [int(p) for p in parts if p.isdigit()]
    month = next((_MONTHS[p] for p in re.findall(_MONTH, text.lower())), None)
    try:
        if month and len(numbers) == 2:
            return date(numbers[1], month, numbers[0])
        if len(numbers) == 3:
            first, second, third = numbers
            return date(first, second, third) if first > 31 else date(third, second, first)
    except ValueError:
        return None
    return None


def _first_date(pattern: re.Pattern[str], text: str) -> date | None:
    for match in pattern.finditer(text):
        found = parse_date(next(g for g in match.groups() if g))
        if found:
            return found
    return None


_PLACES = {"nanded": ("nanded", "नांदेड"), "maharashtra": ("maharashtra", "महाराष्ट्र")}


def candidate_facts(
    source: PolicySourceRecord,
    *,
    raw_text: str,
    normalized_text: str,
    document_hash: str,
    change_kind: PolicyChangeKind,
    low_ocr: bool,
    now: datetime,
) -> PolicyCandidateFacts:
    """Read facts by fixed rules. A date without a label is left out, never guessed."""
    text = normalized_text.translate(_DEVANAGARI_DIGITS)
    # An effective date is not a publication date, so it is removed before the second search.
    effective = _first_date(_EFFECTIVE, text)
    published = _first_date(_PUBLISHED, _EFFECTIVE.sub(" ", text))
    place = source.jurisdiction.lower().split(",")[0].strip()
    names_place = any(word in text.lower() for word in _PLACES.get(place, (place,)))

    blocking: list[str] = []
    warnings: list[str] = []
    if change_kind != "withdrawn":
        if published and published > now.date():
            blocking.append("The publication date is in the future.")
        if published is None:
            warnings.append("No publication date was found.")
        if effective is None:
            warnings.append("No effective date was found.")
        elif published and effective < published:
            warnings.append("The effective date is before the publication date.")
        if not names_place:
            warnings.append(f"The text does not name {source.jurisdiction}.")
        if low_ocr:
            warnings.append("The document looks scanned. Read the original.")
    if contains_source_instructions(raw_text):
        warnings.append("Text that reads like instructions to an AI was removed.")

    checks = [
        published is not None,
        effective is not None,
        names_place,
        len(normalized_text) >= MIN_READABLE_CHARS,
        not low_ocr,
    ]
    return PolicyCandidateFacts(
        change_kind=change_kind,
        title=source.name,
        issuing_authority=source.issuing_authority or source.name,
        publication_date=published,
        effective_date=effective,
        extract=normalized_text[:1500],
        document_hash=document_hash,
        confidence=0.0 if change_kind == "withdrawn" else round(sum(checks) / len(checks), 2),
        read_through=source.fetched_via or "direct",
        blocking_issues=blocking,
        warnings=warnings,
    )
