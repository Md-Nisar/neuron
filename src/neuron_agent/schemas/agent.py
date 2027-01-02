# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Typed API and structured-output schemas."""

from __future__ import annotations

import unicodedata
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    computed_field,
    field_validator,
    model_validator,
)

from neuron_agent.schemas.knowledge import ExportedKnowledgeBase, KnowledgeErasureResponse

# The longest conversation title, set from the first message or by `PATCH /v1/threads/{id}`.
TITLE_MAX_CHARS = 80


# RAG-04.04: the knowledge bases a run may search. It only narrows what the caller can read; an
# id the caller cannot read is ignored, as an unknown one is.
KnowledgeBaseIds = Annotated[list[uuid.UUID] | None, Field(min_length=1, max_length=10)]


class AgentRequest(BaseModel):
    """Agent invocation request."""

    model_config = ConfigDict(extra="forbid")

    # max_length is the absolute ceiling (matches Settings.max_prompt_chars upper
    # bound); the actually configured limit is enforced by validate_user_message.
    message: str = Field(min_length=1, max_length=200_000)
    # Someone else's words the user pasted, such as an email: untrusted (ADR 0020). The
    # configured limit covers it and `message` together.
    pasted_text: str | None = Field(default=None, min_length=1, max_length=200_000)
    thread_id: str | None = Field(default=None, max_length=255)
    user_id: str | None = Field(default=None, max_length=128)
    knowledge_base_ids: KnowledgeBaseIds = None

    @field_validator("thread_id")
    @classmethod
    def require_uuid_thread_id(cls, value: str | None) -> str | None:
        """Thread IDs are server-minted UUIDs; normalize to the canonical lowercase form."""
        if value is None:
            return None
        try:
            return str(uuid.UUID(value))
        except ValueError as exc:
            raise ValueError("thread_id must be a UUID") from exc


class AgentAnswer(BaseModel):
    """Structured response contract for application consumers."""

    answer: str = Field(
        min_length=1,
        description=(
            "The answer to the user. Never a plan or a next step such as 'Let me check': to use "
            "a tool, call it instead of answering."
        ),
    )
    used_tools: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    refused: bool = Field(
        default=False,
        description="True when the request was declined or the data is not available to you.",
    )
    clarification_needed: bool = Field(
        default=False,
        description="True when the answer asks the user for missing detail instead of answering.",
    )
    citations: list[str] = Field(
        default_factory=list,
        description="The cite_id of each knowledge passage the answer relies on.",
    )
    data_citations: list[str] = Field(
        default_factory=list,
        description="The query_id of each data reply the answer relies on.",
    )
    not_in_documents: bool = Field(
        default=False,
        description=(
            "True when you searched the user's knowledge bases and they do not answer the "
            "question. The answer then cites nothing."
        ),
    )


class DataTerm(BaseModel):
    """A term a data citation's statement used: a metric, dimension or entity."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    kind: Literal["metric", "dimension", "entity"]
    # Off for a definition that a workspace wrote. Older stored answers only had certified ones.
    certified: bool = True


# The gateway's own bounds on a result (`data_gateway/envelope.py`), restated here because the
# agent process never imports the gateway: a citation whose result exceeds them is dropped.
MAX_RESULT_ROWS = 50
MAX_RESULT_CELL_CHARS = 256
MAX_RESULT_COLUMNS = 50  # the gateway's 12,000-byte bound allows no more in practice

DataCell = (
    Annotated[str, StringConstraints(max_length=MAX_RESULT_CELL_CHARS)] | int | float | bool | None
)


class DataResultColumn(BaseModel):
    """A column of a cited result. `name` is the database's or `column_<i>`: user text."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=MAX_RESULT_CELL_CHARS)
    type: Literal["string", "number", "boolean", "date", "timestamp", "null"]
    masked: bool


class DataResult(BaseModel):
    """The rows a citation stands for (ADR 0018): the gateway's result, or `query_table`'s, copied
    in code. Cells are database or file values: render them as text only."""

    model_config = ConfigDict(extra="forbid")

    columns: list[DataResultColumn] = Field(max_length=MAX_RESULT_COLUMNS)
    rows: list[list[DataCell]] = Field(max_length=MAX_RESULT_ROWS)
    truncated: bool

    @model_validator(mode="after")
    def _rows_match_columns(self) -> DataResult:
        if any(len(row) != len(self.columns) for row in self.rows):
            raise ValueError("every row has one cell per column")
        return self


