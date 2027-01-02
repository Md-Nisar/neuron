"""Numbers in an answer checked against cited data (DG-02.04, #761), without a model."""

from __future__ import annotations

import time

import pytest

from neuron_agent.tools.number_check import (
    calculated,
    check,
    figures,
    rows_per_value,
    stated,
    totals,
)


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


@pytest.mark.parametrize(
    ("answer", "values", "expected"),
    [
        ("We had 1,950 orders.", [1200], (1, 1)),  # a count, not a year
        ("There are 42 markets.", [7], (1, 1)),  # a word starting like a month
        ("Revenue decreased 300 units.", [7], (1, 1)),
        ("In March 48,000 units shipped.", [7], (1, 1)),  # no day of the month
        ("Growth was -12.5% this year.", [3.0], (1, 1)),  # a negative number
        ("Growth was -12.5% this year.", [-12.5], (1, 0)),
        ("Revenue was `4,200,000`.", [7], (1, 1)),  # a figure in backticks is still a figure
        ("Between 5%-10% of cases.", [0.05, 0.10], (0, 0)),  # a range is not checked
        ("Revenue was 1.5M.", [1_480_000], (1, 0)),  # short scales
        ("Revenue was 1.5M.", [7], (1, 1)),
        ("About 12k complaints.", [12_400], (1, 0)),
        ("About 61 percent were resolved.", [0.612], (1, 0)),
        ("Total complaints:\n1,204.", [7], (1, 1)),  # a figure, not a list marker
        ("Between 5\u201310% of users.", [7.3], (0, 0)),  # an en-dash range
        ("The query took 30m.", [7], (0, 0)),  # minutes or metres, not millions
        ("There were `12k` rows.", [12_000], (1, 0)),  # a lone figure with its scale
        ("There were `12K` rows.", [12_000], (1, 0)),
        ("Total 42\u2014a record.", [7], (1, 1)),  # an em dash is punctuation, not a range
    ],
)
def test_figures_once_skipped_are_checked(
    answer: str, values: list[object], expected: tuple[int, int]
) -> None:
    assert check(answer, "How many?", values) == expected


def test_an_open_backtick_before_a_long_run_of_spaces_is_checked_in_bounded_time() -> None:
    answer = "There were 3. `" + " " * 200_000 + "x"
    started = time.perf_counter()
    assert check(answer, "", [3]) == (1, 0)
    assert time.perf_counter() - started < 2  # quadratic backtracking took about 30 s


def test_a_passages_figures_are_read_as_written_and_with_their_scale() -> None:
    text = "| EMP7 | 2026-11-01 | 1,200.50 | 12,34,567 |\nRevenue was 1.2 million."
    found = figures(text)
    assert {"1200.50", "1234567", "2026"} <= set(found)
    assert check("It was 1.2 million, not 1,200.50.", "", found) == (2, 0)
    assert figures("no numbers") == []


def test_an_answer_that_cites_very_many_cells_is_checked_quickly() -> None:
    """A run can cite ten spreadsheet results; the check runs on the event loop."""
    answer = " ".join(f"{n}.5%" for n in range(10_000_000, 10_000_200))
    started = time.process_time()
    assert check(answer, "", range(50_000)) == (200, 200)
    assert time.process_time() - started < 1


@pytest.mark.parametrize(
    ("written", "cell", "matches"),
    [
        ("61%", 0.605, True),
        ("61%", 0.6049, False),
        ("61%", 0.615, False),
        ("100%", 1, True),
        ("100%", 1.001, False),  # over 1 it is not a share
        ("1.2 million", 1_150_000, True),
        ("1.2 million", 1_250_000, False),
        ("12", -12.4, True),
    ],
)
def test_a_value_matches_when_it_rounds_half_up_to_the_number(
    written: str, cell: float, matches: bool
) -> None:
    assert check(f"It was {written} then.", "", [cell]) == (1, 0 if matches else 1)


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([["High", 2], ["Medium", 1]], ["3", "1"]),  # the sum, and what two rows differ by
        ([["A", 2, "1.5"], ["B", 1, "2"], ["C", 4, None]], ["7", "3.5"]),  # two rows only
        ([[34]], []),  # one row is its own total
        ([["2026-10", True], ["2026-11", False]], []),  # not numbers
        ([[1], ["n/a"]], []),
        ([[1, 2], [3]], []),  # not a table
        ([], []),
    ],
)
def test_a_whole_results_totals_are_worked_out(
    rows: list[list[object]], expected: list[str]
) -> None:
    assert totals(rows) == expected


NAME, REASON = ("name", "string"), ("reason", "string")
LEFT = [["Sales", "Pay"], ["Sales", "Pay"], ["Sales", None], ["HR", "Pay"], ["HR", None]]


