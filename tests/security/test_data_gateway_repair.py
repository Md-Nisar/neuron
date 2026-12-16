"""`ask` gives the engine one more try when its statement was not run (DG-02.22)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import psycopg.errors
import pytest
from tests.security.test_data_gateway_ask import (
    CATALOG,
    INJECTION,
    ROLE,
    SOURCE,
    SQL,
    STORE,
    TEXAS,
    FakeEngine,
    FakeExecutor,
    _ask,
    _by_region,
    _rows,
)

from neuron_agent.data_gateway.ask import _COUNTED_ONLY, _MISTAKES, _PLANNING, ask
from neuron_agent.data_gateway.audit import Record
from neuron_agent.data_gateway.contract import AskRequest, ReasonCode
from neuron_agent.data_gateway.engine import (
    T4,
    Baseline,
    Context,
    EngineTimeout,
    Proposal,
    Refusal,
    Repairs,
)
from neuron_agent.data_gateway.executor import (
    ExecutionBusy,
    ExecutionFailed,
    ExecutionTimeout,
    planning_error,
)
from neuron_agent.data_gateway.validator import PiiPolicy, Rejection
from neuron_agent.data_gateway.verified import load

WRONG = "SELECT region, COUNT(*) AS complaints FROM acme.complaints GROUP BY region"
DB_MESSAGE = "row value 4111-1111"  # what a database message could hold, never sent on


class Repairing(FakeEngine):
    """Proposes `first`, then answers each repair from `again` in turn, recording what it was
    told."""

    def __init__(self, first: Proposal | Refusal, *again: Proposal | Refusal | Exception) -> None:
        super().__init__(first)
        self._again = list(again)
        self.told: list[tuple[str, str]] = []

    def repair(self, question: str, context: Context, sql: str, problem: str) -> Proposal | Refusal:
        assert context.role == ROLE
        self.told.append((sql, problem))
        result = self._again.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def _failing(error: Exception, *, until: int = 1) -> FakeExecutor:
    """Fails the query's first `until` runs with `error`, then answers."""
    runs = {"n": 0}

    def answer(sql: str) -> object:
        if "GROUP BY" not in sql:
            return _by_region(sql)
        runs["n"] += 1
        return error if runs["n"] <= until else _by_region(sql)

    return FakeExecutor(answer)  # type: ignore[arg-type]


def _planning(error: type[psycopg.Error]) -> ExecutionFailed:
    failed = ExecutionFailed()
    failed.__cause__ = error(DB_MESSAGE)
    return failed


def test_a_statement_the_validator_refuses_for_a_mistake_is_tried_once_more() -> None:
    engine = Repairing(Proposal(WRONG, (), ()), Proposal(SQL, (), ()))
    executor = FakeExecutor(_by_region)
    body, record = _ask(engine, executor)
    assert body["status"] == "ok"
    assert body["result"]["rows"] == [["EAST", 3]]
    assert engine.told == [
        (WRONG, "the column `region` is not in the schema above, or is ambiguous")
    ]
    assert len(executor.calls) == 1
    assert (record.repaired_after, record.rejection) == ("validator:unknown_identifier", None)


def test_a_second_failure_is_final() -> None:
    engine = Repairing(Proposal(WRONG, (), ()), Proposal(WRONG, (), ()))
    body, record = _ask(engine, FakeExecutor(_by_region))
    assert (body["status"], body["reason_code"]) == ("no_answer", "validation_failed")
    assert len(engine.told) == 1
    assert record.repaired_after == "validator:unknown_identifier"
    assert record.rejection == "unknown_identifier"


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM acme.complaints",
        "SELECT * FROM pg_catalog.pg_authid",
        f"SELECT 1; -- {INJECTION}",
    ],
)
def test_what_no_question_needs_gets_no_second_try(sql: str) -> None:
    engine = Repairing(Proposal(sql, (), ()))
    body, record = _ask(engine, FakeExecutor(_by_region))
    assert (body["status"], body["reason_code"]) == ("no_answer", "validation_failed")
    assert engine.told == []
    assert record.repaired_after is None


