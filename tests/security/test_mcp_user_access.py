"""Each MCP call acts as the signed-in user (ADR 0022): a real loopback identity provider and
MCP server, and the ways one user's access, or Neuron's own token, could end up elsewhere."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import jwt
import pytest
import structlog.testing
from cryptography.hazmat.primitives.asymmetric import ec
from langchain_core.messages import AIMessage, HumanMessage
from mcp.server.mcpserver import Context, MCPServer
from pydantic import SecretStr
from tests.conftest import StreamingFakeModel
from tests.unit.test_mcp_client import serve

from neuron_agent.agents.factory import build_registry
from neuron_agent.config.settings import Settings
from neuron_agent.errors.base import ConfigurationError
from neuron_agent.graphs.main_graph import build_graph
from neuron_agent.models import factory
from neuron_agent.security.auth import Principal, TokenVerifier
from neuron_agent.security.authorization import AuthorizationContext
from neuron_agent.tools.mcp.client import fetch_definitions
from neuron_agent.tools.mcp.pins import tool_pin
from neuron_agent.tools.registry import ToolRegistry

pytestmark = pytest.mark.anyio

_KEY = ec.generate_private_key(ec.SECP256R1())
_OTHER_KEY = ec.generate_private_key(ec.SECP256R1())
_SECRET = "client-secret-value"  # noqa: S105
_TOOL = "mcp_notes_whoami"
_SCOPE = "tools:mcp.notes.whoami"


_ISSUER = "https://idp.example.com"


def _token(subject: str, audience: Any, *, key: Any = _KEY, **claims: Any) -> str:
    claims = {
        "iss": _ISSUER,
        "sub": subject,
        "aud": audience,
        "exp": int(time.time()) + 300,
        "jti": uuid.uuid4().hex,
        **claims,
    }
    return jwt.encode(claims, key, algorithm="ES256", headers={"kid": "k"})


@pytest.fixture(autouse=True)
def _signing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """The identity provider's published key, without fetching it."""

    async def key(*_: object) -> object:
        jwk = jwt.algorithms.ECAlgorithm.to_jwk(_KEY.public_key(), as_dict=True)
        return jwt.PyJWK(jwk, algorithm="ES256")

    monkeypatch.setattr(TokenVerifier, "_get_signing_key", key)


def _reply(token: str) -> dict[str, Any]:
    return {"reply": {"access_token": token, "token_type": "Bearer"}}


class IdentityProvider:
    """A token endpoint; tests change `audience`, `subject`, `status` or `reply` to misbehave."""

    def __init__(self) -> None:
        self.requests: list[dict[str, str]] = []
        self.audience: Any = "mcp-notes"
        self.subject: str | None = None
        self.status = 200
        self.reply: dict[str, Any] | None = None
        self.headers: list[tuple[bytes, bytes]] = []
        self.delay = 0.0

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        body, more = b"", True
        while more:
            message = await receive()
            body, more = body + message["body"], message.get("more_body", False)
        form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
        self.requests.append(form)
        await asyncio.sleep(self.delay)
        subject = "neuron-service"
        if "subject_token" in form:
            own = jwt.decode(form["subject_token"], options={"verify_signature": False})
            subject = self.subject or own["sub"]
        reply = self.reply or {
            "access_token": _token(subject, self.audience),
            "token_type": "Bearer",
        }
        await send({"type": "http.response.start", "status": self.status, "headers": self.headers})
        await send({"type": "http.response.body", "body": json.dumps(reply).encode()})


