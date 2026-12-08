# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Load Acme's database from the frozen CFPB slice (DG-01.01, ADR 0016 gate 3).

    ACME_ADMIN_DSN=postgresql://postgres:...@127.0.0.1:5433/postgres \\
        uv run python scripts/acme_load.py [database]

Checks the slice against tests/fixtures/acme/manifest.json, then creates (or recreates) the
database (default `acme`) and applies deploy/acme/sql in order, COPYing the slice in between.
ACME_ADMIN_DSN must be a superuser connection; the database it names is only used to create
Acme's database, which is never Neuron's application database.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import sys
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "acme"
SQL_DIR = ROOT / "deploy" / "acme" / "sql"
FORBIDDEN_DATABASES = {"neuron", "postgres", "template0", "template1"}


def checked_slice() -> tuple[Path, dict[str, object]]:
    manifest = json.loads((FIXTURE / "manifest.json").read_text())
    path = FIXTURE / str(manifest["slice"])
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != manifest["slice_sha256"]:
        raise SystemExit(f"slice hash {digest} does not match the manifest")
    return path, manifest


def load(admin_dsn: str, database: str, *, auto_ontology: bool = False) -> int:
    if database in FORBIDDEN_DATABASES:
        raise SystemExit(f"refusing to load Acme into {database!r}")
    slice_path, manifest = checked_slice()
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        name = sql.Identifier(database)
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        admin.execute(sql.SQL("CREATE DATABASE {}").format(name))
    target = make_conninfo(admin_dsn, dbname=database)
    with psycopg.connect(target) as conn:
        for script in ("01_schema.sql", "02_regions.sql"):
            conn.execute((SQL_DIR / script).read_text())
        with (
            gzip.open(slice_path, "rb") as data,
            conn.cursor().copy(
                "COPY acme_stage.raw FROM STDIN WITH (FORMAT csv, HEADER true)"
            ) as copy,
        ):
            while chunk := data.read(1 << 16):
                copy.write(chunk)
        scripts = ["03_normalise.sql", "04_hardening.sql", "05_planted.sql"]
        if auto_ontology:  # sources.auto_ontology.json's "sample_values" variant only (DG-03.04)
            scripts.append("06_auto_ontology.sql")
        for script in scripts:
            conn.execute((SQL_DIR / script).read_text())
        row = conn.execute("SELECT count(*) FROM acme.complaints").fetchone()
        loaded = row[0] if row else 0
        if loaded != manifest["rows"]:
            raise SystemExit(f"loaded {loaded} complaints, manifest says {manifest['rows']}")
    print(f"acme loaded into {database}: {loaded} complaints, slice {manifest['slice_sha256']}")
    return 0


def main(argv: list[str]) -> int:
    dsn = os.environ.get("ACME_ADMIN_DSN")
    if not dsn:
        raise SystemExit("set ACME_ADMIN_DSN to a superuser connection string")
    args = [a for a in argv[1:] if a != "--auto-ontology"]
    return load(dsn, args[0] if args else "acme", auto_ontology="--auto-ontology" in argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
