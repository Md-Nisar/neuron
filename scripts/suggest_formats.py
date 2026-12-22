"""Suggest how each column of a Data Gateway source is written (DG-02.27), for its owner to review.

EVAL-05 was built with it. The gateway does not read `formats`: that was not adopted, and its
code is in commit 43c3974 (`docs/releases/eval-05/dg-02.27-record.md`).

    uv run python scripts/suggest_formats.py SOURCES.json SOURCE_ID   # needs SUGGEST_FORMATS_DSN

Prints a `formats` map for the `neuron` extension of the source's semantic model, by certified
field. A format says only a shape ("14 digits"), never a value. Columns tagged `pii` or
`free_text`, and text columns with no tag, are never read. Nothing is written: the owner checks
the text, since a shape can be wrong for a value not yet stored, and adds it to the model.
"""

from __future__ import annotations

import argparse
import os
import re
from collections.abc import Sequence
from pathlib import Path

import psycopg
import yaml  # type: ignore[import-untyped]
from psycopg import sql

from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.sources import load_sources
from neuron_agent.data_gateway.validator import Column, Tag, readable

SAMPLE = 5000  # distinct values read per column
SHARE = 0.98  # of the values must have the shape: real columns hold a few odd ones
_YEAR = r"(?:1[5-9]|20)\d\d"
_MONTH = r"(?:0[1-9]|1[0-2])"
_DAY = r"(?:0[1-9]|[12]\d|3[01])"
_TIME = r"\d{1,2}:\d\d:\d\d"
_LOOSE = r"\d{1,2}/\d{1,2}/"
_SHAPES = [  # the first that fits is the one named
    (rf"{_YEAR}-{_MONTH}-{_DAY}", "a date, YYYY-MM-DD"),
    (rf"{_YEAR}-{_MONTH}-{_DAY} {_TIME}", "a date and time, YYYY-MM-DD HH:MM:SS"),
    (rf"{_YEAR}-{_MONTH}-{_DAY} {_TIME}\.\d+", "a date and time, YYYY-MM-DD HH:MM:SS.f"),
    (rf"{_YEAR}-{_MONTH}-{_DAY}T{_TIME}Z?", "a date and time, YYYY-MM-DDTHH:MM:SS"),
    (rf"{_YEAR}/{_MONTH}/{_DAY}", "a date, YYYY/MM/DD"),
    (rf"{_YEAR}-{_MONTH}", "a month, YYYY-MM"),
    (r"\d{1,2}-[A-Z][a-z]{2}-\d\d", "a date as text, D-Mon-YY"),
    (rf"{_YEAR}{_MONTH}{_DAY}", "a date, 8 digits, YYYYMMDD"),
    (rf"{_YEAR}{_MONTH}", "a month, 6 digits, YYYYMM"),
    (r"\d{1,2}:\d\d(?::\d\d)?", "a time, H:MM, 24 hours or with minutes and seconds"),
    (r"\$-?\d{1,3}(?:,\d{3})*(?:\.\d+)?", "text: a dollar sign, then a number with commas"),
    (r"-?[\d.]+ ?%", "text: a number, then a percent sign"),
    (r"-?\d+(?:\.\d+)?", "text: a number"),
    (r"-?\d{1,3}(?:,\d{3})*(?:\.\d+)?", "text: a number with commas in thousands"),
]


def _dates_with_slashes(values: Sequence[str]) -> str:
    """M/D/YY, D/M/YYYY and the like, when the values show which of the two is the day."""
    if not all(re.fullmatch(rf"{_LOOSE}(?:\d\d|{_YEAR})(?: {_TIME}.*)?", v) for v in values):
        return ""
    first, second = zip(*[map(int, v.split("/")[:2]) for v in values], strict=True)
    if (max(first) > 12) == (max(second) > 12):
        return ""
    padded = all(re.match(r"\d\d/\d\d/", v) for v in values)
    day, month = ("DD", "MM") if padded else ("D", "M")
    order = f"{day}/{month}" if max(first) > 12 else f"{month}/{day}"
    year = "YYYY" if re.match(rf"{_LOOSE}\d{{4}}", values[0]) else "YY"
    return f"a date as text, {order}/{year}{'' if padded else ', no leading zeros'}"


