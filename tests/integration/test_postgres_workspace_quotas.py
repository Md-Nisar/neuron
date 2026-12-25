"""A company's storage and document limits, beside each member's (ADR 0023; WS-04.01)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import anyio
import psycopg
import pytest
from test_postgres_knowledge_api import _PDF, api  # noqa: F401
from test_postgres_knowledge_quotas import _Barrier, _pdf, _stored
from test_postgres_roles import RoleDatabase, _rows, role_db, roles  # noqa: F401
from test_postgres_workspace_knowledge import _create, _key, _staff, client  # noqa: F401
from test_postgres_workspace_sharing import Headers, _put, acme, signed_in  # noqa: F401
from tests.conftest import ACME, GLOBEX, JwtApi

from neuron_agent.api import main as api_main
from neuron_agent.errors.base import UploadRefusedError
from neuron_agent.knowledge.service import _COMPANY_LOCK

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]


@pytest.fixture
def limit(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    def change(**limits: int) -> None:
        knowledge = api_main.knowledge
        settings = knowledge._settings.model_copy(update=limits)
        monkeypatch.setattr(knowledge, "_settings", settings)

    return change


def _send(http: JwtApi, headers: dict[str, str], kb: str, n: int) -> tuple[int, Any]:
    response = http.client.post(
        f"/v1/knowledge/bases/{kb}/documents",
        files={"file": ("report.pdf", _pdf(n), "application/pdf")},
        headers=headers,
    )
    return response.status_code, response.json().get("detail")


@pytest.mark.parametrize(
    ("limits", "code"),
    [
        ({"workspace_max_documents": 2}, "workspace_document_quota_exceeded"),
        ({"workspace_max_bytes": len(_PDF) * 3}, "workspace_byte_quota_exceeded"),
    ],
)
async def test_members_share_the_companys_storage_and_nobody_else_does(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
    signed_in: Headers,  # noqa: F811
    limit: Callable[..., None],
    limits: dict[str, int],
    code: str,
) -> None:
    http, db = acme
    limit(**limits)
    bob, dan = signed_in("bob"), signed_in("dan")
    shared = _create(http, bob)["kb_id"]
    assert _put(http, bob, shared, workspace="write").status_code == 200
    assert _send(http, bob, shared, 1) == (202, None)
    assert _send(http, dan, shared, 2) == (202, None)
    before = await _stored(db)
    own = _create(http, dan)["kb_id"]  # another base of the company is no way around it
    for headers, kb in ((dan, shared), (dan, own), (bob, shared)):
        assert _send(http, headers, kb, 3) == (413, code)
    assert await _stored(db) == before
    assert _send(http, bob, shared, 1) == (202, None)  # known content adds nothing
    # Dan's personal workspace and another company have their own room.
    for headers in (signed_in("dan", None), signed_in("alice", GLOBEX)):
        assert _send(http, headers, _create(http, headers)["kb_id"], 3) == (202, None)
    # A deleted document counts until its file is purged; then there is room again.
    await _rows(
        db.migrator_dsn,
        "UPDATE knowledge.documents SET deleted_at = now() WHERE uploaded_by = %s RETURNING 1",
        (_key("dan", ACME),),
    )
    assert _send(http, dan, own, 3) == (413, code)
    await _rows(
        db.migrator_dsn,
        "DELETE FROM knowledge.documents WHERE uploaded_by = %s RETURNING 1",
        (_key("dan", ACME),),
    )
    assert _send(http, dan, own, 3) == (202, None)


async def test_a_web_page_counts_and_the_members_own_limit_still_holds(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
    signed_in: Headers,  # noqa: F811
    limit: Callable[..., None],
) -> None:
    bob, kb = _key("bob", ACME), uuid.UUID(_create(acme[0], signed_in("bob"))["kb_id"])

    async def add(n: int) -> None:
        await api_main.knowledge.add_web_page(
            bob, kb, url=f"https://example.com/{n}", title="page", idempotency_key=None
        )

    limit(workspace_max_documents=1)
    await add(1)
    with pytest.raises(UploadRefusedError) as company:
        await add(2)
    assert company.value.context.code == "workspace_document_quota_exceeded"
    # A page's size is not known until it is fetched, so it needs room for the largest one.
    await _rows(
        acme[1].migrator_dsn,
        "UPDATE knowledge.documents SET size_bytes = 5000, status = 'failed' RETURNING 1",
    )
    room = 5000 + api_main.knowledge._settings.knowledge_parse_max_bytes
    limit(workspace_max_documents=9, workspace_max_bytes=room - 1)
    with pytest.raises(UploadRefusedError) as full:
        await add(2)
    assert full.value.context.code == "workspace_byte_quota_exceeded"
    limit(workspace_max_bytes=room)
    await add(3)
    limit(workspace_max_documents=9, knowledge_max_documents_per_user=1)
    with pytest.raises(UploadRefusedError) as own:
        await add(2)
    assert own.value.context.code == "document_quota_exceeded"


async def test_colleagues_uploading_at_once_cannot_pass_the_limit_together(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
    signed_in: Headers,  # noqa: F811
    limit: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http, db = acme
    limit(workspace_max_documents=1)
    bases = {who: uuid.UUID(_create(http, signed_in(who))["kb_id"]) for who in ("bob", "dan")}
    knowledge = api_main.knowledge
    barrier = _Barrier(knowledge._blobs(), parties=2)  # type: ignore[misc]
    monkeypatch.setattr(knowledge, "_blobs", lambda: barrier)
    outcomes: list[str] = []

    async def upload(who: str) -> None:
        try:
            await knowledge.upload(
                _key(who, ACME),
                bases[who],
                data=_PDF,
                claimed_type="application/pdf",
                title="report.pdf",
                idempotency_key=None,
            )
            outcomes.append("accepted")
        except UploadRefusedError as exc:
            outcomes.append(exc.context.code)

    async with anyio.create_task_group() as tasks:
        for who in bases:
            tasks.start_soon(upload, who)
    assert sorted(outcomes) == ["accepted", "workspace_document_quota_exceeded"]
    assert await _stored(db) == (1, 1)


@pytest.mark.parametrize(("place", "locks"), [(None, 0), ("", 0), (str(ACME), 1)])
async def test_personal_uploads_never_wait_for_each_other(
    role_db: RoleDatabase,  # noqa: F811
    place: str | None,
    locks: int,
) -> None:
    """'' is what a pooled connection keeps after a transaction inside a company."""
    async with await psycopg.AsyncConnection.connect(role_db.app_dsn) as conn:
        if place is not None:
            await conn.execute("SELECT set_config('neuron.workspace_id', %s, true)", (place,))
        await conn.execute(_COMPANY_LOCK)
        held = await conn.execute(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
        )
        assert await held.fetchone() == (locks,)
