"""`draft-verified`'s audit login: configured apart from the server's, never inline (DG-04.04)."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import SecretStr

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway.audit import AnswerCheck

_DSN = "host=audit dbname=audit user=gateway_audit_reader"


@pytest.mark.parametrize("extra", ["password=x", "passfile=/tmp/p", "service=audit"])
def test_the_reader_dsn_never_names_a_password(extra: str) -> None:
    with pytest.raises(ValueError, match="must not name a password"):
        AnswerCheck(f"{_DSN} {extra}", SecretStr("pw"), verify_tls=False)


def test_the_reader_dsn_must_verify_tls_when_asked() -> None:
    with pytest.raises(ValueError, match="verify the database's certificate"):
        AnswerCheck(f"{_DSN} sslmode=require", SecretStr("pw"), verify_tls=True)
    AnswerCheck(f"{_DSN} sslmode=verify-full", SecretStr("pw"), verify_tls=True)


def test_the_reader_settings_come_from_the_environment_and_the_secrets_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_DATA_GATEWAY_AUDIT_READER_DSN", "")
    assert DataGatewaySettings(_env_file=None).audit_reader_dsn is None  # type: ignore[call-arg]
    (tmp_path / "_audit_reader_password").write_text("reader-pw\n")
    monkeypatch.setenv("APP_DATA_GATEWAY_AUDIT_READER_DSN", _DSN)
    settings = DataGatewaySettings(_env_file=None, secrets_dir=tmp_path)  # type: ignore[call-arg]
    assert settings.audit_reader_dsn == _DSN
    password = settings.audit_reader_password()
    assert password is not None and password.get_secret_value() == "reader-pw"
