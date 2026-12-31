# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Draft a verified query from an exploratory `ask` answer (DG-04.04, #716; ADR 0016 amendment,
D39).

`neuron-data-gateway draft-verified` prints one entry in the verified-queries format. It writes
nothing, runs no SQL and holds no rows. Approval is a reviewed pull request that adds the entry to
the source's verified-queries file (Git is the only approval path); the gateway serves it only
after loading the merged file.

Only SQL the gateway itself validated and ran can be drafted: the audit, read through
`gateway_audit_reader`, must hold an `ask` answer with this query id, source and SQL hash,
answered by an engine. That proves the SQL ran, not that the question matches it: the owner's
review checks that.

Verified queries skip the engine path's value checks, so a literal becomes a parameter only when
the asker plainly typed it as that value:

- it is a direct operand of `=`, `<`, `<=`, `>`, `>=`, `IN` or `BETWEEN` with a column, in the
  outer query's `WHERE`, joined to it by `AND` only (not under `OR`, `NOT`, a join or a
  subquery, where a new value could widen the filter);
- it appears in the question exactly once, as a whole word, case included, and nowhere else in
  the SQL.

Any other literal in a condition (a `LIKE` pattern, a `<>`, a number, a wrapped string) stays
fixed, and may be data from the asker's scope, so the draft is refused unless the operator says
each is a certified constant. Dates and `INTERVAL`s are not scope and may stay fixed.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import sqlglot
from sqlglot import exp

from neuron_agent.data_gateway.contract import AskRequest, Envelope, Status
from neuron_agent.data_gateway.semantic import load_terms
from neuron_agent.data_gateway.sources import SourceConfig
from neuron_agent.data_gateway.validator import DIALECT, validate
from neuron_agent.data_gateway.verified import ParamType, Verified, VerifiedQuery, load, match

MAX_ANSWER_BYTES = 1_000_000
MAX_PARAMS = 4
MAX_TEXT_PARAMS = 2  # each is a bounded run of words; two keep a near-miss match fast
MAX_TEXT_WORDS = 4
# Without this much fixed text a pattern is mostly values and would match other questions.
MIN_FIXED_CHARS = 12
_ID = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,62}$")
_NAME = re.compile(r"[^a-z0-9_]+")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# Bounded and without `.`, so a pattern cannot backtrack for long on a 1000-character question.
_WORD = r"[^ ]{1,100}"
_GROUP = {
    ParamType.INTEGER: r"-?\d{1,13}",
    ParamType.DATE: r"\d{4}-\d{2}-\d{2}",
}
_COMPARISONS = (exp.EQ, exp.LT, exp.LTE, exp.GT, exp.GTE)
# The limits the validator adds for `ask`'s default and largest `max_rows`; a statement's own
# smaller limit is kept.
_LARGEST_MAX_ROWS = next(
    m.le for m in AskRequest.model_fields["max_rows"].metadata if getattr(m, "le", None)
)
_ADDED_LIMITS = {AskRequest.model_fields["max_rows"].default + 1, _LARGEST_MAX_ROWS + 1}


class Refused(Exception):
    """Why no draft was made; the message is for the operator."""


@dataclass
class Draft:
    entry: dict[str, Any]
    notes: list[str] = field(default_factory=list)


@dataclass
class _Param:
    name: str
    kind: ParamType
    value: str
    span: tuple[int, int]
    node: exp.Expr


def shown(value: str) -> str:
    """A value for the terminal: quoted, escaped, so it cannot carry control sequences."""
    return json.dumps(value[:120])


def normalised(question: str) -> str:
    """The question as `verified.match()` sees it."""
    return " ".join(question.split()).rstrip("?.").strip()


