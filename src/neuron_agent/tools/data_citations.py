# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Data citations the server can vouch for (DG-02.03, ADR 0016 amendment "data citations").

`data_ask` and `data_query_metric` keep each `ok` envelope beside their reply, in the tool
message's artifact, which the model never sees. The answer lists `query_id`s, and only those an
answering tool returned in this run are kept, resolved from that artifact: an id the model made
up, copied from text or remembered from an earlier run matches nothing.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from pydantic import ValidationError

from neuron_agent.schemas.agent import AgentAnswer, DataCitation
from neuron_agent.tools import number_check
from neuron_agent.tools.calculator import calculator

ANSWERING_TOOLS = ("data_ask", "data_query_metric")
CHART_TOOL = "make_chart"


def returned(messages: Sequence[Any]) -> dict[str, dict[str, Any]]:
    """The `query_id`s an answering tool returned in `messages`, each with what it stands for."""
    found: dict[str, dict[str, Any]] = {}
    for message in messages:
        if (
            isinstance(message, ToolMessage)
            and message.name in ANSWERING_TOOLS
            and message.status != "error"
            and isinstance(message.artifact, dict)
        ):
            found.update(message.artifact)
    return found


def validate(
    query_ids: Sequence[str], run_messages: Sequence[BaseMessage]
) -> tuple[list[DataCitation], int]:
    """The listed data citations this run returned, resolved, in the order listed and without
    repeats; and how many listed ids were rejected."""
    known = returned(run_messages)
    charts = _charts(run_messages)
    kept: dict[str, DataCitation] = {}
    rejected = 0
    for query_id in query_ids:
        if query_id in kept:
            continue
        try:
            fields = {k: v for k, v in known[query_id].items() if k != "values"}
            chart = charts.get(query_id) if fields.get("result") else None
            kept[query_id] = DataCitation(query_id=query_id, chart=chart, **fields)
        except (KeyError, TypeError, ValidationError):
            rejected += 1
    return list(kept.values()), rejected


def _charts(messages: Sequence[BaseMessage]) -> dict[str, dict[str, Any]]:
    """The latest chart `make_chart` passed for each `query_id` in `messages` (ADR 0019)."""
    found: dict[str, dict[str, Any]] = {}
    for message in messages:
        if (
            isinstance(message, ToolMessage)
            and message.name == CHART_TOOL
            and message.status != "error"
            and isinstance(message.artifact, dict)
        ):
            found.update(message.artifact)
    return found


def values(cited: Sequence[DataCitation], run_messages: Sequence[BaseMessage]) -> list[object]:
    """The result cells and row counts of the data replies `cited` (DG-02.04)."""
    known = returned(run_messages)
    found: list[object] = []
    for citation in cited:
        cells = known[citation.query_id].get("values")
        found.extend(cells if isinstance(cells, list) else [])
    return found


def earlier(history: Sequence[BaseMessage]) -> list[object]:
    """The cells, totals and rows per value of the results earlier answers of the thread cited,
    of data or a spreadsheet: a follow-up compares with them. Only stored citations count, never
    the text."""
    found: list[object] = []
    for message in history:
        if not isinstance(message, AIMessage):
            continue
        for key in ("data_citations", "citations"):
            for citation in message.additional_kwargs.get(key) or ():
                if result := citation.get("result"):
                    found.extend(cell for row in result["rows"] for cell in row)
                    if not result["truncated"]:
                        columns = [(c["name"], c["type"]) for c in result["columns"]]
                        sql = citation.get("sql") or ""
                        counts = number_check.rows_per_value(columns, result["rows"], sql)
                        found.extend(number_check.totals(result["rows"]))
                        found.extend(n for values in counts.values() for n in values.values())
    return found


# Whose text is not read by `seen`: the answer itself, arithmetic, which is only as good as its
# inputs, a chart's report, which can repeat the model's words, and a data reply, whose artifact
# holds its cells (the text adds ids and versions).
_NOT_READ = (AgentAnswer.__name__, calculator.name, CHART_TOOL, *ANSWERING_TOOLS)
_LOOKUP_TOOLS = ("data_list_sources", "data_search_semantics")


def seen(run_messages: Sequence[BaseMessage]) -> list[object]:
    """Every number the run's tools returned, cited or not."""
    found: list[object] = []
    for message in run_messages:
        if not isinstance(message, ToolMessage) or message.status == "error":
            continue  # an error can repeat what the model wrote
        if message.name not in _NOT_READ:
            found += number_check.stated(str(message.content))
        if isinstance(message.artifact, dict):
            for ref in message.artifact.values():
                found += ref.get("values", ()) if isinstance(ref, dict) else ()
    return found


def unanswered(run_messages: Sequence[BaseMessage]) -> bool:
    """Whether a call to an answering data tool came back without an answer, or the look-up
    before one failed."""
    return any(
        isinstance(message, ToolMessage)
        and (
            (message.name in ANSWERING_TOOLS and not message.artifact)
            or (message.name in (*ANSWERING_TOOLS, *_LOOKUP_TOOLS) and message.status == "error")
        )
        for message in run_messages
    )


def answered(run_messages: Sequence[BaseMessage]) -> bool:
    """Whether the run called an answering data tool."""
    return any(
        call["name"] in ANSWERING_TOOLS
        for message in run_messages
        if isinstance(message, AIMessage)
        for call in message.tool_calls
    )
