"""`check-source` and `draft-source` against a database laid out like a partner's (DG-01.19)."""

from __future__ import annotations

import json
import os
import secrets
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from pydantic import SecretStr
from tests.integration.test_postgres_acme import acme  # noqa: F401 - the shared fixture
from tests.integration.test_postgres_data_gateway_executor import _source as acme_source

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway import main, onboard
from neuron_agent.data_gateway.app import create_app
from neuron_agent.data_gateway.executor import connect, not_hardened, set_role
from neuron_agent.data_gateway.sources import SourceConfig

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

_DSN = os.environ.get("APP_TEST_POSTGRES_DSN", "")
_PASSWORD = secrets.token_urlsafe(16)


class Shop:
    """A database an application owns, with one data role and its login."""

    def __init__(self) -> None:
        tag = uuid.uuid4().hex[:8]
        self.database, self.owner = f"shop_{tag}", f"shop_owner_{tag}"
        self.role, self.login = f"shop_reader_{tag}", f"shop_login_{tag}"

    def admin(self, *statements: str) -> None:
        with psycopg.connect(make_conninfo(_DSN, dbname=self.database), autocommit=True) as conn:
            for statement in statements:
                conn.execute(
                    statement.format(owner=self.owner, role=self.role, login=self.login).encode()
                )

    def source(self, **changes: Any) -> SourceConfig:
        server = urlsplit(_DSN)
        return SourceConfig.model_validate(
            {
                "source_id": "shop",
                "title": "Shop",
                "description": "",
                "roles": {"reader": self.role},
                "logins": {self.role: self.login},
                "database": {
                    "host": server.hostname or "localhost",
                    "port": server.port or 5432,
                    "dbname": self.database,
                    "sslmode": "disable",
                },
                "tables": {
                    "public.orders": {
                        "id": {"type": "integer"},
                        "region": {"type": "text", "tag": "category"},
                    }
                },
                **changes,
            }
        )

    def check(self, **changes: Any) -> onboard.Report:
        return onboard.check(self.source(**changes), lambda *_: SecretStr(_PASSWORD))


@pytest.fixture
def shop() -> Iterator[Shop]:
    if not _DSN:
        pytest.skip("APP_TEST_POSTGRES_DSN is not set")
    made = Shop()
    names = {
        "db": sql.Identifier(made.database),
        "owner": sql.Identifier(made.owner),
        "role": sql.Identifier(made.role),
        "login": sql.Identifier(made.login),
        "password": sql.Literal(_PASSWORD),
    }
    with psycopg.connect(_DSN, autocommit=True) as admin:
        for statement in (
            "CREATE ROLE {owner} NOLOGIN",
            "CREATE ROLE {role} NOLOGIN",
            "CREATE ROLE {login} LOGIN NOINHERIT PASSWORD {password} IN ROLE {role}",
            "CREATE DATABASE {db}",
        ):
            admin.execute(sql.SQL(statement).format(**names))  # type: ignore[arg-type]
    try:
        made.admin(
            "CREATE TABLE orders (id integer, region text, note text, tags text[])",
            "INSERT INTO orders VALUES (1, 'EAST', 'secret note', '{{}}')",
            "ALTER TABLE orders OWNER TO {owner}",
            "ALTER TABLE orders ENABLE ROW LEVEL SECURITY",
            "ALTER TABLE orders FORCE ROW LEVEL SECURITY",
            "CREATE TABLE scope (role_name name, region text)",
            "GRANT SELECT ON orders, scope TO {role}",
            "CREATE POLICY app ON orders TO {owner} USING (true) WITH CHECK (true)",
            "CREATE POLICY scoped ON orders FOR SELECT TO {role} USING (region IN"
            " (SELECT s.region FROM scope s WHERE s.role_name = current_user))",
        )
        yield made
    finally:
        with psycopg.connect(_DSN, autocommit=True) as admin:
            for statement in (
                "DROP DATABASE {db} WITH (FORCE)",
                "DROP ROLE {login}",
                "DROP ROLE {role}",
                "DROP ROLE {owner}",
            ):
                admin.execute(sql.SQL(statement).format(**names))  # type: ignore[arg-type]


def _tls_only(report: onboard.Report) -> bool:
    return not report.problems and [w[:7] for w in report.warnings] == ["sslmode"]


def test_a_prepared_source_has_nothing_to_report(
    shop: Shop,
    acme: tuple[str, str],  # noqa: F811
) -> None:
    assert _tls_only(shop.check())
    database, password = acme
    assert _tls_only(onboard.check(acme_source(database), lambda *_: SecretStr(password)))


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ("ALTER TABLE orders NO FORCE ROW LEVEL SECURITY", "not enabled and forced"),
        ("GRANT INSERT ON orders TO {role}", "may write to it"),
        ("GRANT UPDATE (region) ON orders TO {role}", "may write to it"),
        ("GRANT TRUNCATE ON orders TO {login}", "may write to it"),
        ("ALTER ROLE {role} BYPASSRLS", "bypasses row-level security"),
        ("ALTER ROLE {login} BYPASSRLS", "bypasses row-level security"),
    ],
)
def test_what_the_check_fails_the_gateway_refuses(shop: Shop, change: str, problem: str) -> None:
    shop.admin(change)
    assert any(problem in found for found in shop.check().problems)
    source = shop.source()
    assert source.database is not None
    with connect(source.database, shop.login, SecretStr(_PASSWORD), timeout_ms=1000) as conn:
        set_role(conn, shop.source(), shop.role)
        assert not_hardened(conn, source.tables)


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ("GRANT {owner} TO {login}", "may also act as"),
        ("REVOKE SELECT ON orders FROM {role}", "may not read it"),
        ("ALTER TABLE orders DROP COLUMN id", "public.orders.id: not in the database"),
        ("ALTER TABLE orders ALTER id TYPE text", "declared integer but is text"),
        ("ALTER TABLE orders RENAME TO sales", "public.orders: not in the database"),
        (
            "CREATE POLICY s ON orders FOR SELECT TO {role}"
            " USING (region = current_setting('app.region', true))",
            "reads a session setting",
        ),
        ("REVOKE {role} FROM {login}", "not a member of its data role"),
        ("ALTER ROLE {login} PASSWORD 'other'", "wrong password"),
    ],
)
def test_other_problems_are_named(shop: Shop, change: str, problem: str) -> None:
    shop.admin(change)
    assert any(problem in found for found in shop.check().problems)


