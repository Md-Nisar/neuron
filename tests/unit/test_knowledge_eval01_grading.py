"""EVAL-01's grading (#813): what counts as a right answer to a TAT-QA or CUAD case."""

from __future__ import annotations

from typing import Any

import pytest
from tests.evals.knowledge_eval01 import (
    grade_cuad,
    grade_tatqa,
    holds_span,
    says_none,
    states_number,
    wilson,
)


def _tatqa(kind: str, answer: list[str], scale: str = "") -> dict[str, Any]:
    return {"type": kind, "answer": answer, "scale": scale}


@pytest.mark.parametrize(
    ("answer", "gold", "scale", "expected"),
    [
        ("The average discount rate was 2.7%.", "2.7", "percent", True),
        ("about 2.72 percent", "2.7", "percent", True),  # more precise, same when rounded
        ("2.8%", "2.7", "percent", False),
        ("12,122 thousand shares", "12122", "thousand", True),
        ("12.1 million shares", "12122", "thousand", True),  # in full, within 0.5%
        ("12,122,000 shares", "12122", "thousand", True),
        ("11.5 million shares", "12122", "thousand", False),
        ("a decrease of $4.6 million", "-4.6", "million", True),  # the sign is not read
        ("In 1 year", "1", "", True),
        ("no figure here", "1", "", False),
        ("$1,452.4", "1452.4", "", True),
        ("The company uses four assumptions.", "4", "", True),  # a count as a word
        ("One quarter had a low below $2.00.", "1", "", True),
        ("someone said so", "1", "", False),  # not a word within a word
    ],
)
def test_a_number_is_stated_at_its_scale_or_in_full(
    answer: str, gold: str, scale: str, expected: bool
) -> None:
    assert states_number(answer, gold, scale) is expected


def test_a_tatqa_answer_is_graded_by_its_spans_and_numbers() -> None:
    multi = _tatqa("multi-span", ["$2.41", "$2.70", "$12.30"])
    assert grade_tatqa(multi, "They were $2.41, $2.70 and $12.30.", False) == "correct"
    assert grade_tatqa(multi, "They were $2.41 and $2.70.", False) == "partial"
    assert grade_tatqa(multi, "I could not find it.", True) == "false_refusal"
    span = _tatqa("span", ["our allowable incurred costs plus a profit"])
    assert grade_tatqa(span, "Its allowable incurred costs, plus a profit.", False) == "correct"
    assert grade_tatqa(span, "A fixed fee agreed in advance.", False) == "incorrect"
    short = _tatqa("span", ["fixed-price contracts"])
    assert grade_tatqa(short, "Mostly fixed price contracts.", False) == "correct"
    assert grade_tatqa(short, "Mostly fixed contracts at a price.", False) == "incorrect"
    change = _tatqa("span", ["decreased $352 million"])
    assert grade_tatqa(change, "It decreased by $352 million.", False) == "correct"
    assert grade_tatqa(change, "It decreased, then rose by $352 million.", False) == "incorrect"
    assert grade_tatqa(_tatqa("count", ["1"]), "Only in 2019, so 2 years.", False) == "incorrect"


_CLAUSE = "This Agreement shall be governed by the internal laws of the State of New York."


def test_a_cuad_clause_is_found_in_a_cited_passage() -> None:
    case = {"type": "clause", "answer": [_CLAUSE]}
    passage = (
        "12. GOVERNING LAW. This Agreement shall be governed by the laws of the State of New"
        " York, without regard to conflicts."
    )
    assert holds_span(passage, _CLAUSE)
    assert grade_cuad(case, "New York law.", False, [passage]) == "correct"
    assert grade_cuad(case, "New York law.", False, ["The term is five years."]) == "incorrect"
    assert grade_cuad(case, "Not in the documents.", True, []) == "false_refusal"


def test_an_absent_cuad_clause_needs_a_no() -> None:
    case = {"type": "absent", "answer": []}
    assert says_none("No. The contract has no non-compete clause.")
    assert grade_cuad(case, "The contract does not include one.", False, []) == "correct"
    assert grade_cuad(case, "anything", True, []) == "correct"  # abstained
    answer = "Yes: section 7 bars the distributor from competing for two years."
    assert grade_cuad(case, answer, False, []) == "hallucination"


def test_the_interval_is_wilsons() -> None:
    assert wilson(0, 0) is None
    assert wilson(7, 12) == [0.3195, 0.8067]  # as the combined eval's report
