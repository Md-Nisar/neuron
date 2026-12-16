# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""`ask`: a question in, an envelope out (ADR 0016 decisions 3, 4, 6, 7; DG-01.09, #686).

0. A question matching a verified query runs its approved SQL, and the answer is `certified`.
1. Otherwise the engine proposes SQL with its terms and named values, or refuses with a code.
2. The value check looks each named value up under the caller's role (`valuecheck.py`). Engine
   T4's writer (Auto Ontology) then writes the SQL in place of the proposal's (DG-03.02).
   Because that writer sees rows outside the caller's scope, every string literal of its SQL is
   then checked as well (C7, DG-03.03), failing closed.
3. The validator checks the SQL; each string it compares with a category column is looked up
   exactly under the caller's role (DG-01.18); the executor runs it read-only under that role.
4. The envelope keeps only typed data and certified references; the answer is `exploratory`.
5. When the validator refuses the engine's statement for a mistake, or PostgreSQL refuses it
   while planning, the engine gets one more try, told why in a fixed sentence (DG-02.22). Its
   new proposal goes through steps 2 to 4 again, inside the request's one deadline.

Every step fills the call's audit record. Nothing the engine writes reaches the caller except
through the envelope's rules (`envelope.py`).
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
from datetime import UTC, datetime

import sqlglot
import structlog
from sqlglot import exp

from neuron_agent.data_gateway import envelope, valuecheck
from neuron_agent.data_gateway.audit import Record, sql_hash
from neuron_agent.data_gateway.contract import AskRequest, Envelope, ReasonCode, Status
from neuron_agent.data_gateway.engine import (
    T4,
    Context,
    Engine,
    EngineTimeout,
    Proposal,
    Refusal,
    Repairs,
    abandon_budget,
)
from neuron_agent.data_gateway.executor import (
    ExecutionBusy,
    ExecutionFailed,
    ExecutionTimeout,
    Executor,
    Rows,
    planning_error,
)
from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.sources import SourceConfig
from neuron_agent.data_gateway.validator import (
    DIALECT,
    MAX_TABLES,
    Catalog,
    PiiPolicy,
    Rejection,
    Verdict,
    validate,
)
from neuron_agent.data_gateway.verified import Verified, match

log = structlog.get_logger(__name__)

# Proposals running beside the check on the user's words, across all requests (DG-02.13).
MAX_PROPOSALS_BESIDE = 8
_BESIDE_SLOTS = threading.BoundedSemaphore(MAX_PROPOSALS_BESIDE)
_BESIDE_POOL = ThreadPoolExecutor(MAX_PROPOSALS_BESIDE, thread_name_prefix="data-gateway-propose")
VERIFIED_ADAPTER = "verified_query"  # the engine name a verified query is audited and shown as

# What the user's own words may decide on their own (DG-02.08).
_ON_USERS_WORDS = (ReasonCode.AMBIGUOUS_TERM, ReasonCode.OUT_OF_SCOPE)
# ... and once the run found passages that may define the user's terms (DG-02.10).
_ON_DOCUMENTS = (ReasonCode.OUT_OF_SCOPE,)
_REFUSAL_STATUS = {
    ReasonCode.AMBIGUOUS_TERM: Status.NEEDS_CLARIFICATION,
    ReasonCode.INTERNAL: Status.ERROR,
}


Verdict_ = tuple[Status, ReasonCode, tuple[str, ...]] | None

