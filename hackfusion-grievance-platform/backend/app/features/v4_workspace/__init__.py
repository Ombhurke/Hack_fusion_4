"""B11 scoped workspace router package."""

from app.features.v4_workspace.router import (
    V4WorkspaceCasePayload,
    WorkspaceCallerScope,
    WorkspaceCaseDataProvider,
    WorkspaceConsultationView,
    WorkspaceProofPackageView,
    WorkspaceRole,
    get_workspace_caller_scope,
    get_workspace_data_provider,
    router,
)

__all__ = [
    "V4WorkspaceCasePayload",
    "WorkspaceCallerScope",
    "WorkspaceCaseDataProvider",
    "WorkspaceConsultationView",
    "WorkspaceProofPackageView",
    "WorkspaceRole",
    "get_workspace_caller_scope",
    "get_workspace_data_provider",
    "router",
]
