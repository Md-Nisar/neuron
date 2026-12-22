"""Build EVAL-02 (#814): BIRD Mini-Dev questions on three of its PostgreSQL databases.

    uv run python scripts/build_eval02.py fetch DIR   # download, checked by SHA-256
    uv run python scripts/build_eval02.py build DIR   # needs APP_TEST_POSTGRES_DSN
    uv run python scripts/build_eval02.py heldout DIR # the same, for `HELDOUT`

`fetch` takes BIRD Mini-Dev's 2026 annotations (questions, evidence, gold SQL) and its PostgreSQL
schema file from the Hugging Face dataset at a pinned revision, and the databases from the layer
of BIRD's PostgreSQL image that holds their `pg_dump` files, by its digest. Every file is checked
against the hash pinned here. The download is data: nothing in it is run except the dumps, which
`pg_restore` loads.

`build` loads the three databases (`load`, which the live harness uses too), runs every gold
query, keeps those that return 1 to 50 rows (the gateway returns at most 50), and samples 25 per
database with a fixed seed. It writes to `tests/fixtures/data_gateway/eval02/`: the cases with
the rows each gold query returned, a source registry, and a semantic model per database written
from BIRD's own column descriptions. The databases are not committed: a run needs `fetch` first.

`heldout` writes `HELDOUT`: every other question on the three databases whose gold query returns
1 to 50 rows, with the same sources and models (DG-02.22).

The data are CC BY-SA 4.0 (BIRD Mini-Dev's dataset card); the fixture directory says so.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import io
import json
import os
import random
import re
import shutil
import subprocess  # nosec B404 - pg_restore, with fixed arguments
import sys
import tarfile
import urllib.request
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg
import yaml  # type: ignore[import-untyped]
from psycopg import sql
from psycopg.conninfo import make_conninfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.acme_questions import rows_json  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "tests/fixtures/data_gateway/eval02"
HF = "https://huggingface.co/datasets/birdsql/bird_mini_dev/resolve"
REVISION = "5b256b5a9c17478f06ed6912612e9a14d17065c8"
FILES = {
    "data/mini_dev_postgresql.jsonl": (
        "ff8b561724d8e643bc906434e9e612cc43a782a385764f1c288ffe82c73cbc2c"
    ),
    "baseline_inference/schemas/postgresql.json": (
        "32b57c6e29601c6b6da629f38472c63b057279a14c4bb2678a20d4663a1d0799"
    ),
}
IMAGE = "3036197201/bird-mini-dev-postgresql"
DUMPS_LAYER = "sha256:0b89a082050526e9fd97e0402c0322036ad8f3f61de7157ce4812c0b4412f826"
DUMPS = {
    "superhero": "6edb6808648027a537396a1baf5083de5d8913bae9c701d69a5d9c1e0a259914",
    "toxicology": "b98f8942d8aa7146cda1a3165ceda22f01f21c41d67538756df3d7b585f9d445",
    "formula_1": "a5a57ed7ea0d7874b9fceaeaf90cfbb8d713cc33e762bbb77db12c379fb2bd49",
}
SEED = 20261215
# Dropped by the audit of every sampled case's expected answer (the fixture README):
# BIRD's question 259 asks for the finish in the circuit's local clock time, but `races.time` is
# UTC (Baku 2017 started at 17:00 local, recorded 13:00), so its key is the UTC time.
# The held-out set's audit (DG-02.22) dropped 288 and 290 for the same reason: each asks for a
# local start time, but its key reads `races.time`.
AUDITED_OUT = {259, 288, 290}
PER_DATABASE = 25
HELDOUT = "heldout-1.json"
MAX_ROWS = 50
DATATYPES = {
    "text": "String",
    "character varying": "String",
    "integer": "Integer",
    "bigint": "Integer",
    "smallint": "Integer",
    "real": "Float",
    "double precision": "Float",
    "numeric": "Decimal",
    "date": "Date",
    "time without time zone": "Time",
    "timestamp without time zone": "DateTime",
    "boolean": "Boolean",
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _download(url: str, path: Path, headers: dict[str, str] | None = None) -> None:
    request = urllib.request.Request(url, headers=headers or {})  # noqa: S310 - fixed https URLs
    with urllib.request.urlopen(request) as reply, path.open("wb") as out:  # noqa: S310  # nosec B310
        shutil.copyfileobj(reply, out)


def fetch(folder: Path, dumps: dict[str, str] = DUMPS) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, sha in FILES.items():
        path = folder / Path(name).name
        _download(f"{HF}/{REVISION}/{name}", path)
        assert _sha256(path) == sha, f"{name} does not match its pinned hash"
    token_url = (
        f"https://auth.docker.io/token?service=registry.docker.io&scope=repository:{IMAGE}:pull"
    )
    with urllib.request.urlopen(token_url) as reply:  # noqa: S310  # nosec B310
        token = json.load(reply)["token"]
    layer = folder / "dumps-layer.tar.gz"
    _download(
        f"https://registry-1.docker.io/v2/{IMAGE}/blobs/{DUMPS_LAYER}",
        layer,
        {"Authorization": f"Bearer {token}"},
    )
    assert "sha256:" + _sha256(layer) == DUMPS_LAYER, "the dumps layer does not match its digest"
    with tarfile.open(layer) as tar:
        for db, sha in dumps.items():
            member = tar.extractfile(f"opt/bird/dumps/{db}.dump")
            assert member is not None
            data = member.read()
            assert hashlib.sha256(data).hexdigest() == sha, f"{db}.dump does not match its hash"
            (folder / f"{db}.dump").write_bytes(data)
    layer.unlink()


def _pg_restore() -> str:
    found = shutil.which("pg_restore") or max(glob.glob("/usr/lib/postgresql/*/bin/pg_restore"))
    return found


def load(dsn: str, database: str, folder: Path, dumps: dict[str, str] = DUMPS) -> None:
    """A new `database` holding each BIRD database in a schema of its name, read by its own
    data role `bird_<db>_reader` through the login `bird_<db>_login` (no password set here)."""
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    target = make_conninfo(dsn, dbname=database)
    for db, sha in dumps.items():
        dump = folder / f"{db}.dump"
        assert _sha256(dump) == sha, f"{dump} does not match its pinned hash"
        subprocess.run(  # noqa: S603  # nosec B603 - a fixed binary and our own arguments
            [_pg_restore(), "--no-owner", "--no-privileges", "--dbname", target, str(dump)],
            check=True,
        )
        with psycopg.connect(target, autocommit=True) as conn:
            conn.execute(sql.SQL("ALTER SCHEMA public RENAME TO {}").format(sql.Identifier(db)))
            conn.execute("CREATE SCHEMA public")
            reader, login = f"bird_{db}_reader", f"bird_{db}_login"
            for role, attributes in ((reader, "NOLOGIN"), (login, "LOGIN NOINHERIT")):
                exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
                if not exists.fetchone():
                    conn.execute(
                        sql.SQL("CREATE ROLE {} " + attributes).format(sql.Identifier(role))
                    )
            ident = sql.Identifier
            for statement in (
                "GRANT {} TO {}",
                "ALTER ROLE {1} SET default_transaction_read_only = on",
                "ALTER ROLE {1} SET statement_timeout = '15s'",
                "ALTER ROLE {1} CONNECTION LIMIT 10",
            ):
                conn.execute(sql.SQL(statement).format(ident(reader), ident(login)))
            conn.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(ident(db), ident(reader)))
            conn.execute(
                sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(
                    ident(db), ident(reader)
                )
            )
            conn.execute("ANALYZE")


@contextmanager
def scratch(
    name: str, folder: Path, dumps: dict[str, str]
) -> Iterator[tuple[psycopg.Connection[Any], list[dict[str, Any]], dict[str, str]]]:
    """A connection to a throwaway database holding `dumps`, with BIRD's questions and its
    schema notes per database. The database is dropped at the end."""
    dsn = os.environ["APP_TEST_POSTGRES_DSN"]
    database = f"{name}_build_{uuid.uuid4().hex[:8]}"
    load(dsn, database, folder, dumps)
    try:
        lines = (folder / "mini_dev_postgresql.jsonl").read_text(encoding="utf-8").splitlines()
        notes = json.loads((folder / "postgresql.json").read_text(encoding="utf-8"))
        with psycopg.connect(make_conninfo(dsn, dbname=database), autocommit=True) as conn:
            yield conn, [json.loads(line) for line in lines], notes
    finally:
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))


def gold_rows(conn: psycopg.Connection[Any], db: str, query: str) -> list[list[Any]]:
    """A gold query's rows, run as the database's reader in a read-only transaction."""
    with conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(f"bird_{db}_reader")))
        conn.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(db)))
        conn.execute("SET LOCAL statement_timeout = '30s'")
        return rows_json(list(conn.execute(query).fetchall()))


def _descriptions(schema_sql: str) -> dict[tuple[str, str], str]:
    """BIRD's description of each column, from the comments of its schema file, examples cut."""
    found: dict[tuple[str, str], str] = {}
    table = ""
    for line in schema_sql.splitlines():
        if start := re.match(r'CREATE TABLE "([^"]+)"', line):
            table = start.group(1)
        elif column := re.match(r'\s+"([^"]+)" [^-]*-- (.*)$', line):
            text = column.group(2).split("example:")[0].strip(" ;")
            if text and text.lower() != column.group(1).lower():
                found[(table, column.group(1))] = text
    return found


