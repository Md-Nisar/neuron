"""Context drift gate (`scripts/check_context_drift.py`, DG-04.01, #713)."""

from __future__ import annotations

import io

import pytest
from scripts import check_context_drift as check

SCHEMA = "deploy/acme/sql/01_schema.sql"


def _run(monkeypatch: pytest.MonkeyPatch, changed: list[str], body: str = "") -> int:
    monkeypatch.setattr("sys.stdin", io.StringIO("\n".join(changed) + "\n"))
    monkeypatch.setenv("PR_BODY", body)
    return check.main()


def test_a_schema_change_alone_fails_and_names_the_files(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(monkeypatch, [SCHEMA, "README.md"]) == 1
    out = capsys.readouterr().out
    assert "::error::acme" in out
    assert SCHEMA in out
    assert "Context unchanged:" in out


@pytest.mark.parametrize("context", check.SOURCES[0].context)
def test_a_schema_change_with_a_context_change_passes(
    monkeypatch: pytest.MonkeyPatch, context: str
) -> None:
    assert _run(monkeypatch, [SCHEMA, context]) == 0


def test_the_owner_reason_lets_it_pass_and_is_printed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    body = "## Summary\nGrants only.\n\nContext unchanged: role grants, no column changes\n"
    assert _run(monkeypatch, [SCHEMA], body) == 0
    assert "role grants, no column changes" in capsys.readouterr().out


@pytest.mark.parametrize(
    "body",
    ["", "Context unchanged:", "Context unchanged:  ", "Context unchanged:\nnext line", "ok"],
)
def test_an_empty_or_missing_reason_does_not_count(
    monkeypatch: pytest.MonkeyPatch, body: str
) -> None:
    assert _run(monkeypatch, [SCHEMA], body) == 1


def test_changes_outside_any_schema_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run(monkeypatch, ["deploy/acme/acme.ossie.yaml", "src/x.py"]) == 0
    assert _run(monkeypatch, []) == 0


def test_a_lookalike_path_is_not_the_schema() -> None:
    assert check.drifted(["deploy/acme/sql_notes.md", "deploy/acme/sqlx/a.sql"]) == {}


def test_a_reason_is_one_printable_line() -> None:
    assert check.reason("Context unchanged: grants\r::error::x\nmore") == "grants"
    assert check.reason("Context unchanged: a\x1b[31mb") == "a[31mb"
    assert check.reason("Context unchanged: " + "x" * 500) == "x" * 200


def test_a_long_reason_line_is_read_quickly() -> None:
    assert check.reason("Context unchanged: a" + " \t" * 30000 + "!") is not None


def test_a_non_ascii_schema_file_counts() -> None:
    assert check.drifted(["deploy/acme/sql/é.sql"]) == {"acme": ["deploy/acme/sql/é.sql"]}
