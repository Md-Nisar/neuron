# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Main LangGraph workflow."""

from __future__ import annotations

import time
from typing import Any

import structlog
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    RemoveMessage,
    ToolMessage,
    trim_messages,
)
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import get_runtime

from neuron_agent.agents.factory import build_agent
from neuron_agent.config.settings import Settings, get_settings
from neuron_agent.errors.base import AppError
from neuron_agent.errors.base import StructuredOutputError as AppStructuredOutputError
from neuron_agent.knowledge import citations
from neuron_agent.models.factory import (
    PLAIN_LINKS_KEY,
    agent_invocation_config,
    classify_agent_error,
    get_retry_attempts,
    model_call_steps,
    reset_retry_attempts,
    taint_stamp,
)
from neuron_agent.models.pasted_text import for_model, user_turn
from neuron_agent.observability import metrics, semconv, telemetry
from neuron_agent.observability.audit import audit
from neuron_agent.observability.langsmith_governance import configure_langsmith
from neuron_agent.observability.logging import configure_logging
from neuron_agent.observability.telemetry import configure_telemetry
from neuron_agent.schemas.agent import AgentAnswer, Citation, CitationFields, DataCitation
from neuron_agent.security.authorization import AuthorizationContext, TokenUsageAccumulator
from neuron_agent.security.output_policy import (
    POLICY_RULE,
    SYSTEM_PROMPT_REFUSAL,
    UNCONFIRMED_FIGURES,
    block_images,
    leaks_system_prompt,
)
from neuron_agent.state.main import MainGraphState
from neuron_agent.tools import data_citations, number_check
from neuron_agent.tools.calculator import calculator
from neuron_agent.tools.registry import ToolRegistry

logger = structlog.get_logger(__name__)


