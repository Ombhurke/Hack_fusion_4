"""Nyaya routing dimension, safety assessment, and minimal follow-up questions.

Preserves the existing Tier 1 / Tier 2 / Tier 3 automation system from
`v4_investigation/policy_decision.py` and adds a separate 4-track routing dimension:
- ORDINARY_MUNICIPAL
- PROTECTED_MUNICIPAL (e.g. dangerous electrical fault — stays municipal!)
- SENSITIVE_LEGAL
- UNCERTAIN_CONFIDENTIAL_REVIEW
"""

from __future__ import annotations

from dataclasses import dataclass

from app.features.nyaya.classifier import HybridSensitiveClassifier
from app.features.nyaya.schemas import (
    FollowUpQuestion,
    NyayaClassificationResult,
    NyayaRoutingDecision,
    NyayaRoutingTrack,
    NyayaSafetyLevel,
    SafetyAssessment,
    SafetyHelplineInfo,
)


@dataclass(frozen=True)
class _TierDecision:
    tier: str
    auto_dispatch_allowed: bool
    auto_close_allowed: bool
    mask_identity: bool


def _classify_automation_tier(
    *,
    priority: str | None = None,
    category_priority: str | None = None,
    is_sensitive: bool = False,
    category_sensitive: bool = False,
    identity_hiding: bool = False,
    category_identity_hiding: bool = False,
    auto_resolution_allowed: bool = False,
    local_require_review: bool = False,
) -> _TierDecision:
    """Mirror of `v4_investigation.policy_decision.classify_automation_tier` (avoids circular import)."""
    eff_prio = (priority or "").strip().upper()
    cat_prio = (category_priority or "").strip().upper()
    if is_sensitive or category_sensitive or identity_hiding or category_identity_hiding or eff_prio == "CRITICAL" or cat_prio == "CRITICAL":
        return _TierDecision(
            tier="TIER_3_PROTECTED",
            auto_dispatch_allowed=False,
            auto_close_allowed=False,
            mask_identity=bool(identity_hiding or category_identity_hiding or is_sensitive or category_sensitive),
        )
    if not auto_resolution_allowed or local_require_review:
        return _TierDecision(
            tier="TIER_2_ASSISTED",
            auto_dispatch_allowed=False,
            auto_close_allowed=False,
            mask_identity=False,
        )
    return _TierDecision(
        tier="TIER_1_AUTONOMOUS",
        auto_dispatch_allowed=True,
        auto_close_allowed=True,
        mask_identity=False,
    )

_HELPLINES_BASE = [SafetyHelplineInfo(label="Emergency Services", number="112")]
_HELPLINE_WOMEN = SafetyHelplineInfo(label="Women Helpline", number="181")
_HELPLINE_CHILD = SafetyHelplineInfo(label="Childline", number="1098")
_HELPLINE_CYBER = SafetyHelplineInfo(label="Cyber Crime Helpline", number="1930")


