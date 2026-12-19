"""The gateway skeleton (DG-01.03, #680): contract 1.1, refusals, health and the entry point."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.data_gateway_support import (
    ACME,
    ISSUER,
    SERVICE_TOKEN,
    StaticKeys,
    audit_ready,
    gateway,
    headers,
    user,
)

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway import contract
from neuron_agent.data_gateway.app import create_app
from neuron_agent.data_gateway.auth import Verifier
from neuron_agent.data_gateway.main import _probe_target, main

SNAPSHOT = Path(__file__).resolve().parents[1] / "fixtures" / "data_gateway" / "contract-1.1.json"
_MODELS = (
    contract.SearchSemanticsRequest,
    contract.AskRequest,
    contract.QueryMetricRequest,
    contract.SourceList,
    contract.SemanticSearchResult,
    contract.Envelope,
    contract.ErrorResponse,
)


def _settings(**values: Any) -> DataGatewaySettings:
    return DataGatewaySettings(_env_file=None, **values)  # type: ignore[call-arg]


@pytest.fixture
def client() -> TestClient:
    return gateway()


def _as_analyst() -> dict[str, str]:
    return headers(user("acme_compliance_analyst"))


def _schemas() -> dict[str, Any]:
    return {model.__name__: model.model_json_schema() for model in _MODELS}


def test_contract_matches_its_snapshot() -> None:
    # A contract change must be deliberate: regenerate the snapshot in the same change by
    # calling `write_snapshot()` from this module.
    assert json.loads(SNAPSHOT.read_text()) == _schemas()


def write_snapshot() -> None:
    SNAPSHOT.write_text(json.dumps(_schemas(), indent=2, sort_keys=True) + "\n")


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/v1/ask", {"source_id": "acme", "question": "x" * 1001}),
        ("/v1/ask", {"source_id": "acme", "question": "q", "max_rows": 51}),
        ("/v1/ask", {"source_id": "Acme; DROP", "question": "q"}),
        ("/v1/ask", {"source_id": "acme", "question": "q", "sql": "SELECT 1"}),
        ("/v1/search_semantics", {"source_id": "acme", "query": "x" * 201}),
        ("/v1/search_semantics", {"source_id": "acme", "query": "q", "limit": 11}),
        ("/v1/query_metric", {"source_id": "acme", "metric": "m", "dimensions": ["a"] * 5}),
        (
            "/v1/query_metric",
            {
                "source_id": "acme",
                "metric": "m",
                "filters": [{"dimension": "d", "op": "like", "value": "%"}],
            },
        ),
        (
            "/v1/query_metric",
            {
                "source_id": "acme",
                "metric": "m",
                "filters": [{"dimension": "d", "op": "in", "value": list(range(51))}],
            },
        ),
        (
            "/v1/query_metric",
            {
                "source_id": "acme",
                "metric": "m",
                "filters": [{"dimension": "d", "op": "eq", "value": "x" * 201}],
            },
        ),
        ("/v1/query_metric", {"source_id": "acme", "metric": "m", "dimensions": ["a b"]}),
        ("/v1/query_metric", {"source_id": "acme", "metric": "net sales; --"}),
    ],
)
def test_over_cap_or_unknown_arguments_are_refused_without_echo(
    client: TestClient, path: str, body: dict[str, Any]
) -> None:
    reply = client.post(path, json=body, headers=_as_analyst())
    assert reply.status_code == 422
    assert reply.json() == {
        "contract_version": "1.1",
        "status": "error",
        "reason_code": "invalid_request",
    }


def test_query_metric_is_disabled(client: TestClient) -> None:
    reply = client.post(
        "/v1/query_metric",
        json={"source_id": "acme", "metric": "complaints"},
        headers=_as_analyst(),
    )
    assert reply.status_code == 200
    assert reply.json()["status"] == "disabled"
    assert reply.json()["reason_code"] == "feature_disabled"


def test_a_source_offers_ask_only_when_it_has_a_database_and_something_to_answer() -> None:
    def capabilities(client: TestClient) -> list[list[str]]:
        sources = client.post("/v1/list_sources", headers=_as_analyst()).json()["sources"]
        return [s["capabilities"] for s in sources]

    def connected(**answering: Any) -> TestClient:
        app = create_app(
            DataGatewaySettings(_env_file=None),  # type: ignore[call-arg]
            verifier=Verifier(service_token=SERVICE_TOKEN, issuer=ISSUER, keys=StaticKeys()),
            sources={"acme": ACME},
            executors={"acme": object()},  # type: ignore[dict-item]
            **answering,
        )
        return TestClient(app)

    assert capabilities(gateway()) == [[]]  # the test Acme names no database
    assert capabilities(connected()) == [[]]  # no engine and no verified query: ask is disabled
    assert capabilities(connected(engine=object())) == [["ask"]]
    assert capabilities(connected(verified={"acme": [object()]})) == [["ask"]]


def test_without_sources_nothing_is_answered() -> None:
    client = gateway(sources={})
    assert client.post("/v1/list_sources", headers=_as_analyst()).json()["sources"] == []
    ask = client.post(
        "/v1/ask", json={"source_id": "acme", "question": "How many?"}, headers=_as_analyst()
    ).json()
    assert ask == {"contract_version": "1.1", "status": "denied", "reason_code": "source_forbidden"}
    search = client.post(
        "/v1/search_semantics", json={"source_id": "acme", "query": "q"}, headers=_as_analyst()
    ).json()
    assert search == ask


def test_health_and_no_api_docs(client: TestClient) -> None:
    assert client.get("/health/live").json() == {"status": "ok"}
    assert client.get("/health/ready").json() == {"status": "ok"}
    for path in ("/openapi.json", "/docs"):
        assert client.get(path).status_code == 401  # credentials before anything else
        assert client.get(path, headers=_as_analyst()).status_code == 404


@pytest.mark.parametrize("path", ["/admin", "/v2/ask", "/health/live/x", "/v1"])
def test_every_path_but_health_needs_credentials(client: TestClient, path: str) -> None:
    """A route added outside `/v1/` later is not public by default."""
    assert client.post(path, json={}).status_code == 401


def test_settings_default_to_loopback_and_follow_app_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for name in (
        "APP_ENV",
        "APP_DATA_GATEWAY_ENV",
        "APP_DATA_GATEWAY_HOST",
        "APP_DATA_GATEWAY_PORT",
    ):
        monkeypatch.delenv(name, raising=False)
    settings = _settings()
    assert (settings.host, settings.port, settings.env) == ("127.0.0.1", 8100, "development")
    monkeypatch.setenv("APP_ENV", "staging")
    auth = {
        "service_token": "s" * 32,
        "assertion_issuer": "https://neuron.example.test",
        "assertion_jwks_url": "https://neuron.example.test/.well-known/jwks.json",
    }
    with pytest.raises(ValueError, match="AUDIT_DSN"):
        _settings(**auth)
    assert _settings(**auth, **audit_ready(tmp_path)).env == "staging"
    ready = audit_ready(tmp_path)
    with pytest.raises(ValueError, match="ENGINE_BASE_URL"):  # the engine's key travels to it
        _settings(**auth, **ready, engine_base_url="http://llm.example.test/v1")
    monkeypatch.setenv("APP_DATA_GATEWAY_ENV", "test")
    assert _settings().env == "test"


def test_health_command_fails_when_nothing_listens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_DATA_GATEWAY_PORT", "1")
    from neuron_agent.config.data_gateway import get_data_gateway_settings

    get_data_gateway_settings.cache_clear()
    try:
        with pytest.raises(SystemExit) as exit_:
            main(["health"])
        assert exit_.value.code == 1
    finally:
        get_data_gateway_settings.cache_clear()


def test_run_serves_one_process_so_the_replay_cache_is_shared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # #708 B1: the `jti` replay cache is per process; a second worker could replay an assertion.
    from neuron_agent.data_gateway import main as entry

    served: list[tuple[Any, dict[str, Any]]] = []
    app = object()
    monkeypatch.setattr(entry, "get_data_gateway_settings", lambda: _settings())
    monkeypatch.setattr(entry, "configure_logging", lambda **_: None)
    monkeypatch.setattr(entry, "create_app", lambda settings: app)
    monkeypatch.setattr(entry.uvicorn, "run", lambda target, **kw: served.append((target, kw)))

    main(["run"])

    ((target, options),) = served
    assert options["workers"] == 1
    assert target is app  # the factory's app: there is no import string to start elsewhere


def test_no_launcher_can_import_a_ready_gateway() -> None:
    # #708 B1: `uvicorn module:app` or gunicorn could start several workers on a module-level app;
    # the gateway has none, and its factory needs settings, so only `neuron-data-gateway` runs it.
    from neuron_agent.data_gateway import app as module

    assert not any(isinstance(value, FastAPI) for value in vars(module).values())
    with pytest.raises(TypeError):
        create_app()  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("host", "target"),
    [("0.0.0.0", "127.0.0.1"), ("::", "127.0.0.1"), ("10.0.0.5", "10.0.0.5"), ("gw", "gw")],  # noqa: S104
)
def test_health_probe_targets_loopback_for_a_wildcard_bind(host: str, target: str) -> None:
    assert _probe_target(host) == target


def test_the_engine_needs_an_endpoint_a_model_and_a_key(tmp_path: Path) -> None:
    from neuron_agent.data_gateway.app import _engine

    engine = {"engine_base_url": "https://llm.example.test/v1", "engine_model": "m"}
    assert _engine(_settings(secrets_dir=tmp_path, **engine)) is None
    (tmp_path / "_engine_api_key").write_text("key")
    assert _engine(_settings(secrets_dir=tmp_path, engine_model="m")) is None
    assert _engine(_settings(secrets_dir=tmp_path, **engine)) is not None


def test_the_engine_reasoning_setting_reaches_the_model_client(tmp_path: Path) -> None:
    from neuron_agent.data_gateway.app import _engine

    (tmp_path / "_engine_api_key").write_text("key")
    engine = {"engine_base_url": "https://llm.example.test/v1", "engine_model": "m"}
    off = _engine(_settings(secrets_dir=tmp_path, engine_reasoning="off", **engine))
    default = _engine(_settings(secrets_dir=tmp_path, **engine))
    assert off is not None
    assert default is not None
    assert off._complete._extra == {"chat_template_kwargs": {"enable_thinking": False}}  # type: ignore[attr-defined]
    assert default._complete._extra is None  # type: ignore[attr-defined]


@pytest.mark.parametrize(("total", "per_user"), [(2, 8), (8, 2)])
def test_a_call_past_the_concurrency_limits_is_refused_at_once(
    monkeypatch: pytest.MonkeyPatch, total: int, per_user: int
) -> None:
    release, started = threading.Event(), threading.Semaphore(0)

    def held(*_: Any, **__: Any) -> contract.Envelope:
        started.release()
        release.wait(10)
        return contract.Envelope(
            status=contract.Status.NO_ANSWER,
            reason_code=contract.ReasonCode.NOT_IN_DATA,
            source_id="acme",
        )

    monkeypatch.setattr("neuron_agent.data_gateway.app.answer", held)
    app = create_app(
        _settings(max_concurrent_calls=total, max_concurrent_calls_per_user=per_user),
        verifier=Verifier(service_token=SERVICE_TOKEN, issuer=ISSUER, keys=StaticKeys()),
        sources={"acme": ACME},
        executors={"acme": object()},  # type: ignore[dict-item]
    )
    ask = {"source_id": "acme", "question": "q"}
    with TestClient(app) as client, ThreadPoolExecutor(2) as pool:
        running = [pool.submit(client.post, "/v1/ask", json=ask, headers=_as_analyst())]
        running.append(pool.submit(client.post, "/v1/ask", json=ask, headers=_as_analyst()))
        for _ in running:
            assert started.acquire(timeout=10)
        refused = client.post("/v1/ask", json=ask, headers=_as_analyst())
        # Health and the cheap calls still have threads while every slot is taken.
        assert client.get("/health/live").status_code == 200
        assert client.post("/v1/list_sources", headers=_as_analyst()).status_code == 200
        release.set()
        assert [f.result().status_code for f in running] == [200, 200]
    assert refused.status_code == 503
    assert refused.json()["reason_code"] == "timeout"
    with TestClient(app) as client:  # every slot is free again
        assert client.post("/v1/ask", json=ask, headers=_as_analyst()).status_code == 200


def test_staging_serves_https_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from neuron_agent.data_gateway import main as entry

    ready = {
        "APP_DATA_GATEWAY_ENV": "staging",
        "service_token": SERVICE_TOKEN,
        "assertion_issuer": ISSUER,
        "assertion_jwks_url": "https://neuron.test/.well-known/jwks.json",
        **audit_ready(tmp_path),
    }
    settings = _settings(**ready)
    with pytest.raises(ValueError, match="TLS_CERT_FILE"):
        _settings(**{**ready, "tls_cert_file": None, "tls_key_file": None})
    with pytest.raises(ValueError, match="go together"):
        _settings(tls_cert_file=tmp_path / "tls.crt")
    served: list[dict[str, Any]] = []
    monkeypatch.setattr(entry, "get_data_gateway_settings", lambda: settings)
    monkeypatch.setattr(entry, "configure_logging", lambda **_: None)
    monkeypatch.setattr(entry, "create_app", lambda settings: object())
    monkeypatch.setattr(entry.uvicorn, "run", lambda target, **kw: served.append(kw))
    main(["run"])
    assert served[0]["ssl_certfile"] == tmp_path / "tls.crt"
    assert served[0]["ssl_keyfile"] == tmp_path / "tls.key"


def test_shutdown_closes_connections_the_audit_sink_and_engines() -> None:
    closed: list[str] = []

    class Closing:
        def __init__(self, name: str, fails: bool = False) -> None:
            self.name, self.fails = name, fails

        def close(self) -> None:
            closed.append(self.name)
            if self.fails:
                raise RuntimeError  # one failing close does not stop the others

        def write(self, record: Any) -> None:
            pass

    app = create_app(
        _settings(),
        verifier=Verifier(service_token=SERVICE_TOKEN, issuer=ISSUER, keys=StaticKeys()),
        sources={"acme": ACME},
        executors={"acme": Closing("executor", fails=True)},  # type: ignore[dict-item]
        audit_sink=Closing("sink"),  # type: ignore[arg-type]
        engine=Closing("engine"),  # type: ignore[arg-type]
    )
    with TestClient(app):
        assert closed == []
    assert sorted(closed) == ["engine", "executor", "sink"]
