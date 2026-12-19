# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Verified queries: approved SQL answered exactly as approved (ADR 0016 decision 6, amendment
A2; DG-01.10, #687).

A source's data owner writes them in a JSON file named by the source's `verified_queries`: each
has an id, an owner, a review date, question patterns, parameterised SQL (`:name` placeholders)
and the certified terms it answers. Patterns are the owner's regular expressions, matched against
the whole question; each named group fills the parameter of that name, bound as a typed literal,
so a question can never change the statement's shape. Every query passes the validator at load
with sample values, and again when it runs; one that fails at load is dropped and logged.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import date
from enum import StrEnum
from pathlib import Path

import sqlglot
import structlog
from pydantic import BaseModel, ConfigDict, Field
from sqlglot import exp

from neuron_agent.data_gateway.validator import DIALECT, Catalog, Verdict, validate

log = structlog.get_logger(__name__)

_ID = r"^[a-z0-9][a-z0-9_.-]{0,62}$"
_MAX_TEXT = 100
_MAX_INTEGER = 10**12


class ParamType(StrEnum):
    TEXT = "text"
    INTEGER = "integer"
    DATE = "date"


_SAMPLE = {ParamType.TEXT: "x", ParamType.INTEGER: "1", ParamType.DATE: "2025-01-01"}


class VerifiedQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=_ID)
    owner: str = Field(min_length=1, max_length=100)
    reviewed: date
    patterns: list[str] = Field(min_length=1, max_length=20)
    sql: str = Field(min_length=1, max_length=10_000)
    params: dict[str, ParamType] = Field(default_factory=dict)
    terms: list[str] = Field(default_factory=list, max_length=20)


class VerifiedFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    queries: list[VerifiedQuery] = Field(default_factory=list)


class Verified:
    """One loaded query: its compiled patterns and its parsed SQL."""

    def __init__(self, query: VerifiedQuery) -> None:
        self.query = query
        self.patterns = [re.compile(p, re.IGNORECASE) for p in query.patterns]
        self._tree = sqlglot.parse_one(query.sql, dialect=DIALECT)
        placeholders = {p.name for p in self._tree.find_all(exp.Placeholder)}
        if placeholders != set(query.params):
            raise ValueError("the SQL's placeholders must be exactly the declared params")
        for pattern in self.patterns:
            if set(pattern.groupindex) != set(query.params):
                raise ValueError("each pattern's named groups must be exactly the declared params")

    def bind(
        self, values: dict[str, str], catalog: Catalog, *, max_rows: int, source_id: str
    ) -> Verdict | None:
        """The statement with each parameter as a typed literal, validated; None when a value
        does not fit its type."""
        literals = {}
        for name, kind in self.query.params.items():
            literal = _literal(values.get(name, ""), kind)
            if literal is None:
                return None
            literals[name] = literal

        def fill(node: exp.Expr) -> exp.Expr:
            if isinstance(node, exp.Placeholder):
                return literals[node.name].copy()
            return node

        sql = self._tree.copy().transform(fill).sql(dialect=DIALECT)
        return validate(sql, catalog, max_rows=max_rows, source_id=source_id)


def _literal(value: str, kind: ParamType) -> exp.Expr | None:
    value = value.strip()
    if kind is ParamType.TEXT:
        fits = 0 < len(value) <= _MAX_TEXT and value.isprintable()
        return exp.Literal.string(value) if fits else None
    if kind is ParamType.INTEGER:
        if not re.fullmatch(r"-?\d{1,13}", value) or abs(int(value)) > _MAX_INTEGER:
            return None
        return exp.Literal.number(int(value))
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return exp.Cast(this=exp.Literal.string(parsed.isoformat()), to=exp.DataType.build("date"))


def load(path: Path, catalog: Catalog, source_id: str, *, strict: bool = False) -> list[Verified]:
    """The source's verified queries that pass the validator; the rest are dropped and logged
    with their id and the validator's code; when `strict`, any of them makes the load fail."""
    parsed = VerifiedFile.model_validate(json.loads(path.read_text(encoding="utf-8")))
    if len({q.id for q in parsed.queries}) != len(parsed.queries):
        raise ValueError(f"verified query ids must be unique in {path.name}")
    loaded = []
    for query in parsed.queries:
        try:
            verified = Verified(query)
        except (ValueError, re.error, sqlglot.errors.SqlglotError):
            log.error("data_gateway_verified_query_rejected", id=query.id, reason="malformed")
            continue
        samples = {name: _SAMPLE[kind] for name, kind in query.params.items()}
        verdict = verified.bind(samples, catalog, max_rows=50, source_id=source_id)
        if verdict is None or verdict.statement is None:
            reason = verdict.reason if verdict is not None else "unbound"
            log.error("data_gateway_verified_query_rejected", id=query.id, reason=str(reason))
            continue
        loaded.append(verified)
    if strict and len(loaded) != len(parsed.queries):
        raise ValueError(f"a verified query in {path.name} does not load: see the log")
    return loaded


def match(question: str, queries: Sequence[Verified]) -> tuple[Verified, dict[str, str]] | None:
    """The first query with a pattern matching the whole question (whitespace collapsed, a final
    `?` or `.` dropped), with its captured values."""
    text = " ".join(question.split()).rstrip("?.").strip()
    for verified in queries:
        for pattern in verified.patterns:
            found = pattern.fullmatch(text)
            if found:
                return verified, {k: v for k, v in found.groupdict().items() if v is not None}
    return None
