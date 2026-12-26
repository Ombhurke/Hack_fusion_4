"""Privacy guardrails and mixed-language civic hazard cues for A03 investigation."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.features.department_ai.classification_service import sanitize_safe_summary
from app.features.public_info.privacy_query_builder import (
    _BOUNDARY_FORBIDDEN_RE,
    scrub_text_for_public_query,
)

# Multilingual hazard cues across English, Hindi, Marathi, and transliterated variants
_CRITICAL_HAZARD_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?i)\b(?:live\s+wire|electric\s+pole\s+fallen|fallen\s+electric\s+pole|"
            r"electrocution|sparking\s+transformer|transformer\s+fire|shock\s+hazard|"
            r"open\s+manhole|deep\s+sinkhole|bridge\s+collapse|building\s+collapse|"
            r"gas\s+leak|sewage\s+mixing\s+drinking\s+water)\b"
        ),
        "CRITICAL_LIFE_SAFETY_HAZARD",
    ),
    (
        re.compile(
            r"(?:वीज\s*पोल\s*पडला|विजेचा\s*खांब\s*पडला|जिवंत\s*तार|उघडी\s*वीज\s*तार|"
            r"बिजली\s*का\s*खंभा\s*गिरा|करंट\s*लग|स्पार्किंग|मॅनहोल\s*उघडे|गटार\s*ओव्हरफ्लो)"
        ),
        "CRITICAL_LIFE_SAFETY_HAZARD_DEVANAGARI",
    ),
    (
        re.compile(
            r"(?i)\b(?:vij\s*pole\s*padla|khamba\s*gira|live\s*taar|current\s*lag|"
            r"hospital\s+water\s+cut|school\s+road\s+flooded|ambulance\s+blocked)\b"
        ),
        "CRITICAL_ESSENTIAL_SERVICE_OR_TRANSLITERATED_HAZARD",
    ),
)

_HIGH_SEVERITY_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?i)\b(?:contaminated\s+water|dirty\s+drinking\s+water|flooding|"
            r"waterlogging|burst\s+pipe|main\s+Road\s+pothole|accident\s+spot|"
            r"overflowing\s+drain|no\s+water\s+supply)\b"
        ),
        "HIGH_SERVICE_DISRUPTION",
    ),
    (
        re.compile(
            r"(?:गढूळ\s*पाणी|दुर्गंधीयुक्त\s*पाणी|गंदा\s*पानी|खड्डा|गड्ढा|"
            r"पाईपलाईन\s*फुटली|पाणीपुरवठा\s*बंद|गटार\s*तुंबले)"
        ),
        "HIGH_SERVICE_DISRUPTION_DEVANAGARI",
    ),
    (
        re.compile(
            r"(?i)\b(?:khadda|gadda|ganda\s+pani|pani\s+band|nalla\s+overflow|"
            r"gatar\s+band|pipeline\s+footli)\b"
        ),
        "HIGH_SERVICE_DISRUPTION_TRANSLITERATED",
    ),
)

_SENSITIVE_CUE_RE = re.compile(
    r"(?i)\b(?:assault|harassment|extortion|whistleblower|threat|bribe|corruption)\b|"
    r"(?:धमकी|लाच|भ्रष्टाचार|छळ|उत्पीड़न)"
)

_RESIDUAL_GPS_OR_ID_RE = re.compile(
    r"(?:-?\d{1,2}\.\d{3,}\s*,\s*-?\d{1,3}\.\d{3,}|"
    r"\[(?:CASE_REF|PAN|IFSC|AADHAAR|APP_ID|GPS|ADDRESS|PERSON|BANK_ACCOUNT|REDACTED[^\]]*)\])",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class MultilingualSignalSummary:
    detected_signals: tuple[str, ...]
    severity_score: float
    urgent_hazard_detected: bool
    sensitive_cue_detected: bool


def extract_mixed_language_signals(
    *,
    title: str,
    description: str,
    is_urgent_flag: bool = False,
    is_sensitive_flag: bool = False,
) -> MultilingualSignalSummary:
    """Extract deterministic multilingual hazard cues from EN/HI/MR and mixed text."""
    combined = f"{title or ''} {description or ''}".strip()
    signals: list[str] = []
    score = 0.25

    for pattern, label in _CRITICAL_HAZARD_PATTERNS:
        if pattern.search(combined):
            signals.append(label)
            score = max(score, 0.92)

    for pattern, label in _HIGH_SEVERITY_PATTERNS:
        if pattern.search(combined):
            signals.append(label)
            score = max(score, 0.72)

    sensitive_detected = bool(is_sensitive_flag or _SENSITIVE_CUE_RE.search(combined))
    if sensitive_detected:
        signals.append("SENSITIVE_OR_PROTECTED_CASE")
        score = max(score, 0.85)

    urgent = bool(is_urgent_flag or any(s.startswith("CRITICAL_") for s in signals))
    if is_urgent_flag:
        signals.append("EXPLICIT_URGENT_FLAG")
        score = max(score, 0.95)

    return MultilingualSignalSummary(
        detected_signals=tuple(dict.fromkeys(signals)),
        severity_score=round(min(1.0, score), 3),
        urgent_hazard_detected=urgent,
        sensitive_cue_detected=sensitive_detected,
    )


def sanitize_external_investigation_query(
    *,
    category_id: str,
    department_code: str,
    broad_taluka: str | None,
    query_topic: str,
    is_sensitive: bool,
    identity_hiding: bool,
) -> str | None:
    """Construct a privacy-safe outward query for approved public info / SOP lookup.

    Returns None (blocking external lookup) whenever sensitive/identity-hiding flags are set.
    """
    if is_sensitive or identity_hiding:
        return None

    safe_topic = sanitize_safe_summary(query_topic, max_len=140)
    raw = f"{department_code} {category_id} {broad_taluka or 'Nanded'} {safe_topic}".strip()
    scrubbed, _count = scrub_text_for_public_query(raw)
    cleaned = _RESIDUAL_GPS_OR_ID_RE.sub("", scrubbed)
    cleaned = " ".join(cleaned.split()).strip()[:180]
    if not cleaned or _BOUNDARY_FORBIDDEN_RE.search(cleaned):
        return f"{department_code} {category_id} Nanded civic SOP"
    return cleaned
