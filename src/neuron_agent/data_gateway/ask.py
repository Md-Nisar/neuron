# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""`ask`: a question in, an envelope out (ADR 0016 decisions 3, 4, 6, 7; DG-01.09, #686).

1. The engine proposes SQL with its terms and named values, or refuses with a code.
2. The value check looks each named value up under the caller's role (`valuecheck.py`).
3. The validator checks the SQL; the executor runs it read-only under the caller's role.
4. The envelope keeps only typed data and certified references; the answer is `exploratory`.

Every step fills the call's audit record. Nothing the engine writes reaches the caller except
through the envelope's rules (`envelope.py`).
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

import structlog

from neuron_agent.data_gateway import envelope, valuecheck
from neuron_agent.data_gateway.audit import Record, sql_hash
from neuron_agent.data_gateway.contract import AskRequest, Envelope, ReasonCode, Status
from neuron_agent.data_gateway.engine import Context, Engine, Refusal
from neuron_agent.data_gateway.executor import (
    ExecutionFailed,
    ExecutionTimeout,
    Executor,
    Rows,
)
from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.sources import SourceConfig
from neuron_agent.data_gateway.validator import validate

log = structlog.get_logger(__name__)

_REFUSAL_STATUS = {
    ReasonCode.AMBIGUOUS_TERM: Status.NEEDS_CLARIFICATION,
    ReasonCode.INTERNAL: Status.ERROR,
}


def ask(
    request: AskRequest,
    *,
    role: str,
    source: SourceConfig,
    engine: Engine,
    executor: Executor,
    store: SemanticStore | None,
    record: Record,
) -> Envelope:
    started = time.monotonic()
    catalog = source.catalog()
    terms = store.terms() if store is not None else ()
    by_id = {term.id: term for term in terms}
    engine_info = (engine.name, engine.version)
    record.engine, record.engine_version = engine_info

    def refused(status: Status, reason: ReasonCode, clarify: tuple[str, ...] = ()) -> Envelope:
        return envelope.refusal(
            status,
            reason,
            query_id=record.query_id,
            source_id=source.source_id,
            clarify=clarify,
            terms=by_id,
            engine=engine_info,
        )

    def read(tables: tuple[str, ...]) -> None:
        """Every table a statement of this call read, lookups included, goes in the audit."""
        record.tables += tuple(t for t in tables if t not in record.tables)

    def run(sql: str, limit: int) -> Rows | None:
        """A value-check lookup: validated and run like any statement, or inconclusive."""
        verdict = validate(sql, catalog, max_rows=limit, source_id=source.source_id)
        if verdict.statement is None:
            return None
        read(verdict.tables)
        try:
            return executor.run(verdict.statement, role=role, max_rows=limit)
        except ExecutionFailed:
            return None

    context = Context(source.source_id, catalog, terms, role, datetime.now(UTC).date())
    try:
        decision = engine.propose(request.question, context)
    except Exception as exc:  # noqa: BLE001 - a failed model call is an error, never a crash
        log.warning("data_gateway_engine_failed", error=type(exc).__name__)  # a message may echo
        decision = Refusal(ReasonCode.INTERNAL)
    if isinstance(decision, Refusal):
        status = _REFUSAL_STATUS.get(decision.reason, Status.NO_ANSWER)
        return refused(status, decision.reason, decision.clarify)

    try:
        outcome = valuecheck.check(decision.values, catalog, source.value_scope, run)
    except Exception as exc:  # noqa: BLE001 - e.g. an unhashable scope value: fail closed
        log.warning("data_gateway_value_check_failed", error=type(exc).__name__)
        return refused(Status.ERROR, ReasonCode.INTERNAL)
    if outcome is not valuecheck.Outcome.FOUND:
        return refused(Status.NO_ANSWER, ReasonCode(outcome.value))

    verdict = validate(decision.sql, catalog, max_rows=request.max_rows, source_id=source.source_id)
    if verdict.statement is None:
        record.rejection = verdict.reason
        return refused(Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED)
    record.sql_sha256 = sql_hash(verdict.statement.sql)
    read(verdict.tables)
    try:
        rows = executor.run(verdict.statement, role=role, max_rows=request.max_rows)
    except ExecutionTimeout:
        return refused(Status.ERROR, ReasonCode.TIMEOUT)
    except ExecutionFailed:
        return refused(Status.ERROR, ReasonCode.INTERNAL)
    answer = envelope.answer(
        query_id=record.query_id,
        source_id=source.source_id,
        origin=envelope.Origin.ENGINE,
        verdict=verdict,
        rows=rows,
        max_rows=request.max_rows,
        refs=decision.refs,
        terms=by_id,
        catalog=catalog,
        executed_as=role,
        engine=engine_info,
        timing_ms=int((time.monotonic() - started) * 1000),
    )
    record.row_count = answer.result.row_count if answer.result else None
    return answer