async def call_agent(
    state: MainGraphState,
    *,
    agent: Any,
    settings: Settings | None = None,
    authorization: AuthorizationContext | None = None,
    tainting: frozenset[str] = frozenset(),
    steps_per_model_call: int = 2,
) -> dict[str, Any]:
    """Invoke the LangChain agent and normalize its output into application state.

    When `user_message` is set (the `AgentService` path), the new `HumanMessage` and the
    final `AIMessage` are committed to `messages` together, so a failed run leaves no
    dangling user turn in the thread (ADR 0005). Inputs that already carry the user turn in
    `messages` (Agent Server, LangGraph Studio) are supported unchanged.
    """
    resolved_settings = settings or get_settings()
    request_id = state.get("request_id")
    thread_id = state.get("thread_id")
    run_id = state.get("run_id")
    model = resolved_settings.default_model
    new_turn: list[BaseMessage] = []
    user_message = state.get("user_message")
    if user_message:
        new_turn.append(user_turn(user_message, state.get("pasted_text")))
    stored = list(state.get("messages", []))
    logger.info(
        "agent_execution_started",
        request_id=request_id,
        thread_id=thread_id,
        run_id=run_id,
        model=model,
        max_agent_iterations=resolved_settings.max_agent_iterations,
        # Conversation position: 1-based user turn number and stored history size.
        turn=_turn(state),
        history_messages=len(stored),
    )
    history = bound_model_history(
        [*stored, *new_turn], max_tokens=resolved_settings.max_history_tokens
    )
    if len(history) < len(stored) + len(new_turn):
        logger.info(
            "history_trimmed",
            messages_total=len(stored) + len(new_turn),
            messages_sent=len(history),
            max_history_tokens=resolved_settings.max_history_tokens,
        )
    reset_retry_attempts()
    started = time.monotonic()
    try:
        invocation: dict[str, Any] = {
            "config": agent_invocation_config(
                resolved_settings, run_id=run_id, steps_per_model_call=steps_per_model_call
            ),
        }
        if authorization is not None:
            invocation["context"] = authorization
        result = await agent.ainvoke({"messages": history}, **invocation)
        run_messages = result.get("messages", [])[len(history) :]
        answer, cited, data_cited = _final_answer(result, run_messages=run_messages)
        taint = taint_stamp(result.get("messages", []), tainting)
        # From the whole thread: the model's history may have been cut.
        if any(m.additional_kwargs.get(PLAIN_LINKS_KEY) is True for m in stored):
            taint[PLAIN_LINKS_KEY] = True
    except GraphBubbleUp:
        # A tool is waiting for a human decision: the run pauses, it did not fail.
        raise
    except Exception as exc:  # noqa: BLE001
        error = classify_agent_error(exc)
        log = logger.exception if error.context.alert else logger.warning
        log(
            "agent_execution_failed",
            request_id=request_id,
            thread_id=thread_id,
            run_id=run_id,
            model=model,
            error_code=error.context.code,
            error_type=type(exc).__name__,
            retryable=error.context.retryable,
            retry_count=get_retry_attempts(),
            duration_ms=round((time.monotonic() - started) * 1000, 2),
        )
        raise error from exc

    guarded = _guard_answer(answer, state, authorization)
    if guarded is not answer:
        cited, data_cited = [], []  # the refusal cites nothing
    cited = [_guard_result(citation, state, authorization) for citation in cited]
    data_cited = [_guard_chart(citation, state, authorization) for citation in data_cited]
    answer = guarded
    if (text := block_images(answer.answer)) != answer.answer:
        answer = answer.model_copy(update={"answer": text})
        logger.warning(
            "answer_images_blocked", request_id=request_id, thread_id=thread_id, run_id=run_id
        )
    numbers = _numbers(cited, data_cited, run_messages, answer.answer, history)
    if unknown := _figures_from_nowhere(answer.answer, run_messages, history):
        # Seen live: the data service failed and the model made up the figures it had not got
        # (#1020, A12). What was found stays cited, so the client still shows it.
        answer = answer.model_copy(
            update={
                "answer": UNCONFIRMED_FIGURES,
                "refused": True,
                "confidence": min(answer.confidence, 0.5),
            }
        )
        numbers = {}
        # A chart's words are the model's, so they may hold such a figure too.
        data_cited = [citation.model_copy(update={"chart": None}) for citation in data_cited]
        logger.warning(
            "answer_figures_withheld",
            request_id=request_id,
            thread_id=thread_id,
            run_id=run_id,
            unmatched=unknown,
        )
    logger.info(
        "agent_execution_completed",
        request_id=request_id,
        thread_id=thread_id,
        run_id=run_id,
        model=model,
        retry_count=get_retry_attempts(),
        duration_ms=round((time.monotonic() - started) * 1000, 2),
    )
    # Only the user turn and the final answer are persisted; the agent's intermediate
    # tool-call/tool-result messages stay inside this run.
    # A run that read untrusted or private data marks its answer, so later turns that see the
    # answer stay tainted (see `taint_stamp`). Validated citations are kept with the answer, as
    # the run's tool messages are not (RAG-05.02).
    stamp = {
        **_run_stamp(run_id),
        **_citation_stamp(cited, data_cited, run_messages, numbers),
        **taint,  # last: `plain_links` is one of the citation fields, unset there
    }
    turn = [*new_turn, AIMessage(content=answer.answer, additional_kwargs=stamp)]
    evicted = evict_oldest_turns(
        stored, incoming=len(turn), limit=resolved_settings.max_thread_messages
    )
    return {
        "messages": [*(RemoveMessage(id=m.id) for m in evicted if m.id), *turn],
        "answer": answer,
        "user_message": None,
        "pasted_text": None,
    }


def _citation_stamp(
    cited: list[Citation],
    data_cited: list[DataCitation],
    run_messages: list[BaseMessage],
    numbers: dict[str, int],
) -> dict[str, Any]:
    """The citation fields stored on the answer: the document ones (`citations.stamp`), and,
    when a data tool answered in the run, its kept data citations, with `grounded` true if any
    citation of either kind was kept (DG-02.03), and `numbers`, how the answer's numbers
    compare with the kept citations' values (DG-02.04)."""
    fields = citations.stamp(cited, run_messages)
    if not data_citations.answered(run_messages):
        return {**fields, **numbers}
    merged = CitationFields.model_validate(fields).model_copy(
        update={
            "data_citations": data_cited,
            "citation_schema_version": 1,
            "grounded": bool(cited or data_cited),
            **numbers,
        }
    )
    return merged.model_dump(mode="json")