def _told(sql: str) -> str:
    engine = Repairing(Proposal(sql, (), ()), Refusal(ReasonCode.NOT_IN_DATA))
    _ask(engine, FakeExecutor(_by_region))
    [(_, problem)] = engine.told
    return problem


@pytest.mark.parametrize(
    ("sql", "told"),
    [
        ("SELECT zip_codes FROM acme.complaints", "the column `zip_codes` is not in"),
        ("SELECT c.zip_codes FROM acme.complaints c", "the column `zip_codes` is not in"),
        ("SELECT zip_code FROM acme.complaints", "the column `zip_code` is not in"),  # personal
        ("SELECT company_public_response FROM acme.complaints", "the column `company_public_r"),
        ("SELECT region_id FROM acme.nowhere", "the table `acme.nowhere` is not in"),
        ("SELECT region_id FROM acme.complaints WHERE state_code ~ 'T'", "it matches a regular"),
        ("SELECT md5(region_id) FROM acme.complaints", "it calls `md5`, which is not allowed"),
        ("SELECT region_id::regclass FROM acme.complaints", "it casts to `REGCLASS`, which"),
    ],
)
def test_the_fault_is_named_in_the_engines_own_words(sql: str, told: str) -> None:
    assert _told(sql).startswith(told)


def test_a_hidden_column_is_told_as_one_that_does_not_exist() -> None:
    # Personal under `deny`, free text, and missing: one sentence, the engine's name in it.
    told = {
        _told(f"SELECT {name} FROM acme.complaints").replace(name, "X")  # noqa: S608 - a test
        for name in ("zip_code", "company_public_response", "no_such_column")
    }
    assert told == {"the column `X` is not in the schema above, or is ambiguous"}


def test_a_name_the_engines_sql_does_not_hold_is_not_told() -> None:
    from neuron_agent.data_gateway.ask import _mistake
    from neuron_agent.data_gateway.validator import Verdict

    sent = "SELECT 1 FROM acme.complaints"
    for reason, detail in [
        (Rejection.UNKNOWN_IDENTIFIER, "Column 'secret_col' could not be resolved"),
        (Rejection.FORBIDDEN_TABLE, "acme.hidden"),
        (Rejection.FUNCTION_NOT_ALLOWED, "pg_sleep"),
        (Rejection.UNKNOWN_IDENTIFIER, "complaints; DROP TABLE x"),
    ]:
        told = _mistake(Verdict(reason=reason, detail=detail), CATALOG, sent)
        assert told == _MISTAKES[reason]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM acme.complaints /* zip_code */",
        "SELECT * FROM acme.complaints WHERE state_code = 'company_public_response'",
        "SELECT * FROM acme.complaints -- zip_code",
    ],
)
def test_a_hidden_column_only_star_names_is_not_confirmed(sql: str) -> None:
    """`*` expands to the hidden columns: a name the engine wrote in a comment or a literal is
    not one it wrote, so the reply is the generic sentence and confirms nothing."""
    assert _told(sql) == _MISTAKES[Rejection.PII_COLUMN]


@pytest.mark.parametrize(
    ("hidden", "sql"),
    [
        ("text", "SELECT *, CAST(1 AS text) FROM acme.complaints"),
        ("round", "SELECT *, round(1) FROM acme.complaints"),
        ("complaints", "SELECT * FROM acme.complaints"),
        ("zip_code", "WITH zip_code AS (SELECT 1) SELECT * FROM acme.complaints, zip_code AS z"),
        ("zip_code", "SELECT *, z.zip_code FROM acme.complaints, (SELECT 1 AS zip_code) AS z"),
        ("zip_code", "SELECT c.*, z.zip_code FROM acme.complaints c, (SELECT 1 AS zip_code) z"),
    ],
)
def test_a_hidden_column_named_like_a_type_function_or_table_is_not_confirmed(
    hidden: str, sql: str
) -> None:
    """A name counts only as the kind it was written as: a column only `*` reaches, named like
    a type, function, table or CTE the engine wrote, is not told back."""
    from neuron_agent.data_gateway.ask import _mistake
    from neuron_agent.data_gateway.validator import Verdict

    for reason in (Rejection.FREE_TEXT_COLUMN, Rejection.PII_COLUMN):
        told = _mistake(Verdict(reason=reason, detail=hidden), CATALOG, sql)
        assert told == _MISTAKES[reason]


