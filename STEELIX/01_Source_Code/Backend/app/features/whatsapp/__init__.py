"""Shared provider-neutral WhatsApp integration package (Twilio + Meta Cloud API)."""

from app.features.whatsapp.correlation import (
    CitizenVerificationParseResult,
    ContractorCorrelationResult,
    OpenContractorDispatch,
    PendingVerificationCycle,
    correlate_citizen_verification_reply,
    correlate_contractor_reply,
)
from app.features.whatsapp.meta_webhook import (
    NormalizedMetaInboundMessage,
    NormalizedMetaMediaItem,
    NormalizedMetaStatusEvent,
    ParsedMetaWebhookEnvelope,
    parse_meta_webhook_payload,
)
from app.features.whatsapp.router import router as whatsapp_router
from app.features.whatsapp.schemas import (
    CitizenWhatsAppPreferencesDTO,
    ProviderSendResult,
    WhatsAppConfigStatus,
    WhatsAppProvider,
    normalize_e164,
)
from app.features.whatsapp.service import (
    WhatsAppBudgetState,
    WhatsAppCoordinationService,
    check_budget_and_rate_limits,
    map_meta_status,
    map_twilio_status,
    select_dispatch_channels,
    should_advance_delivery_status,
)
from app.features.whatsapp.signature import (
    compute_meta_signature,
    compute_twilio_signature,
    is_allowed_meta_media_url,
    is_allowed_twilio_media_url,
    verify_meta_hub_challenge,
    verify_meta_signature,
    verify_twilio_signature,
)
from app.features.whatsapp.transport import (
    DisabledWhatsAppTransport,
    HttpxMetaCloudWhatsAppTransport,
    HttpxTwilioWhatsAppTransport,
    WhatsAppTransport,
    active_whatsapp_unit_cost_usd,
    build_whatsapp_transport,
    get_whatsapp_config_status,
)

__all__ = [
    "CitizenVerificationParseResult",
    "CitizenWhatsAppPreferencesDTO",
    "ContractorCorrelationResult",
    "DisabledWhatsAppTransport",
    "HttpxMetaCloudWhatsAppTransport",
    "HttpxTwilioWhatsAppTransport",
    "NormalizedMetaInboundMessage",
    "NormalizedMetaMediaItem",
    "NormalizedMetaStatusEvent",
    "OpenContractorDispatch",
    "ParsedMetaWebhookEnvelope",
    "PendingVerificationCycle",
    "ProviderSendResult",
    "TwilioWhatsAppTransport",
    "WhatsAppBudgetState",
    "WhatsAppConfigStatus",
    "WhatsAppCoordinationService",
    "WhatsAppProvider",
    "WhatsAppTransport",
    "active_whatsapp_unit_cost_usd",
    "build_whatsapp_transport",
    "check_budget_and_rate_limits",
    "compute_meta_signature",
    "compute_twilio_signature",
    "correlate_citizen_verification_reply",
    "correlate_contractor_reply",
    "get_whatsapp_config_status",
    "is_allowed_meta_media_url",
    "is_allowed_twilio_media_url",
    "map_meta_status",
    "map_twilio_status",
    "normalize_e164",
    "parse_meta_webhook_payload",
    "select_dispatch_channels",
    "should_advance_delivery_status",
    "verify_meta_hub_challenge",
    "verify_meta_signature",
    "verify_twilio_signature",
    "whatsapp_router",
]