def _numbers(
    cited: list[Citation],
    data_cited: list[DataCitation],
    run_messages: list[BaseMessage],
    answer: str,
    history: list[BaseMessage],
) -> dict[str, int]:
    """The numeric check of `answer` against its kept citations, the results earlier answers
    in `history` cited, and what was calculated from them (#1020, A13), skipping the numbers of
    the user's latest turn; logged as counts, never values. A calculation over a spreadsheet
    passage does not count: the passage holds only some of the rows. An answer that cites only
    prose is not checked."""
    values, some_rows, from_sheet = citations.values(cited, run_messages)
    if not data_cited and not from_sheet:
        return {}
    values += data_citations.values(data_cited, run_messages)
    counts = _compared(answer, run_messages, history, values, some_rows)
    if counts is None:
        return {}
    logger.info("answer_numbers_checked", checked=counts[0], unmatched=counts[1])
    return {"numbers_checked": counts[0], "numbers_unmatched": counts[1]}


def _figures_from_nowhere(
    answer: str, run_messages: list[BaseMessage], history: list[BaseMessage]
) -> int:
    """After a data question that got no answer, how many numbers in `answer` no tool of the run
    returned, cited or not, and no message of the thread holds. Quoting a definition or a
    passage is fine; a figure from nowhere was made up."""
    if not data_citations.unanswered(run_messages):
        return 0
    said = [number for m in for_model(history) for number in number_check.stated(m.text)]
    seen = data_citations.seen(run_messages)
    counts = _compared(answer, run_messages, history, seen, said, limit=None)
    # The check failed: no number of the answer is known to be real.
    return counts[1] if counts else len(number_check.stated(answer))


def _compared(
    answer: str,
    run_messages: list[BaseMessage],
    history: list[BaseMessage],
    values: list[object],
    others: list[object],
    limit: int | None = number_check.MAX_NUMBERS,
) -> tuple[int, int] | None:
    """`number_check.check` against `values`, earlier cited results, what was calculated from
    those, and `others`, which calculations may not use; None when the check failed."""
    question = next((m.content for m in reversed(history) if isinstance(m, HumanMessage)), "")
    asked = question if isinstance(question, str) else ""
    try:
        known = [*values, *data_citations.earlier(history)]
        known += number_check.calculated(_calculations(run_messages), asked, known)
        return number_check.check(answer, asked, [*known, *others], limit)
    except Exception as exc:  # noqa: BLE001 - the answer stands; only its check is lost
        logger.warning("answer_numbers_check_failed", error_type=type(exc).__name__)
        return None


def _calculations(messages: list[BaseMessage]) -> list[tuple[str, object]]:
    """Each calculator call that ran, in order: its expression and its result."""
    results = {
        message.tool_call_id: message.content
        for message in messages
        if isinstance(message, ToolMessage) and message.status != "error"
    }
    return [
        (str(call["args"].get("expression", "")), results[call["id"]])
        for message in messages
        if isinstance(message, AIMessage)
        for call in message.tool_calls
        if call["name"] == calculator.name and call["id"] in results
    ]


def _run_stamp(run_id: object) -> dict[str, Any]:
    """The run that produced a stored message, so history can name the run of an answer."""
    return {"run_id": run_id} if isinstance(run_id, str) and run_id else {}


def _guard_answer(
    answer: AgentAnswer, state: MainGraphState, authorization: AuthorizationContext | None
) -> AgentAnswer:
    """Replace an answer that reproduces the system prompt with a fixed refusal.

    Runs for every path that produces an answer (`AgentService.invoke`, streaming and Agent
    Server), before the answer is stored; live Agent Server message streams are not covered.
    Logs and audits the block without any text.
    """
    if not leaks_system_prompt(answer.answer):
        return answer
    _record_block(state, authorization, answer_chars=len(answer.answer))
    return answer.model_copy(
        update={
            "answer": SYSTEM_PROMPT_REFUSAL,
            "refused": True,
            "clarification_needed": False,
            "confidence": min(answer.confidence, 0.5),
            "citations": [],
            "data_citations": [],
        }
    )


