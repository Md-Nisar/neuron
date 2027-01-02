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
   exactly under the caller's role (DG-01.18), after taking the stored spelling where the
   operator allows it (DG-05.16); the executor runs it read-only under that role.
4. The envelope keeps only typed data and certified references; the answer is `exploratory`.

Every step fills the call's audit record. Nothing the engine writes reaches the caller except
through the envelope's rules (`envelope.py`).
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import replace
from datetime import UTC, datetime

import structlog

from neuron_agent.data_gateway import envelope, valuecheck
from neuron_agent.data_gateway.audit import Record, sql_hash
from neuron_agent.data_gateway.contract import (
    AskRequest,
    Envelope,
    QueryMetricRequest,
    ReasonCode,
    Status,
)
from neuron_agent.data_gateway.engine import (
    ME,
    MIN_ATTEMPT,
    T4,
    Context,
    Engine,
    EngineTimeout,
    Listed,
    Proposal,
    Refusal,
    abandon_budget,
    caller_seconds_left,
    repairable,
)
from neuron_agent.data_gateway.executor import (
    ExecutionBusy,
    ExecutionFailed,
    ExecutionTimeout,
    NotGrouped,
    Rows,
    Runs,
)
from neuron_agent.data_gateway.semantic import SemanticStore, Term
from neuron_agent.data_gateway.sources import SourceConfig, ValueScope
from neuron_agent.data_gateway.validator import Catalog, Rejection, Verdict, validate
from neuron_agent.data_gateway.verified import Verified, match

log = structlog.get_logger(__name__)

# Proposals running beside the check on the user's words, across all requests (DG-02.13).
MAX_PROPOSALS_BESIDE = 8
_BESIDE_SLOTS = threading.BoundedSemaphore(MAX_PROPOSALS_BESIDE)
_BESIDE_POOL = ThreadPoolExecutor(MAX_PROPOSALS_BESIDE, thread_name_prefix="data-gateway-propose")
SEARCH_SECONDS = 5.0  # to look for a refused question's words, or its dates (DG-05.22, .23)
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

# The check's verdicts, kept a while so one user message is put to the model once (DG-02): the
# agent's tools ask it again for each `query_metric` and `ask` of the same turn.
VERDICT_TTL_SECONDS = 300.0
VERDICT_CACHE_SIZE = 1024