def draft(
    question: str,
    answer: str,
    *,
    source: SourceConfig,
    ran: Callable[[str, str, str], bool],
    query_id: str | None = None,
    allow_fixed_literals: bool = False,
) -> Draft:
    """A draft entry from `answer`, the envelope JSON `ask` returned, or `Refused`.

    `ran(query_id, source_id, sql)` asks the audit whether an engine's `ask` answer ran `sql`.
    """
    try:
        AskRequest(source_id=source.source_id, question=question)
    except ValueError as exc:
        raise Refused("the question is not one ask accepts") from exc
    text = normalised(question)
    if len(answer.encode()) > MAX_ANSWER_BYTES:
        raise Refused("the answer is too large")
    envelope = Envelope.model_validate_json(answer)
    if envelope.status is not Status.OK or envelope.explain is None or not envelope.query_id:
        raise Refused("the answer is not an ok `ask` answer with an explain")
    if envelope.source_id != source.source_id:
        raise Refused("the answer is from another source")
    sql = envelope.explain.sql
    catalog = source.catalog()
    verdict = validate(sql, catalog, max_rows=_LARGEST_MAX_ROWS, source_id=source.source_id)
    if verdict.statement is None:
        raise Refused("the answer's SQL does not pass the validator")
    if not ran(envelope.query_id, source.source_id, sql):
        raise Refused(
            "the audit holds no engine answer with this query id, source and SQL"
            " (an answer from a verified query cannot be drafted)"
        )

    notes: list[str] = []
    tree = sqlglot.parse_one(sql, dialect=DIALECT)
    limit = tree.args.get("limit")
    value = limit.expression if isinstance(limit, exp.Limit) else None
    if isinstance(value, exp.Literal) and value.is_int and int(value.this) in _ADDED_LIMITS:
        tree.set("limit", None)
        notes.append(f"removed LIMIT {value.this}, the cap the validator adds; serving adds it")
    elif limit is not None:
        notes.append("kept the statement's own LIMIT: remove it unless the question asks for it")

    params = _parameters(tree, text, notes)
    if _names_a_person(tree, params, source.asker_column):
        raise Refused(
            "the SQL has one person's id fixed in it: everyone who asks would get their figures"
        )
    fixed = _fixed_values(tree, params)
    if fixed and not allow_fixed_literals:
        raise Refused(
            "fixed values may be data from the asker's scope: "
            + ", ".join(shown(v) for v in fixed)
            + ". Confirm each is a certified constant, then pass --allow-fixed-literals"
        )
    for v in fixed:
        notes.append(f"fixed value {shown(v)}: confirmed by the operator as a constant")
    fixed_chars = sum(
        not c.isspace()
        for i, c in enumerate(text)
        if not any(a <= i < b for a, b in (p.span for p in params))
    )
    if fixed_chars < MIN_FIXED_CHARS:
        raise Refused("the question is mostly values: its pattern would match other questions")
    for p in params:
        # Emitted as written: the Postgres dialect would print a placeholder `%(name)s`.
        p.node.replace(exp.Var(this=f":{p.name}"))

    pattern = _pattern(text, params)
    terms = _terms(envelope, source, notes)
    entry: dict[str, Any] = {
        "id": query_id or _slug(text),
        "owner": "",
        "reviewed": None,
        "patterns": [pattern],
        "sql": tree.sql(dialect=DIALECT),
        "params": {p.name: p.kind.value for p in params},
        "terms": terms,
    }
    if not _ID.fullmatch(entry["id"]):
        raise Refused("the id must be lower-case letters, digits, '_', '.' or '-'")
    _check_existing(entry["id"], text, source, notes)
    _round_trip(entry, text, {p.name: p.value for p in params}, source)
    notes.append("tables: " + ", ".join(verdict.tables))  # the catalog's names, not the answer's
    if not terms:
        notes.append("no terms: name the certified terms it answers (CI refuses an entry without)")
    notes.append(
        "the audit proves this SQL ran, not that it answers the question: check both, generalise"
        " the pattern, then set owner and reviewed"
    )
    if any(p.kind is ParamType.TEXT for p in params):
        notes.append(
            "text values are matched ignoring case but bound as typed: a value in another case"
            " finds no rows"
        )
    return Draft(entry, notes)


def _names_a_person(tree: exp.Expr, params: list[_Param], asker_column: str | None) -> bool:
    """Whether the id column, or one of its name in another table, is compared with a fixed value.
    Not for a column of another name that holds the same ids: the operator confirms those."""
    if asker_column is None:
        return False
    name, typed = asker_column.rpartition(".")[2], {id(p.node) for p in params}
    return any(
        any(column.name == name for column in node.find_all(exp.Column))
        and any(id(literal) not in typed for literal in node.find_all(exp.Literal))
        for node in tree.find_all(exp.Predicate)
        if not node.find(exp.Select)
    )


