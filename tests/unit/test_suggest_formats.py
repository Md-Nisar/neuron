"""DG-02.27: what the format suggestion says of a column, and what it never says or reads."""

from __future__ import annotations

from typing import Any

import pytest
from scripts.suggest_formats import column_format, describe

from neuron_agent.data_gateway.semantic import _is_stored
from neuron_agent.data_gateway.validator import Column, Tag


@pytest.mark.parametrize(
    ("values", "said"),
    [
        (["2012-01-02", "2013-12-31"], "a date, YYYY-MM-DD"),
        (["5/31/18", "12/4/17"], "a date as text, M/D/YY, no leading zeros"),
        (["31/05/2018", "04/12/2017"], "a date as text, DD/MM/YYYY"),
        (["1/2/18", "3/4/18"], "a code: digits then / then digits then / then digits"),
        (["201201", "201312"], "a month, 6 digits, YYYYMM"),
        (["12", "1345", "7.5"], "text: a number"),
        (["1,995.00", "45.00"], "text: a number with commas in thousands"),
        (["$1,000.00", "$5.00"], "text: a dollar sign, then a number with commas"),
        (["01100170109835", "01100170109836"], "14 digits"),
        (["M", "F"], "1 capital letter"),
        (["air_force", "navy_seals"], "small letters, underscores between words"),
        (["LINCOLN PARK", "LOOP"], "capital letters"),
        (["S20-E11", "S1-E2"], "a code: capitals then digits then - then capitals then digits"),
        (
            ["SO - 0005951", "SO - 0000104"],
            "a code: capitals then a space then - then a space then digits",
        ),
        (["LOOP", "WARD 5"], ""),
        (["9-Oct-10", "19-Mar-11"], "a date as text, D-Mon-YY"),
        (["Los Angeles", "New York"], ""),
        (["only one"], ""),
        (["", ""], ""),
    ],
)
def test_a_shape_is_described_without_a_value(values: list[str], said: str) -> None:
    assert describe(values, text=True) == said
    assert not said or _is_stored(said)  # the model file accepts it


def test_a_repeating_list_is_told_from_a_sentence() -> None:
    lists = ["Drama,Comedy", "Comedy", "Drama", "Action,Drama", "Action,Comedy", "Action"]
    assert describe(lists, text=True) == "a list in one text, commas between items"
    assert describe(["Well, yes", "No, never", "Fine, then"], text=True) == ""


def test_a_number_column_is_described_only_when_it_holds_dates() -> None:
    assert describe(["20120131", "20131201"], text=False) == "a date, 8 digits, YYYYMMDD"
    assert describe(["12", "4555"], text=False) == ""


@pytest.mark.parametrize("tag", [Tag.PII, Tag.FREE_TEXT, None])
def test_a_personal_free_or_untagged_text_column_is_never_read(tag: Tag | None) -> None:
    unused: Any = None  # reading it would fail
    assert column_format(unused, "s.t", "c", Column("text", tag)) == ""
