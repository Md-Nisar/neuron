"""Build EVAL-05 (DG-02.27): BIRD training questions on databases no earlier set used, with the
stored form of a value taken out of BIRD's hints.

    uv run python scripts/build_eval05.py DIR   # needs APP_TEST_POSTGRES_DSN

`DIR` holds `train.jsonl` (`birdsql/bird23-train-filtered`, BIRD's own cleaned questions) and
`train_databases/` from BIRD's `train.zip`; both are checked against pinned hashes.

- Databases: every one whose SQLite file is at most `MAX_BYTES`. Each is copied to PostgreSQL
  under plain lower-case names. A column gets the type all its values have, else `text`.
- Questions: the gold query, translated from SQLite, must return in PostgreSQL the 1 to 50 rows
  it returns in SQLite. The rest are dropped.
- Formats: what `suggest_formats.py` says of each column, unedited.
- Sample: `ORDINARY` questions at random from all of these; then `TARGET` more at random from
  those whose gold query compares a value with a column that has a format, at most
  `PER_DATABASE` a database.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
import random
import re
import sqlite3
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any

import psycopg
import sqlglot
import yaml  # type: ignore[import-untyped]
from psycopg import sql
from psycopg.conninfo import make_conninfo
from sqlglot import exp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import build_eval02 as eval02  # noqa: E402
from scripts.suggest_formats import column_format  # noqa: E402

from neuron_agent.data_gateway.validator import Column, Tag  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "tests/fixtures/data_gateway/eval05"
QUESTIONS_SHA = "2ee64aa593e1adc59be7d5b9ce2395372a8ee27fdd94a3fb4d2fe09f3cd34bc8"
MAX_BYTES = 60_000_000
MAX_STEPS = 300_000_000  # of SQLite's machine, for one gold query
# Of the SQLite files' hashes, joined in name order.
DATABASES_SHA = "93a5fc5e66a11dce8ce8b1b475dc8233dff57eff7a3fba0eeadc7e015fd80886"
WORKERS = 4
SEED = 20261222
TARGET, ORDINARY, PER_DATABASE = 250, 150, 10
MAX_QUESTION = 1000  # `AskRequest.question`
_ISO_DATE = re.compile(r"\d{4}-\d\d-\d\d")
_ISO_TIME = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(\.\d+)?")
_COMPARISONS = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Like, exp.In, exp.Between)
# A clause that says how a value is cut or matched gives its form away.
_FORM = re.compile(r"(?i)\b(strftime|substr|substring|instr|like|replace|cast|year|month)\s*[('%]")
_OPERATOR = r"(?:(?:!=|=|<|>|\bin\b|\bbetween\b|\band\b|\bor\b|,|\()\s*)+"  # what a value follows
_QUOTED = re.compile(r"(?i)" + _OPERATOR + r"""['"‘’“”]([^'"‘’“”]+)['"‘’“”]\s*\)?""")
_DATE = re.compile(r"(?i)" + _OPERATOR + r"(\d+(?:[/-]\d+)+|(?:1[5-9]|20)\d{4}(?:\d\d)?)(?![\w.%])")


def trimmed(question: str, evidence: str) -> str:
    """The hint without the stored form of any value the question does not itself write: a user
    does not know it, and it would hide what a format is for."""

    def unless_asked(match: re.Match[str]) -> str:
        return match.group(0) if match.group(1) in question else " "

    kept = [c for c in evidence.split(";") if not _FORM.search(c)]
    clauses = [_DATE.sub(unless_asked, _QUOTED.sub(unless_asked, c)) for c in kept]
    return "; ".join(c for c in (" ".join(c.split()) for c in clauses) if c)


def asked(case: dict[str, Any]) -> str:
    return f"{case['question'].strip()} {case['evidence'].strip()}".strip()


def plain(name: str, taken: set[str]) -> str:
    found = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:50] or "x"
    found = f"n_{found}" if found[0].isdigit() else found
    while found in taken:
        found += "_2"
    taken.add(found)
    return found


def _open(folder: Path, db: str) -> sqlite3.Connection:
    path = (folder / "train_databases" / db / f"{db}.sqlite").resolve()
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.text_factory = lambda b: b.decode("utf-8", "replace").replace("\x00", "")
    return conn


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _type(kinds: set[str], values: list[Any], declared: str) -> str:
    if kinds == {"integer"}:
        return "bigint"
    if kinds and kinds <= {"integer", "real"}:
        return "double precision"
    if kinds == {"text"} and "DATE" in declared.upper():
        try:
            for value in values:
                datetime.fromisoformat(value)
        except ValueError:  # such as 0000-00-00
            return "text"
        if all(_ISO_DATE.fullmatch(v) for v in values):
            return "date"
        if all(_ISO_TIME.fullmatch(v) for v in values):
            return "timestamp without time zone"
    return "text"


def names(lite: sqlite3.Connection) -> dict[str, tuple[str, dict[str, str]]]:
    """Each SQLite table, in lower case: its plain name and its columns' plain names."""
    tables: set[str] = set()
    found = {}
    listed = lite.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite%'"
        " ORDER BY name"
    ).fetchall()
    for (table,) in listed:
        used: set[str] = set()
        info = lite.execute(f"PRAGMA table_info({_quote(table)})").fetchall()
        found[table.lower()] = (
            plain(table, tables),
            {row[1].lower(): plain(row[1], used) for row in info},
        )
    return found


