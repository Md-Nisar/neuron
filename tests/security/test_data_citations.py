"""Server-validated data citations (DG-02.03, #760; ADR 0016 amendment "data citations"): only
`query_id`s a data tool returned `ok` in the run survive into the answer, and everything they
carry comes from the gateway's envelope, never from the model."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from tests.security.test_data_gateway_tools import (
    ROLE,
    _context,
    _payload,
    _settings,
    data_specs,
    gateway_url,
)
from tests.security.test_mcp_abuse import _call, _RecordingModel

from neuron_agent.graphs import main_graph
from neuron_agent.models import factory
from neuron_agent.prompts.loader import load_prompt
from neuron_agent.tools import data_citations
from neuron_agent.tools.registry import ToolRegistry, builtin_registry

pytestmark = pytest.mark.anyio
__all__ = ["gateway_url"]  # the shared gateway fixture
FORGED = "f" * 32
METRIC = {"source_id": "acme", "metric": "complaints.complaint_count"}


def _scripted(
    monkeypatch: pytest.MonkeyPatch, cite: Any, text: Any = "3 complaints."
) -> _RecordingModel:
    """A model that runs a certified metric, then answers citing `cite(query_id)`: the id the
    gateway minted is known only once the tool has replied."""
    holder: dict[str, _RecordingModel] = {}

    def replies() -> Iterator[AIMessage]:
        yield _call("data_query_metric", **METRIC)
        seen = [m for m in holder["model"].seen[-1] if isinstance(m, ToolMessage)]
        envelope = _payload(str(seen[-1].content))
        written = text(envelope) if callable(text) else text
        yield _call(
            "AgentAnswer",
            answer=written,
            confidence=0.9,
            data_citations=cite(envelope["query_id"]),
        )

    model = _RecordingModel(messages=replies())
    holder["model"] = model
    monkeypatch.setattr(factory, "create_chat_model", lambda _: model)
    return model


async def _answer(url: str, thread: str | None = None) -> AIMessage:
    message = (await _run(url, thread))["messages"][-1]
    assert isinstance(message, AIMessage)
    return message


async def _run(url: str, thread: str | None = None) -> dict[str, Any]:
    settings = _settings(url)
    registry = ToolRegistry([*builtin_registry(), *data_specs(settings)])
    graph = main_graph.build_graph(settings, checkpointer=_SAVER, registry=registry)
    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="How many complaints?")]},
        {"configurable": {"thread_id": thread or str(uuid.uuid4())}},
        context=_context(),
    )
    assert isinstance(result, dict)
    return result


_SAVER = InMemorySaver()


async def test_a_cited_query_id_carries_the_envelopes_sql_trust_and_role(
    gateway_url: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _scripted(monkeypatch, lambda real: [FORGED, real, real])
    stamp = (await _answer(gateway_url)).additional_kwargs
    (cited,) = stamp["data_citations"]  # the forged id dropped, the repeat merged
    assert cited["query_id"] != FORGED
    assert cited["trust"] == "certified"
    assert cited["executed_as"] == ROLE
    assert '"complaints"' in cited["sql"]
    assert [term["id"] for term in cited["terms"]] == ["complaints.complaint_count"]
    assert (cited["row_count"], cited["truncated"]) == (1, False)
    assert stamp["grounded"] is True
    assert stamp["citations"] is None  # no knowledge tool ran


async def test_a_data_run_citing_nothing_it_returned_is_not_grounded(
    gateway_url: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _scripted(monkeypatch, lambda _real: [FORGED])
    stamp = (await _answer(gateway_url)).additional_kwargs
    assert (stamp["data_citations"], stamp["grounded"]) == ([], False)


async def test_an_id_from_an_earlier_run_of_the_thread_is_dropped(
    gateway_url: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread, earlier = str(uuid.uuid4()), []
    _scripted(monkeypatch, lambda real: earlier.append(real) or [real])
    first = (await _answer(gateway_url, thread)).additional_kwargs
    assert first["grounded"] is True
    _scripted(monkeypatch, lambda _real: list(earlier))  # cites only the first run's id
    second = (await _answer(gateway_url, thread)).additional_kwargs
    assert (second["data_citations"], second["grounded"]) == ([], False)


def _tool_message(name: str, artifact: Any, status: str = "success") -> ToolMessage:
    return ToolMessage(content="x", name=name, tool_call_id="c", artifact=artifact, status=status)


def test_only_an_answering_tools_well_formed_artifact_can_be_cited() -> None:
    fields = {
        "source_id": "acme",
        "sql": "SELECT 1",
        "dialect": "postgres",
        "tables": [],
        "terms": [],
        "trust": "exploratory",
        "verified_query": False,
        "executed_as": ROLE,
        "masked_columns": [],
        "row_count": 0,
        "truncated": False,
    }
    messages = [
        _tool_message("data_ask", {"a" * 32: fields}),
        _tool_message("data_ask", {"b" * 32: fields}, status="error"),
        _tool_message("search_knowledge", {"c" * 32: fields}),
        _tool_message("data_query_metric", {"d" * 32: {**fields, "trust": "made up"}}),
    ]
    kept, rejected = data_citations.validate(["a" * 32, "b" * 32, "c" * 32, "d" * 32], messages)
    assert [c.query_id for c in kept] == ["a" * 32]
    assert rejected == 3


async def test_a_refused_leak_keeps_none_of_its_data_citations(
    gateway_url: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The output guard's refusal is stored and returned: the leak's real ids must not ride on."""
    _scripted(monkeypatch, lambda real: [real], text=load_prompt("system/main.md"))
    result = await _run(gateway_url)
    assert result["answer"].data_citations == []
    assert result["messages"][-1].additional_kwargs["data_citations"] == []