class VerdictCache:
    """A small time-bounded LRU of the check's verdicts, shared by the server's threads.

    A key holds the caller's subject hash, a digest of their message and everything else the
    verdict depends on: source and its version, role, date, the terms object of the store's current
    version, engine and version, and `passages_found`. Only codes are kept; an error is never
    kept, so a failed call is tried again.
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


def users_words(request: AskRequest | QueryMetricRequest) -> str:
    """The user's message as the check reads it: with their earlier ones, if any, so a follow-up
    is judged on what it refers to rather than refused as vague (#1020, A3)."""
    words = str(request.user_message)
    if not request.earlier_messages:
        return words
    return (
        f"{words}\n(The person's earlier messages in this conversation, oldest first, only to "
        f"tell what the question refers to: {json.dumps(request.earlier_messages)})"
    )


def on_users_words(
    user_message: str,
    engine: Engine,
    context: Context,
    *,
    passages_found: bool = False,
    opinions: bool = False,
    subject: str | None = None,
    cache: VerdictCache | None = VERDICTS,
) -> Verdict_:
    """`_on_users_words`, kept per caller in `cache` when the caller's `subject` is known."""
    if subject is None or cache is None:
        return _on_users_words(user_message, engine, context, passages_found, opinions)
    key = (
        subject,
        hashlib.sha256(user_message.encode("utf-8")).digest(),
        context.source_id,
        context.version,
        context.role,
        context.today,
        context.terms,
        context.asker_column,
        engine.name,
        engine.version,
        passages_found,
        opinions,
    )
    hit, verdict = cache.get(key)
    if hit:
        return verdict
    verdict = _on_users_words(user_message, engine, context, passages_found, opinions)
    if verdict is None or verdict[0] is not Status.ERROR:
        cache.put(key, verdict)
    return verdict


def _on_users_words(
    user_message: str, engine: Engine, context: Context, passages_found: bool, opinions: bool
) -> Verdict_:
    """The refusal the engine gives the user's own message alone, as if they had asked it
    (DG-02.08), so a vague or out-of-scope question the model made precise, or turned into a
    metric, is still asked back or refused. Only `ambiguous_term` and `out_of_scope` count:
    `not_in_data` may be a term the user's documents define. When the run found passages in the
    user's documents, only `out_of_scope` counts, for the same reason (DG-02.10). It only adds a
    refusal, and the SQL of an answer is never used. A failed or unreadable call is an error,
    never a skipped check (DG-02.12): otherwise a slow or rate-limited model provider would turn
    the check off. With `opinions`, words that only ask for a judgement ("Are we losing good
    people?") are not refused: the model's question for figures is then decided like any other."""
    judge = getattr(engine, "only_an_opinion", None) if opinions else None
    try:
        first = engine.propose(user_message, context)
        if judge is not None and first == Refusal(ReasonCode.OUT_OF_SCOPE) and judge(user_message):
            log.info("data_gateway_opinion_let_through")
            return None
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


_WIDE_MY = re.compile(
    r"\b(my|our)\s+(business unit|bu|department|division|region|country|company|organi[sz]ation)\b",
    re.IGNORECASE,
)
_FIRST_PERSON = re.compile(r"\b(i|me|my|mine|myself)\b", re.IGNORECASE)
_SPEAKER = re.compile(
    r"\b(i|me|my|mine|myself|we|(?-i:us)|our|ours|user|asker|asking|current employee)\b",
    re.IGNORECASE,
)
# No word that Dutch, German, French, Spanish or Romanian also has.
_ENGLISH = re.compile(
    r"\b(how|what|which|who|whose|the|and|did|does|show|list|count)\b|\w['\u2019]s\b",
    re.IGNORECASE,
)
# An opening "show me" says nothing about whose rows; "what did the review give me" does.
_SHOW_ME = re.compile(r"^\s*((can|could) you |please )?(show|tell|give) me\b", re.IGNORECASE)


def _only_wide_my(question: str) -> bool:
    """Whether a question speaks of the person asking only as "my business unit" or the like:
    the rows they may see are that group already. Seen live (#1020, B06), an engine that knew
    who was asking looked up where they work instead, though its prompt says not to."""
    rest, wide = _WIDE_MY.subn("", question)
    return wide > 0 and _FIRST_PERSON.search(rest) is None


def _nobody_asks_for_self(request: AskRequest) -> bool:
    """Whether a question in English has no word for the person asking, neither as the agent
    wrote it nor in the user's own message. Asked about a colleague by name, an engine that knew
    who was asking used the asker's own rows in 6 of 32 tries (#1020)."""
    said = [text for text in (request.question, request.user_message) if text]
    return all(_ENGLISH.search(t) and not _SPEAKER.search(_SHOW_ME.sub("", t)) for t in said)


def _others(question: str, employee_id: str) -> set[str]:
    """The ids `question` names, in lower case, that are written like the asker's own but are not
    it: "EMP6" beside "EMP4". An engine that knew who was asking put the asker's own id in place
    of such an id in 15 of 30 tries (#1020, M12)."""
    shape = re.sub(r"\d+", r"\\d+", re.escape(employee_id))
    if shape == re.escape(employee_id) or not re.search(r"[^\W\d_]", employee_id):
        return set()  # no digits to tell ids by, or only digits: "2026" would be an id
    found = re.findall(rf"(?<!\w){shape}(?!\w)", question, re.IGNORECASE)
    return {one.lower() for one in found} - {employee_id.lower()}


def ask(
    request: AskRequest,
    *,
    role: str,
    source: SourceConfig,
    engine: Engine | None,
    executor: Runs,
    store: SemanticStore | None,
    record: Record,
    verified: Sequence[Verified] = (),
    version: Hashable = None,
    match_spelling: bool = False,
    match_names: bool = False,
    other_columns: bool = False,
    question_words: bool = False,
    check_dates: bool = False,
    check_years: bool = False,
    opinions: bool = False,
    exact_division: bool = False,
    blank_dates: bool = False,
    check_joins: bool = False,
    listed: Listed | None = None,
    definitions: tuple[Term, ...] = (),
    employee_id: str | None = None,
) -> Envelope:
    """`employee_id` is the caller's own id from the identity assertion, never from the request
    or the model. It only says which record "my" means: the database decides what they may see.
    `definitions` are a workspace's own, for a source with no `store`."""
    started = time.monotonic()
    catalog = source.catalog()
    terms = store.terms() if store is not None else definitions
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

    def answered(verdict: Verdict, refs: Sequence[str], origin: envelope.Origin) -> Envelope:
        if verdict.statement is None:
            record.rejection = verdict.reason
            return refused(Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED)
        record.sql_sha256 = sql_hash(verdict.statement.sql)
        read(verdict.tables)
        try:
            rows = executor.run(verdict.statement, role=role, max_rows=request.max_rows)
        except ExecutionTimeout:
            return refused(Status.ERROR, ReasonCode.TIMEOUT)
        except ExecutionFailed as exc:
            if isinstance(exc, NotGrouped) and record.rejection is None:
                record.rejection = Rejection.NOT_GROUPED
            return refused(Status.ERROR, ReasonCode.INTERNAL)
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
            row_limited=source.row_limited(role, verdict.tables),
        )
        record.row_count = answer.result.row_count if answer.result else None
        return answer

    # T4's writer is not told who asks, so its SQL for "my balance" would cover everyone's.
    others = _others(request.question, employee_id) if employee_id else set()
    known = (
        employee_id
        and not isinstance(engine, T4)
        and not _only_wide_my(request.question)
        and not _nobody_asks_for_self(request)
        and not (others and _FIRST_PERSON.search(_SHOW_ME.sub("", request.question)) is None)
    )
    context = Context(
        source.source_id,
        catalog,
        terms,
        role,
        datetime.now(UTC).date(),
        row_security=not source.shared_login,
        version=version,
        listed=listed or {},
        asker_column=source.asker_column if known else None,
        last_sql=blank_dates,
    )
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
            users_words(request),
            engine,
            context,
            passages_found=request.passages_found,
            opinions=opinions,
            subject=record.subject_hash,
        )
        if first is not None:
            record.users_words = True
            if proposal is not None:
                abandon_budget()  # the proposal's answer is never read: no retry for it
            return refused(*first)

    run = lookups(executor, catalog, source.source_id, role, record)
    outside = False  # the period asked about lies outside the data

    def dated(found: valuecheck.Outcome, sql: str) -> valuecheck.Outcome:
        """What a value check `found`, unless the statement's period lies outside the data
        (DG-05.23). It looks for `SEARCH_SECONDS` at most, and refuses nothing after that."""
        nonlocal outside
        until = time.monotonic() + SEARCH_SECONDS

        def in_time(sql: str, limit: int) -> Rows | None:
            left = caller_seconds_left()
            late = time.monotonic() > until or (left is not None and left <= MIN_ATTEMPT)
            return None if late else run(sql, limit)

        if check_dates and found is valuecheck.Outcome.FOUND:
            outside = valuecheck.outside_dates(sql, catalog, in_time, context.today)
        return valuecheck.Outcome.NOT_IN_DATA if outside else found

    if found is not None and bound is not None:
        query, _ = found
        record.engine, record.engine_version = VERIFIED_ADAPTER, query.query.id
        if bound.sql is not None:
            # A value the asker typed may not exist, or may be outside their scope: refused like
            # an engine's, never a certified zero (ADR 0016's product requirement).
            sql = bound.sql
            refusal = value_refusal(
                lambda: dated(verified_values(sql, catalog, source.value_scope, run), sql),
                refused,
            )
            if refusal is not None:
                return refusal
        return answered(bound, query.query.terms, envelope.Origin.VERIFIED_QUERY)

    if engine is None:
        return Envelope(
            status=Status.DISABLED,
            reason_code=ReasonCode.FEATURE_DISABLED,
            source_id=source.source_id,
        )
    record.engine, record.engine_version = engine.name, engine.version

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

    def in_time(sql: str, limit: int) -> Rows:
        left = caller_seconds_left()
        rows = run(sql, limit) if left is None or left > MIN_ATTEMPT else None
        if rows is None:
            raise EngineTimeout  # no time for another model call, or a lookup too slow to go on
        return rows

    def valid(sql: str) -> str:
        checked = validate(sql, catalog, max_rows=request.max_rows, source_id=source.source_id)
        return checked.sql or ""

    def second_look() -> Proposal | None:
        """The engine's answer when told which words of the question the data holds (DG-05.22);
        None when it holds none, or the answer does not require each of them."""
        until = time.monotonic() + SEARCH_SECONDS

        def before_then(sql: str, limit: int) -> Rows | None:
            left = caller_seconds_left()
            if time.monotonic() > until or (left is not None and left <= MIN_ATTEMPT):
                raise EngineTimeout
            return run(sql, limit)

        try:
            held = valuecheck.phrases(request.question, catalog, before_then)
            if not held:
                return None
            second = engine.propose(request.question, replace(context, phrases=held))
            rewritten = valid(second.sql) if isinstance(second, Proposal) else ""
            left = caller_seconds_left()
            used = (
                bool(rewritten)
                and valuecheck.uses(rewritten, held, catalog)
                and (left is None or left > MIN_ATTEMPT)
            )
        except Exception as exc:  # noqa: BLE001 - the refusal stands
            log.warning("data_gateway_second_look_failed", error=type(exc).__name__)
            return None
        log.info("data_gateway_second_look", used=used)
        if not used or not isinstance(second, Proposal):
            return None
        # Checked as named whether or not the engine named them: one may be outside the scope.
        return replace(
            second,
            values=valuecheck.named(rewritten, catalog, patterns=True) + second.values,
        )

    looked = False
    if isinstance(decision, Refusal):
        again = question_words and decision.reason is ReasonCode.NOT_IN_DATA
        looked_again = second_look() if again and not isinstance(engine, T4) else None
        if looked_again is None:
            status = _REFUSAL_STATUS.get(decision.reason, Status.NO_ANSWER)
            return refused(status, decision.reason, decision.clarify)
        decision, looked = looked_again, True

    def no_date(sql: str, *, limited: bool) -> tuple[str, str] | None:
        """`valuecheck.blank_date`; None, so nothing changes, when it cannot be told."""
        try:
            if context.asker_column is not None and employee_id:
                sql = valuecheck.with_asker(sql, ME, employee_id) or ""
            return valuecheck.blank_date(sql, catalog, in_time, limited=limited) if sql else None
        except Exception as exc:  # noqa: BLE001
            log.warning("data_gateway_blank_date_failed", error=type(exc).__name__)
            return None

    undated = False  # the answer says that its rows have no date for the period asked for

    def settled(decision: Proposal) -> Envelope:
        # The asker's own id is not a value of the question; the literal check below still looks.
        named = decision.values
        if context.asker_column is not None:
            named = tuple(value for value in named if value.stored != ME)
        refusal = value_refusal(
            lambda: valuecheck.check(named, catalog, source.value_scope, run), refused
        )
        if refusal is not None:
            return refusal
        sql = decision.sql
        if isinstance(engine, T4):
            try:
                written = engine.write(request.question, context)
            except EngineTimeout:
                return refused(Status.ERROR, ReasonCode.TIMEOUT)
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
        if (
            check_years
            and not undated
            and verdict.sql is not None
            and valuecheck.leaves_out_year(request.question, verdict.sql)
        ):
            record.rejection = Rejection.NO_YEAR
            return refused(Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED)
        if check_joins and verdict.sql is not None and valuecheck.unused_join(verdict.sql):
            record.rejection = Rejection.UNUSED_JOIN
            return refused(Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED)
        mine = False
        if verdict.sql is not None and context.asker_column is not None and employee_id:
            own = valuecheck.with_asker(verdict.sql, ME, employee_id)
            if own is None:
                return refused(Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED)
            mine = own != verdict.sql
            if mine and any(f"'{other}'" not in own.lower() for other in others):
                return refused(Status.NO_ANSWER, ReasonCode.VALIDATION_FAILED)
            verdict = validate(own, catalog, max_rows=request.max_rows, source_id=source.source_id)
        if exact_division and verdict.sql is not None:
            exact = valuecheck.exact_division(verdict.sql)
            verdict = validate(
                exact, catalog, max_rows=request.max_rows, source_id=source.source_id
            )
        if verdict.sql is not None:
            checked, sees_rows = verdict.sql, getattr(engine, "sees_rows", False)

            def literals() -> valuecheck.Outcome:
                nonlocal checked, verdict
                if match_spelling and not mine:  # a near id is another person
                    spelt = valuecheck.stored_spelling(checked, catalog, run, names=match_names)
                    if spelt != checked:
                        verdict = validate(
                            spelt, catalog, max_rows=request.max_rows, source_id=source.source_id
                        )
                        if verdict.sql is None:
                            return valuecheck.Outcome.FOUND  # `answered` refuses it
                        checked = verdict.sql
                found = dated(valuecheck.check_literals(checked, catalog, run), checked)
                if found is valuecheck.Outcome.FOUND and sees_rows:
                    found = valuecheck.check_every_literal(checked, catalog, run)  # C7
                return found

            refusal = value_refusal(literals, refused)
            if refusal is not None:
                return refusal
        return answered(verdict, decision.refs, envelope.Origin.ENGINE)

    decision = _repaired(decision, engine, request, context, record)
    repaired = record.rejection is not None
    if (
        check_joins
        and not repaired
        and not looked
        and not isinstance(engine, T4)
        and (joined := valid(decision.sql))
        and (unused := valuecheck.unused_join(joined))
    ):
        record.rejection, repaired = Rejection.UNUSED_JOIN, True
        told = Verdict(reason=Rejection.UNUSED_JOIN, detail=unused)
        decision = _second(decision, engine, request, context, told)
    if (
        check_years
        and not repaired
        and not looked
        and not isinstance(engine, T4)  # its own SQL is only checked, in `settled`
        and (first_sql := valid(decision.sql))
        and valuecheck.leaves_out_year(request.question, first_sql)
        and not (
            undated := blank_dates
            and (only := no_date(first_sql, limited=False)) is not None
            and valuecheck.limits_no_date(first_sql, only[1])
        )
    ):
        record.rejection, repaired = Rejection.NO_YEAR, True
        decision = _second(decision, engine, request, context, Verdict(reason=Rejection.NO_YEAR))
    answer = settled(decision)
    if undated and answer.status is Status.OK:
        record.rejection = Rejection.BLANK_DATE
        return _undated(answer)
    undated = False  # a second try below is checked for the year like any other
    if record.rejection is Rejection.NOT_GROUPED and not repaired and not looked:
        grouped = _second(decision, engine, request, context, Verdict(reason=record.rejection))
        if grouped is not decision:
            record.sql_sha256 = None  # the row is about the second statement now
            decision, repaired = grouped, True
            answer = settled(decision)
    if (
        blank_dates
        and not looked
        and not isinstance(engine, T4)
        and answer.explain is not None
        and _found_nothing(answer)
        and (blank := no_date(answer.explain.sql, limited=True)) is not None
    ):
        told = Verdict(reason=Rejection.BLANK_DATE, detail=blank[1])
        without = _second(decision, engine, request, context, told)
        meant = valid(without.sql) if without is not decision else ""
        # It only says whether the period applies. What runs is the first statement without it, so
        # no other condition is lost.
        if meant and valuecheck.limits_no_date(meant, blank[1]):
            before = (record.sql_sha256, record.row_count, record.rejection)
            plain = valuecheck.without_date(valid(decision.sql), *blank, catalog)
            undated = valuecheck.limits_no_date(plain, blank[1])
            second_answer = settled(replace(decision, sql=plain)) if undated else answer
            if undated and second_answer.status is Status.OK:
                record.rejection = record.rejection or Rejection.BLANK_DATE
                return _undated(second_answer)
            record.sql_sha256, record.row_count, record.rejection = before
        return answer
    if (
        not other_columns
        or looked  # one more model call at most
        or repaired
        or outside
        or answer.reason_code is not ReasonCode.NOT_IN_DATA
        or isinstance(engine, T4)
    ):
        return answer
    # DG-05.18: one more try, told which columns hold the words it looked for in a wrong one.
    try:
        compared = valid(decision.sql)
        moved = (
            valuecheck.misplaced(compared, catalog, in_time, names=match_names) if compared else ()
        )
        if not moved:
            return answer
        second = engine.propose(request.question, replace(context, misplaced=moved))
        if not isinstance(second, Proposal):
            return answer
        rewritten = valid(second.sql)
        if not rewritten or not valuecheck.still_asks(compared, rewritten, moved, catalog):
            log.info("data_gateway_second_try", used=False)
            return answer
        left = caller_seconds_left()
        if left is not None and left <= MIN_ATTEMPT:
            return answer  # the caller would not wait for its checks
    except Exception as exc:  # noqa: BLE001 - the refusal stands
        log.warning("data_gateway_second_try_failed", error=type(exc).__name__)
        return answer
    log.info("data_gateway_second_try", used=True)
    return settled(second)


