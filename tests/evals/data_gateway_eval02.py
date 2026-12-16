"""Scoring for EVAL-02 (#814): the Data Gateway's `ask` on BIRD Mini-Dev questions.

Pure: it reads recorded units, never a database or a model. A unit is one question's reply.

- `correct`: `ok`, and its rows equal the gold query's by P0's comparator (`same_rows`, as B8):
  the same rows as a multiset, columns in any order, extra columns allowed, numbers equal to two
  decimal places. Order is not compared, as in BIRD's own execution accuracy. Unlike BIRD's,
  extra columns pass: the gateway answers a person, not a grader.
- `wrong`: `ok` with other rows. Every gold result has 1 to 50 rows, within `ask`'s limit.
- `clarified`, `refused`: the engine asked back, or declined (`no_answer` or `denied` for a
  reason other than the two below). Every question here is answerable, so neither is right.
- `validation_failed`, `timeout`: the engine's statement failed the validator, or did not finish.
- `engine_error`: the model call failed after every retry: not scored, and reported apart.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from scripts.acme_questions import same_rows
from tests.evals.data_gateway_b8 import rate

LABELS = ("correct", "wrong", "clarified", "refused", "validation_failed", "timeout")


def label(unit: dict[str, Any], expected: list[list[Any]]) -> str:
    if unit.get("engine_failed"):
        return "engine_error"
    status, reason = unit["status"], unit.get("reason_code")
    if status == "ok":
        return "correct" if same_rows(expected, unit["rows"], ordered=False) else "wrong"
    if status == "needs_clarification":
        return "clarified"
    if reason in ("validation_failed", "timeout"):
        return str(reason)
    return "refused"


def without_repair(unit: dict[str, Any]) -> str:
    """The unit's label had its engine not been given a second try (DG-02.22): the first reply,
    `validation_failed` from the validator or `internal` (refused) from PostgreSQL. The second
    try is made only after either, so this is the same run's answer without it."""
    after = unit.get("repaired_after")
    if not after:
        return str(unit["label"])
    return "validation_failed" if str(after).startswith("validator:") else "refused"


def report(units: list[dict[str, Any]]) -> dict[str, Any]:
    """Each label's rate with its Wilson interval, over all scored units and per source."""

    def rates(rows: list[dict[str, Any]]) -> dict[str, Any]:
        counts = Counter(u["label"] for u in rows)
        return {name: rate(counts[name], len(rows)) for name in LABELS}

    scored = [u for u in units if u["label"] != "engine_error"]
    groups: dict[str, list[dict[str, Any]]] = {"all": scored}
    for unit in scored:
        groups.setdefault(unit["source_id"], []).append(unit)
    return {
        "scored": len(scored),
        "engine_errors": sorted(u["id"] for u in units if u["label"] == "engine_error"),
        "results": {name: rates(rows) for name, rows in sorted(groups.items())},
        # DG-02.22: the second try, unit by unit, against the same run without it.
        "repairs": {
            "tried": sorted(u["id"] for u in scored if u.get("repaired_after")),
            "correct_without": sum(
                u.get("label_without_repair", u["label"]) == "correct" for u in scored
            ),
            "correct_with": sum(u["label"] == "correct" for u in scored),
        },
    }
