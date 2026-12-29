from __future__ import annotations

import io
import json
import os
import re
import urllib.request
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import jwt
import jwt.api_jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    ToolMessage,
)
from langchain_core.messages.tool import tool_call_chunk
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.runnables import Runnable, RunnableConfig
from langchain_core.tools import BaseTool
from pydantic import Field

# Must run before importing neuron_agent: settings and the exported graph build at import.
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("APP_AUTH_MODE", "none")
# Developer shells and `.env` may hold provider credentials. Unit tests must never turn
# those into live LLM calls, so the model is pinned and every key is blanked: an empty
# environment variable overrides `.env` and means "no key". Only the live suites get the
# real values back, through the `live_provider` fixture.
_LIVE_VARS = (
    "APP_DEFAULT_MODEL",
    "APP_OPENAI_API_KEY",
    "OPENAI_API_KEY",
    "APP_NVIDIA_API_KEY",
    "NVIDIA_API_KEY",
    "APP_ANTHROPIC_API_KEY",
    "ANTHROPIC_API_KEY",
)
_dotenv = dotenv_values(".env") if os.path.isfile(".env") else {}
_LIVE_ENV = {n: v for n in _LIVE_VARS if (v := os.environ.get(n) or _dotenv.get(n))}
os.environ["APP_DEFAULT_MODEL"] = "openai:gpt-5.4-mini"
# A developer `.env` may enable OpenTelemetry; tests must not export to a real Collector.
os.environ["APP_OTEL_ENABLED"] = "false"
# Likewise a developer `.env` or shell must not turn on LangSmith tracing in tests.
os.environ["APP_ENABLE_LANGSMITH"] = "false"
for _name in _LIVE_VARS[1:]:
    os.environ[_name] = ""

from neuron_agent.config.settings import Settings, get_settings  # noqa: E402

# Tests state their own environment. A developer `.env` sets values (`APP_TRUSTED_PROXIES`,
# `APP_IDENTITY_HASH_KEY`, ...) that tests of the "unset" case must not inherit. Applied
# before `api.main` builds its module-level settings; live tests get their values back
# from `_LIVE_ENV` through the environment.
Settings.model_config["env_file"] = None

from neuron_agent.api import main as api_main  # noqa: E402
from neuron_agent.errors.base import PersistenceError  # noqa: E402
from neuron_agent.graphs import main_graph  # noqa: E402
from neuron_agent.models import factory  # noqa: E402
from neuron_agent.schemas.agent import AgentAnswer  # noqa: E402
from neuron_agent.security.auth import (  # noqa: E402
    Principal,
    TokenVerifier,
    member_key,
    principal_owner_key,
)
from neuron_agent.security.rate_limiter import InMemoryTokenBucketRateLimiter  # noqa: E402
from neuron_agent.security.workspaces import WorkspaceMembership, WorkspaceRole  # noqa: E402
from neuron_agent.services.agent_service import AgentService  # noqa: E402


class MaskedSecret(str):
    """A key that is still the key for a call, but never shows in a repr.

    pytest prints a failing test's fixture values with `repr`, so a plain `str` key would land in
    the log of any failed live test (QA cycle 1 saw this).
    """

    __slots__ = ()

    def __repr__(self) -> str:
        return "'<secret>'"


@pytest.fixture
def live_nvidia_key() -> str:
    """The developer's NVIDIA key, for live tests that call NVIDIA directly; skip without one."""
    key = _LIVE_ENV.get("NVIDIA_API_KEY") or _LIVE_ENV.get("APP_NVIDIA_API_KEY")
    if not key:
        pytest.skip("NVIDIA_API_KEY is not configured")
    return MaskedSecret(key)


