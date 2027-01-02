# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""FastAPI entrypoint."""

from __future__ import annotations

import asyncio
import functools
import hashlib
import hmac
import importlib
import ipaddress
import json
import math
import re
import secrets
import signal
import sys
import threading
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import replace
from datetime import UTC, datetime
from types import FrameType
from typing import Annotated, Any
from urllib.parse import quote, urlsplit

import anyio
import structlog
import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from sse_starlette.sse import EventSourceResponse
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from uvicorn.supervisors import ChangeReload

from neuron_agent.agents.factory import build_registry
from neuron_agent.api.multipart import read_upload
from neuron_agent.config.settings import Settings, get_settings
from neuron_agent.errors.base import (
    AppError,
    AuthenticationError,
    AuthorizationError,
    ConcurrentRunsExceededError,
    DownloadBusyError,
    IngestionConcurrencyError,
    KnowledgeDisabledError,
    PersistenceError,
    QuotaExceededError,
    ShuttingDownError,
    UploadBusyError,
    UploadRefusedError,
    WorkspaceInvitationNotFoundError,
    WorkspaceRequiredError,
)
from neuron_agent.knowledge.blobs import build_blob_store
from neuron_agent.knowledge.parsing import DOCX, MARKDOWN, PDF, PPTX, TEXT, XLSX
from neuron_agent.knowledge.providers import (
    create_embedding_provider,
    create_reindex_embedding_provider,
)
from neuron_agent.knowledge.reranking import create_reranker
from neuron_agent.knowledge.retrieval import Retriever
from neuron_agent.knowledge.service import DocumentSort, DocumentStatusGroup, KnowledgeBases
from neuron_agent.observability import metrics
from neuron_agent.observability.audit import audit
from neuron_agent.observability.langsmith_governance import configure_langsmith
from neuron_agent.observability.logging import (
    bind_correlation_context,
    configure_logging,
    log_startup_configuration,
)
from neuron_agent.observability.telemetry import (
    configure_telemetry,
    instrument_app,
    record_correlation_id,
)
from neuron_agent.persistence.checkpointer import build_persistence
from neuron_agent.persistence.guards import build_pre_limiter, build_rate_limiter
from neuron_agent.persistence.workspaces import PostgresWorkspaces
from neuron_agent.schemas.agent import (
    AgentRequest,
    AgentResponse,
    ApprovalDecisionRequest,
    ApprovalRequiredResponse,
    FeedbackRequest,
    FeedbackResponse,
    MemoriesResponse,
    MemoryErasureResponse,
    RenameThreadRequest,
    ThreadHistoryResponse,
    ThreadTitleResponse,
    UserDataErasureResponse,
    UserDataExportResponse,
    UserThreadsResponse,
)
from neuron_agent.schemas.knowledge import (
    TITLE_MAX,
    DocumentAccepted,
    ExportedKnowledgeBase,
    KnowledgeBase,
    KnowledgeBaseCreate,
    KnowledgeBasesResponse,
    KnowledgeBaseUpdate,
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeDocumentsResponse,
    KnowledgeErasureResponse,
    KnowledgeGrants,
    KnowledgeSearchHit,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
    KnowledgeSharing,
    WebPageAdd,
    document_title,
)
from neuron_agent.schemas.workspaces import (
    UsageOfLimit,
    WorkspaceDeletion,
    WorkspaceDeletionRequest,
    WorkspaceExport,
    WorkspaceInvitationCreate,
    WorkspaceInvitationCreated,
    WorkspaceInvitationsResponse,
    WorkspaceJoin,
    WorkspaceJoined,
    WorkspaceMembersResponse,
    WorkspaceMemberUpdate,
    WorkspacesResponse,
    WorkspaceUsage,
)
from neuron_agent.security import identity_assertion
from neuron_agent.security.auth import (
    Principal,
    RequestSecurity,
    get_shared_token_verifier,
    ip_rate_key,
    member_key,
    persistence_unavailable,
    principal_owner_key,
    require_permission,
)
from neuron_agent.security.input_policy import validate_safe_url
from neuron_agent.security.workspaces import WORKSPACE_HEADER, WorkspaceMembership
from neuron_agent.services.agent_service import AgentService, PreparedRun
from neuron_agent.services.data_sources import (
    ConnectSourceRequest,
    DataSourceDefinitions,
    DataSourceEdit,
    DataSources,
    DataSourceState,
    DataSourceTables,
    ManageReply,
    SourceTables,
    WorkspaceDataSources,
)

settings = get_settings()
configure_logging(
    level=settings.log_level,
    service=settings.name,
    version=settings.version,
    environment=settings.env,
)
logger = structlog.get_logger(__name__)
configure_langsmith(settings)
telemetry = configure_telemetry(settings)
persistence = build_persistence(settings)
# Built on first search: the embedding provider can need credentials a deployment without
# knowledge never sets. The knowledge tools share it, with its embedding cache and connections.
retriever = functools.cache(
    lambda: Retriever(
        settings,
        lambda: persistence.pool,
        create_embedding_provider(settings),
        create_reranker(settings),
        create_reindex_embedding_provider(settings),
    )
)
service = AgentService(
    settings, persistence=persistence, retriever=retriever, workspaces=lambda: workspaces
)
_built_retriever = retriever  # what the lifespan closes, even where a test swaps `retriever`
knowledge = KnowledgeBases(
    settings, lambda: persistence.pool, functools.cache(lambda: build_blob_store(settings))
)
data_sources = DataSources(settings, lambda: workspaces)
auth_verifier = get_shared_token_verifier(settings)


_READINESS_INTERVAL_SECONDS = 15.0


