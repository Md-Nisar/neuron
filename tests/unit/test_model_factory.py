from __future__ import annotations

import http.server
import json
import threading
from typing import ClassVar

import httpx
import openai
import pytest
from langchain.agents.structured_output import StructuredOutputValidationError
from langchain_anthropic import ChatAnthropic
from langchain_core.exceptions import (
    ContextOverflowError,
    ModelAPIError,
    ModelAuthenticationError,
    ModelConnectionError,
    ModelError,
    ModelInvalidRequestError,
    ModelNotFoundError,
    ModelPermissionDeniedError,
    ModelRateLimitError,
    ModelTimeoutError,
)
from langchain_core.messages import AIMessage
from langchain_openai import ChatOpenAI
from langgraph.errors import GraphRecursionError
from pydantic import SecretStr, ValidationError
from tests.conftest import PRODUCTION_PROFILE, jwt_settings

from neuron_agent.config.settings import Settings
from neuron_agent.errors.base import (
    AgentExecutionError,
    AgentStepLimitError,
    ConfigurationError,
    ProviderError,
    ProviderQuotaError,
    ProviderTimeoutError,
    RateLimitError,
    ToolExecutionError,
)
from neuron_agent.errors.base import StructuredOutputError as AppStructuredOutputError
from neuron_agent.models.factory import (
    _FakeChatModel,
    _is_retryable_provider_error,
    agent_invocation_config,
    classify_agent_error,
    create_chat_model,
    create_main_agent,
    get_retry_attempts,
    reset_retry_attempts,
)
from neuron_agent.tools.registry import builtin_registry

_REQUEST = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")


def _production_settings(**overrides: object) -> Settings:
    """Build production-valid settings without depending on developer env vars."""
    return Settings(
        env="production",
        auth_mode="jwt",
        auth_issuer="https://issuer.example.test",
        auth_audience="neuron-api",
        auth_jwks_url="https://issuer.example.test/.well-known/jwks.json",
        identity_hash_key="x" * 32,
        openai_api_key=SecretStr("test-key"),
        **{**PRODUCTION_PROFILE, **overrides},
    )


def test_create_chat_model_configures_openai_model_limits() -> None:
    settings = _production_settings(
        default_model="openai:gpt-5.4-mini",
        request_timeout_seconds=60,
        tool_timeout_seconds=20,
        max_output_tokens=2000,
    )
    model = create_chat_model(settings)
    assert model.model_name == "gpt-5.4-mini"
    assert model.request_timeout == 60
    assert model.max_tokens == 2000


def test_create_chat_model_disables_sdk_level_retries() -> None:
    settings = _production_settings()
    model = create_chat_model(settings)
    assert model.max_retries == 0


def test_create_chat_model_targets_the_nvidia_openai_compatible_endpoint() -> None:
    settings = _production_settings(
        default_model="nvidia:example/chat-model", nvidia_api_key=SecretStr("nvapi-test")
    )
    model = create_chat_model(settings)

    assert isinstance(model, ChatOpenAI)
    assert model.model_name == "example/chat-model"
    assert model.openai_api_base == "https://integrate.api.nvidia.com/v1"
    assert model.openai_api_key is not None
    assert model.openai_api_key.get_secret_value() == "nvapi-test"
    # Per-user token budgets need usage on streamed responses too.
    assert model.stream_usage is True
    assert model.max_retries == 0
    assert model.request_timeout == 60


def test_create_chat_model_targets_zai_and_sends_the_output_limit_it_honours() -> None:
    settings = _production_settings(
        default_model="zai:glm-4.7-flash",
        zai_api_key=SecretStr("zai-test"),
        max_output_tokens=1234,
    )
    model = create_chat_model(settings)

    assert isinstance(model, ChatOpenAI)
    assert model.model_name == "glm-4.7-flash"
    assert model.openai_api_base == "https://api.z.ai/api/paas/v4"
    assert model.openai_api_key is not None
    assert model.openai_api_key.get_secret_value() == "zai-test"
    assert model.stream_usage is True
    assert model.max_retries == 0
    assert model.request_timeout == 60
    # Z.ai ignores `max_completion_tokens`; without `max_tokens` the output has no limit.
    assert model._get_request_payload("hi")["extra_body"] == {"max_tokens": 1234}


