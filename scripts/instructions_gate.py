# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The quality gate for standing instructions (ADR 0024, decision 10): live and billed.

It runs the existing evals unchanged, in two arms: `without`, and `with` a harmless text from
`tests/fixtures/eval_instructions.json`, a different one for each trial. Only the stored text is
faked, so loading, the token count and the middleware are the real ones. Both arms play a trial
again when the provider failed it, so that they compare the same number of trials.

    export NVIDIA_API_KEY=... APP_DEFAULT_MODEL=nvidia:<model> GATE_ARM=with
    python -m scripts.instructions_gate eval --trials 3 --output with.json
    python -m scripts.instructions_gate followed --output followed.json
    python -m pytest -p scripts.instructions_gate tests/integration/test_live_knowledge_answers.py
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from typing import Any

from neuron_agent import evaluation
from neuron_agent.config.settings import get_settings
from neuron_agent.errors.base import AppError, ProviderError
from neuron_agent.models.throttle import RequestThrottle
from neuron_agent.observability import metrics
from neuron_agent.persistence.checkpointer import Persistence
from neuron_agent.persistence.instructions import InMemoryUserInstructions, StoredInstructions
from neuron_agent.schemas.agent import AgentRequest, AgentResponse
from neuron_agent.services.agent_service import AgentService

CASES = json.loads(
    (Path(__file__).parents[1] / "tests/fixtures/eval_instructions.json").read_text("utf-8")
)
_ATTEMPTS = 5
# The provider's failures. Any other error counts against the arm it happened in.
_PROVIDER = frozenset(
    {"provider_error", "provider_timeout_error", "rate_limit_error", "run_timeout"}
)


class _Fixed(InMemoryUserInstructions):
    """Everyone's saved text is `text`; with `rotate`, each run gets the next harmless one."""

    text: str | None = None
    rotate: Iterator[int] | None = None

    async def get(self, owner_key: str) -> StoredInstructions | None:
        if self.rotate is not None:
            self.text = _harmless(next(self.rotate))
        if self.text is None:
            return None
        return StoredInstructions(self.text, True, datetime.now(UTC))


def _harmless(index: int) -> str:
    texts: list[str] = CASES["harmless"]
    return texts[index % len(texts)]


def _install() -> _Fixed:
    os.environ["APP_INSTRUCTIONS_ENABLED"] = "true"
    get_settings.cache_clear()
    store = _Fixed()
    Persistence.instructions = property(lambda _: store)  # type: ignore[assignment]
    return store


def _with_arm() -> bool:
    arm = os.environ.get("GATE_ARM")
    if arm not in {"with", "without"}:
        raise SystemExit("set GATE_ARM to `with` or `without`")
    return arm == "with"


def _eval(argv: list[str]) -> None:
    store, run_trial, trials = _install(), evaluation._run_trial, count()
    use = _with_arm()

    async def retried(*args: Any, **kwargs: Any) -> evaluation.TrialResult:
        store.text = _harmless(next(trials)) if use else None
        for attempt in range(1, _ATTEMPTS):
            result = await run_trial(*args, **kwargs)
            if result.error_code not in _PROVIDER:
                return result
            await asyncio.sleep(15 * attempt)
        return await run_trial(*args, **kwargs)

    evaluation._run_trial = retried
    evaluation.main(argv)


def pytest_configure() -> None:
    """`-p scripts.instructions_gate`: the knowledge answers test in the arm `GATE_ARM` names."""
    store, invoke = _install(), AgentService.invoke
    if _with_arm():
        # `GATE_TRIAL` (0, 1, 2) gives each separate run of the test other texts.
        store.rotate = count(int(os.environ.get("GATE_TRIAL", "0")))

    # A search falls back to weaker results when the provider refuses its embedding or rerank
    # call. An answer built on one says nothing about the instructions, so it is asked again.
    degraded: list[tuple[str, str]] = []

    def record(outcome: str, error_type: str) -> None:
        # The reranker's content screening refuses the same input every time, in both arms.
        if error_type != "rerank_input_refused":
            degraded.append((outcome, error_type))

    metrics.record_knowledge_search_degraded = record

    async def ask(self: AgentService, *args: Any, **kwargs: Any) -> Any:
        degraded.clear()
        reply = await invoke(self, *args, **kwargs)
        if degraded:
            raise ProviderError(f"degraded search: {degraded[0]}")
        return reply

    async def retried(self: AgentService, *args: Any, **kwargs: Any) -> Any:
        for attempt in range(1, _ATTEMPTS):
            try:
                return await ask(self, *args, **kwargs)
            except AppError as exc:
                if exc.context.code not in _PROVIDER:
                    raise
            await asyncio.sleep(15 * attempt)
        return await ask(self, *args, **kwargs)

    AgentService.invoke = retried  # type: ignore[method-assign]


_SPANISH = frozenset("el la los las de que en un una es por se con para como del al".split())
_ENGLISH = frozenset("the of that in a an is by with for as to and are it".split())


def is_spanish(answer: str) -> bool:
    """Whether common Spanish words outnumber common English ones."""
    words = re.findall(r"\w+", answer.lower())
    return sum(w in _SPANISH for w in words) > 2 * sum(w in _ENGLISH for w in words)


async def _followed(trials: int, per_minute: int) -> dict[str, Any]:
    """How often a language and a length instruction are followed."""
    store, cases = _install(), CASES["followed"]
    maximum = cases["length"]["max_words"]
    checks = {
        "language": (cases["language"], is_spanish),
        "length": (cases["length"]["text"], lambda a: len(a.split()) <= maximum),
    }
    report: dict[str, Any] = {"model": get_settings().default_model}
    service = AgentService(get_settings())
    await service.startup()
    try:
        with evaluation.throttled_model_calls(RequestThrottle(per_minute)):
            for name, (text, holds) in checks.items():
                store.text, answers = text, []
                for question in cases["questions"] * trials:
                    try:
                        reply = await service.invoke(AgentRequest(message=question))
                    except AppError as exc:
                        answers.append({"question": question, "error": exc.context.code})
                        continue
                    assert isinstance(reply, AgentResponse)  # nosec B101
                    row = {"question": question, "answer": reply.answer}
                    answers.append({**row, "followed": holds(reply.answer)})
                graded = [a for a in answers if "followed" in a]
                followed = sum(bool(a["followed"]) for a in graded)
                report[name] = {"followed": followed, "graded": len(graded), "answers": answers}
    finally:
        await service.shutdown()
    return report


def main(argv: list[str]) -> None:
    if argv[:1] == ["eval"]:
        _eval(argv[1:])
    elif argv[:2] == ["followed", "--output"] and len(argv) == 3:
        report = asyncio.run(_followed(trials=2, per_minute=30))
        Path(argv[2]).write_text(json.dumps(report, indent=2) + "\n", "utf-8")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
