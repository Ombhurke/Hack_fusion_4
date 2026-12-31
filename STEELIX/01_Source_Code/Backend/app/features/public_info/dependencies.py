"""FastAPI dependency wiring for Public Information Search and Policy Monitoring."""

from __future__ import annotations

from functools import lru_cache

from fastapi import Depends, HTTPException, status

from app.core.auth import AuthenticatedCitizen, get_current_citizen
from app.features.ai_support.config import AiSupportSettings, get_ai_support_settings
from app.features.public_info.durable_repo import DurablePolicyMonitorRepository
from app.features.public_info.olostep_source import OlostepClient, OlostepPolicyFetcher
from app.features.public_info.policy_monitor import (
    HttpxPolicyFetcher,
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
    return DurablePolicyMonitorRepository()


@lru_cache(maxsize=1)
def _shared_olostep_client(api_key: str, daily_credit_limit: int) -> OlostepClient:
    return OlostepClient(
        api_key=api_key,
        daily_credit_limit=daily_credit_limit,
        credit_store=get_policy_monitor_repository(),
    )


def get_olostep_client(
    ai_settings: AiSupportSettings = Depends(get_ai_support_settings),
) -> OlostepClient | None:
    """None unless the feature is on and a key is set."""
    if not ai_settings.olostep_ready:
        return None
    return _shared_olostep_client(
        str(ai_settings.olostep_api_key).strip(), ai_settings.policy_olostep_daily_credit_limit
    )


def get_civic_rights_olostep_client(
    ai_settings: AiSupportSettings = Depends(get_ai_support_settings),
) -> OlostepClient | None:
    """Return shared Olostep client for Sahayak civic-rights lookup whenever a key is set."""
    if not ai_settings.civic_rights_olostep_ready:
        return None
    return _shared_olostep_client(
        str(ai_settings.olostep_api_key).strip(), ai_settings.policy_olostep_daily_credit_limit
    )


def get_policy_monitor_service(
    repo: InMemoryPolicyMonitorRepository = Depends(get_policy_monitor_repository),
    ai_settings: AiSupportSettings = Depends(get_ai_support_settings),
    olostep: OlostepClient | None = Depends(get_olostep_client),
) -> PolicyMonitorService:
    monitor = PolicyMonitorService(repo=repo, settings=ai_settings)
    if olostep is None:
        return monitor
    fetcher = OlostepPolicyFetcher(
        direct=HttpxPolicyFetcher(allowed_hosts=monitor.allowed_hosts),
        client=olostep,
        allowed_hosts=monitor.allowed_hosts,
    )
    return PolicyMonitorService(repo=repo, settings=ai_settings, fetcher=fetcher)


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
