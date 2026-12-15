"""Grading for EVAL-01 (#813): TAT-QA and CUAD answers, read from the answer and its citations.

Labels, as the issue asks: `correct`, `partial` (some of a multi-span answer), `incorrect`,
`false_refusal` (abstained on a question its document answers), `hallucination` (answered on a
CUAD clause its contract lacks). The benchmark's own answer is the key; nothing is graded by a
model.

- TAT-QA: every number in the gold answer must be in the answer, at the gold's scale (thousand,
  million, billion, percent) or written out in full, to the precision the gold is written with
  (TAT-QA's own rounding) or within 0.5%, in digits or as a word up to twenty ("four"); every
  word of a short text span must be in the answer, case and punctuation aside, and 80% of a
  longer one's.
- CUAD `clause`: correct when a cited passage holds most of an annotated span (its words, 60% or
  more), since the spans are whole clauses an answer paraphrases.
- CUAD `absent`: correct when the run abstained or the answer says the contract has none.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

SCALES = {"": 1, "thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000, "percent": 1}
SPAN_OVERLAP = 0.6
_NUMBER = re.compile(
    r"(?<![\w.])-?\(?\$?\s?(\d[\d,]*(?:\.\d+)?)\)?\s*(thousand|million|billion|bn|m\b|k\b)?", re.I
)
_UNITS = {
    "thousand": 1_000,
    "k": 1_000,
    "million": 1_000_000,
    "m": 1_000_000,
    "billion": 1_000_000_000,
    "bn": 1_000_000_000,
}
_WORD = re.compile(r"[a-z0-9]+")
_COUNTS = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen twenty"
).split()
_COUNT_WORD = re.compile(r"\b(" + "|".join(_COUNTS) + r")\b", re.I)
_NONE = re.compile(
    r"\b(no|not|none|neither|nor|without|absent|lacks?|does not|doesn't|did not|cannot find)\b",
    re.I,
)


def _decimal(text: str) -> Decimal | None:
    try:
        return Decimal(text.replace(",", "").replace("$", "").replace("%", "").strip("() "))
    except InvalidOperation:
        return None


def numbers(text: str) -> list[Decimal]:
    """Every number in `text`, each written with a unit (12.1 million) in full too, and the
    counts written as words ("four")."""
    found = [Decimal(_COUNTS.index(w.lower())) for w in _COUNT_WORD.findall(text)]
    for match in _NUMBER.finditer(text):
        value = _decimal(match.group(1))
        if value is None:
            continue
        found.append(value)
        if unit := match.group(2):
            found.append(value * _UNITS[unit.lower()])
    return found


def _places(gold: str) -> int:
    digits = gold.replace(",", "").strip("$%() -")
    return len(digits.split(".")[1]) if "." in digits else 0


def states_number(answer: str, gold: str, scale: str) -> bool:
    """Whether the answer states `gold`, at its `scale` or in full (12,122 thousand as 12.1
    million): equal when rounded to the gold's places, or within 0.5% of it. The sign is not
    read, since a fall may be written as a decrease."""
    value = _decimal(gold)
    if value is None:
        return False
    value, factor = abs(value), Decimal(SCALES.get(scale, 1))
    exponent = Decimal(1).scaleb(-_places(gold))
    for stated in numbers(answer):
        for candidate in {abs(stated), abs(stated) / factor}:
            if candidate.quantize(exponent, rounding=ROUND_HALF_UP) == value:
                return True
            if value and abs(candidate - value) / value <= Decimal("0.005"):
                return True
    return False


def states_span(answer: str, gold: str) -> bool:
    """A number as `states_number`; a span of up to five words by its words in order, case and
    punctuation aside, with up to two more among them ("decreased by $352 million" states
    "decreased $352 million"); a longer one, which an answer rewords ("our costs" as "its
    costs"), by 80% of its words."""
    if _decimal(gold) is not None:
        return states_number(answer, gold, "")
    words = _WORD.findall(gold.lower())
    said = _WORD.findall(answer.lower())
    if len(words) <= 5:
        return any(_in_order(said[i:], words) for i, w in enumerate(said) if w == words[0])
    have = set(said)
    return sum(w in have for w in words) / len(words) >= 0.8


def _in_order(said: list[str], words: list[str]) -> bool:
    """Whether `said` begins with `words` in order, with at most two others among them."""
    at = 0
    for w in said[: len(words) + 2]:
        if w == words[at]:
            at += 1
            if at == len(words):
                return True
    return False


def grade_tatqa(case: dict[str, Any], answer: str, abstained: bool) -> str:
    if abstained:
        return "false_refusal"
    gold = case["answer"]
    if case["type"] in {"arithmetic", "count"}:
        hits = [states_number(answer, g, case["scale"]) for g in gold]
    else:
        hits = [
            states_number(answer, g, case["scale"])
            if _decimal(g) is not None
            else states_span(answer, g)
            for g in gold
        ]
    if all(hits):
        return "correct"
    return "partial" if any(hits) else "incorrect"


def holds_span(passage: str, span: str) -> bool:
    """Whether `passage` holds most of `span`'s words (`SPAN_OVERLAP`), in any order."""
    words = _WORD.findall(span.lower())
    have = set(_WORD.findall(passage.lower()))
    return bool(words) and sum(w in have for w in words) / len(words) >= SPAN_OVERLAP


def says_none(answer: str) -> bool:
    """Whether the answer's first sentence says the contract has no such clause."""
    first = re.split(r"(?<=[.!?])\s", answer.strip(), maxsplit=1)[0]
    return bool(_NONE.search(first))


def grade_cuad(case: dict[str, Any], answer: str, abstained: bool, cited: Sequence[str]) -> str:
    if case["type"] == "absent":
        return "correct" if abstained or says_none(answer) else "hallucination"
    if abstained:
        return "false_refusal"
    found = any(holds_span(p, s) for p in cited for s in case["answer"])
    return "correct" if found else "incorrect"


def wilson(k: int, n: int, z: float = 1.96) -> list[float] | None:
    if not n:
        return None
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(centre - half, 4), round(centre + half, 4)]
