# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Builds the envelope `ask` and `query_metric` return (handoff C2, amendment A1, ADR 0016
decision 6; DG-01.11, #688).

Nothing an engine writes reaches the envelope as free text, with one stated exception. What
may reach it:
- rows from the database, as typed cells, each string cut to 256 characters;
- column names that are a certified term's name, or else the name the validator built from what
  the column reads (`validator.labels`: `COUNT(e.employee_id) AS resignations` is
  `count_employee_id`, never the alias). A registry column's name the statement wrote stays only
  when the validator could name no output (a `UNION`); any other name becomes `column_<n>`;
- references that name a certified term of the source's semantic model, or a definition its
  workspace wrote, marked as not certified (others are dropped);
- the tables the statement read and the `pii` columns it only counted, as the validator
  reported them;
- engine names, a role name and ids that are plain tokens from configuration.

The exception is `explain.sql`, the exact statement that ran: it is re-emitted by the validator
without comments, but its aliases and string literals were written by the engine. Neuron's
tools frame it as untrusted, as they do cell values, which a statement can also select.

The trust label follows from where the SQL came from, never from the engine: `certified` for
verified queries and metrics, `exploratory` for SQL an engine wrote. The serialised envelope
never exceeds 12,000 bytes: rows are dropped from the end, and `truncated` set, until it fits.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from neuron_agent.data_gateway.contract import (
    Clarify,
    ClarifyOption,
    Column,
    EngineInfo,
    Envelope,
    Explain,
    Governance,
    ReasonCode,
    Result,
    SemanticRef,
    Status,
    Trust,
)
from neuron_agent.data_gateway.executor import Rows
from neuron_agent.data_gateway.semantic import Term
from neuron_agent.data_gateway.validator import Catalog, Verdict

MAX_BYTES = 12_000
MAX_CELL_CHARS = 256
MAX_REFS = 20
MAX_CLARIFY_OPTIONS = 5
_TOKEN = re.compile(r"[a-z0-9][a-z0-9_.-]{0,62}")
_SAFE_DIGITS = 15
_CENTS = 3  # the units digit and two decimal places
MAX_ROWS = 50

Cell = str | int | float | bool | None
CellType = Literal["string", "number", "boolean", "date", "timestamp", "null"]


class Origin(StrEnum):
    """Where the SQL came from; it alone decides the trust label."""

    ENGINE = "engine"  # `ask`
    VERIFIED_QUERY = "verified_query"
    METRIC = "metric"


_CERTIFIED = frozenset({Origin.VERIFIED_QUERY, Origin.METRIC})  # a new origin is exploratory


def answer(
    *,
    query_id: str,
    source_id: str,
    origin: Origin,
    verdict: Verdict,
    rows: Rows,
    max_rows: int,
    refs: Sequence[str],
    terms: Mapping[str, Term],
    catalog: Catalog,
    executed_as: str,
    engine: tuple[str, str] | None = None,
    timing_ms: int = 0,
    row_limited: bool = True,
) -> Envelope:
    """An `ok` envelope for rows that ran, at most `MAX_BYTES` once serialised."""
    if verdict.statement is None:
        raise ValueError("only a statement that passed the validator has an answer")
    if not 1 <= max_rows <= MAX_ROWS:
        raise ValueError("max_rows is out of range")
    _tokens(query_id, source_id, executed_as)
    registry = {column for table in verdict.tables for column in catalog.tables.get(table, {})}
    names = _names(
        rows.columns, {t.name for t in terms.values() if t.certified}, registry, verdict.labels
    )
    converted = [[_cell(value) for value in row] for row in rows.rows[:max_rows]]
    cells = [[cell for cell, _ in row] for row in converted]
    cut = rows.truncated or len(rows.rows) > max_rows
    cut = cut or any(was_cut for row in converted for _, was_cut in row)
    envelope = Envelope(
        status=Status.OK,
        query_id=query_id,
        source_id=source_id,
        engine=_engine(engine),
        result=Result(
            columns=[
                Column(name=n, type=_type(rows.rows[:max_rows], cells, i))
                for i, n in enumerate(names)
            ],
            rows=cells,
            row_count=len(cells),
            truncated=cut,
        ),
        explain=Explain(
            sql=verdict.statement.sql,
            dialect="postgres",
            tables=list(verdict.tables),
            semantic_refs=_refs(refs, terms),
            verified_query=origin is Origin.VERIFIED_QUERY,
            trust=Trust.CERTIFIED if origin in _CERTIFIED else Trust.EXPLORATORY,
        ),
        governance=Governance(
            executed_as=executed_as,
            masked_columns=list(verdict.counted),
            row_limited=row_limited,
        ),
        timing_ms=max(0, timing_ms),
    )
    return _fit(envelope)


def _names(
    columns: Sequence[str],
    term_names: set[str],
    registry: set[str],
    labels: Sequence[str | None],
) -> list[str]:
    """Each column's name, never engine text:
    - a certified term's name stays (`query_metric` names its outputs so);
    - otherwise the validator's label for its position, if no other column has that name;
    - otherwise a registry column's name, only where the statement could not be named at all
      (`SELECT COUNT(*) AS region_id` is `count`, not `region_id`);
    - otherwise `column_<i>`."""
    aligned = len(labels) == len(columns)
    stays = term_names if aligned else term_names | registry
    names: list[str | None] = [n if n in stays else None for n in columns]
    for i, label in enumerate(labels if aligned else ()):
        if names[i] is None and label is not None and label not in names:
            names[i] = label
    return [n if n is not None else f"column_{i}" for i, n in enumerate(names)]


