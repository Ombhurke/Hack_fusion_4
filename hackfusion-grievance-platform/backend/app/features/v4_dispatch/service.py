"""Authoritative A07 Dispatch, Uncertain Reconciliation, Timers & Reply Correlation Service."""

from __future__ import annotations

import hashlib
import threading
from datetime import datetime, timedelta
from typing import Any

from app.features.department_ai.gmail_client import generate_rfc822_message_id
from app.features.v4_eligibility import (
    ContractorEligibilityRegistry,
    EligibilityLookupResult,
)
from app.features.v4_runtime import (
    C1RuntimeAdapters,
    InMemoryV4RuntimeStore,
)

from ._contracts_bridge import (
    PILOT_FREEZE_INSTANT,
    C1EventEnvelope,
    C7NotificationReceipt,
    VirtualClock,
)
from .classifier import classify_correlated_reply, detect_auto_reply
from .schemas import (
    B02AttachmentPort,
    B02AttachmentResult,
    DispatchCommand,
    DispatchEscalationRecord,
    DispatchRecordView,
    EmailProviderPort,
    EmailSendReceipt,
    InboundReplyResult,
    InboundReplyWebhook,
    UncertainSendError,
)


class FakeEmailProvider:
    """Deterministic fake provider for sandbox/isolated tests (zero live mail sent)."""

    def __init__(
        self,
        *,
        credentials_configured: bool = True,
        mailbox_connected: bool = True,
        clock: VirtualClock | None = None,
    ) -> None:
        self.credentials_configured = credentials_configured
        self.mailbox_connected = mailbox_connected
        self._clock = clock or VirtualClock(PILOT_FREEZE_INSTANT)
        self.sent_messages: dict[str, dict[str, Any]] = {}
        self.raise_uncertain_once: bool = False
        self.accepted_before_crash: bool = False

    def is_ready(self) -> tuple[bool, str | None]:
        if not self.credentials_configured:
            return (False, "CREDENTIALS_MISSING")
        if not self.mailbox_connected:
            return (False, "MAILBOX_NOT_CONNECTED")
        return (True, None)

    def send_email(
        self,
        *,
        to_email: str,
        subject: str,
        body_text: str,
        rfc822_message_id: str,
        message_digest: str,
        thread_id: str | None = None,
    ) -> EmailSendReceipt:
        ready, reason = self.is_ready()
        if not ready:
            raise RuntimeError(f"Provider not ready: {reason}")
        now = self._clock.now()
        msg_id = f"fake-msg-{len(self.sent_messages) + 1}"
        thr_id = thread_id or f"fake-thr-{len(self.sent_messages) + 1}"
        receipt = EmailSendReceipt(
            provider_message_id=msg_id,
            provider_thread_id=thr_id,
            accepted_at=now,
        )
        if self.raise_uncertain_once:
            self.raise_uncertain_once = False
            if self.accepted_before_crash:
                self.sent_messages[rfc822_message_id] = {
                    "receipt": receipt,
                    "to_email": to_email,
                    "subject": subject,
                    "message_digest": message_digest,
                }
            raise UncertainSendError(
                "Simulated crash/timeout after provider HTTP dispatch.",
                code="send_uncertain",
            )
        self.sent_messages[rfc822_message_id] = {
            "receipt": receipt,
            "to_email": to_email,
            "subject": subject,
            "message_digest": message_digest,
        }
        return receipt

    def find_sent_by_rfc822(self, *, rfc822_message_id: str) -> EmailSendReceipt | None:
        entry = self.sent_messages.get(rfc822_message_id)
        return entry["receipt"] if entry is not None else None


class StubB02AttachmentPort:
    """Isolated B02 attachment stub validating allowed media vs quarantine/fail outcomes."""

    def ingest_attachment(
        self,
        *,
        case_id: str,
        work_order_id: str,
        attachment_ref: str,
    ) -> B02AttachmentResult:
        lower = (attachment_ref or "").strip().lower()
        if not lower or "corrupt" in lower or "fail" in lower:
            return B02AttachmentResult(
                attachment_ref=attachment_ref,
                outcome="FAILED",
                reason="corrupt_or_unreadable_attachment",
            )
        if lower.endswith(".exe") or "quarantine" in lower:
            return B02AttachmentResult(
                attachment_ref=attachment_ref,
                outcome="QUARANTINED",
                reason="unsupported_media_type_quarantined",
            )
        return B02AttachmentResult(
            attachment_ref=attachment_ref,
            outcome="ACCEPTED",
            c3_evidence_id=f"c3-ev-{hashlib.sha256(attachment_ref.encode()).hexdigest()[:12]}",
        )


