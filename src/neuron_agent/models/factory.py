# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""LangChain model and agent construction boundaries."""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

import openai
import structlog
from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    HumanInTheLoopMiddleware,
    InterruptOnConfig,
    ModelFallbackMiddleware,
    ModelResponse,
    ModelRetryMiddleware,
    ToolCallRequest,
    wrap_tool_call,
)
from langchain.agents.structured_output import (
    StructuredOutputError as LangChainStructuredOutputError,
)
from langchain.agents.structured_output import StructuredOutputValidationError
from langchain_core.exceptions import (
    ModelAuthenticationError,
    ModelConnectionError,
    ModelError,
    ModelNotFoundError,
    ModelPermissionDeniedError,
    ModelRateLimitError,
    ModelTimeoutError,
)
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langchain_openai import ChatOpenAI
from langgraph.errors import GraphBubbleUp, GraphRecursionError
from langgraph.types import Command
from opentelemetry.trace import Span, SpanKind
from pydantic import ValidationError

from neuron_agent.config.settings import SUPPORTED_PROVIDERS, Settings
from neuron_agent.errors.base import (
    AgentExecutionError,
    AgentStepLimitError,
    AppError,
    AuthorizationError,
    ConfigurationError,
    ProviderError,
    ProviderQuotaError,
    ProviderTimeoutError,
    ToolExecutionError,
    ValidationAppError,
)
from neuron_agent.errors.base import RateLimitError as AppRateLimitError
from neuron_agent.errors.base import StructuredOutputError as AppStructuredOutputError
from neuron_agent.models.pasted_text import PastedTextMiddleware, pasted_text_of
from neuron_agent.models.throttle import ThrottledModelCalls, shared_throttle
from neuron_agent.observability import metrics, semconv, telemetry
from neuron_agent.observability.audit import audit
from neuron_agent.prompts.loader import load_prompt
from neuron_agent.schemas.agent import AgentAnswer
from neuron_agent.security.authorization import AuthorizationContext, require_permission
from neuron_agent.security.input_policy import audit_tool_name
from neuron_agent.tools.data_gateway import DATA_TOOL_SCOPES, OWN_SOURCE_PREFIX
from neuron_agent.tools.registry import ToolRegistry, ToolSpec, builtin_registry

if TYPE_CHECKING:
    from langchain_anthropic import ChatAnthropic

logger = structlog.get_logger(__name__)


# Fixed text for a rejected tool input: the tool's own message can carry the model's input.
_TOOL_INPUT_ERROR = (
    "Error: the input to this tool was invalid. Correct it, or answer without the tool."
)
# Fixed text for a denied tool call: it names nothing the model or the user chose.
_TOOL_DENIED = "Error: this tool call was denied. Answer without the tool."
_ERROR_CODE_KEY = "error_code"


def tracing_middleware(settings: Settings) -> AgentMiddleware:
    """Trace each model call as `chat {model}` and each tool call as `execute_tool {tool}`.

    It runs outermost, so a model span covers its retries and a tool span shows authorization
    denials. Spans carry names, counts and error codes only, never messages or tool
    arguments and results (ADR 0007).
    """
    return _TracingMiddleware(settings)


class _TracingMiddleware(AgentMiddleware[Any, Any]):
    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self._provider, self._model = _split_model_identifier(settings.default_model)

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        attributes = {
            semconv.GEN_AI_OPERATION_NAME: semconv.OPERATION_CHAT,
            semconv.GEN_AI_PROVIDER_NAME: self._provider,
            semconv.GEN_AI_REQUEST_MODEL: self._model,
        }
        name = f"{semconv.OPERATION_CHAT} {self._model}"
        started = time.monotonic()
        error_type: str | None = None
        usage: tuple[int, int] | None = None
        with telemetry.start_span(name, kind=SpanKind.CLIENT, attributes=attributes) as span:
            retries_before = get_retry_attempts()
            try:
                response = await handler(request)
            except Exception as exc:
                error_type = classify_agent_error(exc).context.code
                telemetry.record_error(span, error_type)
                raise
            else:
                messages = getattr(response, "result", [])
                usage = _record_model_response(
                    span, messages if isinstance(messages, list) else [messages]
                )
                return response
            finally:
                span.set_attribute(
                    semconv.NEURON_RETRY_COUNT, get_retry_attempts() - retries_before
                )
                metrics.record_model_call(
                    time.monotonic() - started,
                    provider=self._provider,
                    model=self._model,
                    error_type=error_type,
                    input_tokens=usage[0] if usage else None,
                    output_tokens=usage[1] if usage else None,
                )

    async def awrap_tool_call(self, request: Any, handler: Any) -> Any:
        # The registered tool's name, not the model's: an unknown name is model output.
        tool_name = request.tool.name if request.tool is not None else "unknown"
        attributes = {
            semconv.GEN_AI_OPERATION_NAME: semconv.OPERATION_EXECUTE_TOOL,
            semconv.GEN_AI_TOOL_NAME: tool_name,
        }
        name = f"{semconv.OPERATION_EXECUTE_TOOL} {tool_name}"
        started = time.monotonic()
        outcome = "error"
        error_type: str | None = None
        with telemetry.start_span(name, attributes=attributes) as span:
            try:
                result = await handler(request)
            except GraphBubbleUp:
                # Control flow (an interrupt), not a tool call that finished.
                outcome = "interrupted"
                raise
            except Exception as exc:
                outcome = "denied" if isinstance(exc, AuthorizationError) else "error"
                error_type = classify_agent_error(exc).context.code
                span.set_attribute(semconv.NEURON_OUTCOME, outcome)
                telemetry.record_error(span, error_type)
                raise
            else:
                if isinstance(result, ToolMessage) and result.status == "error":
                    code = result.additional_kwargs.get(_ERROR_CODE_KEY)
                    error_type = code or ToolExecutionError.context.code
                    if error_type == AuthorizationError.context.code:
                        outcome = "denied"
                    span.set_attribute(semconv.NEURON_OUTCOME, outcome)
                    telemetry.record_error(span, error_type)
                else:
                    outcome = "success"
                    span.set_attribute(semconv.NEURON_OUTCOME, outcome)
                return result
            finally:
                metrics.record_tool_call(
                    time.monotonic() - started,
                    tool=tool_name,
                    outcome=outcome,
                    error_type=error_type,
                )


def _record_model_response(span: Span, messages: list[Any]) -> tuple[int, int] | None:
    """Set the response model and token usage by kind, summed over the response messages.

    Returns the input and output token counts, or None when the provider reported no usage.
    """
    usage = dict.fromkeys(
        (
            semconv.GEN_AI_USAGE_INPUT_TOKENS,
            semconv.GEN_AI_USAGE_OUTPUT_TOKENS,
            semconv.GEN_AI_USAGE_CACHE_READ_INPUT_TOKENS,
            semconv.GEN_AI_USAGE_CACHE_CREATION_INPUT_TOKENS,
            semconv.GEN_AI_USAGE_REASONING_OUTPUT_TOKENS,
        ),
        0,
    )
    reported = False
    for message in messages:
        if not isinstance(message, AIMessage):
            continue
        if model := message.response_metadata.get("model_name"):
            span.set_attribute(semconv.GEN_AI_RESPONSE_MODEL, str(model))
        metadata = message.usage_metadata
        if metadata is None:
            continue
        reported = True
        usage[semconv.GEN_AI_USAGE_INPUT_TOKENS] += metadata.get("input_tokens", 0)
        usage[semconv.GEN_AI_USAGE_OUTPUT_TOKENS] += metadata.get("output_tokens", 0)
        usage[semconv.GEN_AI_USAGE_CACHE_READ_INPUT_TOKENS] += metadata.get(
            "input_token_details", {}
        ).get("cache_read", 0)
        usage[semconv.GEN_AI_USAGE_CACHE_CREATION_INPUT_TOKENS] += metadata.get(
            "input_token_details", {}
        ).get("cache_creation", 0)
        usage[semconv.GEN_AI_USAGE_REASONING_OUTPUT_TOKENS] += metadata.get(
            "output_token_details", {}
        ).get("reasoning", 0)
    if not reported:
        return None
    span.set_attributes(usage)
    return usage[semconv.GEN_AI_USAGE_INPUT_TOKENS], usage[semconv.GEN_AI_USAGE_OUTPUT_TOKENS]