def refusal(
    status: Status,
    reason: ReasonCode,
    *,
    query_id: str,
    source_id: str,
    clarify: Sequence[str] = (),
    terms: Mapping[str, Term] | None = None,
    engine: tuple[str, str] | None = None,
) -> Envelope:
    """An envelope with no result: a status, a reason code and, when the question needs
    clarifying, the certified terms it could mean."""
    if status is Status.OK:
        raise ValueError("a refusal is never ok")
    _tokens(query_id, source_id)
    options = [
        ClarifyOption(semantic_ref=ref.id) for ref in _refs(clarify, terms or {}) if ref.certified
    ][:MAX_CLARIFY_OPTIONS]
    if status is Status.NEEDS_CLARIFICATION and not options:
        status = Status.NO_ANSWER  # nothing certified to offer
    return Envelope(
        status=status,
        reason_code=reason,
        query_id=query_id,
        source_id=source_id,
        engine=_engine(engine),
        clarify=Clarify(options=options) if status is Status.NEEDS_CLARIFICATION else None,
    )


def _fit(envelope: Envelope) -> Envelope:
    if _size(envelope) <= MAX_BYTES:
        return envelope
    if envelope.result is None:
        raise ValueError("only an envelope with a result is cut to fit")
    result = envelope.result
    rows = list(result.rows)

    def cut(count: int) -> Envelope:
        kept = rows[:count]
        smaller = result.model_copy(update={"rows": kept, "row_count": count, "truncated": True})
        return envelope.model_copy(update={"result": smaller})

    # The size grows with the rows kept, so a binary search finds the most that fit with a
    # few serialisations rather than one per dropped row.
    best: Envelope | None = None
    low, high = 0, len(rows) - 1
    while low <= high:
        middle = (low + high) // 2
        candidate = cut(middle)
        if _size(candidate) <= MAX_BYTES:
            best, low = candidate, middle + 1
        else:
            high = middle - 1
    if best is not None:
        return best
    # Even with no rows the statement is too long to show exactly: answer nothing.
    return Envelope(
        status=Status.ERROR,
        reason_code=ReasonCode.INTERNAL,
        query_id=envelope.query_id,
        source_id=envelope.source_id,
    )


def _size(envelope: Envelope) -> int:
    """The size in the largest form a reader may re-serialise it to: ASCII with escapes."""
    return len(json.dumps(envelope.model_dump(mode="json"), ensure_ascii=True))


def _tokens(*values: str) -> None:
    if not all(_TOKEN.fullmatch(value) for value in values):
        raise ValueError("ids and role names are configuration, not engine output")


def _cell(value: Any) -> tuple[Cell, bool]:
    """A typed cell, and whether a string was cut to fit."""
    if value is None or isinstance(value, bool):
        return value, False
    if isinstance(value, Decimal):
        if not value.is_finite():
            return None, False
        integral = value == value.to_integral_value()
        # Past a double, maybe past `int` printing, or too large for a double to keep its cents
        # (99999999999999.99): as text. A ratio's long fraction stays a number.
        if value.adjusted() >= _SAFE_DIGITS or (
            not integral and value.adjusted() + _CENTS > _SAFE_DIGITS
        ):
            text = str(value)
            return text[:MAX_CELL_CHARS], len(text) > MAX_CELL_CHARS
        if integral:
            value = int(value)
    if isinstance(value, int):
        return (value, False) if abs(value) < 2**53 else (str(value), False)  # JSON precision
    if isinstance(value, (float, Decimal)):
        number = float(value)
        return (number if math.isfinite(number) else None), False
    if isinstance(value, (date, datetime)):
        return value.isoformat(), False
    text = str(value)
    return text[:MAX_CELL_CHARS], len(text) > MAX_CELL_CHARS


def _type(raw: list[tuple[Any, ...]], cells: list[list[Cell]], index: int) -> CellType:
    kinds = {type(row[index]) for row in cells if row[index] is not None}
    originals = {type(row[index]) for row in raw if row[index] is not None}
    if not kinds:
        return "null"
    if kinds == {bool}:
        return "boolean"
    if kinds <= {int, float} or originals <= {int, float, Decimal}:
        return "number"  # a Decimal sent as text to stay exact is still a number
    if originals == {date}:
        return "date"
    if originals == {datetime}:
        return "timestamp"
    return "string"


def _refs(ids: Sequence[str], terms: Mapping[str, Term]) -> list[SemanticRef]:
    seen: list[SemanticRef] = []
    for term_id in ids:
        term = terms.get(term_id) if isinstance(term_id, str) else None
        if term is not None and term.id not in {r.id for r in seen}:
            seen.append(
                SemanticRef(id=term.id, name=term.name, kind=term.kind, certified=term.certified)
            )
    return seen[:MAX_REFS]


def _engine(engine: tuple[str, str] | None) -> EngineInfo | None:
    if engine is None:
        return None
    adapter, version = engine
    if not (_TOKEN.fullmatch(adapter) and _TOKEN.fullmatch(version)):
        raise ValueError("engine names and versions are configuration, not engine output")
    return EngineInfo(adapter=adapter, version=version)
