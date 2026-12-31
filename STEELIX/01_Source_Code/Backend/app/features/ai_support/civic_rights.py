"""Dynamic Olostep-backed Civic Rights & Laws lookup for Sahayak AI.

Looks up applicable Indian & Maharashtra civic statutes, Constitutional articles,
and citizen remedies for a grievance report — strictly privacy-scrubbed (zero PII
sent to Olostep), strictly grounded in official sources and curated statutory
references, and localized into English, Hindi, or Marathi.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.features.ai_support.config import AiSupportSettings, get_ai_support_settings
from app.features.ai_support.schemas import SupportedLocale
from app.features.public_info.olostep_source import OlostepClient, OlostepError
from app.features.public_info.privacy_query_builder import (
    is_safe_public_url,
    scrub_text_for_public_query,
)

logger = logging.getLogger("loksuno.ai_support.civic_rights")

OFFICIAL_LEGAL_HOSTS: tuple[str, ...] = (
    "indiacode.nic.in",
    "aaplesarkar.mahaonline.gov.in",
    "maharashtra.gov.in",
    "gr.maharashtra.gov.in",
    "india.gov.in",
    "legislative.gov.in",
    "nandedwaghalacorporation.in",
    "nanded.gov.in",
)

_CACHE_TTL_SECONDS = 6 * 3600
_MAX_CACHE_ENTRIES = 256
_RESPONSE_CACHE: dict[str, tuple[float, CivicRightsResponse]] = {}


class CivicRightsRequest(BaseModel):
    """Input report snapshot used to look up applicable civic laws and citizen rights."""

    model_config = ConfigDict(extra="ignore")

    title: str = Field(default="", max_length=300)
    description: str = Field(default="", max_length=2000)
    category_id: str | None = Field(default=None, max_length=32)
    category_name: str | None = Field(default=None, max_length=160)
    subcategory: str | None = Field(default=None, max_length=160)
    department_name: str | None = Field(default=None, max_length=160)
    taluka_name: str | None = Field(default=None, max_length=120)
    locality: str | None = Field(default=None, max_length=200)
    sla_days: int | None = Field(default=None, ge=1, le=365)
    tracking_ref: str | None = Field(default=None, max_length=64)
    locale: SupportedLocale = "en"


class CivicLawCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    act_name: str
    article_or_section: str
    authority: str = "Official statutory reference"


class CivicRightsSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    url: str
    domain: str
    fetched_via: Literal["olostep", "official_portal"] = "official_portal"


class CivicRightsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary_paragraph: str
    locale: SupportedLocale
    laws_cited: list[CivicLawCitation] = Field(default_factory=list)
    key_rights: list[str] = Field(default_factory=list)
    things_to_know: list[str] = Field(default_factory=list)
    sources: list[CivicRightsSource] = Field(default_factory=list)
    source_mode: Literal["olostep_live", "olostep_cached", "curated_reference"]
    olostep_invoked: bool = False
    llm_synthesized: bool = False
    privacy_query_used: str = ""
    disclaimer: str


@dataclass(frozen=True)
class _LawProfile:
    key: str
    search_topic: str
    citations: tuple[CivicLawCitation, ...]
    official_links: tuple[CivicRightsSource, ...]
    summary: dict[SupportedLocale, str]
    rights: dict[SupportedLocale, tuple[str, ...]]
    things_to_know: dict[SupportedLocale, tuple[str, ...]]


_DISCLAIMER: dict[SupportedLocale, str] = {
    "en": "General civic-rights awareness based on official statutes — not formal legal advice.",
    "hi": "यह आधिकारिक कानूनों पर आधारित सामान्य नागरिक अधिकार जानकारी है — औपचारिक कानूनी सलाह नहीं।",
    "mr": "ही अधिकृत कायद्यांवर आधारित सामान्य नागरी हक्कांची माहिती आहे — औपचारिक कायदेशीर सल्ला नाही.",
}

_AAPLE_SARKAR = CivicRightsSource(
    title="Maharashtra Right to Public Services (Aaple Sarkar)",
    url="https://aaplesarkar.mahaonline.gov.in/",
    domain="aaplesarkar.mahaonline.gov.in",
    fetched_via="official_portal",
)
_INDIA_CODE = CivicRightsSource(
    title="India Code — Central & State Acts Repository",
    url="https://www.indiacode.nic.in/",
    domain="indiacode.nic.in",
    fetched_via="official_portal",
)
_NWCMC = CivicRightsSource(
    title="Nanded-Waghala City Municipal Corporation",
    url="https://nandedwaghalacorporation.in/",
    domain="nandedwaghalacorporation.in",
    fetched_via="official_portal",
)
_NANDED_GOV = CivicRightsSource(
    title="Nanded District Administration Portal",
    url="https://nanded.gov.in/",
    domain="nanded.gov.in",
    fetched_via="official_portal",
)

_PROFILES: dict[str, _LawProfile] = {
    "roads": _LawProfile(
        key="roads",
        search_topic="Maharashtra Municipal Corporations Act 1949 road maintenance pothole liability citizen rights",
        citations=(
            CivicLawCitation(
                act_name="Maharashtra Municipal Corporations Act, 1949",
                article_or_section="Obligatory duty to maintain public streets (Chapter VI)",
            ),
            CivicLawCitation(
                act_name="Constitution of India",
                article_or_section="Article 21 (right to safe life and movement) & Article 243W (12th Schedule)",
            ),
            CivicLawCitation(
                act_name="Maharashtra Right to Public Services Act, 2015",
                article_or_section="Notified service timelines, First & Second Appeal remedies",
            ),
        ),
        official_links=(_NWCMC, _AAPLE_SARKAR),
        summary={
            "en": (
                "Road potholes and damaged footpaths fall under the obligatory street-maintenance duties "
                "of the urban local body under the Maharashtra Municipal Corporations Act, 1949 (and the "
                "corresponding Municipal Councils Act for council areas), alongside the constitutional duty "
                "of local governments under Article 243W and your right to safe passage protected by Article 21. "
                "Under the Maharashtra Right to Public Services Act, 2015, you are entitled to timely action "
                "within the stated SLA and can escalate through the First Appeal Officer if the issue stays "
                "unresolved. Keep your tracking reference and dated photos showing exact location and hazards "
                "ready in case you need to reopen or escalate the grievance."
            ),
            "hi": (
                "सड़क के गड्ढे और टूटे फुटपाथ महाराष्ट्र नगर निगम अधिनियम, 1949 (नगर परिषद क्षेत्रों में संबंधित "
                "नगर परिषद अधिनियम) के तहत स्थानीय निकाय के अनिवार्य सड़क रखरखाव कर्तव्य में आते हैं, साथ ही "
                "संविधान के अनुच्छेद 243W और अनुच्छेद 21 के अंतर्गत सुरक्षित आवागमन का अधिकार आपको मिलता है। "
                "महाराष्ट्र लोक सेवा अधिकार अधिनियम, 2015 के तहत निर्धारित समयसीमा (SLA) में कार्रवाई न होने पर "
                "आप प्रथम अपीलीय अधिकारी के पास अपील कर सकते हैं। रीओपन या उच्च शिकायत के लिए अपना ट्रैकिंग नंबर "
                "और स्थान दिखती दिनांकित तस्वीरें सुरक्षित रखें।"
            ),
            "mr": (
                "रस्त्यावरील खड्डे व खराब फुटपाथ हे महाराष्ट्र महानगरपालिका अधिनियम, 1949 (नगर परिषद क्षेत्रात "
                "संबंधित नगर परिषद अधिनियम) अंतर्गत स्थानिक स्वराज्य संस्थेच्या अनिवार्य देखभाल कर्तव्यात येतात, "
                "तसेच घटनेच्या कलम 243W आणि कलम 21 अन्वये सुरक्षित प्रवासाचा हक्क नागरिकांना मिळतो. महाराष्ट्र "
                "लोकसेवा हक्क अधिनियम, 2015 नुसार निर्धारित मुदतीत (SLA) काम न झाल्यास प्रथम अपीलीय अधिकाऱ्याकडे "
                "अपील करता येते. पुढील पाठपुराव्यासाठी तक्रार क्रमांक आणि ठिकाणासह तारखेची छायाचित्रे जपून ठेवा."
            ),
        },
        rights={
            "en": (
                "Right to a written tracking reference and time-bound response under the department SLA.",
                "Right to appeal or reopen if repair work is incomplete or poor quality.",
                "Right to seek repair records under the Right to Information Act, 2005.",
            ),
            "hi": (
                "विभागीय समयसीमा (SLA) के अंतर्गत ट्रैकिंग नंबर और समयबद्ध कार्रवाई का अधिकार।",
                "मरम्मत अधूरी होने पर शिकायत दोबारा खोलने या अपील करने का अधिकार।",
                "सूचना का अधिकार अधिनियम, 2005 के तहत मरम्मत रिकॉर्ड मांगने का अधिकार।",
            ),
            "mr": (
                "विभागीय मुदतीत (SLA) तक्रार क्रमांक आणि वेळेत कार्यवाहीचा हक्क.",
                "दुरुस्ती अपूर्ण असल्यास तक्रार पुन्हा उघडण्याचा किंवा अपील करण्याचा हक्क.",
                "माहितीचा अधिकार अधिनियम, 2005 अंतर्गत कामाचे अभिलेख मागवण्याचा हक्क.",
            ),
        },
        things_to_know={
            "en": (
                "Note nearby landmarks or pole numbers so the PWD crew can locate the exact spot.",
                "Dispute closure immediately if only temporary patch material is left uncompacted.",
            ),
            "hi": (
                "आसपास का लैंडमार्क या खंभा नंबर दर्ज करें ताकि टीम सटीक जगह ढूंढ सके।",
                "अधूरी या अस्थायी मरम्मत पर शिकायत बंद होने पर तुरंत आपत्ति दर्ज करें।",
            ),
            "mr": (
                "अचूक जागेसाठी जवळचा खांब क्रमांक किंवा ओळखीची खूण नमूद करा.",
                "तात्पुरती किंवा अपूर्ण दुरुस्ती झाल्यास तक्रार बंद होताच आक्षेप नोंदवा.",
            ),
        },
    ),
    "water": _LawProfile(
        key="water",
        search_topic="Constitution Article 21 right to clean drinking water Maharashtra Municipal Corporations Act 1949",
        citations=(
            CivicLawCitation(
                act_name="Constitution of India",
                article_or_section="Article 21 (right to clean and safe drinking water)",
            ),
            CivicLawCitation(
                act_name="Maharashtra Municipal Corporations Act, 1949",
                article_or_section="Municipal water supply & pipeline maintenance duties (Chapter VI)",
            ),
            CivicLawCitation(
                act_name="Maharashtra Right to Public Services Act, 2015",
                article_or_section="Time-bound public service delivery & appellate escalation",
            ),
            CivicLawCitation(
                act_name="Water (Prevention and Control of Pollution) Act, 1974",
                article_or_section="Protection against contamination of water sources",
            ),
        ),
        official_links=(_NWCMC, _INDIA_CODE),
        summary={
            "en": (
                "Clean and regular drinking water is recognized under Article 21 of the Constitution of India "
                "as part of the right to life, and civic water supply and pipeline repairs are statutory duties "
                "under the Maharashtra Municipal Corporations Act, 1949. If your issue involves contamination, "
                "the Water (Prevention and Control of Pollution) Act, 1974 also governs water-quality protection "
                "obligations. Under the Maharashtra Right to Public Services Act, 2015, you may escalate overdue "
                "repairs through the First Appeal Officer and keep dated photos or videos of leakage, discolouration, "
                "or missed supply windows as supporting evidence."
            ),
            "hi": (
                "स्वच्छ और नियमित पेयजल भारत के संविधान के अनुच्छेद 21 के तहत जीवन के अधिकार का हिस्सा है, "
                "और पाइपलाइन मरम्मत व जलापूर्ति महाराष्ट्र नगर निगम अधिनियम, 1949 के अंतर्गत अनिवार्य नागरिक "
                "कर्तव्य हैं। दूषित पानी की स्थिति में जल (प्रदूषण निवारण एवं नियंत्रण) अधिनियम, 1974 भी लागू होता है। "
                "महाराष्ट्र लोक सेवा अधिकार अधिनियम, 2015 के तहत समयसीमा बीतने पर आप अपील कर सकते हैं—इसलिए "
                "रिसाव, गंदे पानी या बंद सप्लाई के दिनांकित फोटो/वीडियो और ट्रैकिंग नंबर सुरक्षित रखें।"
            ),
            "mr": (
                "स्वच्छ आणि नियमित पिण्याचे पाणी हे भारतीय संविधानाच्या कलम 21 अंतर्गत जीवन जगण्याच्या हक्काचा "
                "भाग आहे, तसेच पाणीपुरवठा व पाइपलाइन दुरुस्ती ही महाराष्ट्र महानगरपालिका अधिनियम, 1949 अन्वये "
                "स्थानिक संस्थेची कायदेशीर जबाबदारी आहे. दूषित पाण्याच्या बाबतीत जल (प्रदूषण प्रतिबंध व नियंत्रण) "
                "अधिनियम, 1974 लागू होतो. महाराष्ट्र लोकसेवा हक्क अधिनियम, 2015 अंतर्गत मुदतीत कार्यवाही न झाल्यास "
                "अपील करता येते; त्यासाठी गळती किंवा गढूळ पाण्याचे तारखेसह फोटो/व्हिडिओ जतन करा."
            ),
        },
        rights={
            "en": (
                "Right to safe, potable water and timely leakage repair under the department SLA.",
                "Right to request water-quality testing or inspection for contamination complaints.",
                "Right to escalate overdue cases under the Maharashtra Right to Public Services Act, 2015.",
            ),
            "hi": (
                "सुरक्षित पेयजल और विभागीय समयसीमा में रिसाव मरम्मत का अधिकार।",
                "दूषित पानी की शिकायत पर जांच/परीक्षण की मांग करने का अधिकार।",
                "समयसीमा बीतने पर महाराष्ट्र लोक सेवा अधिकार अधिनियम, 2015 के तहत अपील का अधिकार।",
            ),
            "mr": (
                "सुरक्षित पिण्याचे पाणी आणि विभागीय मुदतीत गळती दुरुस्तीचा हक्क.",
                "दूषित पाण्याच्या तक्रारीसाठी पाणी तपासणीची मागणी करण्याचा हक्क.",
                "मुदत उलटल्यास महाराष्ट्र लोकसेवा हक्क अधिनियम, 2015 अंतर्गत अपिलाचा हक्क.",
            ),
        },
        things_to_know={
            "en": (
                "Mention exact supply timings affected and avoid consuming visibly contaminated water until tested.",
                "Keep your consumer number handy if the complaint is specific to a household meter or connection.",
            ),
            "hi": (
                "प्रभावित सप्लाई का सही समय लिखें और जांच होने तक गंदा पानी पीने से बचें।",
                "यदि समस्या व्यक्तिगत कनेक्शन की है तो अपना कंज्यूमर नंबर साथ रखें।",
            ),
            "mr": (
                "पाणी न येण्याची नेमकी वेळ नमूद करा आणि तपासणीपर्यंत गढूळ पाणी पिणे टाळा.",
                "वैयक्तिक नळ जोडणीशी संबंधित तक्रार असल्यास ग्राहक क्रमांक जवळ ठेवा.",
            ),
        },
    ),
    "sanitation": _LawProfile(
        key="sanitation",
        search_topic="Solid Waste Management Rules 2016 Environment Protection Act 1986 Maharashtra Municipal Corporations Act",
        citations=(
            CivicLawCitation(
                act_name="Solid Waste Management Rules, 2016",
                article_or_section="Issued under Environment (Protection) Act, 1986 — door-to-door collection & disposal",
            ),
            CivicLawCitation(
                act_name="Maharashtra Municipal Corporations Act, 1949",
                article_or_section="Public cleansing, drainage, and nuisance abatement duties",
            ),
            CivicLawCitation(
                act_name="Constitution of India",
                article_or_section="Article 21 (right to a clean and healthy environment)",
            ),
        ),
        official_links=(_INDIA_CODE, _NWCMC),
        summary={
            "en": (
                "Uncollected garbage, open dumping, and blocked drains are governed by the Solid Waste Management "
                "Rules, 2016 (framed under the Environment (Protection) Act, 1986) and the cleansing and "
                "drainage obligations of local bodies under the Maharashtra Municipal Corporations Act, 1949, "
                "backed by your Article 21 right to a clean and healthy environment. Municipal authorities are "
                "expected to ensure regular door-to-door collection, clearing of black spots, and hygienic drain "
                "maintenance. Document repeated missed pickups or overflowing drains with dated photos and your "
                "tracking reference so you can request escalation if the issue recurs."
            ),
            "hi": (
                "कचरा न उठना, खुले में कचरा फेंकना और जाम नालियाँ पर्यावरण (संरक्षण) अधिनियम, 1986 के तहत बने "
                "ठोस अपशिष्ट प्रबंधन नियम, 2016 तथा महाराष्ट्र नगर निगम अधिनियम, 1949 के स्वच्छता दायित्वों के "
                "अंतर्गत आते हैं, जिन्हें संविधान के अनुच्छेद 21 के स्वस्थ पर्यावरण अधिकार का समर्थन प्राप्त है। "
                "स्थानीय निकाय को नियमित घर-घर कचरा संग्रह और नाली सफाई सुनिश्चित करनी चाहिए। समस्या बार-बार "
                "होने पर दिनांकित फोटो और ट्रैकिंग नंबर संभालकर रखें।"
            ),
            "mr": (
                "कचरा न उचलणे, उघड्यावर कचरा टाकणे व तुंबलेली गटारे हे पर्यावरण (संरक्षण) अधिनियम, 1986 अंतर्गत "
                "ठोस कचरा व्यवस्थापन नियम, 2016 आणि महाराष्ट्र महानगरपालिका अधिनियम, 1949 मधील स्वच्छता "
                "जबाबदाऱ्यांखाली येतात. तसेच घटनेच्या कलम 21 अन्वये स्वच्छ व निरोगी पर्यावरणाचा हक्क नागरिकांना "
                "आहे. तक्रार वारंवार येत असल्यास तारखेसह छायाचित्रे व तक्रार क्रमांक सुरक्षित ठेवा."
            ),
        },
        rights={
            "en": (
                "Right to regular segregated waste collection and hygienic public drainage.",
                "Right to time-bound clearance and verification before the complaint is closed.",
                "Right to escalate recurring sanitation hazards under municipal and RTS procedures.",
            ),
            "hi": (
                "नियमित कचरा संग्रह और स्वच्छ जल-निकासी का अधिकार।",
                "शिकायत बंद करने से पहले समयबद्ध सफाई और सत्यापन का अधिकार।",
                "बार-बार होने वाली गंदगी पर नगर निगम व लोक सेवा अधिकार प्रक्रिया से अपील का अधिकार।",
            ),
            "mr": (
                "नियमित कचरा संकलन आणि स्वच्छ निचरा व्यवस्थेचा हक्क.",
                "तक्रार बंद होण्यापूर्वी वेळेत साफसफाई आणि पडताळणीचा हक्क.",
                "वारंवार होणाऱ्या अस्वच्छतेविरोधात अपिलाचा हक्क.",
            ),
        },
        things_to_know={
            "en": (
                "Report blocked drains immediately during monsoon alerts to help prevent waterlogging.",
                "Mention exact dates of missed waste collection if this is a repeated pattern.",
            ),
            "hi": (
                "मानसून के दौरान जाम नाली की शिकायत तुरंत दर्ज करें ताकि जलभराव रोका जा सके।",
                "यदि कचरा कई दिनों से नहीं उठा है तो तारीखें साफ लिखें।",
            ),
            "mr": (
                "पावसाळ्यात पाणी साचू नये म्हणून तुंबलेल्या गटाराची तक्रार तातडीने नोंदवा.",
                "कचरा वारंवार न उचलला गेल्यास नेमक्या तारखा नमूद करा.",
            ),
        },
    ),
    "electricity": _LawProfile(
        key="electricity",
        search_topic="Electricity Act 2003 consumer grievance redressal MERC streetlight safety India",
        citations=(
            CivicLawCitation(
                act_name="Electricity Act, 2003",
                article_or_section="Standards of performance, safety obligations & Consumer Grievance Redressal Forum (Section 42(5))",
            ),
            CivicLawCitation(
                act_name="Maharashtra Municipal Corporations Act, 1949",
                article_or_section="Public street lighting maintenance obligations",
            ),
            CivicLawCitation(
                act_name="Constitution of India",
                article_or_section="Article 21 (right to life & public safety from electrical hazards)",
            ),
        ),
        official_links=(_INDIA_CODE, _AAPLE_SARKAR),
        summary={
            "en": (
                "Power-distribution faults and exposed electrical hazards are governed by the Electricity Act, 2003 "
                "(including statutory grievance redressal via the Consumer Grievance Redressal Forum under "
                "Section 42(5)), while non-working public streetlights also engage municipal lighting duties under "
                "the Maharashtra Municipal Corporations Act, 1949. For exposed live wires, public safety under "
                "Article 21 requires urgent human intervention — never touch or attempt repairs yourself. Keep "
                "the nearest pole number and your tracking reference handy, and use urgent emergency helplines "
                "if there is immediate danger of shock or fire."
            ),
            "hi": (
                "बिजली वितरण की खराबियाँ और खुले तार विद्युत अधिनियम, 2003 के अंतर्गत आते हैं (जिसमें धारा 42(5) "
                "के तहत उपभोक्ता शिकायत निवारण फोरम की व्यवस्था है), जबकि स्ट्रीटलाइट रखरखाव महाराष्ट्र नगर निगम "
                "अधिनियम, 1949 के तहत स्थानीय निकाय का दायित्व है। खुले तार के मामले में अनुच्छेद 21 के तहत सुरक्षा "
                "सर्वोपरि है — स्वयं तार को न छुएं और खतरे की स्थिति में तुरंत आपातकालीन हेल्पलाइन पर सूचना दें। "
                "नजदीकी खंभा नंबर और ट्रैकिंग नंबर सुरक्षित रखें।"
            ),
            "mr": (
                "वीज वितरण बिघाड व उघड्या तारा वीज अधिनियम, 2003 अंतर्गत येतात (कलम 42(5) नुसार ग्राहक तक्रार "
                "निवारण मंचाची सोय आहे), तर स्ट्रीटलाइट देखभाल महाराष्ट्र महानगरपालिका अधिनियम, 1949 अंतर्गत "
                "स्थानिक संस्थेची जबाबदारी आहे. उघड्या विजेच्या तारांच्या बाबतीत कलम 21 अन्वये सुरक्षितता महत्त्वाची "
                "आहे — स्वतः ताराला हात लावू नका आणि धोका असल्यास तत्काळ आपत्कालीन क्रमांकावर संपर्क साधा."
            ),
        },
        rights={
            "en": (
                "Right to safe electrical infrastructure and urgent response for live-wire hazards.",
                "Right to approach the Consumer Grievance Redressal Forum (CGRF) if utility complaints remain unresolved.",
            ),
            "hi": (
                "सुरक्षित विद्युत व्यवस्था और खुले तार पर त्वरित कार्रवाई का अधिकार।",
                "समस्या न सुलझने पर उपभोक्ता शिकायत निवारण फोरम (CGRF) में जाने का अधिकार।",
            ),
            "mr": (
                "सुरक्षित वीज व्यवस्थेचा व धोकादायक तारांवर तत्काळ कार्यवाहीचा हक्क.",
                "तक्रार न सुटल्यास ग्राहक तक्रार निवारण मंचाकडे (CGRF) दाद मागण्याचा हक्क.",
            ),
        },
        things_to_know={
            "en": (
                "Stay away from exposed wires, especially in wet weather, and alert neighbours immediately.",
                "Share the pole number or nearby transformer landmark for faster dispatch.",
            ),
            "hi": (
                "खुले तारों से दूर रहें, विशेषकर बारिश में, और आसपास के लोगों को तुरंत सचेत करें।",
                "त्वरित सुधार के लिए खंभा नंबर या पास के ट्रांसफार्मर का नाम लिखें।",
            ),
            "mr": (
                "पावसाळ्यात उघड्या तारांपासून दूर राहा आणि शेजाऱ्यांना तातडीने सावध करा.",
                "लवकर दुरुस्तीसाठी खांब क्रमांक किंवा जवळचा ट्रान्सफॉर्मर नमूद करा.",
            ),
        },
    ),
    "health": _LawProfile(
        key="health",
        search_topic="Maharashtra Right to Public Services Act public health sanitation Clinical Establishments Article 21",
        citations=(
            CivicLawCitation(
                act_name="Constitution of India",
                article_or_section="Article 21 (right to health and emergency medical care)",
            ),
            CivicLawCitation(
                act_name="Maharashtra Right to Public Services Act, 2015",
                article_or_section="Notified health & civic services within statutory timelines",
            ),
            CivicLawCitation(
                act_name="Maharashtra Municipal Corporations Act, 1949",
                article_or_section="Public health and sanitation protection duties",
            ),
        ),
        official_links=(_INDIA_CODE, _AAPLE_SARKAR),
        summary={
            "en": (
                "Access to public health facilities and safe sanitation falls under the right to health recognized "
                "within Article 21 of the Constitution of India, alongside public-health obligations under the "
                "Maharashtra Municipal Corporations Act, 1949 and time-bound delivery standards under the "
                "Maharashtra Right to Public Services Act, 2015. Sensitive or confidential medical-access complaints "
                "are routed for protected human review with identity-hiding safeguards. Keep appointment slips, "
                "hospital names, and dates ready (never post private medical records publicly) if you need to "
                "follow up or escalate."
            ),
            "hi": (
                "सार्वजनिक स्वास्थ्य केंद्रों की सेवाएँ और सुरक्षित स्वच्छता संविधान के अनुच्छेद 21 में निहित स्वास्थ्य "
                "के अधिकार, महाराष्ट्र नगर निगम अधिनियम, 1949 और महाराष्ट्र लोक सेवा अधिकार अधिनियम, 2015 के अंतर्गत "
                "आती हैं। संवेदनशील चिकित्सा शिकायतों की पहचान गोपनीय रखकर मानवीय समीक्षा की जाती है। आगे की जांच "
                "के लिए पर्ची, अस्पताल का नाम व तारीख सुरक्षित रखें (निजी रिपोर्ट सार्वजनिक न करें)।"
            ),
            "mr": (
                "सार्वजनिक आरोग्य सेवा व सुरक्षित स्वच्छता हे संविधानाच्या कलम 21 अंतर्गत आरोग्याचा हक्क, महाराष्ट्र "
                "महानगरपालिका अधिनियम, 1949 आणि महाराष्ट्र लोकसेवा हक्क अधिनियम, 2015 मध्ये समाविष्ट आहेत. "
                "संवेदनशील वैद्यकीय तक्रारी गोपनीयता राखून मानवी पुनरावलोकनासाठी पाठवल्या जातात. पाठपुराव्यासाठी "
                "तारीख व रुग्णालयाचा तपशील जपून ठेवा."
            ),
        },
        rights={
            "en": (
                "Right to non-discriminatory public healthcare and confidentiality in sensitive complaints.",
                "Right to protected human review — sensitive medical grievances are never auto-closed.",
            ),
            "hi": (
                "बिना भेदभाव सार्वजनिक स्वास्थ्य सेवा और संवेदनशील शिकायत में गोपनीयता का अधिकार।",
                "संवेदनशील चिकित्सा शिकायतें कभी स्वतः बंद नहीं होतीं — मानवी समीक्षा अनिवार्य है।",
            ),
            "mr": (
                "भेदभावाशिवाय सार्वजनिक आरोग्य सेवा आणि संवेदनशील तक्रारीत गोपनीयतेचा हक्क.",
                "संवेदनशील वैद्यकीय तक्रारी कधीही आपोआप बंद होत नाहीत.",
            ),
        },
        things_to_know={
            "en": (
                "For medical emergencies call 108 / 112 immediately instead of waiting for portal triage.",
                "Upload only relevant documents; sensitive personal details stay masked from public view.",
            ),
            "hi": (
                "चिकित्सा आपातकाल में पोर्टल की प्रतीक्षा न कर तुरंत 108 / 112 पर कॉल करें।",
                "सिर्फ आवश्यक दस्तावेज अपलोड करें; संवेदनशील जानकारी सार्वजनिक नहीं होती।",
            ),
            "mr": (
                "वैद्यकीय आपत्कालीन परिस्थितीत तत्काळ 108 / 112 वर संपर्क साधा.",
                "फक्त आवश्यक कागदपत्रे जोडा; वैयक्तिक माहिती सार्वजनिक होत नाही.",
            ),
        },
    ),
    "revenue": _LawProfile(
        key="revenue",
        search_topic="Maharashtra Right to Public Services Act 2015 Maharashtra Land Revenue Code 1966 certificate delay",
        citations=(
            CivicLawCitation(
                act_name="Maharashtra Right to Public Services Act, 2015",
                article_or_section="Statutory time limit for notified certificates, First & Second Appeal",
            ),
            CivicLawCitation(
                act_name="Maharashtra Land Revenue Code, 1966",
                article_or_section="Land records, mutation entries & correction procedures",
            ),
            CivicLawCitation(
                act_name="Right to Information Act, 2005",
                article_or_section="Right to inspect status and file records",
            ),
        ),
        official_links=(_AAPLE_SARKAR, _NANDED_GOV),
        summary={
            "en": (
                "Delayed certificates and land-record corrections are governed by the Maharashtra Land Revenue "
                "Code, 1966 and the Maharashtra Right to Public Services Act, 2015, which requires notified "
                "revenue services to be delivered within published time limits. If your application crosses the "
                "statutory SLA without a valid written reason, you have the right to file a First Appeal and, if "
                "still unresolved, a Second Appeal or approach the State Commission for Right to Public Services. "
                "Always keep your application acknowledgement number, submission date, and fee receipt ready."
            ),
            "hi": (
                "विलंबित प्रमाणपत्र और भूमि अभिलेख सुधार महाराष्ट्र भू-राजस्व संहिता, 1966 तथा महाराष्ट्र लोक सेवा "
                "अधिकार अधिनियम, 2015 के अंतर्गत आते हैं, जिनके तहत अधिसूचित सेवाएँ निर्धारित समयसीमा में देनी होती हैं। "
                "यदि बिना लिखित कारण के देरी होती है तो आप प्रथम अपील और फिर द्वितीय अपील या लोक सेवा आयोग में "
                "शिकायत कर सकते हैं। अपना आवेदन क्रमांक, जमा तारीख और रसीद सुरक्षित रखें।"
            ),
            "mr": (
                "प्रलंबित प्रमाणपत्रे आणि जमीन अभिलेख दुरुस्ती हे महाराष्ट्र जमीन महसूल संहिता, 1966 आणि महाराष्ट्र "
                "लोकसेवा हक्क अधिनियम, 2015 अंतर्गत येतात. वैध लिखित कारणाशिवाय विलंब झाल्यास तुम्हाला प्रथम अपील, "
                "द्वितीय अपील तसेच लोकसेवा हक्क आयोगाकडे तक्रार करण्याचा हक्क आहे. अर्जाची पावती, क्रमांक व शुल्क "
                "पावती जपून ठेवा."
            ),
        },
        rights={
            "en": (
                "Right to written acknowledgement and delivery within notified RTS timelines.",
                "Right to appeal delayed certificates and seek status records under the RTI Act, 2005.",
            ),
            "hi": (
                "लिखित पावती और निर्धारित RTS समयसीमा में सेवा प्राप्ति का अधिकार।",
                "देरी पर अपील और सूचना का अधिकार (RTI) के तहत स्थिति जानने का अधिकार।",
            ),
            "mr": (
                "लेखी पोचपावती आणि निर्धारित RTS मुदतीत सेवा मिळण्याचा हक्क.",
                "विलंबाबद्दल अपील व माहितीच्या अधिकारात (RTI) अर्जाची स्थिती मागवण्याचा हक्क.",
            ),
        },
        things_to_know={
            "en": (
                "Keep your Aaple Sarkar / MahaOnline token ID ready when following up.",
                "Check whether any supporting document deficiency notice was issued on your application.",
            ),
            "hi": (
                "फॉलो-अप करते समय अपना आपले सरकार / महाऑनलाइन टोकन नंबर साथ रखें।",
                "जांच लें कि आवेदन पर किसी दस्तावेज की कमी का नोटिस तो जारी नहीं हुआ है।",
            ),
            "mr": (
                "पाठपुराव्यासाठी आपले सरकार / महाऑनलाइन टोकन क्रमांक तयार ठेवा.",
                "अर्जावर कागदपत्रांची कमतरता असल्याची कोणतीही सूचना आली आहे का ते तपासा.",
            ),
        },
    ),
    "pds": _LawProfile(
        key="pds",
        search_topic="National Food Security Act 2013 Section 14 grievance redressal Maharashtra ration PDS",
        citations=(
            CivicLawCitation(
                act_name="National Food Security Act, 2013",
                article_or_section="Foodgrain entitlements & internal grievance redressal (Sections 14–16)",
            ),
            CivicLawCitation(
                act_name="Targeted Public Distribution System (Control) Order, 2015",
                article_or_section="Fair price shop obligations & transparency",
            ),
            CivicLawCitation(
                act_name="Maharashtra Right to Public Services Act, 2015",
                article_or_section="Ration card service timelines & appeals",
            ),
        ),
        official_links=(_INDIA_CODE, _AAPLE_SARKAR),
        summary={
            "en": (
                "Ration shop shortages, overcharging, and PDS delays are protected under the National Food "
                "Security Act, 2013 (Sections 14–16 mandate District Grievance Redressal Officers and State Food "
                "Commissions) and the Targeted Public Distribution System (Control) Order, 2015. Eligible households "
                "have a legal right to receive notified quantities at prescribed prices along with a proper receipt "
                "and transparent stock display. Keep your ration card details (masked publicly), purchase dates, "
                "and any receipts ready if you need to escalate to the District Grievance Redressal Officer."
            ),
            "hi": (
                "राशन दुकान में कम मात्रा, अधिक कीमत या वितरण में देरी राष्ट्रीय खाद्य सुरक्षा अधिनियम, 2013 "
                "(धारा 14–16 के तहत जिला शिकायत निवारण अधिकारी व राज्य खाद्य आयोग की व्यवस्था) और लक्षित सार्वजनिक "
                "वितरण प्रणाली नियंत्रण आदेश, 2015 के अंतर्गत आती है। पात्र परिवारों को निर्धारित मात्रा व दर पर राशन "
                "और रसीद पाने का कानूनी अधिकार है। अपील के लिए तारीख और रसीद सुरक्षित रखें।"
            ),
            "mr": (
                "रेशन दुकानातील अपुरे धान्य, जास्त दर किंवा वितरणातील विलंब हे राष्ट्रीय अन्न सुरक्षा अधिनियम, 2013 "
                "(कलम 14–16 अंतर्गत जिल्हा तक्रार निवारण अधिकारी व राज्य अन्न आयोग) आणि सार्वजनिक वितरण प्रणाली "
                "नियंत्रण आदेश, 2015 अंतर्गत येतात. पात्र कुटुंबांना निर्धारित दर व प्रमाणात धान्य आणि पावती "
                "मिळण्याचा कायदेशीर हक्क आहे."
            ),
        },
        rights={
            "en": (
                "Right to prescribed foodgrain quantity, fair price, and printed/digital bill.",
                "Right to escalate unresolved PDS denial to the District Grievance Redressal Officer.",
            ),
            "hi": (
                "निर्धारित मात्रा व दर पर राशन और पक्की रसीद पाने का अधिकार।",
                "शिकायत न सुलझने पर जिला शिकायत निवारण अधिकारी के पास जाने का अधिकार।",
            ),
            "mr": (
                "निर्धारित प्रमाण व दरात धान्य आणि पावती मिळण्याचा हक्क.",
                "तक्रार न सुटल्यास जिल्हा तक्रार निवारण अधिकाऱ्याकडे दाद मागण्याचा हक्क.",
            ),
        },
        things_to_know={
            "en": (
                "Never share OTPs or full Aadhaar numbers with unofficial agents.",
                "Record the shop number/FPS code and exact month of denied entitlement.",
            ),
            "hi": (
                "किसी अनधिकृत व्यक्ति के साथ OTP या पूरा आधार नंबर साझा न करें।",
                "राशन दुकान (FPS) नंबर और प्रभावित महीने का उल्लेख अवश्य करें।",
            ),
            "mr": (
                "कोणत्याही अनधिकृत व्यक्तीला OTP किंवा पूर्ण आधार क्रमांक देऊ नका.",
                "रेशन दुकान क्रमांक (FPS) व संबंधित महिन्याचा उल्लेख करा.",
            ),
        },
    ),
    "safety": _LawProfile(
        key="safety",
        search_topic="Bharatiya Nyaya Sanhita 2023 women child protection citizen safety rights India",
        citations=(
            CivicLawCitation(
                act_name="Constitution of India",
                article_or_section="Article 21 (right to life, dignity & personal safety)",
            ),
            CivicLawCitation(
                act_name="Bharatiya Nyaya Sanhita, 2023",
                article_or_section="Offences affecting public safety, women & children (as applicable by facts)",
            ),
            CivicLawCitation(
                act_name="Protection of Children from Sexual Offences Act, 2012 / Women Protection Laws",
                article_or_section="Mandatory protective handling & confidentiality where applicable",
            ),
        ),
        official_links=(_INDIA_CODE, _NANDED_GOV),
        summary={
            "en": (
                "Safety, harassment, and protection concerns engage the fundamental right to life and personal "
                "dignity under Article 21 of the Constitution of India and, depending on the facts, statutory "
                "protections under the Bharatiya Nyaya Sanhita, 2023 and special women/child-protection laws. "
                "On LokSuno, sensitive safety complaints are marked for mandatory human review with strict "
                "identity-hiding protection and are never auto-closed. If there is immediate physical danger, "
                "call Emergency 112, Women Helpline 181, or Childline 1098 right away rather than waiting for "
                "portal processing."
            ),
            "hi": (
                "सुरक्षा, उत्पीड़न या संरक्षण से जुड़ी शिकायतें संविधान के अनुच्छेद 21 (जीवन, गरिमा व सुरक्षा का अधिकार) "
                "और तथ्यों के अनुसार भारतीय न्याय संहिता, 2023 एवं महिला/बाल संरक्षण कानूनों के अंतर्गत आती हैं। "
                "LokSuno पर ऐसी संवेदनशील शिकायतें गोपनीय पहचान सुरक्षा के साथ अनिवार्य मानवी समीक्षा के लिए भेजी जाती हैं "
                "और स्वतः बंद नहीं की जातीं। तत्काल खतरे की स्थिति में 112, महिला हेल्पलाइन 181 या चाइल्डलाइन 1098 पर कॉल करें।"
            ),
            "mr": (
                "सुरक्षितता, छळ किंवा संरक्षण संबंधित तक्रारी संविधानाच्या कलम 21 (सन्मान व सुरक्षिततेचा हक्क) आणि "
                "तथ्यांनुसार भारतीय न्याय संहिता, 2023 व महिला/बाल संरक्षण कायद्यांखाली येतात. LokSuno वर अशा "
                "संवेदनशील तक्रारी ओळख गोपनीय ठेवून मानवी पुनरावलोकनासाठी पाठवल्या जातात आणि आपोआप बंद होत नाहीत. "
                "तातडीचा धोका असल्यास 112, महिला हेल्पलाइन 181 किंवा चाइल्डलाइन 1098 वर संपर्क साधा."
            ),
        },
        rights={
            "en": (
                "Right to immediate protection, confidential handling, and non-automated human review.",
                "Right to contact 112 / 181 / 1098 anytime without waiting for online portal updates.",
            ),
            "hi": (
                "तत्काल सुरक्षा, गोपनीय जांच और अनिवार्य मानवी समीक्षा का अधिकार।",
                "ऑनलाइन अपडेट की प्रतीक्षा किए बिना 112 / 181 / 1098 पर संपर्क करने का अधिकार।",
            ),
            "mr": (
                "तातडीचे संरक्षण, गोपनीयता आणि अनिवार्य मानवी पुनरावलोकनाचा हक्क.",
                "ऑनलाइन अद्यतनाची वाट न पाहता 112 / 181 / 1098 वर कॉल करण्याचा हक्क.",
            ),
        },
        things_to_know={
            "en": (
                "Your identity and exact location stay masked from public view on sensitive complaints.",
                "Preserve timestamps, messages, or witness details safely for the authorised protection cell.",
            ),
            "hi": (
                "संवेदनशील शिकायतों में आपकी पहचान और सटीक पता सार्वजनिक नहीं किया जाता।",
                "सक्षम संरक्षण प्रकोष्ठ के लिए समय, संदेश या अन्य प्रमाण सुरक्षित रखें।",
            ),
            "mr": (
                "संवेदनशील तक्रारीत तुमची ओळख व अचूक पत्ता सार्वजनिक केला जात नाही.",
                "संबंधित संरक्षण कक्षासाठी वेळ, संदेश किंवा पुरावे सुरक्षित ठेवा.",
            ),
        },
    ),
    "general": _LawProfile(
        key="general",
        search_topic="Maharashtra Right to Public Services Act 2015 citizen grievance appeal Right to Information Act 2005",
        citations=(
            CivicLawCitation(
                act_name="Maharashtra Right to Public Services Act, 2015",
                article_or_section="Notified public service timelines & First / Second Appeal remedies",
            ),
            CivicLawCitation(
                act_name="Right to Information Act, 2005",
                article_or_section="Right to seek status, reasons, and official records",
            ),
            CivicLawCitation(
                act_name="Constitution of India",
                article_or_section="Article 21 & Article 243W / 243G (local civic duties)",
            ),
        ),
        official_links=(_AAPLE_SARKAR, _INDIA_CODE),
        summary={
            "en": (
                "Public civic grievances in Maharashtra are supported by the Maharashtra Right to Public Services "
                "Act, 2015, which promotes time-bound delivery of notified services with a statutory appeal chain, "
                "alongside your right to request action taken reports and records under the Right to Information "
                "Act, 2005. Local bodies also carry constitutional civic obligations under Articles 243G and 243W. "
                "Keep your tracking reference, submission date, and any supporting photographs or receipts handy "
                "so you can track the department SLA and request a review or escalation if needed."
            ),
            "hi": (
                "महाराष्ट्र में नागरिक शिकायतों को महाराष्ट्र लोक सेवा अधिकार अधिनियम, 2015 का समर्थन प्राप्त है, "
                "जो अधिसूचित सेवाओं की समयबद्ध डिलीवरी और अपील प्रक्रिया सुनिश्चित करता है। साथ ही आप सूचना का अधिकार "
                "अधिनियम, 2005 के अंतर्गत की गई कार्रवाई का रिकॉर्ड मांग सकते हैं। समयसीमा (SLA) पर नजर रखने और "
                "जरूरत पड़ने पर अपील के लिए अपना ट्रैकिंग नंबर, तारीख और प्रमाण सुरक्षित रखें।"
            ),
            "mr": (
                "महाराष्ट्रातील नागरी तक्रारींना महाराष्ट्र लोकसेवा हक्क अधिनियम, 2015 चे संरक्षण आहे, ज्यानुसार "
                "अधिसूचित सेवा वेळेत देणे व अपील प्रक्रिया बंधनकारक आहे. तसेच माहितीचा अधिकार अधिनियम, 2005 अंतर्गत "
                "केलेल्या कारवाईचा तपशील मागवता येतो. पाठपुराव्यासाठी व अपिलासाठी तक्रार क्रमांक, तारीख आणि पुरावे "
                "जपून ठेवा."
            ),
        },
        rights={
            "en": (
                "Right to a unique tracking reference, department SLA deadline, and status updates.",
                "Right to dispute incomplete closures and appeal unresolved cases.",
                "Right to request official action records under the Right to Information Act, 2005.",
            ),
            "hi": (
                "ट्रैकिंग नंबर, विभागीय समयसीमा (SLA) और स्थिति अपडेट पाने का अधिकार।",
                "अधूरे समाधान पर आपत्ति दर्ज करने और अपील करने का अधिकार।",
                "सूचना का अधिकार अधिनियम, 2005 के तहत आधिकारिक रिकॉर्ड मांगने का अधिकार।",
            ),
            "mr": (
                "तक्रार क्रमांक, विभागीय मुदत (SLA) आणि स्थिती अद्यतनाचा हक्क.",
                "अपूर्ण निवारणावर आक्षेप नोंदवण्याचा आणि अपील करण्याचा हक्क.",
                "माहितीचा अधिकार अधिनियम, 2005 अंतर्गत अभिलेख मागवण्याचा हक्क.",
            ),
        },
        things_to_know={
            "en": (
                "Always keep a copy of the downloadable PDF receipt for your records.",
                "Check the communication thread regularly in case the department requests clarification.",
            ),
            "hi": (
                "अपने रिकॉर्ड के लिए डाउनलोड करने योग्य PDF रसीद की एक कॉपी सुरक्षित रखें।",
                "यदि विभाग स्पष्टीकरण मांगे तो कम्युनिकेशन थ्रेड की जांच करते रहें।",
            ),
            "mr": (
                "तुमच्या नोंदीसाठी PDF पावतीची प्रत जपून ठेवा.",
                "विभागाने अधिक माहिती मागितली आहे का हे तपासण्यासाठी संदेश विभाग पहा.",
            ),
        },
    ),
}

_CATEGORY_ID_TO_PROFILE: dict[str, str] = {
    "C001": "roads",
    "C002": "roads",
    "C003": "water",
    "C004": "water",
    "C005": "water",
    "C006": "sanitation",
    "C007": "sanitation",
    "C008": "sanitation",
    "C009": "electricity",
    "C010": "electricity",
    "C011": "health",
    "C012": "health",
    "C013": "revenue",
    "C014": "revenue",
    "C015": "general",
    "C016": "roads",
    "C017": "safety",
    "C018": "safety",
    "C019": "general",
    "C020": "general",
    "C021": "roads",
    "C022": "general",
    "C023": "water",
    "C024": "health",
    "C025": "pds",
    "C026": "safety",
    "C027": "sanitation",
    "C028": "general",
    "C029": "general",
    "C030": "health",
}


def _select_profile(req: CivicRightsRequest) -> _LawProfile:
    cid = (req.category_id or "").strip().upper()
    if cid in _CATEGORY_ID_TO_PROFILE:
        return _PROFILES[_CATEGORY_ID_TO_PROFILE[cid]]
    hay = f"{req.category_name or ''} {req.subcategory or ''} {req.title} {req.description}".lower()
    if any(k in hay for k in ("water", "pipeline", "पाणी", "पानी", "jal", "borewell")):
        return _PROFILES["water"]
    if any(k in hay for k in ("pothole", "road", "footpath", "रस्ता", "सड़क", "खड्डा", "bridge")):
        return _PROFILES["roads"]
    if any(
        k in hay for k in ("garbage", "waste", "drain", "sewer", "sanitation", "कचरा", "गटार", "नाली")
    ):
        return _PROFILES["sanitation"]
    if any(
        k in hay for k in ("electric", "streetlight", "street light", "wire", "वीज", "बिजली", "power")
    ):
        return _PROFILES["electricity"]
    if any(k in hay for k in ("ration", "pds", "foodgrain", "रेशन", "राशन")):
        return _PROFILES["pds"]
    if any(k in hay for k in ("certificate", "land", "revenue", "7/12", "दाखला", "जमीन", "प्रमाणपत्र")):
        return _PROFILES["revenue"]
    if any(k in hay for k in ("health", "hospital", "medical", "आरोग्य", "स्वास्थ्य")):
        return _PROFILES["health"]
    if any(
        k in hay
        for k in ("harassment", "women", "child", "threat", "safety", "सुरक्षा", "छळ", "उत्पीड़न")
    ):
        return _PROFILES["safety"]
    return _PROFILES["general"]


def build_safe_rights_query(req: CivicRightsRequest, profile: _LawProfile) -> str:
    """Build a strictly PII-free public search query for Olostep."""
    cat_part = " ".join(p for p in (req.category_name, req.subcategory) if p and p.strip())
    raw = f"{profile.search_topic} {cat_part} Maharashtra" if cat_part else profile.search_topic
    scrubbed, _redacted = scrub_text_for_public_query(raw)
    cleaned = re.sub(r"\s+", " ", scrubbed).strip()[:180]
    return cleaned or profile.search_topic


def _language_name(locale: SupportedLocale) -> str:
    return {"en": "English", "hi": "Hindi (Devanagari script)", "mr": "Marathi (Devanagari script)"}[
        locale
    ]


async def _synthesize_paragraph_with_llm(
    *,
    req: CivicRightsRequest,
    profile: _LawProfile,
    olostep_snippets: list[str],
    ai_settings: AiSupportSettings,
) -> str | None:
    """Ask the configured LLM for ONE concise grounded paragraph in the user's language."""
    if ai_settings.provider not in {"gemini", "openai_compatible", "ollama"}:
        return None
    if ai_settings.provider != "ollama" and not (ai_settings.api_key or "").strip():
        return None
    if not ai_settings.model or ai_settings.model == "unconfigured":
        return None

    lang_label = _language_name(req.locale)
    citations_text = "\n".join(
        f"- {c.act_name}: {c.article_or_section}" for c in profile.citations
    )
    snippets_text = (
        "\n\n".join(s[:700] for s in olostep_snippets[:2])
        if olostep_snippets
        else "(No live web snippet available; rely strictly on the verified statutory list above.)"
    )
    safe_title, _ = scrub_text_for_public_query(req.title or "")
    safe_desc, _ = scrub_text_for_public_query((req.description or "")[:500])

    system_prompt = (
        "You are Sahayak, a civic-rights awareness assistant for LokSuno (Maharashtra, India). "
        f"Reply in {lang_label} with ONE clear, warm, plain-language paragraph of 3 to 5 sentences. "
        "Explain: (1) which exact Act, Article, or Section from the provided context covers this grievance, "
        "(2) the citizen's key rights and appeal/remedy path, and (3) one or two practical things they should know or keep ready. "
        "STRICT RULES: ONLY cite Acts, Articles, or Sections present in the provided statutory list or web excerpts. "
        "Never invent section numbers. Do not use bullet points, markdown, emojis, or greetings. Output only the paragraph text."
    )
    user_prompt = (
        f"Grievance category: {req.category_name or 'General civic issue'} / {req.subcategory or 'General'}\n"
        f"Department: {req.department_name or 'Assigned Department'}\n"
        f"SLA days: {req.sla_days if req.sla_days else 'as notified'}\n"
        f"Summary: {safe_title} — {safe_desc}\n\n"
        f"Verified statutory references:\n{citations_text}\n\n"
        f"Official web excerpts (via Olostep):\n{snippets_text}"
    )

    if ai_settings.provider == "ollama":
        url = f"{ai_settings.ollama_base_url.rstrip('/')}/v1/chat/completions"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        model = ai_settings.ollama_model
    else:
        base = ai_settings.effective_base_url.rstrip("/")
        url = f"{base}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {str(ai_settings.api_key).strip()}",
        }
        model = ai_settings.model

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
        "max_tokens": 420,
    }
    try:
        async with httpx.AsyncClient(timeout=14.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code >= 400:
            logger.warning("Civic rights LLM synthesis returned HTTP %s", resp.status_code)
            return None
        data = resp.json()
        choices = data.get("choices") or []
        content = (
            choices[0].get("message", {}).get("content", "")
            if choices and isinstance(choices[0], dict)
            else ""
        )
        text = re.sub(r"\s+", " ", str(content)).strip()
        if len(text) < 40:
            return None
        return text[:1400]
    except Exception as exc:  # pragma: no cover - defensive fallback
        logger.warning("Civic rights LLM synthesis failed: %s", type(exc).__name__)
        return None


def _prune_cache(now: float) -> None:
    expired = [k for k, (ts, _) in _RESPONSE_CACHE.items() if now - ts > _CACHE_TTL_SECONDS]
    for k in expired:
        _RESPONSE_CACHE.pop(k, None)
    while len(_RESPONSE_CACHE) >= _MAX_CACHE_ENTRIES:
        oldest_key = min(_RESPONSE_CACHE, key=lambda k: _RESPONSE_CACHE[k][0])
        _RESPONSE_CACHE.pop(oldest_key, None)


def clear_civic_rights_cache() -> None:
    """Clear in-process cache (used by tests)."""
    _RESPONSE_CACHE.clear()


async def lookup_civic_rights(
    request: CivicRightsRequest,
    *,
    olostep_client: OlostepClient | None = None,
    ai_settings: AiSupportSettings | None = None,
    enable_llm: bool = True,
) -> CivicRightsResponse:
    """Resolve applicable civic laws, citizen rights, and official links via Olostep + fallback."""
    cfg = ai_settings or get_ai_support_settings()
    profile = _select_profile(request)
    safe_query = build_safe_rights_query(request, profile)

    cache_key = hashlib.sha256(
        f"{profile.key}|{request.locale}|{safe_query}|{request.sla_days or ''}|"
        f"{bool(olostep_client)}".encode()
    ).hexdigest()
    now = time.monotonic()
    cached_entry = _RESPONSE_CACHE.get(cache_key)
    if cached_entry and now - cached_entry[0] <= _CACHE_TTL_SECONDS:
        hit = cached_entry[1]
        if hit.olostep_invoked:
            return hit.model_copy(update={"source_mode": "olostep_cached"})
        return hit

    olostep_invoked = False
    olostep_sources: list[CivicRightsSource] = []
    olostep_snippets: list[str] = []

    if olostep_client is not None:
        try:
            async with olostep_client.lock:
                found = await olostep_client.search_domains(
                    safe_query,
                    hosts=list(OFFICIAL_LEGAL_HOSTS),
                    limit=4,
                )
            olostep_invoked = True
            for notice in found:
                if not is_safe_public_url(notice.url, allowed_hosts=OFFICIAL_LEGAL_HOSTS):
                    continue
                domain = (urlparse(notice.url).hostname or "").lower()
                olostep_sources.append(
                    CivicRightsSource(
                        title=notice.title or domain,
                        url=notice.url,
                        domain=domain,
                        fetched_via="olostep",
                    )
                )
                if len(olostep_sources) >= 3:
                    break
            # Read top page once for grounded statutory text if non-PDF
            if olostep_sources and not olostep_sources[0].url.lower().endswith(".pdf"):
                try:
                    page = await olostep_client.read(olostep_sources[0].url)
                    if page.status_code < 400 and page.markdown.strip():
                        clean_md = re.sub(r"\s+", " ", page.markdown).strip()[:1200]
                        olostep_snippets.append(clean_md)
                except OlostepError as exc:
                    logger.info("Olostep scrape skipped (%s): %s", exc.code, exc)
        except OlostepError as exc:
            logger.warning("Olostep civic-rights search unavailable (%s): %s", exc.code, exc)

    sources = olostep_sources if olostep_sources else list(profile.official_links)
    llm_paragraph: str | None = None
    if enable_llm:
        llm_paragraph = await _synthesize_paragraph_with_llm(
            req=request,
            profile=profile,
            olostep_snippets=olostep_snippets,
            ai_settings=cfg,
        )

    base_paragraph = profile.summary.get(request.locale, profile.summary["en"])
    final_paragraph = llm_paragraph or base_paragraph

    source_mode: Literal["olostep_live", "olostep_cached", "curated_reference"] = (
        "olostep_live" if olostep_sources else "curated_reference"
    )
    response = CivicRightsResponse(
        summary_paragraph=final_paragraph,
        locale=request.locale,
        laws_cited=list(profile.citations),
        key_rights=list(profile.rights.get(request.locale, profile.rights["en"])),
        things_to_know=list(
            profile.things_to_know.get(request.locale, profile.things_to_know["en"])
        ),
        sources=sources,
        source_mode=source_mode,
        olostep_invoked=olostep_invoked,
        llm_synthesized=bool(llm_paragraph),
        privacy_query_used=safe_query,
        disclaimer=_DISCLAIMER.get(request.locale, _DISCLAIMER["en"]),
    )

    _prune_cache(now)
    _RESPONSE_CACHE[cache_key] = (now, response)
    return response
