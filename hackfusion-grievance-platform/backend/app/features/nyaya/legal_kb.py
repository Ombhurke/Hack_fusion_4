"""Source-grounded Indian, Maharashtra & municipal legal knowledge base (Nyaya Module 3).

Strict guarantees:
- Only official statutory/government sources (India Code, ministries, statutory authorities).
- Explicitly distinguishes ACTIVE/AMENDED provisions from REPEALED/SUPERSEDED ones.
- Never includes identifiable complaint text or confidential evidence in public queries.
"""

from __future__ import annotations

import re

from app.features.nyaya.module3_schemas import LegalSourceRecord

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")

_LEGAL_SOURCES: tuple[LegalSourceRecord, ...] = (
    LegalSourceRecord(
        source_code="IN-POSH-2013",
        title="Sexual Harassment of Women at Workplace (Prevention, Prohibition and Redressal) Act, 2013",
        authority_body="Parliament of India / Ministry of Women and Child Development",
        jurisdiction="India",
        concern_labels=["sexual_harassment", "workplace_harassment"],
        provision_status="ACTIVE",
        effective_date="2013-12-09",
        retrieved_at="2026-12-31T00:00:00Z",
        official_url="https://www.indiacode.nic.in/",
        summary="Establishes Internal Committees (IC) and Local Committees (LC) for workplace sexual harassment redressal.",
        version="1.0",
    ),
    LegalSourceRecord(
        source_code="IN-POCSO-2012",
        title="Protection of Children from Sexual Offences (POCSO) Act, 2012",
        authority_body="Parliament of India / Ministry of Women and Child Development",
        jurisdiction="India",
        concern_labels=["child_protection"],
        provision_status="ACTIVE",
        effective_date="2012-11-14",
        retrieved_at="2026-12-31T00:00:00Z",
        official_url="https://www.indiacode.nic.in/",
        summary="Framework for protection of minors and mandatory reporting considerations to CWC / Special Juvenile Police.",
        version="1.0",
    ),
    LegalSourceRecord(
        source_code="IN-JJACT-2015",
        title="Juvenile Justice (Care and Protection of Children) Act, 2015",
        authority_body="Parliament of India / MWCD",
        jurisdiction="India",
        concern_labels=["child_protection"],
        provision_status="ACTIVE",
        effective_date="2016-01-15",
        retrieved_at="2026-12-31T00:00:00Z",
        official_url="https://www.indiacode.nic.in/",
        summary="Governs Child Welfare Committees (CWC) and child care/protection interventions.",
        version="1.0",
    ),
    LegalSourceRecord(
        source_code="IN-PWDVA-2005",
        title="Protection of Women from Domestic Violence Act, 2005",
        authority_body="Parliament of India / MWCD",
        jurisdiction="India",
        concern_labels=["domestic_abuse", "physical_abuse"],
        provision_status="ACTIVE",
        effective_date="2006-10-26",
        retrieved_at="2026-12-31T00:00:00Z",
        official_url="https://www.indiacode.nic.in/",
        summary="Provides civil protection orders, shelter, medical, and legal aid support for domestic abuse survivors.",
        version="1.0",
    ),
    LegalSourceRecord(
        source_code="IN-ITACT-2000",
        title="Information Technology Act, 2000 (as amended)",
        authority_body="Ministry of Electronics and Information Technology (MeitY)",
        jurisdiction="India",
        concern_labels=["cyber_harassment"],
        provision_status="AMENDED",
        effective_date="2000-10-17",
        retrieved_at="2026-12-31T00:00:00Z",
        official_url="https://www.indiacode.nic.in/",
        summary="Addresses cyber harassment, identity impersonation, and privacy violations; coordinate with 1930 / Cyber Crime Cell.",
        version="2.0",
    ),
    LegalSourceRecord(
        source_code="IN-BNS-2023",
        title="Bharatiya Nyaya Sanhita (BNS), 2023",
        authority_body="Parliament of India / Ministry of Home Affairs",
        jurisdiction="India",
        concern_labels=["physical_abuse", "threats_intimidation", "sexual_harassment", "domestic_abuse"],
        provision_status="ACTIVE",
        effective_date="2024-07-01",
        retrieved_at="2026-12-31T00:00:00Z",
        official_url="https://www.indiacode.nic.in/",
        summary="Current criminal code superseding IPC 1860 for intimidation, assault, and harassment offences.",
        version="1.0",
    ),
    LegalSourceRecord(
        source_code="IN-IPC-1860",
        title="Indian Penal Code (IPC), 1860",
        authority_body="Parliament of India",
        jurisdiction="India",
        concern_labels=["physical_abuse", "threats_intimidation", "sexual_harassment"],
        provision_status="SUPERSEDED",
        effective_date="1862-01-01",
        retrieved_at="2026-12-31T00:00:00Z",
        official_url="https://www.indiacode.nic.in/",
        summary="Superseded for new offences from 1 July 2024 by Bharatiya Nyaya Sanhita (BNS), 2023.",
        version="legacy",
        superseded_by_code="IN-BNS-2023",
    ),
    LegalSourceRecord(
        source_code="IN-SCST-POA-1989",
        title="Scheduled Castes and the Scheduled Tribes (Prevention of Atrocities) Act, 1989",
        authority_body="Parliament of India / Ministry of Social Justice",
        jurisdiction="India",
        concern_labels=["discrimination"],
        provision_status="AMENDED",
        effective_date="1990-01-30",
        retrieved_at="2026-12-31T00:00:00Z",
        official_url="https://www.indiacode.nic.in/",
        summary="Protects against caste-based discrimination, slurs, and atrocities requiring specialized authority review.",
        version="2.0",
    ),
    LegalSourceRecord(
        source_code="IN-PCA-1988",
        title="Prevention of Corruption Act, 1988 (as amended 2018)",
        authority_body="Parliament of India / DoPT",
        jurisdiction="India",
        concern_labels=["corruption_abuse_of_authority"],
        provision_status="AMENDED",
        effective_date="1988-09-09",
        retrieved_at="2026-12-31T00:00:00Z",
        official_url="https://www.indiacode.nic.in/",
        summary="Governs bribery and abuse of public office allegations by public servants.",
        version="2.0",
    ),
    LegalSourceRecord(
        source_code="IN-LSA-1987",
        title="Legal Services Authorities Act, 1987 (DLSA Free Legal Aid)",
        authority_body="National Legal Services Authority / Maharashtra SLSA",
        jurisdiction="India / Maharashtra",
        concern_labels=["other_sensitive_legal", "domestic_abuse", "discrimination", "sexual_harassment"],
        provision_status="ACTIVE",
        effective_date="1995-11-09",
        retrieved_at="2026-12-31T00:00:00Z",
        official_url="https://nalsa.gov.in/",
        summary="Establishes District Legal Services Authorities (DLSA) for free legal aid and victim support.",
        version="1.0",
    ),
    LegalSourceRecord(
        source_code="MH-MMC-DISC",
        title="Maharashtra Municipal Corporations Act — Service & Disciplinary Procedures",
        authority_body="Government of Maharashtra / Urban Development Department",
        jurisdiction="Maharashtra",
        concern_labels=["corruption_abuse_of_authority", "workplace_harassment"],
        provision_status="ACTIVE",
        effective_date="1949-12-29",
        retrieved_at="2026-12-31T00:00:00Z",
        official_url="https://www.indiacode.nic.in/",
        summary="Governs internal administrative/disciplinary inquiry processes for municipal staff.",
        version="1.0",
    ),
)