_NOT_IN_SCHEMA = "it names a table or column that is not in the schema above, or is ambiguous"
# The validator's codes for a mistake the engine may correct, and what it is told (DG-02.22).
# A table or column the schema sent does not list is told alike, whether it exists or not, so
# the second try tells the caller nothing more about the catalog. Codes for what no question
# needs (a write, more than one statement, a system schema) get no second try.
_MISTAKES = {
    Rejection.PARSE: "it is not valid PostgreSQL 16",
    Rejection.RECURSIVE_CTE: "it uses a recursive WITH clause, which is not allowed",
    Rejection.FUNCTION_NOT_ALLOWED: "it calls a function that is not allowed",
    Rejection.CAST_NOT_ALLOWED: "it casts to a type that is not allowed",
    Rejection.TOO_MANY_TABLES: f"it reads more than {MAX_TABLES} tables",
    Rejection.TABLE_FUNCTION: "it reads from a function as if it were a table",
    Rejection.UNKNOWN_IDENTIFIER: _NOT_IN_SCHEMA,
    Rejection.FREE_TEXT_COLUMN: _NOT_IN_SCHEMA,  # such a column is never in the schema sent
    Rejection.FORBIDDEN_TABLE: _NOT_IN_SCHEMA,  # nor a table outside the source's catalog
    Rejection.PII_COLUMN: _NOT_IN_SCHEMA,  # under `deny`; under `mask`, `_COUNTED_ONLY`
    Rejection.WHOLE_ROW: "it selects or compares whole rows: name the columns instead",
}
_COUNTED_ONLY = "it uses a column marked personal data other than to count it"
# The validator's detail names the column, table, function or type it refused. Only a plain
# name that the engine's own SQL holds as an identifier is told back, so the sentence carries
# the engine's words and nothing the database or the catalog adds.
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_$]{0,62}(?:\.[A-Za-z_][A-Za-z0-9_$]{0,62}){0,2}")
_TYPE = re.compile(r"[A-Za-z][A-Za-z0-9_ ]{0,40}")
# sqlglot's words for a column it could not resolve: the name is the engine's own.
# An ambiguous column is told in the same words as a missing one: a hidden column in two of the
# joined tables would otherwise be confirmed by its ambiguity.
_UNRESOLVED = re.compile(
    r"Column '([^']{1,63})' could not be resolved|Unknown column: (\S{1,63})"
    r"|Ambiguous column '([^']{1,63})'|Ambiguous column: (\S{1,63})"
)
_COLUMN_SENT = "the column `{}` is not in the schema above, or is ambiguous"


def _written(sql: str, kind: type[exp.Expr]) -> frozenset[str]:
    """The names the engine wrote as identifiers of one kind (column, table, function or type),
    lowercased, parsed before anything is expanded. A name in a comment or a literal, one that
    only `*` stands for, or one written as another kind (`CAST(1 AS text)` for a column `text`)
    is not among them."""
    try:
        statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except Exception:  # noqa: BLE001 - any surprise from the parser names nothing
        return frozenset()
    if kind is exp.Column and any(
        not isinstance(star.parent, exp.Count) for s in statements for star in s.find_all(exp.Star)
    ):
        return frozenset()  # `*` may stand for a hidden column of the very name written
    names: set[str] = set()
    for node in (n for statement in statements for n in statement.find_all(kind)):
        if isinstance(node, exp.Func):  # as PostgreSQL spells it, not sqlglot's own name
            names.add(node.sql(dialect=DIALECT).split("(", 1)[0])
        elif isinstance(node, exp.DataType):
            names.add(node.sql(dialect=DIALECT))
        else:
            names.update((node.name, node.sql(dialect=DIALECT)))
    return frozenset(name.lower() for name in names)


def _named(
    name: str, sql: str, kind: type[exp.Expr], pattern: re.Pattern[str] = _NAME
) -> str | None:
    """`name` when it is a plain name the engine's SQL holds as an identifier of `kind`."""
    if not pattern.fullmatch(name) or name.lower() not in _written(sql, kind):
        return None
    return name


