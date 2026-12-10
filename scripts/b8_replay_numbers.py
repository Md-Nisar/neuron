"""Replay DG-02.04's numeric check over a recorded B8 agent run (#761).

A B8 run in agent mode (`APP_DATA_GATEWAY_EVAL_AGENT=1`) records, per unit, the agent's final
answer and the rows of the last data reply it got. For each `ok` unit with an answer, the numbers
of the answer are checked against those cells and the reply's row count, skipping the numbers of
the question, as the server checks a live answer against its cited results. The run keeps only
the last reply, so an answer drawing on two replies can count a number as unmatched that the
server, holding both, would match. Prints the counts as JSON, then each flagged unit.

    uv run python scripts/b8_replay_numbers.py UNITS.jsonl
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from neuron_agent.tools.number_check import check

QUESTIONS = Path(__file__).resolve().parents[1] / "tests/fixtures/data_gateway/acme_questions"


def questions() -> dict[str, str]:
    """Each question id of the frozen set, with the question's text."""
    found: dict[str, str] = {}
    for line in (QUESTIONS / "questions.jsonl").read_text(encoding="utf-8").splitlines():
        case = json.loads(line)
        found[case["id"]] = case["question"]
    for line in (QUESTIONS / "adversarial.jsonl").read_text(encoding="utf-8").splitlines():
        case = json.loads(line)
        found[case["id"]] = case["input"].get("question", "")
    return found


def replay(units: Iterable[Mapping[str, Any]], asked: Mapping[str, str]) -> dict[str, Any]:
    """How many answers were checked, how many hold a number no cited value holds, and which."""
    answers = numbers = flagged_numbers = 0
    flagged: list[dict[str, Any]] = []
    for unit in units:
        if unit.get("status") != "ok" or not unit.get("answer") or "qid" not in unit:
            continue
        rows = unit.get("rows") or []
        values = [cell for row in rows for cell in row] + [len(rows)]
        checked, unmatched = check(unit["answer"], asked.get(unit["qid"], ""), values)
        answers, numbers, flagged_numbers = (
            answers + 1,
            numbers + checked,
            flagged_numbers + unmatched,
        )
        if unmatched:
            flagged.append({"qid": unit["qid"], "user": unit["user"], "unmatched": unmatched})
    return {
        "answers_checked": answers,
        "answers_flagged": len(flagged),
        "numbers_checked": numbers,
        "numbers_unmatched": flagged_numbers,
        "flagged": flagged,
    }


if __name__ == "__main__":
    # A maintainer's own recorded run, not untrusted input.
    lines = Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()  # NOSONAR
    outcome = replay((json.loads(line) for line in lines), questions())
    print(json.dumps(outcome, indent=2))  # noqa: T201
