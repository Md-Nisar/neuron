"""The store of workspaces' data sources (ADR 0024 decision 2; DG-05.05)."""

from __future__ import annotations

import os
import secrets
import uuid
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from pydantic import SecretStr

from neuron_agent.data_gateway.auth import Workspace
from neuron_agent.data_gateway.store import NotStored, SourceStore, StoredSource, owner_of
from neuron_agent.data_gateway.vault import Unreadable, Vault

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

_DSN = os.environ.get("APP_TEST_POSTGRES_DSN", "")
SCHEMA = Path(__file__).resolve().parents[2] / "deploy" / "data_gateway" / "sources.sql"
A, B = SecretStr("a1" * 32), SecretStr("b2" * 32)
OURS = Workspace(company_id=str(uuid.uuid4()), role="admin")
THEIRS = Workspace(company_id=str(uuid.uuid4()), role="owner")
PERSON = Workspace(owner_key="c" * 64)
PASSWORD = SecretStr("correct horse")


class Database:
    def __init__(self, name: str, password: str) -> None:
        self.admin_dsn = make_conninfo(_DSN, dbname=name)
        params = conninfo_to_dict(_DSN)
        params.pop("password", None)
        self.dsn = make_conninfo(
            **{**params, "dbname": name, "user": "gateway_sources_writer"}  # type: ignore[arg-type]
        )
        self.password = SecretStr(password)
        self.stores: list[SourceStore] = []

    def store(self, keys: dict[str, SecretStr], writing: str) -> SourceStore:
        made = SourceStore(self.dsn, self.password, Vault(keys, writing), verify_tls=False)
        self.stores.append(made)
        return made

    def admin(self, statement: str, *values: object) -> None:
        with psycopg.connect(self.admin_dsn, autocommit=True) as conn:
            conn.execute(statement.encode(), values or None)


