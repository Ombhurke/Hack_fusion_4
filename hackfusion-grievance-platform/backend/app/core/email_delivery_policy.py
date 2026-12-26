"""Fail-closed outbound email delivery override policy (disabled / sandbox / live).

Shared single source of truth enforced at final dispatch boundaries across Department Gmail
outbound delivery, V4 contractor dispatch, and any future notification mail transports.
Never hardcodes personal test recipients; reads strictly from runtime configuration.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.core.config import Settings

_EMAIL_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")

EmailDeliveryMode = Literal["disabled", "sandbox", "live"]


class EmailDeliveryBlockedError(RuntimeError):
    """Raised when outbound delivery is disabled or violates sandbox allowlist policy."""

    def __init__(self, error_code: str, detail: str) -> None:
        super().__init__(detail)
        self.error_code = error_code
        self.detail = detail


@dataclass(frozen=True)
class DeliveryRoutingDecision:
    """Audit-safe outcome separating intended recipients from actual delivery target."""

    mode: EmailDeliveryMode
    intended_to: str
    intended_cc: tuple[str, ...]
    intended_bcc: tuple[str, ...]
    actual_to: str
    actual_cc: tuple[str, ...]
    actual_bcc: tuple[str, ...]
    redirected: bool
    notice: str | None = None


def parse_sandbox_allowlist(raw: str | None) -> tuple[str, ...]:
    """Parse and strictly validate comma-separated sandbox allowlist addresses."""
    if not raw or not raw.strip():
        return ()
    entries: list[str] = []
    for part in raw.split(","):
        addr = part.strip().lower()
        if not addr:
            continue
        if not _EMAIL_RE.match(addr):
            raise EmailDeliveryBlockedError(
                "EMAIL_SANDBOX_ALLOWLIST_INVALID",
                f"Configured EMAIL_SANDBOX_ALLOWLIST contains an invalid address: '{addr}'.",
            )
        if addr not in entries:
            entries.append(addr)
    return tuple(entries)


def describe_email_delivery_mode(settings: Settings) -> str:
    """Return a safe operator-facing description without disclosing personal addresses."""
    mode = (getattr(settings, "email_delivery_mode", "disabled") or "disabled").strip().lower()
    if mode == "disabled":
        return "External email delivery is disabled (EMAIL_DELIVERY_MODE=disabled)."
    if mode == "sandbox":
        if (settings.app_env or "").strip().lower() == "production":
            return "Sandbox email override blocked in production."
        try:
            allowlist = parse_sandbox_allowlist(getattr(settings, "email_sandbox_allowlist", ""))
        except EmailDeliveryBlockedError:
            return "Sandbox email allowlist is invalid — delivery blocked."
        if not allowlist:
            return "Sandbox email allowlist is empty — delivery blocked."
        return "Sandbox delivery override active — external mail routed to configured allowlist."
    return "Live external email delivery enabled."


def enforce_email_delivery_policy(
    settings: Settings,
    *,
    to_email: str,
    cc_emails: tuple[str, ...] = (),
    bcc_emails: tuple[str, ...] = (),
) -> DeliveryRoutingDecision:
    """Enforce fail-closed delivery mode and sandbox recipient override at dispatch boundary."""
    intended_to = (to_email or "").strip().lower()
    intended_cc = tuple(a.strip().lower() for a in cc_emails if a and a.strip())
    intended_bcc = tuple(a.strip().lower() for a in bcc_emails if a and a.strip())
    if not _EMAIL_RE.match(intended_to):
        raise EmailDeliveryBlockedError(
            "EMAIL_RECIPIENT_INVALID",
            "Intended recipient email address is invalid.",
        )

    mode = (getattr(settings, "email_delivery_mode", "disabled") or "disabled").strip().lower()
    if mode == "disabled":
        raise EmailDeliveryBlockedError(
            "EMAIL_DELIVERY_DISABLED",
            "External email delivery is disabled by configuration (EMAIL_DELIVERY_MODE=disabled).",
        )

    if mode == "sandbox":
        if (settings.app_env or "").strip().lower() == "production":
            raise EmailDeliveryBlockedError(
                "EMAIL_SANDBOX_FORBIDDEN_IN_PRODUCTION",
                "EMAIL_DELIVERY_MODE=sandbox is forbidden when APP_ENV=production.",
            )
        allowlist = parse_sandbox_allowlist(getattr(settings, "email_sandbox_allowlist", ""))
        if not allowlist:
            raise EmailDeliveryBlockedError(
                "EMAIL_SANDBOX_ALLOWLIST_INVALID",
                "EMAIL_SANDBOX_ALLOWLIST must contain at least one valid address in sandbox mode.",
            )
        # Never allow arbitrary To/Cc/Bcc recipients to escape the sandbox allowlist.
        actual_to = intended_to if intended_to in allowlist else allowlist[0]
        actual_cc = tuple(a for a in intended_cc if a in allowlist)
        actual_bcc = tuple(a for a in intended_bcc if a in allowlist)
        redirected = (
            actual_to != intended_to
            or actual_cc != intended_cc
            or actual_bcc != intended_bcc
        )
        notice = (
            f"Sandbox override routed delivery from {intended_to} to allowlisted recipient."
            if redirected
            else "Delivered inside configured sandbox allowlist."
        )
        return DeliveryRoutingDecision(
            mode="sandbox",
            intended_to=intended_to,
            intended_cc=intended_cc,
            intended_bcc=intended_bcc,
            actual_to=actual_to,
            actual_cc=actual_cc,
            actual_bcc=actual_bcc,
            redirected=redirected,
            notice=notice,
        )

    if mode == "live":
        return DeliveryRoutingDecision(
            mode="live",
            intended_to=intended_to,
            intended_cc=intended_cc,
            intended_bcc=intended_bcc,
            actual_to=intended_to,
            actual_cc=intended_cc,
            actual_bcc=intended_bcc,
            redirected=False,
            notice=None,
        )

    raise EmailDeliveryBlockedError(
        "EMAIL_DELIVERY_MODE_INVALID",
        f"Unsupported EMAIL_DELIVERY_MODE '{mode}'; expected disabled, sandbox, or live.",
    )
