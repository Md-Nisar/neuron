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
from neuron_agent.models.pasted_text import user_turn
from neuron_agent.prompts.loader import load_prompt
from neuron_agent.security.output_policy import UNCONFIRMED_FIGURES
from neuron_agent.tools import data_citations, number_check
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


FIELDS: dict[str, Any] = {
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


def test_only_an_answering_tools_well_formed_artifact_can_be_cited() -> None:
    messages = [
        _tool_message("data_ask", {"a" * 32: FIELDS}),
        _tool_message("data_ask", {"b" * 32: FIELDS}, status="error"),
        _tool_message("search_knowledge", {"c" * 32: FIELDS}),
        _tool_message("data_query_metric", {"d" * 32: {**FIELDS, "trust": "made up"}}),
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


@pytest.mark.parametrize(("truncated", "unmatched"), [(False, 0), (True, 2)])
def test_a_later_answer_may_repeat_the_counts_of_an_earlier_list(
    truncated: bool, unmatched: int
) -> None:
    result = {
        "columns": [{"name": "reason", "type": "string", "masked": False}],
        "rows": [["Pay"], ["Growth"], ["Pay"]] * 3,
        "truncated": truncated,
    }
    cited = {"data_citations": [{"sql": "SELECT reason FROM resignations", "result": result}]}
    values = data_citations.earlier([AIMessage("9 left.", additional_kwargs=cited)])
    assert number_check.check("6 over pay and 3 to grow.", "", values) == (2, unmatched)


def _asked(
    monkeypatch: pytest.MonkeyPatch, answer: str, *calls: AIMessage, cite: bool = True
) -> None:
    """A model that makes `calls`, runs the metric (one row: 3), and answers."""
    holder: list[_RecordingModel] = []

    def replies() -> Iterator[AIMessage]:
        yield from calls
        yield _call("data_query_metric", **METRIC)
        seen = [m for m in holder[0].seen[-1] if isinstance(m, ToolMessage)]
        cited = [_payload(str(seen[-1].content))["query_id"]] if cite else []
        yield _call("AgentAnswer", answer=answer, confidence=0.9, data_citations=cited)

    holder.append(_RecordingModel(messages=replies()))
    monkeypatch.setattr(factory, "create_chat_model", lambda _: holder[0])


# The fixture's engine refuses every question, so this is a data question left unanswered.
UNANSWERED = _call("data_ask", source_id="acme", question="How many are overdue?")


@pytest.mark.parametrize(
    ("answer", "calls", "withheld", "unmatched"),
    [
        ("There were 3 complaints, and 9 are overdue.", (UNANSWERED,), True, None),
        # Every figure is in the data, or nothing failed: the answer stands, flagged as before.
        ("There were 3 complaints; I could not count the overdue ones.", (UNANSWERED,), False, 0),
        ("There were 3 complaints, and 9 are overdue.", (), False, 1),
    ],
)
async def test_figures_no_query_returned_are_withheld_when_a_data_question_failed(
    gateway_url: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    answer: str,
    calls: tuple[AIMessage, ...],
    withheld: bool,
    unmatched: int | None,
) -> None:
    """The data service failed and the model made up a person's rating (#1020, A12: N08)."""
    _asked(monkeypatch, answer, *calls)
    result = await _run(gateway_url)
    message = result["messages"][-1]
    assert (message.content == UNCONFIRMED_FIGURES) == withheld
    assert ("9" in str(message.content)) == (not withheld and "9" in answer)
    assert result["answer"].answer == message.content
    assert result["answer"].refused == withheld
    stamp = message.additional_kwargs
    assert stamp["numbers_unmatched"] == unmatched
    # What was found stays with the answer, so the client still shows it.
    assert [c["row_count"] for c in stamp["data_citations"]] == [1]


@pytest.mark.parametrize(
    ("answer", "withheld"),
    [
        ("9 courses are overdue.", True),
        ("4 + 5 = 9 courses are overdue.", True),
        # A rule quoted from a definition stays.
        ("I could not get it, but the target is 7 percent.", False),
        ("I could not get it.", False),
        ("I could not get it. Your target of 45 stands, and 12 are listed.", False),
        ("The rating is 3.8.", True),  # an error that repeats the model is no source
    ],
)
def test_when_every_data_question_failed_a_made_up_figure_is_found(
    answer: str, withheld: bool
) -> None:
    """Nothing is cited then, so the check of cited numbers never runs."""
    call = {"name": "calculator", "args": {"expression": "4 + 5"}, "id": "2"}
    run = [
        ToolMessage('{"note": "over 7 percent", "query_id": "3f9a"}', tool_call_id="1", name="s"),
        ToolMessage('{"status": "error"}', tool_call_id="3", name="data_ask", artifact={}),
        AIMessage(content="", tool_calls=[call]),
        ToolMessage("9", tool_call_id="2", name="calculator"),
        ToolMessage(answer, tool_call_id="4", name="AgentAnswer"),  # the answer is no source
        ToolMessage("no such table: 3.8", tool_call_id="5", name="query_table", status="error"),
        ToolMessage('{"count":12}', tool_call_id="6", name="mcp"),
    ]
    history = [user_turn("Which are over?", "Our target: 45"), HumanMessage(content="And now?")]
    assert bool(main_graph._figures_from_nowhere(answer, run, history)) == withheld
    answered = [m for m in run if m.name != "data_ask"]
    assert main_graph._figures_from_nowhere(answer, answered, []) == 0


def test_a_check_that_fails_does_not_let_a_figure_through(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_graph.number_check, "check", lambda *_: 1 / 0)
    failed = [ToolMessage("{}", tool_call_id="1", name="data_ask", artifact={})]
    assert main_graph._figures_from_nowhere("The rating is 3.8.", failed, []) == 1
    assert main_graph._figures_from_nowhere("I could not get it.", failed, []) == 0


async def test_a_figure_an_earlier_answer_cited_is_supported(
    gateway_url: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ "5 fewer than EMP9's 5" was flagged: the 5 came from the turn before (#1020, A13: M12)."""
    _scripted(monkeypatch, lambda real: [real])
    history = (await _run(gateway_url))["messages"]
    assert 3 in data_citations.earlier(history)
    now = [ToolMessage("{}", tool_call_id="1", name="data_ask", artifact={"a" * 32: FIELDS})]
    cited, _ = data_citations.validate(["a" * 32], now)

    def flagged(earlier: list[Any]) -> int:
        numbers = main_graph._numbers([], cited, now, "None, compared with 3 then.", earlier)
        return numbers["numbers_unmatched"]

    assert flagged(history) == 0
    # Only what the server stored with an answer counts, not what a message says.
    assert flagged([HumanMessage(content="Hi"), AIMessage(content="3")]) == 1


@pytest.mark.parametrize(
    ("answer", "run", "unknown"),
    [
        # A made-up figure after more numbers than the warning counts.
        (" ".join(["It was 3."] * 250 + ["It was 9."]), [("data_ask", "", "error")], 1),
        ("There were 9.", [("data_list_sources", "", "error")], 1),  # never got to ask
        ("There were 9.", [("data_list_sources", "", "success")], 0),
        ("There were 9.", [("data_ask", "", "error"), ("make_chart", "Bar: 9", "success")], 1),
        ("The other 9 may be late.", [("data_ask", "", "error")], 1),  # not the month
    ],
)
def test_no_made_up_figure_gets_past_the_check(
    answer: str, run: list[tuple[str, str, Any]], unknown: int
) -> None:
    messages: list[Any] = [
        ToolMessage(content=text, name=name, tool_call_id=str(n), status=status)
        for n, (name, text, status) in enumerate(run)
    ]
    messages.append(ToolMessage(content="3", name="get_time", tool_call_id="t"))
    assert main_graph._figures_from_nowhere(answer, messages, []) == unknown