def _guard_result(
    citation: Citation, state: MainGraphState, authorization: AuthorizationContext | None
) -> Citation:
    """Drop a table citation's rows and SQL when either reproduces the system prompt: the model
    writes the SQL, so a literal, an alias or a comment in it can carry text the answer's check
    never sees. The rows are read along rows and down columns, so text split over cells is found
    either way."""
    if citation.result is None:
        return citation
    grid: list[list[Any]] = [
        [column.name for column in citation.result.columns],
        *citation.result.rows,
    ]
    texts = (
        " ".join(cell for line in lines for cell in line if isinstance(cell, str))
        for lines in (grid, list(zip(*grid, strict=True)))
    )
    if not any(leaks_system_prompt(text) for text in (citation.sql or "", *texts)):
        return citation
    _record_block(state, authorization, result_rows=len(citation.result.rows))
    return citation.model_copy(update={"result": None, "sql": None})


def _guard_chart(
    citation: DataCitation, state: MainGraphState, authorization: AuthorizationContext | None
) -> DataCitation:
    """Drop a data citation's chart when its text, which the model wrote, reproduces the system
    prompt; the rows stay. Read in the order shown and in the order sent, so text split over a
    title and subtitle is found whichever the model sent first."""
    if citation.chart is None:
        return citation
    spec = citation.chart.get("chart_spec", {})
    shown = [spec.get(key) for key in ("title", "subtitle", "label", "source")]
    # With and without the keys, some of which the model names freely: either could split a quote.
    texts = (_strings(shown), _strings(citation.chart), _strings(citation.chart, keys=True))
    if not any(leaks_system_prompt(" ".join(text)) for text in texts):
        return citation
    _record_block(state, authorization, charts=1)
    return citation.model_copy(update={"chart": None})


def _strings(value: Any, *, keys: bool = False) -> list[str]:
    """Every text value in a JSON value, in order; with `keys`, each object key before its value."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [
            s for k, v in value.items() for s in [*([k] if keys else []), *_strings(v, keys=keys)]
        ]
    return [s for v in value for s in _strings(v, keys=keys)] if isinstance(value, list) else []


def _record_block(
    state: MainGraphState, authorization: AuthorizationContext | None, **size: int
) -> None:
    """Count, log and audit an output that reproduced the system prompt: its size, no text."""
    metrics.record_policy_block(POLICY_RULE)
    logger.warning(
        "system_prompt_disclosure_blocked",
        request_id=state.get("request_id"),
        thread_id=state.get("thread_id"),
        run_id=state.get("run_id"),
        **size,
    )
    audit(
        "output_blocked",
        outcome="denied",
        actor=authorization.actor if authorization else None,
        issuer_id=authorization.issuer_id if authorization else None,
        action="agent:invoke",
        resource_type="agent_output",
        request_id=state.get("request_id"),
        run_id=state.get("run_id"),
        reason=POLICY_RULE,
    )


def _turn(state: MainGraphState) -> int:
    """The run's 1-based user turn number in its thread."""
    stored = sum(isinstance(m, HumanMessage) for m in state.get("messages", []))
    return stored + (1 if state.get("user_message") else 0)


def _final_answer(
    result: dict[str, Any], *, run_messages: list[BaseMessage]
) -> tuple[AgentAnswer, list[Citation], list[DataCitation]]:
    """The run's answer, with `used_tools` taken from the tool calls that actually ran and only
    the `citations` a knowledge tool returned in this run.

    The model's own `used_tools` and `citations` are not trusted: it can omit tools it called
    or list ones it did not, such as the `AgentAnswer` structured-output tool, and list a
    `cite_id` it made up or copied from a passage's text. The kept citations are returned
    resolved.
    """
    structured = result.get("structured_response")
    if isinstance(structured, AgentAnswer):
        answer = structured
    else:
        output_text = str(result["messages"][-1].content) if result.get("messages") else ""
        if not output_text.strip():
            raise AppStructuredOutputError("agent returned an empty answer")
        answer = AgentAnswer(answer=output_text, confidence=0.5)
    # Models often list a table's `cite_id` as a data citation. Only an id a knowledge tool
    # returned in this run is moved, so the check below is the same.
    known = citations.minted(run_messages)
    misplaced = [i for i in answer.data_citations if i in known]
    query_ids = [i for i in answer.data_citations if i not in known]
    with telemetry.start_span(semconv.CITATIONS_VALIDATE_SPAN) as span:
        cited, rejected = citations.validate([*answer.citations, *misplaced], run_messages)
        span.set_attribute(semconv.NEURON_CITATIONS_KEPT, len(cited))
        span.set_attribute(semconv.NEURON_CITATIONS_REJECTED, rejected)
    if rejected:
        metrics.record_citations_rejected(rejected)
        logger.warning("citations_rejected", rejected=rejected, kept=len(cited))
    if answer.not_in_documents and cited:
        # An answer saying the documents do not have it rests on no passage, whatever passages
        # it describes on the way: the model's own abstention drops them (RAG-08.01).
        logger.info("citations_dropped_by_abstention", dropped=len(cited))
        cited = []
    data_cited, data_rejected = data_citations.validate(query_ids, run_messages)
    if data_rejected:
        logger.warning("data_citations_rejected", rejected=data_rejected, kept=len(data_cited))
    kept = answer.model_copy(
        update={
            "used_tools": _tools_run(run_messages),
            "citations": [c.cite_id for c in cited],
            "data_citations": [c.query_id for c in data_cited],
        }
    )
    return kept, cited, data_cited