@pytest.mark.parametrize(
    "detail",
    [
        "Column 'zip_code' could not be resolved",
        "Ambiguous column 'zip_code'",
        "Ambiguous column: zip_code",
    ],
)
def test_an_ambiguous_column_is_told_as_one_that_is_missing(detail: str) -> None:
    """A hidden column in two joined tables is ambiguous to the validator: telling that apart
    from a missing one would confirm it."""
    from neuron_agent.data_gateway.ask import _mistake
    from neuron_agent.data_gateway.validator import Verdict

    sql = "SELECT zip_code FROM acme.complaints a JOIN acme.complaints b ON true"
    told = _mistake(Verdict(reason=Rejection.UNKNOWN_IDENTIFIER, detail=detail), CATALOG, sql)
    assert told == "the column `zip_code` is not in the schema above, or is ambiguous"


def test_a_function_is_named_only_as_postgresql_spells_it() -> None:
    """sqlglot parses `unnest` as `explode`: that word is not the engine's, so it is not told."""
    from neuron_agent.data_gateway.ask import _mistake
    from neuron_agent.data_gateway.validator import Verdict

    reason = Rejection.FUNCTION_NOT_ALLOWED
    told = _mistake(Verdict(reason=reason, detail="explode"), CATALOG, "SELECT unnest(ARRAY[1])")
    assert told == _MISTAKES[reason]


def test_under_mask_a_personal_column_is_told_it_may_only_be_counted() -> None:
    masked = type(SOURCE).model_validate({**SOURCE.model_dump(), "pii": "mask"})
    assert masked.catalog().pii is PiiPolicy.MASK
    engine = Repairing(Proposal("SELECT zip_code FROM acme.complaints", (), ()), Refusal(
        ReasonCode.NOT_IN_DATA))  # fmt: skip
    ask(
        AskRequest(source_id="acme", question="Which zip codes?"),
        role=ROLE,
        source=masked,
        engine=engine,
        executor=FakeExecutor(_by_region),  # type: ignore[arg-type]
        store=STORE,
        record=Record(query_id="a" * 32, tool="ask"),
    )
    assert [problem for _, problem in engine.told] == [_COUNTED_ONLY]


def test_a_second_try_out_of_time_is_a_timeout() -> None:
    engine = Repairing(Proposal(WRONG, (), ()), EngineTimeout())
    body, _ = _ask(engine, FakeExecutor(_by_region))
    assert (body["status"], body["reason_code"]) == ("error", "timeout")


def _class_42() -> list[type[psycopg.Error]]:
    return sorted(
        (
            c
            for c in vars(psycopg.errors).values()
            if isinstance(c, type)
            and issubclass(c, psycopg.Error)
            and str(getattr(c, "sqlstate", None) or "").startswith("42")
        ),
        key=lambda c: c.__name__,
    )


def test_every_reason_the_audit_keeps_fits_its_column() -> None:
    sql = (Path(__file__).resolve().parents[2] / "deploy/data_gateway/audit.sql").read_text()
    pattern = re.search(r"repaired_after ~ '(.+?)'", sql)
    assert pattern is not None
    codes = [f"validator:{reason}" for reason in _MISTAKES]
    names = [planning_error(_planning(c)) for c in _class_42() if c.sqlstate != "42501"]
    assert len(names) > 30
    codes += [f"postgres:{name}" for name in names]
    assert all(re.fullmatch(pattern.group(1), code) for code in codes)


def test_a_statement_postgres_refuses_while_planning_is_tried_once_more_without_its_message() -> (
    None
):
    engine = Repairing(Proposal(SQL, (), ()), Proposal(SQL + " ORDER BY 1", (), ()))
    body, record = _ask(engine, _failing(_planning(psycopg.errors.GroupingError)))
    assert body["status"] == "ok"
    assert engine.told == [(SQL, _PLANNING["GroupingError"])]
    assert DB_MESSAGE not in json.dumps(engine.told)
    assert record.repaired_after == "postgres:GroupingError"


