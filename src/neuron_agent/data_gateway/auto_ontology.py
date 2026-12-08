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

import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass

import httpx2

PATH = "/api/chat/completions"
CANNED = "I couldn't write a query"  # its reply after a model error or an exhausted step budget
MAX_STREAM_BYTES = 1_000_000
_MAX_PAUSE = 8.0
_MIN_ATTEMPT = 5.0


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

    def write(self, question: str, evidence: str, target_db: str) -> str | None:
        payload = {
            "question": question,
            "evidence": evidence,
            "prediction": False,
            "target_db": target_db,
        }
        deadline = self._clock() + self._timeout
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
            raise AutoOntologyFailed("deadline passed")
        try:
            with self._client.stream(
                "POST", PATH, content=json.dumps(payload), timeout=httpx2.Timeout(left)
            ) as response:
                if response.status_code != 200:
                    raise AutoOntologyFailed(f"HTTP {response.status_code}")
                reply = _read(_lines(response.iter_bytes(), deadline, self._clock))
        except httpx2.HTTPError as exc:
            raise AutoOntologyFailed(type(exc).__name__) from None
        if reply.sql:
            return reply
        if not reply.response.strip():
            raise AutoOntologyFailed("empty reply")
        if reply.response.lstrip().replace("\u2019", "'").startswith(CANNED):
            raise _Retry("canned reply")
        return reply

    def close(self) -> None:
        self._client.close()


def _lines(chunks: Iterator[bytes], deadline: float, clock: Callable[[], float]) -> Iterator[str]:
    """The stream's lines, within `MAX_STREAM_BYTES` and the deadline."""
    read, pending = 0, b""
    for chunk in chunks:
        read += len(chunk)
        if read > MAX_STREAM_BYTES:
            raise AutoOntologyFailed("reply too large")
        if clock() > deadline:
            raise AutoOntologyFailed("deadline passed")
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
