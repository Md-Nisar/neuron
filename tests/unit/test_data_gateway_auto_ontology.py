"""Auto Ontology's client (DG-03.01, #702): SQL only, and a failure is never a refusal (F15)."""

from __future__ import annotations

import contextlib
import json
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx2
import pytest
from pydantic import ValidationError

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway.auto_ontology import (
    CANNED,
    MAX_STREAM_BYTES,
    PATH,
    AutoOntology,
    AutoOntologyFailed,
    _Cut,
)

URL = "http://ao.internal:3000"


def _sse(*events: object) -> bytes:
    lines = [f"data: {json.dumps(e)}\n\n" for e in events]
    return ("".join(lines) + "data: [DONE]\n\n").encode()


def _result(sql: str = "", response: str = "", thoughts: str = "") -> dict[str, object]:
    return {
        "type": "result",
        "answer": {"sql_code": sql, "response": response, "thoughts": thoughts},
    }


def _client(
    replies: list[httpx2.Response], timeout: float = 300.0
) -> tuple[AutoOntology, list[httpx2.Request], list[float]]:
    seen: list[httpx2.Request] = []
    now, pauses = [0.0], []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        now[0] += 1.0
        return replies.pop(0)

    def sleep(seconds: float) -> None:
        pauses.append(seconds)
        now[0] += seconds

    client = AutoOntology(
        url=URL,
        api_key="viewer-token",
        timeout=timeout,
        transport=httpx2.MockTransport(handler),
        sleep=sleep,
        clock=lambda: now[0],
    )
    return client, seen, pauses


def _ok(body: bytes) -> httpx2.Response:
    return httpx2.Response(200, content=body, headers={"content-type": "text/event-stream"})


def test_it_returns_the_sql_and_nothing_else() -> None:
    stream = _sse(
        {"type": "step", "content": "SELECT region_id FROM acme.complaints -- probe rows: WEST"},
        _result("SELECT count(*) FROM acme.complaints;", "There are 12 rows", "I ran a probe"),
    )
    client, seen, _ = _client([_ok(stream)])
    assert client.write("How many?", "Caller: x", "acme") == "SELECT count(*) FROM acme.complaints"
    request = seen[0]
    assert request.url.path == PATH
    assert request.headers["x-api-key"] == "viewer-token"
    assert json.loads(request.content) == {
        "question": "How many?",
        "evidence": "Caller: x",
        "prediction": False,
        "target_db": "acme",
    }


def test_a_reply_without_sql_is_its_refusal() -> None:
    client, _, _ = _client([_ok(_sse(_result(response="The data has no such column.")))])
    assert client.write("q", "e", "acme") is None


@pytest.mark.parametrize(
    "reply",
    [
        _ok(_sse({"type": "error", "message": "rate limited"})),
        _ok(_sse(_result())),  # empty
        _ok(_sse({"type": "step"})),  # no result
        _ok(b"not a stream"),
        httpx2.Response(429),
        httpx2.Response(500),
        httpx2.Response(307, headers={"location": "http://elsewhere.test/"}),
    ],
    ids=["error-event", "empty", "no-result", "garbage", "429", "500", "redirect"],
)
def test_a_failure_is_not_a_refusal(reply: httpx2.Response) -> None:
    client, seen, _ = _client([reply])
    with pytest.raises(AutoOntologyFailed):
        client.write("q", "e", "acme")
    assert [r.url.host for r in seen] == ["ao.internal"]  # the redirect was not followed


def test_the_canned_reply_is_asked_again_within_the_deadline() -> None:
    canned = _ok(_sse(_result(response=f"{CANNED} for this question.")))
    answer = _ok(_sse(_result("SELECT 1")))
    client, seen, pauses = _client([canned, canned, answer])
    assert client.write("q", "e", "acme") == "SELECT 1"
    assert len(seen) == 3
    assert pauses == [1.0, 2.0]


def test_the_canned_reply_after_reasoning_is_still_a_failure() -> None:
    """Auto Ontology says it with thoughts both after a rate-limited model call and after its
    step budget runs out (DG-03.05), so it is asked again, never read as a refusal."""
    reasoned = _ok(_sse(_result(response=f"{CANNED}.", thoughts="- Running a query to check.")))
    answer = _ok(_sse(_result("SELECT 1")))
    client, seen, _ = _client([reasoned, answer])
    assert client.write("q", "e", "acme") == "SELECT 1"
    assert len(seen) == 2


@pytest.mark.parametrize("text", [f"\n  {CANNED}.", CANNED.replace("'", "\u2019")])
def test_the_canned_reply_is_recognised_despite_spacing_or_apostrophe(text: str) -> None:
    client, seen, _ = _client([_ok(_sse(_result(response=text))), _ok(_sse(_result("SELECT 1")))])
    assert client.write("q", "e", "acme") == "SELECT 1"
    assert len(seen) == 2


def test_a_canned_reply_that_persists_fails_at_the_deadline() -> None:
    canned = [_ok(_sse(_result(response=CANNED))) for _ in range(10)]
    client, seen, _ = _client(canned, timeout=20.0)
    with pytest.raises(AutoOntologyFailed):
        client.write("q", "e", "acme")
    assert len(seen) < 10


