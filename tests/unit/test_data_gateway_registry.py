"""The source registry, login passwords and readiness (DG-01.07, #684), without a database."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from tests.data_gateway_support import ACME, gateway

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway import validator
from neuron_agent.data_gateway.app import create_app
from neuron_agent.data_gateway.executor import Executor
from neuron_agent.data_gateway.sources import Egress, SourceConfig, load_sources

REGISTRY = Path(__file__).resolve().parents[2] / "deploy" / "acme" / "sources.json"
DATABASE = {"host": "db", "dbname": "acme"}


def _connected(**changes: Any) -> dict[str, Any]:
    return {
        "source_id": "acme",
        "title": "Acme",
        "description": "",
        "roles": {"analyst": "acme_analyst"},
        "database": DATABASE,
        "logins": {"acme_analyst": "acme_login_analyst"},
        "tables": {"acme.complaints": {"complaint_id": {"type": "bigint"}}},
        **changes,
    }


def _settings(**values: Any) -> DataGatewaySettings:
    return DataGatewaySettings(_env_file=None, **values)  # type: ignore[call-arg]


def test_the_shipped_acme_registry_loads_with_safe_defaults() -> None:
    acme = load_sources(REGISTRY)["acme"]
    assert acme.database is not None and acme.database.sslmode == "verify-full"
    assert acme.egress is Egress.SCHEMA_ONLY
    assert set(acme.roles.values()) == set(acme.logins)
    complaints = acme.catalog().tables["acme.complaints"]
    assert complaints["zip_code"].tag is validator.Tag.PII


@pytest.mark.parametrize(
    "changes",
    [
        {"logins": {}},  # a data role with no login of its own
        {"tables": {}},
        {"tables": {"complaints": {"x": {"type": "int"}}}},  # unqualified table
        {"roles": {"analyst": "Acme Analyst"}},
        {"logins": {"acme_analyst": "login; DROP"}},
        {"database": {**DATABASE, "sslmode": "allow"}},
        {"statement_timeout_ms": 0},
        {"egress": "everything"},
        {"password": "in the file"},
    ],
)
def test_incomplete_or_unsafe_sources_are_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        SourceConfig.model_validate(_connected(**changes))


def test_passwords_come_only_from_secret_files(tmp_path: Path) -> None:
    (tmp_path / "acme__acme_login_analyst").write_text("from-file\n")
    (tmp_path / "acme__acme_login_empty").write_text("\n")
    settings = _settings(secrets_dir=tmp_path)
    password = settings.login_password("acme", "acme_login_analyst")
    assert password is not None and password.get_secret_value() == "from-file"
    assert "from-file" not in repr(password)
    assert settings.login_password("acme", "acme_login_empty") is None
    assert settings.login_password("acme", "acme_login_other") is None
    assert _settings().login_password("acme", "acme_login_analyst") is None


def test_a_connected_source_without_a_password_stops_the_start() -> None:
    source = SourceConfig.model_validate(_connected())
    with pytest.raises(ValueError, match="no password"):
        create_app(_settings(), sources={"acme": source})


def test_only_the_validator_makes_validated_sql() -> None:
    with pytest.raises(TypeError):
        validator.ValidatedSql("DELETE FROM acme.complaints", object())
    source = SourceConfig.model_validate(_connected())
    executor = Executor(source, {"acme_login_analyst": SecretStr("x")})
    with pytest.raises(TypeError):
        executor.run("SELECT 1", role="acme_analyst", max_rows=1)  # type: ignore[arg-type]


def test_an_executor_needs_a_database_and_every_password() -> None:
    with pytest.raises(ValueError):
        Executor(ACME, {})
    with pytest.raises(ValueError):
        Executor(SourceConfig.model_validate(_connected()), {})


class _Reachable:
    def __init__(self, ok: bool) -> None:
        self.ok = ok

    def reachable(self) -> bool:
        return self.ok


@pytest.mark.parametrize(("ok", "status"), [(True, 200), (False, 503)])
def test_ready_checks_every_source(ok: bool, status: int) -> None:
    app = create_app(_settings(), sources={}, executors={"acme": _Reachable(ok)})  # type: ignore[dict-item]
    assert TestClient(app).get("/health/ready").status_code == status
    assert gateway().get("/health/ready").status_code == 200  # no connected sources
