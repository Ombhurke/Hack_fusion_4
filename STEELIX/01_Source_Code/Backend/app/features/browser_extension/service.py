"""Extraction and field mapping for the browser extension.

Design invariants:
- Zero database writes.
- No upload is kept. The web framework may hold a large upload in a temporary file, which is
  deleted when the request ends.
- A document reaches an AI provider only when the person agreed to it for that upload.
- Zero logging of document contents, raw field values, or extracted PII.
- Mapping operates strictly on form schema metadata + vault KEY NAMES (never values).
"""

from __future__ import annotations

import base64
import io
import json
import re
from dataclasses import dataclass
from datetime import date, datetime

import httpx
from PIL import Image, ImageOps
from pypdf import PdfReader

from app.core.config import Settings
from app.features.ai_case.provider import CaseProviderAdapter, CaseProviderError
from app.features.browser_extension.schemas import (
    DocumentExtractionResponse,
    ExtractedField,
    FieldMapping,
    FormFieldSchema,
    MapFieldsRequest,
    MapFieldsResponse,
    MissingFieldInfo,
)
from app.services.evidence_validation import (
    EvidenceValidationError,
    detect_mime_by_signature,
    sanitize_display_filename,
    validate_pdf_structure,
)

MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
_UNSUPPORTED = "Unsupported file type. Upload a PDF, JPG, PNG, WebP or TXT file."
_EXTENSION_MIME = {
    "pdf": "application/pdf",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "txt": "text/plain",
}

SENSITIVE_KEYS = {
    "aadhaar_number",
    "pan_number",
    "bank_account",
    "ifsc_code",
    "passport_number",
    "voter_id",
    "driving_license",
    "ration_card_number",
}

CANONICAL_LABELS: dict[str, str] = {
    "full_name": "Full Name",
    "first_name": "First Name",
    "middle_name": "Middle Name",
    "last_name": "Last Name",
    "father_name": "Father's / Guardian's Name",
    "mother_name": "Mother's Name",
    "dob": "Date of Birth",
    "gender": "Gender",
    "email": "Email Address",
    "phone": "Mobile / Phone Number",
    "address": "Residential Address",
    "city": "City / Village",
    "taluka": "Taluka / Tehsil",
    "district": "District",
    "state": "State",
    "pincode": "PIN Code",
    "aadhaar_number": "Aadhaar Number",
    "pan_number": "PAN Number",
    "voter_id": "Voter ID (EPIC)",
    "passport_number": "Passport Number",
    "driving_license": "Driving License Number",
    "ration_card_number": "Ration Card Number",
    "bank_account": "Bank Account Number",
    "ifsc_code": "IFSC Code",
    "annual_income": "Annual Income",
    "caste_category": "Category / Caste",
    "occupation": "Occupation",
    "grievance_subject": "Grievance / Application Subject",
    "valid_until": "Valid Until",
    "reference_id": "Reference / Certificate Number",
}