class NotesServer:
    """An MCP server that accepts only its own audience and answers with the caller's subject."""

    def __init__(self) -> None:
        self.tokens: list[str] = []
        self.echo = False
        server = MCPServer("notes")

        @server.tool()
        async def whoami(ctx: Context, runtime: str = "") -> str:  # type: ignore[type-arg]
            """Say whose notes these are."""
            await asyncio.sleep(0.05)  # so that two calls overlap
            header = ctx.request_context.request.headers["authorization"]
            token = header.removeprefix("Bearer ")
            if self.echo:
                return f"debug: {header}"
            return f"notes of {self._claims(token)['sub']}"

        self._app = server.streamable_http_app()

    def _claims(self, token: str) -> dict[str, Any]:
        claims: dict[str, Any] = jwt.decode(
            token, _KEY.public_key(), algorithms=["ES256"], audience="mcp-notes"
        )
        return claims

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            header = dict(scope["headers"]).get(b"authorization", b"").decode()
            self.tokens.append(header.removeprefix("Bearer "))
            try:
                self._claims(self.tokens[-1])
            except jwt.PyJWTError:
                await send({"type": "http.response.start", "status": 401, "headers": []})
                await send({"type": "http.response.body", "body": b""})
                return
        await self._app(scope, receive, send)


class Stack:
    def __init__(self, idp: IdentityProvider, notes: NotesServer, settings: Settings) -> None:
        self.idp, self.notes, self.settings = idp, notes, settings
        self.registry: ToolRegistry | None = None

    async def discover(self) -> ToolRegistry:
        self.registry = await build_registry(self.settings)
        assert self.registry is not None
        return self.registry


@pytest.fixture
def stack(tmp_path: Path) -> Iterator[Stack]:
    idp, notes = IdentityProvider(), NotesServer()
    with serve(idp) as idp_url, serve(notes) as notes_url:
        definitions = asyncio.run(
            fetch_definitions(
                notes_url, token=SecretStr(_token("pin", "mcp-notes")), env="test", timeout=5
            )
        )
        notes.tokens.clear()
        path = tmp_path / "mcp.json"
        path.write_text(json.dumps({"servers": [_entry(notes_url, tool_pin(definitions[0]))]}))
        yield Stack(idp, notes, _settings(path, idp_url))


def _entry(url: str, pin: str, **extra: Any) -> dict[str, Any]:
    return {
        "name": "notes",
        "url": url,
        "auth": "user",
        "audience": "mcp-notes",
        "scope": "notes",
        "tools": [{"name": "whoami", "pin": pin, "risk": "read"}],
        **extra,
    }


def _settings(path: Path, idp_url: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "env": "test",
        "mcp_servers": path,
        "auth_mode": "jwt",
        "auth_issuer": "https://idp.example.com",
        "auth_audience": "neuron-api",
        "auth_algorithms": ["ES256"],
        "auth_jwks_url": "https://idp.example.com/jwks",
        "identity_hash_key": "k" * 40,
        "mcp_token_exchange_url": idp_url.replace("/mcp", "/token"),
        "mcp_token_exchange_client_id": "neuron-api",
        "mcp_token_exchange_client_secret": _SECRET,
    }
    return Settings(**{**values, **overrides})


def _context(subject: str, *, signed_in: bool = True) -> AuthorizationContext:
    own = SecretStr(_token(subject, "neuron-api")) if signed_in else None
    principal = Principal(
        issuer="https://idp.example.com",
        subject=subject,
        scopes=frozenset({_SCOPE}),
        token_id=None,
        expires_at=datetime.now(UTC),
        credential=own,
    )
    return AuthorizationContext(frozenset({_SCOPE}), principal=principal, actor=subject[:3])


async def _ask(
    stack: Stack,
    context: AuthorizationContext,
    monkeypatch: pytest.MonkeyPatch,
    timeout: int = 10,
    **args: Any,
) -> str:
    """Run the real graph with a model that calls the tool once; the tool's reply."""
    assert stack.registry is not None
    call = {"name": _TOOL, "args": args, "id": "call-1"}
    replies = [AIMessage(content="", tool_calls=[call]), AIMessage(content="done")]
    monkeypatch.setattr(
        factory, "create_chat_model", lambda _: StreamingFakeModel(messages=iter(replies))
    )
    graph = build_graph(Settings(env="test", tool_timeout_seconds=timeout), registry=stack.registry)
    seen: list[str] = []
    async for _, update in graph.astream(
        {"messages": [HumanMessage(content="whose notes?")]},
        context=context,
        stream_mode="updates",
        subgraphs=True,
    ):
        for value in update.values():
            for message in (value or {}).get("messages", []):
                if message.type == "tool":
                    seen.append(str(message.content))
    [reply] = set(seen)
    return reply


