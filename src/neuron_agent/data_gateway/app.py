# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The gateway's HTTP app: contract 1.1 operations and health (DG-01.03, DG-01.05).

Every `/v1` call needs Neuron's service token and a valid identity assertion (`auth.py`); the
tool scope for the operation; `data:source.<id>`; and exactly one mapped data role. Unknown and
forbidden sources get the same answer. `search_semantics` serves a source's certified terms
(DG-01.08). Engines come later (DG-01.09), so a permitted `ask` is `disabled` for now, as
`query_metric` is until DG-E02.
"""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway.auth import Caller, JwksKeys, Unauthenticated, Verifier
from neuron_agent.data_gateway.contract import (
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
from neuron_agent.data_gateway.executor import Executor
from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.sources import SourceConfig, can_use, load_sources, mapped_role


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


Who = Annotated[Caller, Depends(_caller)]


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


def _semantic_stores(sources: dict[str, SourceConfig]) -> dict[str, SemanticStore]:
    """One store per source with a model; an invalid model at start stops the start."""
    return {
        source.source_id: SemanticStore(source.semantic_model, frozenset(source.tables))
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
) -> FastAPI:
    verifier = verifier or _verifier(settings)
    sources = load_sources(settings.sources_file) if sources is None else sources
    executors = _executors(settings, sources) if executors is None else executors
    semantic = _semantic_stores(sources) if semantic is None else semantic
    app = FastAPI(
        title=settings.name,
        version=settings.version,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.verifier = verifier
    app.middleware("http")(_authenticate)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, __: RequestValidationError) -> JSONResponse:
        # Never echo the input: a question may hold anything the user typed.
        body = ErrorResponse(status=Status.ERROR, reason_code=ReasonCode.INVALID_REQUEST)
        return JSONResponse(body.model_dump(mode="json"), status_code=422)

    @app.exception_handler(_Refused)
    async def _refused(_: Request, exc: _Refused) -> JSONResponse:
        body = ErrorResponse(status=exc.status, reason_code=exc.reason)
        return JSONResponse(body.model_dump(mode="json"), status_code=exc.status_code)

    def permitted(who: Caller, operation: str, source_id: str) -> str:
        """The data role `who` runs as on `source_id`, or a refusal."""
        require_tool(who, operation)
        source = sources.get(source_id)
        if source is None or not can_use(who.scopes, source):
            raise _Refused(200, Status.DENIED, ReasonCode.SOURCE_FORBIDDEN)
        role = mapped_role(who.scopes, source)
        if role is None:
            raise _Refused(200, Status.DENIED, ReasonCode.NO_DATA_ROLE)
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
    def list_sources(who: Who) -> SourceList:
        require_tool(who, "list_sources")
        usable = [
            Source(
                source_id=s.source_id,
                title=s.title,
                description=s.description,
                capabilities=["ask"],
            )
            for s in sources.values()
            if can_use(who.scopes, s) and mapped_role(who.scopes, s) is not None
        ]
        return SourceList(status=Status.OK, sources=usable)

    @app.post("/v1/search_semantics")
    def search_semantics(request: SearchSemanticsRequest, who: Who) -> SemanticSearchResult:
        permitted(who, "search_semantics", request.source_id)
        store = semantic.get(request.source_id)
        if store is None:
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
        return SemanticSearchResult(status=Status.OK, terms=terms)

    @app.post("/v1/ask")
    def ask(request: AskRequest, who: Who) -> Envelope:
        permitted(who, "ask", request.source_id)
        return Envelope(
            status=Status.DISABLED,
            reason_code=ReasonCode.FEATURE_DISABLED,
            source_id=request.source_id,
        )

    @app.post("/v1/query_metric")
    def query_metric(request: QueryMetricRequest, who: Who) -> Envelope:
        permitted(who, "query_metric", request.source_id)
        return Envelope(
            status=Status.DISABLED,
            reason_code=ReasonCode.FEATURE_DISABLED,
            source_id=request.source_id,
        )

    return app