def tool_authorization_middleware(registry: ToolRegistry | None = None) -> AgentMiddleware:
    """Filter model-visible tools and enforce the same decision at tool execution."""
    return _ToolAuthorizationMiddleware(registry or builtin_registry())


class _ToolAuthorizationMiddleware(AgentMiddleware[Any, Any]):
    """Combine model-side filtering and execution-side authorization hooks."""

    def __init__(self, registry: ToolRegistry) -> None:
        super().__init__()
        self._registry = registry

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        context = request.runtime.context
        permissions = (
            context.permissions if isinstance(context, AuthorizationContext) else frozenset()
        )
        allowed = set(self._registry.visible_to(permissions, in_workspace=_in_workspace(context)))
        visible = [tool for tool in request.tools if tool.name in allowed]
        response = await handler(request.override(tools=visible))
        if isinstance(context, AuthorizationContext) and context.usage is not None:
            messages = getattr(response, "result", [])
            if not isinstance(messages, list):
                messages = [messages]
            for message in messages:
                metadata = getattr(message, "response_metadata", None)
                model = metadata.get("model_name") if isinstance(metadata, dict) else None
                context.usage.record(
                    getattr(message, "usage_metadata", None), str(model) if model else None
                )
        return response

    async def awrap_tool_call(self, request: Any, handler: Any) -> Any:
        tool_name = request.tool_call.get("name", "unknown")
        spec = self._registry.spec(tool_name)
        permission = spec.scope if spec else None
        audit_name = audit_tool_name(tool_name, self._registry.names())
        context = request.runtime.context
        permissions = (
            context.permissions if isinstance(context, AuthorizationContext) else frozenset()
        )
        if permission is not None:
            try:
                require_permission(permission, permissions)
            except AuthorizationError:
                metrics.record_policy_block("insufficient_scope")
                audit(
                    "authorization_denied",
                    outcome="denied",
                    actor=context.actor if isinstance(context, AuthorizationContext) else None,
                    issuer_id=context.issuer_id
                    if isinstance(context, AuthorizationContext)
                    else None,
                    action=permission,
                    resource_type="tool",
                    resource_id=audit_name,
                    reason="insufficient_scope",
                )
                return _denied_tool_call(request, tool_name)
        elif spec is None:
            metrics.record_policy_block("unknown_tool")
            audit(
                "authorization_denied",
                outcome="denied",
                actor=context.actor if isinstance(context, AuthorizationContext) else None,
                issuer_id=context.issuer_id if isinstance(context, AuthorizationContext) else None,
                action="none",
                resource_type="tool",
                resource_id=audit_name,
                reason="unknown_tool",
            )
            return _denied_tool_call(request, tool_name)
        if spec is not None and not spec.in_workspaces and _in_workspace(context):
            metrics.record_policy_block("workspace_unsupported")
            audit(
                "authorization_denied",
                outcome="denied",
                actor=context.actor,
                issuer_id=context.issuer_id,
                action=permission or "none",
                resource_type="tool",
                resource_id=audit_name,
                reason="workspace_unsupported",
            )
            return _denied_tool_call(request, tool_name)
        if (
            spec is not None
            and not self._registry.can_pause
            and spec in self._registry.gated_after_taint()
            and _could_carry_out(spec, self._registry.tainting(), request)
        ):
            # Where no run can wait for a human, the call that would need one is refused.
            metrics.record_policy_block("untrusted_context")
            audit(
                "authorization_denied",
                outcome="denied",
                actor=context.actor if isinstance(context, AuthorizationContext) else None,
                issuer_id=context.issuer_id if isinstance(context, AuthorizationContext) else None,
                action=permission or "none",
                resource_type="tool",
                resource_id=audit_name,
                reason="untrusted_context",
            )
            return _denied_tool_call(request, tool_name)
        return await handler(request)


def _in_workspace(context: Any) -> bool:
    """Whether the run works in a company rather than the personal workspace (ADR 0023)."""
    return isinstance(context, AuthorizationContext) and context.workspace is not None


def _denied_tool_call(request: Any, tool_name: str) -> ToolMessage:
    """The tool never runs; the model gets fixed text, so it can answer without the tool."""
    return ToolMessage(
        content=_TOOL_DENIED,
        tool_call_id=request.tool_call["id"],
        name=tool_name,
        status="error",
        additional_kwargs={_ERROR_CODE_KEY: AuthorizationError.context.code},
    )


_RETRYABLE_PROVIDER_ERRORS: tuple[type[Exception], ...] = (
    openai.APIConnectionError,
    openai.APITimeoutError,
    openai.RateLimitError,
    openai.InternalServerError,
)

# OpenAI reports an exhausted account as a 429, like a rate limit, but it never clears on retry.
_QUOTA_ERROR_MARKERS = frozenset({"insufficient_quota", "credit_balance_exhausted"})


def _is_quota_error(exc: Exception) -> bool:
    return isinstance(exc, openai.RateLimitError) and bool(
        _QUOTA_ERROR_MARKERS & {exc.code, exc.type}
    )


@dataclass
class _RetryCounter:
    count: int = 0


# A mutable counter, not an int: retries are counted in a child context of the agent loop,
# and a `set` there would never be seen by the invocation that reads the count.
_retry_counter: ContextVar[_RetryCounter | None] = ContextVar(
    "provider_retry_counter", default=None
)


def reset_retry_attempts() -> None:
    """Start a new provider retry counter for a new agent invocation."""
    _retry_counter.set(_RetryCounter())


def get_retry_attempts() -> int:
    """Return how many provider calls were retried during the current invocation."""
    counter = _retry_counter.get()
    return counter.count if counter is not None else 0