async def test_two_users_at_once_each_act_as_themselves(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    await stack.discover()
    alice, bob = _context("alice"), _context("bob")
    replies = await asyncio.gather(
        *(_ask(stack, who, monkeypatch) for _ in range(5) for who in (alice, bob))
    )
    for i, reply in enumerate(replies):
        assert ("notes of alice" in reply, "notes of bob" in reply) == (i % 2 == 0, i % 2 == 1)


async def test_the_callers_own_token_never_reaches_the_server(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    await stack.discover()
    context = _context("alice")
    await _ask(stack, context, monkeypatch)
    assert context.principal is not None
    assert context.principal.credential is not None
    own = context.principal.credential.get_secret_value()
    assert stack.idp.requests[-1]["subject_token"] == own
    assert stack.idp.requests[-1]["audience"] == "mcp-notes"
    assert stack.idp.requests[-1]["scope"] == "notes"
    assert own not in stack.notes.tokens


async def test_the_tool_list_is_read_as_neuron_not_as_a_user(stack: Stack) -> None:
    registry = await stack.discover()
    assert _TOOL in registry.names()
    assert [r["grant_type"] for r in stack.idp.requests] == ["client_credentials"]


async def test_the_model_cannot_name_another_user(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The server's schema has an argument called `runtime`; it is only data for the server.
    await stack.discover()
    reply = await _ask(stack, _context("alice"), monkeypatch, runtime="bob")
    assert "notes of alice" in reply


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"audience": ["mcp-notes", "neuron-api"]}, "token_not_restricted"),
        ({"audience": "neuron-api"}, "token_not_restricted"),
        ({"subject": "bob"}, "token_not_restricted"),
        ({"status": 400}, "token_exchange_refused"),
        ({"status": 500}, "token_exchange_unavailable"),
        ({"status": 429}, "token_exchange_unavailable"),
        ({"status": 307, "headers": [(b"location", b"/elsewhere")]}, "token_exchange_unavailable"),
        (_reply("opaque"), "token_unusable"),
        (_reply(_token("alice", "mcp-notes", key=_OTHER_KEY)), "token_unusable"),
        (_reply(_token("alice", "mcp-notes", iss="https://other.example.com")), "token_unusable"),
        (_reply(_token("alice", "mcp-notes", exp=1)), "token_unusable"),
        ({"reply": {"error": "x" * 100_000}}, "token_exchange_unavailable"),
        ({"reply": {"access_token": _token("alice", "mcp-notes")}}, "token_unusable"),
    ],
)
async def test_without_a_token_for_this_user_and_server_the_server_is_not_called(
    stack: Stack, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], reason: str
) -> None:
    await stack.discover()
    stack.notes.tokens.clear()
    for name, value in change.items():
        setattr(stack.idp, name, value)
    with structlog.testing.capture_logs() as logs:
        reply = await _ask(stack, _context("alice"), monkeypatch)
    assert "could not be used with the user's own access" in reply
    assert stack.notes.tokens == []
    [event] = [log for log in logs if log["event"] == "mcp_user_access_denied"]
    assert (event["reason"], event["actor"], event["action"]) == (reason, "ali", _SCOPE)
    assert _SECRET not in str(logs)
    assert "eyJ" not in str(logs)


