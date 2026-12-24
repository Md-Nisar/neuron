# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""A company's own token and run limits, beside each member's (ADR 0023; WS-04.01)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
import structlog.testing
from tests.conftest import ACME, GLOBEX, jwt_settings, workspace_person

from neuron_agent.errors.base import (
    ConcurrentRunsExceededError,
    PersistenceError,
    QuotaExceededError,
    ThreadBusyError,
    WorkspaceQuotaExceededError,
    WorkspaceRunsExceededError,
)
from neuron_agent.graphs import main_graph
from neuron_agent.schemas.agent import AgentAnswer, AgentRequest
from neuron_agent.security.auth import Principal, member_key
from neuron_agent.security.workspaces import WorkspaceMembership
from neuron_agent.services.agent_service import AgentService

pytestmark = pytest.mark.anyio


def person(name: str, workspace: uuid.UUID | None = ACME) -> Principal:
    one = replace(workspace_person(name), scopes=frozenset({"agent:invoke"}))
    if workspace is None:
        return one
    key = member_key(one, workspace, "h" * 32)
    return replace(one, workspace=WorkspaceMembership(workspace, "member", key))


class Agent:
    """Uses `tokens` in every run (none reported if 0), and waits for `gate`."""

    def __init__(self) -> None:
        self.tokens = 0
        self.calls = 0
        self.gate = asyncio.Event()
        self.gate.set()

    async def reached(self, calls: int) -> None:
        async with asyncio.timeout(5):
            while self.calls < calls:
                await asyncio.sleep(0)

    async def ainvoke(self, *_: Any, context: Any, **__: Any) -> dict[str, Any]:
        self.calls += 1
        await self.gate.wait()
        if self.tokens:
            context.usage.record({"total_tokens": self.tokens})
        return {
            "messages": [],
            "structured_response": AgentAnswer(answer="ok", used_tools=[], confidence=1.0),
        }


Make = Callable[..., tuple[AgentService, Agent]]


@pytest.fixture
def make(monkeypatch: pytest.MonkeyPatch) -> Make:
    def build(**limits: Any) -> tuple[AgentService, Agent]:
        agent = Agent()
        monkeypatch.setattr(main_graph, "build_agent", lambda _: agent)
        # "x" reserves 41 tokens: one for the message and the 40 the model may write.
        settings = {"max_output_tokens": 40, "user_token_budget": 1_000, **limits}
        return AgentService(jwt_settings(**settings)), agent

    return build


async def ask(service: AgentService, who: Principal) -> None:
    await service.invoke(AgentRequest(message="x"), principal=who)


async def test_members_share_the_company_budget_and_nobody_else_does(make: Make) -> None:
    service, agent = make(workspace_token_budget=100)
    await ask(service, person("alice"))
    await ask(service, person("bob"))  # 82 of 100
    with (
        structlog.testing.capture_logs() as logs,
        pytest.raises(WorkspaceQuotaExceededError) as refused,
    ):
        await ask(service, person("carol"))
    assert refused.value.context.code == "workspace_quota_exceeded"
    assert refused.value.context.http_status == 429
    assert refused.value.retry_after_seconds >= 1
    assert agent.calls == 2
    [entry] = [line for line in logs if line["event"] == "limit_exceeded"]
    assert entry["reason"] == "workspace_token_budget"
    # Another company, and the same person's own workspace, are not held up.
    await ask(service, person("carol", GLOBEX))
    await ask(service, person("carol", None))


async def test_the_stricter_limit_refuses(make: Make) -> None:
    service, _ = make(user_token_budget=50, workspace_token_budget=1_000)
    await ask(service, person("alice"))
    with pytest.raises(QuotaExceededError) as refused:
        await ask(service, person("alice"))
    assert refused.value.context.code == "quota_exceeded"
    await ask(service, person("bob"))  # a refusal of alice's took nothing from the company


async def test_a_company_refusal_gives_the_members_own_tokens_back(make: Make) -> None:
    service, _ = make(user_token_budget=100, workspace_token_budget=41)
    await ask(service, person("bob"))
    for _ in range(3):
        with pytest.raises(WorkspaceQuotaExceededError):
            await ask(service, person("alice"))
    key = person("alice").workspace
    assert key is not None
    assert (await service._token_budget.reserve(key.member_key, 100)).allowed