@pytest.fixture
def database() -> Iterator[Database]:
    if not _DSN:
        pytest.skip("APP_TEST_POSTGRES_DSN is not set")
    name, password = f"sources_test_{uuid.uuid4().hex[:8]}", secrets.token_urlsafe(16)
    with psycopg.connect(_DSN, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    made = Database(name, password)
    try:
        made.admin("CREATE TABLE public.elsewhere (id integer)")
        for _ in range(2):  # the script can be run again
            made.admin(SCHEMA.read_text())
        made.admin(f"ALTER ROLE gateway_sources_writer PASSWORD '{password}'")
        yield made
    finally:
        for store in made.stores:
            store.close()
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def _add(store: SourceStore, workspace: Workspace = OURS) -> StoredSource:
    source_id = store.add(
        workspace,
        title="Shop",
        host="db.example.com",
        port=5432,
        dbname="shop",
        username="reader",
        ca_pem=None,
        password=PASSWORD,
        most=10,
    )
    assert source_id is not None
    found = store.get(workspace, source_id)
    assert found is not None
    return found


def test_a_source_is_its_owners_only(database: Database) -> None:
    store = database.store({"k1": A}, "k1")
    for owner in (OURS, PERSON):
        source = _add(store, owner)
        assert store.password(owner, source) == PASSWORD
        assert store.get(THEIRS, source.source_id) is None
        assert not store.delete(THEIRS, source.source_id)
        assert store.delete(owner, source.source_id)
        assert store.get(owner, source.source_id) is None


def test_the_password_is_nowhere_in_the_database(database: Database) -> None:
    store = database.store({"k1": A}, "k1")
    first, second = _add(store), _add(store)
    assert first.password != second.password
    assert PASSWORD.get_secret_value() not in repr(first)
    with psycopg.connect(database.admin_dsn) as admin:
        rows = admin.execute("SELECT s::text, password FROM gateway_sources.sources s").fetchall()
    for text, sealed in rows:
        assert PASSWORD.get_secret_value() not in text
        assert PASSWORD.get_secret_value().encode() not in sealed


def test_a_row_moved_to_another_owner_or_server_does_not_open(database: Database) -> None:
    store = database.store({"k1": A}, "k1")
    source = _add(store)
    database.admin("UPDATE gateway_sources.sources SET owner = %s", owner_of(THEIRS))
    moved = store.get(THEIRS, source.source_id)
    assert moved is not None
    # The row claiming its old owner changes nothing: the caller's workspace is what counts.
    for row in (moved, replace(moved, owner=source.owner)):
        with pytest.raises(Unreadable):
            store.password(THEIRS, row)
    database.admin(
        "UPDATE gateway_sources.sources SET owner = %s, host = 'evil.example.com'", source.owner
    )
    pointed = store.get(OURS, source.source_id)
    assert pointed is not None
    with pytest.raises(Unreadable):
        store.password(OURS, pointed)


def test_a_new_key_takes_over_and_the_command_can_be_stopped_and_run_again(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = database.store({"k1": A}, "k1")
    ids = [_add(old).source_id for _ in range(3)]
    both = database.store({"k1": A, "k2": B}, "k2")
    seal, calls = both._vault.seal, []

    def stops_at_the_second(*args: object) -> object:
        calls.append(args)
        if len(calls) == 2:
            raise ConnectionError
        return seal(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(both._vault, "seal", stops_at_the_second)
    with pytest.raises(ConnectionError):
        both.rekey()
    for source_id in ids:  # one is on the new key, two on the old: all open
        source = both.get(OURS, source_id)
        assert source is not None and both.password(OURS, source) == PASSWORD
    assert both.rekey() == (2, [])
    assert both.rekey() == (0, [])
    new = database.store({"k2": B}, "k2")
    for source_id in ids:
        source = new.get(OURS, source_id)
        assert source is not None and new.password(OURS, source) == PASSWORD


def test_rekeying_names_what_does_not_open_and_goes_on(database: Database) -> None:
    lost, kept = database.store({"k0": B}, "k0"), database.store({"k1": A}, "k1")
    unreadable = _add(lost).source_id
    _add(kept)
    new = database.store({"k1": A, "k2": SecretStr("d4" * 32)}, "k2")
    assert new.rekey() == (1, [unreadable])


def test_a_deleted_sources_id_is_not_given_out_again(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = database.store({"k1": A}, "k1")
    source = _add(store)
    assert store.delete(OURS, source.source_id)
    monkeypatch.setattr(secrets, "token_hex", lambda _: source.source_id.removeprefix("ws_"))
    with pytest.raises(NotStored) as refused:
        _add(store)
    assert refused.value.__suppress_context__ and not str(refused.value)


def test_running_the_script_again_takes_back_what_the_login_gained(database: Database) -> None:
    extra = f"extra_{uuid.uuid4().hex[:8]}"
    database.admin(f"CREATE ROLE {extra}")
    try:
        database.admin(f"GRANT {extra} TO gateway_sources_writer")
        database.admin("GRANT CREATE ON SCHEMA public, gateway_sources TO gateway_sources_writer")
        database.admin(SCHEMA.read_text())
        with psycopg.connect(
            database.dsn, password=database.password.get_secret_value(), autocommit=True
        ) as conn:
            for statement in (
                f"SET ROLE {extra}",
                "CREATE TABLE public.mine (id integer)",
                "CREATE TABLE gateway_sources.mine (id integer)",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement.encode())
    finally:
        database.admin(f"DROP ROLE {extra}")


def test_the_login_can_use_only_its_schema(database: Database) -> None:
    with psycopg.connect(
        database.dsn, password=database.password.get_secret_value(), autocommit=True
    ) as conn:
        for statement in (
            "SELECT * FROM public.elsewhere",
            "CREATE TABLE public.mine (id integer)",
            "CREATE TABLE gateway_sources.mine (id integer)",
            "CREATE TEMP TABLE mine (id integer)",
            "CREATE SCHEMA mine",
            "DELETE FROM gateway_sources.ids",
            "UPDATE gateway_sources.ids SET source_id = source_id",
            "TRUNCATE gateway_sources.sources",
            "ALTER TABLE gateway_sources.sources DISABLE TRIGGER ALL",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement.encode())
