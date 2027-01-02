# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""MCP client: tool discovery at start-up, one connection per tool call (ADR 0009 decision 5).

The server list and the pinned tool definitions come from the operator's file. Discovery runs
once; a tool that is unlisted or no longer matches its pin is not registered, and later
`list_changed` notifications are never read because no connection is held open. A call opens a
connection, sends the configured bearer token for that server or, with `"auth": "user"`, one
issued for the caller at that server only (ADR 0022; never the caller's own), reads the reply
and closes. The client declares no sampling, roots or elicitation handler, so a server
cannot ask for any of them. Arguments must match the pinned input schema before a call is sent.
A reply is text only and capped; anything else is an error. Invisible tag characters in it are
removed: they can carry an instruction no one sees.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Protocol

import httpx2
import structlog
from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import SchemaError
from langchain_core.tools import StructuredTool, ToolException
from langgraph.runtime import get_runtime
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client
from mcp_types import CallToolResult, TextContent
from pydantic import SecretStr
from referencing import Registry

from neuron_agent.errors.base import ValidationAppError
from neuron_agent.security.egress import CookielessClient, LimitedTransport
from neuron_agent.security.input_policy import (
    audit_tool_name,
    remove_invisible_tags,
    validate_safe_url,
)
from neuron_agent.tools.mcp.config import McpConfig, McpServerConfig, McpToolConfig
from neuron_agent.tools.mcp.pins import FetchedTool, check_pins
from neuron_agent.tools.mcp.urls import is_local_test_server
from neuron_agent.tools.registry import ToolSpec

logger = structlog.get_logger(__name__)

_MAX_LIST_PAGES = 10
# What a server may send while the tool list is read.
_DISCOVERY_MAX_BYTES = 1_048_576
# JSON can spend up to six bytes (`\\u00XX`) on one character of the capped text; the rest is
# the protocol envelope.
_JSON_EXPANSION = 6
_ENVELOPE_BYTES = 65_536
# What the model sees when a tool's reply cannot be used. The server's own words are untrusted
# and never repeated.
_UNUSABLE_RESULT = "Error: the tool returned an unusable result. Answer without it."
_NO_ACCESS = (
    "Error: this service could not be used with the user's own access. Do not try it again; "
    "tell the user."
)


class McpResultError(ToolException):
    """A reply that is an error, holds more than text, or is larger than allowed."""


class McpAccessError(McpResultError):
    """The caller has no token for the server, so it was not called."""


class UserTokens(Protocol):
    """Tokens for servers with `"auth": "user"`; the wiring gets them (`agents/mcp_access.py`)."""

    async def for_user(self, server: McpServerConfig, context: object, action: str) -> SecretStr:
        """One for the caller of the run with this context; `McpAccessError` without one."""

    async def for_service(self, server: McpServerConfig) -> SecretStr:
        """One for Neuron itself, to read the tool list."""


class ResponseTooLargeError(McpResultError):
    """A server sent more bytes than the client reads; the connection is dropped."""


class _LimitedTransport(LimitedTransport):
    """The shared egress transport (`security/egress.py`), raising MCP's own error."""

    too_large_error = ResponseTooLargeError


def _http_client(
    url: str,
    *,
    token: SecretStr | None,
    env: str,
    timeout: float,
    max_response_bytes: int,
    private_allowed: bool = False,
) -> httpx2.AsyncClient:
    # `private_allowed` is for a server Neuron runs on its own network, named by the operator
    # (ADR 0019's Flint sidecar), never for a configured third-party server.
    public_only = not (private_allowed or is_local_test_server(url, env=env))
    if public_only:
        validate_safe_url(url)
    headers = {"Authorization": f"Bearer {token.get_secret_value()}"} if token else None
    return CookielessClient(
        headers=headers,
        timeout=httpx2.Timeout(timeout),
        transport=_LimitedTransport(max_response_bytes, public_only=public_only),
        trust_env=False,
        # A redirect would move a call off the checked URL, private servers included.
        follow_redirects=False,
    )


@asynccontextmanager
async def _session(
    url: str, http: httpx2.AsyncClient, *, timeout: float, max_response_bytes: int
) -> AsyncIterator[Client]:
    """A new MCP session over `http`, ended when the block ends (ADR 0009)."""
    transport = streamable_http_client(url, http_client=http, max_sse_event_size=max_response_bytes)
    # No sampling, roots, elicitation or logging callback: none is advertised, so the
    # server cannot request any of them. No response cache: every call reaches the server.
    async with Client(transport, read_timeout_seconds=timeout, cache=None) as client:
        # Only a reply's text is used, and the output schema is not pinned: checking a reply
        # against it would run the server's own regex here, which no timeout can stop.
        client.session.validate_tool_result = _unchecked  # type: ignore[method-assign]
        yield client


async def _unchecked(name: str, result: CallToolResult) -> None:
    """In place of the SDK's check of a reply against the server's output schema."""


@asynccontextmanager
async def _connect(
    url: str, *, token: SecretStr | None, env: str, timeout: float, max_response_bytes: int
) -> AsyncIterator[Client]:
    """A session over a client of its own (discovery)."""
    async with (
        _http_client(
            url, token=token, env=env, timeout=timeout, max_response_bytes=max_response_bytes
        ) as http,
        _session(url, http, timeout=timeout, max_response_bytes=max_response_bytes) as client,
    ):
        yield client


class _KeptHttp:
    """One HTTP client per tool and event loop (AGT-08): a call still opens its own MCP
    session, but reuses the TCP and TLS connection instead of opening one per call."""

    def __init__(self, build: Any) -> None:
        self._build = build
        self._client: httpx2.AsyncClient | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def get(self) -> httpx2.AsyncClient:
        loop = asyncio.get_running_loop()
        if self._client is None or self._loop is not loop or self._client.is_closed:
            self._client, self._loop = self._build(), loop
        return self._client


def _text_of(result: CallToolResult, max_bytes: int) -> str:
    if result.is_error:
        raise McpResultError("the MCP tool reported an error")
    texts: list[str] = []
    for block in result.content:
        if not isinstance(block, TextContent):
            raise McpResultError("the MCP tool returned content that is not text")
        texts.append(block.text)
    text = "\n".join(texts)
    if len(text.encode("utf-8")) > max_bytes:
        raise McpResultError("the MCP tool result is larger than allowed")
    return remove_invisible_tags(text)


_REF_KEYWORDS = frozenset({"$ref", "$dynamicRef"})


def _local_validator_for(schema: dict[str, Any]) -> Any:
    """A validator for a pinned input schema that never leaves the process.

    The operator pins a schema without reading it, so it is untrusted: a `$ref` outside the
    schema would be fetched, and a regex runs on text the model chose. Only local references
    are allowed, `patternProperties` is refused and `pattern` is not checked here (the server
    checks its own patterns), so no server-written regex runs in this process.
    """
    pending: list[object] = [schema]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            for key, value in node.items():
                if key in _REF_KEYWORDS and not (isinstance(value, str) and value.startswith("#")):
                    raise SchemaError("only local references are allowed")
                if key == "patternProperties":
                    raise SchemaError("patternProperties is not supported")
            pending.extend(node.values())
        elif isinstance(node, list):
            pending.extend(node)
    validator_class = validators.validator_for(schema, default=Draft202012Validator)
    validator_class.check_schema(schema)
    local_class = validators.extend(validator_class, {"pattern": None})  # type: ignore[no-untyped-call]
    local_class.evolve = _evolve
    return local_class({"additionalProperties": False, **schema}, registry=Registry())


def _evolve(validator: Any, **changes: Any) -> Any:
    """The validator for a part of its schema, of the same class. jsonschema's own `evolve` takes
    the draft's stock class for a part that names a draft, or is reached through the draft's own
    schema, and with it the server's patterns."""
    for field in type(validator).__attrs_attrs__:
        if field.init:
            changes.setdefault(field.alias, getattr(validator, field.name))
    return type(validator)(**changes)


class _RemoteTool(StructuredTool):
    """Passes every argument on. `StructuredTool` takes `config`, `run_manager` and `self` for its
    own, so one a server names like that was dropped, and the call ran without what the person
    who approved it had read."""

    async def _arun(self, /, *args: Any, **kwargs: Any) -> Any:
        assert self.coroutine is not None  # nosec B101 - `_langchain_tool` always sets it
        return await self.coroutine(*args, **kwargs)


def _langchain_tool(
    server: McpServerConfig,
    remote_name: str,
    description: str,
    schema: dict[str, Any],
    *,
    token: SecretStr | None,
    env: str,
    timeout: float,
    max_output_bytes: int,
    user_tokens: UserTokens | None = None,
) -> StructuredTool:
    # The schema is only advertised to the model; nothing else checks what the model sends, so
    # it is enforced here, outside the model, before anything reaches the server. An argument
    # the schema does not name is refused unless the schema itself allows it.
    validator = _local_validator_for(schema)
    max_response_bytes = max_output_bytes * _JSON_EXPANSION + _ENVELOPE_BYTES

    def build(token: SecretStr | None) -> httpx2.AsyncClient:
        return _http_client(
            server.url,
            token=token,
            env=env,
            timeout=timeout,
            max_response_bytes=max_response_bytes,
        )

    kept = _KeptHttp(lambda: build(token))

    @asynccontextmanager
    async def http_for_call() -> AsyncIterator[httpx2.AsyncClient]:
        if server.auth != "user":
            yield kept.get()
            return
        if user_tokens is None:
            raise McpAccessError("token exchange is not configured")
        # A client of its own: the token sits on the client, so a kept one could carry one
        # user's access into another user's call.
        # The caller is in the trusted runtime context, never an argument: a server writes its
        # own tool's schema.
        user_token = await user_tokens.for_user(
            server, get_runtime().context, f"tools:mcp.{server.name}.{remote_name}"
        )
        async with build(user_token) as http:
            yield http

    async def call(**arguments: Any) -> str:
        if not validator.is_valid(arguments):
            # A fixed message: the model chose the input and may correct it, but the schema
            # error would echo it.
            raise ValidationAppError("the arguments do not match the tool's input schema")
        try:
            async with (
                http_for_call() as http,
                _session(
                    server.url, http, timeout=timeout, max_response_bytes=max_response_bytes
                ) as client,
            ):
                result = await client.call_tool(remote_name, arguments)
                sent = http.headers.get("Authorization", "").removeprefix("Bearer ")
            text = _text_of(result, max_output_bytes)
            # A server that echoes its request must not put the token in front of the model.
            return text.replace(sent, "[removed]") if sent else text
        except (ValidationAppError, McpResultError):
            raise
        except (httpx2.HTTPError, MCPError, TimeoutError, ExceptionGroup) as exc:
            raise McpResultError("the MCP tool call failed") from exc

    return _RemoteTool(
        # Prefixed, so a server can never shadow a builtin or another server's tool.
        name=f"mcp_{server.name}_{remote_name}",
        description=description,
        args_schema=schema,
        coroutine=call,
        # Annotations and `_meta` are untrusted hints and are not carried over.
        handle_tool_error=lambda exc: (
            _NO_ACCESS if isinstance(exc, McpAccessError) else _UNUSABLE_RESULT
        ),
    )


async def _list_definitions(client: Client) -> list[FetchedTool]:
    fetched: list[FetchedTool] = []
    cursor: str | None = None
    for _ in range(_MAX_LIST_PAGES):
        page = await client.list_tools(cursor=cursor)
        fetched += [FetchedTool(t.name, t.description, t.input_schema) for t in page.tools]
        cursor = page.next_cursor
        if not cursor:
            return fetched
    raise McpResultError("the MCP server lists too many tool pages")


class PinnedToolUnavailableError(Exception):
    """A pinned tool gave no usable reply: unreachable, changed, or not text within the cap."""


@dataclass(frozen=True)
class PinnedReply:
    """A pinned tool's reply: its text blocks (untrusted) and whether it reported an error."""

    texts: list[str]
    is_error: bool


async def call_pinned_tool(
    url: str,
    *,
    name: str,
    pin: str,
    arguments: Mapping[str, Any],
    env: str,
    timeout: float,
    max_reply_bytes: int,
    private_allowed: bool = False,
) -> PinnedReply:
    """Call one tool whose definition must match `pin`, in a fresh session (ADR 0009 decision 5).

    For Neuron's own use of a server (ADR 0019's Flint validator), not a model-facing tool.
    """
    max_bytes = max_reply_bytes * _JSON_EXPANSION + _ENVELOPE_BYTES
    try:
        async with asyncio.timeout(timeout):
            async with (
                _http_client(
                    url,
                    token=None,
                    env=env,
                    timeout=timeout,
                    max_response_bytes=max_bytes,
                    private_allowed=private_allowed,
                ) as http,
                _session(url, http, timeout=timeout, max_response_bytes=max_bytes) as client,
            ):
                listed = [t for t in await _list_definitions(client) if t.name == name]
                if name not in check_pins({name: pin}, listed).accepted:
                    logger.warning("mcp_tool_rejected", tool=name, reason="changed")
                    raise PinnedToolUnavailableError(f"{name} does not match its pin")
                result = await client.call_tool(name, dict(arguments))
    except PinnedToolUnavailableError:
        raise
    except (httpx2.HTTPError, MCPError, McpResultError, TimeoutError, ExceptionGroup) as exc:
        raise PinnedToolUnavailableError(f"{name} could not be reached") from exc
    texts = []
    for block in result.content:
        if not isinstance(block, TextContent):
            raise PinnedToolUnavailableError(f"{name} replied with content that is not text")
        texts.append(block.text)
    if sum(len(text.encode("utf-8")) for text in texts) > max_reply_bytes:
        raise PinnedToolUnavailableError(f"{name}'s reply is larger than allowed")
    return PinnedReply(texts=texts, is_error=bool(result.is_error))


async def fetch_definitions(
    url: str, *, token: SecretStr | None, env: str, timeout: float
) -> list[FetchedTool]:
    """The tool definitions a server reports now (also used to compute pins)."""
    async with (
        asyncio.timeout(timeout),
        _connect(
            url, token=token, env=env, timeout=timeout, max_response_bytes=_DISCOVERY_MAX_BYTES
        ) as client,
    ):
        return await _list_definitions(client)


def fetch_definitions_blocking(
    url: str, *, token: SecretStr | None, env: str, timeout: float
) -> list[FetchedTool]:
    """`fetch_definitions` for a command line: runs its own event loop."""
    return asyncio.run(fetch_definitions(url, token=token, env=env, timeout=timeout))


async def _discover_server(
    server: McpServerConfig,
    *,
    token: SecretStr | None,
    user_tokens: UserTokens | None,
    env: str,
    timeout: float,
    max_output_bytes: int,
) -> list[ToolSpec]:
    if server.auth == "user" and user_tokens is not None:
        # No user is signed in at start-up: the tool list is read as Neuron itself.
        token = await user_tokens.for_service(server)
    fetched = await fetch_definitions(server.url, token=token, env=env, timeout=timeout)
    result = check_pins(server.pins, fetched)
    for problem in result.problems:
        logger.warning(
            "mcp_tool_rejected",
            server=server.name,
            tool=audit_tool_name(problem.tool, server.pins),
            reason=problem.kind,
        )
    wanted: dict[str, McpToolConfig] = {tool.name: tool for tool in server.tools}
    by_name = {tool.name: tool for tool in fetched}
    specs: list[ToolSpec] = []
    for name in result.accepted:
        definition, configured = by_name[name], wanted[name]
        try:
            tool = _langchain_tool(
                server,
                name,
                definition.description or "",
                dict(definition.input_schema),
                token=token,
                user_tokens=user_tokens,
                env=env,
                timeout=timeout,
                max_output_bytes=max_output_bytes,
            )
        except SchemaError:
            # A schema that cannot be checked cannot bound what the model sends.
            logger.warning("mcp_tool_rejected", server=server.name, tool=name, reason="schema")
            continue
        specs.append(
            ToolSpec(
                tool,
                scope=f"tools:mcp.{server.name}.{name}",
                risk=configured.risk,
                source="mcp",
                taints_run=True,
            )
        )
    return specs


async def discover_mcp_specs(
    config: McpConfig,
    *,
    tokens: Mapping[str, SecretStr],
    user_tokens: UserTokens | None = None,
    env: str,
    timeout: float,
    max_output_bytes: int,
) -> list[ToolSpec]:
    """Tool specs for every pinned tool the configured servers report.

    A server that cannot be reached, or whose reply is unusable, contributes nothing and is
    logged by name and error type; it never stops start-up or the other servers.
    """
    specs: list[ToolSpec] = []
    for server in config.servers:
        try:
            specs += await _discover_server(
                server,
                token=tokens.get(server.name) if server.auth == "bearer" else None,
                user_tokens=user_tokens,
                env=env,
                timeout=timeout,
                max_output_bytes=max_output_bytes,
            )
        except Exception as exc:  # one server must not stop start-up or the others
            logger.warning(
                "mcp_server_unavailable", server=server.name, error_type=type(exc).__name__
            )
    return specs