async def test_the_company_is_charged_what_the_run_really_used(make: Make) -> None:
    service, agent = make(workspace_token_budget=100)
    agent.tokens = 1
    for _ in range(5):  # as reservations they would be 205
        await ask(service, person("alice"))
    agent.tokens = 95
    await ask(service, person("bob"))
    with pytest.raises(WorkspaceQuotaExceededError):
        await ask(service, person("alice"))


async def test_members_share_the_companys_runs_and_free_them(make: Make) -> None:
    service, agent = make(workspace_max_concurrent_runs=2, max_concurrent_runs_per_user=1)
    agent.gate.clear()
    first = asyncio.create_task(ask(service, person("alice")))
    second = asyncio.create_task(ask(service, person("bob")))
    await agent.reached(2)
    with pytest.raises(WorkspaceRunsExceededError) as refused:
        await ask(service, person("carol"))
    assert refused.value.context.code == "workspace_too_many_concurrent_runs"
    elsewhere = asyncio.create_task(ask(service, person("carol", GLOBEX)))
    await agent.reached(3)
    agent.gate.set()
    await asyncio.gather(first, second, elsewhere)
    # Everything is free again: carol's refused run holds nothing either.
    agent.gate.clear()
    again = asyncio.create_task(ask(service, person("carol")))
    await agent.reached(4)
    with pytest.raises(ConcurrentRunsExceededError) as own:
        await ask(service, person("carol"))
    assert own.value.context.code == "too_many_concurrent_runs"
    agent.gate.set()
    await again


async def test_a_cancelled_run_frees_the_companys_run_and_stays_charged(make: Make) -> None:
    service, agent = make(workspace_max_concurrent_runs=1, workspace_token_budget=81)
    agent.gate.clear()
    run = asyncio.create_task(ask(service, person("alice")))
    await agent.reached(1)
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    company = f"workspace:{ACME}"
    lease = await service._workspace_runs.claim(
        thread_id="t", owner_key=company, streaming=False, guard_thread=False
    )
    await lease.release()
    # It may have spent tokens nobody reported, so its 41 stay: 40 more fit, 41 do not.
    assert not (await service._workspace_budget.reserve(company, 41)).allowed
    assert (await service._workspace_budget.reserve(company, 40)).allowed


async def test_usage_counts_what_the_company_holds_now(make: Make) -> None:
    service, agent = make()
    assert await service.workspace_usage(ACME) == (0, 0)
    agent.tokens = 7
    await ask(service, person("alice"))
    agent.gate.clear()
    run = asyncio.create_task(ask(service, person("bob")))
    await agent.reached(2)
    assert await service.workspace_usage(ACME) == (7 + 41, 1)
    assert await service.workspace_usage(GLOBEX) == (0, 0)
    agent.gate.set()
    await run
    assert await service.workspace_usage(ACME) == (14, 0)


async def test_a_busy_thread_takes_none_of_the_companys_runs(make: Make) -> None:
    service, agent = make(
        checkpointer="memory", workspace_max_concurrent_runs=1, max_concurrent_runs_per_user=5
    )
    alice = person("alice")
    thread = (await service.invoke(AgentRequest(message="x"), principal=alice)).thread_id
    held = await service._run_guard.hold_thread(thread_id=thread, owner_key="other")
    with pytest.raises(ThreadBusyError):
        await service.invoke(AgentRequest(message="x", thread_id=thread), principal=alice)
    await held.release()
    await ask(service, alice)
    assert agent.calls == 2


@pytest.mark.parametrize("part", ["_workspace_budget", "_workspace_runs"])
async def test_a_company_limit_that_cannot_be_read_refuses_and_holds_nothing(
    make: Make, monkeypatch: pytest.MonkeyPatch, part: str
) -> None:
    service, agent = make(max_concurrent_runs_per_user=1, user_token_budget=41)

    async def down(*_: object, **__: object) -> None:
        raise PersistenceError("down")

    with monkeypatch.context() as patch:
        patch.setattr(getattr(service, part), "reserve" if "budget" in part else "claim", down)
        with pytest.raises(PersistenceError):
            await ask(service, person("alice"))
    assert agent.calls == 0
    await ask(service, person("alice"))
