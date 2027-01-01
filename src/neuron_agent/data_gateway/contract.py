# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The Data Gateway contract, version 1.1 (handoff C2 with amendments A1 and A5; ADR 0016).

Requests and responses for the four operations. Neuron's data tools may import this module and
nothing else from `data_gateway/`. Every model forbids unknown fields, and request fields are
bounded. No response field carries prose written by an engine or a model, with one exception:
`Explain.sql` is the statement that ran, re-emitted by the validator, but its aliases and
string literals were written by an engine. The other free strings (term definitions, source
descriptions, `executed_as`) come from the gateway's configuration. Neuron's tools treat all of
them, and every cell value, as untrusted.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

CONTRACT_VERSION: Final = "1.1"
SourceId = Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")
# Names of metrics and dimensions: identifiers, never free text.
Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.]{0,99}$")]
# Strict, so a left-to-right union keeps JSON `true` a bool rather than reading it as the int 1.
Scalar = Annotated[str, Field(max_length=200)] | StrictBool | StrictInt | float


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Status(StrEnum):
    OK = "ok"
    NO_ANSWER = "no_answer"
    NEEDS_CLARIFICATION = "needs_clarification"
    DENIED = "denied"
    DISABLED = "disabled"
    ERROR = "error"


# The caller's own wait for the reply, in whole milliseconds (DG-10): the gateway's model calls
# for the request end before it, so no work outlives the caller. Absent, the engine's timeout
# alone applies.
DEADLINE_HEADER = "Neuron-Deadline-Ms"


class ReasonCode(StrEnum):
    """A fixed enumeration: the only explanation the gateway ever gives."""

    INVALID_REQUEST = "invalid_request"
    UNAUTHENTICATED = "unauthenticated"
    TOOL_FORBIDDEN = "tool_forbidden"
    SOURCE_FORBIDDEN = "source_forbidden"
    NO_DATA_ROLE = "no_data_role"
    NOT_IN_DATA = "not_in_data"
    OUT_OF_SCOPE = "out_of_scope"
    AMBIGUOUS_TERM = "ambiguous_term"
    AMBIGUOUS_METRIC = "ambiguous_metric"
    VALIDATION_FAILED = "validation_failed"
    TIMEOUT = "timeout"
    FEATURE_DISABLED = "feature_disabled"
    INTERNAL = "internal"


class Trust(StrEnum):
    """Amendment A1: certified for verified queries and metrics, exploratory for `ask`."""

    CERTIFIED = "certified"
    EXPLORATORY = "exploratory"


# --- Requests ---------------------------------------------------------------------------


class SearchSemanticsRequest(_Model):
    source_id: str = SourceId
    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=5, ge=1, le=10)


class AskRequest(_Model):
    source_id: str = SourceId
    question: str = Field(min_length=1, max_length=1000)
    max_rows: int = Field(default=20, ge=1, le=50)
    # The user's own message the question was taken from (DG-02.08): set by Neuron's tool from
    # the run, never by the model, so the engine can clarify or refuse on what was really asked.
    user_message: str | None = Field(default=None, min_length=1, max_length=4000)
    # Whether a knowledge search found passages earlier in the run (DG-02.10): set by Neuron's
    # tool from the run, never by the model. A term the user's documents define is then not
    # asked back on the user's words alone; out-of-scope questions are still refused.
    passages_found: StrictBool = False
    # The user's own messages before that one, oldest first (#1020, A3): set like it. They only
    # tell what a follow-up such as "And in November?" refers to.
    earlier_messages: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(
        default_factory=list, max_length=3
    )


class FilterOp(StrEnum):
    """Amendment A5: a closed set; values are typed and escaped by the gateway."""

    EQ = "eq"
    NE = "ne"
    IN = "in"
    NOT_IN = "not_in"
    LT = "lt"
    LTE = "lte"
    GT = "gt"
    GTE = "gte"
    BETWEEN = "between"


class MetricFilter(_Model):
    dimension: Name
    op: FilterOp
    value: Scalar | Annotated[list[Scalar], Field(max_length=50)] = Field(
        union_mode="left_to_right"
    )


class MeasureFilter(_Model):
    """Keeps the groups whose metric value compares so to `value` (`> 20`)."""

    op: Literal["lt", "lte", "gt", "gte"]
    value: StrictInt | Annotated[float, Field(strict=True, allow_inf_nan=False)]


class TimeRange(_Model):
    start: date
    end: date


class QueryMetricRequest(_Model):
    source_id: str = SourceId
    metric: Name
    dimensions: list[Name] = Field(default_factory=list, max_length=4)
    filters: list[MetricFilter] = Field(default_factory=list, max_length=6)
    measure_filter: MeasureFilter | None = None
    time_grain: Literal["day", "week", "month", "quarter", "year"] | None = None
    time_range: TimeRange | None = None
    limit: int = Field(default=20, ge=1, le=50)
    # As on `AskRequest` (DG-02.08, DG-02.10): set by Neuron's tool from the run, not the model.
    user_message: str | None = Field(default=None, min_length=1, max_length=4000)
    passages_found: StrictBool = False
    # The user's own messages before that one, oldest first (#1020, A3): set like it. They only
    # tell what a follow-up such as "And in November?" refers to.
    earlier_messages: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(
        default_factory=list, max_length=3
    )


# --- Responses --------------------------------------------------------------------------


class _Response(_Model):
    contract_version: Literal["1.1"] = CONTRACT_VERSION
    status: Status
    reason_code: ReasonCode | None = None


class Source(_Model):
    source_id: str
    title: str
    description: str
    capabilities: list[Literal["ask", "metrics"]]


class SourceList(_Response):
    sources: list[Source] = Field(default_factory=list)


class SemanticTerm(_Model):
    id: str
    name: str
    kind: Literal["metric", "dimension", "entity"]
    definition: str
    synonyms: list[str] = Field(default_factory=list)


class SemanticSearchResult(_Response):
    terms: list[SemanticTerm] = Field(default_factory=list)


class Column(_Model):
    name: str
    type: Literal["string", "number", "boolean", "date", "timestamp", "null"]
    semantic_ref: str | None = None
    masked: bool = False


class Result(_Model):
    columns: list[Column]
    rows: list[list[str | int | float | bool | None]]
    row_count: int
    truncated: bool


class SemanticRef(_Model):
    id: str
    name: str
    kind: Literal["metric", "dimension", "entity"]
    certified: bool


class Explain(_Model):
    sql: str
    dialect: Literal["postgres"]
    tables: list[str]
    semantic_refs: list[SemanticRef]
    verified_query: bool
    trust: Trust
    # The rows have no date, so the period the question names limits nothing.
    undated: Literal[True] | None = Field(default=None, exclude_if=lambda value: value is None)


class ClarifyOption(_Model):
    semantic_ref: str


class Clarify(_Model):
    options: list[ClarifyOption]


class EngineInfo(_Model):
    adapter: str
    version: str


class Governance(_Model):
    executed_as: str
    read_only: Literal[True] = True
    masked_columns: list[str] = Field(default_factory=list)
    # Whether the caller's data role may be missing rows of a table the statement read, so its
    # sums and counts may not be the whole figure. True unless the source's file says otherwise.
    row_limited: bool = True


class Envelope(_Response):
    """The answer to `ask` and `query_metric`."""

    query_id: str | None = None
    source_id: str | None = None
    engine: EngineInfo | None = None
    result: Result | None = None
    explain: Explain | None = None
    clarify: Clarify | None = None
    governance: Governance | None = None
    timing_ms: int | None = None


class ErrorResponse(_Response):
    """A refused request: only a status and a reason code, never the input echoed back."""
