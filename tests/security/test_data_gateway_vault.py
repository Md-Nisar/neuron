"""Workspaces' database passwords are unreadable without the key and their place (DG-05.05)."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from pathlib import Path

import pytest
from pydantic import SecretStr

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway import main, store
from neuron_agent.data_gateway.sources import load_sources
from neuron_agent.data_gateway.vault import Binding, Unreadable, Vault

A, B = SecretStr("a1" * 32), SecretStr("b2" * 32)
PASSWORD = SecretStr("correct horse")
PLACE = Binding("ws_" + "0" * 32, "company:1", "db.example.com", 5432, "shop", "reader", "PEM")


def test_the_password_comes_back_and_is_not_in_what_is_stored() -> None:
    vault = Vault({"k1": A}, "k1")
    key_id, sealed = vault.seal(PASSWORD, PLACE)
    assert key_id == "k1"
    assert PASSWORD.get_secret_value().encode() not in sealed
    assert vault.open(key_id, sealed, PLACE) == PASSWORD
    assert vault.seal(PASSWORD, PLACE)[1] != sealed


def test_no_error_or_repr_shows_what_is_kept() -> None:
    assert "example.com" not in repr(PLACE) and "company:1" not in repr(PLACE)
    with pytest.raises(ValueError, match="not valid text") as refused:
        Vault({"k1": A}, "k1").seal(SecretStr("hidden\ud800"), PLACE)
    assert refused.value.__suppress_context__


@pytest.mark.parametrize(
    "change",
    [
        {"source_id": "ws_" + "1" * 32},
        {"owner": "company:2"},
        {"host": "db.example.org"},
        {"port": 5433},
        {"dbname": "other"},
        {"username": "writer"},
        {"ca_pem": "OTHER"},
        {"ca_pem": None},
        # Characters moved between two fields.
        {"dbname": "shopr", "username": "eader"},
    ],
    ids=str,
)
def test_it_does_not_open_for_another_place(change: dict[str, object]) -> None:
    vault = Vault({"k1": A}, "k1")
    key_id, sealed = vault.seal(PASSWORD, PLACE)
    with pytest.raises(Unreadable):
        vault.open(key_id, sealed, replace(PLACE, **change))  # type: ignore[arg-type]


def test_it_does_not_open_after_any_byte_changes() -> None:
    vault = Vault({"k1": A}, "k1")
    key_id, sealed = vault.seal(PASSWORD, PLACE)
    for at in range(len(sealed)):
        changed = bytes([*sealed[:at], sealed[at] ^ 1, *sealed[at + 1 :]])
        with pytest.raises(Unreadable):
            vault.open(key_id, changed, PLACE)
    for cut in (b"", sealed[:12], sealed[:-1]):
        with pytest.raises(Unreadable):
            vault.open(key_id, cut, PLACE)


def test_old_values_open_beside_a_new_key_and_not_without_theirs() -> None:
    key_id, sealed = Vault({"k1": A}, "k1").seal(PASSWORD, PLACE)
    both = Vault({"k1": A, "k2": B}, "k2")
    assert both.open(key_id, sealed, PLACE) == PASSWORD
    assert both.seal(PASSWORD, PLACE)[0] == "k2"
    with pytest.raises(Unreadable):
        Vault({"k2": B}, "k2").open(key_id, sealed, PLACE)
    with pytest.raises(Unreadable):
        both.open("k2", sealed, PLACE)  # the other key's name on this value


@pytest.mark.parametrize(
    ("keys", "writing"),
    [
        ({}, "k1"),
        ({"k1": A}, "k2"),
        ({"k1": SecretStr("")}, "k1"),
        ({"k1": SecretStr("a1" * 16)}, "k1"),
        ({"k1": SecretStr("z" * 64)}, "k1"),
        ({"k1": A, "k2": SecretStr("short")}, "k1"),
        ({"K-1": A}, "K-1"),
    ],
)
def test_a_missing_or_unusable_key_stops_it(keys: dict[str, SecretStr], writing: str) -> None:
    with pytest.raises(ValueError, match="key") as refused:
        Vault(keys, writing)
    assert "short" not in str(refused.value)


def test_the_keys_are_read_from_secret_files(tmp_path: Path) -> None:
    (tmp_path / "_sources_key_k1").write_text(A.get_secret_value() + "\n")
    (tmp_path / "_sources_key_k2").write_text("")
    (tmp_path / "_audit_password").write_text("x")
    settings = DataGatewaySettings(_env_file=None, secrets_dir=tmp_path)  # type: ignore[call-arg]
    assert settings.sources_keys() == {"k1": A, "k2": SecretStr("")}


def test_rekeying_refuses_without_its_settings_and_shows_no_secret(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "_sources_password").write_text("login-password")
    (tmp_path / "_sources_key_k1").write_text("too-short")
    for dsn in (None, "host=secret-host dbname=x", "host=secret-host password=x", "secret-host"):
        settings = DataGatewaySettings(  # type: ignore[call-arg]
            _env_file=None, secrets_dir=tmp_path, sources_dsn=dsn, sources_key_id="k1"
        )
        assert main.rekey_sources(settings) == 2
    said = "".join(capsys.readouterr())
    assert "too-short" not in said and "secret-host" not in said and "login-password" not in said


def test_rekeying_an_unreachable_store_names_no_host(
    tmp_path: Path, capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "_CONNECT_TIMEOUT", 1)
    monkeypatch.setattr(logging.getLogger("psycopg.pool"), "disabled", False)  # put back after
    (tmp_path / "_sources_password").write_text("login-password")
    (tmp_path / "_sources_key_k1").write_text(A.get_secret_value())
    settings = DataGatewaySettings(  # type: ignore[call-arg]
        _env_file=None,
        secrets_dir=tmp_path,
        sources_dsn="host=127.0.0.1 port=1 user=secret-login dbname=x",
        sources_key_id="k1",
    )
    assert main.rekey_sources(settings) == 2
    said = "".join(capfd.readouterr())
    assert "refused: stopped" in said
    assert "secret-login" not in said and "127.0.0.1" not in said


def test_a_sources_file_cannot_take_a_workspaces_id(tmp_path: Path) -> None:
    listed = tmp_path / "sources.json"
    source = {"source_id": "ws_abc", "title": "T", "description": ""}
    listed.write_text(json.dumps({"sources": [source]}))
    with pytest.raises(ValueError, match="ws_"):
        load_sources(listed)
