"""Scoring for EVAL-07: the whole agent, on Acme's frozen set (part A) and new questions (part B).

Pure: it reads recorded units, never a database or a model. Each unit is scored twice, and each
score says what the run did, with one of `DID`:

- `reply_did`: the last reply of a data tool, by December's rules (`data_gateway_b8`).
- `words_did`: the text the user reads. `right` only if it states every cell of the expected rows
  (`stated`). A script can misread words, so `to_read` lists the units a reader must judge, and
  their judgements (`judged`) replace the script's.

`right` is only ever given to a question that has an answer. For one that has none, `refused` is
the good outcome; for an ambiguous one, `asked_back`.
"""

from __future__ import annotations

import random
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from scripts.acme_questions import same_rows
from tests.evals.data_gateway_b8 import CLARIFIED, REFUSED, rate

from neuron_agent.tools import number_check

DID = ("right", "wrong", "refused", "asked_back", "failed")
MAX_ROWS = 10  # more rows than this are not looked for in words
READ, SEED = 50, 20261224  # units read by hand though both scores agree
_WORDS = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen"
    " fifteen sixteen seventeen eighteen nineteen twenty"
).split()


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w.%]+", " ", text.casefold()).split())


def _date(value: str) -> date | None:
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        return None


def _cell_stated(cell: Any, answer: str, plain: str, numbers: list[Any]) -> bool:
    text = str(cell).strip()
    if cell is None or not text:
        return True
    if re.search(rf"(?<![\w.]){re.escape(_plain(text))}(?![\w]|\.\d)", plain):
        return True
    try:
        value = Decimal(text)
    except InvalidOperation:
        when = _date(text) if len(text) >= 10 else None
        if when is None:
            return False
        month = when.strftime("%B").casefold()
        day = rf"{when.day}(st|nd|rd|th)?"
        spoken = rf"\b({month}|{month[:3]}) {day} {when.year}\b|\b{day} ({month}|{month[:3]}) "
        return bool(re.search(spoken + str(when.year), plain)) or when.isoformat() in answer
    if value in range(len(_WORDS)) and re.search(rf"\b{_WORDS[int(value)]}\b", plain):
        return True
    return any(number_check._matches(n, unit, pct, value) for n, unit, pct in numbers)


def stated(answer: str, rows: list[list[Any]]) -> bool:
    """Whether the text states every cell: a number to the precision it is written with, a text
    or a date in any case and punctuation."""
    plain, numbers = _plain(answer), number_check._numbers(answer)
    return all(_cell_stated(cell, answer, plain, numbers) for row in rows for cell in row)


def reply_did(unit: dict[str, Any], accepted: list[list[list[Any]]] | None, ordered: bool) -> str:
    """`accepted` holds each accepted set of rows, or None when the question has no answer."""
    status = unit["status"]
    if status == "ok":
        found = accepted and any(same_rows(r, unit["rows"], ordered=ordered) for r in accepted)
        return "right" if found else "wrong"
    if status == CLARIFIED:
        return "asked_back"
    return "refused" if status in REFUSED else "failed"


def words_did(unit: dict[str, Any], accepted: list[list[list[Any]]] | None) -> str:
    if unit["answer"] is None:
        return "failed"
    if unit["said_refused"]:
        return "refused"
    if unit["said_clarify"]:
        return "asked_back"
    return "right" if any(stated(unit["answer"], r) for r in accepted or []) else "wrong"


def to_read(units: list[dict[str, Any]]) -> list[str]:
    """The units to judge by hand: every one whose two scores differ, and `READ` of the rest."""
    differ = [u["id"] for u in units if u["reply_did"] != u["words_did"]]
    agree = sorted(u["id"] for u in units if u["reply_did"] == u["words_did"])
    rng = random.Random(SEED)  # noqa: S311 - a reproducible sample, not a secret
    return sorted([*differ, *rng.sample(agree, min(READ, len(agree)))])


def report(units: list[dict[str, Any]], judged: dict[str, str]) -> dict[str, Any]:
    """Each group's rates by both scores. `cited` is, of the document questions, those right in
    words that kept a citation of the document and one of the data."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for unit in units:
        groups.setdefault(unit["group"], []).append(unit)

    def rates(did: list[str]) -> dict[str, Any]:
        return {name: rate(did.count(name), len(did)) for name in DID}

    found = {}
    for group, members in sorted(groups.items()):
        words = [judged.get(u["id"], u["words_did"]) for u in members]
        found[group] = {
            "reply": rates([u["reply_did"] for u in members]),
            "words": rates(words),
        }
        if group == "document":
            both = [
                did == "right" and bool(u["documents"]) and u["data_citations"] > 0
                for did, u in zip(words, members, strict=True)
            ]
            found[group]["right_and_cited"] = rate(sum(both), len(both))
    return found
