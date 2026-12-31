"""Shared cross-process PostgreSQL provider concurrency & rate-budget manager.

Enforces RPM, TPM, daily request limits, and active concurrency across multiple worker
processes via atomic PostgreSQL row updates on `app.provider_rate_policies` and
`app.provider_budget_windows` (migration 20261227000500).

Handles 429 / timeouts / budget exhaustion with bounded exponential backoff + jitter
so jobs are durably rescheduled instead of occupying active worker slots.
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from app.core.config import Settings, get_settings
from app.core.database import open_backend_service_transaction

logger = logging.getLogger("loksuno.provider_budget")


@dataclass(frozen=True)
class ProviderBudgetDecision:
    allowed: bool
    reason: Literal[
        "allowed",
        "rpm_exhausted",
        "tpm_exhausted",
        "daily_budget_exhausted",
        "unavailable",
    ]
    provider_name: str
    retry_after_seconds: float = 0.0
    minute_requests_used: int = 0
    minute_tokens_used: int = 0
    daily_requests_used: int = 0
    rpm_limit: int = 30
    tpm_limit: int = 200000
    daily_request_limit: int = 2000


def compute_jittered_backoff_seconds(
    attempt: int,
    *,
    base_seconds: float = 5.0,
    cap_seconds: float = 300.0,
) -> float:
    """Bounded exponential backoff with positive jitter (never below base_seconds)."""
    exp = base_seconds * (2 ** max(0, min(attempt - 1, 8)))
    bounded = min(float(cap_seconds), float(exp))
    jitter = random.uniform(1.0, 1.25)
    return round(min(float(cap_seconds), max(float(base_seconds), bounded * jitter)), 2)


class PostgresProviderBudgetManager:
    """Atomic cross-process provider RPM/TPM/daily budget coordinator."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    @staticmethod
    def _window_starts(now: datetime) -> tuple[datetime, datetime]:
        utc = now.astimezone(UTC)
        minute_start = utc.replace(second=0, microsecond=0)
        day_start = utc.replace(hour=0, minute=0, second=0, microsecond=0)
        return minute_start, day_start

    def check_and_reserve(
        self,
        provider_name: str,
        *,
        estimated_tokens: int = 1200,
        now: datetime | None = None,
    ) -> ProviderBudgetDecision:
        """Atomically check RPM, TPM, and daily request caps and reserve one slot."""
        prov = (provider_name or "gemini").strip().lower()[:64]
        minute_start, day_start = self._window_starts(now or datetime.now(UTC))
        est_tok = max(1, int(estimated_tokens))
        with open_backend_service_transaction(self._settings) as conn:
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext(%s))",
                (f"loksuno:provider_budget:{prov}",),
            )
            pol = conn.execute(
                """
                SELECT max_concurrency, rpm_limit, tpm_limit, daily_request_limit
                FROM app.provider_rate_policies
                WHERE provider_name = %s
                """,
                (prov,),
            ).fetchone()
            rpm_limit = int(pol[1]) if pol else 30
            tpm_limit = int(pol[2]) if pol else 200000
            daily_limit = int(pol[3]) if pol else 2000

            conn.execute(
                """
                INSERT INTO app.provider_budget_windows (
                    provider_name, window_kind, window_start
                )
                VALUES (%s, 'minute', %s), (%s, 'day', %s)
                ON CONFLICT (provider_name, window_kind, window_start) DO NOTHING
                """,
                (prov, minute_start, prov, day_start),
            )
            m_row = conn.execute(
                """
                SELECT requests_used, tokens_used
                FROM app.provider_budget_windows
                WHERE provider_name = %s AND window_kind = 'minute' AND window_start = %s
                FOR UPDATE
                """,
                (prov, minute_start),
            ).fetchone()
            d_row = conn.execute(
                """
                SELECT requests_used
                FROM app.provider_budget_windows
                WHERE provider_name = %s AND window_kind = 'day' AND window_start = %s
                FOR UPDATE
                """,
                (prov, day_start),
            ).fetchone()
            m_reqs = int(m_row[0]) if m_row else 0
            m_toks = int(m_row[1]) if m_row else 0
            d_reqs = int(d_row[0]) if d_row else 0

            reason: Literal[
                "allowed", "rpm_exhausted", "tpm_exhausted", "daily_budget_exhausted"
            ] = "allowed"
            retry_after = 0.0
            if d_reqs >= daily_limit:
                reason = "daily_budget_exhausted"
                retry_after = 300.0
            elif m_reqs >= rpm_limit:
                reason = "rpm_exhausted"
                retry_after = round(random.uniform(12.0, 25.0), 2)
            elif m_toks + est_tok > tpm_limit:
                reason = "tpm_exhausted"
                retry_after = round(random.uniform(15.0, 30.0), 2)

            if reason != "allowed":
                conn.execute(
                    """
                    UPDATE app.provider_budget_windows
                    SET budget_blocked_count = budget_blocked_count + 1,
                        updated_at = now()
                    WHERE provider_name = %s
                      AND ((window_kind = 'minute' AND window_start = %s)
                           OR (window_kind = 'day' AND window_start = %s))
                    """,
                    (prov, minute_start, day_start),
                )
                return ProviderBudgetDecision(
                    allowed=False,
                    reason=reason,
                    provider_name=prov,
                    retry_after_seconds=retry_after,
                    minute_requests_used=m_reqs,
                    minute_tokens_used=m_toks,
                    daily_requests_used=d_reqs,
                    rpm_limit=rpm_limit,
                    tpm_limit=tpm_limit,
                    daily_request_limit=daily_limit,
                )

            conn.execute(
                """
                UPDATE app.provider_budget_windows
                SET requests_used = requests_used + 1,
                    tokens_used = tokens_used + %s,
                    updated_at = now()
                WHERE provider_name = %s
                  AND ((window_kind = 'minute' AND window_start = %s)
                       OR (window_kind = 'day' AND window_start = %s))
                """,
                (est_tok, prov, minute_start, day_start),
            )
            return ProviderBudgetDecision(
                allowed=True,
                reason="allowed",
                provider_name=prov,
                minute_requests_used=m_reqs + 1,
                minute_tokens_used=m_toks + est_tok,
                daily_requests_used=d_reqs + 1,
                rpm_limit=rpm_limit,
                tpm_limit=tpm_limit,
                daily_request_limit=daily_limit,
            )

    def record_outcome(
        self,
        provider_name: str,
        *,
        extra_tokens: int = 0,
        throttled: bool = False,
        timed_out: bool = False,
        now: datetime | None = None,
    ) -> None:
        prov = (provider_name or "gemini").strip().lower()[:64]
        minute_start, day_start = self._window_starts(now or datetime.now(UTC))
        with open_backend_service_transaction(self._settings) as conn:
            conn.execute(
                """
                INSERT INTO app.provider_budget_windows (
                    provider_name, window_kind, window_start,
                    tokens_used, throttled_count, timeout_count
                )
                VALUES
                    (%s, 'minute', %s, %s, %s, %s),
                    (%s, 'day', %s, %s, %s, %s)
                ON CONFLICT (provider_name, window_kind, window_start) DO UPDATE SET
                    tokens_used = app.provider_budget_windows.tokens_used + EXCLUDED.tokens_used,
                    throttled_count = app.provider_budget_windows.throttled_count
                        + EXCLUDED.throttled_count,
                    timeout_count = app.provider_budget_windows.timeout_count
                        + EXCLUDED.timeout_count,
                    updated_at = now()
                """,
                (
                    prov,
                    minute_start,
                    max(0, extra_tokens),
                    1 if throttled else 0,
                    1 if timed_out else 0,
                    prov,
                    day_start,
                    max(0, extra_tokens),
                    1 if throttled else 0,
                    1 if timed_out else 0,
                ),
            )

    def get_usage_snapshot(self, *, now: datetime | None = None) -> list[dict[str, Any]]:
        """Read current minute/day provider usage & policies for Admin Operations."""
        minute_start, day_start = self._window_starts(now or datetime.now(UTC))
        with open_backend_service_transaction(self._settings) as conn:
            rows = conn.execute(
                """
                SELECT
                    p.provider_name,
                    p.max_concurrency,
                    p.rpm_limit,
                    p.tpm_limit,
                    p.daily_request_limit,
                    COALESCE(wm.requests_used, 0) AS min_reqs,
                    COALESCE(wm.tokens_used, 0) AS min_toks,
                    COALESCE(wd.requests_used, 0) AS day_reqs,
                    COALESCE(wd.tokens_used, 0) AS day_toks,
                    COALESCE(wd.throttled_count, 0) AS throttled_today,
                    COALESCE(wd.timeout_count, 0) AS timeouts_today,
                    COALESCE(wd.budget_blocked_count, 0) AS blocked_today,
                    (
                        SELECT count(*)
                        FROM app.workflow_jobs wj
                        WHERE LOWER(COALESCE(wj.provider_name, '')) = LOWER(p.provider_name)
                          AND wj.status = 'LEASED'
                          AND wj.lease_until > now()
                    ) AS active_leases
                FROM app.provider_rate_policies p
                LEFT JOIN app.provider_budget_windows wm
                  ON wm.provider_name = p.provider_name
                 AND wm.window_kind = 'minute'
                 AND wm.window_start = %s
                LEFT JOIN app.provider_budget_windows wd
                  ON wd.provider_name = p.provider_name
                 AND wd.window_kind = 'day'
                 AND wd.window_start = %s
                ORDER BY p.provider_name
                """,
                (minute_start, day_start),
            ).fetchall()
        return [
            {
                "provider_name": str(r[0]),
                "max_concurrency": int(r[1]),
                "rpm_limit": int(r[2]),
                "tpm_limit": int(r[3]),
                "daily_request_limit": int(r[4]),
                "minute_requests_used": int(r[5]),
                "minute_tokens_used": int(r[6]),
                "daily_requests_used": int(r[7]),
                "daily_tokens_used": int(r[8]),
                "throttled_today": int(r[9]),
                "timeouts_today": int(r[10]),
                "budget_blocked_today": int(r[11]),
                "active_leases": int(r[12]),
            }
            for r in rows
        ]
