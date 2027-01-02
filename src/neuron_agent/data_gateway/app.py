# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The gateway's HTTP app: contract 1.1 operations and health (DG-01.03, DG-01.05).

Every `/v1` call needs Neuron's service token and a valid identity assertion (`auth.py`); the
tool scope for the operation; `data:source.<id>`; and exactly one mapped data role. Unknown and
forbidden sources get the same answer. `search_semantics` serves a source's certified terms
(DG-01.08). `ask` needs a database; `query_metric` needs a database and the source's model, and
compiles a certified metric with no model writing its SQL (DG-02.01); with an engine configured,
the user's own words are first checked by one model call (DG-02.08), whose verdict is kept for
the same caller and message for five minutes (`ask.VerdictCache`). Every `/v1` call, whatever its
outcome, leaves exactly one audit record (DG-01.13).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import secrets
import threading
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Annotated, Any, Literal, cast
from uuid import uuid4

import anyio
import psycopg
import structlog
from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway import audit
from neuron_agent.data_gateway.ask import ask as answer
from neuron_agent.data_gateway.auth import Caller, JwksKeys, Unauthenticated, Verifier, Workspace
from neuron_agent.data_gateway.auto_ontology import AutoOntology
from neuron_agent.data_gateway.contract import (
    DEADLINE_HEADER,
    AskRequest,
    Envelope,
    ErrorResponse,
    QueryMetricRequest,
    ReasonCode,
    SearchSemanticsRequest,
    SemanticSearchResult,
    SemanticTerm,
    Source,
    SourceList,
    Status,
)
from neuron_agent.data_gateway.engine import T4, Baseline, Engine, OpenAICompatible, one_budget
from neuron_agent.data_gateway.executor import (
    ExecutionBusy,
    ExecutionFailed,
    ExecutionTimeout,
    Executor,
)
from neuron_agent.data_gateway.manage import Manager, NoSuchSource
from neuron_agent.data_gateway.query_metric import query_metric as metric
from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.source_contract import (
    ConnectSourceRequest,
    EditSourceRequest,
    ListManagedRequest,
    ManagedSources,
    ManageReply,
    SaveDefinitionsRequest,
    SaveTablesRequest,
    SourceRequest,
    SwitchSourceRequest,
)
from neuron_agent.data_gateway.sources import (
    WORKSPACE_ROLE,
    SourceConfig,
    can_use,
    load_sources,
    mapped_role,
)
from neuron_agent.data_gateway.store import NotStored, SourceStore, StoredSource
from neuron_agent.data_gateway.vault import Unreadable, Vault
from neuron_agent.data_gateway.verified import Verified
from neuron_agent.data_gateway.verified import load as load_verified
from neuron_agent.data_gateway.workspaces import NothingToAsk, WorkspaceSources, definitions

log = structlog.get_logger(__name__)

_READY_WAIT_SECONDS = 10


class _Refused(Exception):
    def __init__(self, status_code: int, status: Status, reason: ReasonCode) -> None:
        self.status_code, self.status, self.reason = status_code, status, reason


_UNAUTHENTICATED = ErrorResponse(status=Status.DENIED, reason_code=ReasonCode.UNAUTHENTICATED)
# The only paths served without Neuron's credentials: every other path, a route added later
# included, needs them.
PUBLIC_PATHS = frozenset({"/health/live", "/health/ready"})
# Served to the deletion job's own key, and that key opens nothing else (ADR 0024 decision 11).
_DELETION_PATH = "/v1/delete_workspace_sources"


async def _authenticate(request: Request, call_next: Any) -> Response:
    """Verify every caller outside `PUBLIC_PATHS` before FastAPI reads or parses the body."""
    if request.url.path in PUBLIC_PATHS:
        return cast(Response, await call_next(request))
    verifier: Verifier | None = request.app.state.verifier
    try:
        if verifier is None:
            raise Unauthenticated
        # In the thread pool: a JWKS fetch must not block the event loop.
        caller = await run_in_threadpool(
            verifier.verify_deletion if request.url.path == _DELETION_PATH else verifier.verify,
            request.headers.get("authorization"),
            request.headers.get("neuron-identity"),
        )
    except Unauthenticated:
        return JSONResponse(_UNAUTHENTICATED.model_dump(mode="json"), status_code=401)
    request.state.caller = caller
    record = getattr(request.state, "audit", None)
    if isinstance(record, audit.Record):
        # Set now, not when the call ends: the verdict cache is keyed on it during the call.
        record.subject_hash = audit.subject_hash(
            caller.identity_provider, caller.subject, request.app.state.subject_key
        )
        if caller.workspace is not None:
            record.workspace_id = caller.workspace.company_id
    return cast(Response, await call_next(request))