def tool_failure_isolation_middleware() -> AgentMiddleware:
    """Log every tool call safely and isolate unclassified failures as `ToolExecutionError`."""

    @wrap_tool_call
    async def isolate_tool_failure(
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        tool_name = request.tool_call.get("name", "unknown")
        started = time.monotonic()
        try:
            result = await handler(request)
        except GraphBubbleUp:
            raise
        except AppError as exc:
            logger.warning(
                "tool_call_failed",
                tool_name=tool_name,
                error_code=exc.context.code,
                duration_ms=round((time.monotonic() - started) * 1000, 2),
            )
            if isinstance(exc, ValidationAppError):
                # The model chose the input, so let it correct the call or answer without it.
                return ToolMessage(
                    content=_TOOL_INPUT_ERROR,
                    tool_call_id=request.tool_call["id"],
                    name=tool_name,
                    status="error",
                    additional_kwargs={_ERROR_CODE_KEY: exc.context.code},
                )
            raise
        except Exception as exc:
            logger.warning(
                "tool_call_failed",
                tool_name=tool_name,
                error_code=ToolExecutionError.context.code,
                error_type=type(exc).__name__,
                duration_ms=round((time.monotonic() - started) * 1000, 2),
            )
            raise ToolExecutionError(f"tool '{tool_name}' failed unexpectedly") from exc
        # A tool that handles its own error answers with an error message: not a success.
        failed = isinstance(result, ToolMessage) and result.status == "error"
        (logger.warning if failed else logger.info)(
            "tool_call_returned_error" if failed else "tool_call_succeeded",
            tool_name=tool_name,
            duration_ms=round((time.monotonic() - started) * 1000, 2),
        )
        return result

    return isolate_tool_failure


def tool_timeout_middleware(
    timeout_seconds: float, per_tool: Mapping[str, float] | None = None
) -> AgentMiddleware:
    """Bound every tool call to `timeout_seconds`, or to its own bound in `per_tool`, raising
    ToolExecutionError past it."""
    bounds = dict(per_tool or {})

    @wrap_tool_call
    async def enforce_tool_timeout(
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        tool_name = request.tool_call.get("name", "unknown")
        limit = bounds.get(tool_name, timeout_seconds)
        try:
            return await asyncio.wait_for(handler(request), timeout=limit)
        except TimeoutError as exc:
            raise ToolExecutionError(f"tool '{tool_name}' exceeded {limit}s timeout") from exc

    return enforce_tool_timeout


def _is_retryable_provider_error(exc: Exception) -> bool:
    """Classify raw provider exceptions as retryable without exposing secrets in logs."""
    retryable = isinstance(exc, _RETRYABLE_PROVIDER_ERRORS) or (
        isinstance(exc, ModelError) and exc.is_retryable
    )
    if not retryable or _is_quota_error(exc):
        return False
    counter = _retry_counter.get()
    if counter is None:
        counter = _RetryCounter()
        _retry_counter.set(counter)
    counter.count += 1
    attempt = counter.count
    logger.warning(
        "provider_call_retry_candidate", error_type=type(exc).__name__, retry_attempt=attempt
    )
    return True


def provider_retry_middleware(settings: Settings) -> AgentMiddleware:
    """Bound retries for transient model-provider failures with backoff and jitter."""
    return ModelRetryMiddleware(
        max_retries=settings.provider_max_retries,
        retry_on=_is_retryable_provider_error,
        on_failure="error",
    )


_MAX_EMPTY_REPLY_RETRIES = 2


def empty_reply_retry_middleware() -> AgentMiddleware:
    """Call the model again, up to twice, when it replies with nothing usable.

    A reasoning model can spend all of `APP_MAX_OUTPUT_TOKENS` thinking (finish reason
    `length`) and end the reply with no text and no tool call, so it never emits the
    `AgentAnswer` output tool. That would otherwise end the run as `structured_output_error`.
    Sampling is not deterministic, so a fresh call usually completes. The retry is bounded and
    only repeats the model call: tools, authorization and the step limit are untouched.
    """
    return _EmptyReplyRetryMiddleware()


class _EmptyReplyRetryMiddleware(AgentMiddleware[Any, Any]):
    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        for retry in range(_MAX_EMPTY_REPLY_RETRIES + 1):
            try:
                response = await handler(request)
            except LangChainStructuredOutputError as exc:
                # Under ProviderStrategy an empty reply fails to parse inside the model call.
                if retry == _MAX_EMPTY_REPLY_RETRIES or not _is_empty_message(exc.ai_message):
                    raise
                # The discarded attempt still spent tokens; the inner layer never saw a response.
                _charge_discarded_attempt(request, exc.ai_message)
            else:
                if retry == _MAX_EMPTY_REPLY_RETRIES or not _is_empty_reply(response):
                    return response
            logger.warning("model_empty_reply_retry", retry_attempt=retry + 1)
        raise AssertionError("unreachable")  # pragma: no cover


_MAX_STRUCTURED_OUTPUT_RETRIES = 2
_STRUCTURED_OUTPUT_TOOL = AgentAnswer.__name__


def structured_output_retry_middleware() -> AgentMiddleware:
    """Retry an invalid `AgentAnswer` at most twice, then fail as `structured_output_error`.

    `create_agent` answers a bad structured-output tool call with an error message and calls
    the model again, bounded only by the iteration limit; a provider-native schema fails to
    parse inside the model call and is not retried at all. Both are bounded here the same
    way. Every attempt's tokens are counted: a retried tool-call attempt is a response the
    inner layers see, and a discarded parse failure is charged below.
    """
    return _StructuredOutputRetryMiddleware()


class _StructuredOutputRetryMiddleware(AgentMiddleware[Any, Any]):
    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        failed = _failed_answers_this_run(request.messages)
        if failed > _MAX_STRUCTURED_OUTPUT_RETRIES:
            last = next(m for m in reversed(request.messages) if isinstance(m, AIMessage))
            logger.warning("structured_output_retries_exhausted", attempts=failed)
            raise StructuredOutputValidationError(
                _STRUCTURED_OUTPUT_TOOL, ValueError("retries exhausted"), last
            )
        for retry in range(_MAX_STRUCTURED_OUTPUT_RETRIES + 1 - failed):
            try:
                return await handler(request)
            except LangChainStructuredOutputError as exc:
                # An empty reply is the empty-reply retry's, which wraps this one.
                last_try = retry == _MAX_STRUCTURED_OUTPUT_RETRIES - failed
                if last_try or _is_empty_message(exc.ai_message):
                    raise
                _charge_discarded_attempt(request, exc.ai_message)
                logger.warning("structured_output_retry", retry_attempt=failed + retry + 1)
        raise AssertionError("unreachable")  # pragma: no cover


def answer_after_tools_middleware() -> AgentMiddleware:
    """Drop an `AgentAnswer` given alongside other tool calls, so the model answers next time.

    `create_agent` runs the other calls and then ends the run with that answer, which was
    written before their results existed. In RAG-11.01's live eval a model called
    `find_tables` and answered at once ("I need to query the table directly"), so it never
    ran `query_table`. Without the answer, the tools run and the model is called again; the
    iteration limit and `final_answer_middleware` still bound the run.
    """
    return _AnswerAfterToolsMiddleware()


class _AnswerAfterToolsMiddleware(AgentMiddleware[Any, Any]):
    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        response = await handler(request)
        # On the last call no tools are offered: a stray call there must not cost the answer.
        if getattr(response, "structured_response", None) is None or not request.tools:
            return response
        message = response.result[0]
        calls = [c for c in message.tool_calls if c["name"] != _STRUCTURED_OUTPUT_TOOL]
        if not calls:
            return response
        logger.warning("early_answer_dropped", tools=len(calls))
        # Only the message: the answer's "Returning structured response" reply goes with it.
        return ModelResponse(result=[message.model_copy(update={"tool_calls": calls})])


def several_answers_middleware() -> AgentMiddleware:
    """Take the first `AgentAnswer` of a reply that holds several.

    With `tool_choice` "any" a provider can repeat a call until the output limit: from
    2026-12-22 `nemotron-3-ultra-550b-a55b` sent 31 answers in one reply (#850).
    `create_agent` refuses them all, one error each, which used up every retry at once.
    Repeated calls of other tools are left to those tools' own limits.
    """
    return _SeveralAnswersMiddleware()


class _SeveralAnswersMiddleware(AgentMiddleware[Any, Any]):
    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        response = await handler(request)
        message = response.result[0]
        answers = [c for c in message.tool_calls if c["name"] == _STRUCTURED_OUTPUT_TOOL]
        if len(answers) < 2:
            return response
        logger.warning("extra_answers_dropped", dropped=len(answers) - 1)
        first = answers[0]
        calls = [c for c in message.tool_calls if c is first or c not in answers]
        try:
            answer = AgentAnswer.model_validate(first["args"])
        except ValidationError:
            answer = None  # refused as usual: the model is asked again
        # `create_agent` has already answered each `AgentAnswer`: keep the reply to the first.
        replies = [m for m in response.result[1:] if m.tool_call_id == first["id"]]
        return ModelResponse(
            result=[message.model_copy(update={"tool_calls": calls}), *replies],
            structured_response=answer,
        )


def final_answer_middleware(max_model_calls: int) -> AgentMiddleware:
    """Offer the model no tools on the run's last allowed model call, so that call answers.

    A model that keeps calling tools otherwise ends the run with `agent_step_limit_exceeded` and
    no answer: #480, and RAG-08.01's eval, where one sent the same refused search until the
    limit. With no tools, `create_agent` binds only the structured answer (`tool_choice` "any"
    for the tool strategy), so the model answers from what the run found. With a limit of one
    call, that call is offered no tools: a tool result would have no call left to answer it.

    After tool calls, the system prompt of that call also says so (`_LAST_CALL`), and is not kept:
    in EVAL-03, 10 of 36 runs ended on a plan such as "Let me check the data sources", written on
    a call with no tools left. It now says plainly when the question was not answered.

    A model can still call a tool it was not offered, or give an answer that fails validation.
    With no call left, either ended the run with the same error, so this call is made again, at
    most twice, without that reply (#1020, A7).
    """
    return _FinalAnswerMiddleware(max_model_calls)


class _FinalAnswerMiddleware(AgentMiddleware[Any, Any]):
    def __init__(self, max_model_calls: int) -> None:
        super().__init__()
        self._max_model_calls = max_model_calls

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        calls = _model_calls_this_run(request.messages)
        if calls >= self._max_model_calls - 1:
            request = request.override(tools=[])
            prompt = request.system_message.text if request.system_message is not None else ""
            if calls:
                note = f"{prompt}\n\n{_LAST_CALL}" if prompt else _LAST_CALL
                request = request.override(system_message=SystemMessage(note))
            for retry in range(_MAX_LAST_CALL_RETRIES):
                response = await handler(request)
                if not _needs_another_call(response):
                    return response
                logger.warning("last_call_retry", retry_attempt=retry + 1)
        return await handler(request)


_MAX_LAST_CALL_RETRIES = 2


def _needs_another_call(response: Any) -> bool:
    """Whether a reply holds only tool calls, or a refused answer, so the run cannot end on it."""
    if getattr(response, "structured_response", None) is not None:
        return False
    return any(isinstance(m, AIMessage) and m.tool_calls for m in getattr(response, "result", ()))


_LAST_CALL = (
    "No tools are left in this answer: answer now from the tool results above. If they do not "
    "answer the question, say plainly that it was not answered and why. Never say what you will "
    "do next."
)


def knowledge_first_middleware(*, list_data: bool = False) -> AgentMiddleware:
    """Make the run's first model call a knowledge search, when the caller may search.

    The prompt asks for a search before a factual answer, but a model often answers from general
    knowledge without one, which leaves the answer ungrounded (RAG-08.01's live eval). That call
    is offered `search_knowledge` alone, with no structured answer, and must call it; the model
    still writes the query. It sits inside the tool authorization middleware, so it sees only the
    tools the caller may use, and inside the final-answer step, which wins on a one-call run.

    With `list_data`, a caller who has no search tool but may ask connected data is made to list
    it instead. Asked "Which company assets are assigned to me?", a model said that it had no
    access to such records, without looking (#1020).
    """
    return _KnowledgeFirstMiddleware(list_data)


class _KnowledgeFirstMiddleware(AgentMiddleware[Any, Any]):
    def __init__(self, list_data: bool) -> None:
        super().__init__()
        self._list_data = list_data

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        if _model_calls_this_run(request.messages) == 0:
            offered = {_tool_name(tool): tool for tool in request.tools}
            first = offered.get(_KNOWLEDGE_SEARCH)
            if first is None and self._list_data:
                first = offered.get("data_list_sources")
            if first is not None:
                response = await handler(
                    request.override(tools=[first], tool_choice="any", response_format=None)
                )
                if not any(
                    isinstance(m, AIMessage) and m.tool_calls
                    for m in getattr(response, "result", [])
                ):
                    # A provider that ignores `tool_choice`: the answer is then ungrounded.
                    logger.warning("knowledge_first_search_skipped", tool=_tool_name(first))
                return response
        return await handler(request)


_KNOWLEDGE_SEARCH = "search_knowledge"


_LISTINGS = frozenset({"list_knowledge_bases", "data_list_sources"})


def spent_tools_middleware() -> AgentMiddleware:
    """Stop offering a tool whose further calls this run cannot help.

    A listing that answered this run is not offered again: within a run its result does not
    change. `search_knowledge` is not offered again once a search failed after one that
    succeeded: the tool refuses a repeated search and caps searches a run, and an outage is not
    over within the run, so the model answers from the passages it has. Seen live, runs spent
    six calls on repeated listings and searches (DG-02.18's L06), or five refused repeats of one
    search (DG-02.19's N10), and the data query came too late to recover from a refusal.
    """
    return _SpentToolsMiddleware()


class _SpentToolsMiddleware(AgentMiddleware[Any, Any]):
    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        spent = _spent_tools(request.messages)
        tools = [tool for tool in request.tools if _tool_name(tool) not in spent]
        if len(tools) < len(request.tools):
            logger.info(
                "tools_withheld", tools=sorted(spent & {_tool_name(t) for t in request.tools})
            )
            request = request.override(tools=tools)
        return await handler(request)


def _spent_tools(messages: Sequence[Any]) -> set[str]:
    """The tools `spent_tools_middleware` no longer offers, read from this run's tool results."""
    spent: set[str] = set()
    searched = False
    for message in _since_user(messages):
        if not isinstance(message, ToolMessage):
            continue
        ok = message.status != "error"
        if message.name in _LISTINGS and ok:
            spent.add(message.name)
        elif message.name == _KNOWLEDGE_SEARCH:
            if ok:
                searched = True
            elif searched:
                spent.add(_KNOWLEDGE_SEARCH)
    return spent


def _since_user(messages: Sequence[Any]) -> list[Any]:
    """This run's messages: those after the user's latest message."""
    for index in range(len(messages) - 1, -1, -1):
        if isinstance(messages[index], HumanMessage):
            return list(messages[index + 1 :])
    return list(messages)


def query_after_find_middleware() -> AgentMiddleware:
    """Make the model query a table it found before it answers from it.

    In RAG-11.01's live eval a model found the table and then answered a total from its sample
    rows, made one up, or said it would query and stopped; some guessed a handle and called
    `query_table` beside `find_tables`, which failed. When the model answers after `find_tables`
    found tables with no `query_table` call after them, that answer is set aside (its tokens
    are still charged) and the call is made again offering `query_table` alone, which the model
    must call, with a note saying why; the note is not kept in the thread. The tool's result
    reaches the model, which answers on its next call. Once per `find_tables` result, whose
    calls are capped; inside tool authorization, so only for callers who may use
    `query_table`; and the final-answer step offers no tools, so the run's last call answers.
    """
    return _QueryAfterFindMiddleware()


class _QueryAfterFindMiddleware(AgentMiddleware[Any, Any]):
    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        response = await handler(request)
        query = [tool for tool in request.tools if _tool_name(tool) == _QUERY_TABLE]
        has_query_call = any(
            isinstance(m, AIMessage) and any(c["name"] == _QUERY_TABLE for c in m.tool_calls)
            for m in getattr(response, "result", [])
        )
        if (
            getattr(response, "structured_response", None) is None
            or has_query_call
            or not query
            or not _tables_found_not_queried(request.messages)
        ):
            return response
        logger.warning("table_query_requested")
        forced = await handler(
            request.override(
                messages=[*request.messages, HumanMessage(_QUERY_FIRST)],
                tools=query,
                tool_choice="any",
                response_format=None,
            )
        )
        # A provider that ignores `tool_choice`: its reply has no answer, so the first one stands.
        queried = any(
            isinstance(m, AIMessage) and any(c["name"] == _QUERY_TABLE for c in m.tool_calls)
            for m in getattr(forced, "result", [])
        )
        if not queried:
            logger.warning("table_query_skipped")
        kept, discarded = (forced, response) if queried else (response, forced)
        for message in getattr(discarded, "result", []):
            if isinstance(message, AIMessage):
                _charge_discarded_attempt(request, message)
        return kept


_FIND_TABLES = "find_tables"
_QUERY_TABLE = "query_table"
_QUERY_FIRST = (
    "You found tables but did not query them after finding them. Call query_table on a table "
    "handle from find_tables now: sample rows hold only a few of a table's rows."
)


def data_after_search_middleware(
    max_model_calls: int, tainting: frozenset[str] = frozenset()
) -> AgentMiddleware:
    """Make the model query the data once after a knowledge search, before the run answers.

    In DG-02.07's live run, 8 of 12 combined questions ended after a knowledge search with no
    `data_ask` or `data_query_metric` call. Asking again with the answer still offered (DG-02.09)
    and forcing a call only when the model said the documents lacked the figure (DG-02.13) left
    it to the model: in DG-02.18's diagnosis it declined and cited the rule with
    `not_in_documents` false, or spent its calls repeating listings until the last call, which
    offers no tools. So, after a successful `search_knowledge` with no answered data query this
    run, two calls are made offering only those two tools, which the model must call, with a
    note saying why that is not kept in the thread: one that answered, made again; and the
    run's second-to-last call, before the model replies, so the last call answers with the
    data. Documents then data, even when the documents alone answer: that costs one gateway
    call (owner's choice). If the model still does not call one, e.g. a provider that ignores
    `tool_choice`, the answer stands, or the call is made as asked. Inside tool authorization,
    so only for callers who may use those tools; the final-answer step offers no tools, so the
    run's last call answers.

    An answer the documents gave stands when the query would wait for a human: a question to a
    workspace's own database after the run read something else (ADR 0024 decision 13). Otherwise
    nearly every question in a workspace with documents and a database would need an approval.
    """
    return _DataAfterSearchMiddleware(max_model_calls, tainting)


class _DataAfterSearchMiddleware(AgentMiddleware[Any, Any]):
    def __init__(self, max_model_calls: int, tainting: frozenset[str]) -> None:
        super().__init__()
        self._max_model_calls = max_model_calls
        self._tainting = tainting

    def _needless(self, answer: Any, forced: Any, messages: Sequence[Any]) -> bool:
        """Whether the run has its answer, and a query would only make the user approve it.

        It has one when it cites a passage, or listed the knowledge bases to say what the user
        can ask. In #1020's runs, an answer with neither only offered to look, or was a refusal.
        """
        waits = any(
            _leaves_for_own_source(call["args"].get("source_id"), messages, self._tainting)
            for m in forced.result
            if isinstance(m, AIMessage)
            for call in m.tool_calls
        )
        if not waits or answer.refused or answer.not_in_documents:
            return False
        results = [m for m in messages[_run_start(messages) :] if isinstance(m, ToolMessage)]
        if any(m.name == "list_knowledge_bases" and m.status != "error" for m in results):
            return True
        # The IDs are the model's text: only one that a tool of this run returned counts.
        found = {cite for m in results if isinstance(m.artifact, dict) for cite in m.artifact}
        return not found.isdisjoint(answer.citations)

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        query = [tool for tool in request.tools if _tool_name(tool) in _DATA_QUERY]
        if not query or not _searched_not_queried(request.messages):
            return await handler(request)
        if _model_calls_this_run(request.messages) >= self._max_model_calls - 2:
            # The last call with tools: the model must query now, or the run ends without.
            logger.warning("data_query_required", at="last_tool_call")
            forced = await _force_query(request, handler, query)
            if forced is not None and _queries_data(forced):
                return forced
            logger.warning("data_query_skipped")
            response = await handler(request)
            return _keep(request, response, *([forced] if forced is not None else []))
        response = await handler(request)
        if getattr(response, "structured_response", None) is None:
            return response
        logger.warning("data_query_required", at="answer")
        forced = await _force_query(request, handler, query)
        if forced is not None and _queries_data(forced):
            if self._needless(response.structured_response, forced, request.messages):
                logger.info("data_query_not_worth_an_approval")
                return _keep(request, response, forced)
            return _keep(request, forced, response)
        # A provider that ignores `tool_choice`: its reply has no answer, so the first one stands.
        logger.warning("data_query_skipped")
        return _keep(request, response, *([forced] if forced is not None else []))


async def _force_query(request: Any, handler: Any, query: list[Any]) -> Any:
    """The call made again offering only the data tools, which the model must call.

    A provider that ignores `tools` may add a call to a tool it was not offered: only the data
    calls are kept (security review)."""
    try:
        forced = await handler(
            request.override(
                messages=[*request.messages, HumanMessage(_QUERY_DATA)],
                tools=query,
                tool_choice="any",
                response_format=None,
            )
        )
    except Exception as exc:  # noqa: BLE001 - e.g. a provider refusing `tool_choice`
        logger.warning("data_query_requirement_failed", error=type(exc).__name__)
        return None
    replies = getattr(forced, "result", [])
    if not _queries_data(forced) or not isinstance(replies[0], AIMessage):
        return forced
    calls = [c for c in replies[0].tool_calls if c["name"] in _DATA_QUERY]
    if len(calls) < len(replies[0].tool_calls):
        logger.warning("data_query_extra_calls_dropped")
        return ModelResponse(result=[replies[0].model_copy(update={"tool_calls": calls})])
    return forced


def _queries_data(response: Any) -> bool:
    return any(
        isinstance(m, AIMessage) and any(c["name"] in _DATA_QUERY for c in m.tool_calls)
        for m in getattr(response, "result", [])
    )


def _keep(request: Any, kept: Any, *discarded: Any) -> Any:
    """`kept`, with the tokens of the replies set aside charged to the run."""
    for response in discarded:
        for message in getattr(response, "result", []):
            if isinstance(message, AIMessage):
                _charge_discarded_attempt(request, message)
    return kept


_DATA_QUERY = frozenset({"data_ask", "data_query_metric"})
MAX_FAILED_DATA_CALLS = 2  # failed data calls in a run after which the model is not asked again
_QUERY_DATA = (
    "You searched the documents but have not queried the data. Call data_ask or "
    "data_query_metric now, with any rule, threshold, period or group a passage you found gave; "
    "you answer after its result."
)


def _searched_not_queried(messages: Sequence[Any]) -> bool:
    """Whether `search_knowledge` succeeded this run and no data query was answered this run.

    A data query the gateway answered counts, a refusal such as `not_in_data` included. A call
    that failed as a tool error does not: in DG-02.13's diagnosis the model sent a wrong
    `source_id`, was told the right one, and then answered that it would query, unasked. After
    `MAX_FAILED_DATA_CALLS` failed calls the model has tried: a data service that is down must not
    cost a nudge on every model call of the run (security review)."""
    searched, failed = False, 0
    for message in messages[_run_start(messages) :]:
        if not isinstance(message, ToolMessage):
            continue
        if message.name in _DATA_QUERY:
            if message.status != "error":
                return False
            failed += 1
        searched |= message.name == _KNOWLEDGE_SEARCH and message.status != "error"
    return searched and failed < MAX_FAILED_DATA_CALLS


def _tables_found_not_queried(messages: Sequence[Any]) -> bool:
    """Whether `find_tables` returned a table this run that no later model reply queried.

    A `query_table` call sent with `find_tables`, in the same reply, does not count: the model
    had not seen the tables, so its handle was a guess.
    """
    found = queried = -1
    replies = 0
    for message in messages[_run_start(messages) :]:
        replies += isinstance(message, AIMessage)
        if not isinstance(message, ToolMessage):
            continue
        if message.name == _QUERY_TABLE:
            queried = replies
        elif message.name == _FIND_TABLES and message.status != "error" and message.artifact:
            found = replies
    return found >= 0 and queried <= found


def _run_start(messages: Sequence[Any]) -> int:
    """The index just after the user's last message: earlier ones are the thread's history."""
    for index in range(len(messages) - 1, -1, -1):
        if isinstance(messages[index], HumanMessage):
            return index + 1
    return 0


def _model_calls_this_run(messages: Sequence[Any]) -> int:
    """Model replies since the user's message: earlier turns are the thread's history."""
    calls = 0
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        calls += isinstance(message, AIMessage)
    return calls


def _failed_answers_this_run(messages: Sequence[Any]) -> int:
    """Structured-output tool calls this run that were answered with an error, not accepted."""
    failed = 0
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        if isinstance(message, ToolMessage) and message.name == _STRUCTURED_OUTPUT_TOOL:
            failed += 1
    return failed


def _charge_discarded_attempt(request: Any, message: AIMessage) -> None:
    context = request.runtime.context
    if isinstance(context, AuthorizationContext) and context.usage is not None:
        model = message.response_metadata.get("model_name")
        context.usage.record(message.usage_metadata, str(model) if model else None)


def _is_empty_reply(response: Any) -> bool:
    """Whether the model's reply has no text and no tool call, valid or truncated."""
    messages = getattr(response, "result", None)
    return isinstance(messages, list) and len(messages) == 1 and _is_empty_message(messages[0])


def _is_empty_message(reply: Any) -> bool:
    return (
        isinstance(reply, AIMessage)
        and not reply.tool_calls
        and not reply.invalid_tool_calls
        and not reply.text.strip()
    )


_APPROVAL_PROMPT = "Run this tool? It changes data outside this conversation."
_TAINTED_APPROVAL_PROMPT = "Run this tool? It sends data out after this run read tool results."
_SOURCE_APPROVAL_PROMPT = (
    "Send this question to your {} database? Whoever runs it can read the question, and this "
    "conversation has read other things."
)


# Set on a stored answer whose run had read untrusted or private data: the answer may carry it.
TAINT_KEY = "tainted"
# Beside it, when the run had read nothing but these data sources: their IDs (ADR 0024).
TAINT_SOURCES_KEY = "tainted_by_sources"
# Set on a stored answer whose conversation had read a workspace's own database and something else:
# a planted row could have put what the rest said in a link, so clients show links as text.
PLAIN_LINKS_KEY = "plain_links"
_ELSEWHERE = "elsewhere"


def is_tainted(messages: Sequence[BaseMessage], tainting: frozenset[str]) -> bool:
    """Whether the model has seen untrusted or private data: a result of a tainting tool in
    this run, a stored answer of an earlier run that had (thread history keeps answers but
    no tool messages, ADR 0005), or text the user pasted (ADR 0020). A failed call
    returned fixed text, not the tool's data."""
    return any(
        (isinstance(m, ToolMessage) and m.name in tainting and m.status != "error")
        or (isinstance(m, AIMessage) and m.additional_kwargs.get(TAINT_KEY) is True)
        or pasted_text_of(m) is not None
        for m in messages
    )


def _run_is_tainted(state: Any, tainting: frozenset[str]) -> bool:
    return is_tainted(state.get("messages", []) if isinstance(state, dict) else [], tainting)


def tainting_sources(messages: Sequence[BaseMessage], tainting: frozenset[str]) -> set[str]:
    """What tainted the run: the IDs of the data sources asked, and `_ELSEWHERE` for the rest.
    A list of the sources says nothing private, and a knowledge search that found nothing read
    nothing, so they count as neither."""
    asked = {
        call["id"]: call["args"].get("source_id")
        for m in messages
        if isinstance(m, AIMessage)
        for call in m.tool_calls
    }
    found: set[str] = set()
    for m in messages:
        if not is_tainted([m], tainting) or m.name == "data_list_sources":
            continue
        if isinstance(m, ToolMessage) and m.name == _KNOWLEDGE_SEARCH and m.artifact == {}:
            continue  # it returns a citation for every passage it shows
        if isinstance(m, ToolMessage) and m.name in DATA_TOOL_SCOPES:
            cited = m.artifact.values() if isinstance(m.artifact, dict) else ()
            source = next((c["source_id"] for c in cited), asked.get(m.tool_call_id))
            found.add(source if isinstance(source, str) else _ELSEWHERE)
        elif isinstance(m, AIMessage) and TAINT_SOURCES_KEY in m.additional_kwargs:
            found.update(m.additional_kwargs[TAINT_SOURCES_KEY])
        else:
            found.add(_ELSEWHERE)
    return found


def taint_stamp(messages: Sequence[BaseMessage], tainting: frozenset[str]) -> dict[str, Any]:
    """What a stored answer says about what its run had read; empty when nothing tainted it."""
    if not is_tainted(messages, tainting):
        return {}
    sources = tainting_sources(messages, tainting)
    only = {} if _ELSEWHERE in sources else {TAINT_SOURCES_KEY: sorted(sources)}
    mixed = len(sources) > 1 and any(s.startswith(OWN_SOURCE_PREFIX) for s in sources)
    return {TAINT_KEY: True, **only, **({PLAIN_LINKS_KEY: True} if mixed else {})}


def _could_carry_out(spec: ToolSpec, tainting: frozenset[str], request: Any) -> bool:
    """Whether this read call could take something the run has read to someone else."""
    if not spec.asks_source:
        return _run_is_tainted(request.state, tainting)
    messages = request.state.get("messages", []) if isinstance(request.state, dict) else []
    return _leaves_for_own_source(request.tool_call["args"].get("source_id"), messages, tainting)


def _leaves_for_own_source(
    asked: Any, messages: Sequence[BaseMessage], tainting: frozenset[str]
) -> bool:
    """Whether a question to `asked`, the model's text, goes to a workspace's own database after
    the run read anything else."""
    if not (isinstance(asked, str) and asked.startswith(OWN_SOURCE_PREFIX)):
        return False  # the operator's source, or none: a workspace's is never asked by another id
    found = tainting_sources(messages, tainting)
    return _ELSEWHERE in found or any(source != asked for source in found)


def _source_approval(tool_call: Any, state: Any, runtime: Any) -> str:  # noqa: ARG001
    whose = "company's" if _in_workspace(runtime.context) else "own"
    return _SOURCE_APPROVAL_PROMPT.format(whose)


def _unless_unsupported(
    spec: ToolSpec, when: Callable[[Any], bool] | None
) -> Callable[[Any], bool]:
    """`when`, but never ask about a call that a company workspace refuses anyway."""

    def ask(request: Any) -> bool:
        if not spec.in_workspaces and _in_workspace(request.runtime.context):
            return False
        return when is None or when(request)

    return ask


def approval_middleware(registry: ToolRegistry) -> AgentMiddleware | None:
    """Pause the run for a human decision before any `mutating` tool runs (ADR 0009 decision 6).

    All the model's gated calls in one turn are decided together in one interrupt, by `approve`
    or `reject` only: a reviewer cannot edit the call or answer in the tool's place, so what
    runs is exactly what was shown. The run resumes from the thread's checkpoint, which is why
    an agent with gated tools is compiled to inherit its caller's checkpointer.
    """
    gated: dict[str, InterruptOnConfig] = {}
    for spec in registry.mutating():
        gated[spec.name] = InterruptOnConfig(
            allowed_decisions=["approve", "reject"],
            description=_APPROVAL_PROMPT,
            when=_unless_unsupported(spec, spec.approval_when),
        )
    if registry.can_pause:
        # The lethal trifecta: after untrusted or private data entered the run, a read tool's
        # arguments can carry it out. Injected text must not be able to do that unseen.
        tainting = registry.tainting()
        for spec in registry.gated_after_taint():
            gated[spec.name] = InterruptOnConfig(
                allowed_decisions=["approve", "reject"],
                description=_source_approval if spec.asks_source else _TAINTED_APPROVAL_PROMPT,
                when=_unless_unsupported(spec, partial(_could_carry_out, spec, tainting)),
            )
    if not gated:
        return None
    return HumanInTheLoopMiddleware(interrupt_on=dict(gated), interrupt_mode="batched")


def _throttled(inner: AgentMiddleware, settings: Settings) -> AgentMiddleware:
    """Each provider call, retries included, waits for a free slot under the configured rate."""
    limit = settings.provider_max_requests_per_minute
    return inner if limit is None else ThrottledModelCalls(inner, shared_throttle(limit))


def _data_tool_bounds(settings: Settings) -> dict[str, float]:
    """The data tools time out on their own, after `APP_DATA_GATEWAY_TIMEOUT_SECONDS`, and say
    the data service is unavailable, so the run goes on. Their bound here sits above that, by
    the usual tool budget, so it only catches a call the tool's own timeout did not end."""
    if not settings.data_gateway_url:
        return {}
    bound = settings.data_gateway_timeout_seconds + settings.tool_timeout_seconds
    return dict.fromkeys(DATA_TOOL_SCOPES, bound)


def agent_middleware(settings: Settings, registry: ToolRegistry) -> list[AgentMiddleware]:
    """The agent's middleware, outermost first."""
    fallback = model_fallback_middleware(settings)
    approval = approval_middleware(registry)
    return [
        # Outside the tracing layer: each attempt is its own `chat` span.
        empty_reply_retry_middleware(),
        structured_output_retry_middleware(),
        final_answer_middleware(settings.max_agent_iterations),
        answer_after_tools_middleware(),
        tracing_middleware(settings),
        tool_authorization_middleware(registry),
        knowledge_first_middleware(list_data=settings.data_gateway_list_first),
        spent_tools_middleware(),
        query_after_find_middleware(),
        data_after_search_middleware(settings.max_agent_iterations, registry.tainting()),
        *([approval] if approval else []),
        tool_failure_isolation_middleware(),
        tool_timeout_middleware(settings.tool_timeout_seconds, _data_tool_bounds(settings)),
        # Inside everything that reads the reply's answer.
        several_answers_middleware(),
        # Directly outside the provider retries: a model is retried, then the next is tried.
        *([fallback] if fallback else []),
        _throttled(provider_retry_middleware(settings), settings),
        # Innermost, so every call gets it and all the middleware above sees the request alone.
        PastedTextMiddleware(),
    ]


def create_main_agent(settings: Settings, registry: ToolRegistry) -> Any:
    """Create the configurable LangChain agent harness with the registry's tools."""
    model = create_chat_model(settings)
    return create_agent(
        model=model,
        tools=registry.tools(),
        system_prompt=load_prompt("system/main.md"),
        response_format=AgentAnswer,
        middleware=agent_middleware(settings, registry),
        name="neuron_main_agent",
        context_schema=AuthorizationContext,
        # Runs as a subgraph of the main graph. Thread history is only the main graph's user
        # turns and final answers (ADR 0005), so without gated tools its internal state (tool
        # calls and results) is not checkpointed. With them it must inherit the main graph's
        # checkpointer (`None`), or an approved call would be lost on resume (ADR 0009).
        checkpointer=None if registry.gated() else False,
    )


def _tool_name(tool: dict[str, Any] | type | Callable[..., Any] | BaseTool) -> str | None:
    if isinstance(tool, BaseTool):
        return tool.name
    if isinstance(tool, dict):
        function = tool.get("function")
        name = function.get("name") if isinstance(function, dict) else tool.get("name")
        return name if isinstance(name, str) else None
    return getattr(tool, "__name__", None)


# A `cite_id` in a knowledge tool's result block (`knowledge/tools.py`).
_CITE_ID = re.compile(r'"cite_id": "([A-Za-z0-9_-]{1,64})"')


class _FakeChatModel(FakeListChatModel):
    """`FakeListChatModel` that tolerates `create_agent`'s unconditional `bind_tools` call.

    `create_agent` always calls `model.bind_tools(...)` to wire the approved tool set,
    even when `create_chat_model` falls back to this model because no provider key is
    configured. The base `bind_tools` raises `NotImplementedError`; this fake model
    never calls tools, so binding is a no-op that returns itself unchanged.

    With `ttft_ms`, `tokens_per_second` or `output_tokens` set it streams one word per
    token after a first-token delay, so load tests see a realistic latency profile.
    """

    ttft_ms: int = 0
    tokens_per_second: int = 0
    output_tokens: int | None = None
    bound_tool_names: tuple[str, ...] = ()

    def _shaped(self) -> bool:
        return bool(self.ttft_ms or self.tokens_per_second or self.output_tokens is not None)

    def _note_to_remember(self, messages: list[BaseMessage]) -> str | None:
        """The text of a `remember: ...` user turn when the memory tool is bound."""
        if "remember" not in self.bound_tool_names or not messages:
            return None
        last = messages[-1]
        if not isinstance(last, HumanMessage) or not isinstance(last.content, str):
            return None
        prefix = "remember:"
        return last.content[len(prefix) :].strip() if last.content.startswith(prefix) else None

    def _knowledge_step(self, messages: list[BaseMessage]) -> dict[str, Any] | None:
        """A scripted knowledge turn, for browser tests of citations (RAG-06.02): a `search: ...`
        user turn searches knowledge, and the search's result is answered citing its first
        `cite_id` (read from the result text, as a model would). The search needs
        `search_knowledge` bound, the answer the `AgentAnswer` output tool; otherwise the reply
        is the usual text."""
        bound = set(self.bound_tool_names)
        last = messages[-1] if messages else None
        prefix = "search:"
        if (
            _KNOWLEDGE_SEARCH in bound
            and isinstance(last, HumanMessage)
            and isinstance(last.content, str)
            and last.content.startswith(prefix)
        ):
            query = last.content[len(prefix) :].strip()
            return {"name": "search_knowledge", "args": {"query": query}, "id": uuid.uuid4().hex}
        if (
            _STRUCTURED_OUTPUT_TOOL in bound
            and isinstance(last, ToolMessage)
            and last.name == _KNOWLEDGE_SEARCH
        ):
            found = _CITE_ID.search(str(last.content))
            answer = {
                "answer": "From your documents." if found else "Your documents do not say.",
                "confidence": 0.9,
                "citations": [found.group(1)] if found else [],
            }
            return {"name": _STRUCTURED_OUTPUT_TOOL, "args": answer, "id": uuid.uuid4().hex}
        return None

    def _words(self) -> list[str]:
        if self.output_tokens is None:
            return [self.responses[0]]
        return ["token"] * self.output_tokens

    def _call(self, *args: Any, **kwargs: Any) -> str:
        if not self._shaped():
            return super()._call(*args, **kwargs)
        words = self._words()
        delay = self.ttft_ms / 1000
        if self.tokens_per_second:
            delay += len(words) / self.tokens_per_second
        time.sleep(delay)
        return " ".join(words)

    async def _agenerate(
        self, messages: list[BaseMessage], *args: Any, **kwargs: Any
    ) -> ChatResult:
        step = self._knowledge_step(messages)
        if step is not None:
            return ChatResult(
                generations=[ChatGeneration(message=AIMessage("", tool_calls=[step]))]
            )
        note = self._note_to_remember(messages) if self._shaped() else None
        if note is None:
            return await super()._agenerate(messages, *args, **kwargs)
        await asyncio.sleep(self.ttft_ms / 1000)
        call = {"name": "remember", "args": {"text": note}, "id": uuid.uuid4().hex}
        return ChatResult(generations=[ChatGeneration(message=AIMessage("", tool_calls=[call]))])

    async def _astream(
        self, messages: list[BaseMessage], *args: Any, **kwargs: Any
    ) -> AsyncIterator[ChatGenerationChunk]:
        step = self._knowledge_step(messages)
        if step is not None:
            scripted = {**step, "args": json.dumps(step["args"]), "index": 0}
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="", tool_call_chunks=[scripted], chunk_position="last"
                )
            )
            return
        if not self._shaped():
            async for chunk in super()._astream(messages, *args, **kwargs):
                yield chunk
            return
        note = self._note_to_remember(messages)
        if note is not None:
            # Load scenario (c): a mutating tool call, so the run pauses for approval.
            await asyncio.sleep(self.ttft_ms / 1000)
            call = {"name": "remember", "args": json.dumps({"text": note}), "id": uuid.uuid4().hex}
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[{**call, "index": 0}],
                    chunk_position="last",
                )
            )
            return
        words = self._words()
        await asyncio.sleep(self.ttft_ms / 1000)
        for index, word in enumerate(words):
            last = index == len(words) - 1
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content=word if last else f"{word} ",
                    chunk_position="last" if last else None,
                )
            )
            if self.tokens_per_second and not last:
                await asyncio.sleep(1 / self.tokens_per_second)

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Callable[..., Any] | BaseTool],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> Runnable[LanguageModelInput, AIMessage]:
        names = tuple(name for tool in tools if isinstance(name := _tool_name(tool), str) and name)
        return self.model_copy(update={"bound_tool_names": names})