def _catalog(conn: psycopg.Connection[Any], db: str) -> dict[str, dict[str, str]]:
    rows = conn.execute(
        "SELECT table_name, column_name, data_type FROM information_schema.columns"
        " WHERE table_schema = %s ORDER BY table_name, ordinal_position",
        (db,),
    ).fetchall()
    tables: dict[str, dict[str, str]] = {}
    for table, column, kind in rows:
        tables.setdefault(table, {})[column] = kind
    return tables


def _keys(conn: psycopg.Connection[Any], db: str) -> tuple[dict[str, list[str]], list[Any]]:
    primary = conn.execute(
        "SELECT c.conrelid::regclass::text, array_agg(a.attname ORDER BY k.ord)"
        " FROM pg_constraint c, unnest(c.conkey) WITH ORDINALITY k(num, ord), pg_attribute a"
        " WHERE c.contype = 'p' AND a.attrelid = c.conrelid AND a.attnum = k.num"
        " AND c.connamespace = %s::regnamespace GROUP BY 1",
        (db,),
    ).fetchall()
    foreign = conn.execute(
        "SELECT c.conname, c.conrelid::regclass::text, c.confrelid::regclass::text,"
        " array(SELECT attname FROM pg_attribute WHERE attrelid = c.conrelid"
        "  AND attnum = ANY(c.conkey) ORDER BY array_position(c.conkey, attnum)),"
        " array(SELECT attname FROM pg_attribute WHERE attrelid = c.confrelid"
        "  AND attnum = ANY(c.confkey) ORDER BY array_position(c.confkey, attnum))"
        " FROM pg_constraint c WHERE c.contype = 'f' AND c.connamespace = %s::regnamespace"
        " ORDER BY 1",
        (db,),
    ).fetchall()
    bare = {name.split(".")[-1].strip('"'): list(cols) for name, cols in primary}
    return bare, foreign


