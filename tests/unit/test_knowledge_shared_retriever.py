"""The API route and the agent's knowledge tools share one retriever (its cache and connections)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import SecretStr

from neuron_agent.config.settings import Settings
from neuron_agent.services import agent_service


def test_the_knowledge_tools_use_the_retriever_they_are_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    def specs(_settings: Any, _pool: Any, retriever: Any) -> list[Any]:
        seen.append(retriever)
        return []

    monkeypatch.setattr(agent_service, "knowledge_specs", specs)
    settings = Settings(
        env="test",
        knowledge_enabled=True,
        checkpointer="postgres",
        postgres_dsn=SecretStr("postgresql://app@localhost/n"),
    )
    persistence: Any = SimpleNamespace(
        is_open=True, store=None, pool=object(), checkpointer=InMemorySaver(), backend="postgres"
    )
    shared: Any = object()
    agent_service.AgentService(settings, persistence=persistence, retriever=shared)
    assert seen == [shared]
