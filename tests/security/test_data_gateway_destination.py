"""Where a customer's database may be (ADR 0024 decision 6; DG-05.03)."""

from __future__ import annotations

import ipaddress
import socket
import ssl

import certifi
import pytest
from pydantic import ValidationError

from neuron_agent.config.data_gateway import DataGatewaySettings
from neuron_agent.data_gateway.destination import Destination
from neuron_agent.errors.base import AuthorizationError

PUBLIC = "93.184.216.34"


class _Dns:
    """Answers in turn, the last one for good, and notes each address connected to."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *answers: list[str]) -> None:
        self.answers, self.dialled = list(answers), list[str]()
        monkeypatch.setattr(socket, "getaddrinfo", self._resolve)
        monkeypatch.setattr(socket, "create_connection", self._connect)

    def _resolve(self, host: str, port: int, **_: object) -> list[tuple[object, ...]]:
        found = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return [(0, 0, 0, "", (address, port)) for address in found]

    def _connect(self, address: tuple[str, int], timeout: float) -> str:
        self.dialled.append(address[0])
        return "connected"


@pytest.mark.parametrize(
    "host",
    [
        "93.184.216.34",
        "2606:2800:220:1::1",
        "[::1]",
        "0x7f.1",
        "2130706433",
        "127.1",
        "a.example.com,b.example.com",
        "/var/run/postgresql",
        "@abstract",
        "localhost",
        "db.localhost",
        "db",
        "db.example.com.",
        "db.example.com\n",
        "db.example.com port=1",
        "postgresql://db.example.com",
        "DB.example.com",
        "dé.example.com",
        "",
        "a" * 64 + ".example.com",
        "a." * 127 + "example",
    ],
)
def test_the_host_is_one_public_name(host: str) -> None:
    with pytest.raises(ValueError, match="host"):
        Destination(host, 5432)


@pytest.mark.parametrize(
    "address",
    [
        "10.0.0.5",
        "172.17.0.1",
        "192.168.1.1",
        "127.0.0.1",
        "0.0.0.0",  # noqa: S104 - refused
        "100.64.0.1",
        "169.254.169.254",
        "::1",
        "fd00:ec2::254",
        "fe80::1",
        "::ffff:10.0.0.5",
        "64:ff9b::a00:5",
        "2002:a00:5::1",
        "64:ff9b:1::a00:5",
        "2001::1",  # Teredo
        "::10.0.0.5",
        "fec0::1",
        "224.0.0.1",
        "168.63.129.16",  # Azure's platform address
    ],
)
def test_a_name_with_any_address_that_is_not_public_is_refused(
    address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    dns = _Dns(monkeypatch, [PUBLIC, address])
    with pytest.raises(AuthorizationError):
        Destination("db.example.com", 5432).dial()
    assert not dns.dialled


def test_a_name_that_changes_never_reaches_the_new_private_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dns = _Dns(monkeypatch, [PUBLIC], ["10.0.0.5"])
    destination = Destination("db.example.com", 5432)
    destination.dial()
    with pytest.raises(AuthorizationError):
        destination.dial()
    assert dns.dialled == [PUBLIC]  # the address, not the name, which would be resolved again


@pytest.mark.parametrize("address", [PUBLIC, f"::ffff:{PUBLIC}"])
def test_the_operators_refused_networks_hold_for_any_name(
    address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    dns = _Dns(monkeypatch, [address])
    refused = (ipaddress.ip_network("93.184.216.0/24"),)
    for host in ("api.neuron.test", "alias.example.com"):
        with pytest.raises(AuthorizationError):
            Destination(host, 5432, refused).dial()
        with pytest.raises(AuthorizationError):
            Destination(host, 5432, refused, allow_private=True).dial()
    assert not dns.dialled


def test_local_tests_can_allow_private_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    dns = _Dns(monkeypatch, ["127.0.0.1"])
    Destination("localhost", 5432, allow_private=True).dial()
    assert dns.dialled == ["127.0.0.1"]


def test_the_next_address_is_tried_when_one_does_not_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _Dns(monkeypatch, [f"93.184.216.{n}" for n in range(1, 9)])
    tried = []

    def refuse(address: tuple[str, int], timeout: float) -> None:
        tried.append(address[0])
        raise ConnectionRefusedError

    monkeypatch.setattr(socket, "create_connection", refuse)
    with pytest.raises(ConnectionRefusedError):
        Destination("db.example.com", 5432).dial()
    assert tried == ["93.184.216.1", "93.184.216.2", "93.184.216.3"]


def test_the_public_cas_are_installed() -> None:
    context = ssl.create_default_context(cadata=certifi.contents())
    assert len(context.get_ca_certs()) > 50


@pytest.mark.parametrize("env", ["staging", "production"])
def test_staging_and_production_do_not_start_with_private_addresses_allowed(
    env: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_DATA_GATEWAY_ENV", env)
    with pytest.raises(ValidationError, match="WORKSPACE_ALLOW_PRIVATE_ADDRESSES"):
        DataGatewaySettings(_env_file=None, workspace_allow_private_addresses=True)


def test_the_refused_networks_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "APP_DATA_GATEWAY_WORKSPACE_REFUSED_NETWORKS", '["203.0.113.0/24", "2001:db8::/32"]'
    )
    found = DataGatewaySettings(_env_file=None).workspace_refused_networks
    assert [str(network) for network in found] == ["203.0.113.0/24", "2001:db8::/32"]
