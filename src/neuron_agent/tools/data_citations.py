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

from neuron_agent.schemas.agent import DataCitation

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


def answered(run_messages: Sequence[BaseMessage]) -> bool:
    """Whether the run called an answering data tool."""
    return any(
        call["name"] in ANSWERING_TOOLS
        for message in run_messages
        if isinstance(message, AIMessage)
        for call in message.tool_calls
    )
