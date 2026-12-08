"""Every committed verified-queries file is loadable, safe to match and owned (DG-04.04, #716).

A verified query is approved by a reviewed pull request (ADR 0016 amendment, D39), so CI is where
a bad one must fail: the gateway itself only logs and drops it.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from neuron_agent.data_gateway.sources import load_sources
from neuron_agent.data_gateway.verified import VerifiedFile, load

ROOT = Path(__file__).resolve().parents[2]
SOURCES = sorted((ROOT / "deploy").glob("*/sources*.json"))
FILES = [
    (source.verified_queries, source)
    for path in SOURCES
    for source in load_sources(path).values()
    if source.verified_queries is not None
]
# A question is at most 1000 characters (`AskRequest`); these make a backtracking pattern slow.
_HOSTILE = ("a" * 1000, "a " * 500, "1" * 1000, "how many complaints " + "x " * 490)


def test_there_are_verified_files_to_check() -> None:
    assert FILES


@pytest.mark.parametrize(("path", "source"), FILES, ids=lambda v: getattr(v, "name", ""))
def test_every_query_loads_with_nothing_dropped(path: Path, source: object) -> None:
    parsed = VerifiedFile.model_validate(json.loads(path.read_text(encoding="utf-8")))
    loaded = load(path, source.catalog(), source.source_id)  # type: ignore[attr-defined]
    assert [v.query.id for v in loaded] == [q.id for q in parsed.queries]
    assert all(q.terms for q in parsed.queries), "a verified query must name its terms"


def test_no_pattern_backtracks_on_a_long_question() -> None:
    """In a child process with a deadline: a backtracking match cannot be interrupted, so it
    would hang the suite instead of failing it."""
    patterns = sorted(
        {
            p
            for path, source in FILES
            for v in load(path, source.catalog(), source.source_id)
            for p in v.query.patterns
        }
    )
    probe = (
        "import json, re, sys, time\n"
        "patterns, texts = json.load(sys.stdin)\n"
        "for p in patterns:\n"
        "    c = re.compile(p, re.IGNORECASE)\n"
        "    for t in texts:\n"
        "        s = time.monotonic(); c.fullmatch(t)\n"
        "        if time.monotonic() - s > 0.2: print(p); sys.exit(1)\n"
    )
    done = subprocess.run(  # noqa: S603 # nosec B603 - this interpreter, fixed code
        [sys.executable, "-I", "-c", probe],
        input=json.dumps([patterns, _HOSTILE]),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, f"slow pattern: {done.stdout.strip()}"


def test_every_verified_file_has_a_code_owner() -> None:
    """GitHub uses the last matching line, and a line with no owner clears ownership."""
    lines = [
        line.split()
        for line in (ROOT / ".github" / "CODEOWNERS").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    for path, _ in FILES:
        name = "/" + path.relative_to(ROOT).as_posix()
        rules = [parts for parts in lines if name == parts[0] or name.startswith(parts[0])]
        assert rules, f"{path.name} needs its own CODEOWNERS line"
        assert rules[-1][0] == name, f"{path.name} needs its own CODEOWNERS line"
        assert any(owner.startswith("@") for owner in rules[-1][1:]), f"{path.name} has no owner"