@pytest.fixture
def live_provider(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Restore the developer's model and provider key for a live test; skip without a key.

    The model comes from `APP_DEFAULT_MODEL` in the shell or `.env` (default OpenAI), and
    `Settings()` and `get_settings()` see it and its key for the rest of the test.
    """
    model = _LIVE_ENV.get("APP_DEFAULT_MODEL", "openai:gpt-5.4-mini")
    key_name = f"{model.partition(':')[0].upper()}_API_KEY"
    if not (_LIVE_ENV.get(key_name) or _LIVE_ENV.get(f"APP_{key_name}")):
        pytest.skip(f"{key_name} is not configured for {model}")
    for name in _LIVE_VARS:
        # A blanked `APP_` alias would otherwise shadow a key set under its conventional name.
        if name in _LIVE_ENV:
            monkeypatch.setenv(name, _LIVE_ENV[name])
        else:
            monkeypatch.delenv(name)
    get_settings.cache_clear()
    yield model
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def fresh_own_words_verdicts() -> Iterator[None]:
    """The Data Gateway keeps the own-words verdicts process-wide: no test sees another's."""
    from neuron_agent.data_gateway.ask import VERDICTS

    VERDICTS.clear()
    yield
    VERDICTS.clear()


@pytest.fixture(autouse=True)
def fresh_rate_limiter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test its own API rate limiter so request counts don't leak across tests."""
    settings = api_main.settings
    for name in ("ip_rate_limiter", "principal_rate_limiter"):
        monkeypatch.setattr(
            api_main,
            name,
            InMemoryTokenBucketRateLimiter(
                capacity=settings.rate_limit_burst,
                requests_per_window=settings.rate_limit_requests_per_window,
                window_seconds=settings.rate_limit_window_seconds,
            ),
        )
    # A readiness result cached by one test must not answer another test's probe.
    monkeypatch.setattr(api_main, "_readiness", api_main._ReadinessCache())


class HistoryEchoAgent:
    """Deterministic agent: answers with every user turn it was given, oldest first.

    It also returns an intermediate tool-call/tool-result pair, the way `create_agent` does,
    so tests can assert that those internal messages are not persisted to the thread. The
    call is a refused one, so `used_tools` stays empty for callers without the tool's scope.
    """

    def __init__(self) -> None:
        self.calls: list[list[BaseMessage]] = []
        self.fail_next = False

    async def ainvoke(
        self, inputs: dict[str, Any], *, config: dict[str, Any], context: Any = None
    ) -> dict[str, Any]:
        messages = list(inputs["messages"])
        self.calls.append(messages)
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("agent failed")
        answer = " | ".join(str(m.content) for m in messages if isinstance(m, HumanMessage))
        tool_call = {"name": "calculator", "args": {"expression": "1+1"}, "id": "call-1"}
        return {
            "messages": [
                *messages,
                AIMessage(content="", tool_calls=[tool_call]),
                ToolMessage(
                    content="tool is not authorized", tool_call_id="call-1", status="error"
                ),
                AIMessage(content=answer),
            ],
            "structured_response": AgentAnswer(answer=answer, used_tools=[], confidence=1.0),
        }


@pytest.fixture
def echo_agent(monkeypatch: pytest.MonkeyPatch) -> HistoryEchoAgent:
    """Make every graph built during the test use a `HistoryEchoAgent`."""
    agent = HistoryEchoAgent()
    monkeypatch.setattr(main_graph, "build_agent", lambda settings, registry=None: agent)
    return agent


class StreamingFakeModel(GenericFakeChatModel):
    """Streams scripted replies chunk by chunk; tool binding is a no-op.

    Unlike the base class, tool calls are streamed too: as `tool_call_chunks` whose JSON
    arguments arrive in small fragments, the way OpenAI streams them.
    """

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        reply = next(self.messages)
        if not isinstance(reply, AIMessage) or not reply.tool_calls:
            yield from _content_chunks(reply, run_manager)
            return
        message_id = f"run-{uuid.uuid4()}"
        for index, call in enumerate(reply.tool_calls):
            args = json.dumps(call["args"])
            pieces = [args[i : i + 4] for i in range(0, len(args), 4)]
            for n, piece in enumerate(pieces):
                tool_chunk = tool_call_chunk(
                    name=call["name"] if n == 0 else None,
                    args=piece,
                    id=call["id"] if n == 0 else None,
                    index=index,
                )
                chunk = ChatGenerationChunk(
                    message=AIMessageChunk(content="", id=message_id, tool_call_chunks=[tool_chunk])
                )
                if run_manager:
                    run_manager.on_llm_new_token("", chunk=chunk)
                yield chunk

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Callable[..., Any] | BaseTool],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> Runnable[LanguageModelInput, AIMessage]:
        return self