# NVIDIA's API catalog is OpenAI-compatible, so both providers share `ChatOpenAI` and the
# `openai` error taxonomy that retries and error classification rely on.
_NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"


def create_chat_model(
    settings: Settings, identifier: str | None = None
) -> ChatOpenAI | ChatAnthropic | _FakeChatModel:
    """Create the chat model (default: `APP_DEFAULT_MODEL`) with provider-specific limits."""
    provider, model_name = _split_model_identifier(identifier or settings.default_model)
    if provider not in SUPPORTED_PROVIDERS:
        raise ConfigurationError(f"unsupported model provider: {provider}")

    api_key = settings.provider_api_key(provider)
    if provider == "openai_compatible":
        # A self-hosted server (RAG-10.05): never the fake model, since it needs no key. The
        # key is always passed, so `ChatOpenAI` never sends OPENAI_API_KEY from the environment
        # to this server.
        return ChatOpenAI(
            model=model_name,
            api_key=api_key.get_secret_value() if api_key else "unused",
            base_url=settings.openai_compatible_base_url,
            stream_usage=True,
            timeout=settings.request_timeout_seconds,
            max_tokens=settings.max_output_tokens,
            max_retries=0,
        )
    if settings.env in {"development", "test"} and api_key is None:
        return _FakeChatModel(
            responses=["Local test response."],
            ttft_ms=settings.fake_model_ttft_ms,
            tokens_per_second=settings.fake_model_tokens_per_second,
            output_tokens=settings.fake_model_output_tokens,
        )

    if provider == "anthropic":
        # Imported here: most deployments never use it, and the client is slow to import.
        from langchain_anthropic import ChatAnthropic  # noqa: PLC0415

        return ChatAnthropic(
            model=model_name,
            api_key=api_key,
            timeout=settings.request_timeout_seconds,
            max_tokens=settings.max_output_tokens,
            max_retries=0,
        )

    provider_options: dict[str, Any] = {}
    if provider == "nvidia":
        # ChatOpenAI only reports streamed token usage by default for OpenAI's own endpoint;
        # per-user token budgets need it here too.
        provider_options = {"base_url": _NVIDIA_BASE_URL, "stream_usage": True}
    return ChatOpenAI(
        model=model_name,
        api_key=api_key.get_secret_value() if api_key else None,
        timeout=settings.request_timeout_seconds,
        max_tokens=settings.max_output_tokens,
        max_retries=0,
        **provider_options,
    )