def _found_nothing(answer: Envelope) -> bool:
    """No row, or no figure in the rows but zeros and nulls, as an aggregate over none gives."""
    if answer.result is None or not answer.result.rows:
        return answer.result is not None and not answer.result.truncated
    figures = [
        cell for row in answer.result.rows for cell in row if not isinstance(cell, str | bool)
    ]
    return bool(figures) and not any(figures)


def _undated(answer: Envelope) -> Envelope:
    if answer.explain is None:
        return answer
    return answer.model_copy(
        update={"explain": answer.explain.model_copy(update={"undated": True})}
    )


_FUNCTION = re.compile(r"[a-z][a-z0-9_]{0,39}")


def _repaired(
    proposal: Proposal, engine: Engine, request: AskRequest, context: Context, record: Record
) -> Proposal:
    """`proposal`, or the engine's second one when the validator rejects its SQL for
    something the engine can put right (#1020, A4). Asked once; the caller checks the result
    like any proposal. When the engine fails or now declines, the first stands, and is refused:
    a rejected statement does not show that the data lacks the answer. The audit has the
    first rejection, also beside an answer, unless the second statement is rejected too."""
    verdict = validate(
        proposal.sql, context.catalog, max_rows=request.max_rows, source_id=context.source_id
    )
    if verdict.ok or not repairable(verdict) or getattr(engine, "repair", None) is None:
        return proposal
    record.rejection = verdict.reason
    return _second(proposal, engine, request, context, verdict)


