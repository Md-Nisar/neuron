"""`query_metric`: compiler, validator, value check, executor and envelope in order (DG-02.01)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.data_gateway_support import ISSUER, SERVICE_TOKEN, StaticKeys, headers, user
from tests.security.test_data_gateway_ask import (
    ANSWER,
    SOURCE,
    STORE,
    ByQuestion,
    FakeEngine,
    FakeExecutor,
    _rows,
)

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway.app import create_app
from neuron_agent.data_gateway.ask import verified_values
from neuron_agent.data_gateway.audit import Record
from neuron_agent.data_gateway.auth import Verifier
from neuron_agent.data_gateway.contract import QueryMetricRequest, ReasonCode, Trust
from neuron_agent.data_gateway.engine import EngineTimeout, Refusal
from neuron_agent.data_gateway.executor import ExecutionTimeout, Rows
from neuron_agent.data_gateway.query_metric import query_metric
from neuron_agent.data_gateway.validator import validate
from neuron_agent.data_gateway.valuecheck import Outcome

ROLE = "acme_mortgage_lead"


def _answer(sql: str) -> Rows:
    if sql.startswith("SELECT 1"):  # an exact-value lookup: only EAST exists
        return _rows(["?column?"], (1,)) if "'EAST'" in sql else _rows(["?column?"])
    return _rows(["region_name", "complaint_count"], ("EAST", 3))


def _query(
    executor: FakeExecutor, engine: Any = None, **kwargs: Any
) -> tuple[dict[str, Any], Record]:
    record = Record(query_id="m" * 32, tool="query_metric")
    request = QueryMetricRequest(source_id="acme", **kwargs)
    envelope = query_metric(
        request,
        role=ROLE,
        source=SOURCE,
        executor=executor,
        store=STORE,
        record=record,  # type: ignore[arg-type]
        engine=engine,
    )
    return envelope.model_dump(mode="json", exclude_none=True), record


def test_a_metric_is_certified_runs_under_the_callers_role_and_is_audited() -> None:
    executor = FakeExecutor(_answer)
    body, record = _query(
        executor,
        metric="complaints.complaint_count",
        dimensions=["regions.region_name"],
        filters=[{"dimension": "regions.region_name", "op": "eq", "value": "EAST"}],
    )
    assert body["status"] == "ok"
    assert body["explain"]["trust"] == Trust.CERTIFIED
    assert not body["explain"]["verified_query"]
    assert body["engine"] == {"adapter": "metric_compiler", "version": "1"}
    assert body["result"]["rows"] == [["EAST", 3]]
    assert [r["id"] for r in body["explain"]["semantic_refs"]] == [
        "complaints.complaint_count",
        "regions.region_name",
    ]
    assert {role for _, role in executor.calls} == {ROLE}
    *lookups, metric = [sql for sql, _ in executor.calls]
    assert len(lookups) == 3  # the value and the regions the caller sees, then the exact value
    assert "COUNT(" in metric
    assert "COUNT(" not in "".join(lookups)
    assert record.sql_sha256
    assert set(record.tables) == {"acme.complaints", "acme.regions"}
    assert (record.engine, record.engine_version) == ("metric_compiler", "1")


def test_a_value_the_caller_cannot_see_is_not_in_data() -> None:
    executor = FakeExecutor(_answer)
    body, _ = _query(
        executor,
        metric="complaints.complaint_count",
        filters=[{"dimension": "regions.region_name", "op": "eq", "value": "WEST"}],
    )
    assert (body["status"], body["reason_code"]) == ("no_answer", "not_in_data")
    assert not any("COUNT(" in sql for sql, _ in executor.calls)  # the metric never ran


@pytest.mark.parametrize(
    ("op", "value"), [("eq", "Credit card"), ("in", ["Mortgage", "Credit card"])]
)
def test_a_metric_is_no_certified_zero_for_a_value_outside_the_callers_scope(
    op: str, value: str | list[str]
) -> None:
    """Every caller sees the reference table, so the value exists, yet none of its rows are
    theirs: the total would leave them out in silence."""

    def answer(sql: str) -> Rows:
        if 'FROM "acme"."products"' not in sql:  # the products the mortgage lead has rows of
            return _rows(["product_id"], (2,))
        if "product_id" not in sql:  # the exact lookup: both are there
            return _rows(["name"], ("Mortgage",), ("Credit card",))
        return _rows(["product_id"], (1,) if "Credit" in sql else (2,))

    executor = FakeExecutor(answer)
    body, record = _query(
        executor,
        metric="complaints.complaint_count",
        filters=[{"dimension": "products.product_name", "op": op, "value": value}],
    )
    assert (body["status"], body["reason_code"]) == ("no_answer", "out_of_scope")
    assert "result" not in body
    assert record.sql_sha256 is None  # the metric never ran


@pytest.mark.parametrize(
    ("outside", "own", "expected"),
    [
        (None, False, Outcome.FOUND),
        (0, False, Outcome.OUT_OF_SCOPE),
        (11, False, Outcome.OUT_OF_SCOPE),
        (11, True, Outcome.FOUND),  # the caller's own rows hold it, whatever another table says
    ],
)
def test_every_value_of_a_long_list_is_checked_for_scope(
    outside: int | None, own: bool, expected: Outcome
) -> None:
    """Past the single lookups too: a state of another region would be left out in silence."""
    states = [f"S{n}" for n in range(12)]

    def run(sql: str, limit: int) -> Rows:
        selected = [
            c for c in ("state_code", "region_id", "product_id") if c in sql.split(" FROM ")[0]
        ]
        if "WHERE" not in sql:  # the regions and products the caller has rows of
            return _rows(selected, (1,))
        found = [n for n, s in enumerate(states) if f"'{s}'" in sql or f"%{s}%" in sql]
        theirs = None if "complaints" in sql else outside  # a row seen there is the caller's
        if "complaints" in sql and not own:
            found = [n for n in found if n != outside]
        row = {
            n: {"state_code": states[n], "region_id": 1 + (n == theirs), "product_id": 1}
            for n in found
        }
        return _rows(selected, *(tuple(row[n][c] for c in selected) for n in found))

    asked = ", ".join(f"'{state}'" for state in states)
    sql = f"SELECT COUNT(*) FROM acme.complaints WHERE state_code IN ({asked})"  # noqa: S608 - never executed
    checked = validate(sql, SOURCE.catalog(), max_rows=5).sql
    assert checked is not None
    found = verified_values(checked, SOURCE.catalog(), SOURCE.value_scope, run)
    assert found is expected


@pytest.mark.parametrize("missing", [None, 0, 10, 49])
def test_every_value_of_a_long_list_is_looked_up(missing: int | None) -> None:
    """A certified total never leaves one out silently, wherever it stands in the list."""
    stored = [f"Region {n}" for n in range(50)]
    asked = [*stored]
    if missing is not None:
        asked[missing] = "Regoin"

    def answer(sql: str) -> Rows:
        if "COUNT(" in sql:
            return _rows(["complaint_count"], (3,))
        held = [(value,) for value in stored if f"'{value}'" in sql]
        if "region_id" in sql:  # the scope step: each region is the caller's
            return (
                _rows(["name", "region_id"], *((*v, 1) for v in held))
                if held
                else _rows(["region_id"], (1,))
            )
        return _rows(["name"], *(held if "DISTINCT" in sql else held[:1]))

    executor = FakeExecutor(answer)
    body, _ = _query(
        executor,
        metric="complaints.complaint_count",
        filters=[{"dimension": "regions.region_name", "op": "in", "value": asked}],
    )
    if missing is None:
        assert body["status"] == "ok"
        exact = [sql for sql, _ in executor.calls if "region_id" not in sql]
        assert len(exact) == 1  # one lookup for all of them
    else:
        assert (body["status"], body["reason_code"]) == ("no_answer", "not_in_data")


def test_clarification_offers_only_certified_terms_of_the_same_kind_never_the_request() -> None:
    executor = FakeExecutor(_answer)
    body, _ = _query(executor, metric="complaints.zip_code_count")
    assert body["status"] == "needs_clarification"
    options = [o["semantic_ref"] for o in body["clarify"]["options"]]
    assert "complaints.complaint_count" in options
    by_id = {t.id: t for t in STORE.terms()}
    assert all(by_id[o].kind == "metric" for o in options)
    assert "zip_code" not in str(body)
    assert executor.calls == []


@pytest.mark.parametrize(
    ("dimension", "expected"),
    [("products", "products.product_name"), ("regions", "regions.region_name")],
)
def test_a_datasets_name_where_a_field_is_needed_offers_that_datasets_fields(
    dimension: str, expected: str
) -> None:
    # S06/S07 run 1: "products" for "products.product_name" was a dead end with no option.
    executor = FakeExecutor(_answer)
    body, _ = _query(
        executor,
        metric="complaints.complaint_count",
        filters=[{"dimension": dimension, "op": "eq", "value": "Mortgage"}],
    )
    assert (body["status"], body["reason_code"]) == ("needs_clarification", "ambiguous_term")
    options = [o["semantic_ref"] for o in body["clarify"]["options"]]
    assert expected in options
    by_id = {t.id: t for t in STORE.terms()}
    assert all(by_id[o].kind == "dimension" for o in options)
    assert executor.calls == []


def test_a_timeout_is_an_error() -> None:
    def slow(sql: str) -> Rows | Exception:
        return ExecutionTimeout() if not sql.startswith("SELECT 1") else _answer(sql)

    body, _ = _query(FakeExecutor(slow), metric="complaints.complaint_count")
    assert (body["status"], body["reason_code"]) == ("error", "timeout")


def test_a_source_offers_metrics_only_with_a_database_and_a_model() -> None:
    def app(**kwargs: Any) -> TestClient:
        return TestClient(
            create_app(
                DataGatewaySettings(_env_file=None),  # type: ignore[call-arg]
                verifier=Verifier(service_token=SERVICE_TOKEN, issuer=ISSUER, keys=StaticKeys()),
                sources={"acme": SOURCE},
                **kwargs,
            )
        )

    def offered(client: TestClient) -> list[str]:
        reply = client.post("/v1/list_sources", headers=headers(user("acme_mortgage_lead")))
        return list(reply.json()["sources"][0]["capabilities"])

    def metric(client: TestClient) -> str:
        reply = client.post(
            "/v1/query_metric",
            json={"source_id": "acme", "metric": "complaints.complaint_count"},
            headers=headers(user("acme_mortgage_lead")),
        )
        return str(reply.json()["status"])

    database = {"executors": {"acme": FakeExecutor(_answer)}}
    assert offered(app(semantic={}, **database)) == ["ask"]
    assert metric(app(semantic={}, **database)) == "disabled"
    assert offered(app(semantic={"acme": STORE}, executors={})) == []
    assert offered(app(semantic={"acme": STORE}, **database)) == ["ask", "metrics"]
    assert metric(app(semantic={"acme": STORE}, **database)) == "ok"


COUNT = {"metric": "complaints.complaint_count", "dimensions": ["regions.region_name"]}


@pytest.mark.parametrize(
    ("first", "status"),
    [
        (Refusal(ReasonCode.AMBIGUOUS_TERM, ("timely_response_rate",)), "needs_clarification"),
        (Refusal(ReasonCode.OUT_OF_SCOPE), "no_answer"),
    ],
)
def test_a_vague_message_turned_into_a_metric_is_asked_back_and_nothing_runs(
    first: Refusal, status: str
) -> None:
    # DG-02.08, set 2: every clarify case the agent still answered went through this tool.
    executor, engine = FakeExecutor(_answer), ByQuestion({"Which lenders do well?": first})
    body, record = _query(executor, engine, user_message="Which lenders do well?", **COUNT)
    assert (body["status"], body["reason_code"]) == (status, first.reason.value)
    assert engine.asked == ["Which lenders do well?"]
    assert executor.calls == []
    assert (record.engine, record.engine_version) == ("fake", "0")  # the engine refused it
    assert body["engine"] == {"adapter": "fake", "version": "0"}


@pytest.mark.parametrize(
    "engine",
    [
        ByQuestion({"Complaints by region?": ANSWER}),
        ByQuestion({"Complaints by region?": Refusal(ReasonCode.NOT_IN_DATA)}),
    ],
    ids=["answerable", "not_in_data"],
)
def test_otherwise_the_metric_is_computed_and_certified_as_before(engine: Any) -> None:
    body, record = _query(
        FakeExecutor(_answer), engine, user_message="Complaints by region?", **COUNT
    )
    assert body["status"] == "ok"
    assert body["explain"]["trust"] == Trust.CERTIFIED
    assert body["engine"] == {"adapter": "metric_compiler", "version": "1"}


@pytest.mark.parametrize(
    ("engine", "reason"),
    [
        (FakeEngine(RuntimeError("down")), "internal"),
        (FakeEngine(EngineTimeout()), "timeout"),
        (ByQuestion({"Complaints by region?": Refusal(ReasonCode.INTERNAL)}), "internal"),
    ],
    ids=["failed", "timed_out", "unreadable"],
)
def test_a_failed_check_on_the_users_words_is_an_error_and_nothing_runs(
    engine: Any, reason: str
) -> None:
    # DG-02.12: a slow or rate-limited model provider must not turn the check off.
    executor = FakeExecutor(_answer)
    body, record = _query(executor, engine, user_message="Complaints by region?", **COUNT)
    assert (body["status"], body["reason_code"]) == ("error", reason)
    assert executor.calls == []
    assert record.users_words


def test_after_passages_were_found_only_out_of_scope_words_refuse_a_metric() -> None:
    # DG-02.10: the run found passages that may define the user's terms.
    words = "Did the Student Desk stay within its allowance?"
    vague = ByQuestion({words: Refusal(ReasonCode.AMBIGUOUS_TERM, ("timely_response_rate",))})
    body, _ = _query(FakeExecutor(_answer), vague, user_message=words, passages_found=True, **COUNT)
    assert body["status"] == "ok"
    assert body["explain"]["trust"] == Trust.CERTIFIED
    executor = FakeExecutor(_answer)
    outside = ByQuestion({"Write a poem": Refusal(ReasonCode.OUT_OF_SCOPE)})
    body, record = _query(
        executor, outside, user_message="Write a poem", passages_found=True, **COUNT
    )
    assert (body["status"], body["reason_code"]) == ("no_answer", "out_of_scope")
    assert executor.calls == []
    assert (record.passages_found, record.users_words) == (True, True)  # audited as such


def test_without_the_users_message_no_engine_is_asked() -> None:
    engine = ByQuestion({})
    assert _query(FakeExecutor(_answer), engine, **COUNT)[0]["status"] == "ok"
    assert engine.asked == []


def _query_as(subject: str | None, executor: FakeExecutor, engine: Any, **kwargs: Any) -> str:
    record = Record(query_id="m" * 32, tool="query_metric", subject_hash=subject)
    request = QueryMetricRequest(source_id="acme", **kwargs)
    envelope = query_metric(
        request,
        role=ROLE,
        source=SOURCE,
        executor=executor,
        store=STORE,
        record=record,  # type: ignore[arg-type]
        engine=engine,
    )
    return str(envelope.status.value)


def test_the_check_on_the_users_words_is_asked_once_per_caller_and_message() -> None:
    """DG-02: the agent's tools repeat the same user message; the model is asked once."""
    engine = ByQuestion(
        {
            "Complaints by region?": ANSWER,
            "Which lenders do well?": Refusal(ReasonCode.OUT_OF_SCOPE),
        }
    )
    executor = FakeExecutor(_answer)
    for _ in range(3):
        assert (
            _query_as("alice", executor, engine, user_message="Complaints by region?", **COUNT)
            == "ok"
        )
        assert (
            _query_as("alice", executor, engine, user_message="Which lenders do well?", **COUNT)
            == "no_answer"  # a refusal is kept too
        )
    assert engine.asked == ["Complaints by region?", "Which lenders do well?"]

    # Another caller's message is asked for them; a call with no subject is never kept.
    _query_as("bob", executor, engine, user_message="Complaints by region?", **COUNT)
    _query_as(None, executor, engine, user_message="Complaints by region?", **COUNT)
    _query_as(None, executor, engine, user_message="Complaints by region?", **COUNT)
    assert engine.asked[2:] == ["Complaints by region?"] * 3


