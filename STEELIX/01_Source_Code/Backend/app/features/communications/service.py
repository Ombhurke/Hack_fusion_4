"""Authoritative communication orchestrator & worker acknowledgement state machine."""

from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime
from urllib.parse import urlencode

from app.core.config import Settings, get_settings
from app.features.ai_case.guardrails import redact_secrets
from app.features.communications.n8n_client import (
    CommunicationRepository,
    InMemoryCommunicationRepository,
    N8nDispatchError,
    N8nWebhookClient,
    StoredDeliveryLog,
    StoredWorkerAckState,
)
from app.features.communications.postgres_repository import PostgresCommunicationRepository
from app.features.communications.recipient_resolver import (
    PostgresRecipientResolver,
    RecipientResolverPort,
)
from app.features.communications.schemas import (
    STOP_ESCALATION_STATES,
    TERMINAL_ACK_STATES,
    CommunicationEventAck,
    CommunicationEventPayload,
    CommunicationReadinessResponse,
    DeliveryStatusWebhookRequest,
    DeliveryStatusWebhookResponse,
    ElevenLabsCallOutcomeRequest,
    EscalationRequest,
    EscalationResponse,
    RecordWorkerAckRequest,
    RecordWorkerAckResponse,
    ResolveDispatchRequest,
    ResolveDispatchResponse,
    VerifyWebhookRequest,
    VerifyWebhookResponse,
    WorkerAckState,
    WorkerAckStateResponse,
)
from app.features.communications.security import (
    is_within_contact_hours,
    issue_action_token,
    normalize_e164_phone,
    verify_action_token,
    verify_n8n_webhook_signature,
)

logger = logging.getLogger("loksuno.communications")

_WHATSAPP_KEYWORD_MAP: dict[str, WorkerAckState] = {
    "ACCEPT": "ACCEPTED",
    "YES": "ACCEPTED",
    "ACCEPTED": "ACCEPTED",
    "DECLINE": "DECLINED",
    "NO": "DECLINED",
    "DECLINED": "DECLINED",
    "CLARIFY": "CLARIFICATION_REQUESTED",
    "HELP": "CLARIFICATION_REQUESTED",
    "QUESTION": "CLARIFICATION_REQUESTED",
}

_ELEVENLABS_RESULT_MAP: dict[str, WorkerAckState] = {
    "ACCEPTED": "ACCEPTED",
    "DECLINED": "DECLINED",
    "REQUEST_CLARIFICATION": "CLARIFICATION_REQUESTED",
    "NO_RESPONSE": "NO_RESPONSE",
    "CALL_NOT_ANSWERED": "NO_RESPONSE",
    "CALL_FAILED": "FAILED",
    "UNCERTAIN_RESPONSE": "ESCALATED",
}

_PHONE_RE = re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")


def _check_meta_template_approved(
    settings: Settings, template_name: str, template_language: str
) -> bool:
    """Verify exact Meta template approval status read-only; fail closed on pending/error."""
    import httpx

    tok = (getattr(settings, "meta_whatsapp_access_token", None) or "").strip()
    waba_id = (getattr(settings, "meta_whatsapp_business_account_id", None) or "").strip()
    graph_ver = (getattr(settings, "meta_whatsapp_graph_api_version", None) or "v27.0").strip()
    if not tok or not waba_id or not template_name:
        return False
    try:
        url = (
            f"https://graph.facebook.com/{graph_ver}/{waba_id}/message_templates"
            f"?name={template_name}&fields=name,status,language"
        )
        resp = httpx.get(url, headers={"Authorization": f"Bearer {tok}"}, timeout=6.0)
        if resp.status_code != 200:
            return False
        for row in resp.json().get("data", []):
            if (
                str(row.get("name") or "") == template_name
                and str(row.get("language") or "") == template_language
                and str(row.get("status") or "").upper() == "APPROVED"
            ):
                return True
        return False
    except Exception:
        return False


def _redact_note(raw: str | None, *, max_len: int = 400) -> str | None:
    if not raw:
        return None
    cleaned = redact_secrets(raw)
    cleaned = _PHONE_RE.sub("[redacted-phone]", cleaned)
    return " ".join(cleaned.split()).strip()[:max_len] or None