def _parameters(tree: exp.Expr, text: str, notes: list[str]) -> list[_Param]:
    """The values the asker typed, taken in the question's order until the caps are reached."""
    in_sql = Counter(str(node.this) for node in tree.find_all(exp.Literal))
    found = []
    for node, column in _eligible(tree):
        kind, value = _typed(node)
        # A number is not part of a decimal: "2.5" holds no 5.
        edges = (
            (r"(?<![\w.])", r"(?!\w)(?!\.\d)")
            if kind is ParamType.INTEGER
            else (r"(?<!\w)", r"(?!\w)")
        )
        spans = [m.span() for m in re.finditer(edges[0] + re.escape(value) + edges[1], text)]
        if kind is not None and spans:
            found.append((spans, kind, value, node, column))
    params: list[_Param] = []
    names: set[str] = set()
    for spans, kind, value, node, column in sorted(found, key=lambda f: f[0][0]):
        start, end = spans[0]
        why = ""
        if len(spans) > 1 or in_sql[value] > 1:
            why = "it appears more than once in the question or the SQL"
        elif any(start < b and end > a for a, b in (p.span for p in params)):
            why = "it overlaps another value"
        elif len(params) == MAX_PARAMS:
            why = f"there are more than {MAX_PARAMS} values"
        elif kind is ParamType.TEXT and (
            sum(p.kind is ParamType.TEXT for p in params) == MAX_TEXT_PARAMS
            or len(value.split()) > MAX_TEXT_WORDS
        ):
            why = "the text values are too many or too long"
        if why:
            notes.append(f"{shown(value)} stays fixed: {why}")
            continue
        params.append(_Param(_name(column, names), kind, value, (start, end), node))
    return params


def _eligible(tree: exp.Expr) -> list[tuple[exp.Expr, exp.Column]]:
    """Each literal (or date cast of one) that is a direct operand of a comparison with a
    column, in the outer query's `WHERE` and joined to it by `AND` only, with that column."""
    where = tree.args.get("where") if isinstance(tree, exp.Select) else None
    if where is None:
        return []
    found = []
    for node in where.find_all(exp.Literal):
        value: exp.Expr = node
        if isinstance(node.parent, exp.Cast) and node.parent.to.is_type(exp.DataType.Type.DATE):
            value = node.parent
        parent = value.parent
        if isinstance(parent, _COMPARISONS):
            other = parent.expression if parent.this is value else parent.this
        elif isinstance(parent, exp.In) and value in parent.expressions:
            other = parent.this
        elif isinstance(parent, exp.Between) and parent.this is not value:
            other = parent.this
        else:
            continue
        above = parent.parent
        while isinstance(above, (exp.And, exp.Paren)):
            above = above.parent
        if isinstance(other, exp.Column) and above is where:
            found.append((value, other))
    return found


def _typed(node: exp.Expr) -> tuple[ParamType | None, str]:
    literal = node.this if isinstance(node, exp.Cast) else node
    if not isinstance(literal, exp.Literal):
        return None, ""
    value = str(literal.this)
    if literal.is_string:
        if _ISO_DATE.fullmatch(value):
            try:
                date.fromisoformat(value)
            except ValueError:
                return ParamType.TEXT, value
            return ParamType.DATE, value
        return ParamType.TEXT, value
    if literal.is_int and not isinstance(node, exp.Cast):
        return ParamType.INTEGER, value
    return None, value


def _name(column: exp.Column, names: set[str]) -> str:
    base = _NAME.sub("_", column.name.lower()).strip("_")[:30] or "p"
    if not base[0].isalpha():
        base = f"p_{base}"
    name, n = base, 2
    while name in names:
        name, n = f"{base}_{n}", n + 1
    names.add(name)
    return name