@pytest.mark.parametrize(
    ("change", "warning"),
    [
        ("CREATE POLICY open ON orders FOR SELECT TO PUBLIC USING (true)", "depends on no column"),
        ("CREATE POLICY open ON orders USING (1 = 1)", "depends on no column"),
        ("DROP POLICY scoped ON orders", "no policy lets role"),
        ("DROP POLICY app ON orders", "has no policy for SELECT, INSERT, UPDATE, DELETE"),
    ],
)
def test_what_may_be_meant_is_a_warning(shop: Shop, change: str, warning: str) -> None:
    shop.admin(change)
    report = shop.check()
    assert not report.problems
    assert any(warning in found for found in report.warnings)


def test_the_owner_is_warned_before_row_security_is_forced(shop: Shop) -> None:
    shop.admin(
        "DROP POLICY app ON orders",
        "ALTER TABLE orders NO FORCE ROW LEVEL SECURITY",
        "ALTER TABLE orders DISABLE ROW LEVEL SECURITY",
    )
    assert any(f"owner {shop.owner}" in found for found in shop.check().warnings)


def _files(shop: Shop, folder: Path, monkeypatch: pytest.MonkeyPatch, *, tables: bool) -> None:
    entry = shop.source().model_dump(mode="json", exclude_unset=True)
    if not tables:
        del entry["tables"]
    (folder / "sources.json").write_text(json.dumps({"sources": [entry]}))
    (folder / f"shop__{shop.login}").write_text(_PASSWORD)
    monkeypatch.setenv("APP_DATA_GATEWAY_SOURCES_FILE", str(folder / "sources.json"))
    monkeypatch.setenv("APP_DATA_GATEWAY_SECRETS_DIR", str(folder))


def _run(*argv: str) -> int:
    with pytest.raises(SystemExit) as stopped:
        main.main(list(argv))
    assert isinstance(stopped.value.code, int)
    return stopped.value.code


def test_a_dead_database_leaves_the_other_source_working(shop: Shop, tmp_path: Path) -> None:
    good = shop.source()
    assert good.database is not None
    dead = good.model_copy(
        update={"source_id": "dead", "database": good.database.model_copy(update={"port": 1})}
    )
    for source in ("shop", "dead"):
        (tmp_path / f"{source}__{shop.login}").write_text(_PASSWORD)
    settings = DataGatewaySettings(_env_file=None, secrets_dir=tmp_path)  # type: ignore[call-arg]

    def ready(*sources: SourceConfig) -> int:
        app = create_app(settings, sources={s.source_id: s for s in sources})
        return TestClient(app).get("/health/ready").status_code

    assert ready(dead) == 503
    assert ready(dead, good) == 200


def test_the_check_command_exits_by_what_it_found(
    shop: Shop,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _files(shop, tmp_path, monkeypatch, tables=True)
    assert _run("check-source", "--source", "shop") == 0
    assert "0 problems, 1 warnings" in capsys.readouterr().out
    shop.admin("GRANT DELETE ON orders TO {role}")
    assert _run("check-source", "--source", "shop") == 1
    shown = capsys.readouterr()
    assert "FAIL public.orders" in shown.out
    assert _PASSWORD not in shown.out + shown.err


def test_a_name_cannot_forge_a_line_of_the_report(
    shop: Shop,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _files(shop, tmp_path, monkeypatch, tables=True)
    shop.admin('CREATE POLICY "x\n0 problems\x1b[2J" ON orders USING (true)')
    _run("check-source", "--source", "shop")
    shown = capsys.readouterr().out
    assert "\x1b" not in shown
    assert "0 problems" not in shown.splitlines()


def test_a_draft_holds_names_and_types_and_no_row(
    shop: Shop,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    shop.admin("CREATE TABLE payroll (salary integer)", 'CREATE TABLE "Odd" (id integer)')
    shop.admin('GRANT SELECT ON "Odd" TO {role}')
    _files(shop, tmp_path, monkeypatch, tables=False)
    assert _run("draft-source", "--source", "shop", "--schema", "public") == 0
    shown = capsys.readouterr()
    tables = json.loads(shown.out)["tables"]
    assert set(tables) == {"public.orders", "public.scope"}  # not payroll: no grant
    assert tables["public.orders"] == {
        "id": {"type": "integer"},
        "region": {"type": "text"},
        "note": {"type": "text"},
        "tags": {"type": "text[]"},
    }
    assert "region, note, tags" in shown.err
    assert "public.Odd: skipped" in shown.err
    assert "secret note" not in shown.out + shown.err
    assert _PASSWORD not in shown.out + shown.err
    shop.source(tables=tables)  # what it printed loads
    assert _run("draft-source", "--source", "shop", "--schema", "nowhere") == 2