class Citation(BaseModel):
    """A passage an answer cites, validated by the server (RAG-05.01). `cite_id` is opaque and
    valid only in its run; `title` and `headings` are user text. No passage text: clients
    fetch it from the chunk route, which checks access each time. A table `query_table` read
    (RAG-11.01) has no chunk: `chunk_id` is None, `table` names the sheet or table, and `result`
    holds the rows the query returned (ADR 0018 amendment "uploaded tables"), copied in code from
    the tool's reply: its names and cells are user text. `sql` is the query that returned them,
    set only with `result`: the model wrote it, so render it as text only."""

    cite_id: str
    doc_id: uuid.UUID
    chunk_id: uuid.UUID | None
    title: str | None
    headings: list[str]
    page_start: int | None
    page_end: int | None
    # A web page's (RAG-10.02): the URL it was fetched from, and when; None for a file. The URL
    # is user text: show it as text or a plain link, never as markup.
    source_url: str | None = None
    fetched_at: datetime | None = None
    table: str | None = None  # user text, as `title`
    result: DataResult | None = None  # a table's only
    sql: str | None = None


class DataCitation(BaseModel):
    """A data reply an answer cites, validated by the server (DG-02.03, ADR 0016 amendment).
    Every field is from the gateway's `ok` envelope, kept beside the run's tool message; none
    from the model. `sql` is the statement the gateway ran, under the role `executed_as`.
    `sql` and `terms` can hold text from the user's question: render them as text only.
    `result` holds the rows themselves (ADR 0018), so a client can show them as a table or a
    chart; it is null when the envelope had none. `chart` is the Flint chart the model chose
    for those rows (ADR 0019), as `make_chart` checked it, without data: its text is the
    model's, so render it as text only. Null when no chart was made."""

    model_config = ConfigDict(extra="forbid")

    query_id: str
    source_id: str
    sql: str
    dialect: str
    tables: list[str]
    terms: list[DataTerm]  # the terms the statement used
    trust: Literal["certified", "exploratory"]
    verified_query: bool
    executed_as: str
    masked_columns: list[str]
    # The person may not see every row of the tables read, so a total here may be partial. Kept
    # with the answer; an answer stored before this field says nothing about it.
    row_limited: bool = False
    # The records have no date for the period the question names, so it limits nothing.
    undated: bool = False
    row_count: int
    truncated: bool
    result: DataResult | None = None
    chart: dict[str, Any] | None = None


class CitationFields(BaseModel):
    """An answer's citations (RAG-05.02, DG-02.03). `citations` is set when the run searched or
    read knowledge, `data_citations` when a data tool answered; `grounded` is then whether any
    citation of either kind was kept. All null otherwise. With a data citation or one of a
    spreadsheet kept, `numbers_checked` counts the numbers in the answer compared with what the
    citations hold and `numbers_unmatched` those neither they nor earlier cited results hold, nor
    a calculation from them (DG-02.04): such an answer is flagged, not hidden. `plain_links` is
    true when the conversation had read a workspace's own database and something else (ADR 0024
    decision 15): show the answer's links as text, never to click."""

    citations: list[Citation] | None = None
    data_citations: list[DataCitation] | None = None
    numbers_checked: int | None = None
    numbers_unmatched: int | None = None
    citation_schema_version: Literal[1] | None = None
    grounded: bool | None = None
    plain_links: bool | None = None


class AgentResponse(CitationFields):
    """HTTP response payload for a run that finished."""

    status: Literal["completed"] = "completed"
    request_id: str
    thread_id: str
    run_id: str | None = None
    answer: str
    used_tools: list[str]
    confidence: float
    refused: bool = False
    clarification_needed: bool = False


class PendingAction(BaseModel):
    """A tool call waiting for a decision, exactly as the model made it."""

    name: str
    args: dict[str, Any]


class ApprovalRequest(BaseModel):
    """What the caller is asked to decide. One decision covers every action listed."""

    approval_id: str
    actions: list[PendingAction]
    allowed_decisions: list[Literal["approve", "reject"]]


class ApprovalRequiredResponse(BaseModel):
    """HTTP response payload for a run that paused before a tool that needs approval."""

    status: Literal["approval_required"] = "approval_required"
    request_id: str
    thread_id: str
    approval: ApprovalRequest


class ApprovalDecisionRequest(BaseModel):
    """`POST /v1/threads/{thread_id}/approvals/{approval_id}` body."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]
    # Not stored with the thread: a client that narrowed the run sends it again to continue it.
    knowledge_base_ids: KnowledgeBaseIds = None


class RenameThreadRequest(BaseModel):
    """`PATCH /v1/threads/{thread_id}` body."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(max_length=200)

    @field_validator("title")
    @classmethod
    def _plain_title(cls, value: str) -> str:
        return plain_title(value)


def plain_title(value: str) -> str:
    """Whitespace collapsed, 1 to 80 characters, no control or invisible characters."""
    if any(unicodedata.category(c)[0] == "C" for c in value if c not in "\t\n\r"):
        raise ValueError("title contains control or invisible characters")
    title = " ".join(value.split())
    if not 1 <= len(title) <= TITLE_MAX_CHARS:
        raise ValueError(f"title must be 1 to {TITLE_MAX_CHARS} characters")
    return title