def _fixed_values(tree: exp.Expr, params: list[_Param]) -> list[str]:
    """Every literal in a condition (a comparison, a `WHERE`, a `HAVING` or a join), anywhere and
    however wrapped, that is not a parameter, a date or part of an `INTERVAL`. `LIKE` patterns,
    `<>` values and numbers count."""
    chosen = {id(p.node) for p in params} | {id(p.node.this) for p in params}
    seen: set[int] = set()
    fixed = []
    # A filter need not be a comparison: `STARTS_WITH(name, 'Acme')` in a WHERE filters too.
    for condition in tree.find_all(exp.Predicate, exp.Where, exp.Having, exp.Join):
        for node in condition.find_all(exp.Literal):
            if id(node) in seen or id(node) in chosen or node.find_ancestor(exp.Interval):
                continue
            seen.add(id(node))
            if node.is_string and _ISO_DATE.fullmatch(node.this):
                continue
            fixed.append(("-" if isinstance(node.parent, exp.Neg) else "") + str(node.this))
    return fixed


def _pattern(text: str, params: list[_Param]) -> str:
    parts, at = [], 0
    for p in params:
        start, end = p.span
        group = (
            " ".join([_WORD] * len(p.value.split())) if p.kind is ParamType.TEXT else _GROUP[p.kind]
        )
        parts += [re.escape(text[at:start]), f"(?P<{p.name}>{group})"]
        at = end
    parts.append(re.escape(text[at:]))
    return "".join(parts)


def _terms(envelope: Envelope, source: SourceConfig, notes: list[str]) -> list[str]:
    """The answer's terms that the source's semantic model certifies: an answer file can name
    any term, so only the model's own ids are copied."""
    assert envelope.explain is not None  # noqa: S101 # nosec B101 - checked by the caller
    certified = (
        {t.id for t in load_terms(source.semantic_model, source.catalog())}
        if source.semantic_model is not None
        else set()
    )
    named = [ref.id for ref in envelope.explain.semantic_refs]
    dropped = [i for i in named if i not in certified]
    if dropped:
        notes.append("not certified terms, left out: " + ", ".join(shown(i) for i in dropped))
    return [i for i in named if i in certified]


def _check_existing(query_id: str, text: str, source: SourceConfig, notes: list[str]) -> None:
    """Refuse an id the source's verified file already has: a duplicate fails the whole file."""
    path = source.verified_queries
    if path is None or not path.is_file():
        return
    # Ids from the raw file: `load` drops an invalid entry, whose id still counts once fixed.
    raw = json.loads(path.read_text(encoding="utf-8")).get("queries", [])
    if any(isinstance(q, dict) and q.get("id") == query_id for q in raw):
        raise Refused(f"the verified file already has the id {shown(query_id)}: pass --id")
    found = match(text, load(path, source.catalog(), source.source_id))
    if found is not None:
        notes.append(f"{shown(found[0].query.id)} already matches this question, and comes first")


def _slug(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return "_".join(words)[:40].strip("_") or "draft"


def _round_trip(
    entry: dict[str, Any], text: str, values: dict[str, str], source: SourceConfig
) -> None:
    """The draft, once owned and reviewed, loads, matches the question and binds back to SQL
    that passes the validator; else it is not offered."""
    owned = {**entry, "owner": "draft", "reviewed": date.today().isoformat()}
    try:
        verified = Verified(VerifiedQuery.model_validate(owned))
    except (ValueError, re.error, sqlglot.errors.SqlglotError) as exc:
        raise Refused(f"the draft does not load ({type(exc).__name__})") from exc
    found = match(text, [verified])
    if found is None or found[1] != values:
        raise Refused("the draft's pattern does not give back the question's values")
    verdict = verified.bind(found[1], source.catalog(), max_rows=20, source_id=source.source_id)
    if verdict is None or verdict.statement is None:
        raise Refused("the draft does not bind to SQL that passes the validator")


def run(
    *,
    source_id: str,
    question: str,
    answer: str,
    query_id: str | None,
    allow_fixed_literals: bool,
    sources: dict[str, SourceConfig],
    ran: Callable[[str, str, str], bool],
) -> Draft:
    source = sources.get(source_id)
    if source is None:
        raise Refused("no source with that id in the sources file")
    return draft(
        question,
        answer,
        source=source,
        ran=ran,
        query_id=query_id,
        allow_fixed_literals=allow_fixed_literals,
    )
