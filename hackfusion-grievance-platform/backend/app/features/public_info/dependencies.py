"""FastAPI dependency wiring for Public Information Search and Policy Monitoring."""

from __future__ import annotations

from functools import lru_cache

from fastapi import Depends, HTTPException, status

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.features.ai_support.config import AiSupportSettings, get_ai_support_settings
from app.features.public_info.policy_monitor import (
    InMemoryPolicyMonitorRepository,
    PolicyMonitorService,
    _is_authorized_reviewer,
)
from app.features.public_info.service import PublicInformationService


@lru_cache(maxsize=1)
def get_public_information_service() -> PublicInformationService:
    return PublicInformationService(settings=get_ai_support_settings())


@lru_cache(maxsize=1)
def get_policy_monitor_repository() -> InMemoryPolicyMonitorRepository:
    return InMemoryPolicyMonitorRepository()


def get_policy_monitor_service(
    repo: InMemoryPolicyMonitorRepository = Depends(get_policy_monitor_repository),
    ai_settings: AiSupportSettings = Depends(get_ai_support_settings),
) -> PolicyMonitorService:
    return PolicyMonitorService(repo=repo, settings=ai_settings)


def require_policy_reviewer(
    actor: AuthenticatedCitizen = Depends(get_current_citizen),
    ai_settings: AiSupportSettings = Depends(get_ai_support_settings),
) -> AuthenticatedCitizen:
    if not _is_authorized_reviewer(actor, ai_settings):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Authorized policy reviewer role required.",
        )
    return actor