POSITIVE_REASONS = ("helpful", "accurate")
NEGATIVE_REASONS = ("inaccurate", "unhelpful", "unsafe", "other")
FeedbackReason = Literal["helpful", "accurate", "inaccurate", "unhelpful", "unsafe", "other"]


class FeedbackRequest(BaseModel):
    """`POST /v1/threads/{thread_id}/runs/{run_id}/feedback` body. A score and a fixed reason:
    free text is not accepted."""

    model_config = ConfigDict(extra="forbid")

    score: Literal[-1, 1]
    reason: FeedbackReason | None = None

    @field_validator("score", mode="before")
    @classmethod
    def _not_a_bool(cls, value: object) -> object:
        """`true` equals 1 in Python; a score is a number."""
        if isinstance(value, bool):
            raise ValueError("score must be -1 or 1")
        return value

    @model_validator(mode="after")
    def _reason_fits_the_score(self) -> FeedbackRequest:
        allowed = POSITIVE_REASONS if self.score > 0 else NEGATIVE_REASONS
        if self.reason is not None and self.reason not in allowed:
            raise ValueError("reason does not fit the score")
        return self


class FeedbackResponse(BaseModel):
    """The rating that stands for the run (the first one, if it was rated before)."""

    run_id: str
    score: Literal[-1, 1]
    reason: FeedbackReason | None = None


class ThreadTitleResponse(BaseModel):
    thread_id: str
    title: str


class ToolCallRecord(BaseModel):
    """A tool call the assistant made: its name, a bounded summary of the arguments and how it
    ended. Never the tool's output."""

    name: str
    summary: str
    status: Literal["pending", "completed", "failed", "rejected"]


class ThreadMessage(CitationFields):
    """One conversation turn as exposed to clients."""

    role: Literal["user", "assistant"]
    content: str
    pasted_text: str | None = None
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    run_id: str | None = None


class ThreadHistoryResponse(BaseModel):
    """A page of a thread's conversation, oldest first."""

    thread_id: str
    messages: list[ThreadMessage]
    total: int
    limit: int
    offset: int


class UserThreadSummary(BaseModel):
    """Privacy-safe thread listing item without conversation content."""

    thread_id: str
    created_at: datetime
    updated_at: datetime
    message_count: int
    title: str | None = None


class UserThreadsResponse(BaseModel):
    """One page of the authenticated caller's thread summaries."""

    threads: list[UserThreadSummary]
    total: int
    limit: int
    offset: int


class ExportedThread(BaseModel):
    """A thread page in a caller's data export."""

    thread_id: str
    created_at: datetime
    updated_at: datetime
    message_total: int
    messages: list[ThreadMessage]
    title: str | None = None


class MemoryItem(BaseModel):
    """One of the user's memories (what they asked the assistant to remember)."""

    id: str
    text: str
    created_at: datetime


class MemoriesResponse(BaseModel):
    """A page of the caller's memories, oldest first."""

    memories: list[MemoryItem]
    total: int
    limit: int
    offset: int


class MemoryErasureResponse(BaseModel):
    """Result of deleting all of the caller's memories."""

    erased_count: int


class UserDataExportResponse(BaseModel):
    """Paginated conversation export, with independent thread/message offsets."""

    threads: list[ExportedThread]
    total_threads: int
    limit: int
    offset: int
    message_limit: int
    message_offset: int
    has_more_messages: bool
    # The caller's memories, whole, on the first page only (offset 0); empty when memory is off.
    memories: list[MemoryItem] = Field(default_factory=list)
    # The caller's live knowledge bases with their documents' metadata, on the first page only;
    # empty when knowledge is off (RAG-07.01).
    knowledge_bases: list[ExportedKnowledgeBase] = Field(default_factory=list)
    # The caller's own databases with their settings, never a password, on the first page only;
    # null when that is off or on a later page (ADR 0024).
    data_sources: list[dict[str, Any]] | None = None
    # True when the caller has some, but the server's operator has turned that off.
    data_sources_missing: bool = False


class UserDataErasureResponse(BaseModel):
    """Result of an idempotent erase-all request.

    `complete` is false while any owned thread was skipped because a run was active on it, while
    the purge of the caller's knowledge has not finished, or while the Data Gateway could not
    delete the caller's own data sources: the caller has not erased
    everything yet and should repeat the request later.
    """

    erased_count: int
    skipped_busy_count: int
    # How many memories were deleted with the threads (0 when memory is off).
    erased_memory_count: int = 0
    # The knowledge erase (RAG-07.01); null when knowledge is off.
    knowledge: KnowledgeErasureResponse | None = None
    # Whether the caller's own data sources are gone; null when there was none.
    data_sources_erased: bool | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def complete(self) -> bool:
        return (
            self.skipped_busy_count == 0
            and (self.knowledge is None or self.knowledge.complete)
            and self.data_sources_erased is not False
        )