def test_create_chat_model_builds_anthropic_with_the_same_limits() -> None:
    settings = _production_settings(
        default_model="anthropic:example-model",
        anthropic_api_key=SecretStr("sk-ant-test"),
        request_timeout_seconds=45,
        max_output_tokens=1234,
    )
    model = create_chat_model(settings)

    assert isinstance(model, ChatAnthropic)
    assert model.model == "example-model"
    assert model.anthropic_api_key.get_secret_value() == "sk-ant-test"
    # Retries belong to the retry middleware, not the SDK, as for the other providers.
    assert model.max_retries == 0
    assert model.default_request_timeout == 45
    assert model.max_tokens == 1234


def test_anthropic_without_a_key_uses_the_fake_model_in_development() -> None:
    settings = Settings(env="development", default_model="anthropic:example-model")
    assert isinstance(create_chat_model(settings), _FakeChatModel)


def test_create_chat_model_falls_back_without_the_selected_providers_key() -> None:
    settings = Settings(
        env="development",
        default_model="nvidia:example/chat-model",
        openai_api_key=SecretStr("sk-test"),
        nvidia_api_key=None,
    )
    assert isinstance(create_chat_model(settings), _FakeChatModel)


def test_agent_invocation_config_uses_max_agent_iterations_and_run_id() -> None:
    settings = Settings(env="test", max_agent_iterations=5, openai_api_key=None)
    run_id = "12345678-1234-5678-1234-567812345678"
    config = agent_invocation_config(settings, run_id=run_id)
    assert config["recursion_limit"] == 10
    assert str(config["run_id"]) == run_id


def test_classify_agent_error_passes_through_app_errors() -> None:
    error = ToolExecutionError("tool timed out")
    assert classify_agent_error(error) is error


def test_create_chat_model_rejects_unsupported_provider() -> None:
    settings = _production_settings(
        default_model="mistral:large",
    )
    with pytest.raises(ConfigurationError):
        create_chat_model(settings)


def test_create_chat_model_rejects_malformed_model_identifier() -> None:
    settings = _production_settings(
        default_model="nvidia/nemotron-3.5-lightning-30b-a3b",
    )
    # The id alone is an easy mistake (#480): the error names the setting and the form.
    with pytest.raises(ConfigurationError, match=r"APP_DEFAULT_MODEL=nvidia:<model-id>"):
        create_chat_model(settings)


def _quota_error(**body: str) -> openai.RateLimitError:
    response = httpx.Response(status_code=429, request=_REQUEST)
    return openai.RateLimitError("no credits remaining", response=response, body=body)


@pytest.mark.parametrize(
    "body",
    [
        {"type": "insufficient_quota", "code": "credit_balance_exhausted"},
        {"type": "insufficient_quota", "code": "insufficient_quota"},
        {"code": "1113", "message": "Insufficient balance or no resource package."},
    ],
)
def test_quota_errors_are_not_retried_and_classified_distinctly(body: dict[str, str]) -> None:
    error = _quota_error(**body)
    assert _is_retryable_provider_error(error) is False
    classified = classify_agent_error(error)
    assert isinstance(classified, ProviderQuotaError)
    assert classified.context.retryable is False
    assert "no API credit" in str(classified)


def test_rate_limit_without_quota_marker_is_still_retried() -> None:
    error = _quota_error(type="requests", code="rate_limit_exceeded")
    assert _is_retryable_provider_error(error) is True
    assert isinstance(classify_agent_error(error), RateLimitError)


def test_classify_agent_error_maps_rate_limit() -> None:
    response = httpx.Response(status_code=429, request=_REQUEST)
    error = openai.RateLimitError("rate limited", response=response, body=None)
    assert isinstance(classify_agent_error(error), RateLimitError)


def test_classify_agent_error_maps_timeout() -> None:
    error = openai.APITimeoutError(request=_REQUEST)
    assert isinstance(classify_agent_error(error), ProviderTimeoutError)


def test_classify_agent_error_maps_authentication_failure() -> None:
    response = httpx.Response(status_code=401, request=_REQUEST)
    error = openai.AuthenticationError("bad key", response=response, body=None)
    assert isinstance(classify_agent_error(error), ConfigurationError)


def test_classify_agent_error_maps_unknown_model_to_configuration_error() -> None:
    response = httpx.Response(status_code=404, request=_REQUEST)
    error = openai.NotFoundError("model not found for account", response=response, body=None)
    assert _is_retryable_provider_error(error) is False
    classified = classify_agent_error(error)
    assert isinstance(classified, ConfigurationError)
    assert classified.context.retryable is False


def test_classify_agent_error_maps_generic_provider_error() -> None:
    error = openai.APIConnectionError(request=_REQUEST)
    assert isinstance(classify_agent_error(error), ProviderError)


