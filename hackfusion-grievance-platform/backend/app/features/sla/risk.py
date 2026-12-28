"""Transparent statistical SLA deadline-risk estimator (explicitly NOT an ML model).

Combines configured SLA deadline, current case age, and historical resolution durations
from `app.historical_grievances` (plus resolved `app.grievances` when present) to classify
open grievances as NORMAL, APPROACHING, AT_RISK, or OVERDUE.
"""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from psycopg import Connection, errors
from pydantic import BaseModel

SlaRiskLevel = Literal[
    "NORMAL",
    "APPROACHING",
    "AT_RISK",
    "OVERDUE",
    "RESOLVED_ON_TIME",
    "RESOLVED_LATE",
]
SlaRiskBasis = Literal["historical_and_age", "sla_threshold_only", "completed", "no_deadline"]

MIN_HISTORICAL_SAMPLES = 3


class HistoricalDurationStats(BaseModel):
    """Descriptive duration summary calculated from past resolved grievances."""

    sample_size: int
    median_hours: float
    p75_hours: float
    p90_hours: float
    mean_hours: float
    source_label: str = "historical_grievances_and_resolved_cases"


class SlaRiskPrediction(BaseModel):
    """Explainable statistical deadline-risk classification (rule-based, not ML)."""

    risk_level: SlaRiskLevel
    basis: SlaRiskBasis
    sample_size: int = 0
    median_resolution_hours: float | None = None
    p75_resolution_hours: float | None = None
    p90_resolution_hours: float | None = None
    case_age_hours: float = 0.0
    remaining_hours: float | None = None
    sla_window_hours: float | None = None
    projected_total_hours: float | None = None
    estimated_breach_ratio: float | None = None
    is_ml_model: bool = False
    explanation: str


