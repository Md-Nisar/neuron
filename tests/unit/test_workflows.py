# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""ai-review and nightly-eval share one NVIDIA key and must not run together (issue #157)."""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Any

import yaml

from neuron_agent.evaluation import SUITES

WORKFLOWS = Path(".github/workflows")


def _load(name: str) -> dict[Any, Any]:
    loaded = yaml.safe_load((WORKFLOWS / name).read_text("utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _minutes(hhmm: str) -> int:
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


def test_both_workflows_use_the_same_secret_name_and_no_second_key() -> None:
    for name in ("ai-review.yml", "nightly-eval.yml"):
        text = (WORKFLOWS / name).read_text("utf-8")
        assert "secrets.NVIDIA_API_KEY" in text
        assert text.count("secrets.NVIDIA") == text.count("secrets.NVIDIA_API_KEY")
        assert "echo $NVIDIA" not in text
        assert 'echo "$NVIDIA' not in text


def test_ai_review_skips_during_the_nightly_window() -> None:
    nightly = _load("nightly-eval.yml")
    review = _load("ai-review.yml")
    cron = nightly[True]["schedule"][0]["cron"]
    minute, hour = (int(part) for part in cron.split()[:2])
    start_run = hour * 60 + minute
    # The jobs run one after another (RAG-09.05), so the window must cover all their caps.
    jobs = nightly["jobs"]
    assert jobs["live-eval"]["needs"] == "knowledge-retrieval"
    assert "needs" not in jobs["knowledge-retrieval"]
    # The agent evals run even when the retrieval job is skipped or fails.
    assert jobs["live-eval"]["if"] == "${{ !cancelled() }}"
    cap = sum(job["timeout-minutes"] for job in jobs.values())

    steps = review["jobs"]["review"]["steps"]
    guard = next(s for s in steps if s.get("id") == "window")
    window_start = _minutes(guard["env"]["NIGHTLY_WINDOW_START_UTC"])
    window_end = _minutes(guard["env"]["NIGHTLY_WINDOW_END_UTC"])
    # The window opens before the nightly starts and closes after its timeout.
    assert window_start <= start_run
    assert window_end >= start_run + cap
    # Every step after the guard is skipped, and the guard never fails the job.
    assert "exit 1" not in guard["run"]
    for step in steps:
        if step is not guard:
            assert step["if"] == "steps.window.outputs.skip != 'true'"
    # The review job never touches the nightly concurrency group, so neither can cancel or
    # replace the other.
    assert review["concurrency"]["group"].startswith("ai-review-")
    assert nightly["concurrency"]["group"] == "nightly-eval"
    assert nightly["concurrency"]["cancel-in-progress"] is False


def test_nightly_timeout_leaves_headroom_over_the_measured_run() -> None:
    cap = _load("nightly-eval.yml")["jobs"]["live-eval"]["timeout-minutes"]
    assert cap >= 74 + 30


def test_nightly_checks_the_model_before_the_evals_and_prints_only_a_status() -> None:
    steps = _load("nightly-eval.yml")["jobs"]["live-eval"]["steps"]
    names = [step.get("name", "") for step in steps]
    probe = steps[names.index("Check the model is reachable")]
    assert names.index("Check the model is reachable") < names.index("Run the live evals")
    assert probe["env"]["NVIDIA_API_KEY"] == "${{ secrets.NVIDIA_API_KEY }}"
    script = probe["run"]
    # The model comes from the workflow's APP_DEFAULT_MODEL, never a second copy of its name.
    assert "APP_DEFAULT_MODEL" in script
    # The response body can name the account or model; only the status code is printed.
    assert "-o /dev/null" in script
    assert "%{http_code}" in script
    # A lost model (404) reads as one, not as a bad key.
    assert '404) hint="the account has no access to this model' in script


def test_nightly_runs_every_suite_with_the_gated_ones_first() -> None:
    steps = _load("nightly-eval.yml")["jobs"]["live-eval"]["steps"]
    script = next(step for step in steps if step.get("name") == "Run the live evals")["run"]
    suites = re.findall(r"--suite (\w+)", script)
    # Named explicitly for the order, so a new suite must be added here too.
    assert sorted(suites) == sorted(SUITES)
    assert suites[:2] == ["security", "approval"]


def test_an_inconclusive_retrieval_run_is_a_warning_and_anything_else_must_execute() -> None:
    steps = _load("nightly-eval.yml")["jobs"]["knowledge-retrieval"]["steps"]
    script = next(step for step in steps if step.get("name") == "Require an executed gate")["run"]
    assert '.status == "inconclusive"' in script
    assert "::warning::" in script
    assert script.rstrip().endswith("scripts/require_postgres_tests.py knowledge-junit.xml")


def test_the_retrieval_gate_has_time_to_finish_a_paced_run() -> None:
    # pyproject.toml exits on the faulthandler timeout, so a limit under the paced calls fails
    # every complete run (#673); one over the job's own timeout would never fire.
    live = Path("tests/integration/test_live_knowledge_retrieval.py").read_text("utf-8")
    per_case = float(re.search(r"^SECONDS_PER_CASE = ([\d.]+)$", live, re.M).group(1))  # type: ignore[union-attr]
    job = _load("nightly-eval.yml")["jobs"]["knowledge-retrieval"]
    run = next(
        step["run"] for step in job["steps"] if "faulthandler_timeout" in step.get("run", "")
    )
    limit = int(re.search(r"faulthandler_timeout=(\d+)", run).group(1))  # type: ignore[union-attr]
    cases = json.loads(Path("tests/fixtures/knowledge_cases.json").read_text("utf-8"))["cases"]
    paced = sum(case["category"] == "answerable" for case in cases) * per_case
    assert paced * 1.5 <= limit < job["timeout-minutes"] * 60


def _uses_lines() -> list[tuple[str, str]]:
    found = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for line in path.read_text("utf-8").splitlines():
            stripped = line.strip().removeprefix("- ")
            if stripped.startswith("uses:"):
                found.append((path.name, stripped))
    return found


_PINNED = re.compile(r"^uses: [\w.-]+/[\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$")


def test_every_action_is_pinned_to_a_commit_sha_with_a_version_comment() -> None:
    uses = _uses_lines()
    assert uses
    for name, line in uses:
        if line.startswith(("uses: ./", "uses: docker://")):
            continue  # local and docker:// actions are out of scope
        assert _PINNED.match(line), f"{name}: {line}"


def test_the_pin_check_rejects_tag_and_branch_references() -> None:
    sha = "fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09"
    assert _PINNED.match(f"uses: actions/checkout@{sha} # v5.1.0")
    assert not _PINNED.match("uses: actions/checkout@v5")
    assert not _PINNED.match("uses: actions/checkout@main")
    assert not _PINNED.match(f"uses: actions/checkout@{sha}")


_SEGMENT = re.compile(r"&&|\|\||[;|]")
_UV_INSTALL = re.compile(r"\buv\b(?:\s+\S+)*?\s+(sync|run)\b")
_NPM_CI = re.compile(r"\bnpm\s+ci\b")
_UNLOCKED = re.compile(r"\buvx\b|\buv\s+(tool|pip)\b|\bnpx\b|\bnpm\s+(i|install|exec)\b")


def _install_problems(text: str) -> list[str]:
    """Commands that could resolve past the lockfile or run dependencies' install scripts (#726)."""
    problems = []
    for line in text.replace("\\\n", " ").splitlines():
        for segment in _SEGMENT.split(re.sub(r"(^|\s)#.*", "", line)):
            words = segment.split()
            command = " ".join(words)
            if (
                (_UV_INSTALL.search(command) and "--locked" not in words)
                or (_NPM_CI.search(command) and "--ignore-scripts" not in words)
                or _UNLOCKED.search(command)
            ):
                problems.append(command)
    return problems


def test_workflows_install_only_from_the_lockfiles_without_install_scripts() -> None:
    paths = sorted(WORKFLOWS.glob("*.y*ml"))
    assert paths
    for path in paths:
        assert _install_problems(path.read_text("utf-8")) == [], path.name


def test_the_install_check_rejects_unlocked_and_scripted_installs() -> None:
    bad = [
        "uv sync",
        "uv  run pytest",
        "uv --directory x sync",
        "uv sync && echo --locked",
        "npm ci",
        "npx playwright install",
        "npx",
        "uvx ruff",
        "uv pip install x",
        "uv tool run x",
        "npm install",
        "npm i x",
        "npm exec x",
    ]
    for command in bad:
        assert _install_problems(f"- run: {command}"), command
    good = (
        "uv sync --locked\nuv run \\\n  --locked pytest\nnpm ci --ignore-scripts\n# `uv sync` ran"
    )
    assert _install_problems(good) == []


def test_dependabot_covers_four_ecosystems_weekly_grouped_with_cooldown() -> None:
    config = yaml.safe_load(Path(".github/dependabot.yml").read_text("utf-8"))
    assert config["version"] == 2
    updates = {u["package-ecosystem"]: u for u in config["updates"]}
    assert set(updates) == {"uv", "github-actions", "docker", "npm"}
    for update in updates.values():
        assert update["schedule"]["interval"] == "weekly"
        assert update["cooldown"]["default-days"] == 7
        assert update["groups"]


def test_dependabot_skips_the_majors_langgraph_api_refuses() -> None:
    # Without these the weekly uv update fails to resolve and opens no pull request.
    config = yaml.safe_load(Path(".github/dependabot.yml").read_text("utf-8"))
    uv = next(u for u in config["updates"] if u["package-ecosystem"] == "uv")
    ignored = {entry["dependency-name"]: entry["versions"] for entry in uv["ignore"]}
    assert ignored == {"structlog": [">=26"], "sse-starlette": [">=4"]}


def test_nothing_auto_merges() -> None:
    forbidden = ("--auto", "auto-merge", "automerge", "gh pr merge")
    for path in sorted(WORKFLOWS.glob("*.yml")):
        text = path.read_text("utf-8").lower()
        for token in forbidden:
            assert token not in text, f"{path.name} contains {token}"
    dependabot = Path(".github/dependabot.yml").read_text("utf-8").lower()
    assert "auto-merge" not in dependabot
    assert "automerge" not in dependabot


def test_docker_build_workflow_only_builds() -> None:
    workflow = _load("docker-build.yml")
    text = (WORKFLOWS / "docker-build.yml").read_text("utf-8")
    assert workflow["permissions"] == {"contents": "read"}
    # Main is built by image-publish.yml; building it here as well was a second build per merge.
    assert set(workflow[True]) == {"pull_request"}
    paths = workflow[True]["pull_request"]["paths"]
    assert {"Dockerfile", ".dockerignore", "pyproject.toml", "uv.lock"} <= set(paths)
    job = workflow["jobs"]["docker-build"]
    assert job["timeout-minutes"] <= 20
    assert "secrets." not in text
    assert "docker login" not in text
    assert "login-action" not in text
    assert {"src/**", "tests/integration/test_image_layout.py"} <= set(paths)
    steps = job["steps"]
    named = {s["name"]: s for s in steps if "name" in s}
    build = named["Build image"]
    assert build["run"].count("docker build") == 1  # built once, then reused
    assert "-t neuron-test ." in build["run"]
    assert build["env"] == {"GIT_SHA": "${{ github.sha }}"}
    # Only labels are passed as build arguments, never anything secret-looking.
    assert re.findall(r'--build-arg "(\w+)=', text) == ["GIT_SHA", "VERSION"]
    smoke = named["Import smoke"]["run"]
    assert smoke.startswith("docker run --rm --entrypoint python neuron-test -c ")
    assert "-e " not in smoke
    assert "--env" not in smoke
    assert "-v " not in smoke
    layout = named["Image layout test"]["run"]
    assert "tests/integration/test_image_layout.py" in layout
    assert "-m docker" in layout
    stale = named["Build fails on a stale uv.lock"]["run"]
    assert "docker build" in stale
    assert "exit 1" in stale
    assert "needs to be updated" in stale
    assert "docker push" not in text
    assert "--push" not in text


# --- image-publish.yml (issue #140, ADR 0008 decision 6) -------------------------------------

_MAX_IGNORE_DAYS = 90


def _publish_jobs() -> dict[str, Any]:
    jobs = _load("image-publish.yml")["jobs"]
    assert isinstance(jobs, dict)
    return jobs


def _step_with(job: dict[str, Any], uses_prefix: str) -> dict[str, Any]:
    matches = [s for s in job["steps"] if str(s.get("uses", "")).startswith(uses_prefix)]
    assert len(matches) == 1, uses_prefix
    with_ = matches[0]["with"]
    assert isinstance(with_, dict)
    return with_


def test_image_publish_runs_only_on_pushes_to_main() -> None:
    workflow = _load("image-publish.yml")
    assert workflow[True] == {"push": {"branches": ["main"]}}
    assert workflow["permissions"] == {}
    for job in _publish_jobs().values():
        assert "permissions" in job  # every job states its own permissions
    assert _publish_jobs()["build-push"]["if"] == "github.ref == 'refs/heads/main'"
    # Pull requests are built, without a push, by docker-build.yml, which has no registry access.
    docker_build = (WORKFLOWS / "docker-build.yml").read_text("utf-8")
    assert "pull_request" in docker_build
    assert "packages:" not in docker_build


def test_image_publish_permissions_are_per_job_and_minimal() -> None:
    jobs = _publish_jobs()
    assert jobs["build-push"]["permissions"] == {"contents": "read", "packages": "write"}
    assert jobs["scan"]["permissions"] == {"contents": "read", "packages": "read"}
    assert jobs["attest"]["permissions"] == {
        "contents": "read",
        "packages": "write",
        "id-token": "write",
        "attestations": "write",
    }


def test_only_image_publish_holds_id_token_or_attestations_write() -> None:
    for path in sorted(WORKFLOWS.glob("*.yml")):
        if path.name == "image-publish.yml":
            continue
        text = path.read_text("utf-8")
        assert "id-token" not in text, path.name
        assert "attestations" not in text, path.name
        assert "packages: write" not in text, path.name


def test_image_publish_builds_with_provenance_and_sbom_and_no_secret_argument() -> None:
    build = _step_with(_publish_jobs()["build-push"], "docker/build-push-action@")
    assert build["push"] is True
    assert build["provenance"] == "mode=max"
    assert build["sbom"] is True
    assert build["tags"] == "${{ env.IMAGE }}:sha-${{ github.sha }}"
    args = dict(line.split("=", 1) for line in build["build-args"].splitlines())
    assert args == {
        "GIT_SHA": "${{ github.sha }}",
        "VERSION": "${{ steps.version.outputs.value }}",
    }
    assert "secret-files" not in build
    assert "secrets" not in build
    text = (WORKFLOWS / "image-publish.yml").read_text("utf-8")
    assert set(re.findall(r"secrets\.(\w+)", text)) == {"GITHUB_TOKEN"}
    assert _load("image-publish.yml")["env"] == {"IMAGE": "ghcr.io/md-nisar/neuron"}


def test_image_scan_fails_on_fixable_high_and_critical_and_on_a_database_failure() -> None:
    jobs = _publish_jobs()
    scan = _step_with(jobs["scan"], "aquasecurity/trivy-action@")
    assert scan["image-ref"] == "${{ env.IMAGE }}@${{ needs.build-push.outputs.digest }}"
    assert scan["severity"] == "HIGH,CRITICAL"
    assert scan["ignore-unfixed"] is True
    assert scan["exit-code"] == "1"
    assert scan["trivyignores"] == ".trivyignore.yaml"
    # A cached database could stand in for one that failed to update.
    assert scan["cache"] is False
    assert "skip-setup-trivy" not in scan
    assert not [key for key in scan if key.startswith("skip")]
    text = (WORKFLOWS / "image-publish.yml").read_text("utf-8").lower()
    assert "skip-db-update" not in text
    assert "skip_db_update" not in text
    assert "continue-on-error" not in text
    assert "|| true" not in text
    assert jobs["scan"]["needs"] == "build-push"


def test_attestation_needs_the_scan_and_attests_the_pushed_digest_to_the_registry() -> None:
    attest = _publish_jobs()["attest"]
    assert set(attest["needs"]) == {"build-push", "scan"}
    step = _step_with(attest, "actions/attest@")
    assert step["subject-name"] == "${{ env.IMAGE }}"
    assert step["subject-digest"] == "${{ needs.build-push.outputs.digest }}"
    assert step["push-to-registry"] is True
    # No predicate input: the default is SLSA build provenance (the verify command's type).
    assert not {"predicate", "predicate-type", "predicate-path", "sbom-path"} & set(step)
    assert attest["outputs"] == {"digest": "${{ needs.build-push.outputs.digest }}"}


def _ignore_problems(entries: list[dict[str, Any]], today: datetime.date) -> list[str]:
    problems = []
    for entry in entries:
        name = str(entry.get("id", "<no id>"))
        if not entry.get("id"):
            problems.append(f"{name}: id is missing")
        if not str(entry.get("statement", "")).strip():
            problems.append(f"{name}: statement (the reason) is missing")
        expires = entry.get("expired_at")
        if isinstance(expires, datetime.datetime):  # a YAML timestamp; a subclass of date
            expires = expires.date()
        if not isinstance(expires, datetime.date):
            problems.append(f"{name}: expired_at is missing or not a date")
        elif expires > today + datetime.timedelta(days=_MAX_IGNORE_DAYS):
            problems.append(f"{name}: expired_at is more than {_MAX_IGNORE_DAYS} days out")
    return problems


def test_image_scan_ignores_have_a_reason_and_a_review_date_within_90_days() -> None:
    loaded = yaml.safe_load(Path(".trivyignore.yaml").read_text("utf-8"))
    assert set(loaded) == {"vulnerabilities"}
    assert isinstance(loaded["vulnerabilities"], list)
    assert _ignore_problems(loaded["vulnerabilities"], datetime.date.today()) == []
    # The only ignore file: no other one is passed to the scanner.
    assert sorted(p.name for p in Path(".").glob(".trivyignore*")) == [".trivyignore.yaml"]


def test_the_ignore_rule_rejects_missing_reasons_and_dates_that_are_too_far_out() -> None:
    today = datetime.date(2026, 10, 22)
    good = {"id": "CVE-1", "statement": "not reachable", "expired_at": datetime.date(2027, 1, 20)}
    assert _ignore_problems([good], today) == []
    assert _ignore_problems([{**good, "expired_at": datetime.date(2027, 1, 21)}], today)
    assert _ignore_problems([{**good, "statement": " "}], today)
    assert _ignore_problems([{k: v for k, v in good.items() if k != "expired_at"}], today)
    assert _ignore_problems([{**good, "expired_at": "2027-01-20"}], today)
    # A YAML timestamp loads as a datetime: compared by date, not a TypeError.
    late = datetime.datetime(2027, 1, 21, 9, 30)
    assert _ignore_problems([{**good, "expired_at": late}], today)
    assert _ignore_problems([{**good, "expired_at": late.replace(day=20)}], today) == []
    assert _ignore_problems([{**good, "id": ""}], today)


def test_docs_describe_the_scan_database_the_workflow_and_the_verify_command() -> None:
    security = Path("SECURITY.md").read_text("utf-8")
    assert "downloaded at run time" in security
    assert ".trivyignore.yaml" in security
    assert "image-publish.yml" in Path("docs/AI_CODE_VERIFICATION.md").read_text("utf-8")
    operations = Path("OPERATIONS.md").read_text("utf-8")
    assert "gh attestation verify oci://ghcr.io/md-nisar/neuron@" in operations
    assert "--signer-workflow Md-Nisar/neuron/.github/workflows/image-publish.yml" in operations
    assert "--predicate-type https://slsa.dev/provenance/v1" in operations


# --- ci.yml triggers ---------------------------------------------------------------------------


def test_ci_runs_once_per_pull_request_commit_and_cancels_superseded_runs() -> None:
    workflow = _load("ci.yml")
    # A bare `push` also ran every pull request branch commit a second time.
    assert workflow[True]["push"] == {"branches": ["main"]}
    assert "pull_request" in workflow[True]
    assert workflow["concurrency"]["group"] == "ci-${{ github.ref }}"
    # Main runs gate deploys (test_deploy_workflow.py), so they are never cancelled.
    assert workflow["concurrency"]["cancel-in-progress"] == "${{ github.ref != 'refs/heads/main' }}"


def test_local_stack_reads_the_maven_copy_the_theme_job_saves() -> None:
    jobs = _load("ci.yml")["jobs"]
    saved = _step_with(jobs["keycloak-theme"], "actions/cache@")
    # Side by side, a changed lockfile would look for the copy before it is saved.
    assert jobs["local-stack"]["needs"] == "keycloak-theme"
    # Another path or key would miss without an error, and no older copy may stand in.
    assert _step_with(jobs["local-stack"], "actions/cache/restore@") == saved
    assert set(saved) == {"path", "key"}
    context = Path("keycloak-theme/.dockerignore").read_text("utf-8").splitlines()
    assert f"!{saved['path'].removeprefix('keycloak-theme/')}/" in context


# --- ci.yml observability-config (issue #155) -------------------------------------------------


def test_ci_validates_alert_rules_and_collector_config_with_the_pinned_script() -> None:
    workflow = _load("ci.yml")
    text = (WORKFLOWS / "ci.yml").read_text("utf-8")
    job = workflow["jobs"]["observability-config"]
    assert workflow["permissions"] == {"contents": "read"}
    assert job["permissions"] == {"contents": "read"}
    assert job["runs-on"] == "ubuntu-latest"
    assert job["timeout-minutes"] <= 10
    assert "secrets." not in text
    runs = [step["run"] for step in job["steps"] if "run" in step]
    assert any("validate_observability.py check" in run for run in runs)
    assert any("validate_observability.py reject-broken" in run for run in runs)
    # The binaries come from the script's pins, never from a package manager or `latest`.
    assert not any(token in " ".join(runs) for token in ("apt", "brew", "curl", "latest"))
    checkout = next(s for s in job["steps"] if s.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"] == {"persist-credentials": False}
    typecheck = [
        s["run"] for s in workflow["jobs"]["checks"]["steps"] if "mypy" in s.get("run", "")
    ]
    assert len(typecheck) == 1
    assert "scripts/validate_observability.py" in typecheck[0]


def test_typecheck_covers_the_typed_test_directories() -> None:
    # #376: these test paths are type-checked in CI and `make typecheck`; the rest follow.
    typed = ("tests/conftest.py", "tests/graph", "tests/resilience", "tests/e2e", "tests/evals")
    workflow = yaml.safe_load(Path(".github/workflows/ci.yml").read_text("utf-8"))
    ci = next(s["run"] for s in workflow["jobs"]["checks"]["steps"] if "mypy" in s.get("run", ""))
    make = Path("Makefile").read_text("utf-8").split("typecheck:\n", 1)[1].split("\n", 1)[0]
    for path in typed:
        assert path in ci.split(), path
        assert path in make.split(), path


def test_ai_review_never_checks_out_or_runs_pull_request_code() -> None:
    """Audit L-08: the job holds the NVIDIA key, so the PR is data for `git diff` only."""
    review = _load("ai-review.yml")
    assert set(review[True]) == {"pull_request_target"}
    job = review["jobs"]["review"]
    assert job["environment"] == "ai-review"
    assert "github.event.pull_request.head.repo.full_name == github.repository" in job["if"]
    for step in job["steps"]:
        if step.get("uses", "").startswith("actions/checkout@"):
            assert "ref" not in step["with"]
            assert step["with"]["persist-credentials"] is False
    runs = [step["run"] for step in job["steps"] if "run" in step]
    assert "python scripts/ai_review.py" in runs
    for run in runs:
        assert not re.search(r"\b(pip|uv|npm|npx|make|checkout|bash|sh)\b", run), run
        assert "python" not in run or run == "python scripts/ai_review.py"


def test_the_nvidia_key_is_read_only_in_jobs_bound_to_the_ai_review_environment() -> None:
    """Only `main` may use the environment, so a workflow on a PR branch cannot read the key."""
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for name, job in yaml.safe_load(path.read_text("utf-8"))["jobs"].items():
            if "secrets.NVIDIA_API_KEY" in yaml.safe_dump(job):
                assert job.get("environment") == "ai-review", f"{path.name}:{name}"


def test_override_labels_count_only_when_an_admin_or_maintainer_applied_them() -> None:
    verification = _load("ai-code-verification.yml")
    text = (WORKFLOWS / "ai-code-verification.yml").read_text("utf-8")
    assert "contains(github.event.pull_request.labels" not in text
    check = verification["jobs"]["override-labels"]["steps"][0]["run"]
    assert '[ "$role" = admin ] || [ "$role" = maintain ]' in check
    for name in ("new-dependencies", "pr-hygiene"):
        job = verification["jobs"][name]
        # A skipped required check counts as passing, so these run even if the check fails.
        assert job["needs"] == "override-labels"
        assert job["if"] == "${{ !cancelled() }}"
    assert "needs.override-labels.outputs.large-pr" in text
    assert text.count("needs.override-labels.outputs.new-dependency") == 3


def test_code_scans_run_on_new_commits_only_in_their_own_workflow() -> None:
    scans = _load("pr-scans.yml")
    verification = _load("ai-code-verification.yml")
    assert scans[True]["pull_request"]["types"] == ["opened", "synchronize", "reopened", "edited"]
    assert set(scans["jobs"]) == {"secrets-scan", "dependency-review"}
    for job in scans["jobs"].values():
        # An edit re-runs the scans only when it changes the base branch, and so the diff.
        assert job["if"] == "github.event.action != 'edited' || github.event.changes.base != null"
    # The required checks keep their names; a label or description edit no longer re-runs them,
    # and cannot cancel them, since the two workflows have separate concurrency groups.
    assert not {"secrets-scan", "dependency-review"} & set(verification["jobs"])
    assert scans["concurrency"]["group"] != verification["concurrency"]["group"]
    # A skipped edit run gets its own group (its run id), so it cannot cancel a scan.
    group = " ".join(scans["concurrency"]["group"].split())
    assert group == (
        "pr-scans-${{ github.event.pull_request.number }}-${{ github.event.action == 'edited'"
        " && github.event.changes.base == null && github.run_id || 'scan' }}"
    )
    assert scans["permissions"] == {"contents": "read"}
    assert "edited" in verification[True]["pull_request"]["types"]


def test_an_inconclusive_nightly_is_a_warning_and_a_failed_gate_fails() -> None:
    compare = next(
        s
        for s in _load("nightly-eval.yml")["jobs"]["live-eval"]["steps"]
        if s.get("name") == "Compare with the committed baseline"
    )["run"]
    # Exit 2 (infrastructure errors only) warns and passes; exit 1 (a gate) still fails the job.
    inconclusive = compare.split('if [ "$status" -eq 2 ]; then', 1)[1].split("fi", 1)[0]
    assert "::warning::" in inconclusive
    assert inconclusive.rstrip().endswith("exit 0")
    assert compare.rstrip().endswith('exit "$status"')


def test_the_weekly_rescan_uses_the_publish_scan_settings_and_only_reads() -> None:
    rescan = _load("image-rescan.yml")
    assert set(rescan[True]) == {"schedule", "workflow_dispatch"}
    assert rescan["permissions"] == {}
    job = rescan["jobs"]["scan"]
    assert job["permissions"] == {"contents": "read", "packages": "read", "actions": "read"}
    published = _step_with(_publish_jobs()["scan"], "aquasecurity/trivy-action@")
    ours = _step_with(job, "aquasecurity/trivy-action@")
    assert ours["image-ref"] == "${{ steps.image.outputs.ref }}"
    assert {k: v for k, v in ours.items() if k != "image-ref"} == {
        k: v for k, v in published.items() if k != "image-ref"
    }
    assert [s["uses"] for s in job["steps"] if "trivy-action" in s.get("uses", "")] == [
        s["uses"] for s in _publish_jobs()["scan"]["steps"] if "trivy-action" in s.get("uses", "")
    ]
    runs = " ".join(s.get("run", "") for s in job["steps"])
    for verb in ("docker push", "delete", "--method"):
        assert verb not in runs, verb
    assert not [s for s in job["steps"] if "build-push-action" in s.get("uses", "")]


def test_pull_requests_scan_the_built_image_with_the_publish_scan_settings() -> None:
    # #676: image-publish failed its scan for two weeks after merges nobody saw fail.
    workflow = _load("docker-build.yml")
    assert ".trivyignore.yaml" in workflow[True]["pull_request"]["paths"]
    steps = workflow["jobs"]["docker-build"]["steps"]
    names = [step.get("name") for step in steps]
    assert names.index("Scan image") == names.index("Build image") + 1
    published = _step_with(_publish_jobs()["scan"], "aquasecurity/trivy-action@")
    ours = _step_with(workflow["jobs"]["docker-build"], "aquasecurity/trivy-action@")
    assert ours["image-ref"] == "neuron-test"
    assert {k: v for k, v in ours.items() if k != "image-ref"} == {
        k: v for k, v in published.items() if k != "image-ref"
    }
    assert [s["uses"] for s in steps if "trivy-action" in s.get("uses", "")] == [
        s["uses"] for s in _publish_jobs()["scan"]["steps"] if "trivy-action" in s.get("uses", "")
    ]
    text = (WORKFLOWS / "docker-build.yml").read_text("utf-8").lower()
    assert "continue-on-error" not in text
    assert "|| true" not in text


def test_scheduled_failures_open_an_issue_and_a_pass_closes_it() -> None:
    alerts = _load("scheduled-alerts.yml")
    scheduled = {
        path.stem
        for path in WORKFLOWS.glob("*.yml")
        if "schedule" in yaml.safe_load(path.read_text("utf-8"))[True]
    }
    # Every scheduled workflow is watched (CodeQL reports to code scanning instead).
    assert set(alerts[True]["workflow_run"]["workflows"]) == scheduled - {"codeql"}
    assert alerts["permissions"] == {}
    job = alerts["jobs"]["alert"]
    assert job["permissions"] == {"issues": "write"}
    assert "github.event.workflow_run.event == 'schedule'" in job["if"]
    assert "head_repository.full_name == github.repository" in job["if"]
    run = job["steps"][0]["run"]
    for command in ("gh issue create", "gh issue comment", "gh issue close"):
        assert command in run, command
    # The triggering run's values reach the script only through env, never inline.
    assert "${{" not in run
    assert "checkout" not in (WORKFLOWS / "scheduled-alerts.yml").read_text("utf-8")
