# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Application error taxonomy."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ErrorContext:
    """Machine-readable error metadata driving centralized HTTP mapping."""

    code: str
    http_status: int = 500
    retryable: bool = False
    user_visible: bool = True
    alert: bool = False


class AppError(Exception):
    """Base class for expected application failures."""

    context = ErrorContext(code="app_error")


class ValidationAppError(AppError):
    """Invalid caller input."""

    context = ErrorContext(code="validation_error", http_status=400)


class AuthorizationError(AppError):
    """Caller is not allowed to perform an action."""

    context = ErrorContext(code="authorization_error", http_status=403)


class AuthenticationError(AppError):
    """Caller credentials are missing or invalid."""

    context = ErrorContext(code="authentication_error", http_status=401)


class AuthenticationUnavailableError(AppError):
    """The identity provider's signing keys are temporarily unavailable."""

    context = ErrorContext(
        code="authentication_unavailable", http_status=503, retryable=True, user_visible=False
    )


class ThreadNotFoundError(AppError):
    """Thread does not exist or belongs to another user (deliberately indistinguishable)."""

    context = ErrorContext(code="thread_not_found", http_status=404)


class ThreadBusyError(AppError):
    """Another run is already in flight on this thread (ADR 0005 reject strategy)."""

    context = ErrorContext(code="thread_busy", http_status=409, retryable=True)


class ApprovalNotFoundError(AppError):
    """No pending approval with this ID for the caller: missing, another user's, or decided."""

    context = ErrorContext(code="approval_not_found", http_status=404)


class ApprovalPendingError(AppError):
    """The thread waits for a decision on a tool call; it takes no new message until then."""

    context = ErrorContext(code="approval_pending", http_status=409)


class MemoryDisabledError(AppError):
    """Per-user memory is not enabled on this deployment."""

    context = ErrorContext(code="memory_disabled", http_status=404)


class MemoryNotFoundError(AppError):
    """The caller has no memory with this ID (missing or someone else's: the same answer)."""

    context = ErrorContext(code="memory_not_found", http_status=404)


class MemoryFullError(AppError):
    """The user's memory holds as many items as the operator allows."""

    context = ErrorContext(code="memory_full", http_status=409)


class KnowledgeDisabledError(AppError):
    """The Knowledge Engine is not enabled on this deployment."""

    context = ErrorContext(code="knowledge_disabled", http_status=404)


class KnowledgeBaseNotFoundError(AppError):
    """The caller has no live knowledge base with this ID (missing, deleted or someone else's)."""

    context = ErrorContext(code="knowledge_base_not_found", http_status=404)


class KnowledgeAccessDeniedError(AppError):
    """The caller may see this knowledge base but not change it this way (RAG-09.03): a base
    they cannot see at all is `knowledge_base_not_found` instead."""

    context = ErrorContext(code="knowledge_access_denied", http_status=403)


class KnowledgeRoleNotShareableError(AppError):
    """A grant names a role outside `APP_KNOWLEDGE_SHARING_ROLES`: bases are shared only with
    roles the operator listed."""

    context = ErrorContext(code="knowledge_role_not_shareable", http_status=422)


class KnowledgePersonalRolesOffError(AppError):
    """A role was added to a personal base after the first company was created: it would give nobody
    access (ADR 0023 decision 8)."""

    context = ErrorContext(code="knowledge_personal_role_sharing_off", http_status=422)


class KnowledgeDocumentNotFoundError(AppError):
    """The caller has no live document with this ID (missing, deleted or someone else's)."""

    context = ErrorContext(code="knowledge_document_not_found", http_status=404)


class DataSourcesDisabledError(AppError):
    """Workspaces' own data sources are not enabled on this deployment (ADR 0024)."""

    context = ErrorContext(code="data_sources_disabled", http_status=404)


class DataSourceNotFoundError(AppError):
    """The caller's workspace has no data source with this ID (missing or another's)."""

    context = ErrorContext(code="data_source_not_found", http_status=404)


class DataSourcesUnavailableError(AppError):
    """The Data Gateway did not answer, or could not do it now."""

    context = ErrorContext(code="data_sources_unavailable", http_status=503, retryable=True)


class DataSourceRefusedError(AppError):
    """Nothing was done, and why: one of the gateway's fixed codes."""

    def __init__(self, code: str, http_status: int) -> None:
        super().__init__(code)
        self.context = ErrorContext(code=f"data_source_{code}", http_status=http_status)


class WorkspaceRequiredError(AppError):
    """A company route was called without `X-Workspace-Id`: a personal workspace has no members."""

    context = ErrorContext(code="workspace_required", http_status=400)


class WorkspaceRoleError(AppError):
    """The caller's role in the company does not allow this (ADR 0023 decision 6)."""

    context = ErrorContext(code="workspace_role_insufficient", http_status=403)


class WorkspaceMemberNotFoundError(AppError):
    """No active member of this company has that ID; one of another company is the same."""

    context = ErrorContext(code="workspace_member_not_found", http_status=404)


class WorkspaceInvitationNotFoundError(AppError):
    """No usable invitation: unknown, used, expired, revoked or another company's look the same."""

    context = ErrorContext(code="workspace_invitation_not_found", http_status=404)


class WorkspaceTooManyInvitationsError(AppError):
    """The company already has as many open invitations as it may have."""

    context = ErrorContext(code="workspace_too_many_invitations", http_status=409)


class WorkspaceAlreadyMemberError(AppError):
    """The person is already in the company; a link never changes their role."""

    context = ErrorContext(code="workspace_already_member", http_status=409)


class WorkspaceNameMismatchError(AppError):
    """The name typed to confirm a company's deletion is not its name."""

    context = ErrorContext(code="workspace_name_mismatch", http_status=409)