class EchoChatModel(StreamingFakeModel):
    """Deterministic chat model: answers with user turns through the real create_main_agent.

    Unlike HistoryEchoAgent, this model goes through the actual LangChain ReAct agent
    graph, structured output normalization, and middleware.
    """

    calls: list[list[BaseMessage]] = Field(default_factory=list)
    fail_next: bool = False

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(messages=iter([]), **kwargs)

    async def ainvoke(
        self,
        input: LanguageModelInput,
        config: RunnableConfig | None = None,
        *,
        stop: list[str] | None = None,
        **kwargs: Any,
    ) -> AIMessage:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("agent failed")
        messages = cast("list[BaseMessage]", input if isinstance(input, list) else [input])
        self.calls.append(list(messages))
        human_contents = [m.content for m in messages if isinstance(m, HumanMessage)]
        answer = " | ".join(str(c) for c in human_contents) if human_contents else "ok"
        return AIMessage(content=answer)

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("agent failed")
        self.calls.append(list(messages))
        human_contents = [m.content for m in messages if isinstance(m, HumanMessage)]
        answer = " | ".join(str(c) for c in human_contents) if human_contents else "ok"
        self.messages = iter([AIMessage(content=answer)])
        yield from super()._stream(messages, stop=stop, run_manager=run_manager, **kwargs)


@pytest.fixture
def echo_model(monkeypatch: pytest.MonkeyPatch) -> EchoChatModel:
    """Make create_chat_model return an EchoChatModel through the real create_main_agent."""
    model = EchoChatModel()
    monkeypatch.setattr(factory, "create_chat_model", lambda s: model)
    return model


def _content_chunks(
    reply: BaseMessage | str, run_manager: CallbackManagerForLLMRun | None
) -> Iterator[ChatGenerationChunk]:
    message_id = f"run-{uuid.uuid4()}"
    content = reply.content if isinstance(reply, BaseMessage) else reply
    for token in re.split(r"(\s)", str(content)):
        chunk = ChatGenerationChunk(message=AIMessageChunk(content=token, id=message_id))
        if run_manager:
            run_manager.on_llm_new_token(token, chunk=chunk)
        yield chunk


@pytest.fixture
def stream_replies(monkeypatch: pytest.MonkeyPatch) -> Callable[..., StreamingFakeModel]:
    """Make the chat model a `StreamingFakeModel` that replies with the given messages."""

    def use(*replies: AIMessage) -> StreamingFakeModel:
        model = StreamingFakeModel(messages=iter(replies))
        monkeypatch.setattr(factory, "create_chat_model", lambda settings: model)
        return model

    return use


# --- JWT authentication fixtures (v0.4.0) ------------------------------------------
#
# A local key pair per algorithm, a JWKS served in process, and a token factory. The real
# `TokenVerifier` and `PyJWKClient` run unchanged: only the HTTP fetch of the configured
# JWKS URL is replaced, so no test makes a network call.

JWT_ISSUER = "https://issuer.example.test"
JWT_AUDIENCE = "neuron-api"
JWKS_URL = "https://issuer.example.test/.well-known/jwks.json"
ALL_SCOPES = (
    "agent:invoke agent:approve threads:read threads:write threads:delete data:erase "
    "feedback:write memories:read memories:write tools:calculator"
)


