# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The client of NVIDIA Auto Ontology's gateway (DG-03.01, #702; ADR 0016 decision 7, D37).

One stateless `POST /api/chat/completions` to Auto Ontology's Next.js gateway, with the viewer's
API token in `x-api-key`. Never the backend or the ingestion service: those trust an
unauthenticated header (F8, control C2). No redirect is followed.

The streamed reply (server-sent events) is read for the `result` event's `sql_code` alone: its
prose, thoughts and any rows it saw are dropped here (C6). A failure is never a refusal (F15):
an `error` event, an HTTP error, a stream with no `result`, an empty reply, or the canned
"I couldn't write a query" all raise `AutoOntologyFailed`. The canned reply is what Auto
Ontology's agent says both when a model call fails after its retries (a free tier's rate limit)
and when its step budget runs out, with the same thoughts either way, so it cannot be read as a
refusal (DG-03.05). It is asked again while the deadline allows, as P0 did. Any other non-empty
reply without SQL is Auto Ontology's reasoned refusal, and `write` returns None for it.
"""

from __future__ import annotations

import contextlib
import json
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass

import httpx2

PATH = "/api/chat/completions"
CANNED = "I couldn't write a query"  # its reply after a model error or an exhausted step budget
MAX_STREAM_BYTES = 1_000_000
_MAX_PAUSE = 8.0
_MIN_ATTEMPT = 5.0
_LATE = "deadline passed"


class AutoOntologyFailed(Exception):
    """Auto Ontology did not decide: an error, not a refusal (F15)."""


class _Retry(AutoOntologyFailed):
    """The canned reply: asked again while time allows."""


@dataclass(frozen=True)
class _Reply:
    sql: str
    response: str


class AutoOntology:
    """`write(question, evidence, target_db)`: Auto Ontology's SQL, or `None` when it wrote none."""

    def __init__(
        self,
        *,
        url: str,
        api_key: str,
        timeout: float,
        transport: httpx2.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = httpx2.Client(
            base_url=url.rstrip("/"),
            headers={"x-api-key": api_key, "content-type": "application/json"},
            follow_redirects=False,
            trust_env=False,  # the gateway's own network: no proxy from the environment
            transport=transport,
        )
        self._timeout = timeout
        self._sleep, self._clock = sleep, clock

    def write(
        self, question: str, evidence: str, target_db: str, *, timeout: float | None = None
    ) -> str | None:
        """Within this writer's timeout, or `timeout` (the caller's wait) if that is shorter."""
        payload = {
            "question": question,
            "evidence": evidence,
            "prediction": False,
            "target_db": target_db,
        }
        limit = self._timeout if timeout is None else min(self._timeout, timeout)
        deadline = self._clock() + limit
        attempt = 0
        while True:
            try:
                reply = self._ask(payload, deadline)
            except _Retry:
                pause = min(2.0**attempt, _MAX_PAUSE)
                if self._clock() + pause + _MIN_ATTEMPT > deadline:
                    raise AutoOntologyFailed("no decision before the deadline") from None
                self._sleep(pause)
                attempt += 1
                continue
            return reply.sql or None

    def _ask(self, payload: dict[str, object], deadline: float) -> _Reply:
        left = deadline - self._clock()
        if left <= 0:
            raise AutoOntologyFailed(_LATE)
        try:
            with self._client.stream(
                "POST", PATH, content=json.dumps(payload), timeout=httpx2.Timeout(left)
            ) as response:
                if response.status_code != 200:
                    raise AutoOntologyFailed(f"HTTP {response.status_code}")
                cut = _Cut(response, max(deadline - self._clock(), 0.0))
                try:
                    reply = _read(_lines(response.iter_bytes(), deadline, self._clock))
                except (AutoOntologyFailed, httpx2.HTTPError):
                    if cut.stop():
                        raise AutoOntologyFailed(_LATE) from None
                    raise
                finally:
                    cut.stop()  # before the connection can go back to the pool
                if cut.stop():  # a reply that ends at close reads the cut as its end
                    raise AutoOntologyFailed(_LATE)
        except httpx2.HTTPError as exc:
            late = self._clock() >= deadline
            raise AutoOntologyFailed(_LATE if late else type(exc).__name__) from None
        if reply.sql:
            return reply
        if not reply.response.strip():
            raise AutoOntologyFailed("empty reply")
        if reply.response.lstrip().replace("\u2019", "'").startswith(CANNED):
            raise _Retry("canned reply")
        return reply

    def close(self) -> None:
        self._client.close()


class _Cut:
    """Shuts the reply's socket after `after` seconds, so a read blocked on it returns.

    `after` is in real seconds: the client's clock is assumed to be `time.monotonic`. `stop()`
    ends the timer before the connection can go back to the pool, under a lock, so a late timer
    never shuts a socket that another request has taken; it says whether the cut was made. Each
    HTTP/1.1 request owns its socket (the client is not set up for HTTP/2). A transport with no
    `network_stream`, as in tests, is not cut.
    """

    def __init__(self, response: httpx2.Response, after: float) -> None:
        self._response = response
        self._lock = threading.Lock()
        self._done = self._made = False
        self._timer = threading.Timer(after, self._shut)
        self._timer.daemon = True
        self._timer.start()

    def _shut(self) -> None:
        with self._lock:
            if self._done:
                return
            self._done = True
            stream = self._response.extensions.get("network_stream")
            sock = stream.get_extra_info("socket") if stream is not None else None
            if isinstance(sock, socket.socket):
                with contextlib.suppress(OSError):
                    # the plain socket's shutdown, not SSLSocket's, which unwraps under the reader
                    socket.socket.shutdown(sock, socket.SHUT_RDWR)
                    if sys.platform == "win32":
                        # Windows' select() does not wake on a shutdown, only on a close; on
                        # Linux a close could free the descriptor for reuse under the reader
                        socket.socket.close(sock)
                    self._made = True

    def stop(self) -> bool:
        with self._lock:
            self._done = True
        self._timer.cancel()
        return self._made


def _lines(chunks: Iterator[bytes], deadline: float, clock: Callable[[], float]) -> Iterator[str]:
    """The stream's lines, within `MAX_STREAM_BYTES` and the deadline."""
    read, pending = 0, b""
    for chunk in chunks:
        read += len(chunk)
        if read > MAX_STREAM_BYTES:
            raise AutoOntologyFailed("reply too large")
        if clock() > deadline:
            raise AutoOntologyFailed(_LATE)
        pending += chunk
        *complete, pending = pending.split(b"\n")
        for line in complete:
            yield line.decode("utf-8", errors="replace").strip()
    if pending:
        yield pending.decode("utf-8", errors="replace").strip()


def _read(lines: Iterator[str]) -> _Reply:
    for line in lines:
        if not line.startswith("data:"):
            continue
        body = line.removeprefix("data:").strip()
        if body == "[DONE]":
            break
        try:
            event = json.loads(body)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "error":
            raise AutoOntologyFailed("error event")
        if event.get("type") == "result":
            answer = event.get("answer")
            answer = answer if isinstance(answer, dict) else {}
            return _Reply(
                sql=_text(answer.get("sql_code")).strip().rstrip(";").strip(),
                response=_text(answer.get("response")),
            )
    raise AutoOntologyFailed("no result event")


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""