def test_a_stream_over_the_byte_limit_is_not_read_past_it() -> None:
    read: list[int] = []

    def chunks() -> httpx2.ByteStream:
        class Big(httpx2.SyncByteStream):
            def __iter__(self):  # type: ignore[no-untyped-def]
                for _ in range(MAX_STREAM_BYTES // 10_000 + 50):
                    read.append(1)
                    yield b"data: " + b"x" * 10_000 + b"\n"

        return Big()  # type: ignore[return-value]

    client, _, _ = _client([httpx2.Response(200, stream=chunks())])
    with pytest.raises(AutoOntologyFailed):
        client.write("q", "e", "acme")
    assert len(read) <= MAX_STREAM_BYTES // 10_000 + 1


@contextlib.contextmanager
def _server(stall_after: bytes, pause: float = 0.0, *, chunked: bool = True) -> Iterator[str]:
    """A real server that waits `pause`, sends `stall_after`, then falls silent.

    Not `chunked`: the body has no length and ends when the connection closes."""
    listener = socket.create_server(("127.0.0.1", 0))
    done = threading.Event()

    def serve() -> None:
        with contextlib.suppress(OSError):
            conn, _ = listener.accept()
            with conn:
                request = b""
                while b"\r\n\r\n" not in request:
                    request += conn.recv(65536)
                head, _, body = request.partition(b"\r\n\r\n")
                size = next(
                    int(line.split(b":")[1])
                    for line in head.split(b"\r\n")
                    if line.lower().startswith(b"content-length:")
                )
                while len(body) < size:
                    body += conn.recv(65536)
                conn.sendall(
                    b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\n"
                    b"transfer-encoding: chunked\r\n\r\n"
                )
                time.sleep(pause)
                conn.sendall(f"{len(stall_after):x}\r\n".encode() + stall_after + b"\r\n")
                done.wait(10.0)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    finally:
        done.set()
        listener.close()
        thread.join(5.0)


@pytest.mark.parametrize("chunked", [True, False])
def test_a_stream_that_falls_silent_is_given_up_at_the_deadline(chunked: bool) -> None:
    # httpx's read timeout counts each read: without the cut, the read after the chunk at 1.8 s
    # would wait its whole 2 s, ending near 3.8 s. A body that ends at close reads the cut as
    # its end, and still fails as the deadline.
    with _server(b": thinking\n", pause=1.8, chunked=chunked) as url:
        client = AutoOntology(url=url, api_key="viewer-token", timeout=2.0)
        started = time.monotonic()
        with pytest.raises(AutoOntologyFailed, match="deadline passed"):
            client.write("q", "e", "acme")
        assert time.monotonic() - started < 3.0
        client.close()


def test_a_cut_stopped_in_time_never_shuts_the_socket() -> None:
    # stop() runs before the connection can go back to the pool, so a late timer is a no-op
    shut: list[object] = []

    class Stream:
        def get_extra_info(self, info: str) -> object:
            shut.append(info)
            return None

    response = httpx2.Response(200, extensions={"network_stream": Stream()})
    cut = _Cut(response, 0.05)
    assert cut.stop() is False
    time.sleep(0.2)
    assert shut == []


def test_a_reply_over_a_real_socket_still_reads() -> None:
    body = _sse(_result(sql="SELECT 1"))
    with _server(body) as url:
        client = AutoOntology(url=url, api_key="viewer-token", timeout=5.0)
        assert client.write("q", "e", "acme") == "SELECT 1"
        client.close()


def _settings(tmp_path: Path, **values: object) -> DataGatewaySettings:
    return DataGatewaySettings(_env_file=None, secrets_dir=tmp_path, **values)  # type: ignore[call-arg]


def test_the_token_is_a_secret_file(tmp_path: Path) -> None:
    assert _settings(tmp_path).auto_ontology_api_key() is None
    (tmp_path / "_auto_ontology_api_key").write_text("tok\n")
    key = _settings(tmp_path).auto_ontology_api_key()
    assert key is not None
    assert key.get_secret_value() == "tok"


@pytest.mark.parametrize(
    "url",
    ["http://ao.test/api", "ftp://ao.test", "http://ao.test/?x=1", "http://u:p@ao.test", "ao.test"],
)
def test_the_url_must_be_an_origin(tmp_path: Path, url: str) -> None:
    with pytest.raises(ValidationError):
        _settings(tmp_path, auto_ontology_url=url)


def test_outside_development_the_url_must_be_https(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "_audit_password").write_text("pw")
    (tmp_path / "_audit_subject_key").write_text("k" * 32)
    ready = {
        "service_token": "t" * 32,
        "assertion_issuer": "https://neuron.test",
        "assertion_jwks_url": "https://neuron.test/.well-known/jwks.json",
        "audit_dsn": "host=audit dbname=audit user=audit",
        "tls_cert_file": tmp_path / "tls.crt",
        "tls_key_file": tmp_path / "tls.key",
    }

    def make(env: str, url: str) -> DataGatewaySettings:
        monkeypatch.setenv("APP_DATA_GATEWAY_ENV", env)
        return _settings(tmp_path, auto_ontology_url=url, **ready)

    assert make("development", "http://ao.test").auto_ontology_url == "http://ao.test"
    assert make("production", "https://ao.test").auto_ontology_url == "https://ao.test"
    with pytest.raises(ValidationError, match="AUTO_ONTOLOGY_URL"):
        make("production", "http://ao.test")


def test_the_callers_shorter_wait_bounds_the_retries() -> None:
    def asked(timeout: float | None) -> int:
        canned = [_ok(_sse(_result(response=f"{CANNED}."))) for _ in range(10)]
        client, seen, _ = _client(canned, timeout=30.0)
        with pytest.raises(AutoOntologyFailed):
            client.write("q", "e", "acme", timeout=timeout)
        return len(seen)

    # 1 s an attempt, then pauses of 1, 2, 4 and 8 s while 5 s are left after the pause.
    assert (asked(None), asked(60.0), asked(7.0)) == (5, 5, 2)