@pytest.mark.parametrize(("written", "unmatched"), [("{:,}", 0), ("{:,}0", 1)])
async def test_each_number_in_the_answer_is_checked_against_the_cited_result(
    gateway_url: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    written: str,
    unmatched: int,
) -> None:
    """DG-02.04: a number no cited result holds flags the answer; the flag is stored with it."""

    def text(envelope: dict[str, Any]) -> str:
        count = envelope["result"]["rows"][0][-1]
        return f"In 2025 there were {written.format(count)} complaints."

    _scripted(monkeypatch, lambda real: [real], text=text)
    stamp = (await _answer(gateway_url)).additional_kwargs
    assert (stamp["numbers_checked"], stamp["numbers_unmatched"]) == (1, unmatched)


async def test_a_cited_result_carries_the_envelopes_rows_and_is_stored_with_the_answer(
    gateway_url: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR 0018: the rows a client charts are the gateway's, copied in code, and a reopened
    thread shows the same rows without re-running the query."""
    seen: list[dict[str, Any]] = []

    def text(envelope: dict[str, Any]) -> str:
        seen.append(envelope["result"])
        return "There were some complaints."

    _scripted(monkeypatch, lambda real: [real], text=text)
    thread = str(uuid.uuid4())
    (cited,) = (await _answer(gateway_url, thread)).additional_kwargs["data_citations"]
    (sent,) = seen
    assert cited["result"] == {
        "columns": [
            {"name": c["name"], "type": c["type"], "masked": c.get("masked", False)}
            for c in sent["columns"]
        ],
        "rows": sent["rows"],
        "truncated": sent["truncated"],
    }
    stored = (await _SAVER.aget_tuple({"configurable": {"thread_id": thread}})).checkpoint
    answer = stored["channel_values"]["messages"][-1]
    assert answer.additional_kwargs["data_citations"][0]["result"] == cited["result"]


def _artifact(result: Any) -> dict[str, Any]:
    return {
        "source_id": "acme",
        "sql": "SELECT 1",
        "dialect": "postgres",
        "tables": [],
        "terms": [],
        "trust": "exploratory",
        "verified_query": False,
        "executed_as": ROLE,
        "masked_columns": ["email"],
        "row_count": 1,
        "truncated": False,
        "values": [1, 1],
        "result": result,
    }


def test_a_result_outside_the_gateways_bounds_drops_its_citation() -> None:
    """The agent process re-checks the gateway's bounds: a gateway sending more is not trusted."""
    column = {"name": "n", "type": "number", "masked": False}
    ok = {"columns": [column], "rows": [[1]], "truncated": False}
    masked = {
        "columns": [{"name": "email", "type": "string", "masked": True}],
        "rows": [["***"]],
        "truncated": False,
    }
    results = {
        "a" * 32: ok,
        "b" * 32: None,  # an envelope with no result still cites, with no rows
        "c" * 32: masked,
        "d" * 32: {**ok, "rows": [[1]] * 51},
        "e" * 32: {**ok, "rows": [["x" * 257]]},
        "f" * 32: {**ok, "columns": [{**column, "type": "html"}]},
    }
    messages = [_tool_message("data_ask", {k: _artifact(v)}) for k, v in results.items()]
    kept, rejected = data_citations.validate(list(results), messages)
    assert [c.query_id[0] for c in kept] == ["a", "b", "c"]
    assert rejected == 3
    assert kept[0].result is not None and kept[0].result.rows == [[1]]
    assert kept[1].result is None
    assert kept[2].result is not None and kept[2].result.columns[0].masked is True


def test_the_schemas_bounds_restate_the_gateways() -> None:
    from neuron_agent.data_gateway import envelope
    from neuron_agent.schemas import agent

    assert agent.MAX_RESULT_ROWS == envelope.MAX_ROWS
    assert agent.MAX_RESULT_CELL_CHARS == envelope.MAX_CELL_CHARS


def test_a_result_whose_rows_do_not_match_its_columns_drops_its_citation() -> None:
    result = {
        "columns": [{"name": "n", "type": "number", "masked": False}],
        "rows": [[1, 2]],
        "truncated": False,
    }
    kept, rejected = data_citations.validate(
        ["a" * 32], [_tool_message("data_ask", {"a" * 32: _artifact(result)})]
    )
    assert (kept, rejected) == ([], 1)