def test_classify_agent_error_maps_internal_server_error() -> None:
    response = httpx.Response(status_code=500, request=_REQUEST)
    error = openai.InternalServerError("internal error", response=response, body=None)
    assert isinstance(classify_agent_error(error), ProviderError)


def test_classify_agent_error_maps_structured_output_failure() -> None:
    error = StructuredOutputValidationError(
        tool_name="AgentAnswer",
        source=ValueError("bad structured output"),
        ai_message=AIMessage(content="not structured"),
    )
    assert isinstance(classify_agent_error(error), AppStructuredOutputError)


def test_classify_agent_error_falls_back_to_agent_execution_error() -> None:
    assert isinstance(classify_agent_error(RuntimeError("boom")), AgentExecutionError)


def test_classify_agent_error_maps_recursion_limit_exceeded() -> None:
    error = GraphRecursionError("Recursion limit of 5 reached")
    assert isinstance(classify_agent_error(error), AgentStepLimitError)


@pytest.mark.parametrize(
    "error",
    [
        openai.APIConnectionError(request=_REQUEST),
        openai.APITimeoutError(request=_REQUEST),
        openai.RateLimitError(
            "rate limited",
            response=httpx.Response(status_code=429, request=_REQUEST),
            body=None,
        ),
        openai.InternalServerError(
            "internal error",
            response=httpx.Response(status_code=500, request=_REQUEST),
            body=None,
        ),
    ],
)
def test_is_retryable_provider_error_accepts_transient_failures(error: Exception) -> None:
    assert _is_retryable_provider_error(error) is True


@pytest.mark.parametrize(
    "error",
    [
        openai.AuthenticationError(
            "bad key",
            response=httpx.Response(status_code=401, request=_REQUEST),
            body=None,
        ),
        openai.BadRequestError(
            "bad request",
            response=httpx.Response(status_code=400, request=_REQUEST),
            body=None,
        ),
        ConfigurationError("malformed config"),
        RuntimeError("unexpected bug"),
    ],
)
def test_is_retryable_provider_error_rejects_non_transient_failures(error: Exception) -> None:
    assert _is_retryable_provider_error(error) is False


def test_retry_attempts_counts_only_retryable_errors() -> None:
    reset_retry_attempts()
    assert get_retry_attempts() == 0

    _is_retryable_provider_error(openai.APIConnectionError(request=_REQUEST))
    assert get_retry_attempts() == 1

    _is_retryable_provider_error(ConfigurationError("malformed config"))
    assert get_retry_attempts() == 1

    _is_retryable_provider_error(openai.APIConnectionError(request=_REQUEST))
    assert get_retry_attempts() == 2

    reset_retry_attempts()
    assert get_retry_attempts() == 0


@pytest.mark.anyio
async def test_fake_chat_model_tolerates_create_agent_tool_binding() -> None:
    """Regression test: `create_agent` always calls `model.bind_tools(...)`, even when
    `create_chat_model` falls back to the fake model because no provider key is set.
    The base fake model's `bind_tools` raises `NotImplementedError`, which previously
    crashed every `/v1/agent/invoke` call made without credentials configured."""
    settings = Settings(env="test", openai_api_key=None)
    agent = create_main_agent(settings, builtin_registry())

    result = await agent.ainvoke(
        {"messages": [AIMessage(content="hi")]}, config={"recursion_limit": 5}
    )

    assert result["messages"][-1].content == "Local test response."


def test_agent_invocation_config_omits_missing_run_id() -> None:
    config = agent_invocation_config(Settings(env="test"), run_id=None)
    assert "run_id" not in config
    assert config["recursion_limit"] == 16


# Provider-neutral `langchain-core` model errors (#233): any provider integration raises these,
# so a second provider is classified without provider-specific code.
@pytest.mark.parametrize(
    ("error", "expected", "retryable"),
    [
        (ModelRateLimitError("429"), RateLimitError, True),
        (ModelTimeoutError("timeout"), ProviderTimeoutError, True),
        (ModelAuthenticationError("401"), ConfigurationError, False),
        (ModelPermissionDeniedError("403"), ConfigurationError, False),
        (ModelNotFoundError("404"), ConfigurationError, False),
        (ModelInvalidRequestError("400"), ProviderError, False),
        (ContextOverflowError("too long"), ProviderError, False),
        (ModelAPIError("500"), ProviderError, True),
        (ModelConnectionError("down"), ProviderError, True),
        (ModelError("other"), ProviderError, False),
    ],
)
def test_neutral_model_errors_map_to_app_errors_and_retry_policy(
    error: Exception, expected: type[Exception], retryable: bool
) -> None:
    assert type(classify_agent_error(error)) is expected
    assert _is_retryable_provider_error(error) is retryable


