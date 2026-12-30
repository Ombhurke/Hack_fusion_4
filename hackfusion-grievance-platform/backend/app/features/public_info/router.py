"""FastAPI router for Public Information diagnostics and Policy Monitor review workflow."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.features.ai_support.config import AiSupportSettings, get_ai_support_settings
from app.features.public_info.dependencies import (
    get_olostep_client,
    get_policy_monitor_service,
    get_public_information_service,
    require_policy_reviewer,
)
from app.features.public_info.olostep_source import (
    OlostepClient,
    OlostepError,
    discover_notices,
)
from app.features.public_info.policy_monitor import (
    PolicyMonitorConflictError,
    PolicyMonitorNotFoundError,
    PolicyMonitorPermissionError,
    PolicyMonitorService,
    PolicyMonitorStateError,
)
from app.features.public_info.schemas import (
    NotificationQueueEntry,
    PolicyDiscoveryResponse,
    PolicyMonitorDecisionRequest,
    PolicyReviewItemRecord,
    PolicyRollbackRequest,
    PolicySourceRecord,
    PolicySubscriberPreferenceRequest,
    PublicInfoMetricsSnapshot,
    PublishedPolicyKnowledgeVersion,
)
from app.features.public_info.service import PublicInformationService

router = APIRouter(prefix="/public-info", tags=["public-info"])


@router.get(
    "/health",
    response_model=PublicInfoMetricsSnapshot,
    summary="Non-secret operational flags & metrics for Public Info & Policy Monitor",
)
def get_public_info_health(
    service: PublicInformationService = Depends(get_public_information_service),
    monitor: PolicyMonitorService = Depends(get_policy_monitor_service),
    ai_settings: AiSupportSettings = Depends(get_ai_support_settings),
) -> PublicInfoMetricsSnapshot:
    pending = len(monitor.repo.list_reviews(status="pending"))
    published = len(monitor.repo.list_published_versions())
    return service.metrics_snapshot(
        pending_review_count=pending,
        published_versions_count=published,
    ).model_copy(
        update={
            "olostep_enabled": ai_settings.olostep_ready and ai_settings.policy_monitoring_enabled,
            "lab_dataset_authoritative": ai_settings.policy_lab_dataset_authoritative,
        }
    )


@router.get(
    "/policy-monitor/sources",
    response_model=list[PolicySourceRecord],
)
def list_monitored_sources(
    _reviewer: AuthenticatedCitizen = Depends(require_policy_reviewer),
    monitor: PolicyMonitorService = Depends(get_policy_monitor_service),
) -> list[PolicySourceRecord]:
    return monitor.repo.list_sources()


@router.post(
    "/policy-monitor/poll",
    summary="Trigger bounded conditional poll across enabled policy sources",
)
async def trigger_policy_poll(
    _reviewer: AuthenticatedCitizen = Depends(require_policy_reviewer),
    monitor: PolicyMonitorService = Depends(get_policy_monitor_service),
) -> dict[str, object]:
    results = await monitor.poll_all_enabled()
    due_published = monitor.publish_due_scheduled()
    return {
        "polled": results,
        "scheduled_published_count": len(due_published),
    }


@router.post(
    "/policy-monitor/sources/{source_id}/discover",
    response_model=PolicyDiscoveryResponse,
    summary="Search one official site for notices and send new ones to review",
)
async def discover_policy_notices(
    source_id: str = Path(min_length=2, max_length=64, pattern=r"^[a-z0-9:-]+$"),
    _reviewer: AuthenticatedCitizen = Depends(require_policy_reviewer),
    monitor: PolicyMonitorService = Depends(get_policy_monitor_service),
    client: OlostepClient | None = Depends(get_olostep_client),
    ai_settings: AiSupportSettings = Depends(get_ai_support_settings),
) -> PolicyDiscoveryResponse:
    if client is None or not ai_settings.policy_monitoring_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "Notice search with Olostep is turned off.")
    try:
        return await discover_notices(
            monitor, client, source_id, limit=ai_settings.policy_olostep_max_notices
        )
    except PolicyMonitorNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown policy source.") from exc
    except OlostepError as exc:
        busy = exc.code in {"budget_reached", "rate_limited"}
        raise HTTPException(429 if busy else 502, str(exc)) from exc


@router.get(
    "/policy-monitor/reviews",
    response_model=list[PolicyReviewItemRecord],
)
def list_policy_reviews(
    status_filter: str | None = Query(default=None),
    _reviewer: AuthenticatedCitizen = Depends(require_policy_reviewer),
    monitor: PolicyMonitorService = Depends(get_policy_monitor_service),
) -> list[PolicyReviewItemRecord]:
    return monitor.repo.list_reviews(status=status_filter)


@router.post(
    "/policy-monitor/reviews/{review_id}/decision",
    response_model=PolicyReviewItemRecord,
)
def decide_policy_review(
    review_id: str,
    payload: PolicyMonitorDecisionRequest,
    reviewer: AuthenticatedCitizen = Depends(require_policy_reviewer),
    monitor: PolicyMonitorService = Depends(get_policy_monitor_service),
) -> PolicyReviewItemRecord:
    try:
        return monitor.decide_review(review_id=review_id, request=payload, reviewer=reviewer)
    except PolicyMonitorNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PolicyMonitorPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except PolicyMonitorConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except PolicyMonitorStateError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post(
    "/policy-monitor/reviews/{review_id}/rollback",
    summary="Roll back published policy knowledge to previous approved version",
)
def rollback_policy_review(
    review_id: str,
    payload: PolicyRollbackRequest,
    reviewer: AuthenticatedCitizen = Depends(require_policy_reviewer),
    monitor: PolicyMonitorService = Depends(get_policy_monitor_service),
) -> dict[str, object]:
    try:
        return monitor.rollback(review_id=review_id, request=payload, reviewer=reviewer)
    except PolicyMonitorNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PolicyMonitorPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except PolicyMonitorStateError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get(
    "/policy-monitor/published",
    response_model=list[PublishedPolicyKnowledgeVersion],
)
def list_published_knowledge_versions(
    _reviewer: AuthenticatedCitizen = Depends(require_policy_reviewer),
    monitor: PolicyMonitorService = Depends(get_policy_monitor_service),
) -> list[PublishedPolicyKnowledgeVersion]:
    return monitor.repo.list_published_versions()


@router.get(
    "/policy-monitor/notifications",
    response_model=list[NotificationQueueEntry],
)
def list_queued_notifications(
    _reviewer: AuthenticatedCitizen = Depends(require_policy_reviewer),
    monitor: PolicyMonitorService = Depends(get_policy_monitor_service),
) -> list[NotificationQueueEntry]:
    return monitor.repo.list_notifications()


@router.post(
    "/policy-monitor/subscriptions/me",
    summary="Manage signed-in user opt-in policy update notifications",
)
def set_my_policy_subscription(
    payload: PolicySubscriberPreferenceRequest,
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    monitor: PolicyMonitorService = Depends(get_policy_monitor_service),
) -> dict[str, object]:
    return monitor.register_subscriber_preference(
        subscriber_id=str(actor.user_id),
        pref=payload,
    )
