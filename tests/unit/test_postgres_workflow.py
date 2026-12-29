from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

_FILE = Path(".github/workflows/postgres-integration.yml")
_PIN = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


def _job() -> dict[str, Any]:
    workflow = yaml.safe_load(_FILE.read_text("utf-8"))
    assert workflow["permissions"] == {"contents": "read"}
    job: dict[str, Any] = workflow["jobs"]["postgres-integration"]
    return job


def test_push_is_limited_to_main() -> None:
    workflow = yaml.safe_load(_FILE.read_text("utf-8"))
    assert workflow[True]["push"] == {"branches": ["main"]}  # PRs run via pull_request only
    assert "pull_request" in workflow[True]


def test_postgres_job_guards() -> None:
    job = _job()
    assert job["runs-on"] == "ubuntu-latest"
    assert 0 < job["timeout-minutes"] <= 30
    assert "services" not in job  # the server is started by a step, with TLS on
    assert re.fullmatch(
        r"pgvector/pgvector:0\.8\.7-pg16@sha256:[0-9a-f]{64}", job["env"]["POSTGRES_IMAGE"]
    )
    assert job["env"]["APP_TEST_POSTGRES_DSN"].startswith("postgresql://")
    assert "secrets." not in _FILE.read_text("utf-8")  # no provider key reaches the job
    runs = "\n".join(s.get("run", "") for s in job["steps"])
    assert "OPENAI_API_KEY" in runs  # fails when a provider key is present
    assert "pytest -m 'postgres and not eval'" in runs  # live-model tests carry no postgres marker
    assert "--junitxml" in runs
    assert "scripts/require_postgres_tests.py" in runs


def test_postgres_job_actions_are_sha_pinned() -> None:
    uses = [s["uses"] for s in _job()["steps"] if "uses" in s]
    assert uses
    for ref in uses:
        assert _PIN.match(ref), ref


def test_postgres_marker_is_registered_and_applied() -> None:
    assert '"postgres:' in Path("pyproject.toml").read_text("utf-8")
    source = Path("tests/integration/test_postgres_checkpointer.py").read_text("utf-8")
    assert "pytest.mark.postgres" in source


def _report(tmp_path: Path, xml: str) -> Path:
    path = tmp_path / "junit.xml"
    path.write_text(xml, "utf-8")
    return path


def test_junit_check_requires_executed_tests(tmp_path: Path) -> None:
    from scripts.require_postgres_tests import check

    suite = '<testsuite tests="{t}" skipped="{s}" failures="0"/>'
    for wrap in ("{}", "<testsuites>{}</testsuites>"):
        ran = _report(tmp_path, wrap.format(suite.format(t=5, s=0)))
        assert check(ran) is None
        assert check(_report(tmp_path, wrap.format(suite.format(t=0, s=0)))) is not None
        assert check(_report(tmp_path, wrap.format(suite.format(t=5, s=1)))) is not None


def test_junit_check_main_exit_codes(tmp_path: Path) -> None:
    from scripts.require_postgres_tests import main

    ok = _report(tmp_path, '<testsuites><testsuite tests="5" skipped="0"/></testsuites>')
    assert main(["x", str(ok)]) == 0
    bad = _report(tmp_path, '<testsuite tests="5" skipped="5"/>')
    assert main(["x", str(bad)]) == 1


def test_postgres_runs_with_tls_and_the_tests_require_it() -> None:
    job = _job()
    start = next(s for s in job["steps"] if s.get("name") == "Start Postgres with TLS")
    run = start["run"]
    assert '"$POSTGRES_IMAGE"' in run
    assert "-c ssl=on" in run
    assert "ssl_cert_file" in run
    assert "ssl_key_file" in run
    assert "pg_isready -h 127.0.0.1" in run  # not the socket-only init server
    # The container's postgres user (999) must reach the key: the 0700 temp dir is opened up.
    assert 'chmod 755 "$certs"' in run
    assert "chown 999:999" in run
    assert "chmod 600" in run
    assert job["steps"].index(start) < next(
        i
        for i, s in enumerate(job["steps"])
        if "pytest -m 'postgres and not eval'" in s.get("run", "")
    )
    assert job["env"]["APP_TEST_POSTGRES_REQUIRE_TLS"] == "1"
    tls_test = Path("tests/integration/test_postgres_roles.py").read_text("utf-8")
    assert "APP_TEST_POSTGRES_REQUIRE_TLS" in tls_test


def _change_check() -> dict[str, Any]:
    workflow = yaml.safe_load(_FILE.read_text("utf-8"))
    job: dict[str, Any] = workflow["jobs"]["changes"]
    assert job["if"] == "github.event_name == 'pull_request'"  # main always runs the tests
    assert job["steps"][0]["with"]["fetch-depth"] == 2  # the base, to diff against
    return job


def test_a_docs_or_web_only_pull_request_skips_and_anything_else_runs() -> None:
    run = _change_check()["steps"][1]["run"]
    match = re.search(r"grep -qvE '([^']+)'", run)
    assert match
    pattern = re.compile(match.group(1))

    def runs(*changed: str) -> bool:
        # The tests run when any changed file falls outside the skipped paths.
        return any(not pattern.search(path) for path in changed)

    assert not runs("docs/ROADMAP.md", "README.md", "web/src/App.tsx", "keycloak-theme/x.ftl")
    assert runs("README.md", "src/neuron_agent/knowledge/store.py")
    assert runs("src/neuron_agent/prompts/system/main.md")  # Markdown below the top level counts
    assert runs("tests/integration/test_postgres_checkpointer.py")
    assert runs("uv.lock")
    assert runs(".github/workflows/postgres-integration.yml")
    assert "set -euo pipefail" in run  # a failed diff fails the step, never skips the tests
    assert "git diff --no-renames --name-only" in run  # a move out of src/ lists src/ too
    assert '[ -z "$changed" ] ||' in run  # an empty diff runs the tests


def test_the_tests_run_unless_the_change_check_says_skip() -> None:
    job = _job()
    assert job["needs"] == "changes"
    # A failed or skipped check leaves the output empty, which runs the tests (fail closed).
    assert job["if"] == "${{ !cancelled() && needs.changes.outputs.run != 'false' }}"
    assert not [s for s in job["steps"] if "steps.changes" in str(s.get("if", ""))]