# After the default model fails, later calls skip it for this long and go straight to the
# fallbacks. A hung model otherwise costs every model call of every run its full timeout.
_PRIMARY_COOLDOWN_SECONDS = 60.0


def model_fallback_middleware(settings: Settings) -> AgentMiddleware | None:
    """Try `APP_FALLBACK_MODELS` in order when the default model's call has failed.

    It sits outside the provider retries, so a model is retried before the next one is tried,
    and each fallback model gets the same retries. Once the default model has failed, it is
    skipped for `_PRIMARY_COOLDOWN_SECONDS` (per process), then tried again.
    """
    if not settings.fallback_models:
        return None
    models = [create_chat_model(settings, identifier) for identifier in settings.fallback_models]
    return _ModelFallbackMiddleware(settings.default_model, settings.fallback_models, models)


class _ModelFallbackMiddleware(ModelFallbackMiddleware):
    """`ModelFallbackMiddleware` that counts and logs each switch, with identifiers only."""

    def __init__(self, primary: str, identifiers: Sequence[str], models: Sequence[Any]) -> None:
        super().__init__(*models)
        self._chain = [primary, *identifiers]
        self._primary_down_until = 0.0

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        attempt = 0
        skip_primary = time.monotonic() < self._primary_down_until

        async def counting_handler(req: Any) -> Any:
            nonlocal attempt
            attempt += 1
            if attempt == 1:
                if skip_primary:
                    raise _PrimaryCoolingDownError
                try:
                    return await handler(req)
                except Exception as exc:
                    # Only a model that is down for everyone; one request's bad input is not.
                    if _is_model_unavailable(exc):
                        self._primary_down_until = max(
                            self._primary_down_until,
                            time.monotonic() + _PRIMARY_COOLDOWN_SECONDS,
                        )
                    raise
            source, target = self._chain[attempt - 2], self._chain[attempt - 1]
            metrics.record_model_fallback(source, target)
            logger.warning(
                "model_fallback", from_model=source, to_model=target, primary_skipped=skip_primary
            )
            return await handler(req)

        return await super().awrap_model_call(request, counting_handler)