def _caller(request: Request) -> Caller:
    return cast(Caller, request.state.caller)


def _record(request: Request) -> audit.Record:
    return cast(audit.Record, request.state.audit)


# Kept back from the caller's wait for the reply to reach it; and the most a caller may ask for.
_DEADLINE_MARGIN_SECONDS = 2.0
_MAX_DEADLINE_SECONDS = 600.0


def _limit(
    deadline_ms: Annotated[str | None, Header(alias=DEADLINE_HEADER)] = None,
) -> float | None:
    """The time the request's model calls may take, from the caller's wait (DG-10). A missing
    or unreadable header leaves the engine's own timeout; a short one still allows one second."""
    if (
        deadline_ms is None
        or not (deadline_ms.isascii() and deadline_ms.isdecimal())
        or len(deadline_ms) > 9
    ):
        return None
    seconds = min(int(deadline_ms) / 1000, _MAX_DEADLINE_SECONDS)
    return max(seconds - _DEADLINE_MARGIN_SECONDS, 1.0)


class _Admission:
    """Slots for the calls that run SQL or a model: their own threads, fewer than the pool that
    authentication, audit and health share, and a few per user, so no caller takes them all. All
    calls on a workspace's own sources share that few too, whoever in it makes them. A
    call past either limit is refused at once rather than queued behind the others."""

    def __init__(self, total: int, per_user: int) -> None:
        self._limiter = anyio.CapacityLimiter(total)
        self._total, self._per_user = total, per_user
        # A quarter stays free for operator sources, whatever customers' servers do.
        self._for_workspaces = max(total * 3 // 4, 1)
        self._running = 0
        self._by_workspace: Counter[Workspace] = Counter()
        self._by_user: dict[tuple[str, str], int] = {}

    async def run[T](self, who: Caller, work: Callable[[], T], *, stops: bool = False) -> T:
        """`stops`: turns off or deletes a source. That never waits for a customer's server, so it
        does not count towards the workspace's few: other people's questions cannot block it."""
        user = (who.identity_provider, who.subject)
        held = self._by_user.get(user, 0)
        if self._running >= self._total or held >= self._per_user:
            raise _Refused(503, Status.ERROR, ReasonCode.TIMEOUT)
        whose = None if who.workspace is None or stops else replace(who.workspace, role=None)
        if whose is not None and (
            self._by_workspace.total() >= self._for_workspaces
            or self._by_workspace[whose] >= self._per_user
        ):
            raise _Refused(503, Status.ERROR, ReasonCode.TIMEOUT)
        # On the event loop, so no await between the check and the counts.
        self._running, self._by_user[user] = self._running + 1, held + 1
        if whose is not None:
            self._by_workspace[whose] += 1
        try:
            # Not cancellable: a slot is free only once its thread is.
            return await anyio.to_thread.run_sync(work, limiter=self._limiter)
        finally:
            self._running -= 1
            if whose is not None:
                self._by_workspace[whose] -= 1
                self._by_workspace += Counter()  # forgets those with none
            if self._by_user[user] == 1:
                del self._by_user[user]
            else:
                self._by_user[user] -= 1


Who = Annotated[Caller, Depends(_caller)]
Audit = Annotated[audit.Record, Depends(_record)]
Limit = Annotated[float | None, Depends(_limit)]
_ERROR = ErrorResponse(status=Status.ERROR, reason_code=ReasonCode.INTERNAL)


def _audited(sink: audit.Sink) -> Any:
    async def finish(record: audit.Record) -> bool:
        """Write the row, then the log event; whether the row was written. Shielded, so a
        caller who disconnects cannot stop the record half way."""
        written = False
        with anyio.CancelScope(shield=True):
            try:
                await run_in_threadpool(sink.write, record)
                written = True
            except Exception as exc:  # noqa: BLE001 - no record, no answer
                audit.log.error(
                    "data_gateway_audit_write_failed",
                    query_id=record.query_id,
                    error=type(exc).__name__,
                )
                record.status, record.reason_code = Status.ERROR, ReasonCode.INTERNAL
            audit.emit(record)
        return written

    async def middleware(request: Request, call_next: Any) -> Response:
        if not request.url.path.startswith("/v1/"):
            return cast(Response, await call_next(request))
        tool = request.url.path.removeprefix("/v1/")
        record = audit.Record(query_id=uuid4().hex, tool=tool if tool in audit.TOOLS else "other")
        request.state.audit = record
        started = time.monotonic()

        def close(status_code: int) -> None:
            if record.status is None:
                record.status, record.reason_code = _by_http_status(status_code)
            record.duration_ms = int((time.monotonic() - started) * 1000)

        try:
            response = cast(Response, await call_next(request))
        except Exception:  # noqa: BLE001 - recorded, and the caller learns nothing more
            response = JSONResponse(_ERROR.model_dump(mode="json"), status_code=500)
            record.status, record.reason_code = Status.ERROR, ReasonCode.INTERNAL
        except BaseException:  # cancelled, for one: still exactly one record
            record.status, record.reason_code = Status.ERROR, ReasonCode.INTERNAL
            close(500)
            await finish(record)
            raise
        close(response.status_code)
        if not await finish(record):
            return JSONResponse(_ERROR.model_dump(mode="json"), status_code=503)
        return response

    return middleware


def _by_http_status(code: int) -> tuple[Status, ReasonCode]:
    """What an HTTP status means when no handler said more."""
    if code == 401:
        return Status.DENIED, ReasonCode.UNAUTHENTICATED
    if 300 <= code < 500:
        return Status.ERROR, ReasonCode.INVALID_REQUEST
    return Status.ERROR, ReasonCode.INTERNAL


def _audit_sink(settings: DataGatewaySettings) -> audit.Sink:
    if settings.audit_dsn is None:
        return audit.NoTable()
    password = settings.audit_password()
    if password is None:
        raise ValueError("no password for the audit database (secret file _audit_password)")
    verify = settings.env in {"staging", "production"}
    return audit.PostgresSink(settings.audit_dsn, password, verify_tls=verify)


def _verifier(settings: DataGatewaySettings) -> Verifier | None:
    token, issuer, url = (
        settings.service_token,
        settings.assertion_issuer,
        settings.assertion_jwks_url,
    )
    if token is None or not issuer or not url:
        return None
    return Verifier(
        service_token=token.get_secret_value(),
        issuer=issuer,
        keys=JwksKeys(url, settings.jwks_cache_seconds),
        deletion_key=settings.deletion_public_key,
    )


def _executors(
    settings: DataGatewaySettings, sources: dict[str, SourceConfig]
) -> dict[str, Executor]:
    """One executor per connected source. A source with a login that has no password gets none,
    so nothing runs on it, and the other sources still answer."""
    executors = {}
    for source in sources.values():
        if source.database is None:
            continue
        # `verify-ca` checks the certificate's chain but not that it names the host.
        if settings.env in {"staging", "production"} and source.database.sslmode != "verify-full":
            raise ValueError(f"source {source.source_id} must verify the database's certificate")
        passwords = {}
        for login in set(source.logins.values()):
            password = settings.login_password(source.source_id, login)
            if password is None:
                log.error(
                    "data_gateway_source_without_password",
                    source_id=source.source_id,
                    login=login,
                )
                break
            passwords[login] = password
        else:
            executors[source.source_id] = Executor(source, passwords)
    return executors


def _engine(settings: DataGatewaySettings) -> Engine | None:
    """The baseline engine, when an endpoint, a model and a key are all set."""
    key = settings.engine_api_key()
    if not (settings.engine_base_url and settings.engine_model and key):
        return None
    return Baseline(
        OpenAICompatible(
            base_url=settings.engine_base_url,
            model=settings.engine_model,
            api_key=key.get_secret_value(),
            timeout=settings.engine_timeout_seconds,
            reasoning_off=settings.engine_reasoning == "off",
        )
    )


def _engines(
    settings: DataGatewaySettings, sources: dict[str, SourceConfig], baseline: Engine | None
) -> dict[str, Engine]:
    """Each source's engine: T4 where `t4` is selected and the source names an Auto Ontology
    database (its policy allows it, C3), else the baseline (DG-03.02)."""
    named = [s for s in sources.values() if s.auto_ontology_target_db is not None]
    if baseline is None:
        return {}
    if settings.engine != "t4" or not named:
        return dict.fromkeys(sources, baseline)
    key = settings.auto_ontology_api_key()
    if not (settings.auto_ontology_url and key):
        raise RuntimeError(
            "engine t4 needs APP_DATA_GATEWAY_AUTO_ONTOLOGY_URL and the secret file "
            "_auto_ontology_api_key"
        )
    writer = AutoOntology(
        url=settings.auto_ontology_url,
        api_key=key.get_secret_value(),
        timeout=settings.auto_ontology_timeout_seconds,
    )
    engines = dict.fromkeys(sources, baseline)
    for source in named:
        engines[source.source_id] = T4(baseline, writer, str(source.auto_ontology_target_db))
    return engines


def _verified_queries(
    sources: dict[str, SourceConfig], settings: DataGatewaySettings
) -> dict[str, list[Verified]]:
    """Each source's verified queries that pass the validator. In development the rest are
    logged and dropped; in staging and production one that fails stops the start, so a broken
    file cannot quietly turn certified answers into an engine's."""
    strict = settings.env in {"staging", "production"}
    return {
        source.source_id: load_verified(
            source.verified_queries, source.catalog(), source.source_id, strict=strict
        )
        for source in sources.values()
        if source.verified_queries is not None
    }


def _capabilities(
    connected: bool, answers: bool, modelled: bool
) -> list[Literal["ask", "metrics"]]:
    """`ask` needs an engine or a verified query to answer with, `metrics` the source's model;
    both need a database."""
    if not connected:
        return []
    found: list[Literal["ask", "metrics"]] = ["ask"] if answers else []
    return [*found, "metrics"] if modelled else found


def _workspaces(settings: DataGatewaySettings) -> WorkspaceSources | None:
    """Workspaces' own sources, when their store is set. A half-set store stops the start."""
    if settings.sources_dsn is None:
        return None
    password = settings.sources_password()
    if password is None or settings.sources_key_id is None:
        raise ValueError(
            "the store of workspaces' sources needs APP_DATA_GATEWAY_SOURCES_KEY_ID and the"
            " secret file _sources_password"
        )
    store = SourceStore(
        settings.sources_dsn,
        password,
        Vault(settings.sources_keys(), settings.sources_key_id),
        verify_tls=settings.env in {"staging", "production"},
    )
    return WorkspaceSources(
        store,
        refused=settings.workspace_refused_networks,
        allow_private=settings.workspace_allow_private_addresses,
    )


def _semantic_stores(sources: dict[str, SourceConfig]) -> dict[str, SemanticStore]:
    """One store per source with a model; an invalid model at start stops the start."""
    return {
        source.source_id: SemanticStore(source.semantic_model, source.catalog())
        for source in sources.values()
        if source.semantic_model is not None
    }


def create_app(
    settings: DataGatewaySettings,
    *,
    verifier: Verifier | None = None,
    sources: dict[str, SourceConfig] | None = None,
    executors: dict[str, Executor] | None = None,
    semantic: dict[str, SemanticStore] | None = None,
    audit_sink: audit.Sink | None = None,
    engine: Engine | None = None,
    verified: dict[str, list[Verified]] | None = None,
    workspaces: WorkspaceSources | None = None,
) -> FastAPI:
    verifier = verifier or _verifier(settings)
    sources = load_sources(settings.sources_file) if sources is None else sources
    executors = _executors(settings, sources) if executors is None else executors
    semantic = _semantic_stores(sources) if semantic is None else semantic
    # What a workspace's source always uses: Auto Ontology knows operator sources only.
    baseline = _engine(settings) if engine is None else engine
    engines = (
        dict.fromkeys(sources, engine)
        if engine is not None
        else _engines(settings, sources, baseline)
    )
    workspaces = workspaces or _workspaces(settings)
    manager = (
        None
        if workspaces is None
        else Manager(
            workspaces,
            value_lists=settings.workspace_list_values,
            definitions=settings.workspace_definitions,
        )
    )
    verified = _verified_queries(sources, settings) if verified is None else verified
    sink = audit_sink or _audit_sink(settings)
    connected = bool(executors) or any(s.database is not None for s in sources.values())
    probing, last_ready = threading.Lock(), [False]
    probes = ThreadPoolExecutor(max(len(executors), 1), thread_name_prefix="data-gateway-ready")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        probes.shutdown(wait=False, cancel_futures=True)
        # Database connections, the audit pool and engine clients end with the process.
        for resource in (*executors.values(), sink, *{*engines.values(), baseline}, workspaces):
            close = getattr(resource, "close", None)
            if callable(close):
                with contextlib.suppress(Exception):
                    close()

    app = FastAPI(
        title=settings.name,
        version=settings.version,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.verifier = verifier
    admission = _Admission(settings.max_concurrent_calls, settings.max_concurrent_calls_per_user)
    key = settings.audit_subject_key()
    # Development without a key: hashes are stable for this process only.
    app.state.subject_key = key.get_secret_value().encode() if key else secrets.token_bytes(32)
    app.middleware("http")(_authenticate)
    # Added last, so it runs first: a call refused by `_authenticate` is audited too.
    app.middleware("http")(_audited(sink))

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, __: RequestValidationError) -> JSONResponse:
        # Never echo the input: a question may hold anything the user typed.
        body = ErrorResponse(status=Status.ERROR, reason_code=ReasonCode.INVALID_REQUEST)
        _record(request).status, _record(request).reason_code = body.status, body.reason_code
        return JSONResponse(body.model_dump(mode="json"), status_code=422)

    @app.exception_handler(_Refused)
    async def _refused(request: Request, exc: _Refused) -> JSONResponse:
        body = ErrorResponse(status=exc.status, reason_code=exc.reason)
        _record(request).status, _record(request).reason_code = exc.status, exc.reason
        return JSONResponse(body.model_dump(mode="json"), status_code=exc.status_code)

    def permitted(who: Caller, operation: str, source_id: str, record: audit.Record) -> str:
        """The data role `who` runs as on `source_id`, or a refusal."""
        require_tool(who, operation)
        source = sources.get(source_id)
        if source is None or not can_use(who.scopes, source):
            raise _Refused(200, Status.DENIED, ReasonCode.SOURCE_FORBIDDEN)
        record.source_id = source_id  # only once known: an unknown id may be anything
        role = mapped_role(who.scopes, source)
        if role is None:
            raise _Refused(200, Status.DENIED, ReasonCode.NO_DATA_ROLE)
        record.role = role
        return role

    def of_workspace(
        who: Caller, operation: str, source_id: str, record: audit.Record
    ) -> StoredSource:
        """The workspace's own source, or a refusal; one of another workspace is as none. The
        model's words name the source, and only the signed claim says whose it must be."""
        require_tool(who, operation)
        assert who.workspace is not None  # nosec B101 - callers check it
        try:
            stored = None if workspaces is None else workspaces.find(who.workspace, source_id)
        except psycopg.Error as exc:
            raise store_down(exc) from None
        if stored is None:
            raise _Refused(200, Status.DENIED, ReasonCode.SOURCE_FORBIDDEN)
        record.source_id, record.role = source_id, WORKSPACE_ROLE
        return stored

    def store_down(exc: Exception) -> _Refused:
        log.error("data_gateway_source_store_failed", error=type(exc).__name__)
        return _Refused(503, Status.ERROR, ReasonCode.INTERNAL)

    def ask_workspace(
        request: AskRequest,
        who: Caller,
        stored: StoredSource,
        record: audit.Record,
        limit: float | None,
    ) -> Envelope:
        disabled = Envelope(
            status=Status.DISABLED,
            reason_code=ReasonCode.FEATURE_DISABLED,
            source_id=request.source_id,
        )
        if not stored.on or baseline is None:
            return disabled
        assert workspaces is not None and who.workspace is not None  # nosec B101 - it was found
        reason = ReasonCode.INTERNAL
        try:
            opened = workspaces.open(who.workspace, stored)
        except NothingToAsk:
            return disabled
        except (ExecutionTimeout, ExecutionBusy):
            reason = ReasonCode.TIMEOUT
        except ExecutionFailed:
            pass
        except (Unreadable, ValueError) as exc:  # ValueError: a row this version cannot use
            log.error(
                "data_gateway_source_unusable",
                source_id=stored.source_id,
                error=type(exc).__name__,
            )
        else:
            with one_budget(limit):
                try:
                    listed = (
                        workspaces.values(opened, record) if settings.workspace_list_values else {}
                    )
                except ExecutionBusy:
                    return Envelope(
                        status=Status.ERROR,
                        reason_code=ReasonCode.TIMEOUT,
                        source_id=request.source_id,
                    )
                # A digest: a kept verdict must not keep the values.
                values = hashlib.sha256(json.dumps(sorted(listed.items())).encode()).digest()
                return answer(
                    request,
                    role=WORKSPACE_ROLE,
                    source=opened.source,
                    engine=baseline,
                    executor=opened.executor,
                    store=None,
                    record=record,
                    version=(opened.version, values),
                    match_spelling=settings.workspace_match_spelling,
                    match_names=settings.workspace_match_names,
                    other_columns=settings.workspace_other_columns,
                    question_words=settings.workspace_question_words,
                    check_dates=settings.workspace_check_dates,
                    check_years=settings.workspace_check_years,
                    opinions=settings.workspace_opinions,
                    exact_division=settings.workspace_exact_division,
                    blank_dates=settings.workspace_blank_dates,
                    check_joins=settings.workspace_check_joins,
                    listed=listed,
                    definitions=definitions(stored) if settings.workspace_definitions else (),
                )
        return Envelope(status=Status.ERROR, reason_code=reason, source_id=request.source_id)

    def require_tool(who: Caller, operation: str) -> None:
        if f"tools:data_{operation}" not in who.scopes:
            raise _Refused(200, Status.DENIED, ReasonCode.TOOL_FORBIDDEN)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    def any_reachable() -> bool:
        """Whether any source works. All are checked at once and the first that does decides, so
        one database that is down or slow does not take the others away. One probe checks at a
        time and the others get its last result: probes are unauthenticated and must not use up
        the threads that calls need."""
        if not probing.acquire(blocking=False):
            return last_ready[0]
        try:
            checks = [probes.submit(executor.reachable) for executor in executors.values()]
            try:
                done = as_completed(checks, timeout=_READY_WAIT_SECONDS)
                last_ready[0] = any(check.result() for check in done)
            except TimeoutError:
                last_ready[0] = False
            for check in checks:
                check.cancel()  # one not started yet; a later probe asks again
            return last_ready[0]
        finally:
            probing.release()

    @app.get("/health/ready")
    def ready() -> JSONResponse:
        # Sync: it waits for databases, so it runs in the thread pool.
        if not connected or any_reachable():
            return JSONResponse({"status": "ok"})
        return JSONResponse({"status": "unavailable"}, status_code=503)

    @app.post("/v1/list_sources")
    def list_sources(who: Who, record: Audit) -> SourceList:
        require_tool(who, "list_sources")
        if who.workspace is not None:
            try:
                own = [] if workspaces is None else workspaces.listed(who.workspace)
            except psycopg.Error as exc:
                raise store_down(exc) from None
            record.status = Status.OK
            return SourceList(
                status=Status.OK,
                sources=[
                    Source(
                        source_id=s.source_id,
                        title=s.title,
                        description="",
                        capabilities=_capabilities(True, baseline is not None, False),
                    )
                    for s in own
                ],
            )
        record.status = Status.OK
        usable = [
            Source(
                source_id=s.source_id,
                title=s.title,
                description=s.description,
                capabilities=_capabilities(
                    s.source_id in executors,
                    engines.get(s.source_id) is not None or bool(verified.get(s.source_id)),
                    s.source_id in semantic,
                ),
            )
            for s in sources.values()
            if can_use(who.scopes, s) and mapped_role(who.scopes, s) is not None
        ]
        return SourceList(status=Status.OK, sources=usable)

    @app.post("/v1/search_semantics")
    def search_semantics(
        request: SearchSemanticsRequest, who: Who, record: Audit
    ) -> SemanticSearchResult:
        if who.workspace is not None:  # its sources have no terms
            of_workspace(who, "search_semantics", request.source_id, record)
        else:
            permitted(who, "search_semantics", request.source_id, record)
        store = semantic.get(request.source_id)
        if store is None:
            record.status, record.reason_code = Status.DISABLED, ReasonCode.FEATURE_DISABLED
            return SemanticSearchResult(
                status=Status.DISABLED, reason_code=ReasonCode.FEATURE_DISABLED
            )
        terms = [
            SemanticTerm(
                id=t.id,
                name=t.name,
                kind=t.kind,
                definition=t.definition,
                synonyms=list(t.synonyms),
            )
            for t in store.search(request.query, request.limit)
        ]
        record.status, record.row_count = Status.OK, len(terms)
        return SemanticSearchResult(status=Status.OK, terms=terms)

    @app.post("/v1/ask")
    async def ask(request: AskRequest, who: Who, record: Audit, limit: Limit) -> Envelope:
        if who.workspace is not None:
            stored = await run_in_threadpool(of_workspace, who, "ask", request.source_id, record)
            envelope = await admission.run(
                who, lambda: ask_workspace(request, who, stored, record, limit)
            )
            record.status, record.reason_code = envelope.status, envelope.reason_code
            return envelope
        role = permitted(who, "ask", request.source_id, record)
        executor = executors.get(request.source_id)
        if executor is None:
            record.status, record.reason_code = Status.DISABLED, ReasonCode.FEATURE_DISABLED
            return Envelope(
                status=Status.DISABLED,
                reason_code=ReasonCode.FEATURE_DISABLED,
                source_id=request.source_id,
            )

        def work() -> Envelope:
            # One timeout for all of the request's model calls (DG-02.12), within the caller's
            # wait.
            with one_budget(limit):
                return answer(
                    request,
                    role=role,
                    source=sources[request.source_id],
                    engine=engines.get(request.source_id),
                    executor=executor,
                    store=semantic.get(request.source_id),
                    record=record,
                    verified=verified.get(request.source_id, ()),
                    match_spelling=settings.match_spelling,
                    match_names=settings.match_names,
                    other_columns=settings.other_columns,
                    question_words=settings.question_words,
                    check_dates=settings.check_dates,
                    check_years=settings.check_years,
                    opinions=settings.opinions,
                    exact_division=settings.exact_division,
                    blank_dates=settings.blank_dates,
                    check_joins=settings.check_joins,
                    employee_id=who.employee_id,
                )

        envelope = await admission.run(who, work)
        record.status, record.reason_code = envelope.status, envelope.reason_code
        return envelope

    @app.post("/v1/query_metric")
    async def query_metric(
        request: QueryMetricRequest, who: Who, record: Audit, limit: Limit
    ) -> Envelope:
        if who.workspace is not None:  # its sources have no metrics
            await run_in_threadpool(of_workspace, who, "query_metric", request.source_id, record)
            role = WORKSPACE_ROLE
        else:
            role = permitted(who, "query_metric", request.source_id, record)
        executor, store = executors.get(request.source_id), semantic.get(request.source_id)
        if executor is None or store is None:
            record.status, record.reason_code = Status.DISABLED, ReasonCode.FEATURE_DISABLED
            return Envelope(
                status=Status.DISABLED,
                reason_code=ReasonCode.FEATURE_DISABLED,
                source_id=request.source_id,
            )

        def work() -> Envelope:
            with one_budget(limit):
                return metric(
                    request,
                    role=role,
                    source=sources[request.source_id],
                    executor=executor,
                    store=store,
                    record=record,
                    engine=engines.get(request.source_id),
                    opinions=settings.opinions,
                )

        envelope = await admission.run(who, work)
        record.status, record.reason_code = envelope.status, envelope.reason_code
        return envelope

    def manages(
        tool: str,
        asked: type[Any],
        operation: Callable[..., Any],
        owns: Callable[[Workspace, str], None],
    ) -> None:
        """A route that manages the caller's own source: for an owner or admin of a company, or a
        person in their own workspace, whose token allows it."""

        async def handle(request: Any, who: Who, record: Audit) -> Any:
            place = who.workspace
            if place is None or "data:connect" not in who.scopes:
                raise _Refused(200, Status.DENIED, ReasonCode.TOOL_FORBIDDEN)
            if place.company_id is not None and place.role not in {"owner", "admin"}:
                raise _Refused(200, Status.DENIED, ReasonCode.TOOL_FORBIDDEN)
            person = (who.identity_provider, who.subject)
            if isinstance(request, SwitchSourceRequest):
                record.tool = "turn_on_source" if request.on else "turn_off_source"

            def work() -> Any:
                if source_id := getattr(request, "source_id", None):
                    owns(place, source_id)
                    record.source_id = source_id  # the workspace's own, even if the rest fails
                return operation(place, person, request)

            stops = tool == "delete_source" or getattr(request, "on", None) is False
            reply = await managed(who, record, work, stops=stops)
            record.source_id = record.source_id or reply.source_id
            return reply

        handle.__annotations__["request"] = asked
        app.post(f"/v1/{tool}", response_model=None)(handle)

    async def managed(
        who: Caller, record: audit.Record, work: Callable[[], Any], *, stops: bool = False
    ) -> Any:
        def safe() -> Any:
            try:
                return work()
            except NoSuchSource:
                raise _Refused(200, Status.DENIED, ReasonCode.SOURCE_FORBIDDEN) from None
            except (ExecutionBusy, ExecutionTimeout):
                raise _Refused(503, Status.ERROR, ReasonCode.TIMEOUT) from None
            except (psycopg.Error, NotStored) as exc:
                raise store_down(exc) from None
            except (ExecutionFailed, Unreadable) as exc:
                log.warning("data_gateway_source_unusable", error=type(exc).__name__)
                raise _Refused(200, Status.ERROR, ReasonCode.INTERNAL) from None

        reply = await admission.run(who, safe, stops=stops)
        record.status, record.reason_code = reply.status, getattr(reply, "problem", None)
        return reply

    if manager is not None:
        manages("connect_source", ConnectSourceRequest, manager.connect, manager.owns)
        manages("edit_source", EditSourceRequest, manager.edit, manager.owns)
        manages("list_source_tables", SourceRequest, manager.tables, manager.owns)
        manages("save_source_tables", SaveTablesRequest, manager.save_tables, manager.owns)
        save = manager.save_definitions
        manages("save_source_definitions", SaveDefinitionsRequest, save, manager.owns)
        manages("switch_source", SwitchSourceRequest, manager.switch, manager.owns)
        manages("delete_source", SourceRequest, manager.delete, manager.owns)

        @app.post(_DELETION_PATH)
        async def delete_workspace_sources(who: Who, record: Audit) -> ManageReply:
            place = who.workspace
            if not who.deletion_job or place is None:
                raise _Refused(200, Status.DENIED, ReasonCode.TOOL_FORBIDDEN)
            reply: ManageReply = await managed(
                who, record, lambda: manager.delete_all(place), stops=True
            )
            return reply

        @app.post("/v1/delete_own_sources")
        async def delete_own_sources(who: Who, record: Audit) -> ManageReply:
            place = who.workspace
            # A person erases what is theirs, whether or not they may still connect one.
            if place is None or place.company_id is not None or "data:erase" not in who.scopes:
                raise _Refused(200, Status.DENIED, ReasonCode.TOOL_FORBIDDEN)
            reply: ManageReply = await managed(
                who, record, lambda: manager.delete_all(place), stops=True
            )
            return reply

        @app.post("/v1/list_managed_sources")
        async def list_managed(_: ListManagedRequest, who: Who, record: Audit) -> ManagedSources:
            place = who.workspace
            if place is None:
                raise _Refused(200, Status.DENIED, ReasonCode.TOOL_FORBIDDEN)
            # A member learns only that the source is there and whether it is on. A person may
            # always read, and so export, the settings of their own.
            details = place.company_id is None or (
                "data:connect" in who.scopes and place.role != "member"
            )
            reply: ManagedSources = await managed(
                who, record, lambda: manager.list_managed(place, details=details)
            )
            return reply

    return app
