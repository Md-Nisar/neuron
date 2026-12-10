"""B8 through Neuron's own data tools (DG-02.02, #759): a model reads the tools' descriptions and
chooses between `data_query_metric` and `data_ask`, as the agent does.

The tools are Neuron's (`tools/data_gateway.py`), with the agent's system prompt, posting to the
gateway's own app in this process under each test user's identity assertion. A unit's answer is
the last envelope `data_ask` or `data_query_metric` returned; a run that called neither is an
error, never a refusal.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

import httpx
from fastapi import FastAPI
from langchain.agents import create_agent
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from neuron_agent.prompts.loader import load_prompt
from neuron_agent.tools.data_gateway import data_specs

ANSWERING = {"/v1/ask": "data_ask", "/v1/query_metric": "data_query_metric"}
RECURSION_LIMIT = 16  # model and tool steps of one unit


@dataclass(frozen=True)
class Asked:
    reply: dict[str, Any]  # the envelope (or error) JSON, as the gateway sent it
    tool: str | None  # the tool whose reply it is
    question: str | None  # the question `data_ask` sent, if that tool answered
    answer: str | None = None  # the agent's final text, for checks on what it said (DG-02.04)


def unanswered(reason: str) -> Asked:
    return Asked({"status": "error", "reason_code": reason}, None, None)


def last_answer(calls: list[tuple[str, dict[str, Any], int, dict[str, Any]]]) -> Asked:
    """The last reply of an answering tool; `no_tool_call` when the model called neither."""
    for path, body, _, reply in reversed(calls):
        if path in ANSWERING:
            return Asked(reply, ANSWERING[path], body.get("question"))
    return unanswered("no_tool_call")


class AgentAsker:
    def __init__(
        self,
        app: FastAPI,
        *,
        service_token: str,
        mint: Callable[[str], str],  # a data role -> an identity assertion for that test user
        base_url: str,
        model: str,
        api_key: str,
        timeout: float,
    ) -> None:
        self._app, self._service_token, self._mint = app, service_token, mint
        self._model = ChatOpenAI(
            base_url=base_url,
            model=model,
            api_key=SecretStr(api_key),
            temperature=0,
            timeout=timeout,
            max_retries=6,  # rate limits and provider errors, as the engine's are
        )
        self._prompt = load_prompt("system/main.md")

    def __call__(self, question: str, role: str) -> Asked:
        return asyncio.run(self._ask(question, role))

    async def _ask(self, question: str, role: str) -> Asked:
        calls: list[tuple[str, dict[str, Any], int, dict[str, Any]]] = []
        transport = httpx.ASGITransport(app=self._app)
        async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:

            async def post(path: str, body: dict[str, object], minted: str) -> tuple[int, bytes]:
                headers = {
                    "Authorization": f"Bearer {self._service_token}",
                    "Neuron-Identity": minted,
                }
                reply = await client.post(path, json=body, headers=headers, timeout=600)
                calls.append((path, dict(body), reply.status_code, reply.json()))
                return reply.status_code, reply.content

            specs = data_specs(lambda _context: self._mint(role), post)
            agent = create_agent(self._model, [s.tool for s in specs], system_prompt=self._prompt)
            try:
                result = await agent.ainvoke(
                    {"messages": [{"role": "user", "content": question}]},
                    {"recursion_limit": RECURSION_LIMIT},
                )
            except Exception:  # noqa: BLE001 - a failed run still has the replies it got
                if not any(path in ANSWERING for path, *_ in calls):
                    return unanswered("agent_failed")
                return last_answer(calls)
        final = result["messages"][-1].content if result.get("messages") else None
        return replace(last_answer(calls), answer=final if isinstance(final, str) else None)
