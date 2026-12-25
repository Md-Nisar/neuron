"""A company's totals beside its limits (WS-04.02, ADR 0023)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from test_postgres_knowledge_api import api  # noqa: F401
from test_postgres_knowledge_quotas import _pdf
from test_postgres_roles import RoleDatabase, role_db, roles  # noqa: F401
from test_postgres_workspace_knowledge import _SCOPES, _create, _in, client  # noqa: F401
from test_postgres_workspace_quotas import _send
from test_postgres_workspace_sharing import acme  # noqa: F401
from tests.conftest import ACME, GLOBEX, JwtApi

from neuron_agent.api import main as api_main
from neuron_agent.persistence.run_guard import PostgresRunGuard
from neuron_agent.persistence.token_budget import PostgresTokenBudget

pytestmark = [pytest.mark.integration, pytest.mark.postgres, pytest.mark.anyio]


async def test_owners_and_admins_see_only_their_own_companys_totals(
    acme: tuple[JwtApi, RoleDatabase],  # noqa: F811
    make_token: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http, db = acme
    acme_key = f"workspace:{ACME}"
    for who, place in (("bob", ACME), ("alice", GLOBEX), ("dan", None)):
        headers = _in(place, make_token(who, scopes=_SCOPES))
        assert _send(http, headers, _create(http, headers)["kb_id"], 1) == (202, None)

    async with AsyncConnectionPool[Any](
        db.app_dsn, min_size=1, max_size=2, open=False, kwargs={"row_factory": dict_row}
    ) as pool:
        budget = PostgresTokenBudget(pool, token_limit=1_000, window_seconds=3_600)
        runs = PostgresRunGuard(
            pool, max_concurrent_streams=9, max_concurrent_runs_per_user=9, run_timeout_seconds=60
        )
        monkeypatch.setattr(api_main.service, "_workspace_budget", budget)
        monkeypatch.setattr(api_main.service, "_workspace_runs", runs)
        done = await budget.reserve(acme_key, 500)
        assert done.reservation is not None
        await budget.settle(done.reservation, 30)
        await budget.reserve(acme_key, 12)  # still running
        await budget.reserve(f"workspace:{GLOBEX}", 900)
        for owner in (acme_key, acme_key, f"workspace:{GLOBEX}"):
            await runs.claim(thread_id="t", owner_key=owner, streaming=False, guard_thread=False)
        used = await api_main.service.workspace_usage(ACME)
    assert used == (42, 2)

    async def totals(workspace_id: uuid.UUID) -> tuple[int, int]:
        assert workspace_id == ACME
        return used

    monkeypatch.setattr(api_main.service, "workspace_usage", totals)
    path = "/v1/workspace/usage"

    def signed_in(who: str, place: uuid.UUID | None = ACME) -> dict[str, str]:
        return _in(place, make_token(who, scopes="workspaces:read"))

    bob = signed_in("bob")
    for who in ("alice", "adam"):  # an owner and an admin
        response = http.client.get(path, headers=signed_in(who))
        assert response.status_code == 200, response.text
        assert response.json() == {
            "tokens": {"used": 42, "limit": 1_000_000},
            "token_window_seconds": 3_600,
            "runs": {"used": 2, "limit": 20},
            "documents": {"used": 1, "limit": 10_000},
            "bytes": {"used": len(_pdf(1)), "limit": 10_000_000_000},
        }
    refused = http.client.get(path, headers=bob)
    assert (refused.status_code, refused.json()) == (403, {"detail": "workspace_role_insufficient"})
    assert http.client.get(path, headers=signed_in("dan", None)).status_code == 400
    assert http.client.get(path, headers=signed_in("dan", GLOBEX)).status_code == 404
    off = api_main.settings.model_copy(update={"knowledge_enabled": False})
    monkeypatch.setattr(api_main, "settings", off)
    without = http.client.get(path, headers=signed_in("adam")).json()
    assert (without["documents"], without["bytes"]) == (None, None)