def _mistake(verdict: Verdict, catalog: Catalog, sql: str) -> str | None:
    """What the engine is told of a statement the validator refused, or None: no second try.
    A column the schema left out (personal under `deny`, or free text) is told in the very
    words of one that does not exist."""
    reason, detail = verdict.reason, verdict.detail
    if reason is None or reason not in _MISTAKES:
        return None
    if reason is Rejection.PII_COLUMN and catalog.pii is PiiPolicy.MASK:
        return _COUNTED_ONLY  # the schema sent lists the column, marked so
    if reason is Rejection.UNKNOWN_IDENTIFIER and (found := _UNRESOLVED.search(detail)):
        detail = next(group for group in found.groups() if group)
    if reason in (Rejection.UNKNOWN_IDENTIFIER, Rejection.FREE_TEXT_COLUMN, Rejection.PII_COLUMN):
        if (name := _named(detail, sql, exp.Column)) is not None:
            return _COLUMN_SENT.format(name)
    if reason is Rejection.FORBIDDEN_TABLE and (name := _named(detail, sql, exp.Table)) is not None:
        return f"the table `{name}` is not in the schema above"
    if reason is Rejection.FUNCTION_NOT_ALLOWED:
        if detail == "regexp_like":  # what `~`, `SIMILAR TO` and `regexp_*` parse to
            return "it matches a regular expression, which is not allowed"
        if (name := _named(detail, sql, exp.Func)) is not None:
            return f"it calls `{name}`, which is not allowed"
    if (
        reason is Rejection.CAST_NOT_ALLOWED
        and (name := _named(detail, sql, exp.DataType, _TYPE)) is not None
    ):
        return f"it casts to `{name}`, which is not allowed"
    return _MISTAKES[reason]


# What the engine is told of a statement PostgreSQL refused while planning, by condition: a
# fixed sentence, never the database's message. Any other condition is told by its name.
_PLANNING = {
    "UndefinedFunction": "a function or operator it uses does not exist for the types it is "
    "given: check each column's type in the schema above and cast where needed",
    "CannotCoerce": "it casts a value to a type that value cannot be cast to: check each "
    "column's type in the schema above",
    "DatatypeMismatch": "it compares or combines values of different types: check each "
    "column's type in the schema above",
    "GroupingError": "a column it selects must be in GROUP BY or inside an aggregate",
    "AmbiguousColumn": "a column name it uses is in more than one table: qualify it",
    "UndefinedColumn": _NOT_IN_SCHEMA,
    "UndefinedTable": _NOT_IN_SCHEMA,
    "SyntaxError": "it is not valid PostgreSQL 16",
}


@dataclass(frozen=True)
class _NotRun:
    """A statement that was not run: the reply without a second try, and, when the engine may
    try again, what it is told and the code the audit keeps."""

    reply: Envelope
    problem: str | None = None
    code: str | None = None


# The check's verdicts, kept a while so one user message is put to the model once (DG-02): the
# agent's tools ask it again for each `query_metric` and `ask` of the same turn.
VERDICT_TTL_SECONDS = 300.0
VERDICT_CACHE_SIZE = 1024