class WorkspaceLastOwnerError(AppError):
    """The change would leave the company without an owner."""

    context = ErrorContext(code="workspace_last_owner", http_status=409)


class IdempotencyKeyReusedError(AppError):
    """The caller already used this `Idempotency-Key` for another base or a deleted document."""

    context = ErrorContext(code="idempotency_key_reused", http_status=409)


class UploadRefusedError(AppError):
    """An upload refused before anything is stored, with its stable code and HTTP status."""

    def __init__(self, code: str, http_status: int) -> None:
        super().__init__(code)
        self.context = ErrorContext(code=code, http_status=http_status)


class UploadBusyError(AppError):
    """This process is reading as many uploads as `APP_KNOWLEDGE_UPLOAD_CONCURRENCY` allows,
    or the caller already holds its share of them."""

    context = ErrorContext(code="upload_busy", http_status=429, retryable=True)


class DownloadBusyError(AppError):
    """This process is sending as many downloads as `APP_KNOWLEDGE_DOWNLOAD_CONCURRENCY` allows,
    or the caller already holds its share of them."""

    context = ErrorContext(code="download_busy", http_status=429, retryable=True)


class IngestionConcurrencyError(AppError):
    """The caller has `APP_KNOWLEDGE_MAX_INGESTING_PER_USER` documents still being ingested."""

    context = ErrorContext(code="ingestion_concurrency_exceeded", http_status=429, retryable=True)


class KnowledgeBaseLimitError(AppError):
    """The caller has as many knowledge bases as the operator allows."""

    context = ErrorContext(code="knowledge_base_limit_reached", http_status=409)


class KnowledgeReindexRunningError(AppError):
    """A self-hosted base cannot be added while all bases are re-indexed for a hosted model."""

    context = ErrorContext(code="knowledge_reindex_running", http_status=409, retryable=True)


class ExportTooLargeError(AppError):
    """A user export page exceeds the configured response-size cap."""

    context = ErrorContext(code="export_too_large", http_status=413)


class CapacityError(AppError):
    """The process is at its concurrent-stream limit."""

    context = ErrorContext(code="too_many_streams", http_status=503, retryable=True)


class ConcurrentRunsExceededError(AppError):
    """Caller exceeded its concurrent invoke/stream run allowance."""

    context = ErrorContext(code="too_many_concurrent_runs", http_status=429, retryable=True)


class QuotaExceededError(AppError):
    """Caller exceeded the rolling provider-token budget."""

    context = ErrorContext(code="quota_exceeded", http_status=429, retryable=True)

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("user token budget exceeded")
        self.retry_after_seconds = max(1, retry_after_seconds)


class WorkspaceRunsExceededError(ConcurrentRunsExceededError):
    """The company has as many runs in flight as it may have (ADR 0023; WS-04.01)."""

    context = ErrorContext(
        code="workspace_too_many_concurrent_runs", http_status=429, retryable=True
    )


class WorkspaceQuotaExceededError(QuotaExceededError):
    """The company's members together spent its rolling token budget."""

    context = ErrorContext(code="workspace_quota_exceeded", http_status=429, retryable=True)


class RunTimeoutError(AppError):
    """A whole agent run exceeded `APP_RUN_TIMEOUT_SECONDS`."""

    context = ErrorContext(code="run_timeout", http_status=504, retryable=True)


class ShuttingDownError(AppError):
    """The server is shutting down; the run was stopped."""

    context = ErrorContext(code="service_shutting_down", http_status=503, retryable=True)


class ConfigurationError(AppError):
    """Application or provider misconfiguration."""

    context = ErrorContext(
        code="configuration_error", http_status=500, user_visible=False, alert=True
    )


class ProviderError(AppError):
    """Model provider returned an unexpected failure."""

    context = ErrorContext(
        code="provider_error", http_status=502, retryable=True, user_visible=False, alert=True
    )


class RateLimitError(AppError):
    """Model provider rejected the request due to rate limiting."""

    context = ErrorContext(code="rate_limit_error", http_status=429, retryable=True)


class ProviderQuotaError(AppError):
    """Model provider account has no remaining credit or quota; retrying cannot help."""

    context = ErrorContext(
        code="provider_quota_exhausted", http_status=503, user_visible=False, alert=True
    )


class ProviderTimeoutError(AppError):
    """Model provider did not respond within the configured timeout."""

    context = ErrorContext(code="provider_timeout_error", http_status=504, retryable=True)


class ToolExecutionError(AppError):
    """Tool failed after local validation."""

    context = ErrorContext(
        code="tool_execution_error",
        http_status=502,
        retryable=True,
        user_visible=False,
        alert=True,
    )


class StructuredOutputError(AppError):
    """Agent failed to produce a valid structured response."""

    context = ErrorContext(
        code="structured_output_error",
        http_status=502,
        retryable=True,
        user_visible=False,
        alert=True,
    )


class PersistenceError(AppError):
    """Thread persistence backend (checkpointer) is unavailable or failed."""

    context = ErrorContext(
        code="persistence_error",
        http_status=503,
        retryable=True,
        user_visible=False,
        alert=True,
    )


class AgentStepLimitError(AppError):
    """The agent used its `APP_MAX_AGENT_ITERATIONS` model calls without finishing."""

    context = ErrorContext(code="agent_step_limit_exceeded", http_status=422)


class AgentExecutionError(AppError):
    """Agent execution failed for a reason not otherwise classified."""

    context = ErrorContext(
        code="agent_execution_error",
        http_status=500,
        retryable=True,
        user_visible=False,
        alert=True,
    )
