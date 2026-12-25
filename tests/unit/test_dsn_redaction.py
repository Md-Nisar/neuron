"""The database password never reaches logs or exception text (issue #204)."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator

import pytest
from psycopg import OperationalError, ProgrammingError, connect
from psycopg.conninfo import conninfo_to_dict
from psycopg_pool import PoolTimeout
from pydantic import SecretStr

from neuron_agent.config.settings import Settings
from neuron_agent.persistence import cli, dsn_redaction
from neuron_agent.persistence.checkpointer import build_persistence
from neuron_agent.persistence.dsn_redaction import DsnRedactionFilter

pytestmark = pytest.mark.anyio

_PASSWORD = "Zq7-distinctive-pw-204"  # noqa: S105 - fake, test only
# libpq rejects this URI and echoes all of it, password included, in the error message.
_MALFORMED_DSN = f"postgresql://neuron:{_PASSWORD}@[::1:5432/neuron"


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.text: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.text.append(self.format(record))


@pytest.fixture
def captured() -> Iterator[_Capture]:
    handler = _Capture()
    root = logging.getLogger()
    previous = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    yield handler
    root.removeHandler(handler)
    root.setLevel(previous)
    for name in ("psycopg", "psycopg.pool"):
        target = logging.getLogger(name)
        for f in [f for f in target.filters if isinstance(f, DsnRedactionFilter)]:
            target.removeFilter(f)


def _settings(dsn: str) -> Settings:
    return Settings(
        env="test",
        checkpointer="postgres",
        postgres_dsn=SecretStr(dsn),
        postgres_pool_timeout_seconds=1,
        openai_api_key=None,
    )


@pytest.mark.parametrize("password", ["pw-%zz-204", "pw@%zz-204", "pw/%zz-204", "pw 204"])
def test_a_password_that_libpq_quotes_on_its_own_is_redacted(password: str) -> None:
    dsn = f"postgresql://neuron:{password}@localhost/neuron"
    with pytest.raises(ProgrammingError) as error:
        conninfo_to_dict(dsn)
    assert "204" in str(error.value)
    assert "204" not in DsnRedactionFilter(dsn).redact(str(error.value))


@pytest.mark.parametrize(
    "userinfo",
    ["neuron:first@second-204", "neuron:first@second%2D204", "neuron@tenant:12,second-204"],
)
def test_a_password_that_spills_into_the_host_is_redacted(userinfo: str) -> None:
    dsn = f"postgresql://{userinfo}@127.0.0.1:1/neuron"
    with pytest.raises(OperationalError) as error:
        connect(dsn, connect_timeout=2)
    assert "second-204" in str(error.value)
    assert "second-204" not in DsnRedactionFilter(dsn).redact(str(error.value))


async def test_failed_pool_connect_never_logs_the_password(captured: _Capture) -> None:
    persistence = build_persistence(_settings(_MALFORMED_DSN))
    assert persistence.pool is not None
    errors: list[str] = []
    await persistence.pool.open(wait=False)
    try:
        async with persistence.pool.connection():
            pass
    except PoolTimeout as exc:
        errors.append(repr(exc))
    finally:
        await persistence.pool.close()

    output = "\n".join(captured.text)
    assert "error connecting" in output  # the failure was logged, just without the secret
    assert _PASSWORD not in output
    assert all(_PASSWORD not in e for e in errors)


async def test_unreachable_host_failure_never_logs_the_password(captured: _Capture) -> None:
    persistence = build_persistence(
        _settings(f"postgresql://neuron:{_PASSWORD}@127.0.0.1:1/neuron")
    )
    assert persistence.pool is not None
    await persistence.pool.open(wait=False)
    try:
        with pytest.raises(PoolTimeout):
            async with persistence.pool.connection():
                pass
    finally:
        await persistence.pool.close()
    assert _PASSWORD not in "\n".join(captured.text)


def test_filter_scrubs_message_args_and_exception_text() -> None:
    redactor = DsnRedactionFilter(f"host=h user=u password='{_PASSWORD}'")
    try:
        raise ValueError(f"bad conninfo password={_PASSWORD}")
    except ValueError:
        exc_info = sys.exc_info()
    record = logging.LogRecord(
        "psycopg.pool",
        logging.WARNING,
        __file__,
        1,
        "failed: %s",
        (f"://u:{_PASSWORD}@h",),
        exc_info,
    )
    redactor.filter(record)
    rendered = logging.Formatter().format(record)
    assert _PASSWORD not in rendered
    assert "***" in rendered


def test_setup_cli_failure_never_prints_the_password(
    capsys: pytest.CaptureFixture[str], captured: _Capture
) -> None:
    settings = _settings(_MALFORMED_DSN)
    with pytest.raises(SystemExit):
        cli._setup(settings, rotate_identity_key=False)
    seen = capsys.readouterr()
    assert _PASSWORD not in seen.out + seen.err + "\n".join(captured.text)


def test_a_second_install_keeps_redacting_the_first_dsn() -> None:
    first = "postgresql://u:first-pw-1234@h/db"  # noqa: S105
    second = "postgresql://u:second-pw-5678@h/db"  # noqa: S105
    dsn_redaction.install_dsn_redaction(first)
    redactor = dsn_redaction.install_dsn_redaction(second)
    text = redactor.redact(f"{first} and {second} first-pw-1234 second-pw-5678")
    assert "first-pw-1234" not in text
    assert "second-pw-5678" not in text


@pytest.mark.parametrize("password", ["p/w", "p@w", "p:w", "p#w", "a/b@c:d#e"])
def test_the_uri_fallback_redacts_awkward_passwords(password: str) -> None:
    redactor = DsnRedactionFilter()  # no configured DSN: only the regex fallbacks apply
    text = redactor.redact(f"invalid URI postgresql://user:{password}@host:5432/db")
    for part in password.replace("@", " ").replace("/", " ").split():
        assert f":{part}@" not in text
    assert password not in text
