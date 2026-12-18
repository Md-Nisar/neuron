# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""`query_metric`: a certified metric in, an envelope out (ADR 0016 decisions 6 and 7; DG-02.01,
#758).

1. The compiler writes SQL from the source's Ossie model and the request (`metrics.py`); a term
   the model does not certify is refused, and clarification offers only certified terms of the
   same kind, found by search or, for a dataset's name, among that dataset's fields; never the
   request's own text.
2. The validator checks that SQL like any other; each string it compares with a category column
   is looked up exactly under the caller's role; the executor runs it read-only under that role,
   so row-level security scopes a metric as it scopes `ask`.
3. The answer is `certified`: no model wrote any of it. With the user's own message and an
   engine, the engine is first asked whether that message needs asking back or is out of scope
   (DG-02.08); it can only refuse, never shape the metric.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

import structlog

from neuron_agent.data_gateway import envelope, valuecheck
from neuron_agent.data_gateway.ask import on_users_words
from neuron_agent.data_gateway.audit import Record, sql_hash
from neuron_agent.data_gateway.contract import Envelope, QueryMetricRequest, ReasonCode, Status
from neuron_agent.data_gateway.engine import Context, Engine
from neuron_agent.data_gateway.executor import (
    ExecutionBusy,
    ExecutionFailed,
    ExecutionTimeout,
    Executor,
    Rows,
)
from neuron_agent.data_gateway.metrics import Refused, compile_metric
from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.sources import SourceConfig
from neuron_agent.data_gateway.validator import validate

log = structlog.get_logger(__name__)

ADAPTER, VERSION = "metric_compiler", "1"  # the engine name a metric is audited and shown as

_KIND = {ReasonCode.AMBIGUOUS_METRIC: "metric", ReasonCode.AMBIGUOUS_TERM: "dimension"}


def query_metric(
    request: QueryMetricRequest,
    *,
    role: str,
    source: SourceConfig,
    executor: Executor,
    store: SemanticStore,
    record: Record,
    engine: Engine | None = None,
) -> Envelope:
    started = time.monotonic()
    catalog = source.catalog()
    terms, model = store.current()  # one version of both
    by_id = {term.id: term for term in terms}
    record.engine, record.engine_version = ADAPTER, VERSION

    def refused(
        status: Status,
        reason: ReasonCode,
        clarify: tuple[str, ...] = (),
        by: tuple[str, str] = (ADAPTER, VERSION),
    ) -> Envelope:
        return envelope.refusal(
            status,
            reason,
            query_id=record.query_id,
            source_id=source.source_id,
            clarify=clarify,
            terms=by_id,
            engine=by,
        )

    record.passages_found = request.passages_found
    if engine is not None and request.user_message is not None:
        context = Context(source.source_id, catalog, terms, role, datetime.now(UTC).date())
        first = on_users_words(
            request.user_message,
            engine,
            context,
            passages_found=request.passages_found,
            subject=record.subject_hash,
        )
        if first is not None:
            record.engine, record.engine_version = engine.name, engine.version  # who refused
            record.users_words = True
            return refused(*first, by=(engine.name, engine.version))

    compiled = compile_metric(request, model)
    if isinstance(compiled, Refused):
        kind = _KIND.get(compiled.reason)
        options: tuple[str, ...] = ()
        if compiled.unknown is not None and kind is not None:
            found = store.search(compiled.unknown.replace(".", " "), envelope.MAX_CLARIFY_OPTIONS)
            options = tuple(t.id for t in found if t.kind == kind)
            if not options:  # a dataset's name where one of its fields is needed (`products`)
                prefix = f"{compiled.unknown}."
                options = tuple(t.id for t in terms if t.kind == kind and t.id.startswith(prefix))
        return refused(compiled.status, compiled.reason, options)

    def run(sql: str, limit: int) -> Rows | None:
        """A value-check lookup: validated and run like any statement, or inconclusive."""
        verdict = validate(sql, catalog, max_rows=limit, source_id=source.source_id)
        if verdict.statement is None:
            return None
        record.tables += tuple(t for t in verdict.tables if t not in record.tables)
        try:
            return executor.run(verdict.statement, role=role, max_rows=limit)
        except ExecutionBusy:
            raise  # never inconclusive: the call fails below (DG-04)
        except ExecutionFailed:
            return None

    verdict = validate(compiled.sql, catalog, max_rows=request.limit, source_id=source.source_id)
    if verdict.statement is None or verdict.sql is None:
        record.rejection = verdict.reason
        return refused(Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED)
    try:
        literal = valuecheck.check_literals(verdict.sql, catalog, run)
    except ExecutionBusy:
        log.warning("data_gateway_connections_busy")
        return refused(Status.ERROR, ReasonCode.TIMEOUT)
    except Exception as exc:  # noqa: BLE001 - as in `ask`: fail closed
        log.warning("data_gateway_value_check_failed", error=type(exc).__name__)
        return refused(Status.ERROR, ReasonCode.INTERNAL)
    if literal is not valuecheck.Outcome.FOUND:
        return refused(Status.NO_ANSWER, ReasonCode(literal.value))
    record.sql_sha256 = sql_hash(verdict.statement.sql)
    record.tables += tuple(t for t in verdict.tables if t not in record.tables)
    try:
        rows = executor.run(verdict.statement, role=role, max_rows=request.limit)
    except ExecutionTimeout:
        return refused(Status.ERROR, ReasonCode.TIMEOUT)
    except ExecutionFailed:
        return refused(Status.ERROR, ReasonCode.INTERNAL)
    answer = envelope.answer(
        query_id=record.query_id,
        source_id=source.source_id,
        origin=envelope.Origin.METRIC,
        verdict=verdict,
        rows=rows,
        max_rows=request.limit,
        refs=compiled.refs,
        terms=by_id,
        catalog=catalog,
        executed_as=role,
        engine=(ADAPTER, VERSION),
        timing_ms=int((time.monotonic() - started) * 1000),
    )
    record.row_count = answer.result.row_count if answer.result else None
    return answer