def compute_message_digest(cmd: DispatchCommand) -> str:
    raw = (
        f"{cmd.work_order_id}|{cmd.recipient_email.strip().lower()}|"
        f"{cmd.contact_version}|{cmd.message_version}|{cmd.subject}|{cmd.body_text}"
    ).encode()
    return hashlib.sha256(raw).hexdigest()


class DispatchAndReplyService:
    """Manages mail authorization, honest manual fallback, reconciliation & reply gating."""

    def __init__(
        self,
        *,
        provider: EmailProviderPort | None = None,
        b02_port: B02AttachmentPort | None = None,
        eligibility_registry: ContractorEligibilityRegistry | None = None,
        approved_lookup: EligibilityLookupResult | None = None,
        runtime_store: InMemoryV4RuntimeStore | None = None,
        clock: VirtualClock | None = None,
        allow_real_send: bool = False,
        settings: Any | None = None,
    ) -> None:
        self._clock = clock or VirtualClock(PILOT_FREEZE_INSTANT)
        self._provider = provider or FakeEmailProvider(clock=self._clock)
        self._b02 = b02_port or StubB02AttachmentPort()
        self._eligibility = eligibility_registry
        self._approved_lookup = approved_lookup
        self._store = runtime_store or InMemoryV4RuntimeStore(clock=self._clock)
        self._adapters = C1RuntimeAdapters(self._store)
        self._allow_real_send = allow_real_send
        self._settings = settings
        self._lock = threading.RLock()

        self._dispatches: dict[str, DispatchRecordView] = {}
        self._by_dedup_key: dict[str, str] = {}
        self._seen_webhooks: set[str] = set()
        self._quarantined_messages: list[InboundReplyResult] = []
        self._c7_receipts: list[C7NotificationReceipt] = []
        self._escalations: list[DispatchEscalationRecord] = []
        self._out_of_order_proof_cases: dict[str, list[B02AttachmentResult]] = {}

    @property
    def c7_receipts(self) -> list[C7NotificationReceipt]:
        with self._lock:
            return list(self._c7_receipts)

    @property
    def escalations(self) -> list[DispatchEscalationRecord]:
        with self._lock:
            return list(self._escalations)

    @property
    def quarantined_messages(self) -> list[InboundReplyResult]:
        with self._lock:
            return list(self._quarantined_messages)

    def _emit_c7_receipt(
        self,
        *,
        dispatch: DispatchRecordView,
        status: str,
        error_class: str | None = None,
        delivered_at: datetime | None = None,
    ) -> C7NotificationReceipt:
        now = self._clock.now()
        receipt = C7NotificationReceipt(
            action_id=f"c7act-{dispatch.dispatch_id}",
            logical_notice_id=f"fw:{dispatch.work_order_id}:{status}:{len(self._c7_receipts) + 1}",
            channel="webhook_disabled"
            if dispatch.send_mode in {"MANUAL_COPY", "MANUAL_LOGGED"}
            else "email",
            audience_key=f"contractor:{dispatch.responsible_party_id}",
            visibility="staff_scoped",
            redacted_facts={
                "work_order_id": dispatch.work_order_id,
                "message_digest": dispatch.message_digest[:16],
                "send_mode": dispatch.send_mode,
            },
            receipt_status=status,  # type: ignore[arg-type]
            recorded_at=now,
            delivered_at=delivered_at,
            error_class=error_class,
            template_revision=dispatch.message_version,
        )
        self._c7_receipts.append(receipt)
        return receipt

    def schedule_independent_timers(
        self,
        dispatch_id: str,
        *,
        ack_due_hours: int,
        commitment_due_at: datetime,
    ) -> DispatchRecordView:
        """Persist separate A02 acknowledgement & commitment deadline waits."""
        with self._lock:
            rec = self._dispatches[dispatch_id]
            now = self._clock.now()
            ack_at = now + timedelta(hours=ack_due_hours)
            ack_wait, early_ack = self._adapters.schedule(
                case_id=rec.case_id,
                wake_at=ack_at,
                pinned_graph_revision="v4-a07-ack-timer-v1",
                wait_kind="EVENT_OR_TIMER",
                resume_event_kind="contractor.reply_correlated",
                cycle_id=f"ack:{rec.work_order_id}",
                incident_id=rec.incident_id,
            )
            comm_wait, _early_comm = self._adapters.schedule(
                case_id=rec.case_id,
                wake_at=commitment_due_at,
                pinned_graph_revision="v4-a07-commitment-timer-v1",
                wait_kind="EVENT_OR_TIMER",
                resume_event_kind="contractor.reply_correlated",
                cycle_id=f"commit:{rec.work_order_id}",
                incident_id=rec.incident_id,
            )
            rec.ack_due_at = ack_at
            rec.commitment_due_at = commitment_due_at
            rec.ack_wait_id = str(ack_wait.wait_id)
            rec.commitment_wait_id = str(comm_wait.wait_id)
            if early_ack is not None:
                rec.status_note = f"Recovered pre-wait reply {early_ack.event_id}"
            rec.updated_at = now
            return rec.model_copy(deep=True)

    def authorize_and_send(
        self,
        cmd: DispatchCommand,
        *,
        skip_wait_scheduling: bool = False,
    ) -> DispatchRecordView:
        """Revalidate A05, check readiness, persist one outbox intent, and send or fallback."""
        with self._lock:
            existing_id = self._by_dedup_key.get(cmd.dispatch_dedup_key)
            if existing_id is not None:
                return self._dispatches[existing_id].model_copy(deep=True)

            # A05 immediate pre-dispatch revalidation when registry supplied
            if self._eligibility is not None and self._approved_lookup is not None:
                self._eligibility.revalidate_before_dispatch(
                    approved_lookup=self._approved_lookup,
                    selected_contractor_id=cmd.responsible_party_id,
                    selected_contact_version=cmd.contact_version,
                )

            now = self._clock.now()
            digest = compute_message_digest(cmd)
            rfc822_id = generate_rfc822_message_id()

            # Synthetic evaluations must NEVER trigger real external delivery.
            ready, readiness_reason = self._provider.is_ready()
            sandbox_allowed = isinstance(self._provider, FakeEmailProvider) or self._allow_real_send
            if (
                (cmd.is_synthetic and not isinstance(self._provider, FakeEmailProvider))
                or not ready
                or not sandbox_allowed
            ):
                mode = "MANUAL_COPY"
                status = "MANUAL_COPY"
                note = (
                    "Automated mailbox unavailable or disabled "
                    f"({readiness_reason or 'SYNTHETIC_NO_LIVE_MAIL'}); "
                    "prepared MANUAL_COPY package without claiming SENT."
                )
            else:
                mode = "SANDBOX" if isinstance(self._provider, FakeEmailProvider) else "GMAIL_OAUTH"
                status = "QUEUED"
                note = "Queued for single-intent dispatch."

            dispatch_id = f"disp-{len(self._dispatches) + 1:04d}"
            rec = DispatchRecordView(
                dispatch_id=dispatch_id,
                work_order_id=cmd.work_order_id,
                task_id=cmd.task_id,
                case_id=cmd.case_id,
                incident_id=cmd.incident_id,
                department_id=cmd.department_id,
                dispatch_dedup_key=cmd.dispatch_dedup_key,
                responsible_party_id=cmd.responsible_party_id,
                recipient_email=cmd.recipient_email.strip().lower(),
                contact_version=cmd.contact_version,
                message_version=cmd.message_version,
                message_digest=digest,
                send_mode=mode,  # type: ignore[arg-type]
                send_status=status,  # type: ignore[arg-type]
                rfc822_message_id=rfc822_id,
                max_reminders=cmd.max_reminders,
                status_note=note,
                created_at=now,
                updated_at=now,
            )
            self._dispatches[dispatch_id] = rec
            self._by_dedup_key[cmd.dispatch_dedup_key] = dispatch_id

            if mode == "MANUAL_COPY":
                self._emit_c7_receipt(
                    dispatch=rec, status="suppressed", error_class=readiness_reason
                )
                if not skip_wait_scheduling:
                    return self.schedule_independent_timers(
                        dispatch_id,
                        ack_due_hours=cmd.ack_due_hours,
                        commitment_due_at=cmd.commitment_due_at,
                    )
                return rec.model_copy(deep=True)

            self._emit_c7_receipt(dispatch=rec, status="queued")
            target_email = rec.recipient_email
            target_subject = cmd.subject
            target_body = cmd.body_text
            if self._settings is not None:
                from app.core.email_delivery_policy import (
                    EmailDeliveryBlockedError,
                    enforce_email_delivery_policy,
                )

                try:
                    routing = enforce_email_delivery_policy(
                        self._settings,
                        to_email=rec.recipient_email,
                    )
                    target_email = routing.actual_to
                    if routing.redirected:
                        target_subject = (
                            f"[SANDBOX -> intended: {routing.intended_to}] {cmd.subject}"
                        )
                        target_body = (
                            f"[SANDBOX OVERRIDE] Intended: {routing.intended_to}\n"
                            f"Actual: {routing.actual_to}\n\n{cmd.body_text}"
                        )
                except EmailDeliveryBlockedError as exc:
                    rec.send_status = "FAILED"
                    rec.error_code = exc.error_code
                    rec.error_detail = exc.detail
                    rec.status_note = f"Delivery blocked by policy: {exc.error_code}"
                    rec.updated_at = self._clock.now()
                    self._emit_c7_receipt(
                        dispatch=rec, status="suppressed", error_class=exc.error_code
                    )
                    return rec.model_copy(deep=True)
            try:
                receipt = self._provider.send_email(
                    to_email=target_email,
                    subject=target_subject,
                    body_text=target_body,
                    rfc822_message_id=rec.rfc822_message_id,
                    message_digest=digest,
                )
                rec.send_status = "SENT"
                rec.provider_message_id = receipt.provider_message_id
                rec.provider_thread_id = receipt.provider_thread_id
                rec.status_note = "Sent cleanly via provider; delivery receipt pending."
                rec.updated_at = self._clock.now()
                self._emit_c7_receipt(dispatch=rec, status="sent")
            except UncertainSendError as exc:
                # Keep uncertain sends strictly out of automatic retry loop!
                rec.send_status = "UNCERTAIN"
                rec.error_code = exc.code
                rec.error_detail = exc.detail
                rec.status_note = (
                    "Provider outcome UNCERTAIN; automatic retries blocked pending reconciliation."
                )
                rec.updated_at = self._clock.now()
                self._emit_c7_receipt(dispatch=rec, status="uncertain", error_class=exc.code)
                return rec.model_copy(deep=True)

            if not skip_wait_scheduling:
                return self.schedule_independent_timers(
                    dispatch_id,
                    ack_due_hours=cmd.ack_due_hours,
                    commitment_due_at=cmd.commitment_due_at,
                )
            return rec.model_copy(deep=True)

    def log_manual_send(
        self,
        dispatch_id: str,
        *,
        operator_id: str,
        channel_note: str = "Sent manually outside system",
    ) -> DispatchRecordView:
        """Record an honest operator-logged manual send without fabricating email receipts."""
        with self._lock:
            rec = self._dispatches[dispatch_id]
            now = self._clock.now()
            rec.send_mode = "MANUAL_LOGGED"
            rec.send_status = "SENT"
            rec.status_note = f"Logged manually by {operator_id}: {channel_note}"
            rec.updated_at = now
            self._emit_c7_receipt(dispatch=rec, status="sent")
            return rec.model_copy(deep=True)

    def reconcile_uncertain_send(
        self,
        dispatch_id: str,
        *,
        confirm_resend_risk: bool = False,
    ) -> DispatchRecordView:
        """Reconcile UNCERTAIN dispatch via provider RFC822 lookup before any resend."""
        with self._lock:
            rec = self._dispatches[dispatch_id]
            if rec.send_status != "UNCERTAIN":
                return rec.model_copy(deep=True)
            found = self._provider.find_sent_by_rfc822(rfc822_message_id=rec.rfc822_message_id)
            now = self._clock.now()
            if found is not None:
                rec.send_status = "RECONCILED_ALREADY_SENT"
                rec.provider_message_id = found.provider_message_id
                rec.provider_thread_id = found.provider_thread_id
                rec.error_code = None
                rec.error_detail = None
                rec.status_note = "Reconciled: provider had already accepted this RFC822 send."
                rec.updated_at = now
                self._emit_c7_receipt(dispatch=rec, status="sent")
                return rec.model_copy(deep=True)
            if not confirm_resend_risk:
                rec.status_note = (
                    "Sent copy not found yet; keeping UNCERTAIN unless confirm_resend_risk=True."
                )
                rec.updated_at = now
                return rec.model_copy(deep=True)

            rec.send_status = "FAILED"
            rec.error_code = "CONFIRMED_ABSENT_FOR_REVIEWED_RESEND"
            rec.updated_at = now
            return rec.model_copy(deep=True)

    def ingest_reply_webhook(
        self, webhook: InboundReplyWebhook, *, default_escalation_owner: str = "supervisor-1"
    ) -> InboundReplyResult:
        """Process inbound webhook with dedup, spoof quarantine, B02 proof & A02 wakeup."""
        with self._lock:
            if webhook.webhook_idempotency_key in self._seen_webhooks:
                return InboundReplyResult(
                    correlation_status="DUPLICATE_IGNORED",
                    sanitized_summary="Duplicate webhook ignored idempotently.",
                )
            self._seen_webhooks.add(webhook.webhook_idempotency_key)

            sender = webhook.sender_email.strip().lower()
            matched = self._find_correlated_dispatch(webhook)

            if detect_auto_reply(
                sender_email=sender,
                subject=webhook.subject,
                body_text=webhook.body_text,
                auto_submitted_header=webhook.auto_submitted_header,
                precedence_header=webhook.precedence_header,
            ):
                q = InboundReplyResult(
                    correlation_status="QUARANTINED",
                    dispatch_id=matched.dispatch_id if matched else None,
                    case_id=matched.case_id if matched else None,
                    quarantine_reason="auto_reply",
                    sanitized_summary="Auto-reply / out-of-office quarantined.",
                )
                self._quarantined_messages.append(q)
                return q

            if matched is None:
                # Save out-of-order proof or uncorrelated mail for review cleanly
                if webhook.attachment_refs:
                    self._out_of_order_proof_cases[webhook.webhook_idempotency_key] = [
                        self._b02.ingest_attachment(
                            case_id="UNCORRELATED",
                            work_order_id="UNCORRELATED",
                            attachment_ref=ref,
                        )
                        for ref in webhook.attachment_refs
                    ]
                q = InboundReplyResult(
                    correlation_status="QUARANTINED",
                    quarantine_reason="uncorrelated_thread",
                    sanitized_summary="Unmatched inbound message stored for manual review.",
                )
                self._quarantined_messages.append(q)
                return q

            if sender != matched.recipient_email and not webhook.is_bounce_notification:
                q = InboundReplyResult(
                    correlation_status="QUARANTINED",
                    dispatch_id=matched.dispatch_id,
                    case_id=matched.case_id,
                    quarantine_reason="wrong_sender",
                    sanitized_summary=(
                        f"Sender '{sender}' != authorized recipient '{matched.recipient_email}'; "
                        "quarantined."
                    ),
                )
                self._quarantined_messages.append(q)
                return q

            now = self._clock.now()
            if webhook.is_bounce_notification:
                matched.send_status = "BOUNCED"
                matched.updated_at = now
                self._emit_c7_receipt(dispatch=matched, status="failed", error_class="BOUNCED")
                esc = self._create_escalation(
                    matched, reason_code="EMAIL_BOUNCED", owner_id=default_escalation_owner
                )
                return InboundReplyResult(
                    correlation_status="MATCHED",
                    dispatch_id=matched.dispatch_id,
                    case_id=matched.case_id,
                    sanitized_summary="Hard/soft bounce recorded; accountable escalation created.",
                    escalation_created=True,
                    quarantine_reason=esc.escalation_id,
                )

            if webhook.is_delivery_receipt:
                matched.send_status = "DELIVERED"
                matched.updated_at = now
                self._emit_c7_receipt(dispatch=matched, status="delivered", delivered_at=now)
                return InboundReplyResult(
                    correlation_status="MATCHED",
                    dispatch_id=matched.dispatch_id,
                    case_id=matched.case_id,
                    sanitized_summary="Provider delivery confirmed.",
                )

            att_results = [
                self._b02.ingest_attachment(
                    case_id=matched.case_id,
                    work_order_id=matched.work_order_id,
                    attachment_ref=ref,
                )
                for ref in webhook.attachment_refs
            ]
            valid_proof_cnt = sum(1 for a in att_results if a.outcome == "ACCEPTED")

            category, needs_proof, summary = classify_correlated_reply(
                subject=webhook.subject,
                body_text=webhook.body_text,
                valid_proof_count=valid_proof_cnt,
            )

            # Deliver C1 event through A02 adapters (even if decline arrives BEFORE wait commit!)
            self._store.ensure_thread(
                case_id=matched.case_id,
                pinned_graph_revision="v4-a07-ack-timer-v1",
                department_code=matched.department_id,
                incident_id=matched.incident_id,
            )
            thread = self._store.get_thread(matched.case_id)
            rev = (thread.revision + 1) if thread else 1
            ev = C1EventEnvelope(
                event_id=f"c1-reply-{webhook.webhook_idempotency_key}",
                kind="contractor.reply_correlated",
                case_id=matched.case_id,
                epoch=thread.epoch if thread else 1,
                revision=max(1, rev),
                occurred_at=now,
                received_at=now,
                correlation_id=matched.dispatch_id,
                policy_version="v4-a07",
                department_code=matched.department_id,
                incident_id=matched.incident_id,
                task_id=matched.task_id,
                cycle_id=f"ack:{matched.work_order_id}",
                idempotency_key=f"reply:{webhook.webhook_idempotency_key}",
            )
            inbound_rec, _is_dup, woken = self._adapters.resume(ev)
            esc_created = False
            if category == "declined":
                self._create_escalation(
                    matched, reason_code="CONTRACTOR_DECLINED", owner_id=default_escalation_owner
                )
                esc_created = True

            return InboundReplyResult(
                correlation_status="MATCHED",
                dispatch_id=matched.dispatch_id,
                case_id=matched.case_id,
                reply_category=category,
                sanitized_summary=summary,
                attachment_results=att_results,
                proof_verified=(valid_proof_cnt > 0 and not needs_proof),
                completion_requires_proof=needs_proof,
                escalation_created=esc_created,
                buffered_before_wait_commit=(
                    inbound_rec.processing_status == "BUFFERED" and woken is None
                ),
            )

    def process_timers_and_reminders(
        self, *, escalation_owner: str = "supervisor-1"
    ) -> list[DispatchEscalationRecord]:
        """Enforce bounded reminders & escalate on expired ack / missed commitment deadlines."""
        with self._lock:
            now = self._clock.now()
            self._adapters.poll_due_timers()
            created: list[DispatchEscalationRecord] = []
            for rec in self._dispatches.values():
                if rec.send_status in {"BOUNCED"}:
                    continue
                if rec.ack_due_at is not None and now >= rec.ack_due_at:
                    if rec.reminder_count < rec.max_reminders:
                        rec.reminder_count += 1
                        rec.ack_due_at = now + timedelta(hours=12)
                    else:
                        created.append(
                            self._create_escalation(
                                rec, reason_code="ACK_TIMER_EXPIRED", owner_id=escalation_owner
                            )
                        )
                if rec.commitment_due_at is not None and now >= rec.commitment_due_at:
                    created.append(
                        self._create_escalation(
                            rec, reason_code="MISSED_COMMITMENT_DEADLINE", owner_id=escalation_owner
                        )
                    )
            return created

    def _create_escalation(
        self, rec: DispatchRecordView, *, reason_code: str, owner_id: str
    ) -> DispatchEscalationRecord:
        existing = next(
            (
                e
                for e in self._escalations
                if e.dispatch_id == rec.dispatch_id and e.reason_code == reason_code
            ),
            None,
        )
        if existing is not None:
            return existing
        now = self._clock.now()
        esc = DispatchEscalationRecord(
            escalation_id=f"esc-{len(self._escalations) + 1:04d}",
            dispatch_id=rec.dispatch_id,
            case_id=rec.case_id,
            task_id=rec.task_id,
            reason_code=reason_code,
            owner_id=owner_id,
            due_at=now + timedelta(hours=4),
            created_at=now,
        )
        self._escalations.append(esc)
        return esc

    def _find_correlated_dispatch(self, webhook: InboundReplyWebhook) -> DispatchRecordView | None:
        for rec in reversed(list(self._dispatches.values())):
            if webhook.provider_thread_id and rec.provider_thread_id == webhook.provider_thread_id:
                return rec
            if webhook.in_reply_to and rec.rfc822_message_id == webhook.in_reply_to:
                return rec
        return None
