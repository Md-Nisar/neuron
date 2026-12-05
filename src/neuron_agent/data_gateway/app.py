# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The gateway's HTTP app (DG-01.03): contract 1.1 operations and health.

A skeleton: no source is configured yet, so `ask` and `search_semantics` are denied for every
source and `list_sources` is empty. Identity (DG-01.05), execution (DG-01.07) and engines
(DG-01.09) fill it in. `query_metric` stays disabled until DG-E02.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway.contract import (
    AskRequest,
    Envelope,
    ErrorResponse,
    QueryMetricRequest,
    ReasonCode,
    SearchSemanticsRequest,
    SemanticSearchResult,
    SourceList,
    Status,
)


def create_app(settings: DataGatewaySettings) -> FastAPI:
    app = FastAPI(
        title=settings.name,
        version=settings.version,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.exception_handler(RequestValidationError)
    async def _refuse(_: Request, __: RequestValidationError) -> JSONResponse:
        # Never echo the input: a question may hold anything the user typed.
        body = ErrorResponse(status=Status.ERROR, reason_code=ReasonCode.INVALID_REQUEST)
        return JSONResponse(body.model_dump(mode="json"), status_code=422)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/list_sources")
    async def list_sources() -> SourceList:
        return SourceList(status=Status.OK)

    @app.post("/v1/search_semantics")
    async def search_semantics(request: SearchSemanticsRequest) -> SemanticSearchResult:
        return SemanticSearchResult(status=Status.DENIED, reason_code=ReasonCode.SOURCE_FORBIDDEN)

    @app.post("/v1/ask")
    async def ask(request: AskRequest) -> Envelope:
        return Envelope(
            status=Status.DENIED,
            reason_code=ReasonCode.SOURCE_FORBIDDEN,
            source_id=request.source_id,
        )

    @app.post("/v1/query_metric")
    async def query_metric(request: QueryMetricRequest) -> Envelope:
        return Envelope(
            status=Status.DISABLED,
            reason_code=ReasonCode.FEATURE_DISABLED,
            source_id=request.source_id,
        )

    return app