def build_safety_assessment(
    classification: NyayaClassificationResult,
    language: str = "en",
) -> SafetyAssessment:
    labels = set(classification.concern_labels)
    urgency = set(classification.urgency_signals)
    immediate_danger = (
        "immediate_danger" in urgency
        or "immediate_danger_indic" in urgency
        or "weapon_mentioned" in urgency
    )
    high_risk_label = bool(labels & {"child_protection", "physical_abuse", "domestic_abuse"})

    helplines = list(_HELPLINES_BASE)
    if labels & {"sexual_harassment", "domestic_abuse"}:
        helplines.append(_HELPLINE_WOMEN)
    if "child_protection" in labels:
        helplines.append(_HELPLINE_CHILD)
    if "cyber_harassment" in labels:
        helplines.append(_HELPLINE_CYBER)

    if immediate_danger or ("child_protection" in labels and "minor_involved" in urgency):
        safety_level: NyayaSafetyLevel = "URGENT_ESCALATION"
        urgent_escalation = True
    elif high_risk_label or (labels & {"threats_intimidation", "sexual_harassment"}):
        safety_level = "ELEVATED"
        urgent_escalation = immediate_danger
    elif classification.is_ambiguous and not classification.is_protected_municipal:
        safety_level = "ELEVATED"
        urgent_escalation = False
    else:
        safety_level = "STANDARD"
        urgent_escalation = False

    if language == "hi":
        msg = (
            "यदि आप तुरंत खतरे में हैं तो कृपया तुरंत 112 पर कॉल करें। आपकी शिकायत गोपनीय रखी जाएगी।"
            if urgent_escalation
            else "आपकी शिकायत गोपनीय और सुरक्षित रूप से दर्ज की जाएगी। किसी भी फोटो या सटीक स्थान की आवश्यकता नहीं है।"
        )
    elif language == "mr":
        msg = (
            "तुम्ही तात्काळ धोक्यात असल्यास कृपया लगेच 112 वर कॉल करा. तुमची तक्रार गोपनीय ठेवली जाईल."
            if urgent_escalation
            else "तुमची तक्रार गोपनीय व सुरक्षितपणे नोंदवली जाईल. फोटो किंवा अचूक स्थानाची आवश्यकता नाही."
        )
    else:
        msg = (
            "If you are in immediate danger, please call 112 right now. Your report is kept confidential and escalated for urgent human review."
            if urgent_escalation
            else "Your concern is treated confidentially. Photos and precise GPS location are not required."
        )

    return SafetyAssessment(
        safety_level=safety_level,
        urgent_escalation_required=urgent_escalation,
        immediate_danger_detected=immediate_danger,
        guidance_message=msg,
        helplines=helplines,
    )


def build_minimal_follow_up_questions(
    classification: NyayaClassificationResult,
    routing_track: NyayaRoutingTrack,
    language: str = "en",
) -> list[FollowUpQuestion]:
    """Generate at most 2–3 minimal, respectful, optional questions (no photo/GPS demanded)."""
    if routing_track not in {"SENSITIVE_LEGAL", "UNCERTAIN_CONFIDENTIAL_REVIEW"}:
        return []

    if language == "hi":
        questions = [
            FollowUpQuestion(
                question_id="safe_now",
                prompt="क्या आप इस समय सुरक्षित स्थान पर हैं?",
                optional=True,
            ),
            FollowUpQuestion(
                question_id="preferred_contact_window",
                prompt="क्या कोई सुरक्षित समय है जब अधिकृत समीक्षक आपसे संपर्क कर सके?",
                optional=True,
            ),
        ]
    elif language == "mr":
        questions = [
            FollowUpQuestion(
                question_id="safe_now",
                prompt="तुम्ही सध्या सुरक्षित ठिकाणी आहात का?",
                optional=True,
            ),
            FollowUpQuestion(
                question_id="preferred_contact_window",
                prompt="अधिकृत समीक्षक तुमच्याशी संपर्क साधू शकेल अशी सुरक्षित वेळ कोणती?",
                optional=True,
            ),
        ]
    else:
        questions = [
            FollowUpQuestion(
                question_id="safe_now",
                prompt="Are you in a safe place right now?",
                optional=True,
            ),
            FollowUpQuestion(
                question_id="preferred_contact_window",
                prompt="Is there a safe time or preference for an authorized reviewer to follow up?",
                optional=True,
            ),
        ]

    if routing_track == "UNCERTAIN_CONFIDENTIAL_REVIEW":
        questions.append(
            FollowUpQuestion(
                question_id="confidential_context",
                prompt=(
                    "आप केवल उतना ही साझा कर सकते हैं जितना सहज लगे — क्या आप किसी विभाग या निजी सुरक्षा चिंता की रिपोर्ट कर रहे हैं?"
                    if language == "hi"
                    else "तुम्हाला सोयीस्कर वाटेल तेवढेच सांगा — ही तक्रार नागरी विभागाबद्दल आहे की वैयक्तिक सुरक्षिततेबद्दल?"
                    if language == "mr"
                    else "Share only what you feel comfortable sharing — is this about a municipal service issue or a personal safety/legal concern?"
                ),
                optional=True,
            )
        )

    return questions[:3]