def _ensure_utc(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (len(sorted_values) - 1) * pct
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return sorted_values[low]
    weight = rank - low
    return sorted_values[low] * (1.0 - weight) + sorted_values[high] * weight


def compute_duration_stats(
    durations_hours: list[float],
    *,
    source_label: str = "historical_grievances_and_resolved_cases",
) -> HistoricalDurationStats | None:
    """Compute descriptive statistics over strictly non-negative historical durations."""
    valid = sorted(
        float(d) for d in durations_hours if d is not None and math.isfinite(d) and d >= 0
    )
    if not valid:
        return None
    mean_val = sum(valid) / len(valid)
    return HistoricalDurationStats(
        sample_size=len(valid),
        median_hours=round(_percentile(valid, 0.50), 2),
        p75_hours=round(_percentile(valid, 0.75), 2),
        p90_hours=round(_percentile(valid, 0.90), 2),
        mean_hours=round(mean_val, 2),
        source_label=source_label,
    )


def predict_sla_deadline_risk(
    submitted_at: datetime,
    sla_due_at: datetime | None,
    reference_now: datetime,
    *,
    canonical_status: str,
    resolved_at: datetime | None = None,
    historical_stats: HistoricalDurationStats | None = None,
    warning_hours: float = 24.0,
) -> SlaRiskPrediction:
    """Classify SLA deadline risk transparently using SLA window, age, and historical durations.

    Classification precedence:
    1. Completed cases (`RESOLVED` / `CLOSED`) -> RESOLVED_ON_TIME or RESOLVED_LATE.
    2. Missing deadline -> NORMAL (`no_deadline` basis, clearly disclosed).
    3. Past deadline (`remaining_hours < 0`) -> OVERDUE.
    4. Within `warning_hours` (default 24h) -> APPROACHING.
    5. When sufficient historical data exists (`sample_size >= 3`):
       - Projected total duration = `max(case_age_hours, p75_hours)` (or `median_hours` when age
         already exceeds median).
       - If `projected_total_hours > sla_window_hours` or `case_age_hours >= 0.75 * sla_window`,
         classify as AT_RISK.
       - If `p75_hours >= 0.85 * sla_window_hours` or `estimated_breach_ratio >= 0.90`,
         classify as AT_RISK.
    6. Fallback without sufficient historical samples -> threshold-only (`sla_threshold_only`),
       still flagging `case_age_hours >= 0.80 * sla_window_hours` as AT_RISK.
    """
    start = _ensure_utc(submitted_at)
    now = _ensure_utc(reference_now)
    case_age_hours = max(0.0, round((now - start).total_seconds() / 3600.0, 2))

    if sla_due_at is None:
        return SlaRiskPrediction(
            risk_level="NORMAL",
            basis="no_deadline",
            case_age_hours=case_age_hours,
            remaining_hours=None,
            sla_window_hours=None,
            is_ml_model=False,
            explanation=(
                "No SLA deadline is recorded for this grievance; cannot compute breach risk."
            ),
        )

    due = _ensure_utc(sla_due_at)
    sla_window_hours = max(0.01, round((due - start).total_seconds() / 3600.0, 2))
    remaining_hours = round((due - now).total_seconds() / 3600.0, 2)

    if canonical_status.upper() in {"RESOLVED", "CLOSED"}:
        done = _ensure_utc(resolved_at) if resolved_at is not None else now
        on_time = done <= due
        return SlaRiskPrediction(
            risk_level="RESOLVED_ON_TIME" if on_time else "RESOLVED_LATE",
            basis="completed",
            sample_size=historical_stats.sample_size if historical_stats else 0,
            median_resolution_hours=historical_stats.median_hours if historical_stats else None,
            p75_resolution_hours=historical_stats.p75_hours if historical_stats else None,
            p90_resolution_hours=historical_stats.p90_hours if historical_stats else None,
            case_age_hours=case_age_hours,
            remaining_hours=remaining_hours,
            sla_window_hours=sla_window_hours,
            is_ml_model=False,
            explanation=(
                "Case resolved within the configured SLA deadline."
                if on_time
                else "Case resolved after the configured SLA deadline."
            ),
        )

    has_history = (
        historical_stats is not None and historical_stats.sample_size >= MIN_HISTORICAL_SAMPLES
    )

    if remaining_hours < 0:
        return SlaRiskPrediction(
            risk_level="OVERDUE",
            basis="historical_and_age" if has_history else "sla_threshold_only",
            sample_size=historical_stats.sample_size if historical_stats else 0,
            median_resolution_hours=historical_stats.median_hours if historical_stats else None,
            p75_resolution_hours=historical_stats.p75_hours if historical_stats else None,
            p90_resolution_hours=historical_stats.p90_hours if historical_stats else None,
            case_age_hours=case_age_hours,
            remaining_hours=remaining_hours,
            sla_window_hours=sla_window_hours,
            projected_total_hours=case_age_hours,
            estimated_breach_ratio=round(case_age_hours / sla_window_hours, 2),
            is_ml_model=False,
            explanation=(
                f"Statistical estimate (not ML): deadline passed {abs(remaining_hours):.1f}h ago "
                f"(case age {case_age_hours:.1f}h vs SLA window {sla_window_hours:.1f}h)."
            ),
        )

    if remaining_hours <= warning_hours:
        projected = (
            max(case_age_hours, historical_stats.p75_hours)
            if has_history and historical_stats is not None
            else case_age_hours + remaining_hours
        )
        return SlaRiskPrediction(
            risk_level="APPROACHING",
            basis="historical_and_age" if has_history else "sla_threshold_only",
            sample_size=historical_stats.sample_size if historical_stats else 0,
            median_resolution_hours=historical_stats.median_hours if historical_stats else None,
            p75_resolution_hours=historical_stats.p75_hours if historical_stats else None,
            p90_resolution_hours=historical_stats.p90_hours if historical_stats else None,
            case_age_hours=case_age_hours,
            remaining_hours=remaining_hours,
            sla_window_hours=sla_window_hours,
            projected_total_hours=round(projected, 2),
            estimated_breach_ratio=round(projected / sla_window_hours, 2),
            is_ml_model=False,
            explanation=(
                f"Statistical estimate (not ML): {remaining_hours:.1f}h remaining "
                f"(within {warning_hours:.0f}h pre-deadline warning threshold; "
                f"case age {case_age_hours:.1f}h)."
            ),
        )

    if has_history and historical_stats is not None:
        projected_total = max(case_age_hours, historical_stats.p75_hours)
        breach_ratio = round(projected_total / sla_window_hours, 2)
        is_at_risk = (
            projected_total > sla_window_hours
            or breach_ratio >= 0.90
            or case_age_hours >= 0.75 * sla_window_hours
        )
        risk_level: SlaRiskLevel = "AT_RISK" if is_at_risk else "NORMAL"
        return SlaRiskPrediction(
            risk_level=risk_level,
            basis="historical_and_age",
            sample_size=historical_stats.sample_size,
            median_resolution_hours=historical_stats.median_hours,
            p75_resolution_hours=historical_stats.p75_hours,
            p90_resolution_hours=historical_stats.p90_hours,
            case_age_hours=case_age_hours,
            remaining_hours=remaining_hours,
            sla_window_hours=sla_window_hours,
            projected_total_hours=round(projected_total, 2),
            estimated_breach_ratio=breach_ratio,
            is_ml_model=False,
            explanation=(
                f"Statistical estimate (not ML): historical resolution for this category has "
                f"median {historical_stats.median_hours:.1f}h and p75 "
                f"{historical_stats.p75_hours:.1f}h (n={historical_stats.sample_size}) vs "
                f"{sla_window_hours:.1f}h SLA window; current age {case_age_hours:.1f}h "
                f"(projected ratio {breach_ratio:.2f}x)."
            ),
        )

    age_ratio = round(case_age_hours / sla_window_hours, 2)
    fallback_risk: SlaRiskLevel = "AT_RISK" if age_ratio >= 0.80 else "NORMAL"
    return SlaRiskPrediction(
        risk_level=fallback_risk,
        basis="sla_threshold_only",
        sample_size=historical_stats.sample_size if historical_stats else 0,
        median_resolution_hours=historical_stats.median_hours if historical_stats else None,
        p75_resolution_hours=historical_stats.p75_hours if historical_stats else None,
        p90_resolution_hours=historical_stats.p90_hours if historical_stats else None,
        case_age_hours=case_age_hours,
        remaining_hours=remaining_hours,
        sla_window_hours=sla_window_hours,
        projected_total_hours=None,
        estimated_breach_ratio=age_ratio,
        is_ml_model=False,
        explanation=(
            f"Rule-based estimate (not ML, insufficient historical sample "
            f"n={historical_stats.sample_size if historical_stats else 0}): "
            f"case age {case_age_hours:.1f}h of {sla_window_hours:.1f}h SLA window "
            f"({age_ratio * 100:.0f}% elapsed)."
        ),
    )


def load_category_historical_durations(
    conn: Connection[Any],
    *,
    category_id: str,
    department_id: uuid.UUID | None = None,
    priority: str | None = None,
) -> HistoricalDurationStats | None:
    """Load past resolution durations (hours) from historical_grievances + resolved cases."""
    durations: list[float] = []

    try:
        with conn.cursor() as cur:
            cur.execute("SAVEPOINT d3_hist_dur_src")
            if department_id is not None and priority:
                cur.execute(
                    """
                    SELECT EXTRACT(
                        EPOCH FROM (resolution_date::timestamp - submission_date::timestamp)
                    ) / 3600.0
                    FROM app.historical_grievances
                    WHERE category_id = %s
                      AND department_id = %s
                      AND UPPER(COALESCE(priority, '')) = UPPER(%s)
                      AND status IN ('Resolved', 'Closed')
                      AND sensitive = false
                      AND identity_hiding = false
                      AND submission_date IS NOT NULL
                      AND resolution_date IS NOT NULL
                      AND resolution_date >= submission_date
                    LIMIT 250
                    """,
                    (category_id, department_id, priority),
                )
            else:
                cur.execute(
                    """
                    SELECT EXTRACT(
                        EPOCH FROM (resolution_date::timestamp - submission_date::timestamp)
                    ) / 3600.0
                    FROM app.historical_grievances
                    WHERE category_id = %s
                      AND status IN ('Resolved', 'Closed')
                      AND sensitive = false
                      AND identity_hiding = false
                      AND submission_date IS NOT NULL
                      AND resolution_date IS NOT NULL
                      AND resolution_date >= submission_date
                    LIMIT 250
                    """,
                    (category_id,),
                )
            for row in cur.fetchall():
                if row and row[0] is not None:
                    durations.append(float(row[0]))
            cur.execute("RELEASE SAVEPOINT d3_hist_dur_src")
    except errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege:
        with conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT d3_hist_dur_src")

    # Broaden to category across priorities if filtered sample is small.
    if len(durations) < MIN_HISTORICAL_SAMPLES and (department_id is not None or priority):
        try:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT d3_hist_dur_cat")
                cur.execute(
                    """
                    SELECT EXTRACT(
                        EPOCH FROM (resolution_date::timestamp - submission_date::timestamp)
                    ) / 3600.0
                    FROM app.historical_grievances
                    WHERE category_id = %s
                      AND submission_date IS NOT NULL
                      AND resolution_date IS NOT NULL
                      AND resolution_date >= submission_date
                    LIMIT 250
                    """,
                    (category_id,),
                )
                for row in cur.fetchall():
                    if row and row[0] is not None:
                        durations.append(float(row[0]))
                cur.execute("RELEASE SAVEPOINT d3_hist_dur_cat")
        except errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege:
            with conn.cursor() as cur:
                cur.execute("ROLLBACK TO SAVEPOINT d3_hist_dur_cat")

    # Also include live resolved grievances for the same category when accessible under RLS.
    try:
        with conn.cursor() as cur:
            cur.execute("SAVEPOINT d3_live_dur_cat")
            cur.execute(
                """
                SELECT EXTRACT(EPOCH FROM (resolved_at - created_at)) / 3600.0
                FROM app.grievances
                WHERE category_id = %s
                  AND resolved_at IS NOT NULL
                  AND resolved_at >= created_at
                LIMIT 200
                """,
                (category_id,),
            )
            for row in cur.fetchall():
                if row and row[0] is not None:
                    durations.append(float(row[0]))
            cur.execute("RELEASE SAVEPOINT d3_live_dur_cat")
    except errors.UndefinedTable, errors.UndefinedColumn, errors.InsufficientPrivilege:
        with conn.cursor() as cur:
            cur.execute("ROLLBACK TO SAVEPOINT d3_live_dur_cat")

    return compute_duration_stats(durations)
