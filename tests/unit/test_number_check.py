"""Numbers in an answer checked against cited data (DG-02.04, #761), without a model."""

from __future__ import annotations

import pytest

from neuron_agent.tools.number_check import check


@pytest.mark.parametrize(
    ("answer", "values", "expected"),
    [
        ("There were 1,204 complaints.", [1204], (1, 0)),  # AC: thousands separators
        ("61% were resolved.", [0.612], (1, 0)),  # AC: a share from 0 to 1
        ("71% were resolved.", [0.612], (1, 1)),  # AC: not in the data
        ("61.2% were resolved.", [0.612], (1, 0)),
        ("61% were resolved.", [61.2], (1, 0)),  # a cell already in percent
        ("About 1,204 complaints.", [1203.6], (1, 0)),  # rounded to the precision written
        ("About 1,204 complaints.", [1203.4], (1, 1)),
        ("Revenue was 1.2 million.", [1_234_567], (1, 0)),
        ("Revenue was 1.3 million.", [1_234_567], (1, 1)),
        ("It fell by 12.", [-12], (1, 0)),
        ("It held 12 rows.", ["12"], (1, 0)),  # a numeric cell sent as text
        ("It held 12 rows.", ["East", True, None], (1, 1)),  # no numeric cell
        ("East had 40 and West 7.", [40, 7], (2, 0)),
        ("East had 40 and West 8.", [40, 7], (2, 1)),
        ("No figures here.", [3], (0, 0)),
    ],
)
def test_a_number_matches_a_cited_value_at_the_precision_written(
    answer: str, values: list[object], expected: tuple[int, int]
) -> None:
    assert check(answer, "How many?", values) == expected


@pytest.mark.parametrize(
    "answer",
    [
        "In 2025 there were 3.",  # a year
        "On 2025-03-04 there were 3.",  # an ISO date
        "On 3/4/2025 there were 3.",
        "On 2025\u201103\u201104 there were 3.",  # written with no-break hyphens
        "On March 4 there were 3.",
        "On 4 March, there were 3.",
        "At 10:30 there were 3.",  # a time
        "East came 2nd with 3.",  # an ordinal
        "1. East: 3\n2) West",  # list markers
        "In Q4 there were 3.",  # part of a word
        "There were 3, from `... LIMIT 21`.",  # inline code is not a claim
        "There were 3.\n```sql\nSELECT 1 LIMIT 20\n```",  # nor is a fenced block
        "There were 3.\n```sql\nSELECT 1 LIMIT 20",  # even one left open
    ],
)
def test_years_dates_times_ordinals_and_markers_are_not_checked(answer: str) -> None:
    assert check(answer, "How many?", [3]) == (1, 0)  # only the count itself


def test_a_number_the_question_holds_is_not_checked() -> None:
    assert check("The top 5 regions had 40 complaints.", "Top 5 regions?", [40]) == (1, 0)


@pytest.mark.parametrize("cell", ["1e999999999", "9" * 5000, float("inf"), "NaN"])
def test_a_cell_too_large_to_compare_matches_nothing_and_raises_nothing(cell: object) -> None:
    assert check("There were 3.", "", [cell, 3]) == (1, 0)


def test_a_long_answer_is_checked_in_bounded_time() -> None:
    answer = "x " * 200_000 + " ".join(["7"] * 5_000) + " " + "1" * 10_000
    checked, unmatched = check(answer, "", [7])
    assert (checked, unmatched) == (200, 0)  # capped; the 10,000-digit run is not a figure