@dataclass(frozen=True)
class JwtKeys:
    """Signing keys trusted by the in-process JWKS, keyed by `kid`."""

    rsa: rsa.RSAPrivateKey
    ec: ec.EllipticCurvePrivateKey
    rsa_kid: str = "rsa-1"
    ec_kid: str = "ec-1"


@pytest.fixture(scope="session")
def jwt_keys() -> JwtKeys:
    return JwtKeys(
        rsa=rsa.generate_private_key(public_exponent=65_537, key_size=2048),
        ec=ec.generate_private_key(ec.SECP256R1()),
    )


@dataclass
class JwksServer:
    """The identity provider's JWKS endpoint, served in process."""

    keys: list[dict[str, Any]]
    requested_urls: list[str] = field(default_factory=list)


@pytest.fixture
def jwks_server(monkeypatch: pytest.MonkeyPatch, jwt_keys: JwtKeys) -> JwksServer:
    """Serve the trusted public keys at `JWKS_URL`; refuse every other URL."""
    server = JwksServer(
        keys=[
            _public_jwk(jwt_keys.rsa, jwt_keys.rsa_kid, "RS256"),
            _public_jwk(jwt_keys.ec, jwt_keys.ec_kid, "ES256"),
        ]
    )

    class Opener:
        def open(self, request: urllib.request.Request, timeout: float) -> io.BytesIO:
            url = request.full_url
            server.requested_urls.append(url)
            if url != JWKS_URL:
                raise AssertionError(f"unexpected JWKS fetch: {url}")
            return io.BytesIO(json.dumps({"keys": server.keys}).encode())

    # PyJWKClient.fetch_data opens the JWKS URL through `urllib.request.build_opener`. If a
    # PyJWT upgrade changes that, the AssertionError above or a real fetch attempt shows it.
    monkeypatch.setattr(urllib.request, "build_opener", lambda *handlers: Opener())
    return server


def _public_jwk(private: Any, kid: str, alg: str) -> dict[str, Any]:
    algorithm = jwt.get_algorithm_by_name(alg)
    jwk = json.loads(algorithm.to_jwk(private.public_key()))
    return {**jwk, "kid": kid, "alg": alg, "use": "sig"}


@pytest.fixture
def make_token(jwt_keys: JwtKeys) -> Callable[..., str]:
    """Mint an access token; every argument can be overridden to build an attack.

    `exp` and `nbf` are offsets from now. A claim set to `None` is left out. `key` and
    `kid` default to the trusted key for `alg`.
    """

    def make(
        sub: str | None = "alice",
        *,
        iss: str | None = JWT_ISSUER,
        aud: str | None = JWT_AUDIENCE,
        scopes: str | None = ALL_SCOPES,
        exp: timedelta = timedelta(minutes=5),
        nbf: timedelta = timedelta(0),
        alg: str = "RS256",
        kid: str | None = None,
        key: Any = None,
        headers: dict[str, Any] | None = None,
        **claims: Any,
    ) -> str:
        now = datetime.now(UTC)
        payload = {
            "iss": iss,
            "aud": aud,
            "sub": sub,
            "scope": scopes,
            "iat": int(now.timestamp()),
            "nbf": int((now + nbf).timestamp()),
            "exp": int((now + exp).timestamp()),
            "jti": str(uuid.uuid4()),
            **claims,
        }
        if key is None:
            key = jwt_keys.ec if alg.startswith("ES") else jwt_keys.rsa
        if kid is None:
            kid = jwt_keys.ec_kid if alg.startswith("ES") else jwt_keys.rsa_kid
        return jwt.encode(
            {name: value for name, value in payload.items() if value is not None},
            key,
            algorithm=alg,
            headers={"kid": kid, **(headers or {})},
        )

    return make


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