def _second(
    proposal: Proposal, engine: Engine, request: AskRequest, context: Context, verdict: Verdict
) -> Proposal:
    """The engine's second proposal, told of `verdict`; `proposal` when it has none or the
    caller would not wait for it and its checks."""

    def late() -> bool:
        left = caller_seconds_left()
        return left is not None and left <= MIN_ATTEMPT

    repair = getattr(engine, "repair", None)
    if repair is None or late():
        return proposal
    # The function's name only when it is a plain name: any other detail can echo the question.
    function = verdict.detail if verdict.reason is Rejection.FUNCTION_NOT_ALLOWED else ""
    log.info(
        "data_gateway_sql_repair",
        rejection=verdict.reason,
        function=function if _FUNCTION.fullmatch(function) else None,
    )
    try:
        second: Proposal | Refusal = repair(request.question, context, proposal.sql, verdict)
    except Exception as exc:  # noqa: BLE001 - the first proposal's refusal stands
        log.warning("data_gateway_engine_failed", error=type(exc).__name__)
        return proposal
    return proposal if isinstance(second, Refusal) or late() else second


def lookups(
    executor: Runs, catalog: Catalog, source_id: str, role: str, record: Record
) -> valuecheck.Run:
    """How the value check runs a lookup: validated and run under the caller's role like any
    statement, its tables audited; None (inconclusive) when it is refused or fails. A saturated
    source raises `ExecutionBusy` instead, so the call fails (DG-04)."""

    def run(sql: str, limit: int) -> Rows | None:
        verdict = validate(sql, catalog, max_rows=limit, source_id=source_id)
        if verdict.statement is None:
            return None
        record.tables += tuple(t for t in verdict.tables if t not in record.tables)
        try:
            return executor.run(verdict.statement, role=role, max_rows=limit)
        except ExecutionBusy:
            raise  # never inconclusive
        except ExecutionFailed:
            return None

    return run


