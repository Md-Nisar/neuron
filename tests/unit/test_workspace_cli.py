"""The operator's `workspace create` command line (WS-03.01): checked before any database."""

from __future__ import annotations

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