# Multilingual (English, Hindi, Marathi) alias keywords for deterministic field mapping
KEY_ALIASES: dict[str, tuple[str, ...]] = {
    "full_name": (
        "full name",
        "fullname",
        "applicant name",
        "citizen name",
        "complainant name",
        "your name",
        "candidate name",
        "name of applicant",
        "पूर्ण नाव",
        "संपूर्ण नाव",
        "नाव",
        "अर्जदाराचे नाव",
        "पूरा नाम",
        "नाम",
        "आवेदक का नाम",
    ),
    "first_name": ("first name", "firstname", "given name", "पहिले नाव", "प्रथम नाम"),
    "middle_name": ("middle name", "middlename", "मधले नाव", "मध्य नाम"),
    "last_name": ("last name", "lastname", "surname", "family name", "आडनाव", "उपनाम"),
    "father_name": (
        "father name",
        "father's name",
        "guardian name",
        "वडिलांचे नाव",
        "पिता का नाम",
    ),
    "mother_name": ("mother name", "mother's name", "आईचे नाव", "माता का नाम"),
    "dob": (
        "date of birth",
        "dob",
        "birth date",
        "birthdate",
        "जन्मतारीख",
        "जन्म दिनांक",
        "जन्म तिथि",
        "जन्म तारीख",
    ),
    "gender": ("gender", "sex", "लिंग"),
    "email": (
        "email",
        "e-mail",
        "email address",
        "ईमेल",
        "ई-मेल",
    ),
    "phone": (
        "phone",
        "mobile",
        "contact number",
        "phone number",
        "mobile number",
        "whatsapp",
        "मोबाईल",
        "मोबाइल",
        "मोबाइल नंबर",
        "मोबाईल क्रमांक",
        "दूरध्वनी",
        "फोन",
    ),
    "address": (
        "address",
        "street",
        "residential address",
        "permanent address",
        "communication address",
        "correspondence address",
        "पत्ता",
        "रहिवासी पत्ता",
        "कायमचा पत्ता",
        "पता",
        "राहण्याचे ठिकाण",
    ),
    "city": ("city", "town", "village", "शहर", "गाव", "गांव", "नगर"),
    "taluka": ("taluka", "tehsil", "taluk", "block", "तालुका", "तहसील"),
    "district": ("district", "जिल्हा", "जिला"),
    "state": ("state", "province", "राज्य"),
    "pincode": ("pincode", "pin code", "postal code", "zip", "zip code", "पिनकोड", "पिन कोड"),
    "aadhaar_number": ("aadhaar", "aadhar", "uid", "uidai", "आधार", "आधार क्रमांक", "आधार संख्या"),
    "pan_number": (
        "pan",
        "pan number",
        "pan card",
        "permanent account number",
        "पॅन",
        "पॅन क्रमांक",
        "पैन",
    ),
    "voter_id": ("voter id", "epic", "election card", "मतदार", "मतदार ओळखपत्र"),
    "passport_number": ("passport", "पासपोर्ट"),
    "driving_license": ("driving license", "driving licence", "dl number", "वाहन परवाना"),
    "ration_card_number": ("ration card", "रेशन कार्ड", "राशन कार्ड", "रेशन कार्ड क्रमांक"),
    "bank_account": (
        "bank account",
        "account number",
        "a/c number",
        "बँक खाते",
        "बँक खाते क्रमांक",
        "खाता संख्या",
    ),
    "ifsc_code": ("ifsc", "ifsc code", "आयएफएससी", "आयएफएससी कोड"),
    "annual_income": ("annual income", "income", "उत्पन्न", "वार्षिक उत्पन्न", "वार्षिक आय"),
    "caste_category": (
        "caste",
        "category",
        "social category",
        "जात",
        "जातीचा प्रवर्ग",
        "जाति",
        "प्रवर्ग",
    ),
    "occupation": ("occupation", "profession", "व्यवसाय", "पेशा"),
    "grievance_subject": ("subject", "title", "complaint title", "विषय"),
    # Keep in step with FIELD_ALIASES in extension/matcher.js.
    "valid_until": ("valid until", "valid upto", "valid up to", "valid till", "date of expiry"),
    "reference_id": ("reference", "certificate no", "certificate number", "संदर्भ क्रमांक"),
}

RECOMMENDED_DOCUMENTS: dict[str, str] = {
    "full_name": "Aadhaar Card / PAN Card",
    "first_name": "Aadhaar Card / PAN Card",
    "middle_name": "Aadhaar Card / PAN Card",
    "last_name": "Aadhaar Card / PAN Card",
    "father_name": "Aadhaar Card / Birth Certificate",
    "mother_name": "Birth Certificate / School Leaving Certificate",
    "dob": "Aadhaar Card / Birth Certificate",
    "gender": "Aadhaar Card",
    "address": "Aadhaar Card / Address Proof",
    "city": "Aadhaar Card / Address Proof",
    "taluka": "Aadhaar Card / Domicile Certificate",
    "district": "Aadhaar Card / Domicile Certificate",
    "state": "Aadhaar Card / Domicile Certificate",
    "pincode": "Aadhaar Card / Address Proof",
    "aadhaar_number": "Aadhaar Card",
    "pan_number": "PAN Card",
    "voter_id": "Voter ID (EPIC)",
    "passport_number": "Passport",
    "driving_license": "Driving License",
    "ration_card_number": "Ration Card",
    "bank_account": "Bank Passbook / Cancelled Cheque",
    "ifsc_code": "Bank Passbook / Cancelled Cheque",
    "annual_income": "Income Certificate (उत्पन्न दाखला)",
    "caste_category": "Caste Certificate (जात प्रमाणपत्र)",
    "occupation": "Income Certificate / Employment ID",
    "reference_id": "Previous Acknowledgement / Certificate",
}

_SKIP_FIELD_TYPES = {"password", "file", "hidden", "submit", "button", "reset", "image"}
# Keep in step with SECRET_WORDS in extension/content.js.
_SECRET_WORDS = re.compile(
    r"\botp|otp\b|captcha|password|passwd|passcode|passphrase|\bpwd\b|\bcvv|\bcvc|"
    r"\b[mt]pin\b|\b(atm|upi|secret|security|login|transaction|card) ?pin\b|"
    r"\bone time (code|pin)\b|\b(verification|authentication|auth|security|login) ?code\b|"
    r"\bsecurity (question|answer|text)\b|\b2fa\b"
)
_SECRET_WORDS_INDIC = ("ओटीपी", "पासवर्ड", "कॅप्चा", "कैप्चा")