def test_a_neutral_error_that_is_also_an_openai_quota_error_is_still_quota() -> None:
    class _Quota(ModelRateLimitError, openai.RateLimitError):
        pass

    response = httpx.Response(status_code=429, request=_REQUEST)
    error = _Quota("no credit", response=response, body={"code": "insufficient_quota"})
    assert isinstance(classify_agent_error(error), ProviderQuotaError)
    assert _is_retryable_provider_error(error) is False


# RAG-10.05: a self-hosted OpenAI-compatible chat model (#582).


class _ChatServer(http.server.BaseHTTPRequestHandler):
    paths: ClassVar[list[str]] = []
    keys: ClassVar[list[str]] = []

    def do_POST(self) -> None:
        self.paths.append(self.path)
        self.keys.append(self.headers.get("Authorization", ""))
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        body = json.dumps(
            {
                "id": "c1",
                "object": "chat.completion",
                "created": 0,
                "model": "local-model",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "from the local server"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 4, "total_tokens": 5},
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


def test_ac1_an_openai_compatible_model_sends_requests_to_its_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-openai-key")
    # Class-level lists outlive the test: clear them so a second run in one process (mutmut's
    # clean run) sees only its own request.
    _ChatServer.paths.clear()
    _ChatServer.keys.clear()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ChatServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}/v1"
        settings = Settings(
            env="development",
            default_model="openai_compatible:local-model",
            openai_compatible_base_url=base_url,
        )
        model = create_chat_model(settings)
        assert isinstance(model, ChatOpenAI)
        assert model.openai_api_base == base_url
        assert model.stream_usage is True
        assert model.invoke("hello").content == "from the local server"
    finally:
        server.shutdown()
    assert _ChatServer.paths == ["/v1/chat/completions"]
    # The OpenAI key from the environment never reaches the self-hosted server.
    assert "sk-real-openai-key" not in _ChatServer.keys[0]


def test_an_openai_compatible_model_uses_its_own_key() -> None:
    settings = _production_settings(
        default_model="openai_compatible:local-model",
        openai_compatible_base_url="https://vllm.internal.example/v1",
        openai_compatible_api_key=SecretStr("vllm-key"),
    )
    model = create_chat_model(settings)
    assert isinstance(model, ChatOpenAI)
    assert model.openai_api_key is not None
    assert model.openai_api_key.get_secret_value() == "vllm-key"
    assert model.max_retries == 0


def test_an_openai_compatible_model_needs_a_base_url() -> None:
    with pytest.raises(ValidationError, match="APP_OPENAI_COMPATIBLE_BASE_URL is required"):
        Settings(env="development", default_model="openai_compatible:local-model")


def test_ac2_an_http_non_loopback_base_url_is_refused_in_production() -> None:
    with pytest.raises(ValidationError, match="must use https in production"):
        _production_settings(
            default_model="openai_compatible:local-model",
            openai_compatible_base_url="http://vllm.internal.example:8000/v1",
        )


def test_a_keyless_private_server_may_use_http_in_staging() -> None:
    """The operator chooses the address, so a private one is allowed; no key, no secret sent."""
    settings = jwt_settings(
        env="staging",
        default_model="openai_compatible:local-model",
        openai_compatible_base_url="http://10.0.0.7:8000/v1",
    )
    assert settings.provider_api_key("openai_compatible") is None


def test_a_keyed_server_must_use_https_in_staging() -> None:
    with pytest.raises(ValidationError, match="must use https when"):
        jwt_settings(
            env="staging",
            default_model="openai_compatible:local-model",
            openai_compatible_base_url="http://10.0.0.7:8000/v1",
            openai_compatible_api_key=SecretStr("vllm-key"),
        )


def test_an_openai_compatible_fallback_needs_the_base_url_too() -> None:
    with pytest.raises(ValidationError, match="APP_OPENAI_COMPATIBLE_BASE_URL is required"):
        _production_settings(
            fallback_models=["openai_compatible:local-model"], request_timeout_seconds=30
        )


def test_importing_the_factory_does_not_load_the_anthropic_client() -> None:
    """Most deployments never use Anthropic: its client is imported only to build one."""
    import subprocess  # nosec B404 - a fixed interpreter command, no input
    import sys

    probe = (
        "import sys, neuron_agent.models.factory; "
        "print(sorted(m for m in ('langchain_anthropic', 'anthropic') if m in sys.modules))"
    )
    out = subprocess.run(  # noqa: S603 - fixed arguments
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True
    )
    assert out.stdout.strip() == "[]"