def ossie(db: str, tables: dict[str, dict[str, str]], keys: Any, notes: Any) -> dict[str, Any]:
    primary, foreign = keys
    datasets = []
    for table, columns in tables.items():
        fields = []
        for column, kind in columns.items():
            field: dict[str, Any] = {"name": column, "expression": {"sql": column}}
            if kind in DATATYPES:
                field["datatype"] = DATATYPES[kind]
            if note := notes.get((table, column)):
                field["description"] = note
            fields.append(field)
        dataset: dict[str, Any] = {"name": table, "source": f"{db}.{table}", "fields": fields}
        if table in primary:
            dataset["primary_key"] = primary[table]
        datasets.append(dataset)
    relationships = [
        {
            "name": name,
            "from": source.split(".")[-1].strip('"'),  # `"order"`: a reserved word, quoted
            "to": target.split(".")[-1].strip('"'),
            "from_columns": list(fcols),
            "to_columns": list(tcols),
        }
        for name, source, target, fcols, tcols in foreign
    ]
    model: dict[str, Any] = {
        "version": "0.3.0.dev0",
        "name": f"bird_{db}",
        "description": f"BIRD Mini-Dev's {db} database (CC BY-SA 4.0).",
        "datasets": datasets,
    }
    if relationships:
        model["relationships"] = relationships
    return model


