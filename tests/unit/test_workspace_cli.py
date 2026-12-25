"""The operator's `workspace` command line (WS-03.01, WS-04.03): checked before any database."""

from __future__ import annotations

import uuid

import pytest

from neuron_agent.config.settings import Settings
from neuron_agent.persistence import cli

_CREATE = ["workspace", "create", "--name", "Acme", "--owner-subject", "s1", "--owner-name", "Asha"]


@pytest.mark.parametrize(
    "argv",
    [
        ["workspace"],
        _CREATE[:-2],
        ["workspace", "verify", *_CREATE[2:]],
        ["setup", "--name", "Acme"],
        ["setup", "--confirm"],
        ["workspace", "suspend"],
        ["workspace", "resume", "--id", "acme"],
        ["workspace", "suspend", "--id", str(uuid.uuid4()), "--name", "Acme"],
        [*_CREATE, "--id", str(uuid.uuid4())],
        ["workspace", "set-owner", "--id", str(uuid.uuid4())],
        ["workspace", "set-owner", "--member-id", str(uuid.uuid4())],
        ["workspace", "suspend", "--id", str(uuid.uuid4()), "--member-id", str(uuid.uuid4())],
    ],
)
def test_the_options_go_with_the_command(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        cli.main(argv)
    assert caught.value.code == 2


def test_it_refuses_while_company_workspaces_are_off(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(env="test"))
    monkeypatch.setattr(cli, "configure_logging", lambda **_: None)
    with pytest.raises(SystemExit) as caught:
        cli.main(_CREATE)
    assert caught.value.code == 1
    assert "APP_WORKSPACES_ENABLED" in capsys.readouterr().err