def _tools_run(messages: list[BaseMessage]) -> list[str]:
    """Names of the tools that ran successfully, in first-use order."""
    names = {
        call["id"]: call["name"]
        for message in messages
        if isinstance(message, AIMessage)
        for call in message.tool_calls
    }
    used: list[str] = []
    for message in messages:
        if not isinstance(message, ToolMessage) or message.status == "error":
            continue
        name = names.get(message.tool_call_id) or message.name
        if name and name != AgentAnswer.__name__ and name not in used:
            used.append(name)
    return used


def bound_model_history(messages: list[BaseMessage], *, max_tokens: int) -> list[BaseMessage]:
    """Keep the newest messages within `max_tokens`, starting on a user turn.

    Trimming keeps a contiguous suffix that begins with a `HumanMessage`, so a tool call is
    never separated from its result. The newest message (the current user turn) is always
    kept, even when it alone exceeds the budget; `APP_MAX_PROMPT_CHARS` bounds it instead.
    """
    trimmed = trim_messages(
        messages,
        max_tokens=max_tokens,
        token_counter=lambda kept: count_tokens_approximately(for_model(kept)),
        strategy="last",
        start_on="human",
        allow_partial=False,
    )
    return trimmed or messages[-1:]


def evict_oldest_turns(
    stored: list[BaseMessage], *, incoming: int, limit: int
) -> list[BaseMessage]:
    """Return the oldest stored messages to drop so the thread holds at most `limit` messages.

    Whole turns are dropped: the remaining history always starts on a `HumanMessage`.
    """
    cut = len(stored) + incoming - limit
    if cut <= 0:
        return []
    while cut < len(stored) and not isinstance(stored[cut], HumanMessage):
        cut += 1
    return stored[:cut]


def build_graph(
    settings: Settings | None = None,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
    registry: ToolRegistry | None = None,
) -> Any:
    """Build and compile the graph, persisting thread state when a checkpointer is given.

    `registry` is the tool set (the builtin tools when omitted).
    """
    resolved_settings = settings or get_settings()
    if registry is not None and checkpointer is None and registry.gated():
        # A run can pause only where its state is saved: without a checkpointer (stateless
        # deployments, Agent Server) a gated tool would be lost, so it is not offered, and a
        # call that would need approval after untrusted data is refused.
        if registry.mutating():
            logger.warning("approval_tools_disabled", reason="no_checkpointer")
        registry = registry.without_mutating()
    tainting = registry.tainting() if registry is not None else frozenset()
    agent = (
        build_agent(resolved_settings, registry)
        if registry is not None
        else build_agent(resolved_settings)
    )
    steps_per_model_call = model_call_steps(agent)

    async def agent_node(state: MainGraphState, config: RunnableConfig) -> dict[str, Any]:
        context = get_runtime().context
        authorization = _run_authorization(context, config, resolved_settings)
        attributes = _run_span_attributes(
            state, config, from_service=isinstance(context, AuthorizationContext)
        )
        name = f"{semconv.OPERATION_INVOKE_AGENT} {semconv.AGENT_NAME}"
        started = time.monotonic()
        outcome = "cancelled"
        error_type: str | None = None
        with telemetry.start_span(name, attributes=attributes) as span:
            try:
                result = await call_agent(
                    state,
                    agent=agent,
                    settings=resolved_settings,
                    authorization=authorization,
                    tainting=tainting,
                    steps_per_model_call=steps_per_model_call,
                )
            except GraphBubbleUp:
                outcome = "interrupted"
                raise
            except AppError as exc:
                outcome, error_type = "error", exc.context.code
                telemetry.record_error(span, error_type)
                raise
            else:
                outcome = "success"
                return result
            finally:
                metrics.record_run(
                    time.monotonic() - started, outcome=outcome, error_type=error_type
                )
                # `AgentService` counts its own runs' errors where it reports them.
                if error_type and not isinstance(context, AuthorizationContext):
                    metrics.record_error(error_type)
                # `AgentService` logs its own runs' usage when it charges the budget.
                if not isinstance(context, AuthorizationContext) and authorization.usage:
                    logger.info(
                        "model_token_usage",
                        run_id=attributes.get(semconv.NEURON_RUN_ID),
                        owner_key_prefix=attributes.get(semconv.NEURON_OWNER_KEY_PREFIX),
                        **authorization.usage.log_fields(),
                    )

    # No `context_schema`: LangGraph would build one from the run's `context`, which Agent
    # Server takes from the client's request.
    builder = StateGraph(MainGraphState)
    builder.add_node("agent", agent_node)
    builder.add_edge(START, "agent")
    builder.add_edge("agent", END)
    return builder.compile(checkpointer=checkpointer)