#: The explicit choices staging and production require (ADR 0008 decision 9).
PRODUCTION_PROFILE: dict[str, Any] = {
    "checkpointer": "none",
    "limits_backend": "postgres",
    "postgres_dsn": "postgresql://app@db.example.test/neuron?sslmode=verify-full",
    "allowed_hosts": ["api.example.test", "testserver"],
    "trusted_proxies": [],
    "hsts_max_age_seconds": 31_536_000,
    "auth_require_typ": True,
}


def jwt_settings(**overrides: Any) -> Settings:
    """Production-shaped JWT settings for the test issuer, with request rate limits off.

    In staging/production the rate limit stays on and `PRODUCTION_PROFILE` fills in the
    settings those environments require; `overrides` still win.
    """
    hardened = overrides.get("env") in {"staging", "production"}
    return Settings(
        **{
            "env": "test",
            "auth_mode": "jwt",
            "auth_issuer": JWT_ISSUER,
            "auth_audience": JWT_AUDIENCE,
            "auth_jwks_url": JWKS_URL,
            "identity_hash_key": "h" * 32,
            "rate_limit_enabled": hardened,
            **(PRODUCTION_PROFILE if hardened else {}),
            **overrides,
        }
    )


@dataclass
class JwtApi:
    """A FastAPI test client wired to a real verifier and a fresh in-memory service."""

    client: TestClient
    settings: Settings
    service: AgentService
    jwks: JwksServer


@pytest.fixture
def jwt_api_factory(
    monkeypatch: pytest.MonkeyPatch, jwks_server: JwksServer
) -> Iterator[Callable[..., JwtApi]]:
    """Build the API in JWT mode; keyword arguments override `jwt_settings`."""
    clients: list[TestClient] = []

    def build(**overrides: Any) -> JwtApi:
        settings = jwt_settings(**overrides)
        if settings.env in {"staging", "production"}:
            # Validation accepted the production profile; the in-process service has no database.
            settings = settings.model_copy(update={"limits_backend": "memory"})
        service = AgentService(settings, workspaces=lambda: api_main.workspaces)
        monkeypatch.setattr(api_main, "settings", settings)
        monkeypatch.setattr(api_main, "service", service)
        monkeypatch.setattr(api_main, "auth_verifier", TokenVerifier(settings))
        client = TestClient(api_main.app)
        client.__enter__()
        clients.append(client)
        return JwtApi(client=client, settings=settings, service=service, jwks=jwks_server)

    yield build
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def jwt_api(jwt_api_factory: Callable[..., JwtApi], echo_agent: HistoryEchoAgent) -> JwtApi:
    """The API in JWT mode, answering with the deterministic `HistoryEchoAgent`."""
    return jwt_api_factory()


class JwtClock(datetime):
    """The clock PyJWT checks `exp`, `nbf` and `iat` against, shifted by `offset`."""

    offset = timedelta(0)

    @classmethod
    def now(cls, tz: Any = None) -> JwtClock:
        shifted = datetime.now(tz or UTC) + cls.offset
        return cls.fromtimestamp(shifted.timestamp(), tz=shifted.tzinfo)


@pytest.fixture
def jwt_clock(monkeypatch: pytest.MonkeyPatch) -> type[JwtClock]:
    """Shift the time PyJWT verifies tokens against; `make_token` is unaffected."""
    # A fresh subclass per test, so an offset never leaks into another test.
    clock = type("ShiftedClock", (JwtClock,), {"offset": timedelta(0)})
    monkeypatch.setattr(jwt.api_jwt, "datetime", clock)
    return clock


_IDENTITY_KEY = "h" * 32  # `jwt_settings`
ACME = uuid.UUID("0a000000-0000-4000-8000-00000000000a")
GLOBEX = uuid.UUID("0b000000-0000-4000-8000-00000000000b")


def workspace_person(subject: str) -> Principal:
    return Principal(
        issuer=JWT_ISSUER,
        subject=subject,
        scopes=frozenset(),
        token_id=None,
        expires_at=datetime.now(UTC),
    )


