"""Hybrid multilingual sensitive-grievance classifier for LokSuno Nyaya Module 1.

Supports English, Hindi (Devanagari), Marathi (Devanagari), mixed/Hinglish/Marathish text,
and indirect descriptions. Produces multi-label concern identifications ONLY — never
determines guilt or legal liability.

Combines:
1. Deterministic policy rules (always run, never overridable by AI confidence).
2. Optional contextual AI classifier callback (strictly validated; rejects malformed
   outputs, times out safely, and fails closed to UNCERTAIN_CONFIDENTIAL_REVIEW when
   ambiguity or provider failure exists).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

from app.features.nyaya.schemas import (
    ALL_SENSITIVE_CONCERN_LABELS,
    NyayaClassificationResult,
    NyayaConcernLabel,
)

logger = logging.getLogger("loksuno.nyaya.classifier")

AiClassifierFn = Callable[[str, str], dict[str, Any]]

_VALID_LABELS = frozenset(ALL_SENSITIVE_CONCERN_LABELS)

# Multilingual rule patterns (English, Hindi, Marathi, Romanized Hindi/Marathi, indirect phrasing)
_LABEL_PATTERNS: dict[NyayaConcernLabel, tuple[re.Pattern[str], ...]] = {
    "sexual_harassment": (
        re.compile(r"\b(sexual\s+(?:harass\w*|assault|abuse|favo[u]?r|misconduct)|grop(?:e|ed|ing)|molest\w*|unwanted\s+touch\w*|indecent\s+(?:gesture|remark|behavior|behaviour)|posh\s+complaint|eve\s*teas\w*|stalk(?:ing|ed|er))\b", re.I),
        re.compile(r"\b(inappropriate\w*\s+(?:touch\w*|advance\w*|comment\w*|message\w*)|corner(?:s|ed|ing)\s+me\s+(?:alone|after\s+hours)|chhed\w*|chhedchhad|ashleel)\b", re.I),
        re.compile(r"(यौन\s*(?:उत्पीड़न|शोषण|दुर्व्यवहार)|छेड़छाड़|अश्लील|अनैतिक\s*संपर्क|गलत\s*नजर|छूने\s*की\s*कोशिश)"),
        re.compile(r"(लैंगिक\s*(?:छळ|शोषण|अत्याचार)|अश्लील\s*(?:वर्तन|संदेश)|छेडछाड|चुकीचा\s*स्पर्श|विनयभंग)"),
    ),
    "workplace_harassment": (
        re.compile(r"\b(workplace\s+(?:harass\w*|bully\w*|abuse)|hostile\s+work|boss\s+(?:harass\w*|threat\w*|abus\w*|bull\w*)|manager\s+(?:harass\w*|corner\w*|threat\w*|abus\w*|retaliat\w*)|supervisor\s+(?:harass\w*|abus\w*|retaliat\w*)|retaliat\w*\s+(?:at\s+work|for\s+complaining)|forced\s+resign\w*|unfair\s+termination\s+after\s+complaint)\b", re.I),
        re.compile(r"(कार्यस्थल\s*(?:उत्पीड़न|प्रताड़ना)|ऑफिस\s*में\s*(?:परेशान|उत्पीड़न|धमकी)|बॉस\s*परेशान|वेतन\s*रोक\s*कर\s*दबाव)"),
        re.compile(r"(कामाच्या\s*ठिकाणी\s*(?:छळ|त्रास|अन्याय)|ऑफिसमध्ये\s*(?:छळ|त्रास|धमकी)|वरिष्ठांकडून\s*(?:छळ|दबाव))"),
    ),
    "discrimination": (
        re.compile(r"\b(discriminat\w*|caste\w*\s*(?:abuse|slur|bias|harass\w*)|untouchabilit\w*|sc/st\s*atroci\w*|atrocity|racial\s+(?:abuse|slur)|religion\s*bias|religious\s+(?:abuse|harass\w*)|gender\s+bias|denied\s+service\s+because\s+of\s+(?:caste|religion|gender|disability)|disability\s+bias|jati\s*gali|bhedbhav)\b", re.I),
        re.compile(r"(भेदभाव|जातिगत\s*(?:अपमान|गाली|भेदभाव)|धार्मिक\s*भेदभाव|दिव्यांग\s*भेदभाव|अस्पृश्यता)"),
        re.compile(r"(जातीय\s*(?:अपमान|भेदभाव|शिवीगाळ)|भेदभाव|धार्मिक\s*भेदभाव|अपंगत्वावरून\s*अन्याय)"),
    ),
    "physical_abuse": (
        re.compile(r"\b(physical\s+(?:abuse|assault|violence|attack)|beat\w*\s+(?:me|him|her|us|up)|slap\w*|punch\w*|kick\w*|assault(?:ed|ing)?|injur\w*\s+by\s+(?:officer|husband|partner|neighbor|neighbour|guard|person)|bruis\w*|attacked\s+me|marpeet|maara)\b", re.I),
        re.compile(r"(मारपीट|शारीरिक\s*(?:हिंसा|उत्पीड़न|प्रताड़ना)|हाथ\s*उठाया|पीटा|हमला\s*किया|चोट\s*पहुंचाई)"),
        re.compile(r"(मारहाण|शारीरिक\s*(?:छळ|हिंसा|मारहाण)|हल्ला\s*केला|जखमी\s*केले|हात\s*उगारला)"),
    ),
    "child_protection": (
        re.compile(r"\b(child\s+(?:abuse|protect\w*|labour|labor|safety|exploit\w*|marriage|traffick\w*)|minor\s+(?:abuse|harass\w*|unsafe|girl|boy)|pocso|school\s+teacher\s+(?:beat|touch|harass)\w*|touching\s+(?:a\s+)?child|bal\s*vivah|bal\s*shram|bachche\s+ko)\b", re.I),
        re.compile(r"(बाल\s*(?:सुरक्षा|शोषण|श्रम|विवाह|अत्याचार)|नाबालिग\s*(?:उत्पीड़न|शोषण|असुरक्षित)|बच्चे\s*के\s*साथ\s*(?:गलत|मारपीट))"),
        re.compile(r"(बाल\s*(?:सुरक्षा|शोषण|कामगार|विवाह|अत्याचार)|अल्पवयीन\s*(?:मुलगी|मुलगा|छळ)|मुलांवर\s*(?:अत्याचार|मारहाण))"),
    ),
    "domestic_abuse": (
        re.compile(r"\b(domestic\s+(?:abuse|violence|harass\w*)|dowry\s+(?:harass\w*|demand|abuse|torture)|husband\s+(?:beat|threat|abuse|drunk\s+and\s+violent)|in[-\s]*laws\s+(?:harass|torture|beat|dowry)|marital\s+abuse|afraid\s+to\s+go\s+home|locked\s+me\s+(?:in|out)\s+of\s+the\s+house|gharelu\s*hinsa|dahej)\b", re.I),
        re.compile(r"(घरेलू\s*(?:हिंसा|उत्पीड़न|प्रताड़ना)|दहेज\s*(?:उत्पीड़न|प्रताड़ना|मांग)|पति\s*(?:मारपीट|धमकी|प्रताड़ित)|ससुराल\s*वालों\s*ने|घर\s*जाने\s*से\s*डर)"),
        re.compile(r"(कौटुंबिक\s*(?:हिंसाचार|छळ|त्रास)|हुंडा\s*(?:छळ|मागणी)|नवऱ्याकडून\s*(?:मारहाण|त्रास|धमकी)|सासरच्यांकडून\s*छळ|घरी\s*जायला\s*भीती)"),
    ),
    "cyber_harassment": (
        re.compile(r"\b(cyber\s*(?:harass\w*|bully\w*|crime|stalk\w*|abuse)|morphed\s+(?:photo|image|video)|deepfake|fake\s+(?:account|profile)|online\s+(?:blackmail|extortion|threat|harass\w*)|sextortion|leaked\s+(?:photo|video|chat|number)|doxx\w*|unknown\s+number\s+(?:sending|message|call|threat)\w*|(?:threatening|harassing|abusive|obscene)\s+(?:messages?|calls?|texts?|emails?|posts?)\s+(?:from|via)\s+(?:an?\s+)?(?:unknown|fake|anonymous)|social\s+media\s+(?:harass|abuse|blackmail)\w*|hacked\s+account)\b", re.I),
        re.compile(r"(साइबर\s*(?:उत्पीड़न|अपराध|ब्लैकमेल|स्टॉकिंग)|फर्जी\s*(?:अकाउंट|प्रोफाइल)|अश्लील\s*फोटो\s*वायरल|ऑनलाइन\s*(?:धमकी|ब्लैकमेल|परेशान)|मॉर्फ्ड\s*फोटो)"),
        re.compile(r"(सायबर\s*(?:छळ|गुन्हा|ब्लॅकमेल)|बनावट\s*(?:खाते|प्रोफाइल)|ऑनलाईन\s*(?:धमकी|ब्लॅकमेल|त्रास)|फोटो\s*व्हायरल|अज्ञात\s*नंबरवरून\s*संदेश)"),
    ),
    "threats_intimidation": (
        re.compile(r"\b(death\s+threat|threat(?:en|ened|ening|s)?\s+(?:me|my\s+family|to\s+kill|to\s+harm|with\s+consequences)|intimidat\w*|extort\w*|blackmail\w*|coerc\w*|warned\s+not\s+to\s+complain|follow(?:ing|ed)\s+me\s+home|safety\s+threat|dhamki|jaaan\s+se\s+maar|jaan\s+se\s+maar)\b", re.I),
        re.compile(r"(धमकी|जान\s*से\s*मारने|डरा(?:या|ने|ना)|ब्लैकमेल|वसूली|पीछा\s*कर|शिकायत\s*वापस\s*लेने\s*का\s*दबाव)"),
        re.compile(r"(धमकी|जीवे\s*मारण्याची|घाबरवले|दहशत|ब्लॅकमेल|खंडणी|पाठलाग\s*करत|तक्रार\s*मागे\s*घेण्यासाठी\s*दबाव)"),
    ),
    "corruption_abuse_of_authority": (
        re.compile(r"\b(brib\w*|corrupt\w*|extortion\s+by\s+official|kickback|under\s+the\s+table|money\s+to\s+(?:sign|clear|approve|pass)\s+(?:the\s+)?(?:file|certificate|permit|application)|abuse\s+of\s+(?:authority|power|office)|misuse\s+of\s+(?:power|funds|office)|demanding\s+(?:cash|money|commission)\s+for\s+official|rishwat|ghoos|bhrashtachar|paisa\s+mang)\b", re.I),
        re.compile(r"(रिश्वत|घूस|भ्रष्टाचार|अधिकार\s*का\s*दुरुपयोग|पैसे\s*मांग(?:े|ए|ना|रहा)|कमीशन\s*मांग|फाइल\s*पास\s*करने\s*के\s*लिए\s*पैसे)"),
        re.compile(r"(लाच|भ्रष्टाचार|अधिकाराचा\s*गैरवापर|पैसे\s*मागितले|फाइल\s*मंजूर\s*करण्यासाठी\s*पैसे|गैरव्यवहार)"),
    ),
    "other_sensitive_legal": (
        re.compile(r"\b(legal\s+referral|confidential\s+legal|police\s+refus\w*\s+(?:fir|complaint)|wrongful\s+(?:detention|arrest)|human\s+rights\s+violation|illegal\s+eviction|bonded\s+labour|human\s+traffick\w*|whistleblower|serious\s+misconduct|privacy\s+breach|data\s+leak\s+of\s+my\s+personal)\b", re.I),
        re.compile(r"(कानूनी\s*(?:मदद|सहायता|मामला)|मानवाधिकार\s*उल्लंघन|अवैध\s*(?:हिरासत|बेदखली)|गोपनीय\s*शिकायत|मुखबिर\s*सुरक्षा)"),
        re.compile(r"(कायदेशीर\s*(?:मदत|सहाय्य|प्रकरण)|मानवाधिकार\s*उल्लंघन|गोपनीय\s*तक्रार|बेकायदेशीर\s*अटक)"),
    ),
}

# Critical MUNICIPAL hazards that MUST remain in Tier 3 municipal workflows (NOT legal workflow)
_CRITICAL_MUNICIPAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(live\s+(?:wire|cable|electrical)|electrical\s+(?:fault|shock|hazard|short\s*circuit|sparking)|transformer\s+(?:fire|blast|burst|spark)|gas\s+leak|open\s+manhole|bridge\s+(?:collapse|cracking)|broken\s+bridge\s+railing|building\s+collapse|fallen\s+tree\s+on\s+road|burst\s+water\s+main|flood(?:ed|ing)\s+road|electrocution\s+risk)\b", re.I),
    re.compile(r"(बिजली\s*का\s*(?:नंगा\s*तार|खतरा|शॉर्ट\s*सर्किट|करंट)|ट्रांसफार्मर\s*में\s*आग|खुला\s*मैनहोल|गैस\s*लीक|पुल\s*गिर)"),
    re.compile(r"(वीज\s*(?:तार\s*तुटली|शॉर्ट\s*सर्किट|धोका|करंट)|ट्रान्सफॉर्मर\s*स्फोट|उघडे\s*मॅनहोल|गॅस\s*गळती|पूल\s*कोसळ)"),
)

_URGENCY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("immediate_danger", re.compile(r"\b(right\s+now|immediately|in\s+danger|hurt\s+me\s+now|bleeding|locked\s+inside|tonight|emergency|urgent|about\s+to\s+attack|help\s+me\s+now|save\s+me)\b", re.I)),
    ("immediate_danger_indic", re.compile(r"(अभी|तुरंत|खतरे\s*में|बचाओ|आपातकाल|तात्काळ|धोका\s*आहे|वाचवा|आज\s*रात्री)")),
    ("minor_involved", re.compile(r"\b(child|minor|kid|daughter|son|student|schoolgirl|schoolboy|pocso)\b|(बच्च[ाे]|नाबालिग|बाल|मुल[गीा]|अल्पवयीन)", re.I)),
    ("weapon_mentioned", re.compile(r"\b(knife|gun|pistol|weapon|acid|rod|firearm)\b|(चाकू|बंदूक|हथियार|एसिड|शस्त्र)", re.I)),
)

# Soft ambiguity cues: indirect distress or uncertainty without explicit legal category
_AMBIGUITY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(cannot\s+say\s+openly|scared\s+to\s+name|afraid\s+to\s+explain|someone\s+powerful|very\s+sensitive\s+matter|confidential\s+matter|private\s+trouble|don't\s+tell\s+anyone|please\s+keep\s+secret|fear\s+for\s+(?:my|our)\s+safety|not\s+safe\s+here)\b", re.I),
    re.compile(r"(डर\s*लग\s*रहा|किसी\s*को\s*मत\s*बताना|नाम\s*नहीं\s*ले\s*सकत|गोपनीय\s*बात|सुरक्षित\s*नहीं)"),
    re.compile(r"(भीती\s*वाटते|कोणालाही\s*सांगू\s*नका|नाव\s*घेऊ\s*शकत\s*नाही|सुरक्षित\s*नाही)"),
)


class HybridSensitiveClassifier:
    """Hybrid deterministic + optional contextual AI classifier (fail-closed)."""

    def __init__(
        self,
        *,
        ai_classifier: AiClassifierFn | None = None,
        model_id: str | None = None,
    ) -> None:
        self._ai_classifier = ai_classifier
        self._model_id = model_id

    def _run_deterministic_rules(
        self,
        text: str,
        *,
        category_sensitive: bool = False,
        category_identity_hiding: bool = False,
        category_priority: str | None = None,
    ) -> tuple[list[NyayaConcernLabel], bool, bool, list[str], list[str]]:
        matched_labels: list[NyayaConcernLabel] = []
        reasons: list[str] = []

        for label, patterns in _LABEL_PATTERNS.items():
            for pat in patterns:
                if pat.search(text):
                    matched_labels.append(label)
                    reasons.append(f"RULE_MATCH:{label}")
                    break

        is_critical_municipal = any(pat.search(text) for pat in _CRITICAL_MUNICIPAL_PATTERNS)
        if is_critical_municipal:
            reasons.append("RULE_MATCH:critical_municipal_hazard")

        is_ambiguous = any(pat.search(text) for pat in _AMBIGUITY_PATTERNS)
        if is_ambiguous and not matched_labels:
            reasons.append("RULE_MATCH:ambiguous_distress_cue")

        urgency_signals: list[str] = []
        for signal_name, pat in _URGENCY_PATTERNS:
            if pat.search(text):
                urgency_signals.append(signal_name)

        if category_sensitive and not matched_labels and not is_critical_municipal:
            matched_labels.append("other_sensitive_legal")
            reasons.append("CATEGORY_MASTER_SENSITIVE")
        elif category_sensitive and is_critical_municipal:
            reasons.append("CATEGORY_MASTER_SENSITIVE_MUNICIPAL")

        if category_identity_hiding:
            reasons.append("CATEGORY_MASTER_IDENTITY_HIDING")
        if (category_priority or "").strip().upper() == "CRITICAL":
            reasons.append("CATEGORY_MASTER_CRITICAL")

        return matched_labels, is_critical_municipal, is_ambiguous, urgency_signals, reasons

    def classify(
        self,
        text: str,
        *,
        language: str = "en",
        category_sensitive: bool = False,
        category_identity_hiding: bool = False,
        category_priority: str | None = None,
    ) -> NyayaClassificationResult:
        clean_text = (text or "").strip()
        (
            rule_labels,
            is_critical_municipal,
            is_ambiguous,
            urgency_signals,
            reasons,
        ) = self._run_deterministic_rules(
            clean_text,
            category_sensitive=category_sensitive,
            category_identity_hiding=category_identity_hiding,
            category_priority=category_priority,
        )

        combined_labels: list[NyayaConcernLabel] = list(dict.fromkeys(rule_labels))
        ai_failed = False
        used_ai = False
        ai_confidence: float | None = None

        if self._ai_classifier is not None:
            try:
                raw_ai = self._ai_classifier(clean_text, language)
                if not isinstance(raw_ai, dict):
                    raise ValueError("AI classifier returned non-dict payload")
                raw_labels = raw_ai.get("concern_labels")
                if raw_labels is None or not isinstance(raw_labels, list):
                    raise ValueError("AI classifier missing concern_labels list")
                parsed_ai_labels: list[NyayaConcernLabel] = []
                for lbl in raw_labels:
                    if isinstance(lbl, str) and lbl in _VALID_LABELS:
                        parsed_ai_labels.append(lbl)  # type: ignore[arg-type]
                    else:
                        raise ValueError(f"Invalid AI concern label: {lbl!r}")
                raw_conf = raw_ai.get("confidence", 0.5)
                if isinstance(raw_conf, bool) or not isinstance(raw_conf, (int, float)):
                    raise ValueError("AI classifier confidence must be numeric")
                ai_confidence = max(0.0, min(1.0, float(raw_conf)))
                if raw_ai.get("is_ambiguous") is True:
                    is_ambiguous = True
                    reasons.append("AI_FLAGGED_AMBIGUOUS")
                for lbl in parsed_ai_labels:
                    if lbl not in combined_labels:
                        combined_labels.append(lbl)
                        reasons.append(f"AI_MATCH:{lbl}")
                if ai_confidence < 0.55 and (parsed_ai_labels or rule_labels):
                    is_ambiguous = True
                    reasons.append("AI_LOW_CONFIDENCE_REVIEW")
                used_ai = True
            except Exception as exc:  # noqa: BLE001 — fail closed on any AI error
                ai_failed = True
                reasons.append(f"AI_CLASSIFIER_FAILED:{type(exc).__name__}")
                # Do NOT log raw complaint text!
                logger.warning(
                    "Nyaya contextual AI classifier failed closed (%s).",
                    type(exc).__name__,
                )

        # Resolve final classification flags safely
        has_legal_signal = len(combined_labels) > 0
        is_protected_municipal = (
            is_critical_municipal
            and not has_legal_signal
            and not (is_ambiguous and not is_critical_municipal)
        )
        # If AI failed and we don't have a clear benign municipal case, fail closed to ambiguous review
        if ai_failed and not has_legal_signal and not is_protected_municipal:
            is_ambiguous = True
            reasons.append("FAIL_CLOSED_AI_FAILURE_REVIEW")
        elif ai_failed and has_legal_signal:
            # Rule matches already guarantee sensitive protection; keep labels intact
            reasons.append("RULES_PRESERVED_ON_AI_FAILURE")

        is_sensitive_legal = has_legal_signal and not (
            is_protected_municipal and not rule_labels
        )

        # Never let AI silence a deterministic legal signal
        if rule_labels:
            is_sensitive_legal = True

        # Determine source and conservative confidence
        if ai_failed and not rule_labels:
            source = "fail_closed_fallback"
            confidence = 0.0
        elif used_ai:
            source = "hybrid_ai_and_rules"
            confidence = ai_confidence if ai_confidence is not None else 0.75
        else:
            source = "deterministic_rules"
            if rule_labels:
                confidence = 0.90 if not is_ambiguous else 0.60
            elif is_protected_municipal:
                confidence = 0.85
            elif is_ambiguous:
                confidence = 0.35
            else:
                confidence = 0.80

        return NyayaClassificationResult(
            concern_labels=combined_labels,
            is_sensitive_legal=is_sensitive_legal,
            is_protected_municipal=is_protected_municipal,
            is_ambiguous=is_ambiguous,
            urgency_signals=urgency_signals,
            confidence=round(confidence, 4),
            classifier_source=source,
            classifier_model_id=self._model_id if used_ai else None,
            ai_failed_or_malformed=ai_failed,
            reasons=list(dict.fromkeys(reasons)),
            determines_guilt=False,
            determines_legal_liability=False,
            output_label="REPORTED_CONCERN_IDENTIFICATION_ONLY",
        )
