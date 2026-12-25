"""The knowledge base routes before they reach the database (RAG-03.01).

Ownership, the tombstone and the purge job need Postgres: `test_postgres_knowledge_api.py`.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import anyio
import pytest
from tests.conftest import JwtApi, bearer

from neuron_agent.api import main as api_main
from neuron_agent.errors.base import (
    DownloadBusyError,
    KnowledgeDocumentNotFoundError,
    UploadBusyError,
)

_KB = f"/v1/knowledge/bases/{uuid.uuid4()}"


@pytest.mark.parametrize(
    ("method", "path", "body", "permission"),
    [
        ("GET", "/v1/knowledge/bases", None, "knowledge:read"),
        ("POST", "/v1/knowledge/bases", {"name": "kb"}, "knowledge:write"),
        ("PATCH", _KB, {"name": "kb"}, "knowledge:write"),
        ("DELETE", _KB, None, "knowledge:write"),
        ("GET", f"{_KB}/documents", None, "knowledge:read"),
        ("POST", f"{_KB}/documents", None, "knowledge:write"),
        ("GET", f"/v1/knowledge/documents/{uuid.uuid4()}", None, "knowledge:read"),
        ("DELETE", f"/v1/knowledge/documents/{uuid.uuid4()}", None, "knowledge:write"),
        (
            "GET",
            f"/v1/knowledge/documents/{uuid.uuid4()}/chunks/{uuid.uuid4()}",
            None,
            "knowledge:read",
        ),
        ("GET", f"/v1/knowledge/documents/{uuid.uuid4()}/file", None, "knowledge:read"),
        ("POST", "/v1/knowledge/search", {"query": "q"}, "knowledge:read"),
        ("GET", f"{_KB}/grants", None, "knowledge:admin"),
        ("PUT", f"{_KB}/grants", {"grants": []}, "knowledge:admin"),
    ],
)
def test_a_token_without_the_routes_permission_is_refused(
    jwt_api: JwtApi,
    make_token: Callable[..., str],
    method: str,
    path: str,
    body: dict[str, str] | None,
    permission: str,
) -> None:
    # Every other knowledge permission, so only the route's own is missing.
    others = {"knowledge:read", "knowledge:write", "knowledge:admin"} - {permission}
    token = make_token("alice", scopes=" ".join(["agent:invoke", *sorted(others)]))
    response = jwt_api.client.request(method, path, json=body, headers=bearer(token))
    assert (response.status_code, response.json()) == (403, {"detail": "authorization_error"})
    assert f'scope="{permission}"' in response.headers["www-authenticate"]


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/v1/knowledge/bases", {"name": "kb", "owner_key": "a" * 64}),
        ("POST", "/v1/knowledge/bases", {"name": "kb", "processing": "anywhere"}),
        ("POST", "/v1/knowledge/bases", {"name": "   "}),
        ("POST", "/v1/knowledge/bases", {"name": "x" * 81}),
        ("POST", "/v1/knowledge/bases", {"name": "a" + chr(0x202E) + "b"}),
        ("POST", "/v1/knowledge/bases", {}),
        ("PATCH", _KB, {"name": "kb", "processing": "hosted"}),
        ("PATCH", "/v1/knowledge/bases/not-a-uuid", {"name": "kb"}),
        ("DELETE", "/v1/knowledge/bases/not-a-uuid", None),
        ("GET", "/v1/knowledge/bases/not-a-uuid/documents", None),
        ("GET", f"{_KB}/documents?limit=101", None),
        ("GET", f"{_KB}/documents?offset=-1", None),
        ("GET", "/v1/knowledge/documents/not-a-uuid", None),
        ("DELETE", "/v1/knowledge/documents/not-a-uuid", None),
        ("GET", f"/v1/knowledge/documents/{uuid.uuid4()}/chunks/not-a-uuid", None),
        (
            "GET",
            f"/v1/knowledge/documents/{uuid.uuid4()}/chunks/{uuid.uuid4()}?neighbours=-1",
            None,
        ),
        ("GET", "/v1/knowledge/documents/not-a-uuid/file", None),
        ("POST", "/v1/knowledge/search", {"query": "q" * 501}),
        ("POST", "/v1/knowledge/search", {"query": " \n "}),
        ("POST", "/v1/knowledge/search", {"query": ""}),
        ("POST", "/v1/knowledge/search", {"query": "a\x00b"}),
        ("POST", "/v1/knowledge/search", {"query": "a\x07b"}),
        ("POST", "/v1/knowledge/search", {"query": "q", "owner_key": "a" * 64}),
        ("POST", "/v1/knowledge/search", {"query": "q", "kb_ids": []}),
        ("POST", "/v1/knowledge/search", {"query": "q", "kb_ids": [str(uuid.uuid4())] * 11}),
        ("POST", "/v1/knowledge/search", {"query": "q", "kb_ids": ["not-a-uuid"]}),
        ("POST", "/v1/knowledge/search", {"query": "q", "limit": 11}),
        ("POST", "/v1/knowledge/search", {"query": "q", "limit": 0}),
        ("GET", "/v1/knowledge/bases/not-a-uuid/grants", None),
        ("PUT", "/v1/knowledge/bases/not-a-uuid/grants", {"grants": []}),
        ("PUT", f"{_KB}/grants", {}),
        ("PUT", f"{_KB}/grants", {"grants": [{"role": "r", "access": "owner"}]}),
        ("PUT", f"{_KB}/grants", {"grants": [{"role": "r", "access": "read"}] * 2}),
    ],
    ids=[
        "unknown-field",
        "unknown-processing",
        "blank-name",
        "long-name",
        "invisible-character",
        "no-name",
        "rename-only",
        "bad-id",
        "bad-id-delete",
        "bad-id-documents",
        "limit-over-100",
        "negative-offset",
        "bad-document-id",
        "bad-document-id-delete",
        "bad-chunk-id",
        "negative-neighbours",
        "bad-document-id-file",
        "search-query-over-500",
        "search-blank-query",
        "search-empty-query",
        "search-nul-character",
        "search-control-character",
        "search-owner-field",
        "search-no-kb-ids",
        "search-over-10-kb-ids",
        "search-bad-kb-id",
        "search-limit-over-10",
        "search-limit-0",
        "grants-bad-id",
        "grants-put-bad-id",
        "grants-no-list",
        "grants-owner-access",
        "grants-duplicate-role",
    ],
)
def test_an_invalid_request_is_422(
    jwt_api: JwtApi,
    make_token: Callable[..., str],
    method: str,
    path: str,
    body: dict[str, str] | None,
) -> None:
    token = make_token("alice", scopes="knowledge:read knowledge:write knowledge:admin")
    response = jwt_api.client.request(method, path, json=body, headers=bearer(token))
    assert response.status_code == 422, response.text


def test_with_knowledge_off_every_route_is_404(
    jwt_api: JwtApi, make_token: Callable[..., str]
) -> None:
    token = make_token("alice", scopes="knowledge:read knowledge:write knowledge:admin")
    for method, path, body in [
        ("GET", "/v1/knowledge/bases", None),
        ("POST", "/v1/knowledge/bases", {"name": "kb"}),
        ("PATCH", _KB, {"name": "kb"}),
        ("DELETE", _KB, None),
        ("GET", f"{_KB}/documents", None),
        ("POST", f"{_KB}/documents", None),
        ("GET", f"/v1/knowledge/documents/{uuid.uuid4()}", None),
        ("POST", "/v1/knowledge/search", {"query": "q"}),
        ("GET", f"{_KB}/grants", None),
        ("PUT", f"{_KB}/grants", {"grants": []}),
    ]:
        response = jwt_api.client.request(method, path, json=body, headers=bearer(token))
        assert (response.status_code, response.json()) == (404, {"detail": "knowledge_disabled"})


def test_with_knowledge_off_data_rights_leave_knowledge_out(
    jwt_api: JwtApi, make_token: Callable[..., str]
) -> None:
    """RAG-07.01: erase-everything and export work as before, with an empty knowledge part."""
    token = make_token("alice", scopes="threads:read data:erase")
    erased = jwt_api.client.delete("/v1/me/knowledge", headers=bearer(token))
    assert (erased.status_code, erased.json()) == (404, {"detail": "knowledge_disabled"})
    everything = jwt_api.client.delete("/v1/me/threads", headers=bearer(token)).json()
    assert (everything["knowledge"], everything["complete"]) == (None, True)
    exported = jwt_api.client.get("/v1/me/export", headers=bearer(token)).json()
    assert exported["knowledge_bases"] == []


@pytest.mark.parametrize("key", ["", "has space", "x" * 201, "tab\there"])
def test_an_invalid_idempotency_key_is_422(
    jwt_api: JwtApi, make_token: Callable[..., str], key: str
) -> None:
    token = make_token("alice", scopes="knowledge:write")
    response = jwt_api.client.post(
        f"{_KB}/documents",
        files={"file": ("a.txt", b"text", "text/plain")},
        headers={**bearer(token), "Idempotency-Key": key},
    )
    assert response.status_code == 422, response.text


def test_only_the_upload_route_takes_a_large_body(
    jwt_api: JwtApi, make_token: Callable[..., str]
) -> None:
    token = make_token("alice", scopes="knowledge:write")
    big = b"x" * (jwt_api.settings.max_request_body_bytes + 1)
    for path in ("/v1/knowledge/bases", f"{_KB}/documents/extra", f"{_KB}"):
        response = jwt_api.client.post(path, content=big, headers=bearer(token))
        assert response.status_code == 413, path
    # Knowledge is off here, so the upload is refused, after the body limit let it through.
    response = jwt_api.client.post(
        f"{_KB}/documents",
        content=big,
        headers={**bearer(token), "Content-Type": "multipart/form-data; boundary=x"},
    )
    assert (response.status_code, response.json()) == (404, {"detail": "knowledge_disabled"})


class _OneFile:
    """Stands in for `KnowledgeBases.file`: one readable document, anything else is `404`."""

    def __init__(self, doc_id: uuid.UUID) -> None:
        self.doc_id = doc_id

    async def file(
        self, owner_key: str, doc_id: uuid.UUID, roles: object = None
    ) -> tuple[str, str, bytes]:
        if doc_id != self.doc_id:
            raise KnowledgeDocumentNotFoundError("knowledge document not found")
        return "notes.txt", "text/plain", b"hello"


@pytest.fixture
def download_slots(monkeypatch: pytest.MonkeyPatch) -> api_main._MemorySlots:
    slots = api_main._MemorySlots(lambda: 1, DownloadBusyError)
    monkeypatch.setattr(api_main, "_download_slots", slots)
    return slots


def test_a_download_frees_its_slot_once_sent_or_refused(
    jwt_api: JwtApi,
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
    download_slots: api_main._MemorySlots,
) -> None:
    doc_id = uuid.uuid4()
    monkeypatch.setattr(api_main, "knowledge", _OneFile(doc_id))
    auth = bearer(make_token("alice", scopes="knowledge:read"))
    for _ in range(2):  # with one slot, the second download needs the first one freed
        sent = jwt_api.client.get(f"/v1/knowledge/documents/{doc_id}/file", headers=auth)
        assert (sent.status_code, sent.content) == (200, b"hello")
        missing = jwt_api.client.get(f"/v1/knowledge/documents/{uuid.uuid4()}/file", headers=auth)
        assert missing.status_code == 404
    assert download_slots.in_flight == 0


def test_a_download_over_the_process_cap_is_429(
    jwt_api: JwtApi,
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
    download_slots: api_main._MemorySlots,
) -> None:
    doc_id = uuid.uuid4()
    monkeypatch.setattr(api_main, "knowledge", _OneFile(doc_id))
    download_slots.acquire("another owner")
    response = jwt_api.client.get(
        f"/v1/knowledge/documents/{doc_id}/file",
        headers=bearer(make_token("alice", scopes="knowledge:read")),
    )
    assert (response.status_code, response.json()) == (429, {"detail": "download_busy"})
    assert response.headers["retry-after"] == "1"
    assert download_slots.in_flight == 1


@pytest.mark.anyio
async def test_a_download_that_is_never_read_frees_its_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api_main, "_DOWNLOAD_SEND_SECONDS", 0.05)
    released: list[bool] = []
    response = api_main._ReleasingResponse(b"x", on_close=lambda: released.append(True))

    async def stalled_send(message: object) -> None:
        await anyio.sleep_forever()  # a client that stops reading

    await response({"type": "http"}, None, stalled_send)  # type: ignore[arg-type]
    assert released == [True]


@pytest.mark.anyio
async def test_a_download_read_byte_by_byte_frees_its_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api_main, "_TRANSFER_START_SECONDS", 0.1)
    monkeypatch.setattr(api_main, "_TRANSFER_MIN_BYTES_PER_SECOND", 100_000_000)
    released: list[bool] = []
    parts = 0

    async def slow_send(message: object) -> None:
        nonlocal parts
        parts += 1
        await anyio.sleep(0.02)

    response = api_main._ReleasingResponse(
        bytes(50 * 65_536), on_close=lambda: released.append(True)
    )
    await response({"type": "http"}, None, slow_send)  # type: ignore[arg-type]
    assert released == [True]
    assert parts < 30


@pytest.mark.anyio
async def test_a_download_is_sent_whole_in_parts() -> None:
    sent: list[dict[str, Any]] = []

    async def send(message: Any) -> None:
        sent.append(message)

    data = bytes(range(256)) * 600
    response = api_main._ReleasingResponse(data, on_close=lambda: None)
    await response({"type": "http"}, None, send)  # type: ignore[arg-type]
    assert sent[0]["type"] == "http.response.start"
    assert b"".join(message["body"] for message in sent[1:]) == data
    assert [message["more_body"] for message in sent[1:]] == [True, True, False]


@pytest.mark.anyio
async def test_a_transfer_gets_more_time_as_bytes_move_but_never_more_than_its_limit() -> None:
    pace = api_main._Pace(300)
    start = anyio.current_time()
    assert pace.scope.deadline == pytest.approx(start + 15, abs=1)
    pace.moved(16_384 * 60)
    assert pace.scope.deadline == pytest.approx(start + 75, abs=1)
    pace.moved(50_000_000)
    assert pace.scope.deadline == pytest.approx(start + 300, abs=1)


def test_two_owners_cannot_hold_every_transfer_slot() -> None:
    slots = api_main._MemorySlots(lambda: 4, UploadBusyError)
    slots.acquire("alice")
    slots.acquire("alice")
    slots.acquire("bob")
    with pytest.raises(UploadBusyError):
        slots.acquire("bob")
    slots.acquire("carol")
    assert slots.in_flight == 4


def test_one_owner_cannot_hold_every_transfer_slot() -> None:
    slots = api_main._MemorySlots(lambda: 4, UploadBusyError)
    slots.acquire("alice")
    slots.acquire("alice")
    with pytest.raises(UploadBusyError):
        slots.acquire("alice")
    slots.acquire("bob")  # another tenant still gets a slot
    slots.release("alice")
    slots.acquire("alice")
    assert slots.in_flight == 3


def test_transfer_slots_are_freed_when_the_body_fails() -> None:
    slots = api_main._MemorySlots(lambda: 1, UploadBusyError)
    with pytest.raises(RuntimeError), slots.take("alice"):
        raise RuntimeError
    with slots.take("bob"):
        assert slots.in_flight == 1
    assert slots.in_flight == 0


def test_the_advertised_name_limit_is_the_enforced_one() -> None:
    """The OpenAPI schema said 200 while `plain_title` accepted 80 (QA cycle 1)."""
    from neuron_agent.schemas.agent import TITLE_MAX_CHARS
    from neuron_agent.schemas.knowledge import KnowledgeBaseCreate, KnowledgeBaseUpdate

    for model in (KnowledgeBaseCreate, KnowledgeBaseUpdate):
        assert model.model_json_schema()["properties"]["name"]["maxLength"] == TITLE_MAX_CHARS