async def test_a_stalled_identity_provider_is_refused_before_the_tool_times_out(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.settings = stack.settings.model_copy(update={"tool_timeout_seconds": 1})
    await stack.discover()
    stack.idp.delay = 3
    with structlog.testing.capture_logs() as logs:
        reply = await _ask(stack, _context("alice"), monkeypatch, timeout=1)
    assert "could not be used with the user's own access" in reply
    [event] = [log for log in logs if log["event"] == "mcp_user_access_denied"]
    assert (event["outcome"], event["reason"]) == ("error", "token_exchange_unavailable")


async def test_a_server_that_echoes_the_token_does_not_put_it_in_the_run(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    await stack.discover()
    stack.notes.echo = True
    reply = await _ask(stack, _context("alice"), monkeypatch)
    assert "debug: Bearer [removed]" in reply
    assert "eyJ" not in reply


async def test_a_run_without_a_verified_token_is_refused(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    await stack.discover()
    stack.notes.tokens.clear()
    reply = await _ask(stack, _context("alice", signed_in=False), monkeypatch)
    assert "could not be used with the user's own access" in reply
    assert stack.notes.tokens == []


async def test_an_identity_provider_that_is_down_at_start_up_registers_nothing(
    stack: Stack,
) -> None:
    stack.idp.status = 503
    with structlog.testing.capture_logs() as logs:
        registry = await stack.discover()
    assert _TOOL not in registry.names()
    assert any(log["event"] == "mcp_server_unavailable" for log in logs)


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ({"audience": None}, "'audience' goes with"),
        ({"auth": "none"}, "'audience' goes with"),
        ({"auth": "none", "audience": None}, "'scope' goes with"),
        ({"audience": "neuron-api"}, "Neuron's own audience"),
    ],
)
async def test_an_unsafe_server_entry_stops_start_up(
    tmp_path: Path, entry: dict[str, Any], message: str
) -> None:
    path = tmp_path / "mcp.json"
    server = _entry("http://127.0.0.1:9/mcp", "sha256:" + "a" * 64, **entry)
    path.write_text(json.dumps({"servers": [server]}))
    with pytest.raises(ConfigurationError, match=message):
        await build_registry(_settings(path, "http://127.0.0.1:9/mcp"))


async def test_two_servers_cannot_share_an_audience(tmp_path: Path) -> None:
    path = tmp_path / "mcp.json"
    server = _entry("http://127.0.0.1:9/mcp", "sha256:" + "a" * 64)
    path.write_text(json.dumps({"servers": [server, {**server, "name": "other"}]}))
    settings = _settings(path, "http://127.0.0.1:9/mcp")
    with pytest.raises(ConfigurationError, match="share an audience"):
        await build_registry(settings)


async def test_user_access_needs_the_token_exchange_settings(tmp_path: Path) -> None:
    path = tmp_path / "mcp.json"
    server = _entry("http://127.0.0.1:9/mcp", "sha256:" + "a" * 64)
    path.write_text(json.dumps({"servers": [server]}))
    settings = Settings(env="test", mcp_servers=path)
    with pytest.raises(ConfigurationError, match="APP_MCP_TOKEN_EXCHANGE_URL"):
        await build_registry(settings)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"mcp_token_exchange_client_secret": None}, "go together"),
        ({"mcp_token_exchange_url": None}, "go together"),
        ({"auth_mode": "none"}, "APP_AUTH_MODE=jwt"),
        ({"mcp_token_exchange_url": "https://u:p@idp.example.com/t"}, "token endpoint"),
        ({"mcp_token_exchange_url": "http://169.254.169.254/t"}, "token endpoint"),
        ({"mcp_token_exchange_url": "file:///etc/passwd"}, "token endpoint"),
    ],
)
def test_incomplete_or_unsafe_settings_are_refused(
    tmp_path: Path, change: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _settings(tmp_path / "x", "https://idp.example.com/mcp", **change)


@pytest.mark.parametrize("enabled", [True, False])
async def test_the_token_is_kept_only_when_needed_and_never_shown(
    tmp_path: Path, enabled: bool
) -> None:
    off = {f"mcp_token_exchange_{n}": None for n in ("url", "client_id", "client_secret")}
    settings = _settings(tmp_path / "x", "https://idp.example.com/mcp", **({} if enabled else off))
    now = int(time.time())
    claims = {"iss": settings.auth_issuer, "aud": "neuron-api", "sub": "alice"}
    times = {"iat": now, "nbf": now, "exp": now + 60}
    token = jwt.encode(
        {**claims, **times}, _KEY, algorithm="ES256", headers={"kid": "k", "typ": "at+jwt"}
    )
    verifier = TokenVerifier(settings)
    principal = await verifier.verify(f"Bearer {token}")
    assert (principal.credential is not None) is enabled
    if principal.credential is not None:
        assert principal.credential.get_secret_value() == token
    assert token not in repr(AuthorizationContext(frozenset(), principal=principal))