_BY_CODE = {s.source_code: s for s in _LEGAL_SOURCES}


def build_sanitized_legal_query(concern_labels: list[str], jurisdiction: str = "Maharashtra") -> str:
    """Build a strictly non-identifiable query for legal lookup (ZERO complaint text or PII)."""
    clean_labels = " ".join(
        re.sub(r"[^a-z_]", "", lbl.lower()).replace("_", " ") for lbl in concern_labels
    ).strip()
    clean_jur = _PHONE_RE.sub("", _EMAIL_RE.sub("", jurisdiction)).strip()
    return f"{clean_jur} official statutory grievance redressal {clean_labels}".strip()


def retrieve_legal_sources(
    concern_labels: list[str],
    *,
    include_superseded: bool = False,
) -> tuple[list[LegalSourceRecord], list[str]]:
    """Return applicable authoritative sources and list of excluded superseded/repealed codes."""
    wanted = set(concern_labels)
    active: list[LegalSourceRecord] = []
    excluded_outdated: list[str] = []

    for src in _LEGAL_SOURCES:
        if wanted and not (wanted & set(src.concern_labels)):
            continue
        if src.provision_status in {"REPEALED", "SUPERSEDED"}:
            if include_superseded:
                active.append(src)
            else:
                excluded_outdated.append(src.source_code)
            continue
        active.append(src)

    return active, excluded_outdated


def get_source_by_code(code: str) -> LegalSourceRecord | None:
    return _BY_CODE.get(code.strip().upper())