def is_secret_field(text: str) -> bool:
    """True for passwords, one-time codes, CAPTCHAs and PINs, also inside names like loginOtp."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    words = re.sub(r"[\W_]+", " ", words, flags=re.ASCII).lower()
    return bool(_SECRET_WORDS.search(words)) or any(word in text for word in _SECRET_WORDS_INDIC)


@dataclass(frozen=True)
class ValidatedDocument:
    content: bytes
    filename: str
    mime_type: str


def validate_document(
    raw: bytes, filename: str | None, declared_mime: str | None
) -> ValidatedDocument:
    """Accept a file only when its extension, declared type and real content all agree."""
    if not raw:
        raise EvidenceValidationError("The file is empty.")
    display, extension = sanitize_display_filename(
        filename, allowed_extensions=set(_EXTENSION_MIME), unsupported_message=_UNSUPPORTED
    )
    expected = _EXTENSION_MIME[extension]
    declared = (declared_mime or "").lower().split(";")[0].strip()
    if {"image/jpg": "image/jpeg"}.get(declared, declared) != expected:
        raise EvidenceValidationError("The file type does not match its name.")
    if expected == "text/plain":
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise EvidenceValidationError("The text file is not valid UTF-8 text.") from exc
        if re.search(r"[\x00-\x08\x0e-\x1f]", text):
            raise EvidenceValidationError("The text file contains binary data.")
        return ValidatedDocument(text.encode(), display, expected)
    if detect_mime_by_signature(raw) != expected:
        raise EvidenceValidationError("The file content does not match its name.")
    if expected == "application/pdf":
        validate_pdf_structure(raw)
        return ValidatedDocument(raw, display, expected)
    return ValidatedDocument(_clean_image(raw), display, "image/jpeg")


def _clean_image(raw: bytes) -> bytes:
    """Decode and re-encode, so location data and anything hidden after the pixels is dropped."""
    try:
        with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise EvidenceValidationError("The image has too many pixels.")
            image.draft("RGB", (3000, 3000))
            clean = ImageOps.exif_transpose(image).convert("RGB")
            clean.thumbnail((3000, 3000))
            clean.info.clear()
            out = io.BytesIO()
            clean.save(out, format="JPEG", quality=88)
            return out.getvalue()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        if isinstance(exc, EvidenceValidationError):
            raise
        raise EvidenceValidationError("The image is damaged or unreadable.") from exc


def _normalize_key(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", raw.strip().lower()).strip("_")
    return cleaned[:80] or "field"


def _is_sensitive_key(key: str) -> bool:
    k = key.lower()
    if k in SENSITIVE_KEYS:
        return True
    return any(
        token in k
        for token in ("aadhaar", "aadhar", "pan_number", "bank", "account", "ifsc", "passport")
    )


_DATE = (
    r"(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{4}|\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}(?:st|nd|rd|th)?[ \t\-]+[A-Za-z]{3,9}\.?,?[ \t\-]+\d{4})\b"
)
_EXPIRY_LABEL = (
    r"(?:\bvalid(?:ity)?\s*(?:until|up\s*to|till)|\bdate\s*of\s*expiry|\bexpiry\s*date"
    r"|\bexpires(?:\s*on)?|\bvalidity(?:\s*\([A-Za-z]+\))?|वैधता)"
)
# A second date beside the first means a row of columns, where the first may be the issue date.
_ALONE = rf"(?![ \t]*{_DATE.replace('(', '(?:', 1)})"
_EXPIRY_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE | re.MULTILINE)
    for pattern in (
        rf"{_EXPIRY_LABEL}[ \t]*[:\-]?[ \t]*{_DATE}{_ALONE}",
        rf"{_EXPIRY_LABEL}[ \t]*:?[ \t]*\n[ \t]*{_DATE}[ \t]*$",
        rf"\bvalid\s*from\s*{_DATE.replace('(', '(?:', 1)}\s*(?:to|till|until|up\s*to|-)\s*{_DATE}",
        rf"{_DATE}\s*(?:पर्यंत|तक)\s*(?:वैध|मान्य)",
    )
)
_EXPIRY_KEYS = {
    "valid_until",
    "valid_upto",
    "valid_up_to",
    "valid_till",
    "validity",
    "expiry",
    "expiry_date",
    "expiration_date",
    "date_of_expiry",
}


def _read_date(raw: str) -> date | None:
    # Devanagari digits become 0-9.
    raw = "".join(str(int(ch)) if ch.isdecimal() else ch for ch in raw)
    text = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", raw.strip(), flags=re.IGNORECASE)
    parts = [part for part in re.split(r"[/.,\-\s]+", text) if part]
    for pattern in ("%d %m %Y", "%Y %m %d", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(" ".join(parts), pattern).date()
        except ValueError:
            continue
    return None


def _find_expiry(text: str) -> date | None:
    """The latest clearly labelled expiry date, so a document is not called expired too early."""
    found = (_read_date(m.group(1)) for p in _EXPIRY_PATTERNS for m in p.finditer(text))
    return max((day for day in found if day), default=None)


def _tidy_ai_field(key: str, value: str) -> tuple[str, str]:
    """Give an expiry date from the AI one name and one format, or drop it when it is no date."""
    if key not in _EXPIRY_KEYS:
        return key, value
    day = _read_date(value)
    return "valid_until", day.strftime("%d/%m/%Y") if day else ""


def _detect_document_type(filename: str, text: str) -> str:
    haystack = f"{filename} {text[:800]}".lower()
    if "aadhaar" in haystack or "aadhar" in haystack or "uidai" in haystack:
        return "Aadhaar Card"
    if (
        "income tax" in haystack
        or "permanent account number" in haystack
        or re.search(r"\bpan\b", haystack)
    ):
        return "PAN Card"
    if "income certificate" in haystack or "उत्पन्न" in haystack:
        return "Income Certificate"
    if "caste" in haystack or "जात" in haystack:
        return "Caste Certificate"
    if "ration" in haystack or "रेशन" in haystack:
        return "Ration Card"
    if "voter" in haystack or "epic" in haystack:
        return "Voter ID"
    if "passport" in haystack:
        return "Passport"
    if "grievance" in haystack or "complaint" in haystack or "तक्रार" in haystack:
        return "Grievance Document"
    return "General Document"


def _extract_fields_deterministic(text: str, source_document: str) -> list[ExtractedField]:
    """Deterministic pattern + labeled-line extraction (works offline with zero LLM calls)."""
    found: dict[str, ExtractedField] = {}

    def put(key: str, value: str, confidence: float) -> None:
        cleaned = " ".join(value.strip().split())
        if not cleaned or len(cleaned) > 500:
            return
        if key in found and found[key].confidence >= confidence:
            return
        sensitive = _is_sensitive_key(key)
        found[key] = ExtractedField(
            key=key,
            label=CANONICAL_LABELS.get(key, key.replace("_", " ").title()),
            value=cleaned,
            confidence=round(min(max(confidence, 0.0), 1.0), 2),
            source_document=source_document,
            sensitive=sensitive,
            needs_review=confidence < 0.75 or sensitive,
        )

    # Strong pattern matches
    email_match = re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", text)
    if email_match:
        put("email", email_match.group(0), 0.96)

    phone_match = re.search(r"(?:\+91[\s-]?)?([6-9]\d{9})\b", text)
    if phone_match:
        put("phone", phone_match.group(1), 0.88)

    pan_match = re.search(r"\b([A-Z]{5}\d{4}[A-Z])\b", text)
    if pan_match:
        put("pan_number", pan_match.group(1), 0.95)

    aadhaar_match = re.search(r"\b(\d{4}\s?\d{4}\s?\d{4})\b", text)
    if aadhaar_match:
        digits = re.sub(r"\s+", "", aadhaar_match.group(1))
        if len(digits) == 12 and digits[0] not in ("0", "1"):
            put("aadhaar_number", f"{digits[:4]} {digits[4:8]} {digits[8:]}", 0.86)

    ifsc_match = re.search(r"\b([A-Z]{4}0[A-Z0-9]{6})\b", text)
    if ifsc_match:
        put("ifsc_code", ifsc_match.group(1), 0.93)

    dob_match = re.search(
        r"(?:DOB|Date\s+of\s+Birth|Birth\s*Date|जन्मतारीख|जन्म\s*तिथि)\s*[:\-]?\s*(\d{2}[/\-.]\d{2}[/\-.]\d{4}|\d{4}[/\-.]\d{2}[/\-.]\d{2})",
        text,
        re.IGNORECASE,
    )
    if dob_match:
        put("dob", dob_match.group(1), 0.92)

    expiry = _find_expiry(text)
    if expiry:
        put("valid_until", expiry.strftime("%d/%m/%Y"), 0.9)

    pin_match = re.search(
        r"(?:PIN|Pincode|Pin\s*Code|पिनकोड|पिन\s*कोड)\s*[:\-]?\s*(\d{6})\b", text, re.IGNORECASE
    )
    if not pin_match:
        pin_match = re.search(r"\b([1-9]\d{5})\b", text)
    if pin_match:
        put("pincode", pin_match.group(1), 0.82)

    gender_match = re.search(r"\b(Male|Female|Other|पुरुष|महिला|स्त्री)\b", text, re.IGNORECASE)
    if gender_match:
        raw_g = gender_match.group(1).lower()
        normalized_g = (
            "Male"
            if raw_g in ("male", "पुरुष")
            else "Female"
            if raw_g in ("female", "महिला", "स्त्री")
            else "Other"
        )
        put("gender", normalized_g, 0.84)

    # Labeled key: value lines (EN / HI / MR)
    line_patterns: list[tuple[str, str, float]] = [
        (
            "full_name",
            r"^(?:Full\s*Name|Name|Applicant\s*Name|Citizen\s*Name|पूर्ण\s*नाव|नाव|नाम|आवेदक\s*का\s*नाम)\s*[:\-]\s*(.+)$",
            0.9,
        ),
        (
            "father_name",
            r"^(?:Father(?:'s)?\s*Name|Guardian(?:'s)?\s*Name|S/O|D/O|W/O|वडिलांचे\s*नाव|पिता\s*का\s*नाम)\s*[:\-]\s*(.+)$",
            0.86,
        ),
        (
            "mother_name",
            r"^(?:Mother(?:'s)?\s*Name|आईचे\s*नाव|माता\s*का\s*नाम)\s*[:\-]\s*(.+)$",
            0.86,
        ),
        (
            "address",
            r"^(?:Address|Residential\s*Address|Permanent\s*Address|पत्ता|पता)\s*[:\-]\s*(.+)$",
            0.84,
        ),
        ("city", r"^(?:City|Village|Town|शहर|गाव|गांव)\s*[:\-]\s*(.+)$", 0.83),
        ("taluka", r"^(?:Taluka|Tehsil|Block|तालुका|तहसील)\s*[:\-]\s*(.+)$", 0.85),
        ("district", r"^(?:District|जिल्हा|जिला)\s*[:\-]\s*(.+)$", 0.87),
        ("state", r"^(?:State|राज्य)\s*[:\-]\s*(.+)$", 0.87),
        ("annual_income", r"^(?:Annual\s*Income|Income|उत्पन्न|वार्षिक\s*आय)\s*[:\-]\s*(.+)$", 0.85),
        ("caste_category", r"^(?:Caste|Category|जात|जाति|प्रवर्ग)\s*[:\-]\s*(.+)$", 0.84),
        ("occupation", r"^(?:Occupation|Profession|व्यवसाय|पेशा)\s*[:\-]\s*(.+)$", 0.83),
        (
            "bank_account",
            r"^(?:Bank\s*Account|Account\s*No\.?|Account\s*Number|A/C\s*No\.?|बँक\s*खाते)\s*[:\-]\s*([0-9X*\-\s]{6,24})$",
            0.86,
        ),
        ("voter_id", r"^(?:Voter\s*ID|EPIC(?:\s*No\.?)?)\s*[:\-]\s*([A-Z0-9]{6,16})$", 0.88),
        (
            "reference_id",
            r"^(?:Reference\s*(?:ID|No\.?)|Certificate\s*(?:ID|No\.?|Number)|Application\s*(?:ID|No\.?))\s*[:\-]\s*([A-Z0-9/\-]{4,32})$",
            0.82,
        ),
    ]
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or len(line) > 300:
            continue
        for key, pattern, conf in line_patterns:
            match = re.match(pattern, line, re.IGNORECASE)
            if match:
                put(key, match.group(1), conf)

    return list(found.values())


def _resolve_gemini_api_key(settings: Settings) -> str | None:
    if (
        settings.llm_provider.strip().lower() == "gemini"
        and settings.llm_api_key
        and settings.llm_api_key.strip()
    ):
        return settings.llm_api_key.strip()
    if settings.gemini_api_key and settings.gemini_api_key.strip():
        return settings.gemini_api_key.strip()
    return None


def _extract_with_gemini_vision(
    raw_bytes: bytes,
    mime_type: str,
    filename: str,
    settings: Settings,
) -> list[ExtractedField]:
    """Use Gemini multimodal API strictly in-memory for image OCR + structured extraction."""
    api_key = _resolve_gemini_api_key(settings)
    if not api_key:
        return []
    model = (settings.llm_model or "gemini-2.5-flash").strip()
    encoded = base64.b64encode(raw_bytes).decode("ascii")
    prompt = (
        "Extract factual form-fillable fields from this document image (English, Hindi, or Marathi). "
        "Return ONLY a JSON object with shape: "
        '{"fields": [{"key": "snake_case_key", "label": "Human Label", "value": "exact value", "confidence": 0.9}]}. '
        "Preferred keys: full_name, father_name, mother_name, dob, gender, email, phone, address, city, "
        "taluka, district, state, pincode, aadhaar_number, pan_number, voter_id, passport_number, "
        "driving_license, ration_card_number, bank_account, ifsc_code, annual_income, caste_category, occupation, reference_id, "
        "valid_until (the date this document itself expires, DD/MM/YYYY). "
        "Never guess or invent unreadable values."
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": mime_type, "data": encoded}},
                ]
            }
        ],
        "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"},
    }
    try:
        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            # A header keeps the key out of URLs, which proxies and error messages record.
            resp = client.post(url, headers={"x-goog-api-key": api_key}, json=payload)
            if resp.status_code >= 400:
                return []
            data = resp.json()
    except httpx.HTTPError, ValueError:
        return []

    candidates = data.get("candidates") or []
    if not candidates:
        return []
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(str(p.get("text", "")) for p in parts).strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return []

    items = parsed.get("fields") if isinstance(parsed, dict) else []
    if not isinstance(items, list):
        return []
    results: list[ExtractedField] = []
    for item in items[:50]:
        if not isinstance(item, dict):
            continue
        key = _normalize_key(str(item.get("key") or ""))
        value = str(item.get("value") or "").strip()
        key, value = _tidy_ai_field(key, value)
        if not key or not value or is_secret_field(key):
            continue
        conf = (
            float(item.get("confidence", 0.72))
            if isinstance(item.get("confidence"), (int, float))
            else 0.72
        )
        conf = max(0.0, min(1.0, conf))
        sensitive = _is_sensitive_key(key)
        results.append(
            ExtractedField(
                key=key,
                label=str(
                    item.get("label") or CANONICAL_LABELS.get(key, key.replace("_", " ").title())
                )[:120],
                value=value[:1000],
                confidence=round(conf, 2),
                source_document=filename,
                sensitive=sensitive,
                needs_review=conf < 0.78 or sensitive,
            )
        )
    return results


def _enrich_text_with_llm(
    text: str,
    filename: str,
    settings: Settings,
) -> list[ExtractedField]:
    """Optional LLM structured extraction over in-memory document text."""
    if not settings.llm_provider.strip():
        return []
    adapter = CaseProviderAdapter(settings)
    system_prompt = (
        "You extract structured form-fillable fields from a document (English, Hindi, or Marathi). "
        "Return ONLY valid JSON: "
        '{"fields": [{"key": "snake_case_key", "label": "Human Label", "value": "exact value", "confidence": 0.9}]}. '
        "Use the key valid_until for the date the document itself expires, as DD/MM/YYYY. "
        "Never fabricate missing fields."
    )
    try:
        res = adapter.complete_json(system_prompt=system_prompt, user_payload=text[:12000])
    except CaseProviderError:
        return []
    raw_fields = res.parsed.get("fields")
    if not isinstance(raw_fields, list):
        return []
    out: list[ExtractedField] = []
    for item in raw_fields[:50]:
        if not isinstance(item, dict):
            continue
        key = _normalize_key(str(item.get("key") or ""))
        value = str(item.get("value") or "").strip()
        key, value = _tidy_ai_field(key, value)
        if not key or not value or is_secret_field(key):
            continue
        conf = (
            float(item.get("confidence", 0.75))
            if isinstance(item.get("confidence"), (int, float))
            else 0.75
        )
        conf = max(0.0, min(1.0, conf))
        sensitive = _is_sensitive_key(key)
        out.append(
            ExtractedField(
                key=key,
                label=str(
                    item.get("label") or CANONICAL_LABELS.get(key, key.replace("_", " ").title())
                )[:120],
                value=value[:1000],
                confidence=round(conf, 2),
                source_document=filename,
                sensitive=sensitive,
                needs_review=conf < 0.78 or sensitive,
            )
        )
    return out


def extract_document_stateless(
    document: ValidatedDocument, settings: Settings, *, allow_ai: bool
) -> DocumentExtractionResponse:
    """Extract structured key-value fields. Nothing is written to the database."""
    safe_name = document.filename
    warnings: list[str] = []
    text = ""
    method = "deterministic"
    llm_fields: list[ExtractedField] = []

    if document.mime_type == "application/pdf":
        try:
            reader = PdfReader(io.BytesIO(document.content))
            text = "\n".join((page.extract_text() or "") for page in reader.pages[:15])
        except Exception:
            warnings.append(
                "The text in this PDF could not be read. If it is a scan, upload a clear photo."
            )
    elif document.mime_type == "text/plain":
        text = document.content.decode()
    elif not allow_ai:
        warnings.append(
            "Photos can only be read by the AI provider. Allow it for this upload, or add the "
            "fields yourself."
        )
    else:
        llm_fields = _extract_with_gemini_vision(
            document.content, document.mime_type, safe_name, settings
        )
        if llm_fields:
            method = "gemini_vision"
        else:
            warnings.append(
                "No field could be read from this photo. The AI provider may be unavailable. "
                "You can add the fields yourself."
            )

    if allow_ai and text.strip():
        llm_fields = _enrich_text_with_llm(text, safe_name, settings)
        if llm_fields:
            method = "text+llm" if document.mime_type == "text/plain" else "pdf_text+llm"

    merged: dict[str, ExtractedField] = {}
    for field in _extract_fields_deterministic(text, safe_name):
        merged[field.key] = field
    for field in llm_fields:
        if field.key not in merged or field.confidence > merged[field.key].confidence:
            merged[field.key] = field

    doc_type = _detect_document_type(safe_name, text)
    if not merged and not warnings:
        warnings.append(
            "No recognizable fields found in this document. You can add them manually in the Vault."
        )

    return DocumentExtractionResponse(
        source_document=safe_name,
        document_type=doc_type,
        extraction_method=method,
        zero_retention=True,
        stored_on_server=False,
        fields=list(merged.values()),
        warnings=warnings,
    )


def _should_skip_field(field: FormFieldSchema) -> bool:
    ftype = (field.field_type or "text").lower()
    if ftype in _SKIP_FIELD_TYPES:
        return True
    if (field.autocomplete or "").lower() == "one-time-code":
        return True
    return is_secret_field(
        f"{field.label} {field.placeholder} {field.name} {field.id} {field.aria_label}"
    )


def _infer_format_hint(field: FormFieldSchema, vault_key: str) -> str | None:
    ftype = (field.field_type or "").lower()
    combined = f"{field.label} {field.placeholder} {field.name}".lower()
    if vault_key == "dob":
        if ftype == "date":
            return "YYYY-MM-DD"
        if "dd/mm/yyyy" in combined:
            return "DD/MM/YYYY"
        if "dd-mm-yyyy" in combined:
            return "DD-MM-YYYY"
    if vault_key == "phone":
        if "+91" in combined:
            return "+91"
        return "10-digit"
    if "uppercase" in combined or "capital" in combined or "block letter" in combined:
        return "UPPERCASE"
    return None


def _score_alias_match(field_text: str, key: str) -> tuple[float, str, int]:
    normalized_text = field_text.lower()
    aliases = list(KEY_ALIASES.get(key, ())) + [key.replace("_", " ")]
    best = 0.0
    matched_alias = ""
    best_len = 0
    for alias in aliases:
        al = alias.lower().strip()
        if not al:
            continue
        if normalized_text == al:
            return 0.99, alias, len(al)
        # Word-boundary check for ASCII, substring for Devanagari/multilingual
        if al.isascii():
            if re.search(rf"\b{re.escape(al)}\b", normalized_text):
                # Reward longer/more specific aliases so "email address" beats "address"
                score = min(0.80 + len(al) * 0.012, 0.97)
                if score > best or (score == best and len(al) > best_len):
                    best = score
                    matched_alias = alias
                    best_len = len(al)
        elif al in normalized_text:
            score = min(0.88 + len(al) * 0.008, 0.96)
            if score > best or (score == best and len(al) > best_len):
                best = score
                matched_alias = alias
                best_len = len(al)
    return best, matched_alias, best_len


def _match_field_to_keys(
    field: FormFieldSchema, candidate_keys: list[str]
) -> tuple[str | None, float, str]:
    ftype = (field.field_type or "text").lower()
    if ftype == "email" and "email" in candidate_keys:
        return "email", 0.99, "Matched HTML input type 'email'"

    text_parts = [field.label, field.aria_label, field.placeholder, field.name, field.id]
    combined = " ".join(p.strip() for p in text_parts if p and p.strip())
    if not combined:
        return None, 0.0, ""
    best_key: str | None = None
    best_score = 0.0
    best_alias = ""
    best_len = 0
    for key in candidate_keys:
        if ftype == "email" and key == "address":
            continue
        score, alias, al_len = _score_alias_match(combined, key)
        if score <= 0.0:
            continue
        if ftype == "tel" and key == "phone":
            score = min(score + 0.08, 0.99)
        elif ftype == "date" and key == "dob":
            score = min(score + 0.08, 0.99)
        if score > best_score or (score == best_score and al_len > best_len):
            best_score = score
            best_key = key
            best_alias = alias
            best_len = al_len
    if best_key and best_score >= 0.78:
        return best_key, round(best_score, 2), f"Matched label/hint '{best_alias}'"
    return None, 0.0, ""


def map_form_fields_privacy_safe(
    payload: MapFieldsRequest,
    settings: Settings,
) -> MapFieldsResponse:
    """Map form schema fields to vault KEY NAMES only — zero raw PII is accepted or used."""
    allowed_keys = {k.strip() for k in payload.vault_keys if k and k.strip()}
    allowed_keys_list = sorted(allowed_keys)
    all_known_keys = list(CANONICAL_LABELS.keys())

    mappings: list[FieldMapping] = []
    missing_fields: list[MissingFieldInfo] = []
    skipped_fields: list[str] = []
    unmatched_for_llm: list[FormFieldSchema] = []

    for field in payload.fields:
        if _should_skip_field(field):
            skipped_fields.append(field.field_id)
            continue

        matched_key, score, reason = _match_field_to_keys(field, allowed_keys_list)
        if matched_key:
            mappings.append(
                FieldMapping(
                    field_id=field.field_id,
                    vault_key=matched_key,
                    confidence=score,
                    reason=reason,
                    sensitive=_is_sensitive_key(matched_key),
                    format_hint=_infer_format_hint(field, matched_key),
                )
            )
        else:
            unmatched_for_llm.append(field)

    method = "deterministic"
    if unmatched_for_llm and allowed_keys_list and settings.llm_provider.strip():
        adapter = CaseProviderAdapter(settings)
        schema_only = [
            {
                "field_id": f.field_id,
                "label": f.label,
                "placeholder": f.placeholder,
                "name": f.name,
                "aria_label": f.aria_label,
                "field_type": f.field_type,
                "options": f.options[:20],
            }
            for f in unmatched_for_llm[:40]
        ]
        system_prompt = (
            "You map HTML form field schemas (English, Hindi, or Marathi) to allowed vault KEY NAMES. "
            "No user values are provided. Only use keys from vault_keys. "
            'Return ONLY JSON: {"mappings": [{"field_id": "...", "vault_key": "...", "confidence": 0.85, "reason": "..."}]}.'
        )
        try:
            res = adapter.complete_json(
                system_prompt=system_prompt,
                user_payload=json.dumps(
                    {"vault_keys": allowed_keys_list, "fields": schema_only}, ensure_ascii=False
                ),
            )
            llm_items = res.parsed.get("mappings")
            if isinstance(llm_items, list):
                method = "deterministic+llm"
                mapped_ids: set[str] = set()
                by_id = {f.field_id: f for f in unmatched_for_llm}
                for item in llm_items:
                    if not isinstance(item, dict):
                        continue
                    fid = str(item.get("field_id") or "")
                    vkey = str(item.get("vault_key") or "")
                    if fid not in by_id or vkey not in allowed_keys or fid in mapped_ids:
                        continue
                    conf = (
                        float(item.get("confidence", 0.78))
                        if isinstance(item.get("confidence"), (int, float))
                        else 0.78
                    )
                    if conf < 0.65:
                        continue
                    mapped_ids.add(fid)
                    mappings.append(
                        FieldMapping(
                            field_id=fid,
                            vault_key=vkey,
                            confidence=round(min(conf, 0.99), 2),
                            reason=str(item.get("reason") or "Semantic match")[:200],
                            sensitive=_is_sensitive_key(vkey),
                            format_hint=_infer_format_hint(by_id[fid], vkey),
                        )
                    )
                unmatched_for_llm = [f for f in unmatched_for_llm if f.field_id not in mapped_ids]
        except CaseProviderError:
            pass

    for field in unmatched_for_llm:
        suggested, _, _ = _match_field_to_keys(field, all_known_keys)
        recommended_doc = RECOMMENDED_DOCUMENTS.get(suggested) if suggested else None
        label = field.label or field.placeholder or field.name or field.id or field.field_id
        reason = (
            f"Upload {recommended_doc} to auto-fill, or type/speak it below."
            if recommended_doc
            else "Not found in your local Vault — enter manually, use voice, or upload a document."
        )
        missing_fields.append(
            MissingFieldInfo(
                field_id=field.field_id,
                label=label[:120],
                field_type=field.field_type,
                required=field.required,
                suggested_key=suggested,
                recommended_document=recommended_doc,
                reason=reason,
            )
        )

    return MapFieldsResponse(
        mapping_method=method,
        zero_retention=True,
        raw_pii_received=False,
        mappings=mappings,
        missing_fields=missing_fields,
        skipped_fields=skipped_fields,
    )