def workspace_key(subject: str, place: uuid.UUID | None) -> str:
    """What someone's data is filed under in a company, or in their personal workspace (None)."""
    person, secret = workspace_person(subject), "h" * 32  # `jwt_settings`'s
    return member_key(person, place, secret) if place else principal_owner_key(person, secret)


def in_workspace(place: uuid.UUID | None, token: str) -> dict[str, str]:
    return bearer(token) | ({"X-Workspace-Id": str(place)} if place else {})


class FakeWorkspaces:
    """Alice belongs to Acme and Globex. `rows` can change between requests."""

    def __init__(self) -> None:
        self.rows = {
            (workspace, principal_owner_key(workspace_person("alice"), _IDENTITY_KEY)): member_key(
                workspace_person("alice"), workspace, _IDENTITY_KEY
            )
            for workspace in (ACME, GLOBEX)
        }
        self.roles: dict[str, WorkspaceRole] = {}  # by member key; others are members
        self.down = False
        self.reads = 0
        self.personal: dict[uuid.UUID, tuple[str, str | None, datetime]] = {}  # `_own` sources
        self.typed: list[tuple[uuid.UUID, str, str | None]] = []  # company, member key, source

    async def connecting_own(self, owner_key: str, at_most: timedelta) -> uuid.UUID:
        if self.down:
            raise PersistenceError("down")
        entry = uuid.uuid4()
        self.personal[entry] = (owner_key, None, datetime.now(UTC) + at_most)
        return entry

    async def connected_own(self, entry: uuid.UUID, source_id: str | None) -> None:
        owner_key, _, _ = self.personal.pop(entry)
        if source_id is not None:
            self.personal[entry] = (owner_key, source_id, datetime.now(UTC))

    async def deleted_own(self, owner_key: str, source_id: str) -> None:
        kept = {k: v for k, v in self.personal.items() if v[:2] != (owner_key, source_id)}
        self.personal = kept

    async def has_own(self, owner_key: str) -> datetime | None:
        if self.down:
            raise PersistenceError("down")
        return datetime.now(UTC) if any(v[0] == owner_key for v in self.personal.values()) else None

    async def deleted_all_own(self, owner_key: str, since: datetime) -> bool:
        kept = {k: v for k, v in self.personal.items() if v[0] != owner_key or v[2] >= since}
        self.personal = kept
        return await self.has_own(owner_key) is None

    async def typing_password(self, place: WorkspaceMembership) -> uuid.UUID:
        if self.down:
            raise PersistenceError("down")
        self.typed.append((place.workspace_id, place.member_key, None))
        return uuid.UUID(int=len(self.typed))

    async def typed_password(self, entry: uuid.UUID, source_id: str) -> None:
        self.typed[entry.int - 1] = (*self.typed[entry.int - 1][:2], source_id)

    async def passwords_to_change(self, place: WorkspaceMembership) -> frozenset[str]:
        return frozenset(
            source
            for company, key, source in self.typed
            if company == place.workspace_id
            and source is not None
            and (key not in self.rows.values() or self.roles.get(key, "member") == "member")
        )

    async def membership(
        self, workspace_id: uuid.UUID, owner_key: str
    ) -> WorkspaceMembership | None:
        self.reads += 1
        if self.down:
            raise PersistenceError("down")
        key = self.rows.get((workspace_id, owner_key))
        if key is None:
            return None
        return WorkspaceMembership(workspace_id, self.roles.get(key, "member"), key)


def enable_workspaces(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> FakeWorkspaces:
    """Turn company workspaces on for the in-memory API, which has no database to hold them."""
    fake = FakeWorkspaces()
    monkeypatch.setattr(api_main, "workspaces", fake)
    monkeypatch.setattr(
        api_main, "settings", settings.model_copy(update={"workspaces_enabled": True})
    )
    return fake


@pytest.fixture
def members(jwt_api: JwtApi, monkeypatch: pytest.MonkeyPatch) -> FakeWorkspaces:
    return enable_workspaces(monkeypatch, jwt_api.settings)