@pytest.mark.parametrize(
    "error",
    [
        ExecutionTimeout(),
        ExecutionBusy(),
        ExecutionFailed(),  # no database cause
        _planning(psycopg.errors.InsufficientPrivilege),  # the data role decides
        _planning(psycopg.errors.InvalidTextRepresentation),  # class 22 depends on the rows
        _planning(psycopg.errors.DivisionByZero),
    ],
)
def test_other_failures_get_no_second_try(error: ExecutionFailed) -> None:
    engine = Repairing(Proposal(SQL, (), ()))
    body, record = _ask(engine, _failing(error))
    assert body["status"] == "error"
    assert engine.told == []
    assert record.repaired_after is None


def test_the_second_proposal_is_checked_like_the_first() -> None:
    # Its named value is looked up under the caller's role, and its statement never runs.
    engine = Repairing(Proposal(WRONG, (), ()), Proposal(SQL, (), (TEXAS,)))
    executor = FakeExecutor(lambda sql: _rows(["region_id", "product_id"]))
    body, _ = _ask(engine, executor)
    assert (body["status"], body["reason_code"]) == ("no_answer", "not_in_data")
    assert all("ILIKE" in sql for sql, _ in executor.calls)
    assert {role for _, role in executor.calls} == {ROLE}


@pytest.mark.parametrize(
    "again",
    [RuntimeError(INJECTION), Refusal(ReasonCode.INTERNAL)],
    ids=["raises", "unreadable"],
)
def test_a_failed_second_try_keeps_the_first_reply(again: Exception | Refusal) -> None:
    engine = Repairing(Proposal(WRONG, (), ()), again)
    body, record = _ask(engine, FakeExecutor(_by_region))
    assert (body["status"], body["reason_code"]) == ("no_answer", "validation_failed")
    assert INJECTION not in json.dumps(body)
    assert (record.repaired_after, record.rejection) == (None, "unknown_identifier")


def test_a_second_try_may_refuse_or_ask_back_instead() -> None:
    engine = Repairing(Proposal(WRONG, (), ()), Refusal(ReasonCode.AMBIGUOUS_TERM, ("regions",)))
    body, _ = _ask(engine, FakeExecutor(_by_region))
    assert body["status"] == "needs_clarification"


def test_the_baseline_is_shown_its_sql_and_the_reason_and_nothing_else() -> None:
    prompts: list[str] = []

    def complete(prompt: str) -> str:
        prompts.append(prompt)
        sql = WRONG if len(prompts) == 1 else SQL
        return json.dumps({"action": "sql", "sql": sql, "terms": [], "values": []})

    body, _ = _ask(Baseline(complete), FakeExecutor(_by_region))  # type: ignore[arg-type]
    assert body["status"] == "ok"
    first, second = prompts
    assert second.startswith(first)
    added = second[len(first) :]
    assert WRONG in added
    assert "not in the schema above" in added
    assert "EAST" not in added  # no row


def test_t4_and_verified_queries_get_no_second_try() -> None:
    assert isinstance(Baseline(str), Repairs)
    assert not isinstance(T4(Baseline(str), writer=None, target_db="x"), Repairs)  # type: ignore[arg-type]
    engine = Repairing(Proposal(WRONG, (), ()))
    executor = _failing(_planning(psycopg.errors.GroupingError), until=5)
    reply = ask(  # Acme's verified query answers this question
        AskRequest(source_id="acme", question="How many complaints by region?"),
        role=ROLE,
        source=SOURCE,
        engine=engine,
        executor=executor,  # type: ignore[arg-type]
        store=STORE,
        record=Record(query_id="a" * 32, tool="ask"),
        verified=load(SOURCE.verified_queries, CATALOG, "acme"),  # type: ignore[arg-type]
    )
    assert reply.status == "error"
    assert engine.told == []