def value_refusal(
    decide: Callable[[], valuecheck.Outcome], refused: Callable[[Status, ReasonCode], Envelope]
) -> Envelope | None:
    """The refusal a value check gives, or None when every value was found. A saturated source
    is a timeout; any other failure fails closed."""
    try:
        outcome = decide()
    except ExecutionBusy:
        log.warning("data_gateway_connections_busy")
        return refused(Status.ERROR, ReasonCode.TIMEOUT)
    except Exception as exc:  # noqa: BLE001 - e.g. an unhashable scope value: fail closed
        log.warning("data_gateway_value_check_failed", error=type(exc).__name__)
        return refused(Status.ERROR, ReasonCode.INTERNAL)
    if outcome is not valuecheck.Outcome.FOUND:
        return refused(Status.NO_ANSWER, ReasonCode(outcome.value))
    return None


def verified_values(
    sql: str, catalog: Catalog, scope: ValueScope | None, run: valuecheck.Run
) -> valuecheck.Outcome:
    """A verified query's or a metric's strings, checked as an engine's named values are: present in
    the caller's data and in their scope, then present exactly."""
    found = valuecheck.check(valuecheck.named(sql, catalog), catalog, scope, run)
    if found is not valuecheck.Outcome.FOUND:
        return found
    if scope is not None and valuecheck.outside_scope(sql, catalog, scope, run):
        return valuecheck.Outcome.OUT_OF_SCOPE
    return valuecheck.check_literals(sql, catalog, run)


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
