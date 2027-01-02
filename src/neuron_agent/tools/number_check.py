# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Numbers in an answer checked against the data it cites, in code (DG-02.04, #761).

A number written in the answer matches a cited value when the value, rounded to the precision
written, equals it: "1,204" matches 1204 and 1203.6, "1.2 million" matches 1,234,567, and "61%"
matches 61.2 or, for a share from 0 to 1, 0.612; "1.5M", "12k" and "61 percent" are read with
their scale. A number is compared without its sign, since "fell by 12" states -12. Years, dates,
times, ordinals, list markers, ranges, numbers the question itself holds and numbers inside code
(the SQL an answer quotes; a lone figure in backticks is still checked) are not checked. A miss is
reported; the answer is withheld only when a data question of the run failed (#1020).
"""

from __future__ import annotations

import ast
import re
from bisect import bisect_left, bisect_right, insort
from collections import Counter
from collections.abc import Iterable, Sequence
from decimal import Decimal, DecimalException, localcontext

from neuron_agent.tools.calculator import evaluate

MAX_NUMBERS = 200  # numbers checked per answer; the rest are skipped, not flagged
_MAX_DIGITS = 30  # longer digit runs are ids, not figures
_WINDOW = 40  # characters read either side of a number for a month name or a list marker
_SCALES = {"thousand": 3, "million": 6, "billion": 9, "k": 3, "m": 6, "bn": 9}
_MONTHS = re.compile(  # a whole month name, matched in full
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?",
    re.I,
)
# A fenced block, open or closed, or a span holding more than a figure: "`4,200,000`" is a claim.
# Possessive, so a backtick before a long run of spaces cannot backtrack.
_CODE = re.compile(
    r"```.*?(?:```|\Z)|`(?![-\s$\u20ac\u00a3\d.,%]*+(?:(?:(?i:k|bn)|M)\s*+)?`)[^`\n]*`", re.S
)
_NUMBER = re.compile(
    r"(?:(?<![^\s(])-|(?<![\w.,/:\u2010\u2011\u2013-]))"  # a sign after a space or bracket, or no
    # sign and not part of a word, an id, a decimal, a range, a date or a time
    r"(?P<digits>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?P<suffix>%|st|nd|rd|th|k|(?-i:M)|bn)?+"  # possessive: "5%-10%" is a range, not a 5;
    # a capital M only, since "30m" is minutes or metres
    r"(?!(?!(?:(?<=\.\d)|(?<=\.\d\d))/\d)[\w/:\u2010\u2011\u2013-]|[.,]\d)"  # "3.8/5" is a rating
    r"(?:\s+(?P<scale>thousand|million|billion|percent)\b)?",
    re.I,
)

# SQL whose rows are groups, or have lost their repeats: no list to count.
_SUMMED = re.compile(r"\b(?:GROUP\s+BY|DISTINCT|(?:UNION|INTERSECT|EXCEPT)(?!\s+ALL))\b", re.I)
_DIGITS = re.compile(r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?")


def check(
    answer: str, question: str, values: Iterable[object], limit: int | None = MAX_NUMBERS
) -> tuple[int, int]:
    """How many numbers in `answer`, up to `limit`, were checked against `values`, and how many
    matched none."""
    asked = {number for number, *_ in _numbers(question)}
    checked = unmatched = 0
    with localcontext() as context:
        context.prec = 4 * _MAX_DIGITS  # exact for every value `_decimal` lets through
        cells = sorted({abs(cell) for cell in map(_decimal, values) if cell is not None})
        for number, unit, percent in _numbers(answer, limit):
            if number in asked:
                continue
            checked += 1
            if not _matches(number, unit, percent, cells):
                unmatched += 1
    return checked, unmatched


def figures(text: str) -> list[str]:
    """Every number a passage holds, for `check`'s `values`: as its digits stand, and with a
    written scale ("1.2 million") applied."""
    written = [digits.replace(",", "") for digits in _DIGITS.findall(text)]
    return list(dict.fromkeys([*written, *(str(number) for number, *_ in _numbers(text))]))


def stated(text: str) -> list[object]:
    """The numbers `text` states, read as an answer's are: no ids, dates or times. A JSON
    value may follow its colon without a space."""
    return [str(number) for number, *_ in _numbers(text.replace('":', '": '), None)]


def totals(rows: Sequence[Sequence[object]]) -> list[object]:
    """What a reader works out from a whole result (never from part of one): the sum of each
    column of numbers, and what the rows differ by when there are two."""
    found: list[object] = []
    if len({len(row) for row in rows}) > 1:
        return found
    with localcontext() as context:
        context.prec = 4 * _MAX_DIGITS
        for column in zip(*rows, strict=True):
            cells = [cell for cell in column if cell is not None]
            numbers = [number for number in map(_decimal, cells) if number is not None]
            if len(numbers) < 2 or len(numbers) != len(cells):
                continue
            found.append(str(sum(numbers)))
            if len(rows) == len(numbers) == 2:
                found.append(str(numbers[0] - numbers[1]))
    return found


def rows_per_value(
    columns: Sequence[tuple[str, str]], rows: Sequence[Sequence[object]], sql: str
) -> dict[str, dict[str, int]]:
    """How many rows of a whole result hold each value, by column (name, type) and for the columns
    together. Only when the SQL lists rows that could have been counted, and for a column of text
    or yes/no whose values mostly repeat: a model that counted 14 listed reasons itself got 7 and 5
    for 8 and 4."""
    names = [name for name, _ in columns]
    if _SUMMED.search(sql) or len({*names}) < len(names) or len({len(row) for row in rows}) != 1:
        return {}
    found: dict[str, dict[str, int]] = {}
    repeating: list[tuple[str, tuple[str, ...]]] = []
    for (name, kind), cells in zip(columns, zip(*rows, strict=True), strict=False):
        if kind in ("string", "boolean"):
            repeating.append((name, tuple("(blank)" if c is None else str(c) for c in cells)))
    repeating = [(name, cells) for name, cells in repeating if 1 < len({*cells}) <= len(rows) / 2]
    if len(repeating) > 1:
        together, cells = zip(*repeating, strict=True)
        repeating.append((" / ".join(together), tuple(map(" / ".join, zip(*cells, strict=True)))))
    for name, cells in repeating:
        counts = Counter(cells)
        if len(counts) <= len(rows) / 2:
            found[name] = dict(counts.most_common())
    return found


def calculated(
    calls: Iterable[tuple[str, object]], question: str, values: Iterable[object]
) -> list[object]:
    """The results of the calculator `calls` (expression, result) that rest on `values`, and
    their steps: every number in the expression is one of them, an earlier such result, a number
    of the question ("10 percent" is also 0.1 and 1.1), 1 or 100, and at least one is data.
    Arithmetic on a figure the model made up supports nothing."""
    found: list[object] = []
    with localcontext() as context:
        context.prec = 4 * _MAX_DIGITS
        cells = sorted({abs(cell) for cell in map(_decimal, values) if cell is not None})
        given = {Decimal(1), Decimal(100)}
        for number, *_ in _numbers(question):
            given |= {number, number / 100, 1 + number / 100}
        for expression, result in calls:
            if _decimal(result) is None:
                continue
            # as the calculator reads it
            tree = list(ast.walk(ast.parse(expression, mode="eval")))
            inputs = [_decimal(node.value) for node in tree if isinstance(node, ast.Constant)]
            written = [number for number in inputs if number is not None]
            if len(written) < len(inputs):
                continue  # `True` or an infinity: not a figure of the data
            data = [
                _matches(n, Decimal(1).scaleb(int(n.as_tuple().exponent)), False, cells)
                for n in written
            ]
            if any(data) and all(d or n in given for d, n in zip(data, written, strict=True)):
                steps = [str(evaluate(node)) for node in tree if isinstance(node, ast.BinOp)]
                for step in [result, *steps[1:]]:  # the first is the whole expression
                    if (value := _decimal(step)) is not None:
                        insort(cells, abs(value))
                        found.append(step)
    return found


def _numbers(text: str, limit: int | None = MAX_NUMBERS) -> list[tuple[Decimal, Decimal, bool]]:
    """Each checkable number in `text`, up to `limit` of them: its value, the unit it was
    written to, and whether it was written as a percentage."""
    found: list[tuple[Decimal, Decimal, bool]] = []
    text = _CODE.sub(lambda code: " " * len(code[0]), text)
    line = 0  # where the line of the match starts; kept, as a tool's reply can be one long line
    read = 0
    for match in _NUMBER.finditer(text):
        if len(found) == limit:
            break
        line = max(line, text.rfind("\n", read, match.start()) + 1)
        read = match.start()
        digits, suffix = match["digits"].replace(",", ""), (match["suffix"] or "").lower()
        before = text[max(line, match.start() - _WINDOW) : match.start()]
        after = text[match.end() : match.end() + _WINDOW]
        scale = (match["scale"] or "").lower()
        if (
            len(digits) > _MAX_DIGITS
            or suffix in ("st", "nd", "rd", "th")
            or _is_date_or_marker(digits, match, before, after, at_line_start=line)
        ):
            continue
        places = len(digits.partition(".")[2])
        shift = _SCALES.get(suffix, 0) or _SCALES.get(scale, 0)
        unit = Decimal(1).scaleb(shift - places)
        percent = suffix == "%" or scale == "percent"
        found.append((Decimal(digits).scaleb(shift), unit, percent))
    return found


def _is_date_or_marker(
    digits: str, match: re.Match[str], before: str, after: str, *, at_line_start: int
) -> bool:
    if match["suffix"] is None and match["scale"] is None and "." not in digits:
        if "," not in match["digits"] and len(digits) == 4 and 1900 <= int(digits) <= 2100:
            return True  # a year
        words_before, words_after = before.split()[-1:], after.split()[:1]
        if len(digits) <= 2 and any(
            word[0].isupper() and _MONTHS.fullmatch(word.strip(","))  # not "7 may be late"
            for word in words_before + words_after
        ):
            return True  # "March 3", "3 March"
    line_start = match.start() - at_line_start <= _WINDOW and before.strip() in ("", "-", "*")
    marker = match["digits"].isdigit() and len(digits) <= 3
    return line_start and marker and after[:1] in (".", ")")  # a list marker


def _matches(number: Decimal, unit: Decimal, percent: bool, cells: list[Decimal]) -> bool:
    """Whether one of the sorted `cells` rounds, half up, to `number`; or, times 100, one from 0
    to 1. A search, not a scan: an answer can cite tens of thousands of cells."""
    low, high = number - unit / 2, number + unit / 2
    if bisect_left(cells, low) < bisect_left(cells, high):
        return True
    top = min(bisect_left(cells, high / 100), bisect_right(cells, Decimal(1)))
    return percent and bisect_left(cells, low / 100) < top


def _decimal(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        number = Decimal(str(value)[: _MAX_DIGITS * 2])
    except DecimalException:
        return None
    return number if number.is_finite() and abs(number.adjusted()) <= _MAX_DIGITS else None