def test_the_rows_of_a_list_are_counted_by_value_and_by_the_values_together() -> None:
    rows = [*LEFT, ["HR", "Pay"]] * 2
    assert rows_per_value([NAME, REASON], rows, "SELECT d.name, r.reason FROM r") == {
        "name": {"Sales": 6, "HR": 6},
        "reason": {"Pay": 8, "(blank)": 4},
        "name / reason": {
            "Sales / Pay": 4,
            "HR / Pay": 4,
            "Sales / (blank)": 2,
            "HR / (blank)": 2,
        },
    }


@pytest.mark.parametrize(
    ("columns", "rows", "sql"),
    [
        # Already counted: "Sales" on two rows is not two people.
        ([NAME, REASON], LEFT[:4], "SELECT name, reason, COUNT(*) FROM r GROUP BY name, reason"),
        ([NAME], [["a"], ["a"], ["b"], ["b"]], "SELECT DISTINCT name, reason FROM r"),
        ([NAME], [["a"], ["b"], ["c"]], "SELECT name FROM r"),  # every value once
        ([NAME], [["a"], ["a"]], "SELECT name FROM r"),  # the row count says it
        ([("age", "number")], [[1], [1], [2], [2]], "SELECT age FROM r"),
        ([NAME], [], "SELECT name FROM r"),
        ([NAME], [["a"], ["a", "x"], ["b"], ["b"]], "SELECT name FROM r"),
        ([NAME], [["a"], ["a"], ["b"], ["b"]], "SELECT name FROM r UNION SELECT name FROM s"),
        ([NAME, NAME], [["a", "x"], ["a", "x"], ["b", "y"], ["b", "y"]], "SELECT name FROM r"),
    ],
)
def test_rows_that_are_no_list_to_count_are_not_counted(
    columns: list[tuple[str, str]], rows: list[list[object]], sql: str
) -> None:
    assert rows_per_value(columns, rows, sql) == {}


@pytest.mark.parametrize(
    ("expression", "result", "question", "supported"),
    [
        ("1298 + 216", "1514", "", True),
        ("(1298 - 216) / 216 * 100", "500.9259", "", True),
        ("1298 * 0.10", "129.8", "What would a 10 percent raise cost?", True),
        ("1298 * 1.1", "1427.8", "What would a 10 percent raise cost?", True),
        ("1298 * 0.10", "129.8", "What would a raise cost?", False),  # a rate from nowhere
        ("4 + 4", "8", "", False),  # arithmetic on made-up figures supports nothing
        ("100 + 1", "101", "", False),  # nor does arithmetic without any data
        ("10 + 1", "11", "In 10 months?", False),
        ("1298 + 216", "invalid arithmetic expression", "", False),
        ("1298 * 1_100", "1427800", "", False),  # one number, not 1 and 100
        ("1298 * 1e1", "12980.0", "", False),
        ("1298 * True", "1298", "", False),
        ("1298 / 1e999", "0.0", "", False),
    ],
)
def test_a_calculation_counts_only_when_its_inputs_are_data(
    expression: str, result: str, question: str, supported: bool
) -> None:
    found = calculated([(expression, result)], question, [1298, 216])
    assert check(f"It is {result}.", "", found)[1] == 0 if supported else found == []


def test_a_calculation_can_use_an_earlier_one() -> None:
    calls = [("1298 - 216", "1082"), ("1082 / 216 * 100", "500.9259")]
    assert calculated(calls, "", [1298, 216])[:2] == ["1082", "500.9259"]
    assert calculated(calls[1:], "", [1298, 216]) == []


def test_a_step_inside_a_calculation_counts_too() -> None:
    """ "Up 1,082, or 501%": the difference was worked out on the way to the percentage."""
    steps = calculated([("(1298 - 216) / 216 * 100", "500.9259")], "", [1298, 216])
    assert check("Up 1,082, or 501%.", "", steps) == (2, 0)
    assert calculated([("(1298 - 9) / 216", "5.97")], "", [1298, 216]) == []


@pytest.mark.parametrize(
    ("answer", "counts"),
    [("Rated 3.8/5.", (1, 1)), ("Rated 2.0/5.", (1, 0)), ("Paid on 10/07.", (0, 0))],
)
def test_a_rating_out_of_a_scale_is_checked(answer: str, counts: tuple[int, int]) -> None:
    assert check(answer, "", [2.0]) == counts


def test_a_long_line_of_numbers_is_read_quickly() -> None:
    """A tool's reply can be one line of 256 KB; the check runs on the event loop."""
    text = "12 " * 85_000
    started = time.process_time()
    assert len(stated(text)) == 85_000
    assert time.process_time() - started < 3
    assert check("Totals:\n1. It was 5\n2. It was 6", "", [5]) == (2, 1)