def load_one(conn: psycopg.Connection[Any], lite: sqlite3.Connection, db: str) -> None:
    ident = sql.Identifier
    conn.execute(sql.SQL("CREATE SCHEMA {}").format(ident(db)))
    for table, (table_to, columns) in names(lite).items():
        info = lite.execute(f"PRAGMA table_info({_quote(table)})").fetchall()
        rows = lite.execute(f"SELECT * FROM {_quote(table)}").fetchall()  # noqa: S608
        kinds = []
        for at, (_, _, declared, *_) in enumerate(info):
            values = [row[at] for row in rows if row[at] is not None]
            seen = {{int: "integer", float: "real", str: "text"}.get(type(v), "x") for v in values}
            kinds.append(_type(seen, values, declared))
        target = sql.SQL("{}.{}").format(ident(db), ident(table_to))
        fields = sql.SQL(", ").join(
            sql.SQL("{} " + kind).format(ident(columns[row[1].lower()]))  # type: ignore[arg-type]
            for row, kind in zip(info, kinds, strict=True)
        )
        conn.execute(sql.SQL("CREATE TABLE {} ({})").format(target, fields))
        with conn.cursor().copy(sql.SQL("COPY {} FROM STDIN").format(target)) as copy:
            for row in rows:
                copy.write_row([
                    v if v is None or kind != "text" else v if isinstance(v, str) else str(v)
                    for v, kind in zip(row, kinds, strict=True)
                ])  # fmt: skip
        conn.execute(sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY").format(target))
        conn.execute(sql.SQL("ALTER TABLE {} FORCE ROW LEVEL SECURITY").format(target))
        conn.execute(
            sql.SQL("CREATE POLICY every_row ON {} FOR SELECT USING (true)").format(target)
        )
    reader, login = f"bird_{db}_reader", f"bird_{db}_login"
    for role, attributes in ((reader, "NOLOGIN"), (login, "LOGIN NOINHERIT")):
        if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
            conn.execute(sql.SQL("CREATE ROLE {} " + attributes).format(ident(role)))
    for statement in (
        "GRANT {0} TO {1}",
        "ALTER ROLE {1} SET default_transaction_read_only = on",
        "ALTER ROLE {1} SET statement_timeout = '15s'",
        "ALTER ROLE {1} CONNECTION LIMIT 10",
        "GRANT USAGE ON SCHEMA {2} TO {0}",
        "GRANT SELECT ON ALL TABLES IN SCHEMA {2} TO {0}",
    ):
        conn.execute(sql.SQL(statement).format(ident(reader), ident(login), ident(db)))


def databases(folder: Path) -> list[str]:
    paths = sorted((folder / "train_databases").glob("*/*.sqlite"))
    return [p.stem for p in paths if p.stat().st_size <= MAX_BYTES and p.parent.name == p.stem]


def _load_from(target: str, folder: Path, db: str) -> None:
    with psycopg.connect(target, autocommit=True) as conn:
        lite = _open(folder, db)
        load_one(conn, lite, db)
        lite.close()


def load(dsn: str, database: str, folder: Path) -> None:
    """A new `database` with a schema per BIRD database, each read by its own data role."""
    held = "".join(
        _sha256(folder / "train_databases" / db / f"{db}.sqlite") for db in databases(folder)
    )
    assert hashlib.sha256(held.encode()).hexdigest() == DATABASES_SHA, "not the pinned databases"
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    target = make_conninfo(dsn, dbname=database)
    with ProcessPoolExecutor(WORKERS) as pool:
        list(pool.map(partial(_load_from, target, folder), databases(folder)))
    with psycopg.connect(target, autocommit=True) as conn:
        conn.execute("ANALYZE")


def translated(query: str, tables: dict[str, tuple[str, dict[str, str]]]) -> exp.Expr:
    tree = sqlglot.parse_one(query, read="sqlite")
    columns: dict[str, str] = {}
    for _, inner in tables.values():
        for name, to in inner.items():
            if columns.setdefault(name, to) != to:
                raise ValueError("one column name with two plain names")
    aliases = {a.alias.lower() for a in tree.find_all(exp.Alias)}
    for table in tree.find_all(exp.Table):
        if table.name.lower() in tables:
            table.set("this", exp.to_identifier(tables[table.name.lower()][0], quoted=True))
    whole = {name: to for name, (to, _) in tables.items()}
    for column in tree.find_all(exp.Column):
        name = column.name.lower()
        if name in columns:
            column.set("this", exp.to_identifier(columns[name], quoted=True))
        elif name not in aliases and not isinstance(column.this, exp.Star):
            raise ValueError("unknown column")
        if column.table.lower() in whole:
            column.set("table", exp.to_identifier(whole[column.table.lower()], quoted=True))
    return tree


def _same(left: list[Any], right: list[Any]) -> bool:
    def cell(value: Any) -> str:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return str(value)
        return f"{number:.5g}" if math.isfinite(number) else str(value)

    return Counter(tuple(map(cell, r)) for r in left) == Counter(tuple(map(cell, r)) for r in right)


def compared(tree: exp.Expr, tables: dict[str, dict[str, Any]]) -> set[tuple[str, str]]:
    """The (table, column) pairs a value is compared with, where the column's table is certain."""
    sources = {t.alias_or_name: t.name for t in tree.find_all(exp.Table)}
    found = set()
    for node in tree.find_all(*_COMPARISONS):
        if not any(True for _ in node.find_all(exp.Literal)):
            continue
        for column in node.find_all(exp.Column):
            holding = [sources[column.table]] if column.table in sources else sources.values()
            tables_with = {t for t in holding if column.name in tables.get(t, {})}
            if len(tables_with) == 1:
                found.add((tables_with.pop(), column.name))
    return found


def _limited(lite: sqlite3.Connection) -> None:
    """Stop a query after a fixed number of steps, not seconds, so every build stops the same."""
    calls = itertools.count()
    lite.set_progress_handler(lambda: next(calls) > MAX_STEPS // 100_000, 100_000)


def usable(
    target: str, folder: Path, db: str, questions: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, dict[str, str]], dict[str, str]]:
    """The questions of `db` whose translated gold query agrees with SQLite's; its PostgreSQL
    columns; and the format of each column that has one, by field id."""
    lite, conn = _open(folder, db), psycopg.connect(target, autocommit=True)
    # One plan and one row order in every build.
    conn.execute("SET max_parallel_workers_per_gather = 0")
    conn.execute("SET synchronize_seqscans = off")
    tables = eval02._catalog(conn, db)
    renamed = names(lite)
    formats = {}
    for table, columns in tables.items():
        for name, kind in columns.items():
            column = Column(kind, Tag.CATEGORY if kind == "text" else None)
            if said := column_format(conn, f"{db}.{table}", name, column):
                formats[f"{table}.{name}"] = said
    kept = []
    for q in questions:
        case = {**q, "evidence": trimmed(q["question"], q["evidence"])}
        if len(asked(case)) > MAX_QUESTION:
            continue
        try:
            tree = translated(q["SQL"], renamed)
            _limited(lite)
            before = lite.execute(q["SQL"]).fetchmany(eval02.MAX_ROWS + 1)
            if not 1 <= len(before) <= eval02.MAX_ROWS:
                continue
            gold = tree.sql(dialect="postgres")
            rows = eval02.gold_rows(conn, db, gold)
        except (ValueError, sqlite3.Error, psycopg.Error, sqlglot.errors.SqlglotError):
            continue
        if not _same(before, rows) or not any(v is not None for row in rows for v in row):
            continue
        hit = sorted(f"{t}.{c}" for t, c in compared(tree, tables) if f"{t}.{c}" in formats)
        kept.append({
            "bird_train_line": q["line"],
            "source_id": f"bird_{db}",
            "question": q["question"],
            "evidence": case["evidence"],
            "formats_compared": hit,
            "gold_sql": gold,
            "expected": rows,
        })  # fmt: skip
    lite.close()
    conn.close()
    return kept, tables, formats


def sample(pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rng = random.Random(SEED)  # noqa: S311 - a reproducible sample, not a secret
    ordinary = rng.sample(pool, ORDINARY)
    taken = {c["bird_train_line"] for c in ordinary}
    rest = [c for c in pool if c["formats_compared"] and c["bird_train_line"] not in taken]
    rng.shuffle(rest)
    target: list[dict[str, Any]] = []
    count: Counter[str] = Counter()
    for case in rest:
        if len(target) < TARGET and count[case["source_id"]] < PER_DATABASE:
            count[case["source_id"]] += 1
            target.append(case)
    assert len(target) == TARGET, f"only {len(target)} target questions"
    chosen = [{**c, "part": "ordinary"} for c in ordinary] + [
        {**c, "part": "target"} for c in target
    ]
    chosen.sort(key=lambda c: (c["source_id"], c["bird_train_line"]))
    return [{"id": f"eval05-{n:03d}", **c} for n, c in enumerate(chosen, 1)]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def every_usable(folder: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Every usable question, and each database's columns and formats."""
    dsn, database = os.environ["APP_TEST_POSTGRES_DSN"], "eval05_build"
    assert _sha256(folder / "train.jsonl") == QUESTIONS_SHA, "not the pinned questions"
    lines = (folder / "train.jsonl").read_text(encoding="utf-8").splitlines()
    by_db: dict[str, list[dict[str, Any]]] = {}
    for number, line in enumerate(lines, 1):
        q = json.loads(line)
        by_db.setdefault(q["db_id"], []).append({**q, "line": number})
    pool: list[dict[str, Any]] = []
    shapes = {}
    try:
        load(dsn, database, folder)
        with ProcessPoolExecutor(WORKERS) as workers:
            chosen = databases(folder)
            check = partial(usable, make_conninfo(dsn, dbname=database), folder)
            found = workers.map(check, chosen, [by_db.get(db, []) for db in chosen])
            for db, (kept, tables, formats) in zip(chosen, found, strict=True):
                hits = sum(bool(c["formats_compared"]) for c in kept)
                print(db, len(by_db.get(db, [])), len(kept), hits, len(formats))  # noqa: T201
                pool += kept
                shapes[db] = (tables, formats)
    finally:
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(database))
            )
    return pool, shapes


def build(folder: Path) -> None:
    pool, shapes = every_usable(folder)
    cases = sample(pool)
    sources = []
    for db in sorted({c["source_id"].removeprefix("bird_") for c in cases}):
        tables, formats = shapes[db]
        model = eval02.ossie(db, tables, ({}, []), {})
        model["description"] = f"BIRD's {db} training database (CC BY-SA 4.0)."
        model["nonportable_extensions"] = [
            {
                "vendor_name": "neuron",
                "data": {"certified_terms": list(formats), "formats": formats},
            }
        ]
        (OUT / f"{db}.ossie.yaml").write_text(
            "# Written by scripts/build_eval05.py from BIRD's training databases (CC BY-SA 4.0).\n"
            + yaml.safe_dump(model, sort_keys=False, allow_unicode=True, width=100),
            encoding="utf-8",
        )
        source = eval02.source(db, "bird", tables)
        source["description"] = f"BIRD's {db} training database, for EVAL-05."
        sources.append(source)
    dataset = {
        "version": "eval05-1",
        "licence": "CC BY-SA 4.0",
        "source": "huggingface.co/datasets/birdsql/bird23-train-filtered",
        "seed": SEED,
        "usable": len(pool),
        "usable_with_format": sum(bool(c["formats_compared"]) for c in pool),
        "cases": cases,
    }
    (OUT / "cases.json").write_text(
        json.dumps(dataset, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (OUT / "sources.json").write_text(
        json.dumps({"sources": sources}, indent=1) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("folder", type=Path)
    build(parser.parse_args().folder)