_MODEL_UNAVAILABLE_ERRORS: tuple[type[Exception], ...] = (
    *_RETRYABLE_PROVIDER_ERRORS,
    openai.NotFoundError,
    openai.AuthenticationError,
    openai.PermissionDeniedError,
    ModelNotFoundError,
    ModelAuthenticationError,
    ModelPermissionDeniedError,
    ModelTimeoutError,
    ModelConnectionError,
    ModelRateLimitError,
)


def _is_model_unavailable(exc: Exception) -> bool:
    """A failure of the model for every caller: timeout, connection, 5xx, 429, 404, bad key.

    Not a request's own fault (invalid request, context overflow, content filter, a bad
    structured answer), which untrusted input can cause and which must not move other users
    to the fallback.
    """
    if isinstance(exc, GraphBubbleUp | LangChainStructuredOutputError):
        return False
    return isinstance(exc, _MODEL_UNAVAILABLE_ERRORS) or (
        isinstance(exc, ModelError) and exc.is_retryable
    )


class _PrimaryCoolingDownError(Exception):
    """The default model failed recently and is skipped until its cooldown ends."""


def model_call_steps(agent: Any) -> int:
    """The LangGraph steps one model call and its tool calls take in `agent`.

    Every node of the agent loop runs once per model call: the model, the tools and, with
    approval-gated tools, the approval check after each call. A budget of two steps per call
    ran out two calls early whenever approval tools were registered, before the final-answer
    step could make the run answer (the security evals' `agent_step_limit_exceeded`). An agent
    with no graph (a test's stand-in) keeps the two steps of a model call and its tools.
    """
    nodes = getattr(agent, "nodes", None)
    return 2 if nodes is None else len([name for name in nodes if name != "__start__"])


