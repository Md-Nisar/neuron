"""The C2 deployment check fails when a private Auto Ontology port answers (DG-03.04, #705)."""

from __future__ import annotations

import socket
from collections.abc import Iterator

import pytest
from scripts import auto_ontology_ports_check as check


@pytest.fixture
def listening() -> Iterator[int]:
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    yield server.getsockname()[1]
    server.close()


def test_it_fails_when_a_private_port_answers(listening: int) -> None:
    assert check.main(["check", "127.0.0.1", str(listening)]) == 1


def test_it_passes_when_none_answers(listening: int) -> None:
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()  # bound once, now nothing listens on it
    assert check.main(["check", "127.0.0.1", str(port)]) == 0


def test_the_defaults_are_the_reviews_private_ports() -> None:
    assert check.PRIVATE == (3001, 3002, 3003, 5050, 5432)
