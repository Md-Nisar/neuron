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
from neuron_agent.data_gateway.audit import Record
from neuron_agent.data_gateway.auth import Verifier
from neuron_agent.data_gateway.contract import QueryMetricRequest, ReasonCode, Trust
from neuron_agent.data_gateway.engine import EngineTimeout, Refusal
from neuron_agent.data_gateway.executor import ExecutionTimeout, Rows
from neuron_agent.data_gateway.query_metric import query_metric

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
    assert len(executor.calls) == 2  # the value lookup, then the metric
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
    assert all(sql.startswith("SELECT 1") for sql, _ in executor.calls)  # the metric never ran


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