def agent_invocation_config(
    settings: Settings, *, run_id: str | None, steps_per_model_call: int = 2
) -> dict[str, Any]:
    """Return the runtime recursion budget and, when known, the run ID for the agent loop.

    `APP_MAX_AGENT_ITERATIONS` counts model calls. LangGraph's `recursion_limit` counts steps:
    each model call and its tool calls take `steps_per_model_call` of them (see
    `model_call_steps`), so N model calls need N times that. The empty-reply retry runs inside
    one model step, so a step can make up to three provider calls; the last one more, as each of
    them can be made again (`final_answer_middleware`).

    `AgentService` always supplies a run ID. Agent Server and LangGraph Studio inputs carry
    only `messages`, so LangGraph generates the run ID for those.
    """
    config: dict[str, Any] = {
        "recursion_limit": steps_per_model_call * settings.max_agent_iterations
    }
    if run_id:
        config["run_id"] = uuid.UUID(run_id)
    return config


def classify_agent_error(exc: Exception) -> AppError:
    """Map a raw exception from the agent harness to the application error taxonomy."""
    if isinstance(exc, AppError):
        return exc
    if _is_quota_error(exc):
        return ProviderQuotaError("model provider has no API credit; add credit to the account")
    # `langchain-core`'s provider-neutral types come first so any provider is classified the
    # same way; the `openai` types stay for errors raised outside a LangChain integration.
    if isinstance(exc, ModelRateLimitError | openai.RateLimitError):
        return AppRateLimitError("model provider rate limit exceeded")
    if isinstance(exc, ModelTimeoutError | openai.APITimeoutError):
        return ProviderTimeoutError("model provider timed out")
    if isinstance(
        exc, ModelAuthenticationError | ModelPermissionDeniedError | openai.AuthenticationError
    ):
        return ConfigurationError("model provider authentication failed")
    if isinstance(exc, ModelNotFoundError | openai.NotFoundError):
        # An unknown model or one the account can't use: retrying never helps.
        return ConfigurationError("model provider has no such model for this account")
    if isinstance(exc, ModelError | openai.OpenAIError):
        return ProviderError("model provider request failed")
    if isinstance(exc, GraphRecursionError):
        return AgentStepLimitError("agent did not finish within the iteration limit")
    if isinstance(exc, LangChainStructuredOutputError):
        return AppStructuredOutputError("agent produced invalid structured output")
    return AgentExecutionError("agent execution failed")


def _split_model_identifier(identifier: str) -> tuple[str, str]:
    provider, separator, model_name = identifier.partition(":")
    if not separator or not provider or not model_name:
        raise ConfigurationError(
            "model identifier must use provider:model format, "
            "for example APP_DEFAULT_MODEL=nvidia:<model-id>"
        )
    return provider, model_name