def _run_span_attributes(
    state: MainGraphState, config: RunnableConfig, *, from_service: bool
) -> dict[str, str | int]:
    """The `invoke_agent` span's attributes, from trusted sources only.

    `AgentService` (`from_service`) puts the IDs and owner key in state. Under Agent Server
    the state is the client's input, so the thread, run and owner come from the run's
    config, where Agent Server records them in keys clients can't set.
    """
    configurable = config.get("configurable", {})
    thread_id: object
    run_id: object
    owner: object
    if from_service:
        thread_id, run_id = state.get("thread_id"), state.get("run_id")
        owner = state.get("owner_key") or state.get("user_id_hash")
    else:
        thread_id, run_id = configurable.get("thread_id"), configurable.get("run_id")
        owner = configurable.get("langgraph_auth_user_id")
    attributes: dict[str, str | int] = {
        semconv.GEN_AI_OPERATION_NAME: semconv.OPERATION_INVOKE_AGENT,
        semconv.GEN_AI_AGENT_NAME: semconv.AGENT_NAME,
        semconv.NEURON_TURN: _turn(state),
    }
    if thread_id:
        attributes[semconv.GEN_AI_CONVERSATION_ID] = str(thread_id)
    if run_id:
        attributes[semconv.NEURON_RUN_ID] = str(run_id)
    if isinstance(owner, str) and owner:
        attributes[semconv.NEURON_OWNER_KEY_PREFIX] = owner[:12]
    return attributes


def _run_authorization(
    context: object, config: RunnableConfig, settings: Settings
) -> AuthorizationContext:
    """The run's authorization, from trusted sources only (ADR 0006).

    `AgentService` passes an `AuthorizationContext` object, which no HTTP client can send.
    Anything else is a client-supplied Agent Server `context` and grants nothing: there the
    permissions and owner come from the authenticated user, which Agent Server records in
    reserved `configurable` keys that clients can't set.
    """
    if isinstance(context, AuthorizationContext):
        return context
    configurable = config.get("configurable", {})
    permissions = configurable.get("langgraph_auth_permissions")
    owner = configurable.get("langgraph_auth_user_id")
    return AuthorizationContext(
        frozenset(p for p in permissions if isinstance(p, str))
        if isinstance(permissions, list | tuple)
        else frozenset(),
        actor=owner[:12] if settings.auth_mode == "jwt" and isinstance(owner, str) else None,
        issuer_id=settings.auth_issuer_id,
        # Counted for the run's `model_token_usage` log; Agent Server enforces no budget.
        usage=TokenUsageAccumulator(),
    )


# Agent Server loads only this module, so it configures logging, LangSmith and telemetry itself
# (ADR 0007).
_settings = get_settings()
configure_logging(
    level=_settings.log_level,
    service=_settings.name,
    version=_settings.version,
    environment=_settings.env,
)
configure_langsmith(_settings)
configure_telemetry(_settings)

# Exported to langgraph.json. Compiled without a checkpointer: Agent Server supplies its own.
graph = build_graph(_settings)