def source(db: str, database: str, tables: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Every text column is a `category`: BIRD's databases hold no personal data of the kind the
    gateway refuses, and an untagged text column could not be read at all."""
    return {
        "source_id": f"bird_{db}",
        "title": f"BIRD {db}",
        "description": f"BIRD Mini-Dev's {db} database, for EVAL-02.",
        "roles": {"reader": f"bird_{db}_reader"},
        "database": {"host": "localhost", "port": 5432, "dbname": database, "sslmode": "disable"},
        "logins": {f"bird_{db}_reader": f"bird_{db}_login"},
        "pii": "deny",
        "egress": "schema_only",
        "statement_timeout_ms": 10000,
        "tables": {
            f"{db}.{table}": {
                column: {"type": kind, **({"tag": "category"} if kind == "text" else {})}
                for column, kind in columns.items()
            }
            for table, columns in tables.items()
        },
        "semantic_model": f"{db}.ossie.yaml",
    }


def build(folder: Path) -> None:
    dsn = os.environ["APP_TEST_POSTGRES_DSN"]
    database = f"eval02_build_{uuid.uuid4().hex[:8]}"
    load(dsn, database, folder)
    questions = [json.loads(line) for line in (folder / "mini_dev_postgresql.jsonl").open()]
    notes_by_db = json.loads((folder / "postgresql.json").read_text())
    rng = random.Random(SEED)  # noqa: S311 - a reproducible sample, not a secret
    cases: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    try:
        with psycopg.connect(make_conninfo(dsn, dbname=database), autocommit=True) as conn:
            for db in DUMPS:
                usable = []
                for q in sorted(questions, key=lambda q: q["question_id"]):
                    if q["db_id"] == db:
                        rows = gold_rows(conn, db, q["SQL"])
                        if 1 <= len(rows) <= MAX_ROWS:
                            usable.append((q, rows))
                sample = sorted(rng.sample(usable, PER_DATABASE), key=lambda x: x[0]["question_id"])
                for q, rows in sample:
                    if q["question_id"] in AUDITED_OUT:
                        continue
                    cases.append({
                        "id": f"eval02-{len(cases) + 1:03d}",
                        "bird_question_id": q["question_id"],
                        "source_id": f"bird_{db}",
                        "question": q["question"],
                        "evidence": q["evidence"],
                        "difficulty": q["difficulty"],
                        "gold_sql": q["SQL"],
                        "expected": rows,
                    })  # fmt: skip
                tables = _catalog(conn, db)
                model = ossie(db, tables, _keys(conn, db), _descriptions(notes_by_db[db]))
                text = yaml.safe_dump(model, sort_keys=False, allow_unicode=True, width=100)
                (OUT / f"{db}.ossie.yaml").write_text(
                    "# Written by scripts/build_eval02.py from BIRD Mini-Dev's schema and column\n"
                    "# descriptions (CC BY-SA 4.0), examples left out.\n" + text,
                    encoding="utf-8",
                )
                sources.append(source(db, "bird", tables))
    finally:
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
    dataset = {
        "version": "eval02-1",
        "licence": "CC BY-SA 4.0",
        "source": f"huggingface.co/datasets/birdsql/bird_mini_dev@{REVISION}",
        "seed": SEED,
        "cases": cases,
    }
    out = io.StringIO()
    json.dump(dataset, out, indent=1, ensure_ascii=False)
    (OUT / "cases.json").write_text(out.getvalue() + "\n", encoding="utf-8")
    (OUT / "sources.json").write_text(
        json.dumps({"sources": sources}, indent=1) + "\n", encoding="utf-8"
    )


def heldout(folder: Path) -> None:
    """Every usable question the frozen set did not sample, nor the audit drop."""
    dsn = os.environ["APP_TEST_POSTGRES_DSN"]
    database = f"eval02_build_{uuid.uuid4().hex[:8]}"
    used = {c["bird_question_id"] for c in json.loads((OUT / "cases.json").read_text())["cases"]}
    load(dsn, database, folder)
    questions = [json.loads(line) for line in (folder / "mini_dev_postgresql.jsonl").open()]
    cases: list[dict[str, Any]] = []
    try:
        with psycopg.connect(make_conninfo(dsn, dbname=database), autocommit=True) as conn:
            for db in DUMPS:
                for q in sorted(questions, key=lambda q: q["question_id"]):
                    if q["db_id"] != db or q["question_id"] in used | AUDITED_OUT:
                        continue
                    rows = gold_rows(conn, db, q["SQL"])
                    if not 1 <= len(rows) <= MAX_ROWS:
                        continue
                    cases.append({
                        "id": f"eval02-h1-{len(cases) + 1:03d}",
                        "bird_question_id": q["question_id"],
                        "source_id": f"bird_{db}",
                        "question": q["question"],
                        "evidence": q["evidence"],
                        "difficulty": q["difficulty"],
                        "gold_sql": q["SQL"],
                        "expected": rows,
                    })  # fmt: skip
    finally:
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))
    dataset = {
        "version": "eval02-heldout-1",
        "licence": "CC BY-SA 4.0",
        "source": f"huggingface.co/datasets/birdsql/bird_mini_dev@{REVISION}",
        "cases": cases,
    }
    out = io.StringIO()
    json.dump(dataset, out, indent=1, ensure_ascii=False)
    (OUT / HELDOUT).write_text(out.getvalue() + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("step", choices=["fetch", "build", "heldout"])
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    {"fetch": fetch, "build": build, "heldout": heldout}[args.step](args.folder)


if __name__ == "__main__":
    main()