def evaluate_nyaya_routing(
    text: str,
    *,
    classifier: HybridSensitiveClassifier | None = None,
    language: str = "en",
    category_priority: str | None = None,
    category_sensitive: bool = False,
    category_identity_hiding: bool = False,
    auto_resolution_allowed: bool = False,
    local_require_review: bool = False,
) -> NyayaRoutingDecision:
    """Evaluate BOTH existing Tier 1/2/3 AND the separate Nyaya 4-track routing dimension."""
    clf = classifier or HybridSensitiveClassifier()
    classification = clf.classify(
        text,
        language=language,
        category_sensitive=category_sensitive,
        category_identity_hiding=category_identity_hiding,
        category_priority=category_priority,
    )

    # Determine separate 4-track Nyaya routing dimension
    policy_reasons: list[str] = list(classification.reasons)
    if classification.is_sensitive_legal:
        routing_track: NyayaRoutingTrack = "SENSITIVE_LEGAL"
        policy_reasons.append("NYAYA_TRACK:SENSITIVE_LEGAL")
    elif classification.is_ambiguous or classification.ai_failed_or_malformed:
        routing_track = "UNCERTAIN_CONFIDENTIAL_REVIEW"
        policy_reasons.append("NYAYA_TRACK:UNCERTAIN_CONFIDENTIAL_REVIEW")
    elif (
        classification.is_protected_municipal
        or category_sensitive
        or category_identity_hiding
        or (category_priority or "").strip().upper() == "CRITICAL"
    ):
        routing_track = "PROTECTED_MUNICIPAL"
        policy_reasons.append("NYAYA_TRACK:PROTECTED_MUNICIPAL")
    else:
        routing_track = "ORDINARY_MUNICIPAL"
        policy_reasons.append("NYAYA_TRACK:ORDINARY_MUNICIPAL")

    # Existing Tier 1 / Tier 2 / Tier 3 automation tier remains authoritative
    is_protected_any = routing_track in {
        "PROTECTED_MUNICIPAL",
        "SENSITIVE_LEGAL",
        "UNCERTAIN_CONFIDENTIAL_REVIEW",
    }
    tier_decision = _classify_automation_tier(
        priority=category_priority,
        category_priority=category_priority,
        is_sensitive=bool(category_sensitive or routing_track in {"SENSITIVE_LEGAL", "UNCERTAIN_CONFIDENTIAL_REVIEW"}),
        category_sensitive=category_sensitive,
        identity_hiding=bool(category_identity_hiding or routing_track in {"SENSITIVE_LEGAL", "UNCERTAIN_CONFIDENTIAL_REVIEW"}),
        category_identity_hiding=category_identity_hiding,
        auto_resolution_allowed=False if is_protected_any else auto_resolution_allowed,
        local_require_review=local_require_review,
    )

    enters_legal_workflow = routing_track in {"SENSITIVE_LEGAL", "UNCERTAIN_CONFIDENTIAL_REVIEW"}
    safety = build_safety_assessment(classification, language=language)
    follow_ups = build_minimal_follow_up_questions(classification, routing_track, language=language)

    return NyayaRoutingDecision(
        automation_tier=tier_decision.tier,
        routing_track=routing_track,
        requires_confidential_review=enters_legal_workflow,
        enters_legal_workflow=enters_legal_workflow,
        mask_identity=bool(tier_decision.mask_identity or enters_legal_workflow),
        auto_dispatch_allowed=False if enters_legal_workflow else tier_decision.auto_dispatch_allowed,
        auto_close_allowed=False if enters_legal_workflow else tier_decision.auto_close_allowed,
        contractor_allowed=not enters_legal_workflow,
        work_order_allowed=not enters_legal_workflow,
        public_feed_visible=not (enters_legal_workflow or tier_decision.mask_identity),
        auto_duplicate_link_allowed=not enters_legal_workflow,
        voting_allowed=not enters_legal_workflow,
        external_comms_allowed=not enters_legal_workflow,
        classification=classification,
        safety=safety,
        follow_up_questions=follow_ups,
        policy_reasons=list(dict.fromkeys(policy_reasons)),
    )