def _code(values: Sequence[str]) -> str:
    """Values that all share one arrangement of capitals, small letters, digits and marks."""

    def arranged(value: str) -> str:
        return re.sub(r"\d+", "9", re.sub(r"[a-z]+", "a", re.sub(r"[A-Z]+", "A", value)))

    shape = arranged(values[0])
    if not re.fullmatch(r"[Aa9 ._/-]{1,12}", shape) or any(arranged(v) != shape for v in values):
        return ""
    if len({len(v) for v in values}) == 1 and shape in {"A", "a", "9"}:
        kind = {"A": "capital letter", "a": "small letter", "9": "digit"}[shape]
        size = len(values[0])
        return f"{size} {kind}{'s' if size > 1 else ''}"
    if "9" not in shape or shape == "9":  # words: `_case` says more about them
        return ""
    named = {"A": "capitals", "a": "small letters", "9": "digits", " ": "a space"}
    return "a code: " + " then ".join(named.get(c, c) for c in shape)


def _case(values: Sequence[str]) -> str:
    if any(re.search(r"\d", v) or not re.search(r"[A-Za-z]", v) for v in values):
        return ""  # names no numbers: "capital letters" would mislead about "SO - 0005951"
    style = (
        "small letters"
        if all(v == v.lower() for v in values)
        else "capital letters"
        if all(v == v.upper() for v in values)
        else ""
    )
    if style and any("_" in v for v in values) and not any(" " in v for v in values):
        return f"{style}, underscores between words"
    return style


def describe(values: Sequence[str], text: bool) -> str:
    """How `values` (distinct, as text) are written, or "" when nothing useful is certain. `text`
    is whether the column is text: a plain number needs no note in a number column."""
    values = [v for v in values if v]
    if len(values) < 2:
        return ""
    needed = SHARE * len(values)
    for pattern, said in _SHAPES:
        if not text and "YYYY" not in said:
            continue
        if sum(re.fullmatch(pattern, v) is not None for v in values) >= needed:
            if said == "text: a number" and len({len(v) for v in values}) == 1:
                break  # an identifier: `_code` gives its length
            return said
    if not text:
        return ""
    if found := _dates_with_slashes(values):
        return found
    if all(v[0] == "[" and v[-1] == "]" for v in values):
        return "a list in brackets"
    for mark, name in ((",", "commas"), (";", "semicolons"), ("|", "vertical bars")):
        parts = [p.strip() for v in values for p in v.split(mark)]
        # A list repeats its items; a sentence or an address does not.
        if len(parts) >= 1.3 * len(values) and len(set(parts)) <= len(parts) / 3:
            return f"a list in one text, {name} between items"
    said = _code(values) or _case(values)
    return said if len(said) <= 100 else ""  # the model file's limit for a format


def _may_read(column: Column) -> bool:
    return readable(column) and column.tag not in {Tag.PII, Tag.FREE_TEXT}


def column_format(conn: psycopg.Connection, table: str, name: str, column: Column) -> str:  # type: ignore[type-arg]
    if not _may_read(column) or column.type not in {"text", "integer", "bigint"}:
        return ""
    ident = sql.Identifier(name)
    rows = conn.execute(
        sql.SQL("SELECT DISTINCT {}::text FROM {} WHERE {} IS NOT NULL ORDER BY 1 LIMIT {}").format(
            ident, sql.Identifier(*table.split(".")), ident, SAMPLE
        )
    ).fetchall()
    return describe([value for (value,) in rows], column.type == "text")


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("sources", type=Path)
    parser.add_argument("source_id")
    args = parser.parse_args()
    source = load_sources(args.sources)[args.source_id]
    if source.semantic_model is None:
        parser.error("the source has no semantic model to describe")
    catalog = source.catalog()
    model = SemanticStore(source.semantic_model, catalog).model()
    found = {}
    with psycopg.connect(os.environ["SUGGEST_FORMATS_DSN"]) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        for term_id in sorted(set(model.fields) & model.certified):
            field = model.fields[term_id]
            table = model.datasets[field.dataset].table
            column = catalog.tables[table][field.column]
            if said := column_format(conn, table, field.column, column):
                found[term_id] = said
    print(yaml.safe_dump({"formats": found}, sort_keys=False, width=100))  # noqa: T201


if __name__ == "__main__":
    main()