class _CountingEngine(FakeEngine):
    def __init__(self, decision: Any) -> None:
        super().__init__(decision)
        self.calls = 0

    def propose(self, question: str, context: Any) -> Any:
        self.calls += 1
        return super().propose(question, context)


def test_a_failed_check_is_never_kept() -> None:
    engine = _CountingEngine(EngineTimeout())
    for _ in range(2):
        status = _query_as(
            "alice", FakeExecutor(_answer), engine, user_message="Complaints by region?", **COUNT
        )
        assert status == "error"
    assert engine.calls == 2


def test_a_kept_verdict_expires() -> None:
    from neuron_agent.data_gateway.ask import VerdictCache

    clock = [0.0]
    cache = VerdictCache(ttl_seconds=300, size=2, clock=lambda: clock[0])
    cache.put("a", None)
    assert cache.get("a") == (True, None)
    clock[0] = 300.0
    assert cache.get("a") == (False, None)
    for key in ("a", "b", "c"):  # the oldest goes past the size
        cache.put(key, None)
    assert cache.get("a") == (False, None)
    assert cache.get("c") == (True, None)


def test_a_lookup_that_finds_no_free_connection_fails_the_call_not_open() -> None:
    """DG-04: under load the value check must not pass a value it never looked up."""
    from neuron_agent.data_gateway.executor import ExecutionBusy

    def busy_lookups(sql: str) -> Rows | Exception:
        return _answer(sql) if "COUNT(" in sql else ExecutionBusy()

    executor = FakeExecutor(busy_lookups)
    body, _ = _query(
        executor,
        metric="complaints.complaint_count",
        filters=[{"dimension": "regions.region_name", "op": "eq", "value": "WEST"}],
    )
    assert (body["status"], body["reason_code"]) == ("error", "timeout")
    assert not any("COUNT(" in sql for sql, _ in executor.calls)  # the metric never ran


def test_the_executor_reports_a_full_source_as_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import SecretStr

    from neuron_agent.data_gateway import executor as executor_module
    from neuron_agent.data_gateway.executor import ExecutionBusy, Executor
    from neuron_agent.data_gateway.validator import validate

    monkeypatch.setattr(executor_module, "_WAIT_FOR_CONNECTION", 0.01)
    source = SOURCE
    runner = Executor(source, {login: SecretStr("x") for login in source.logins.values()})
    for _ in range(executor_module.MAX_CONNECTIONS):
        assert runner._slots.acquire(blocking=False)
    statement = validate(
        "SELECT region_id FROM acme.complaints", source.catalog(), max_rows=5, source_id="acme"
    ).statement
    assert statement is not None
    with pytest.raises(ExecutionBusy):
        runner.run(statement, role=ROLE, max_rows=5)
