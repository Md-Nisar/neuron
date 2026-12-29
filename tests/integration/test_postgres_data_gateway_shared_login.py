"""One read-only login for a workspace's own database (ADR 0024 decision 5; DG-05.02)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import SecretStr
from tests.integration.test_postgres_data_gateway_onboard import (  # noqa: F401 - the fixture
    _PASSWORD,
    Shop,
    shop,
)

from neuron_agent.data_gateway import onboard
from neuron_agent.data_gateway.executor import Executor, NotHardened, Rows
from neuron_agent.data_gateway.sources import SourceConfig, load_sources
from neuron_agent.data_gateway.validator import validate

pytestmark = [pytest.mark.integration, pytest.mark.postgres]


@pytest.fixture
def plain(shop: Shop) -> Shop:  # noqa: F811
    """An ordinary database: no row-level security, and a login that may only read."""
    shop.admin(
        "ALTER TABLE orders NO FORCE ROW LEVEL SECURITY",
        "ALTER TABLE orders DISABLE ROW LEVEL SECURITY",
        "REVOKE {role} FROM {login}",
        "GRANT SELECT ON orders TO {login}",
        "CREATE SCHEMA other",
        "CREATE TABLE other.stock (id integer)",
    )
    return shop


def _shared(shop: Shop) -> SourceConfig:  # noqa: F811
    return shop.source(roles={}, logins={"workspace": shop.login}, shared_login=True)


def _ask(source: SourceConfig) -> Rows:
    found = validate(
        "SELECT id FROM public.orders", source.catalog(), max_rows=10, source_id=source.source_id
    )
    assert found.statement is not None
    (role, login), *_ = source.logins.items()
    executor = Executor(source, {login: SecretStr(_PASSWORD)})
    try:
        return executor.run(found.statement, role=role, max_rows=10)
    finally:
        executor.close()


def test_a_read_only_login_gets_an_answer(plain: Shop) -> None:
    source = _shared(plain)
    assert _ask(source).rows == [(1,)]
    report = onboard.check(source, lambda *_: SecretStr(_PASSWORD))
    assert not report.problems


@pytest.mark.parametrize(
    "grant",
    [
        ("ALTER ROLE {login} SUPERUSER",),
        ("ALTER ROLE {login} BYPASSRLS",),
        ("ALTER ROLE {login} CREATEROLE",),
        ("ALTER ROLE {role} BYPASSRLS", "GRANT {role} TO {login}"),
        ("GRANT pg_execute_server_program TO {login}",),
        ("GRANT pg_write_server_files TO {login}",),
        ("GRANT pg_read_server_files TO {login}",),
        ("GRANT INSERT ON orders TO {login}",),
        ("GRANT UPDATE (region) ON orders TO {login}",),
        # A table the source does not use, by a grant, as its owner, through a group whose rights
        # the login does not inherit, and through PostgreSQL's own role for writing everything.
        ("GRANT USAGE ON SCHEMA other TO {login}", "GRANT DELETE ON other.stock TO {login}"),
        ("GRANT USAGE ON SCHEMA other TO {login}", "ALTER TABLE other.stock OWNER TO {login}"),
        (
            "GRANT USAGE ON SCHEMA other TO {role}",
            "GRANT TRUNCATE ON other.stock TO {role}",
            "GRANT {role} TO {login}",
        ),
        ("GRANT USAGE ON SCHEMA other TO {login}", "ALTER SCHEMA other OWNER TO {login}"),
        ("CREATE VIEW seen AS SELECT * FROM orders", "GRANT UPDATE ON seen TO {login}"),
        ("GRANT pg_write_all_data TO {login}",),
        ("GRANT INSERT ON orders TO PUBLIC",),
    ],
    ids=lambda grant: grant[-1],
)
def test_a_login_that_may_do_more_runs_nothing(plain: Shop, grant: tuple[str, ...]) -> None:
    plain.admin(*grant)
    try:
        with pytest.raises(NotHardened):
            _ask(_shared(plain))
        assert onboard.check(_shared(plain), lambda *_: SecretStr(_PASSWORD)).problems
    finally:
        plain.admin(
            "ALTER TABLE other.stock OWNER TO CURRENT_USER",
            "ALTER SCHEMA other OWNER TO CURRENT_USER",
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"roles": {"reader": "a"}},
        {"logins": {"a": "b"}},
        {"logins": {"workspace": "a", "b": "b"}},
        {"value_scope": {"columns": ["region"], "visible_in": "public.orders"}},
    ],
)
def test_a_shared_login_is_the_sources_only_role(plain: Shop, changes: dict[str, object]) -> None:
    with pytest.raises(ValueError, match=r"shared login"):
        plain.source(**{"roles": {}, "logins": {"workspace": "a"}, "shared_login": True, **changes})


def test_an_operator_source_still_needs_row_level_security(plain: Shop, tmp_path: Path) -> None:
    source = plain.source(roles={"reader": plain.login}, logins={plain.login: plain.login})
    with pytest.raises(NotHardened):
        _ask(source)
    listed = tmp_path / "sources.json"
    listed.write_text(json.dumps({"sources": [_shared(plain).model_dump(mode="json")]}))
    with pytest.raises(ValueError, match="shared_login"):
        load_sources(listed)
