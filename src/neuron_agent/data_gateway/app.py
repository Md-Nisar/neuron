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

import secrets
import time
from typing import Annotated, Any, Literal, cast
from uuid import uuid4

import anyio
from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway import audit
from neuron_agent.data_gateway.ask import ask as answer
from neuron_agent.data_gateway.auth import Caller, JwksKeys, Unauthenticated, Verifier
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
from neuron_agent.data_gateway.executor import Executor
from neuron_agent.data_gateway.query_metric import query_metric as metric
from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.sources import SourceConfig, can_use, load_sources, mapped_role
from neuron_agent.data_gateway.verified import Verified
from neuron_agent.data_gateway.verified import load as load_verified


class _Refused(Exception):
    def __init__(self, status_code: int, status: Status, reason: ReasonCode) -> None:
        self.status_code, self.status, self.reason = status_code, status, reason


_UNAUTHENTICATED = ErrorResponse(status=Status.DENIED, reason_code=ReasonCode.UNAUTHENTICATED)


async def _authenticate(request: Request, call_next: Any) -> Response:
    """Verify every `/v1` caller before FastAPI reads or parses the request body."""
    if not request.url.path.startswith("/v1/"):
        return cast(Response, await call_next(request))
    verifier: Verifier | None = request.app.state.verifier
    try:
        if verifier is None:
            raise Unauthenticated
        # In the thread pool: a JWKS fetch must not block the event loop.
        request.state.caller = await run_in_threadpool(
            verifier.verify,
            request.headers.get("authorization"),
            request.headers.get("neuron-identity"),
        )
    except Unauthenticated:
        return JSONResponse(_UNAUTHENTICATED.model_dump(mode="json"), status_code=401)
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


Who = Annotated[Caller, Depends(_caller)]
Audit = Annotated[audit.Record, Depends(_record)]
Limit = Annotated[float | None, Depends(_limit)]
_ERROR = ErrorResponse(status=Status.ERROR, reason_code=ReasonCode.INTERNAL)


def _audited(sink: audit.Sink, subject_key: bytes) -> Any:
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
            caller = getattr(request.state, "caller", None)
            if isinstance(caller, Caller):
                record.subject_hash = audit.subject_hash(
                    caller.identity_provider, caller.subject, subject_key
                )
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
    )


def _executors(
    settings: DataGatewaySettings, sources: dict[str, SourceConfig]
) -> dict[str, Executor]:
    """One executor per connected source; a login without a password stops the start."""
    executors = {}
    for source in sources.values():
        if source.database is None:
            continue
        if settings.env in {"staging", "production"} and source.database.sslmode in {
            "disable",
            "require",
        }:
            raise ValueError(f"source {source.source_id} must verify the database's certificate")
        passwords = {}
        for login in set(source.logins.values()):
            password = settings.login_password(source.source_id, login)
            if password is None:
                raise ValueError(f"no password for login {login} of source {source.source_id}")
            passwords[login] = password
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


def _verified_queries(sources: dict[str, SourceConfig]) -> dict[str, list[Verified]]:
    """Each source's verified queries that pass the validator; the rest are logged and dropped."""
    return {
        source.source_id: load_verified(source.verified_queries, source.catalog(), source.source_id)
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
) -> FastAPI:
    verifier = verifier or _verifier(settings)
    sources = load_sources(settings.sources_file) if sources is None else sources
    executors = _executors(settings, sources) if executors is None else executors
    semantic = _semantic_stores(sources) if semantic is None else semantic
    engines = (
        dict.fromkeys(sources, engine)
        if engine is not None
        else _engines(settings, sources, _engine(settings))
    )
    verified = _verified_queries(sources) if verified is None else verified
    app = FastAPI(
        title=settings.name,
        version=settings.version,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.verifier = verifier
    app.middleware("http")(_authenticate)
    # Added last, so it runs first: a call refused by `_authenticate` is audited too.
    key = settings.audit_subject_key()
    app.middleware("http")(
        _audited(
            audit_sink or _audit_sink(settings),
            # Development without a key: hashes are stable for this process only.
            key.get_secret_value().encode() if key else secrets.token_bytes(32),
        )
    )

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

    def require_tool(who: Caller, operation: str) -> None:
        if f"tools:data_{operation}" not in who.scopes:
            raise _Refused(200, Status.DENIED, ReasonCode.TOOL_FORBIDDEN)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready() -> JSONResponse:
        # Sync: each check connects to a database, so it runs in the thread pool.
        if all(executor.reachable() for executor in executors.values()):
            return JSONResponse({"status": "ok"})
        return JSONResponse({"status": "unavailable"}, status_code=503)

    @app.post("/v1/list_sources")
    def list_sources(who: Who, record: Audit) -> SourceList:
        require_tool(who, "list_sources")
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
    def ask(request: AskRequest, who: Who, record: Audit, limit: Limit) -> Envelope:
        role = permitted(who, "ask", request.source_id, record)
        executor = executors.get(request.source_id)
        if executor is None:
            record.status, record.reason_code = Status.DISABLED, ReasonCode.FEATURE_DISABLED
            return Envelope(
                status=Status.DISABLED,
                reason_code=ReasonCode.FEATURE_DISABLED,
                source_id=request.source_id,
            )
        # One timeout for all of the request's model calls (DG-02.12), within the caller's wait.
        with one_budget(limit):
            envelope = answer(
                request,
                role=role,
                source=sources[request.source_id],
                engine=engines.get(request.source_id),
                executor=executor,
                store=semantic.get(request.source_id),
                record=record,
                verified=verified.get(request.source_id, ()),
            )
        record.status, record.reason_code = envelope.status, envelope.reason_code
        return envelope

    @app.post("/v1/query_metric")
    def query_metric(
        request: QueryMetricRequest, who: Who, record: Audit, limit: Limit
    ) -> Envelope:
        role = permitted(who, "query_metric", request.source_id, record)
        executor, store = executors.get(request.source_id), semantic.get(request.source_id)
        if executor is None or store is None:
            record.status, record.reason_code = Status.DISABLED, ReasonCode.FEATURE_DISABLED
            return Envelope(
                status=Status.DISABLED,
                reason_code=ReasonCode.FEATURE_DISABLED,
                source_id=request.source_id,
            )
        with one_budget(limit):
            envelope = metric(
                request,
                role=role,
                source=sources[request.source_id],
                executor=executor,
                store=store,
                record=record,
                engine=engines.get(request.source_id),
            )
        record.status, record.reason_code = envelope.status, envelope.reason_code
        return envelope

    return app