async def _watch_readiness() -> None:
    """Evaluate readiness every interval for the `neuron.service.ready` gauge; never raises.

    The probe endpoint records nothing, so no external prober is needed and a flood of probe
    requests cannot move the gauge. A failing evaluation is logged once per error type until
    readiness next succeeds, and records nothing, so the gauge goes stale and its series disappears.
    """
    failed: set[str] = set()
    while True:
        try:
            metrics.record_readiness(await service.is_ready() and await auth_verifier.ready())
            failed.clear()
        except Exception as exc:  # the loop must outlive any one failure
            name = type(exc).__name__
            if name not in failed:
                failed.add(name)
                logger.warning("readiness_watch_failed", error_type=name)
        await asyncio.sleep(_READINESS_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    log_startup_configuration(settings)
    if settings.unauthenticated_by_default:
        # Here and not only in `main()`: another server, such as `uvicorn`, never runs that.
        raise RuntimeError(
            "Refusing to serve without authentication by default: set APP_AUTH_MODE=jwt, or "
            "APP_AUTH_MODE=none on a machine that only you can reach."
        )
    if (registry := await build_registry(settings)) is not None:
        service.use_registry(registry)
    await service.startup()
    metrics.quiet_readiness_when(lambda: service.draining)
    watcher = asyncio.create_task(_watch_readiness())
    try:
        yield
    finally:
        watcher.cancel()
        with suppress(asyncio.CancelledError):
            await watcher
        metrics.quiet_readiness_when(None)
        await service.shutdown()
        await data_sources.aclose()
        if _built_retriever.cache_info().currsize:
            await _built_retriever().aclose()
        if telemetry is not None:
            # Flushing can block until the export timeout when the Collector is down.
            await anyio.to_thread.run_sync(telemetry.shutdown)


app = FastAPI(title=settings.name, version=settings.version, lifespan=lifespan)
# Uses the global providers, which are no-ops unless APP_OTEL_ENABLED=true.
instrument_app(app)
# Separate instances, so a flood of junk `ip:` keys cannot evict a principal's bucket.
ip_rate_limiter = build_rate_limiter(settings, persistence)
principal_rate_limiter = build_rate_limiter(settings, persistence)
workspaces: PostgresWorkspaces = PostgresWorkspaces(
    lambda: persistence.pool, settings.auth_issuer_id
)
# In front of a shared `ip_rate_limiter`, so an unauthenticated flood is shed without a
# database write per request (None when the limiter is itself in memory).
ip_pre_limiter = build_pre_limiter(settings)
# The same for signed-in callers, whose flood would otherwise hold the shared limiter's few slots.
principal_pre_limiter = build_pre_limiter(settings)


_RATE_LIMITED_PREFIXES = (
    "/v1/agent/",
    "/v1/threads/",
    "/v1/me/",
    "/v1/knowledge/",
    "/v1/workspace/",
)
_DOCS_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"})
# The API only returns JSON and SSE; nothing may load, run or frame its responses.
_CONTENT_SECURITY_POLICY = "default-src 'none'; frame-ancestors 'none'"
_LOG_IDENTITY_KEY = secrets.token_bytes(32)
# On server shutdown, open streams get this long to send their final `error` event.
_STREAM_SHUTDOWN_GRACE_SECONDS = 2.0
# A client that stops reading for this long is disconnected, freeing its run and lease.
_STREAM_SEND_TIMEOUT_SECONDS = 30.0


class _CleanupEventSourceResponse(EventSourceResponse):
    """An `EventSourceResponse` that runs `on_close` however the response ends.

    sse-starlette's `background` hook is skipped when sending fails (the client is gone
    before headers, or `send_timeout` fires). The run lease must still be released, or the
    thread stays busy and the stream slot leaks.
    """

    def __init__(self, *args: Any, on_close: Callable[[], Awaitable[None]], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._on_close = on_close

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self._on_close()


_UPLOAD_PATH = re.compile(r"/v1/knowledge/bases/[^/]+/documents")
# Multipart framing and the title field, on top of the file's own cap.
_UPLOAD_OVERHEAD_BYTES = 65_536
# 50 MB at about 1.4 Mbit/s; a body still arriving after this frees its upload slot.
_UPLOAD_READ_SECONDS = 300
# The same budget for sending a download, so a slow reader cannot keep its slot.
_DOWNLOAD_SEND_SECONDS = 300
# A transfer must also keep up this rate after a start, so that one sent byte by byte frees its
# slot long before that.
_TRANSFER_START_SECONDS = 15
_TRANSFER_MIN_BYTES_PER_SECOND = 16_384
# Every other body is small (`APP_MAX_REQUEST_BODY_BYTES`, at most 1 MB) and is read before the
# caller is known.
_BODY_READ_SECONDS = 30


class _Pace:
    """The time a transfer has left: more as bytes move, at most `seconds` in all."""

    def __init__(self, seconds: float) -> None:
        self._started = anyio.current_time()
        self._last = self._started + seconds
        self.scope = anyio.CancelScope()
        self.moved(0)

    def moved(self, total: int) -> None:
        """`total` bytes have moved so far."""
        earned = _TRANSFER_START_SECONDS + total / _TRANSFER_MIN_BYTES_PER_SECOND
        self.scope.deadline = min(self._last, self._started + earned)


def upload_body_limit() -> int:
    return settings.knowledge_parse_max_bytes + _UPLOAD_OVERHEAD_BYTES


# One owner may hold this many of a process's upload or download slots, and never the last one
# beside another, so two accounts cannot take every slot and turn every other tenant's request
# into a `429`.
_SLOTS_PER_OWNER = 2


class _MemorySlots:
    """Files this process holds in memory at once (uploads being checked, downloads being
    sent), capped in total and per owner; a request over either cap raises `busy`."""

    def __init__(self, limit: Callable[[], int], busy: type[AppError]) -> None:
        self._limit = limit
        self._busy = busy
        self.in_flight = 0
        self._by_owner: dict[str, int] = {}

    def acquire(self, owner_key: str) -> None:
        limit, held = self._limit(), self._by_owner.get(owner_key, 0)
        free = limit - self.in_flight
        if free < 1 or held >= _SLOTS_PER_OWNER or (held and free == 1):
            raise self._busy("too many transfers in progress")
        self.in_flight += 1
        self._by_owner[owner_key] = held + 1

    def release(self, owner_key: str) -> None:
        self.in_flight -= 1
        if (held := self._by_owner[owner_key] - 1) == 0:
            del self._by_owner[owner_key]
        else:
            self._by_owner[owner_key] = held

    @contextmanager
    def take(self, owner_key: str) -> Iterator[None]:
        self.acquire(owner_key)
        try:
            yield
        finally:
            self.release(owner_key)


_upload_slots = _MemorySlots(lambda: settings.knowledge_upload_concurrency, UploadBusyError)
_download_slots = _MemorySlots(lambda: settings.knowledge_download_concurrency, DownloadBusyError)


_DOWNLOAD_PART_BYTES = 65_536


class _ReleasingResponse(Response):
    """A `Response` that runs `on_close` however sending ends: Starlette skips `background`
    when sending fails, and a download slot must be held until the body has been sent. A
    body not sent within `_DOWNLOAD_SEND_SECONDS`, or sent too slowly (`_Pace`), is abandoned,
    so a slow reader frees it."""

    def __init__(self, *args: Any, on_close: Callable[[], None], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._on_close = on_close

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        pace = _Pace(_DOWNLOAD_SEND_SECONDS)

        async def in_parts(message: Message) -> None:
            """The body in parts, because a server waits for a slow reader between them."""
            body = message.get("body", b"")
            for start in range(0, len(body) or 1, _DOWNLOAD_PART_BYTES):
                end = start + _DOWNLOAD_PART_BYTES
                if body:
                    message = {**message, "body": body[start:end], "more_body": end < len(body)}
                await send(message)
                pace.moved(end)

        try:
            with pace.scope:
                await super().__call__(scope, receive, in_parts)
        finally:
            self._on_close()


class _RequestBodyLimitMiddleware:
    """Enforce `APP_MAX_REQUEST_BODY_BYTES` on the bytes received, not on `Content-Length`.

    A chunked body has no `Content-Length`, and a declared length can understate the body,
    so the ASGI `receive` channel is read here, before routing and authentication, and
    stops at `limit + 1` bytes (one chunk past the limit at most). The buffered body, at
    most `limit` bytes, is replayed to the app; later `receive` calls (disconnect
    detection on streams) go straight to the server. ADR 0008 decision 5.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        root = scope.get("root_path", "")
        if root and path.startswith(root):
            path = path[len(root) :] or "/"
        upload = scope.get("method") == "POST" and _UPLOAD_PATH.fullmatch(path) is not None
        limit = upload_body_limit() if upload else settings.max_request_body_bytes
        declared_size: int | None = None
        for name, value in scope["headers"]:
            if name == b"content-length":
                try:
                    if not (value.isascii() and value.isdigit()):
                        raise ValueError
                    declared_size = int(value)
                except ValueError:
                    await self._reject(scope, receive, send, 400, "validation_error")
                    return
        if declared_size is not None and declared_size > limit:
            logger.warning("agent_request_body_too_large", content_length=declared_size)
            await self._reject(scope, receive, send, 413, "payload_too_large")
            return
        if upload:
            # Not buffered: the upload route counts the stream itself (`read_upload`).
            await self.app(scope, receive, send)
            return
        body = bytearray()
        first: Message | None = None
        disconnected: Message | None = None
        deadline = anyio.current_time() + _BODY_READ_SECONDS
        while True:
            message = None
            with anyio.CancelScope(deadline=deadline):
                message = await receive()
            if message is None:
                logger.warning("agent_request_body_timeout", received=len(body))
                await self._reject(scope, receive, send, 408, "request_timeout")
                return
            if "body" not in message:  # a disconnect, not body data
                disconnected = message
                break
            first = first or message
            body += message.get("body", b"")
            if len(body) > limit:
                logger.warning(
                    "agent_request_body_too_large", content_length=declared_size, received=len(body)
                )
                await self._reject(scope, receive, send, 413, "payload_too_large")
                return
            if not message.get("more_body", False):
                break
        replay: list[Message] = [disconnected] if disconnected else []
        if first is not None:
            replay.insert(0, {**first, "body": bytes(body), "more_body": False})
        replay_iter = iter(replay)

        async def replayed_receive() -> Message:
            return next(replay_iter, None) or await receive()

        await self.app(scope, replayed_receive, send)

    @staticmethod
    async def _reject(
        scope: Scope, receive: Receive, send: Send, status_code: int, detail: str
    ) -> None:
        await JSONResponse(status_code=status_code, content={"detail": detail})(
            scope, receive, send
        )


app.add_middleware(_RequestBodyLimitMiddleware)


class _RateLimitMiddleware:
    """Per-IP request limits for unauthenticated mode; with JWT auth the limits are per user."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and settings.rate_limit_enabled
            and settings.auth_mode == "none"
            and _route_path(scope).startswith(_RATE_LIMITED_PREFIXES)
        ):
            request = Request(scope)
            key = settings.identity_hash_key
            ip_key = ip_rate_key(_client_ip(request), key.get_secret_value() if key else None)
            response: Response | None = None
            try:
                decision = await _request_security().check_ip(ip_key)
            except PersistenceError as exc:
                failure = persistence_unavailable(exc)
                response = JSONResponse(
                    status_code=failure.status_code, content={"detail": failure.detail}
                )
            else:
                if not decision.allowed:
                    response = _rate_limited_response(decision.retry_after_seconds, ip_key)
            if response is not None:
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


app.add_middleware(_RateLimitMiddleware)


class _CorrelationMiddleware:
    """Bind the request's correlation id (a valid `X-Correlation-ID` or a new one) to the logs,
    echo it on the response, and answer an unhandled error with a plain 500."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        correlation_id = Headers(scope=scope).get("X-Correlation-ID")
        if (
            not correlation_id
            or len(correlation_id) > 128
            or any(
                char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
                for char in correlation_id
            )
        ):
            correlation_id = str(uuid.uuid4())
        scope.setdefault("state", {})["correlation_id"] = correlation_id
        record_correlation_id(correlation_id)
        structlog.contextvars.clear_contextvars()
        bind_correlation_context(request_id=correlation_id, thread_id=None)
        started = False

        async def send_with_id(message: Message) -> None:
            nonlocal started
            if not started:  # the first message of a response carries the status and headers
                started = True
                MutableHeaders(scope=message)["X-Correlation-ID"] = correlation_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception as exc:  # noqa: BLE001
            logger.exception("request_unhandled_error", error_type=type(exc).__name__)
            if started:
                raise
            # Answer here rather than in Starlette's outermost error handler, so the 500 still
            # passes through the CORS and security-header middleware.
            await JSONResponse(status_code=500, content={"detail": "internal_server_error"})(
                scope, receive, send_with_id
            )


app.add_middleware(_CorrelationMiddleware)


class _HostAndCorsMiddleware:
    """Apply `APP_ALLOWED_HOSTS` and `APP_CORS_ALLOWED_ORIGINS` from the current `settings`.

    Starlette's middlewares fix their configuration when built, so the stack is rebuilt
    whenever `settings` is replaced (tests swap it per case).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._built_for: Settings | None = None
        self._stack: ASGIApp = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self._built_for is not settings:
            self._stack = _host_and_cors_stack(self.app, settings)
            self._built_for = settings
        await self._stack(scope, receive, send)


def _host_and_cors_stack(app: ASGIApp, config: Settings) -> ASGIApp:
    stack = app
    if config.cors_allowed_origins:
        # Bearer tokens, not cookies: credentialed CORS stays off.
        stack = CORSMiddleware(
            stack,
            allow_origins=config.cors_allowed_origins,
            allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "Idempotency-Key",
                "X-Correlation-ID",
                WORKSPACE_HEADER,
            ],
            expose_headers=["Retry-After", "X-Correlation-ID"],
            max_age=600,
        )
    if not config.allowed_hosts:
        return stack
    checked = TrustedHostMiddleware(stack, allowed_hosts=config.allowed_hosts, www_redirect=False)
    unchecked = stack

    async def check_host(scope: Scope, receive: Receive, send: Send) -> None:
        # Platform probes address the instance by IP, so health checks skip the Host check.
        if scope["type"] == "http" and _route_path(scope).startswith("/health/"):
            await unchecked(scope, receive, send)
        else:
            await checked(scope, receive, send)

    return check_host


def _route_path(scope: Scope) -> str:
    """The path routing matches, without any `root_path` prefix a proxy setup adds."""
    path: str = scope["path"]
    root_path: str = scope.get("root_path", "")
    return path.removeprefix(root_path) if root_path else path


app.add_middleware(_HostAndCorsMiddleware)


class _SecurityHeadersMiddleware:
    """Add the security headers to every response and hide the docs pages unless exposed."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = _route_path(scope)
        serving_docs = path in _DOCS_PATHS and bool(settings.expose_api_docs)

        started = False

        async def send_hardened(message: Message) -> None:
            nonlocal started
            if not started:  # the first message of a response carries the status and headers
                started = True
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                if not serving_docs:
                    # The docs pages load Swagger UI and ReDoc assets, so they keep the browser
                    # default.
                    headers["Content-Security-Policy"] = _CONTENT_SECURITY_POLICY
                if path.startswith("/v1/"):
                    headers["Cache-Control"] = "no-store"
                if settings.hsts_max_age_seconds:
                    headers["Strict-Transport-Security"] = (
                        f"max-age={settings.hsts_max_age_seconds}"
                    )
            await send(message)

        if path in _DOCS_PATHS and not serving_docs:
            await JSONResponse(status_code=404, content={"detail": "Not Found"})(
                scope, receive, send_hardened
            )
        else:
            await self.app(scope, receive, send_hardened)


app.add_middleware(_SecurityHeadersMiddleware)


def _openapi() -> dict[str, Any]:
    """Generate the OpenAPI schema, declaring the bearer scheme every `/v1` route requires."""
    if app.openapi_schema is None:
        schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
        schema.setdefault("components", {})["securitySchemes"] = {
            "bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}
        }
        for path, operations in schema["paths"].items():
            if path.startswith("/v1/"):
                for operation in operations.values():
                    operation["security"] = [{"bearerAuth": []}]
        app.openapi_schema = schema
    return app.openapi_schema


app.openapi = _openapi  # type: ignore[method-assign]


def _client_ip(request: Request) -> str:
    """Rate-limit key for the client: X-Forwarded-For counts only behind a trusted proxy, and
    CF-Connecting-IP only from a peer in `APP_CLOUDFLARE_PROXIES`.

    IPv4-mapped IPv6 is unmapped and IPv6 is aggregated by /64, so one subscriber cannot
    mint a fresh bucket per address. Walking the header from the right stops at the first
    unparseable entry, because nothing to its left can be trusted.
    """
    peer = request.client.host if request.client else "unknown"
    try:
        address = _unmapped(ipaddress.ip_address(peer))
    except ValueError:
        return peer
    cf_connecting_ip = request.headers.get("CF-Connecting-IP")
    if cf_connecting_ip and _in_networks(address, settings.cloudflare_proxies):
        # Only Cloudflare overwrites this header; a malformed value keys on the peer.
        with suppress(ValueError):
            address = _unmapped(ipaddress.ip_address(cf_connecting_ip.strip()))
    elif _trusted_proxy(address):
        entries = ",".join(request.headers.getlist("X-Forwarded-For")).split(",")
        while entries and _trusted_proxy(address):
            try:
                address = _unmapped(_forwarded_address(entries.pop()))
            except ValueError:
                break
    if isinstance(address, ipaddress.IPv6Address):
        return str(ipaddress.IPv6Network((int(address), 64), strict=False))
    return str(address)


def _forwarded_address(entry: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Parse one X-Forwarded-For entry: a bare IP, `v4:port`, `[v6]` or `[v6]:port`.

    Anything else raises ValueError, so the caller stops trusting the header there.
    """
    entry = entry.strip()
    if entry.startswith("["):
        host, bracket, rest = entry[1:].partition("]")
        address = ipaddress.ip_address(host)
        if not bracket or address.version != 6 or (rest and not _is_port(rest.removeprefix(":"))):
            raise ValueError(entry)
        if rest and not rest.startswith(":"):
            raise ValueError(entry)
        return address
    if entry.count(":") == 1:
        entry, _, port = entry.partition(":")
        if not _is_port(port):
            raise ValueError(entry)
    return ipaddress.ip_address(entry)


def _is_port(text: str) -> bool:
    return text.isascii() and text.isdigit() and int(text) <= 65535


def _unmapped(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _trusted_proxy(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return _in_networks(address, settings.trusted_proxies)


def _in_networks(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address, networks: list[str]
) -> bool:
    for network in networks:
        try:
            if address in ipaddress.ip_network(network, strict=False):
                return True
        except ValueError:
            continue
    return False


def _rate_limited_response(retry_after_seconds: float, key: str) -> JSONResponse:
    retry_after = max(1, math.ceil(retry_after_seconds))
    metrics.record_policy_block("request_rate")
    logger.warning(
        "user_limit_exceeded",
        limit_type="request_rate",
        owner_key_prefix=_opaque_identity_prefix(key),
        retry_after=retry_after,
    )
    audit(
        "limit_exceeded",
        outcome="denied",
        issuer_id=settings.auth_issuer_id,
        action="request",
        resource_type="api",
        reason="request_rate",
    )
    return JSONResponse(
        status_code=429,
        content={"detail": "rate_limited"},
        headers={"Retry-After": str(retry_after)},
    )


def _opaque_identity_prefix(key: str) -> str:
    return hmac.new(_LOG_IDENTITY_KEY, key.encode(), hashlib.sha256).hexdigest()[:12]


def _request_security() -> RequestSecurity:
    """The request dependencies' view of this module, read at call time (tests swap them)."""
    return RequestSecurity(
        settings=settings,
        verifier=auth_verifier,
        ip_limiter=ip_rate_limiter,
        principal_limiter=principal_rate_limiter,
        ip_pre_limiter=ip_pre_limiter,
        principal_pre_limiter=principal_pre_limiter,
        is_rate_limited=lambda request: (
            settings.rate_limit_enabled
            and _route_path(request.scope).startswith(_RATE_LIMITED_PREFIXES)
        ),
        client_ip=_client_ip,
        log_prefix=_opaque_identity_prefix,
        workspaces=workspaces if settings.workspaces_enabled else None,
    )


app.state.request_security = _request_security


@app.exception_handler(RequestValidationError)
async def handle_request_validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    # Only each error's type and location: pydantic's `input` would log the request text.
    errors = [{"type": e["type"], "loc": e["loc"]} for e in exc.errors()]
    if _route_path(request.scope).startswith("/v1/workspace/data-sources"):
        # A location inside a customer's tables holds their names, and a stray key anything typed.
        errors = [{"type": e["type"]} for e in exc.errors()]
    logger.warning("agent_request_validation_failed", errors=errors)
    return JSONResponse(status_code=422, content={"detail": "validation_error"})


@app.get("/.well-known/jwks.json")
async def identity_assertion_jwks(response: Response) -> dict[str, Any]:
    """Public keys of the Data Gateway identity assertion (ADR 0016; DG-01.04). Anonymous."""
    if settings.identity_assertion_key is None:
        raise HTTPException(status_code=404)
    response.headers["Cache-Control"] = "public, max-age=300"
    return identity_assertion.jwks(
        settings.identity_assertion_key.get_secret_value(),
        tuple(settings.identity_assertion_previous_public_keys),
    )


@app.get("/health/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


_READY_TTL_SECONDS = 2.0


class _ReadinessCache:
    """`/health/ready` is anonymous and each evaluation borrows a pool connection, so the
    database sees at most one evaluation per TTL however many probes arrive. Draining is
    checked on every probe, so shutdown still turns the probe to `503` at once."""

    def __init__(self) -> None:
        self._value = False
        self._at: float | None = None
        self._lock = asyncio.Lock()
        self._clock = time.monotonic

    async def get(self) -> bool:
        if service.draining:
            return False
        async with self._lock:  # concurrent probes share one evaluation
            if self._at is None or self._clock() - self._at >= _READY_TTL_SECONDS:
                self._value = await service.is_ready() and await auth_verifier.ready()
                self._at = self._clock()
            return self._value


_readiness = _ReadinessCache()


@app.get("/health/ready")
async def ready() -> JSONResponse:
    if not await _readiness.get():
        return JSONResponse(status_code=503, content={"status": "not_ready"})
    return JSONResponse(content={"status": "ready"})


@app.post(
    "/v1/agent/invoke",
    response_model=AgentResponse | ApprovalRequiredResponse,
)
async def invoke_agent(
    request: AgentRequest,
    principal: Annotated[Principal | None, Depends(require_permission("agent:invoke"))] = None,
) -> AgentResponse | ApprovalRequiredResponse:
    request_id = None
    thread_id = request.thread_id
    bind_correlation_context(request_id=request_id, thread_id=thread_id)
    started = time.monotonic()
    try:
        # Preserve the pre-auth service call shape for local mode and direct
        # callers; authenticated requests always carry the verified principal.
        response = (
            await service.invoke(request)
            if principal is None
            else await service.invoke(request, principal=principal)
        )
        request_id = response.request_id
        thread_id = response.thread_id
        bind_correlation_context(request_id=request_id, thread_id=thread_id)
        logger.info(
            "agent_request_completed"
            if isinstance(response, AgentResponse)
            else "agent_request_paused",
            request_id=request_id,
            thread_id=thread_id,
            confidence=response.confidence if isinstance(response, AgentResponse) else None,
            duration_ms=round((time.monotonic() - started) * 1000, 2),
        )
        return response
    except AppError as exc:
        metrics.record_error(exc.context.code)
        logger.warning(
            "agent_request_failed",
            request_id=request_id,
            thread_id=thread_id,
            error_code=exc.context.code,
            error_type=type(exc).__name__,
            retryable=exc.context.retryable,
            duration_ms=round((time.monotonic() - started) * 1000, 2),
        )
        detail = exc.context.code if exc.context.user_visible else "internal_server_error"
        raise HTTPException(
            status_code=exc.context.http_status, detail=detail, headers=_retry_headers(exc)
        ) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception(
            "agent_request_unexpected_error",
            request_id=request_id,
            thread_id=thread_id,
            error_type=type(exc).__name__,
            retryable=False,
            duration_ms=round((time.monotonic() - started) * 1000, 2),
        )
        raise HTTPException(status_code=500, detail="internal_server_error") from exc


@app.post("/v1/agent/stream")
async def stream_agent(
    request: AgentRequest,
    principal: Annotated[Principal | None, Depends(require_permission("agent:invoke"))] = None,
) -> EventSourceResponse:
    """Stream a run as server-sent events (ADR 0005, decision 4).

    Validation, rate limiting and thread resolution happen before the first byte, so those
    failures use normal HTTP status codes. Failures after the stream starts become a single
    `error` event followed by `done`. A run that stops for an approval ends with an
    `approval_required` event instead of `final`.
    """
    prepare = (
        service.prepare(request, streaming=True)
        if principal is None
        else service.prepare(request, streaming=True, principal=principal)
    )
    return await _stream_prepared(prepare, thread_id=request.thread_id)


async def _stream_prepared(
    prepare: Awaitable[PreparedRun], *, thread_id: str | None
) -> EventSourceResponse:
    """Stream a run once it is claimed; claim failures are plain HTTP errors."""
    bind_correlation_context(request_id=None, thread_id=thread_id)
    try:
        run = await prepare
    except AppError as exc:
        metrics.record_error(exc.context.code)
        logger.warning(
            "stream_rejected",
            termination=exc.context.code,
            thread_id=thread_id,
            error_code=exc.context.code,
            error_type=type(exc).__name__,
        )
        detail = exc.context.code if exc.context.user_visible else "internal_server_error"
        raise HTTPException(
            status_code=exc.context.http_status, detail=detail, headers=_retry_headers(exc)
        ) from exc

    shutdown = anyio.Event()
    stream = service.stream(run, stop=shutdown)

    async def events() -> AsyncIterator[dict[str, str]]:
        async for event in stream:
            yield {"event": event.event, "data": json.dumps(event.data)}

    async def close() -> None:
        # Closing the generator cancels its run if still active; the lease is released even
        # if the generator never started.
        with anyio.CancelScope(shield=True):
            try:
                await stream.aclose()
            finally:
                await run.lease.release()

    return _CleanupEventSourceResponse(
        events(),
        ping=settings.stream_heartbeat_seconds,
        shutdown_event=shutdown,
        shutdown_grace_period=_STREAM_SHUTDOWN_GRACE_SECONDS,
        send_timeout=_STREAM_SEND_TIMEOUT_SECONDS,
        on_close=close,
    )


# Pre-auth caller identity for body-less thread endpoints; replaced by authentication in
# v0.4.0. A header rather than a query parameter keeps it out of URLs and access logs.
_UserIdHeader = Header(default=None, alias="X-User-Id", max_length=128)


@app.get(
    "/v1/threads/{thread_id}/messages",
    response_model=ThreadHistoryResponse,
)
async def get_thread_messages(
    thread_id: uuid.UUID,
    principal: Annotated[Principal | None, Depends(require_permission("threads:read"))] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    user_id: str | None = _UserIdHeader,
) -> ThreadHistoryResponse:
    """Return a page of a thread's user/assistant turns (ADR 0005, decision 7)."""
    try:
        if principal is None:
            return await service.get_history(str(thread_id), user_id, limit=limit, offset=offset)
        return await service.get_history(
            str(thread_id), user_id, limit=limit, offset=offset, principal=principal
        )
    except AppError as exc:
        raise _http_error("thread_history_failed", exc) from exc


@app.patch("/v1/threads/{thread_id}", response_model=ThreadTitleResponse)
async def rename_thread(
    thread_id: uuid.UUID,
    body: RenameThreadRequest,
    principal: Annotated[Principal | None, Depends(require_permission("threads:write"))] = None,
    user_id: str | None = _UserIdHeader,
) -> ThreadTitleResponse:
    """Rename a thread (ADR 0010, decision 6). Another user's thread is the same `404`."""
    try:
        if principal is None:
            return await service.rename_thread(str(thread_id), body.title, user_id)
        return await service.rename_thread(str(thread_id), body.title, user_id, principal=principal)
    except AppError as exc:
        raise _http_error("thread_rename_failed", exc) from exc


@app.post("/v1/threads/{thread_id}/runs/{run_id}/feedback", response_model=FeedbackResponse)
async def rate_answer(
    thread_id: uuid.UUID,
    run_id: uuid.UUID,
    body: FeedbackRequest,
    principal: Annotated[Principal | None, Depends(require_permission("feedback:write"))] = None,
    user_id: str | None = _UserIdHeader,
) -> FeedbackResponse:
    """Rate one answer (ADR 0010, decision 6): a score and a fixed reason, once per run.

    A repeat returns the rating that stands. Another user's or a missing thread is the same
    `404`.
    """
    try:
        return await service.submit_feedback(
            str(thread_id),
            str(run_id),
            body.score,
            body.reason,
            user_id,
            **({} if principal is None else {"principal": principal}),
        )
    except AppError as exc:
        raise _http_error("feedback_failed", exc) from exc


@app.delete("/v1/threads/{thread_id}", status_code=204)
async def delete_thread(
    thread_id: uuid.UUID,
    principal: Annotated[Principal | None, Depends(require_permission("threads:delete"))] = None,
    user_id: str | None = _UserIdHeader,
) -> Response:
    """Delete all stored state for a thread (ADR 0005, decision 7)."""
    try:
        if principal is None:
            await service.delete_thread(str(thread_id), user_id)
        else:
            await service.delete_thread(str(thread_id), user_id, principal=principal)
    except AppError as exc:
        raise _http_error("thread_delete_failed", exc) from exc
    return Response(status_code=204)


@app.get("/v1/threads/{thread_id}/approval", response_model=ApprovalRequiredResponse)
async def get_pending_approval(
    thread_id: uuid.UUID,
    principal: Annotated[Principal | None, Depends(require_permission("agent:approve"))] = None,
    user_id: str | None = _UserIdHeader,
) -> ApprovalRequiredResponse:
    """The approval a thread is paused on, for a client that reloaded (ADR 0010).

    Needs `agent:approve`: only someone who can decide it may read the arguments. A missing,
    foreign or absent approval is the same `404` as for a decision.
    """
    try:
        if principal is None:
            return await service.get_pending_approval(str(thread_id), user_id=user_id)
        return await service.get_pending_approval(str(thread_id), principal=principal)
    except AppError as exc:
        raise _http_error("approval_read_failed", exc) from exc


@app.post(
    "/v1/threads/{thread_id}/approvals/{approval_id}",
    response_model=AgentResponse | ApprovalRequiredResponse,
)
async def decide_approval(
    thread_id: uuid.UUID,
    approval_id: Annotated[str, Path(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")],
    body: ApprovalDecisionRequest,
    principal: Annotated[Principal | None, Depends(require_permission("agent:approve"))] = None,
    user_id: str | None = _UserIdHeader,
) -> AgentResponse | ApprovalRequiredResponse:
    """Approve or reject the tool call a run paused on, and continue it (ADR 0009, decision 6).

    A new run: it has its own lease, rate limit, token budget and timeout. A missing, foreign
    or already-decided approval is the same `404`.
    """
    bind_correlation_context(request_id=None, thread_id=str(thread_id))
    try:
        if principal is None:
            return await service.decide_approval(
                str(thread_id),
                approval_id,
                body.decision,
                user_id=user_id,
                knowledge_base_ids=body.knowledge_base_ids,
            )
        return await service.decide_approval(
            str(thread_id),
            approval_id,
            body.decision,
            principal=principal,
            knowledge_base_ids=body.knowledge_base_ids,
        )
    except AppError as exc:
        raise _http_error("approval_decision_failed", exc) from exc


@app.post("/v1/threads/{thread_id}/approvals/{approval_id}/stream")
async def stream_approval_decision(
    thread_id: uuid.UUID,
    approval_id: Annotated[str, Path(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")],
    body: ApprovalDecisionRequest,
    principal: Annotated[Principal | None, Depends(require_permission("agent:approve"))] = None,
    user_id: str | None = _UserIdHeader,
) -> EventSourceResponse:
    """`decide_approval`, with the continuation streamed like `/v1/agent/stream`."""
    scope = body.knowledge_base_ids
    prepare = (
        service.prepare_decision(
            str(thread_id),
            approval_id,
            body.decision,
            streaming=True,
            user_id=user_id,
            knowledge_base_ids=scope,
        )
        if principal is None
        else service.prepare_decision(
            str(thread_id),
            approval_id,
            body.decision,
            streaming=True,
            principal=principal,
            knowledge_base_ids=scope,
        )
    )
    return await _stream_prepared(prepare, thread_id=str(thread_id))


@app.get("/v1/me/threads", response_model=UserThreadsResponse)
async def list_my_threads(
    principal: Annotated[Principal | None, Depends(require_permission("threads:read"))] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    user_id: str | None = _UserIdHeader,
) -> UserThreadsResponse:
    """List this caller's threads without exposing conversation contents."""
    try:
        return await service.list_user_threads(
            user_id, limit=limit, offset=offset, principal=principal
        )
    except AppError as exc:
        raise _http_error("user_threads_list_failed", exc) from exc


@app.get("/v1/me/export", response_model=UserDataExportResponse)
async def export_my_data(
    principal: Annotated[Principal | None, Depends(require_permission("threads:read"))] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 5,
    offset: Annotated[int, Query(ge=0)] = 0,
    message_limit: Annotated[int, Query(ge=1, le=100)] = 20,
    message_offset: Annotated[int, Query(ge=0)] = 0,
    user_id: str | None = _UserIdHeader,
) -> UserDataExportResponse:
    """Export paginated user/assistant turns, capped by APP_USER_DATA_EXPORT_MAX_BYTES."""
    try:
        own, missing = None, False
        if not offset and not message_offset:
            own, missing = await data_sources.personal_export(principal)
        return await service.export_user_data(
            user_id,
            limit=limit,
            offset=offset,
            message_limit=message_limit,
            message_offset=message_offset,
            principal=principal,
            data_sources=own,
            data_sources_missing=missing,
        )
    except AppError as exc:
        raise _http_error("user_data_export_failed", exc) from exc


@app.get("/v1/me/memories", response_model=MemoriesResponse)
async def list_my_memories(
    principal: Annotated[Principal | None, Depends(require_permission("memories:read"))] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    user_id: str | None = _UserIdHeader,
) -> MemoriesResponse:
    """The caller's memories, oldest first (ADR 0009, decision 7)."""
    try:
        return await service.list_memories(user_id, limit=limit, offset=offset, principal=principal)
    except AppError as exc:
        raise _http_error("memory_list_failed", exc) from exc


@app.delete("/v1/me/memories/{memory_id}", status_code=204)
async def delete_my_memory(
    memory_id: Annotated[str, Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")],
    principal: Annotated[Principal | None, Depends(require_permission("memories:write"))] = None,
    user_id: str | None = _UserIdHeader,
) -> Response:
    """Delete one of the caller's memories; an unknown or foreign ID is the same `404`."""
    try:
        await service.forget_memory(memory_id, user_id, principal=principal)
    except AppError as exc:
        raise _http_error("memory_delete_failed", exc) from exc
    return Response(status_code=204)


@app.delete("/v1/me/memories", response_model=MemoryErasureResponse)
async def erase_my_memories(
    principal: Annotated[Principal | None, Depends(require_permission("memories:write"))] = None,
    user_id: str | None = _UserIdHeader,
) -> MemoryErasureResponse:
    """Delete all of the caller's memories."""
    try:
        return await service.erase_memories(user_id, principal=principal)
    except AppError as exc:
        raise _http_error("memory_erase_failed", exc) from exc


def _knowledge_owner(principal: Principal | None, user_id: str | None) -> str:
    """The caller's owner key; knowledge bases always have an owner."""
    owner_key = service.owner_key_for(principal, user_id)
    if owner_key is None:
        raise AuthenticationError("an identified caller is required")
    return owner_key


def _slot_key(principal: Principal | None, user_id: str | None) -> str:
    """Transfer slots count per person: joining companies must not give anyone more of them."""
    return _knowledge_owner(principal and replace(principal, workspace=None), user_id)


def _roles(principal: Principal | None) -> frozenset[str]:
    """The verified token's roles, for bases shared by role (RAG-09.03); none without a token."""
    return principal.roles if principal is not None else frozenset()


@app.get("/v1/knowledge/bases", response_model=KnowledgeBasesResponse)
async def list_knowledge_bases(
    principal: Annotated[Principal | None, Depends(require_permission("knowledge:read"))] = None,
    user_id: str | None = _UserIdHeader,
) -> KnowledgeBasesResponse:
    """The caller's knowledge bases, oldest first (ADR 0014; RAG-03.01)."""
    try:
        return KnowledgeBasesResponse(
            bases=await knowledge.list(_knowledge_owner(principal, user_id), _roles(principal))
        )
    except AppError as exc:
        raise _http_error("knowledge_bases_list_failed", exc) from exc


@app.post("/v1/knowledge/bases", response_model=KnowledgeBase, status_code=201)
async def create_knowledge_base(
    body: KnowledgeBaseCreate,
    principal: Annotated[Principal | None, Depends(require_permission("knowledge:write"))] = None,
    user_id: str | None = _UserIdHeader,
) -> KnowledgeBase:
    """Create a knowledge base owned by the caller, up to the per-user limit."""
    try:
        owner_key = _knowledge_owner(principal, user_id)
        return await knowledge.create(owner_key, body.name, body.processing, body.language)
    except AppError as exc:
        raise _http_error("knowledge_base_create_failed", exc) from exc


@app.patch("/v1/knowledge/bases/{kb_id}", response_model=KnowledgeBase)
async def rename_knowledge_base(
    kb_id: uuid.UUID,
    body: KnowledgeBaseUpdate,
    principal: Annotated[Principal | None, Depends(require_permission("knowledge:write"))] = None,
    user_id: str | None = _UserIdHeader,
) -> KnowledgeBase:
    """Rename one of the caller's knowledge bases; any other id is the same `404`."""
    try:
        return await knowledge.rename(
            _knowledge_owner(principal, user_id), kb_id, body.name, _roles(principal)
        )
    except AppError as exc:
        raise _http_error("knowledge_base_rename_failed", exc) from exc


@app.delete("/v1/knowledge/bases/{kb_id}", status_code=202)
async def delete_knowledge_base(
    kb_id: uuid.UUID,
    principal: Annotated[Principal | None, Depends(require_permission("knowledge:write"))] = None,
    user_id: str | None = _UserIdHeader,
) -> Response:
    """Tombstone one of the caller's knowledge bases and queue its purge; `202`."""
    try:
        await knowledge.delete(_knowledge_owner(principal, user_id), kb_id, _roles(principal))
    except AppError as exc:
        raise _http_error("knowledge_base_delete_failed", exc) from exc
    return Response(status_code=202)


@app.get("/v1/knowledge/bases/{kb_id}/grants", response_model=KnowledgeSharing)
async def get_knowledge_grants(
    kb_id: uuid.UUID,
    principal: Annotated[Principal | None, Depends(require_permission("knowledge:admin"))] = None,
    user_id: str | None = _UserIdHeader,
) -> KnowledgeSharing:
    """The base's role grants (RAG-09.03), for its owner or an `admin` role; else `403`, or
    `404` for a base the caller cannot see."""
    try:
        return await knowledge.grants(
            _knowledge_owner(principal, user_id), kb_id, _roles(principal)
        )
    except AppError as exc:
        raise _http_error("knowledge_grants_get_failed", exc) from exc


@app.put("/v1/knowledge/bases/{kb_id}/grants", response_model=KnowledgeSharing)
async def put_knowledge_grants(
    kb_id: uuid.UUID,
    body: KnowledgeGrants,
    principal: Annotated[Principal | None, Depends(require_permission("knowledge:admin"))] = None,
    user_id: str | None = _UserIdHeader,
) -> KnowledgeSharing:
    """Replace the base's role grants; a role left out loses its access from the next request.
    Each change is audited (`knowledge_grant_changed`) with the role and access level."""
    try:
        return await knowledge.set_grants(
            _knowledge_owner(principal, user_id),
            kb_id,
            body.grants,
            _roles(principal),
            workspace=(body.workspace or "none") if "workspace" in body.model_fields_set else None,
        )
    except AppError as exc:
        raise _http_error("knowledge_grants_put_failed", exc) from exc


@app.get("/v1/me/workspaces", response_model=WorkspacesResponse)
async def list_my_workspaces(
    principal: Annotated[Principal | None, Depends(require_permission("workspaces:read"))] = None,
) -> WorkspacesResponse:
    """The companies the caller is in, whichever one the request names: what a client offers to
    switch between. None while workspaces are off."""
    if principal is None or settings.identity_hash_key is None or not settings.workspaces_enabled:
        return WorkspacesResponse(workspaces=[])
    try:
        key = principal_owner_key(principal, settings.identity_hash_key.get_secret_value())
        return WorkspacesResponse(workspaces=await workspaces.mine(key))
    except AppError as exc:
        raise _http_error("workspaces_list_failed", exc) from exc


def _workspace(principal: Principal | None) -> WorkspaceMembership:
    """The company this request works in; a personal workspace has no members to manage."""
    if principal is None or principal.workspace is None:
        raise WorkspaceRequiredError("X-Workspace-Id is required")
    return principal.workspace


@app.get("/v1/workspace/members", response_model=WorkspaceMembersResponse)
async def list_workspace_members(
    principal: Annotated[Principal | None, Depends(require_permission("workspaces:read"))] = None,
) -> WorkspaceMembersResponse:
    """The company's members, for its owners and admins (ADR 0023; WS-03.02)."""
    try:
        return WorkspaceMembersResponse(members=await workspaces.members(_workspace(principal)))
    except AppError as exc:
        raise _http_error("workspace_members_list_failed", exc) from exc


@app.patch("/v1/workspace/members/{member_id}", status_code=204)
async def change_workspace_member_role(
    member_id: uuid.UUID,
    body: WorkspaceMemberUpdate,
    principal: Annotated[Principal | None, Depends(require_permission("workspaces:manage"))] = None,
) -> Response:
    """Change a member's role; nobody grants a role above their own, and an owner always stays."""
    try:
        await workspaces.set_role(_workspace(principal), member_id, body.role)
    except AppError as exc:
        raise _http_error("workspace_member_role_failed", exc) from exc
    return Response(status_code=204)


@app.delete("/v1/workspace/members/me", status_code=204)
async def leave_workspace(
    principal: Annotated[Principal | None, Depends(require_permission("workspaces:manage"))] = None,
) -> Response:
    """Leave the company; its last owner cannot."""
    return await _remove_member(principal, None)


@app.delete("/v1/workspace/members/{member_id}", status_code=204)
async def remove_workspace_member(
    member_id: uuid.UUID,
    principal: Annotated[Principal | None, Depends(require_permission("workspaces:manage"))] = None,
) -> Response:
    """Remove someone whose role is not above the caller's, from their next request."""
    return await _remove_member(principal, member_id)


async def _remove_member(principal: Principal | None, member_id: uuid.UUID | None) -> Response:
    try:
        await workspaces.remove(_workspace(principal), member_id, knowledge.hand_over)
    except AppError as exc:
        raise _http_error("workspace_member_remove_failed", exc) from exc
    return Response(status_code=204)


@app.get("/v1/workspace/data-sources", response_model=WorkspaceDataSources)
async def list_data_sources(
    principal: Annotated[Principal | None, Depends(require_permission("threads:read"))] = None,
) -> WorkspaceDataSources:
    """The workspace's own databases (ADR 0024): settings for who manages them, never a password;
    title and state for a member."""
    try:
        return await data_sources.listed(principal)
    except AppError as exc:
        raise _http_error("data_sources_list_failed", exc) from exc


@app.post("/v1/workspace/data-sources", response_model=ManageReply, status_code=201)
async def connect_data_source(
    body: ConnectSourceRequest,
    principal: Annotated[Principal | None, Depends(require_permission("data:connect"))] = None,
) -> ManageReply:
    """Test the login and save the source as a draft; a failed test saves nothing."""
    try:
        return await data_sources.connect(principal, body)
    except AppError as exc:
        raise _http_error("data_source_connect_failed", exc) from exc


@app.patch("/v1/workspace/data-sources/{source_id}", response_model=ManageReply)
async def edit_data_source(
    source_id: str,
    body: DataSourceEdit,
    principal: Annotated[Principal | None, Depends(require_permission("data:connect"))] = None,
) -> ManageReply:
    """Change the title or the login; another place needs the password again."""
    try:
        return await data_sources.edit(principal, source_id, body)
    except AppError as exc:
        raise _http_error("data_source_edit_failed", exc) from exc


@app.get("/v1/workspace/data-sources/{source_id}/tables", response_model=SourceTables)
async def list_data_source_tables(
    source_id: str,
    principal: Annotated[Principal | None, Depends(require_permission("data:connect"))] = None,
) -> SourceTables:
    """The tables and columns the login may read, to choose from. No row is read."""
    try:
        return await data_sources.tables(principal, source_id)
    except AppError as exc:
        raise _http_error("data_source_tables_failed", exc) from exc


@app.put("/v1/workspace/data-sources/{source_id}/tables", response_model=ManageReply)
async def save_data_source_tables(
    source_id: str,
    body: DataSourceTables,
    principal: Annotated[Principal | None, Depends(require_permission("data:connect"))] = None,
) -> ManageReply:
    """Replace the tables and columns in use."""
    try:
        return await data_sources.save_tables(principal, source_id, body)
    except AppError as exc:
        raise _http_error("data_source_tables_save_failed", exc) from exc


@app.put("/v1/workspace/data-sources/{source_id}/definitions", response_model=ManageReply)
async def save_data_source_definitions(
    source_id: str,
    body: DataSourceDefinitions,
    principal: Annotated[Principal | None, Depends(require_permission("data:connect"))] = None,
) -> ManageReply:
    """Replace what the workspace's own words mean. They go to the AI provider."""
    try:
        return await data_sources.save_definitions(principal, source_id, body)
    except AppError as exc:
        raise _http_error("data_source_definitions_save_failed", exc) from exc


@app.put("/v1/workspace/data-sources/{source_id}/state", response_model=ManageReply)
async def switch_data_source(
    source_id: str,
    body: DataSourceState,
    principal: Annotated[Principal | None, Depends(require_permission("data:connect"))] = None,
) -> ManageReply:
    """Turn the source on or off, from the next statement."""
    try:
        return await data_sources.switch(principal, source_id, body)
    except AppError as exc:
        raise _http_error("data_source_switch_failed", exc) from exc


@app.delete("/v1/workspace/data-sources/{source_id}", status_code=204)
async def delete_data_source(
    source_id: str,
    principal: Annotated[Principal | None, Depends(require_permission("data:connect"))] = None,
) -> Response:
    """Delete the source with its password and settings at once."""
    try:
        await data_sources.delete(principal, source_id)
    except AppError as exc:
        raise _http_error("data_source_delete_failed", exc) from exc
    return Response(status_code=204)


@app.get("/v1/workspace/usage", response_model=WorkspaceUsage)
async def get_workspace_usage(
    principal: Annotated[Principal | None, Depends(require_permission("workspaces:read"))] = None,
) -> WorkspaceUsage:
    """The company's totals beside its limits, for its owners and admins (ADR 0023; WS-04.02)."""
    try:
        place = _workspace(principal)
        workspaces.require_admin(place, "workspaces:read_usage")
        tokens, runs = await service.workspace_usage(place.workspace_id)
        stored = None
        if settings.knowledge_enabled:
            stored = await knowledge.company_usage(place.member_key)
    except AppError as exc:
        raise _http_error("workspace_usage_failed", exc) from exc
    documents = size = None
    if stored is not None:
        documents = UsageOfLimit(used=stored[0], limit=settings.workspace_max_documents)
        size = UsageOfLimit(used=stored[1], limit=settings.workspace_max_bytes)
    return WorkspaceUsage(
        tokens=UsageOfLimit(used=tokens, limit=settings.workspace_token_budget),
        token_window_seconds=settings.user_token_budget_window_seconds,
        runs=UsageOfLimit(used=runs, limit=settings.workspace_max_concurrent_runs),
        documents=documents,
        bytes=size,
    )


@app.get("/v1/workspace/export", response_model=WorkspaceExport)
async def export_workspace(
    principal: Annotated[Principal | None, Depends(require_permission("workspaces:read"))] = None,
) -> WorkspaceExport:
    """The company's members and shared knowledge, for an owner (ADR 0023; WS-04.04)."""
    action = "workspaces:export"
    try:
        place = _workspace(principal)
        workspaces.require_owner(place, action)
        bases: list[ExportedKnowledgeBase] | None = None
        left_out = None
        if settings.knowledge_enabled:
            if principal is None or "knowledge:read" not in principal.scopes:
                audit(
                    "authorization_denied",
                    outcome="denied",
                    actor=place.member_key[:12],
                    issuer_id=settings.auth_issuer_id,
                    action="knowledge:read",
                    resource_type="workspace",
                    resource_id=str(place.workspace_id),
                    reason="insufficient_scope",
                )
                raise AuthorizationError("the token must allow reading knowledge too")
            bases, left_out = await knowledge.export_company(place.member_key, _roles(principal))
        databases = None
        if settings.workspace_data_sources_enabled:
            databases = await data_sources.export(principal)
        members = await workspaces.members(place)
    except AppError as exc:
        raise _http_error("workspace_export_failed", exc) from exc
    audit(
        "workspace_exported",
        outcome="allowed",
        actor=place.member_key[:12],
        issuer_id=settings.auth_issuer_id,
        action=action,
        resource_type="workspace",
        resource_id=str(place.workspace_id),
        count=len(bases or []),
    )
    return WorkspaceExport(
        workspace_id=place.workspace_id,
        exported_at=datetime.now(UTC),
        members=members,
        knowledge_bases=bases,
        knowledge_bases_not_included=left_out,
        data_sources=databases,
    )


@app.post("/v1/workspace/deletion", response_model=WorkspaceDeletion, status_code=202)
async def request_workspace_deletion(
    body: WorkspaceDeletionRequest,
    principal: Annotated[Principal | None, Depends(require_permission("workspaces:manage"))] = None,
) -> WorkspaceDeletion:
    """Close the company now and delete its data after 30 days (ADR 0023; WS-04.03)."""
    try:
        return WorkspaceDeletion(
            deletes_after=await workspaces.request_deletion(_workspace(principal), body.name)
        )
    except AppError as exc:
        raise _http_error("workspace_deletion_request_failed", exc) from exc


@app.post("/v1/workspace/invitations", response_model=WorkspaceInvitationCreated, status_code=201)
async def create_workspace_invitation(
    body: WorkspaceInvitationCreate,
    principal: Annotated[Principal | None, Depends(require_permission("workspaces:manage"))] = None,
) -> WorkspaceInvitationCreated:
    """Make a link that lets one person join as admin or member (ADR 0023; WS-03.03)."""
    try:
        return await workspaces.invite(_workspace(principal), body.role)
    except AppError as exc:
        raise _http_error("workspace_invitation_create_failed", exc) from exc


@app.post("/v1/workspace/invitations/accept", response_model=WorkspaceJoined)
async def accept_workspace_invitation(
    body: WorkspaceJoin,
    principal: Annotated[Principal | None, Depends(require_permission("workspaces:manage"))] = None,
) -> WorkspaceJoined:
    """Join the company a link names. It needs no `X-Workspace-Id`; the token is in the body, so
    that no access log or browser history holds it."""
    try:
        if principal is None or settings.identity_hash_key is None:
            raise AuthenticationError("an identified caller is required")
        if not settings.workspaces_enabled:
            raise WorkspaceInvitationNotFoundError("workspaces are off")
        key = settings.identity_hash_key.get_secret_value()
        return await workspaces.join(
            body.token,
            principal_owner_key(principal, key),
            lambda workspace_id: member_key(principal, workspace_id, key),
            body.display_name,
        )
    except AppError as exc:
        raise _http_error("workspace_join_failed", exc) from exc


@app.get("/v1/workspace/invitations", response_model=WorkspaceInvitationsResponse)
async def list_workspace_invitations(
    principal: Annotated[Principal | None, Depends(require_permission("workspaces:read"))] = None,
) -> WorkspaceInvitationsResponse:
    """The links that can still be used, without their tokens."""
    try:
        return WorkspaceInvitationsResponse(
            invitations=await workspaces.invitations(_workspace(principal))
        )
    except AppError as exc:
        raise _http_error("workspace_invitations_list_failed", exc) from exc


@app.delete("/v1/workspace/invitations/{invitation_id}", status_code=204)
async def revoke_workspace_invitation(
    invitation_id: uuid.UUID,
    principal: Annotated[Principal | None, Depends(require_permission("workspaces:manage"))] = None,
) -> Response:
    try:
        await workspaces.revoke_invitation(_workspace(principal), invitation_id)
    except AppError as exc:
        raise _http_error("workspace_invitation_revoke_failed", exc) from exc
    return Response(status_code=204)


_IdempotencyKey = Header(
    default=None, alias="Idempotency-Key", min_length=1, max_length=200, pattern=r"^[\x21-\x7e]+$"
)


@app.post(
    "/v1/knowledge/bases/{kb_id}/documents",
    response_model=DocumentAccepted,
    status_code=202,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file"],
                        "properties": {
                            "file": {"type": "string", "format": "binary"},
                            "title": {"type": "string", "maxLength": 300},
                        },
                    }
                }
            },
        }
    },
)
async def upload_knowledge_document(
    kb_id: uuid.UUID,
    request: Request,
    principal: Annotated[Principal | None, Depends(require_permission("knowledge:write"))] = None,
    idempotency_key: str | None = _IdempotencyKey,
    user_id: str | None = _UserIdHeader,
) -> DocumentAccepted:
    """Upload a file to one of the caller's knowledge bases and queue its ingestion; `202`.

    The content decides the type; a refused file stores nothing. A repeated `Idempotency-Key`
    returns the first document without reading the body; the base's copy of the same content
    is returned instead of a second one.
    """
    try:
        owner_key = _knowledge_owner(principal, user_id)
        roles = _roles(principal)
        replay = await knowledge.check_upload(owner_key, kb_id, idempotency_key, roles)
        if replay is not None:
            return replay
        with _upload_slots.take(_slot_key(principal, user_id)):
            # A slow body would hold the slot: the body must keep arriving, within the deadline.
            pace = _Pace(_UPLOAD_READ_SECONDS)
            with pace.scope:
                upload = await read_upload(
                    request,
                    moved=pace.moved,
                    max_file_bytes=settings.knowledge_parse_max_bytes,
                    max_body_bytes=upload_body_limit(),
                )
            if pace.scope.cancelled_caught:
                raise UploadRefusedError("upload_timeout", 408)
            try:
                title = document_title(upload.title, upload.filename)
            except ValueError:
                raise UploadRefusedError("upload_invalid", 422) from None
            return await knowledge.upload(
                owner_key,
                kb_id,
                data=upload.data,
                claimed_type=upload.content_type,
                title=title,
                idempotency_key=idempotency_key,
                roles=roles,
            )
    except AppError as exc:
        raise _http_error("knowledge_document_upload_failed", exc) from exc


@app.post("/v1/knowledge/bases/{kb_id}/web-pages", response_model=DocumentAccepted, status_code=202)
async def add_knowledge_web_page(
    kb_id: uuid.UUID,
    body: WebPageAdd,
    principal: Annotated[Principal | None, Depends(require_permission("knowledge:write"))] = None,
    idempotency_key: str | None = _IdempotencyKey,
    user_id: str | None = _UserIdHeader,
) -> DocumentAccepted:
    """Add a public `https` web page to one of the caller's knowledge bases; `202` (RAG-10.02).

    The URL's text is checked here; the worker fetches the page and checks every address it
    connects to. The same URL in the base returns its document.
    """
    try:
        try:
            url = urlsplit(validate_safe_url(body.url))._replace(fragment="").geturl()
            # Not the query, which may carry a token: readers of the base see the title.
            default = urlsplit(url)._replace(query="").geturl()[:TITLE_MAX]
            title = document_title(body.title or default, None)
        except (AppError, ValueError):
            raise UploadRefusedError("url_not_allowed", 422) from None
        return await knowledge.add_web_page(
            _knowledge_owner(principal, user_id),
            kb_id,
            url=url,
            title=title,
            idempotency_key=idempotency_key,
            roles=_roles(principal),
        )
    except AppError as exc:
        raise _http_error("knowledge_web_page_add_failed", exc) from exc


@app.get("/v1/knowledge/bases/{kb_id}/documents", response_model=KnowledgeDocumentsResponse)
async def list_knowledge_documents(
    kb_id: uuid.UUID,
    principal: Annotated[Principal | None, Depends(require_permission("knowledge:read"))] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    q: Annotated[str | None, Query(max_length=300)] = None,
    status: DocumentStatusGroup | None = None,
    sort: DocumentSort = "oldest",
    user_id: str | None = _UserIdHeader,
) -> KnowledgeDocumentsResponse:
    """A page of one of the caller's knowledge bases' documents, with their status: `q` matches
    titles, `status` is `processing`, `ready` or `failed`, and `sort` picks the order."""
    try:
        owner_key = _knowledge_owner(principal, user_id)
        documents, total = await knowledge.documents(
            owner_key,
            kb_id,
            limit=limit,
            offset=offset,
            roles=_roles(principal),
            query=q,
            status=status,
            sort=sort,
        )
    except AppError as exc:
        raise _http_error("knowledge_documents_list_failed", exc) from exc
    return KnowledgeDocumentsResponse(
        documents=list(documents), total=total, limit=limit, offset=offset
    )


@app.get("/v1/knowledge/documents/{doc_id}", response_model=KnowledgeDocument)
async def get_knowledge_document(
    doc_id: uuid.UUID,
    principal: Annotated[Principal | None, Depends(require_permission("knowledge:read"))] = None,
    user_id: str | None = _UserIdHeader,
) -> KnowledgeDocument:
    """One document's metadata and status; any id the caller cannot read is the same `404`."""
    try:
        return await knowledge.document(
            _knowledge_owner(principal, user_id), doc_id, _roles(principal)
        )
    except AppError as exc:
        raise _http_error("knowledge_document_get_failed", exc) from exc


@app.get("/v1/knowledge/documents/{doc_id}/chunks/{chunk_id}", response_model=KnowledgeChunk)
async def get_knowledge_chunk(
    doc_id: uuid.UUID,
    chunk_id: uuid.UUID,
    principal: Annotated[Principal | None, Depends(require_permission("knowledge:read"))] = None,
    neighbours: Annotated[int, Query(ge=0, le=3)] = 0,
    user_id: str | None = _UserIdHeader,
) -> KnowledgeChunk:
    """The passage behind a citation, as extracted text, with up to `neighbours` chunks on each
    side; access is re-checked on every call, and a chunk of another document is `404`."""
    try:
        owner_key = _knowledge_owner(principal, user_id)
        return await knowledge.chunk(
            owner_key, doc_id, chunk_id, neighbours=neighbours, roles=_roles(principal)
        )
    except AppError as exc:
        raise _http_error("knowledge_chunk_get_failed", exc) from exc


@app.post("/v1/knowledge/search", response_model=KnowledgeSearchResponse)
async def search_knowledge(
    body: KnowledgeSearchRequest,
    principal: Annotated[Principal | None, Depends(require_permission("knowledge:read"))] = None,
    user_id: str | None = _UserIdHeader,
) -> KnowledgeSearchResponse:
    """The caller's best-matching passages, through the retriever and authorisation the agent's
    `search_knowledge` tool uses (RAG-03.05). A `kb_ids` entry that is not one of the caller's
    bases is ignored, as an unknown id is; the query is never logged."""
    try:
        if not settings.knowledge_enabled:
            raise KnowledgeDisabledError("knowledge is not enabled")
        result = await retriever().search(
            _knowledge_owner(principal, user_id),
            body.query,
            k=body.limit,
            kb_ids=body.kb_ids,
            roles=_roles(principal),
            person=principal.person if principal is not None else None,
        )
    except AppError as exc:
        raise _http_error("knowledge_search_failed", exc) from exc
    return KnowledgeSearchResponse(
        status=result.status,
        reranked=result.reranked,
        results=[
            KnowledgeSearchHit.model_validate(passage, from_attributes=True)
            for passage in result.passages
        ],
    )


# Types a browser shows or runs never go out as themselves: text is plain text, the rest bytes.
_DOWNLOAD_TYPES = {
    **{kind: kind for kind in (PDF, DOCX, XLSX, PPTX)},
    **dict.fromkeys((TEXT, MARKDOWN), "text/plain; charset=utf-8"),
}


def _attachment(title: str) -> str:
    """A `Content-Disposition` that always downloads: an ASCII fallback name and the title
    percent-encoded (RFC 6266), so no title can add a header or a parameter."""
    fallback = re.sub(r"[^A-Za-z0-9._ -]", "_", title)[:100].strip(" .") or "download"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(title, safe='')}"


@app.get("/v1/knowledge/documents/{doc_id}/file")
async def download_knowledge_document(
    doc_id: uuid.UUID,
    principal: Annotated[Principal | None, Depends(require_permission("knowledge:read"))] = None,
    user_id: str | None = _UserIdHeader,
) -> Response:
    """The original file, always as an attachment with `nosniff` and a type no browser renders
    as a page (RAG-03.04)."""
    try:
        owner_key = _knowledge_owner(principal, user_id)
        slot = _slot_key(principal, user_id)
        # Held until the body is sent: the whole file is in memory until then.
        _download_slots.acquire(slot)
        try:
            title, mime_type, data = await knowledge.file(owner_key, doc_id, _roles(principal))
            disposition = _attachment(title)
            headers = {"Content-Disposition": disposition, "X-Content-Type-Options": "nosniff"}
            return _ReleasingResponse(
                content=data,
                media_type=_DOWNLOAD_TYPES.get(mime_type, "application/octet-stream"),
                headers=headers,
                on_close=functools.partial(_download_slots.release, slot),
            )
        except BaseException:
            _download_slots.release(slot)
            raise
    except AppError as exc:
        raise _http_error("knowledge_document_download_failed", exc) from exc


@app.delete("/v1/knowledge/documents/{doc_id}", status_code=202)
async def delete_knowledge_document(
    doc_id: uuid.UUID,
    principal: Annotated[Principal | None, Depends(require_permission("knowledge:write"))] = None,
    user_id: str | None = _UserIdHeader,
) -> Response:
    """Tombstone one of the caller's documents and queue its purge; `202`."""
    try:
        await knowledge.delete_document(
            _knowledge_owner(principal, user_id), doc_id, _roles(principal)
        )
    except AppError as exc:
        raise _http_error("knowledge_document_delete_failed", exc) from exc
    return Response(status_code=202)


@app.delete("/v1/me/threads", response_model=UserDataErasureResponse)
async def erase_my_threads(
    principal: Annotated[Principal | None, Depends(require_permission("data:erase"))] = None,
    user_id: str | None = _UserIdHeader,
) -> UserDataErasureResponse:
    """Delete all discoverable caller-owned threads; active threads are skipped."""
    try:
        erased = await service.erase_user_data(user_id, principal=principal)
        gone = await data_sources.erase(principal)
        return erased.model_copy(update={"data_sources_erased": gone})
    except AppError as exc:
        raise _http_error("user_data_erasure_failed", exc) from exc


@app.delete("/v1/me/knowledge", response_model=KnowledgeErasureResponse)
async def erase_my_knowledge(
    principal: Annotated[Principal | None, Depends(require_permission("data:erase"))] = None,
    user_id: str | None = _UserIdHeader,
) -> KnowledgeErasureResponse:
    """Tombstone all of the caller's knowledge and queue its purge; repeat until `complete`."""
    try:
        return await knowledge.erase(_knowledge_owner(principal, user_id))
    except AppError as exc:
        raise _http_error("knowledge_erasure_failed", exc) from exc


def _http_error(event: str, exc: AppError) -> HTTPException:
    """Log and count an `AppError`, and map it to an HTTP error, hiding non-user-visible detail."""
    metrics.record_error(exc.context.code)
    logger.warning(
        event,
        error_code=exc.context.code,
        error_type=type(exc).__name__,
        retryable=exc.context.retryable,
    )
    detail = exc.context.code if exc.context.user_visible else "internal_server_error"
    return HTTPException(
        status_code=exc.context.http_status, detail=detail, headers=_retry_headers(exc)
    )


def _retry_headers(exc: AppError) -> dict[str, str] | None:
    if isinstance(exc, QuotaExceededError):
        return {"Retry-After": str(exc.retry_after_seconds)}
    if isinstance(
        exc, ConcurrentRunsExceededError | ShuttingDownError | UploadBusyError | DownloadBusyError
    ):
        # Shutting down: a retry goes to another instance once the platform routes there.
        return {"Retry-After": "1"}
    if isinstance(exc, IngestionConcurrencyError):
        # A document takes seconds to minutes to ingest; polling sooner only adds load.
        return {"Retry-After": "30"}
    return None


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def uvicorn_options(config: Settings) -> dict[str, Any]:
    """Uvicorn's configuration, built from `Settings` (ADR 0008, decision 3).

    One process, no `workers`. Uvicorn's own proxy-header rewriting is off so `_client_ip`
    stays the only place `X-Forwarded-For` is parsed, driven by `APP_TRUSTED_PROXIES`.
    """
    return {
        "app": "neuron_agent.api.main:app",
        "host": config.host,
        "port": config.port,
        "timeout_graceful_shutdown": config.run_timeout_seconds + 10,
        "proxy_headers": False,
        "reload": config.env == "development" and _is_loopback(config.host),
    }


class _DrainingServer(uvicorn.Server):
    """A Uvicorn server that starts draining the service when it is told to stop.

    Overrides `Server.handle_exit(sig, frame)`, the handler Uvicorn 0.53 installs for
    SIGINT and SIGTERM (`capture_signals`). It calls `AgentService.begin_drain()` first, so
    `/health/ready` turns 503 before Uvicorn stops accepting connections. On SIGTERM the
    real stop is then delayed by `APP_SHUTDOWN_DRAIN_SECONDS`, so the platform keeps
    routing to a listening socket while it converges; Uvicorn's graceful timeout
    (`APP_RUN_TIMEOUT_SECONDS + 10`) starts after that delay. A second SIGTERM, a SIGINT
    or a zero delay skips the delay and starts Uvicorn's graceful shutdown at once (no
    force); only a SIGINT while `should_exit` is already set forces the exit. Open streams
    are ended by sse-starlette from the delayed `super().handle_exit`, so they keep running
    for the drain delay.
    """

    def __init__(self, config: uvicorn.Config, *, drain_seconds: float) -> None:
        super().__init__(config)
        self._drain_seconds = drain_seconds
        self._exit_scheduled = False

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        """Uvicorn re-raises a captured SIGTERM once it has shut down, which would end the
        process by that signal (status 143). SIGTERM is ignored while Uvicorn captures it,
        so Uvicorn restores "ignore" and its re-raise is a no-op: a clean shutdown exits 0.
        """
        if threading.current_thread() is not threading.main_thread():
            with super().capture_signals():
                yield
            return
        previous = signal.signal(signal.SIGTERM, signal.SIG_IGN)
        try:
            with super().capture_signals():
                yield
        finally:
            signal.signal(signal.SIGTERM, signal.SIG_DFL if previous is None else previous)

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        # Under `python -m` this module is `__main__` while Uvicorn serves the app from the
        # imported copy; the service that answers requests is that copy's.
        importlib.import_module("neuron_agent.api.main").service.begin_drain()
        if (
            sig == signal.SIGTERM
            and self._drain_seconds > 0
            and not self._exit_scheduled
            and not self.should_exit
        ):
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                pass
            else:
                self._exit_scheduled = True
                # From a signal handler only call_soon_threadsafe is safe on a running loop.
                loop.call_soon_threadsafe(
                    loop.call_later, self._drain_seconds, super().handle_exit, sig, frame
                )
                return
        super().handle_exit(sig, frame)


def build_server(config: Settings, **overrides: Any) -> uvicorn.Server:
    """The server `main()` runs; `overrides` replace Uvicorn options (tests bind port 0)."""
    options = {**uvicorn_options(config), **overrides}
    uvicorn_config = uvicorn.Config(**options)
    # Each development reload restart would otherwise wait out the delay.
    drain = 0.0 if uvicorn_config.should_reload else config.shutdown_drain_seconds
    return _DrainingServer(uvicorn_config, drain_seconds=drain)


def _run(server: uvicorn.Server) -> None:
    """Run `server` as `uvicorn.run` would for one process, with or without reload."""
    config = server.config
    try:
        if config.should_reload:
            ChangeReload(config, target=server.run, sockets=[config.bind_socket()]).run()
        else:
            server.run()
    except KeyboardInterrupt:
        pass
    if not server.started and not config.should_reload:
        sys.exit(3)  # Uvicorn's STARTUP_FAILURE


def main() -> None:
    if not _is_loopback(settings.host) and "env" not in settings.model_fields_set:
        # Unset, APP_ENV means development with no authentication.
        raise SystemExit(
            f"Refusing to bind {settings.host}: set APP_ENV explicitly for a non-loopback host."
        )
    if (
        not _is_loopback(settings.host)
        and settings.auth_mode == "none"
        and not settings.allow_unauthenticated_public_bind
    ):
        # Checked here, not in Settings: the worker loads the same settings but binds nothing.
        raise SystemExit(
            f"Refusing to serve an unauthenticated API on {settings.host}: set "
            "APP_AUTH_MODE=jwt, APP_HOST=127.0.0.1, or APP_ALLOW_UNAUTHENTICATED_PUBLIC_BIND=true "
            "for a development container published on loopback only."
        )
    _run(build_server(settings))


if __name__ == "__main__":
    main()