class CommunicationOrchestrationService:
    """Single source of truth for multi-channel notification events & worker ack state."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        repository: CommunicationRepository | None = None,
        n8n_client: N8nWebhookClient | None = None,
        resolver: RecipientResolverPort | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        use_postgres = bool(
            (self._settings.database_url or "").strip() and self._settings.app_env != "test"
        )
        self._repo: CommunicationRepository = (
            repository
            if repository is not None
            else (
                PostgresCommunicationRepository(self._settings)
                if use_postgres
                else InMemoryCommunicationRepository()
            )
        )
        self._n8n = n8n_client or N8nWebhookClient(self._settings)
        self._resolver: RecipientResolverPort | None = (
            resolver
            if resolver is not None
            else (PostgresRecipientResolver(self._settings) if use_postgres else None)
        )

    def verify_inbound_webhook(
        self,
        request: VerifyWebhookRequest,
        *,
        now_epoch: int | None = None,
    ) -> VerifyWebhookResponse:
        """Verify `X-LokSuno-Signature` and enforce durable payload-hash idempotency.

        Never logs raw signature, secret, raw body, or PII.
        """
        raw_bytes = request.raw_body.encode("utf-8")
        ts, body_sha256 = verify_n8n_webhook_signature(
            secret=self._settings.n8n_webhook_secret,
            raw_body=raw_bytes,
            signature_header=request.signature_header,
            now_epoch=now_epoch,
        )
        duplicate = self._repo.record_verified_webhook(
            event_id=request.event_id,
            body_sha256=body_sha256,
            verified_timestamp=ts,
            correlation_id=request.correlation_id,
        )
        logger.info(
            "webhook_hmac_verified event_id=%s duplicate=%s ts=%s",
            request.event_id,
            duplicate,
            ts,
        )
        return VerifyWebhookResponse(
            valid=True,
            duplicate=duplicate,
            event_id=request.event_id,
            verified_timestamp=ts,
            body_sha256=body_sha256,
        )

    def resolve_dispatch(
        self,
        request: ResolveDispatchRequest,
        *,
        at_time: datetime | None = None,
    ) -> ResolveDispatchResponse:
        """Resolve an authorized recipient live from PostgreSQL (never trusts caller contacts)."""
        if self._resolver is None:
            return ResolveDispatchResponse(
                allowed=False,
                audience=request.audience,
                channel=request.channel,
                skip_reason="BLOCKED_RESOLVER_UNCONFIGURED",
                detail="DATABASE_URL is not configured for live recipient resolution.",
            )
        if request.audience == "citizen":
            if not request.grievance_id:
                raise ValueError("grievance_id is required for citizen resolution.")
            decision = self._resolver.resolve_citizen(
                grievance_id=uuid.UUID(request.grievance_id),
                channel=request.channel,
                event_kind=request.event_kind,
                at_time=at_time,
            )
        elif request.audience == "officer":
            if not request.grievance_id:
                raise ValueError("grievance_id is required for officer resolution.")
            decision = self._resolver.resolve_officer(
                grievance_id=uuid.UUID(request.grievance_id),
                channel=request.channel,
                escalate_if_missing=request.escalate_if_missing,
                at_time=at_time,
            )
        elif request.audience == "field_delegate":
            if not request.delegation_id:
                raise ValueError("delegation_id is required for field_delegate resolution.")
            decision = self._resolver.resolve_field_delegate(
                delegation_id=uuid.UUID(request.delegation_id),
                channel=request.channel,
                at_time=at_time,
            )
        else:
            if not request.contractor_assignment_id:
                raise ValueError("contractor_assignment_id is required for contractor resolution.")
            decision = self._resolver.resolve_contractor(
                contractor_assignment_id=uuid.UUID(request.contractor_assignment_id),
                channel=request.channel,
                at_time=at_time,
            )

        action_links: dict[str, str] = {}
        if (
            decision.allowed
            and decision.audience == "contractor"
            and decision.assignment_id
            and decision.recipient_id
        ):
            action_links = self.build_signed_action_links(
                assignment_id=decision.assignment_id,
                worker_id=decision.recipient_id,
            )

        app_base = (
            (
                getattr(self._settings, "frontend_base_url", None)
                or self._settings.public_app_base_url
                or self._settings.contractor_portal_base_url
                or "http://127.0.0.1:5173"
            )
            .strip()
            .rstrip("/")
        )
        receipt_url: str | None = None
        track_url: str | None = None
        portal_url: str | None = None
        env_name = (self._settings.app_env or "").strip().lower()
        is_local_app = any(h in app_base.lower() for h in ("127.0.0.1", "localhost", "0.0.0.0"))
        status_upper = str(decision.status or "").upper()
        is_terminal_resolved = status_upper in {"RESOLVED", "CLOSED"}
        if (
            decision.allowed
            and decision.audience == "citizen"
            and decision.tracking_ref
            and not (env_name in {"production", "staging"} and is_local_app)
        ):
            track_url = f"{app_base}/track?{urlencode({'ref': decision.tracking_ref})}"
            # Rule: citizen receives the signed feedback/receipt link ONLY after
            # official resolution/closure, never during ordinary progress updates.
            if is_terminal_resolved:
                try:
                    from app.features.contractor_automation.service import (
                        issue_citizen_receipt_link,
                    )

                    receipt_url = issue_citizen_receipt_link(
                        self._settings, tracking_ref=decision.tracking_ref
                    )
                except Exception:
                    receipt_url = None
        if decision.allowed and decision.audience == "contractor" and decision.assignment_id:
            try:
                from app.features.contractor_automation.service import issue_contractor_portal_link

                portal_url = issue_contractor_portal_link(
                    self._settings, assignment_id=decision.assignment_id
                )
            except Exception:
                portal_url = None

        def _clean_wa_var(val: str | None, *, max_len: int = 500) -> str:
            return " ".join(str(val or "").split()).strip()[:max_len] or "N/A"

        template_body_params: list[str] = []
        if decision.allowed and request.channel == "whatsapp":
            status_val = str(decision.status or "UPDATED").upper()
            if request.audience == "contractor":
                req_act = (
                    decision.required_action
                    or "Confirm assignment and upload completion proof."
                )
                parts = [req_act]
                if decision.safe_summary:
                    parts.append(f"Work: {decision.safe_summary}")
                if decision.location_text:
                    parts.append(f"Location: {decision.location_text}")
                if decision.map_url:
                    parts.append(f"Map: {decision.map_url}")
                if decision.visit_window:
                    parts.append(f"Visit: {decision.visit_window}")
                if decision.deadline_at:
                    parts.append(f"Deadline: {decision.deadline_at.strftime('%Y-%m-%d %H:%M UTC')}")
                if portal_url:
                    parts.append(f"Portal: {portal_url}")
                template_body_params = [
                    _clean_wa_var(decision.tracking_ref or decision.grievance_id, max_len=64),
                    _clean_wa_var(decision.assignment_id, max_len=80),
                    _clean_wa_var(" | ".join(parts), max_len=900),
                ]
            else:
                ctx_parts = [
                    decision.safe_summary
                    or f"Update on grievance {decision.tracking_ref or ''}."
                ]
                if status_val in {"RESOLVED", "CLOSED"} and receipt_url:
                    ctx_parts.append(f"Confirm resolution and rate the work: {receipt_url}")
                elif track_url:
                    ctx_parts.append(f"Track progress: {track_url}")
                template_body_params = [
                    _clean_wa_var(decision.tracking_ref or decision.grievance_id, max_len=64),
                    _clean_wa_var(status_val, max_len=40),
                    _clean_wa_var(" ".join(ctx_parts), max_len=900),
                ]

        tpl_name: str | None = None
        tpl_approved = False
        tpl_lang = getattr(self._settings, "meta_whatsapp_template_language", "en") or "en"
        if request.channel == "whatsapp":
            if request.audience == "contractor":
                tpl_name = (
                    getattr(self._settings, "meta_whatsapp_template_contractor_name", None) or ""
                ).strip() or None
            else:
                tpl_name = (
                    getattr(self._settings, "meta_whatsapp_template_status_name", None) or ""
                ).strip() or None
            if tpl_name:
                tpl_approved = _check_meta_template_approved(self._settings, tpl_name, tpl_lang)

        resend_from = (self._settings.resend_from_email or "").strip().lower()
        email_provider = (
            "resend"
            if (
                (self._settings.resend_api_key or "").strip()
                and resend_from
                and not resend_from.endswith("@gmail.com")
            )
            else "gmail_oauth2"
        )
        is_citizen = decision.audience == "citizen"
        return ResolveDispatchResponse(
            allowed=decision.allowed,
            audience=decision.audience,
            channel=decision.channel,
            skip_reason=decision.skip_reason,
            detail=decision.detail,
            recipient_id=decision.recipient_id,
            recipient_name=decision.recipient_name,
            recipient_email=decision.recipient_email,
            recipient_phone_e164=decision.recipient_phone_e164,
            language=decision.language,
            grievance_id=decision.grievance_id,
            tracking_ref=decision.tracking_ref,
            status=decision.status,
            updated_at=decision.updated_at,
            assignment_id=None if is_citizen else decision.assignment_id,
            work_order_number=None if is_citizen else decision.work_order_number,
            is_sensitive=decision.is_sensitive,
            identity_hiding=decision.identity_hiding,
            safe_subject=decision.safe_subject,
            safe_summary=decision.safe_summary,
            department_name=decision.department_name,
            location_text=None if is_citizen else decision.location_text,
            map_url=None if is_citizen else decision.map_url,
            portal_url=None if is_citizen else portal_url,
            required_action=None if is_citizen else decision.required_action,
            visit_window=None if is_citizen else decision.visit_window,
            deadline_at=decision.deadline_at,
            track_url=track_url,
            receipt_url=receipt_url if is_citizen else None,
            template_name=tpl_name,
            template_language=tpl_lang,
            template_approved=tpl_approved,
            template_body_params=template_body_params,
            within_24h_window=False,
            phone_number_id=(
                getattr(self._settings, "meta_whatsapp_phone_number_id", None) or None
            ),
            agent_id=(
                None
                if is_citizen
                else (
                    self._settings.elevenlabs_agent_id
                    or getattr(self._settings, "voice_elevenlabs_agent_id", None)
                    or None
                )
            ),
            agent_phone_number_id=(
                None
                if is_citizen
                else (
                    self._settings.elevenlabs_agent_phone_number_id
                    or getattr(self._settings, "voice_elevenlabs_phone_number_id", None)
                    or None
                )
            ),
            voice_case_ref=(
                None
                if is_citizen
                else (decision.work_order_number or decision.tracking_ref or decision.assignment_id)
            ),
            voice_case_version=None if is_citizen else "1",
            voice_cycle_id=(
                None if is_citizen else (decision.assignment_id or decision.grievance_id)
            ),
            email_provider=email_provider,
            action_links=action_links,
        )

    def build_signed_action_links(
        self,
        *,
        assignment_id: str,
        worker_id: str,
    ) -> dict[str, str]:
        """Generate expiring signed ACCEPT/DECLINE/CLARIFY links (never bare IDs)."""
        secret = (self._settings.communications_action_token_secret or "").strip()
        if not secret or len(secret) < 16:
            return {}
        base = (self._settings.public_api_base_url or "").strip().rstrip("/")
        env_name = (self._settings.app_env or "").strip().lower()
        is_local_api = not base or any(
            h in base.lower() for h in ("127.0.0.1", "localhost", "0.0.0.0")
        )
        if env_name in {"production", "staging"} and is_local_api:
            return {}
        if not base:
            base = "http://127.0.0.1:8000"
        ttl = int(self._settings.communications_action_token_ttl_hours or 24)
        links: dict[str, str] = {}
        for action in ("ACCEPT", "DECLINE", "CLARIFY"):
            token = issue_action_token(
                secret=secret,
                assignment_id=assignment_id,
                worker_id=worker_id,
                action=action,
                ttl_hours=ttl,
            )
            links[action.lower()] = (
                f"{base}/api/v1/communications/worker-action?{urlencode({'token': token})}"
            )
        return links

    def emit_event(self, payload: CommunicationEventPayload) -> CommunicationEventAck:
        """Idempotently record an event and dispatch according to feature flag."""
        existing = self._repo.get_event(payload.event_id)
        if existing is not None:
            st = (
                self._repo.get_worker_state(payload.assignment_id)
                if payload.assignment_id
                else None
            )
            return CommunicationEventAck(
                event_id=payload.event_id,
                correlation_id=str(existing.get("correlation_id") or payload.correlation_id),
                event_type=str(existing.get("event_type") or payload.event_type),
                orchestrator_mode=self._settings.communication_orchestrator_mode,
                dispatch_status=existing.get("dispatch_status", "PENDING"),
                duplicate=True,
                assignment_id=payload.assignment_id,
                acknowledgement_status=st.acknowledgement_status if st else None,
                detail="Duplicate event_id ignored idempotently.",
            )

        # Safety invariants: NEVER route citizen events to voice calls or worker templates.
        if payload.recipient_type == "citizen" and (
            "voice" in payload.event_type.lower()
            or payload.event_type.lower().startswith("worker.")
        ):
            raise ValueError(
                "Citizen recipients cannot receive worker assignment or voice-call events."
            )

        # Initialize or preserve authoritative worker state on assignment events.
        current_state: StoredWorkerAckState | None = None
        if payload.recipient_type == "worker" and payload.assignment_id:
            current_state = self._repo.get_worker_state(payload.assignment_id)
            if current_state is None:
                phone_e164 = normalize_e164_phone(payload.recipient.phone)
                current_state = StoredWorkerAckState(
                    assignment_id=payload.assignment_id,
                    work_order_id=payload.work_order_id,
                    grievance_id=payload.grievance.id,
                    worker_id=payload.recipient.id,
                    worker_name=payload.recipient.name,
                    worker_email=payload.recipient.email,
                    worker_phone_e164=phone_e164,
                    whatsapp_opt_in=bool(payload.recipient.whatsapp_opt_in),
                    acknowledgement_status="PENDING",
                    delivery_status="QUEUED",
                    updated_at=datetime.now(UTC),
                )
                self._repo.save_worker_state(current_state)
            if not payload.action_links:
                signed = self.build_signed_action_links(
                    assignment_id=payload.assignment_id,
                    worker_id=payload.recipient.id,
                )
                if signed:
                    payload = payload.model_copy(update={"action_links": signed})

        mode = self._settings.communication_orchestrator_mode
        dispatch_status = "LOCAL_PYTHON"
        detail: str | None = None
        if mode == "python":
            dispatch_status = "LOCAL_PYTHON"
            detail = "Event persisted locally; Python remains active delivery owner."
        elif mode == "shadow":
            if self._n8n.is_configured:
                try:
                    self._n8n.dispatch_event(payload)
                    dispatch_status = "SHADOW_LOGGED"
                    detail = "Mirrored to n8n in shadow mode without switching primary owner."
                except N8nDispatchError as exc:
                    dispatch_status = "PENDING"
                    detail = f"Shadow dispatch queued for retry: {exc.code}"
            else:
                dispatch_status = "SHADOW_LOGGED"
                detail = "Shadow mode logged locally (N8N_WEBHOOK_URL unconfigured)."
        else:  # mode == "n8n"
            try:
                self._n8n.dispatch_event(payload)
                dispatch_status = "DISPATCHED"
                detail = "Dispatched to n8n Central Notification Router."
            except N8nDispatchError as exc:
                dispatch_status = "PENDING" if exc.retryable else "FAILED"
                detail = f"{exc.code}: {exc.detail}"

        self._repo.save_event(
            payload.event_id,
            {
                "event_id": payload.event_id,
                "correlation_id": payload.correlation_id,
                "event_type": payload.event_type,
                "recipient_type": payload.recipient_type,
                "assignment_id": payload.assignment_id,
                "work_order_id": payload.work_order_id,
                "grievance_id": payload.grievance.id,
                "dispatch_status": dispatch_status,
                "detail": detail,
                "created_at": datetime.now(UTC).isoformat(),
            },
        )
        return CommunicationEventAck(
            event_id=payload.event_id,
            correlation_id=payload.correlation_id,
            event_type=payload.event_type,
            orchestrator_mode=mode,
            dispatch_status=dispatch_status,  # type: ignore[arg-type]
            duplicate=False,
            assignment_id=payload.assignment_id,
            acknowledgement_status=current_state.acknowledgement_status if current_state else None,
            detail=detail,
        )

    def get_worker_state(
        self,
        assignment_id: str,
        *,
        at_time: datetime | None = None,
    ) -> WorkerAckStateResponse:
        st = self._repo.get_worker_state(assignment_id)
        if st is None:
            now = datetime.now(UTC)
            return WorkerAckStateResponse(
                assignment_id=assignment_id,
                acknowledgement_status="PENDING",
                delivery_status="QUEUED",
                should_stop_escalation=False,
                can_send_whatsapp=False,
                can_initiate_voice_call=False,
                within_contact_hours=is_within_contact_hours(self._settings, at_time=at_time),
                updated_at=now,
            )
        stop = st.acknowledgement_status in STOP_ESCALATION_STATES
        within_hours = is_within_contact_hours(self._settings, at_time=at_time)
        can_wa = (
            not stop and bool(st.whatsapp_opt_in) and bool(st.worker_phone_e164) and within_hours
        )
        auto_calling = bool(getattr(self._settings, "automated_contractor_calling_enabled", False))
        can_call = (
            auto_calling
            and not stop
            and bool(st.worker_phone_e164)
            and within_hours
            and st.acknowledgement_status != "CALL_INITIATED"
        )
        return WorkerAckStateResponse(
            assignment_id=st.assignment_id,
            work_order_id=st.work_order_id,
            grievance_id=st.grievance_id,
            worker_id=st.worker_id,
            worker_name=st.worker_name,
            worker_phone_e164=st.worker_phone_e164,
            whatsapp_opt_in=st.whatsapp_opt_in,
            acknowledgement_status=st.acknowledgement_status,
            delivery_status=st.delivery_status,
            last_channel=st.last_channel,
            should_stop_escalation=stop,
            can_send_whatsapp=can_wa,
            can_initiate_voice_call=can_call,
            within_contact_hours=within_hours,
            reassignment_required=st.reassignment_required,
            officer_alert_required=st.officer_alert_required,
            clarification_note=st.clarification_note,
            escalation_reason=st.escalation_reason,
            provider_message_id=st.provider_message_id,
            twilio_call_sid=st.twilio_call_sid,
            elevenlabs_conversation_id=st.elevenlabs_conversation_id,
            decision_source=st.decision_source,
            decided_at=st.decided_at,
            version=st.version,
            updated_at=st.updated_at,
        )

    def record_delivery_status(
        self, payload: DeliveryStatusWebhookRequest
    ) -> DeliveryStatusWebhookResponse:
        """Record channel delivery tracking WITHOUT conflating delivery with acceptance."""
        if self._repo.has_delivery_log(payload.idempotency_key):
            st = (
                self._repo.get_worker_state(payload.assignment_id)
                if payload.assignment_id
                else None
            )
            return DeliveryStatusWebhookResponse(
                recorded=False,
                duplicate=True,
                assignment_id=payload.assignment_id,
                delivery_status=payload.delivery_status,
                acknowledgement_status=st.acknowledgement_status if st else None,
            )

        now = datetime.now(UTC)
        st = self._repo.get_worker_state(payload.assignment_id) if payload.assignment_id else None
        if st is not None:
            st.delivery_status = payload.delivery_status
            st.last_channel = payload.channel
            if payload.provider_message_id:
                st.provider_message_id = payload.provider_message_id
            if payload.call_sid:
                st.twilio_call_sid = payload.call_sid
            if payload.conversation_id:
                st.elevenlabs_conversation_id = payload.conversation_id
            # Only advance pre-decision progress markers; NEVER mark ACCEPTED on delivery/open!
            if (
                payload.acknowledgement_progress
                in {"EMAIL_SENT", "WHATSAPP_SENT", "CALL_INITIATED"}
                and st.acknowledgement_status not in STOP_ESCALATION_STATES
            ):
                st.acknowledgement_status = payload.acknowledgement_progress
            elif (
                payload.acknowledgement_progress == "FAILED"
                and st.acknowledgement_status not in STOP_ESCALATION_STATES
            ):
                st.acknowledgement_status = "FAILED"
                st.officer_alert_required = True
            st.version += 1
            st.updated_at = now
            self._repo.save_worker_state(st)

        self._repo.append_delivery_log(
            StoredDeliveryLog(
                id=uuid.uuid4(),
                idempotency_key=payload.idempotency_key,
                event_id=payload.event_id,
                assignment_id=payload.assignment_id,
                work_order_id=payload.work_order_id,
                grievance_id=payload.grievance_id,
                recipient_id=payload.recipient_id,
                communication_channel=payload.channel,
                delivery_status=payload.delivery_status,
                acknowledgement_status=st.acknowledgement_status if st else None,
                provider_message_id=payload.provider_message_id,
                call_sid=payload.call_sid,
                conversation_id=payload.conversation_id,
                error_code=payload.error_code,
                error_summary=_redact_note(payload.error_summary),
                correlation_id=payload.correlation_id,
                created_at=now,
            )
        )
        return DeliveryStatusWebhookResponse(
            recorded=True,
            duplicate=False,
            assignment_id=payload.assignment_id,
            delivery_status=payload.delivery_status,
            acknowledgement_status=st.acknowledgement_status if st else None,
        )

    def record_worker_acknowledgement(
        self,
        assignment_id: str,
        payload: RecordWorkerAckRequest,
    ) -> RecordWorkerAckResponse:
        """Apply an authoritative worker acknowledgement atomically & idempotently."""
        st = self._repo.get_worker_state(assignment_id)
        if st is None:
            st = StoredWorkerAckState(assignment_id=assignment_id)

        if self._repo.has_delivery_log(payload.idempotency_key):
            return RecordWorkerAckResponse(
                assignment_id=assignment_id,
                acknowledgement_status=st.acknowledgement_status,
                delivery_status=st.delivery_status,
                duplicate_ignored=True,
                should_stop_escalation=st.acknowledgement_status in STOP_ESCALATION_STATES,
                reassignment_required=st.reassignment_required,
                officer_alert_required=st.officer_alert_required,
                version=st.version,
                detail="Duplicate acknowledgement callback ignored idempotently.",
            )

        # First authoritative terminal decision (ACCEPTED / DECLINED) always wins.
        if st.acknowledgement_status in TERMINAL_ACK_STATES:
            return RecordWorkerAckResponse(
                assignment_id=assignment_id,
                acknowledgement_status=st.acknowledgement_status,
                delivery_status=st.delivery_status,
                duplicate_ignored=True,
                should_stop_escalation=True,
                reassignment_required=st.reassignment_required,
                officer_alert_required=st.officer_alert_required,
                version=st.version,
                detail=(
                    f"Assignment already finalized as {st.acknowledgement_status}; "
                    "subsequent response ignored."
                ),
            )

        # Mandatory safety rule: voice calls CANNOT mark ACCEPTED without explicit confirmation.
        if (
            payload.channel == "voice_call"
            and payload.decision == "ACCEPTED"
            and not payload.explicit_confirmation
        ):
            now = datetime.now(UTC)
            st.acknowledgement_status = "ESCALATED"
            st.officer_alert_required = True
            st.escalation_reason = "VOICE_ACCEPT_MISSING_EXPLICIT_CONFIRMATION"
            st.last_channel = "voice_call"
            st.twilio_call_sid = payload.twilio_call_sid or st.twilio_call_sid
            st.elevenlabs_conversation_id = (
                payload.elevenlabs_conversation_id or st.elevenlabs_conversation_id
            )
            st.version += 1
            st.updated_at = now
            self._repo.save_worker_state(st)
            self._repo.append_delivery_log(
                StoredDeliveryLog(
                    id=uuid.uuid4(),
                    idempotency_key=payload.idempotency_key,
                    event_id=None,
                    assignment_id=assignment_id,
                    work_order_id=st.work_order_id,
                    grievance_id=st.grievance_id,
                    recipient_id=st.worker_id,
                    communication_channel="voice_call",
                    delivery_status=st.delivery_status,
                    acknowledgement_status="ESCALATED",
                    provider_message_id=payload.provider_message_id,
                    call_sid=payload.twilio_call_sid,
                    conversation_id=payload.elevenlabs_conversation_id,
                    error_code="EXPLICIT_CONFIRMATION_REQUIRED",
                    error_summary="Voice response lacked explicit confirmation; escalated.",
                    correlation_id=payload.correlation_id,
                    created_at=now,
                )
            )
            return RecordWorkerAckResponse(
                assignment_id=assignment_id,
                acknowledgement_status="ESCALATED",
                delivery_status=st.delivery_status,
                duplicate_ignored=False,
                should_stop_escalation=False,
                reassignment_required=False,
                officer_alert_required=True,
                version=st.version,
                detail="Voice acceptance requires explicit confirmation; escalated for review.",
            )

        now = datetime.now(UTC)
        st.acknowledgement_status = payload.decision
        st.last_channel = payload.channel
        st.decision_source = payload.decision_source or payload.channel
        if payload.provider_message_id:
            st.provider_message_id = payload.provider_message_id
        if payload.twilio_call_sid:
            st.twilio_call_sid = payload.twilio_call_sid
        if payload.elevenlabs_conversation_id:
            st.elevenlabs_conversation_id = payload.elevenlabs_conversation_id
        if payload.clarification_note:
            st.clarification_note = _redact_note(payload.clarification_note)
        if payload.decision == "ACCEPTED":
            st.decided_at = now
            st.reassignment_required = False
            st.officer_alert_required = False
            detail = "Assignment ACCEPTED; all further escalation reminders stopped."
        elif payload.decision == "DECLINED":
            st.decided_at = now
            st.reassignment_required = True
            st.officer_alert_required = True
            detail = "Assignment DECLINED; officer alerted for reassignment."
        elif payload.decision == "CLARIFICATION_REQUESTED":
            st.reassignment_required = False
            st.officer_alert_required = True
            detail = "Clarification requested; officer alerted (NOT marked accepted)."
        else:
            st.officer_alert_required = payload.decision in {"NO_RESPONSE", "FAILED", "ESCALATED"}
            detail = f"Acknowledgement state updated to {payload.decision}."

        st.version += 1
        st.updated_at = now
        self._repo.save_worker_state(st)
        self._repo.append_delivery_log(
            StoredDeliveryLog(
                id=uuid.uuid4(),
                idempotency_key=payload.idempotency_key,
                event_id=None,
                assignment_id=assignment_id,
                work_order_id=st.work_order_id,
                grievance_id=st.grievance_id,
                recipient_id=st.worker_id,
                communication_channel=payload.channel,
                delivery_status=st.delivery_status,
                acknowledgement_status=payload.decision,
                provider_message_id=payload.provider_message_id,
                call_sid=payload.twilio_call_sid,
                conversation_id=payload.elevenlabs_conversation_id,
                error_code=None,
                error_summary=_redact_note(
                    payload.transcript_summary or payload.clarification_note
                ),
                correlation_id=payload.correlation_id,
                created_at=now,
            )
        )
        if payload.decision in {"ACCEPTED", "DECLINED"}:
            self._sync_contractor_assignment_decision_best_effort(
                assignment_id=assignment_id,
                decision=payload.decision,
                note=payload.clarification_note
                or payload.transcript_summary
                or f"{payload.decision} via {payload.channel}",
                source_channel=payload.decision_source or payload.channel,
            )
        return RecordWorkerAckResponse(
            assignment_id=assignment_id,
            acknowledgement_status=st.acknowledgement_status,
            delivery_status=st.delivery_status,
            duplicate_ignored=False,
            should_stop_escalation=st.acknowledgement_status in STOP_ESCALATION_STATES,
            reassignment_required=st.reassignment_required,
            officer_alert_required=st.officer_alert_required,
            version=st.version,
            detail=detail,
        )

    def _sync_contractor_assignment_decision_best_effort(
        self,
        *,
        assignment_id: str,
        decision: WorkerAckState,
        note: str,
        source_channel: str,
    ) -> None:
        """Mirror terminal comms ACCEPT/DECLINE into `app.contractor_assignments` when present."""
        if not self._settings.database_url:
            return
        try:
            aid_uuid = uuid.UUID(str(assignment_id))
        except (TypeError, ValueError):
            return
        mapped = "ACCEPT" if decision == "ACCEPTED" else "REJECT"
        did_accept = False
        try:
            from app.core.database import open_backend_service_transaction
            from app.features.contractor_automation.service import (
                _apply_contractor_decision_in_tx,
            )

            with open_backend_service_transaction(self._settings) as conn:
                row = conn.execute(
                    "SELECT assignment_status FROM app.contractor_assignments "
                    "WHERE id = %s FOR UPDATE;",
                    (aid_uuid,),
                ).fetchone()
                if row is None or str(row[0]) != "PENDING_CONFIRMATION":
                    return
                _apply_contractor_decision_in_tx(
                    conn,
                    settings=self._settings,
                    assignment_id=aid_uuid,
                    decision=mapped,
                    note=note,
                    actor_user_id=None,
                    actor_kind="system",
                    source_channel=source_channel,
                )
                did_accept = mapped == "ACCEPT"
        except Exception as exc:
            logger.warning(
                "sync_contractor_assignment_decision_failed err=%s", type(exc).__name__
            )
            return
        if did_accept:
            from app.features.communications.live_local_dispatch import (
                schedule_worker_accepted_confirmation,
            )

            schedule_worker_accepted_confirmation(self._settings, assignment_id=aid_uuid)

    def handle_signed_worker_action(self, token: str) -> RecordWorkerAckResponse:
        """Process ACCEPT/DECLINE/CLARIFY click from an expiring HMAC-signed email link."""
        claims = verify_action_token(
            secret=(self._settings.communications_action_token_secret or "").strip(),
            token=token,
        )
        action_map: dict[str, WorkerAckState] = {
            "ACCEPT": "ACCEPTED",
            "DECLINE": "DECLINED",
            "CLARIFY": "CLARIFICATION_REQUESTED",
        }
        decision = action_map[str(claims["act"]).upper()]
        assignment_id = str(claims["aid"])
        return self.record_worker_acknowledgement(
            assignment_id,
            RecordWorkerAckRequest(
                decision=decision,
                channel="email",
                idempotency_key=f"email-action:{assignment_id}:{claims['act']}:{claims['iat']}",
                explicit_confirmation=True,
                decision_source="signed_email_link",
            ),
        )

    def handle_inbound_whatsapp(
        self,
        *,
        from_phone: str,
        body: str,
        message_sid: str,
    ) -> RecordWorkerAckResponse | None:
        """Map an inbound Twilio WhatsApp reply (`ACCEPT`/`DECLINE`/`CLARIFY`) cleanly."""
        phone_e164 = normalize_e164_phone(from_phone)
        if not phone_e164:
            return None
        state = self._repo.find_latest_assignment_for_phone(phone_e164)
        if state is None:
            return None
        first_word = (body or "").strip().split()[0].upper().strip(".,!") if body.strip() else ""
        decision = _WHATSAPP_KEYWORD_MAP.get(first_word)
        if decision is None:
            return None
        return self.record_worker_acknowledgement(
            state.assignment_id,
            RecordWorkerAckRequest(
                decision=decision,
                channel="whatsapp",
                idempotency_key=f"twilio-wa:{message_sid}",
                provider_message_id=message_sid,
                clarification_note=body if decision == "CLARIFICATION_REQUESTED" else None,
                explicit_confirmation=True,
                decision_source="twilio_whatsapp_reply",
            ),
        )

    def handle_elevenlabs_outcome(
        self, payload: ElevenLabsCallOutcomeRequest
    ) -> RecordWorkerAckResponse:
        """Record an ElevenLabs call outcome with strict explicit-confirmation gating."""
        mapped = _ELEVENLABS_RESULT_MAP[payload.result]
        return self.record_worker_acknowledgement(
            payload.assignment_id,
            RecordWorkerAckRequest(
                decision=mapped,
                channel="voice_call",
                idempotency_key=f"el:{payload.conversation_id}:{payload.result}",
                twilio_call_sid=payload.call_sid,
                elevenlabs_conversation_id=payload.conversation_id,
                explicit_confirmation=payload.explicit_confirmation,
                clarification_note=payload.clarification_note or payload.failure_reason,
                transcript_summary=payload.transcript_summary,
                decision_source="elevenlabs_voice_call",
            ),
        )

    def escalate_unacknowledged(self, payload: EscalationRequest) -> EscalationResponse:
        """Escalate an unacknowledged assignment without overwriting terminal decisions."""
        st = self._repo.get_worker_state(payload.assignment_id)
        if st is None:
            st = StoredWorkerAckState(
                assignment_id=payload.assignment_id,
                work_order_id=payload.work_order_id,
                grievance_id=payload.grievance_id,
            )
        if self._repo.has_delivery_log(payload.idempotency_key):
            return EscalationResponse(
                assignment_id=payload.assignment_id,
                acknowledgement_status=st.acknowledgement_status,
                escalated=False,
                duplicate=True,
                officer_alert_required=st.officer_alert_required,
                detail="Duplicate escalation request ignored idempotently.",
            )
        if st.acknowledgement_status in STOP_ESCALATION_STATES:
            return EscalationResponse(
                assignment_id=payload.assignment_id,
                acknowledgement_status=st.acknowledgement_status,
                escalated=False,
                skipped_already_decided=True,
                officer_alert_required=st.officer_alert_required,
                detail=f"Escalation skipped: assignment is already {st.acknowledgement_status}.",
            )
        now = datetime.now(UTC)
        st.acknowledgement_status = "ESCALATED"
        st.officer_alert_required = True
        st.escalation_reason = _redact_note(payload.reason)
        st.version += 1
        st.updated_at = now
        self._repo.save_worker_state(st)
        self._repo.append_delivery_log(
            StoredDeliveryLog(
                id=uuid.uuid4(),
                idempotency_key=payload.idempotency_key,
                event_id=None,
                assignment_id=payload.assignment_id,
                work_order_id=payload.work_order_id or st.work_order_id,
                grievance_id=payload.grievance_id or st.grievance_id,
                recipient_id=st.worker_id,
                communication_channel=payload.channel_failed or "in_app",
                delivery_status="FAILED" if payload.channel_failed else st.delivery_status,
                acknowledgement_status="ESCALATED",
                provider_message_id=None,
                call_sid=None,
                conversation_id=None,
                error_code=payload.error_code,
                error_summary=_redact_note(payload.reason),
                correlation_id=payload.correlation_id,
                created_at=now,
            )
        )
        return EscalationResponse(
            assignment_id=payload.assignment_id,
            acknowledgement_status="ESCALATED",
            escalated=True,
            officer_alert_required=True,
            detail="Assignment escalated to responsible officer for manual review.",
        )

    def readiness(self) -> CommunicationReadinessResponse:
        from app.core.config import validate_production_communications_config

        s = self._settings
        el_key = bool((s.elevenlabs_api_key or "").strip() or (s.speech_api_key or "").strip())
        cfg_errors = validate_production_communications_config(s)
        return CommunicationReadinessResponse(
            orchestrator_mode=s.communication_orchestrator_mode,
            n8n_webhook_configured=bool((s.n8n_webhook_url or "").strip()),
            n8n_api_key_configured=bool((s.n8n_api_key or "").strip()),
            internal_token_configured=bool((s.communications_internal_token or "").strip()),
            action_token_secret_configured=bool(
                (s.communications_action_token_secret or "").strip()
            ),
            smtp_configured=bool((s.smtp_host or "").strip()),
            gmail_oauth_configured=bool(
                (s.gmail_oauth_client_id or "").strip()
                and (s.gmail_oauth_client_secret or "").strip()
            ),
            twilio_credentials_configured=bool(
                (s.twilio_account_sid or "").strip() and (s.twilio_auth_token or "").strip()
            ),
            twilio_whatsapp_from_configured=bool((s.twilio_whatsapp_from or "").strip()),
            twilio_voice_number_configured=bool((s.twilio_phone_number or "").strip()),
            elevenlabs_api_key_configured=el_key,
            elevenlabs_agent_configured=bool((s.elevenlabs_agent_id or "").strip()),
            elevenlabs_phone_number_id_configured=bool(
                (s.elevenlabs_agent_phone_number_id or "").strip()
            ),
            elevenlabs_webhook_secret_configured=bool((s.elevenlabs_webhook_secret or "").strip()),
            resend_api_key_configured=bool((s.resend_api_key or "").strip()),
            resend_from_email_configured=bool((s.resend_from_email or "").strip()),
            resend_domain_verified=False,  # Pending external Resend DNS verification in Phase 3/4
            production_ready=(len(cfg_errors) == 0),
            config_errors=cfg_errors,
            contact_timezone=s.worker_contact_tz,
            contact_window_hours=f"{s.worker_contact_start_hour:02d}:00-{s.worker_contact_end_hour:02d}:00",
        )