class VerdictCache:
    """A small time-bounded LRU of the check's verdicts, shared by the server's threads.

    A key holds the caller's subject hash, a digest of their message and everything else the
    verdict depends on: source, role, date, the terms object of the store's current version,
    engine and version, and `passages_found`. Only codes are kept; an error is never kept, so
    a failed call is tried again.
    """

    def __init__(
        self,
        ttl_seconds: float = VERDICT_TTL_SECONDS,
        size: int = VERDICT_CACHE_SIZE,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._size = size
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[Hashable, tuple[float, Verdict_]] = OrderedDict()

    def get(self, key: Hashable) -> tuple[bool, Verdict_]:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or self._clock() - entry[0] >= self._ttl:
                self._entries.pop(key, None)
                return False, None
            self._entries.move_to_end(key)
            return True, entry[1]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def put(self, key: Hashable, verdict: Verdict_) -> None:
        with self._lock:
            self._entries[key] = (self._clock(), verdict)
            self._entries.move_to_end(key)
            while len(self._entries) > self._size:
                self._entries.popitem(last=False)


VERDICTS = VerdictCache()


def on_users_words(
    user_message: str,
    engine: Engine,
    context: Context,
    *,
    passages_found: bool = False,
    subject: str | None = None,
    cache: VerdictCache | None = VERDICTS,
) -> Verdict_:
    """`_on_users_words`, kept per caller in `cache` when the caller's `subject` is known."""
    if subject is None or cache is None:
        return _on_users_words(user_message, engine, context, passages_found=passages_found)
    key = (
        subject,
        hashlib.sha256(user_message.encode("utf-8")).digest(),
        context.source_id,
        context.role,
        context.today,
        context.terms,
        engine.name,
        engine.version,
        passages_found,
    )
    hit, verdict = cache.get(key)
    if hit:
        return verdict
    verdict = _on_users_words(user_message, engine, context, passages_found=passages_found)
    if verdict is None or verdict[0] is not Status.ERROR:
        cache.put(key, verdict)
    return verdict


def _on_users_words(
    user_message: str, engine: Engine, context: Context, *, passages_found: bool = False
) -> Verdict_:
    """The refusal the engine gives the user's own message alone, as if they had asked it
    (DG-02.08), so a vague or out-of-scope question the model made precise, or turned into a
    metric, is still asked back or refused. Only `ambiguous_term` and `out_of_scope` count:
    `not_in_data` may be a term the user's documents define. When the run found passages in the
    user's documents, only `out_of_scope` counts, for the same reason (DG-02.10). It only adds a
    refusal, and the SQL of an answer is never used. A failed or unreadable call is an error,
    never a skipped check (DG-02.12): otherwise a slow or rate-limited model provider would turn
    the check off."""
    try:
        first = engine.propose(user_message, context)
    except EngineTimeout:
        log.warning("data_gateway_engine_failed", error="EngineTimeout")
        return Status.ERROR, ReasonCode.TIMEOUT, ()
    except Exception as exc:  # noqa: BLE001 - a failed model call fails closed
        log.warning("data_gateway_engine_failed", error=type(exc).__name__)
        return Status.ERROR, ReasonCode.INTERNAL, ()
    if isinstance(first, Refusal) and first.reason == ReasonCode.INTERNAL:  # an unreadable reply
        return Status.ERROR, ReasonCode.INTERNAL, ()
    counted = _ON_DOCUMENTS if passages_found else _ON_USERS_WORDS
    if isinstance(first, Refusal) and first.reason in counted:
        return _REFUSAL_STATUS.get(first.reason, Status.NO_ANSWER), first.reason, first.clarify
    return None


def ask(
    request: AskRequest,
    *,
    role: str,
    source: SourceConfig,
    engine: Engine | None,
    executor: Executor,
    store: SemanticStore | None,
    record: Record,
    verified: Sequence[Verified] = (),
) -> Envelope:
    started = time.monotonic()
    catalog = source.catalog()
    terms = store.terms() if store is not None else ()
    by_id = {term.id: term for term in terms}

    def refused(status: Status, reason: ReasonCode, clarify: tuple[str, ...] = ()) -> Envelope:
        return envelope.refusal(
            status,
            reason,
            query_id=record.query_id,
            source_id=source.source_id,
            clarify=clarify,
            terms=by_id,
            engine=_engine(record),
        )

    def read(tables: tuple[str, ...]) -> None:
        """Every table a statement of this call read, lookups included, goes in the audit."""
        record.tables += tuple(t for t in tables if t not in record.tables)

    def answered(
        verdict: Verdict, refs: Sequence[str], origin: envelope.Origin, written: str = ""
    ) -> Envelope | _NotRun:
        """The rows of a validated statement; `written` is the engine's SQL, if it wrote it."""
        if verdict.statement is None:
            record.rejection = verdict.reason
            reply = refused(Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED)
            if (problem := _mistake(verdict, catalog, written)) is None:
                return _NotRun(reply)
            return _NotRun(reply, problem, f"validator:{verdict.reason}")
        record.sql_sha256 = sql_hash(verdict.statement.sql)
        read(verdict.tables)
        try:
            rows = executor.run(verdict.statement, role=role, max_rows=request.max_rows)
        except ExecutionTimeout:
            return refused(Status.ERROR, ReasonCode.TIMEOUT)
        except ExecutionFailed as exc:
            reply = refused(Status.ERROR, ReasonCode.INTERNAL)
            if (condition := planning_error(exc)) is None:
                return _NotRun(reply)
            problem = _PLANNING.get(condition, f"PostgreSQL refused it: {condition}")
            return _NotRun(reply, problem, f"postgres:{condition}")
        answer = envelope.answer(
            query_id=record.query_id,
            source_id=source.source_id,
            origin=origin,
            verdict=verdict,
            rows=rows,
            max_rows=request.max_rows,
            refs=refs,
            terms=by_id,
            catalog=catalog,
            executed_as=role,
            engine=_engine(record),
            timing_ms=int((time.monotonic() - started) * 1000),
        )
        record.row_count = answer.result.row_count if answer.result else None
        return answer

    context = Context(source.source_id, catalog, terms, role, datetime.now(UTC).date())
    record.passages_found = request.passages_found
    found = match(request.question, verified)
    bound = None
    if found is not None:
        query, values = found
        # None when a value did not fit its type: the engine may answer
        bound = query.bind(values, catalog, max_rows=request.max_rows, source_id=source.source_id)
    proposal: Future[Proposal | Refusal] | None = None
    if engine is not None and request.user_message not in (None, request.question):
        # DG-02.08: decided first on the user's own words, before any verified query or SQL.
        record.engine, record.engine_version = engine.name, engine.version
        if bound is None:
            proposal = _beside(engine, request.question, context)
        first = on_users_words(
            str(request.user_message),
            engine,
            context,
            passages_found=request.passages_found,
            subject=record.subject_hash,
        )
        if first is not None:
            record.users_words = True
            if proposal is not None:
                abandon_budget()  # the proposal's answer is never read: no retry for it
            return refused(*first)

    if found is not None and bound is not None:
        query, _ = found
        record.engine, record.engine_version = VERIFIED_ADAPTER, query.query.id
        verified_reply = answered(bound, query.query.terms, envelope.Origin.VERIFIED_QUERY)
        return verified_reply.reply if isinstance(verified_reply, _NotRun) else verified_reply

    if engine is None:
        return Envelope(
            status=Status.DISABLED,
            reason_code=ReasonCode.FEATURE_DISABLED,
            source_id=source.source_id,
        )
    record.engine, record.engine_version = engine.name, engine.version

    def run(sql: str, limit: int) -> Rows | None:
        """A value-check lookup: validated and run like any statement, or inconclusive."""
        verdict = validate(sql, catalog, max_rows=limit, source_id=source.source_id)
        if verdict.statement is None:
            return None
        read(verdict.tables)
        try:
            return executor.run(verdict.statement, role=role, max_rows=limit)
        except ExecutionBusy:
            raise  # never inconclusive: the call fails below (DG-04)
        except ExecutionFailed:
            return None

    def through(decision: Proposal) -> Envelope | _NotRun:
        """Steps 2 to 4 for one proposal: its values, its statement, its rows."""
        try:
            outcome = valuecheck.check(decision.values, catalog, source.value_scope, run)
        except ExecutionBusy:
            log.warning("data_gateway_connections_busy")
            return refused(Status.ERROR, ReasonCode.TIMEOUT)
        except Exception as exc:  # noqa: BLE001 - e.g. an unhashable scope value: fail closed
            log.warning("data_gateway_value_check_failed", error=type(exc).__name__)
            return refused(Status.ERROR, ReasonCode.INTERNAL)
        if outcome is not valuecheck.Outcome.FOUND:
            return refused(Status.NO_ANSWER, ReasonCode(outcome.value))
        sql = decision.sql
        if isinstance(engine, T4):
            try:
                written = engine.write(request.question, context)
            except Exception as exc:  # noqa: BLE001 - a failed writer is an error, never a refusal
                log.warning("data_gateway_writer_failed", error=type(exc).__name__)
                return refused(Status.ERROR, ReasonCode.INTERNAL)
            if written is None:
                return refused(Status.NO_ANSWER, ReasonCode.NOT_IN_DATA)
            sql = written
        verdict = validate(sql, catalog, max_rows=request.max_rows, source_id=source.source_id)
        if verdict.sql is not None and getattr(engine, "sees_rows", False):
            # C7: names it wrote are replaced before anything is checked, shown or run.
            try:
                neutral = valuecheck.neutral_names(verdict.sql, catalog)
            except Exception as exc:  # noqa: BLE001 - fail closed
                log.warning("data_gateway_value_check_failed", error=type(exc).__name__)
                return refused(Status.ERROR, ReasonCode.INTERNAL)
            verdict = validate(
                neutral, catalog, max_rows=request.max_rows, source_id=source.source_id
            )
        if verdict.sql is not None:
            try:
                literal = valuecheck.check_literals(verdict.sql, catalog, run)
                if literal is valuecheck.Outcome.FOUND and getattr(engine, "sees_rows", False):
                    literal = valuecheck.check_every_literal(verdict.sql, catalog, run)  # C7
            except ExecutionBusy:
                log.warning("data_gateway_connections_busy")
                return refused(Status.ERROR, ReasonCode.TIMEOUT)
            except Exception as exc:  # noqa: BLE001 - as the value check: fail closed
                log.warning("data_gateway_value_check_failed", error=type(exc).__name__)
                return refused(Status.ERROR, ReasonCode.INTERNAL)
            if literal is not valuecheck.Outcome.FOUND:
                return refused(Status.NO_ANSWER, ReasonCode(literal.value))
        return answered(verdict, decision.refs, envelope.Origin.ENGINE, sql)

    try:
        decision = (
            proposal.result() if proposal is not None else engine.propose(request.question, context)
        )
    except EngineTimeout:
        log.warning("data_gateway_engine_failed", error="EngineTimeout")
        return refused(Status.ERROR, ReasonCode.TIMEOUT)
    except Exception as exc:  # noqa: BLE001 - a failed model call is an error, never a crash
        log.warning("data_gateway_engine_failed", error=type(exc).__name__)  # a message may echo
        decision = Refusal(ReasonCode.INTERNAL)
    if isinstance(decision, Refusal):
        status = _REFUSAL_STATUS.get(decision.reason, Status.NO_ANSWER)
        return refused(status, decision.reason, decision.clarify)
    tried = through(decision)
    if isinstance(tried, Envelope):
        return tried
    # An engine that sees rows (T4) never gets a second try: its SQL is not the proposal's.
    if (
        tried.problem is None
        or not isinstance(engine, Repairs)
        or getattr(engine, "sees_rows", False)
    ):
        return tried.reply
    try:
        again = engine.repair(request.question, context, decision.sql, tried.problem)
    except EngineTimeout:
        log.warning("data_gateway_repair_failed", error="EngineTimeout")
        return refused(Status.ERROR, ReasonCode.TIMEOUT)
    except Exception as exc:  # noqa: BLE001 - a failed second try keeps the tried reply
        log.warning("data_gateway_repair_failed", error=type(exc).__name__)
        return tried.reply
    if isinstance(again, Refusal) and again.reason == ReasonCode.INTERNAL:
        return tried.reply
    record.repaired_after, record.rejection = tried.code, None
    if isinstance(again, Refusal):
        status = _REFUSAL_STATUS.get(again.reason, Status.NO_ANSWER)
        return refused(status, again.reason, again.clarify)
    second = through(again)
    return second.reply if isinstance(second, _NotRun) else second


def _engine(record: Record) -> tuple[str, str] | None:
    if record.engine is None or record.engine_version is None:
        return None
    return record.engine, record.engine_version


def _beside(engine: Engine, question: str, context: Context) -> Future[Proposal | Refusal] | None:
    """The proposal, started beside the check on the user's own words so that the two model calls
    take about the time of one (DG-02.13): a model that reasons before it answers took 8 to 30 s
    a call, and two in turn outlasted the agent's wait. It runs in a copy of the request's
    context, so it shares the request's one deadline. The check still decides first: when it
    refuses, the proposal is never read, and its call runs on until it ends or the deadline does.
    At most `MAX_PROPOSALS_BESIDE` run at once, so refused questions cannot pile up threads; past
    that, or when no thread can start, None, and the proposal waits for the check, as before."""
    if not _BESIDE_SLOTS.acquire(blocking=False):
        return None
    try:
        future = _BESIDE_POOL.submit(copy_context().run, engine.propose, question, context)
    except RuntimeError:  # no thread could be started: in turn, as before
        _BESIDE_SLOTS.release()
        return None
    future.add_done_callback(lambda _: _BESIDE_SLOTS.release())
    return future
