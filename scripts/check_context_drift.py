# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Fail a pull request that changes a source's schema but not its context (DG-04.01, #713).

The Data Gateway answers from a source's semantic model and verified queries. Context that drifts
from the schema loses accuracy fast (docs/research/data-analytics/landscape/
CLAUDE_DATA_LEARNINGS_FOR_THE_DATA_GATEWAY.md), so a schema change must come with a change to
the context, or with the owner's reason why none is needed: a line in the PR description,
`Context unchanged: <reason>`.

Usage: git -c core.quotepath=false diff --name-only --no-renames origin/<base>...HEAD |
    PR_BODY=... python scripts/check_context_drift.py

A process guard, not a security control: the author can state any reason.

Exit codes: 0 no drift, or a reason was given; 1 a schema changed without its context.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Source:
    name: str
    schema: str  # a directory prefix
    context: tuple[str, ...]  # files


SOURCES = (
    Source(
        "acme",
        "deploy/acme/sql/",
        ("deploy/acme/acme.ossie.yaml", "deploy/acme/acme.verified.json"),
    ),
)

_REASON = re.compile(r"^[ \t]*Context unchanged:[ \t]*(\S[^\r\n]*)", re.MULTILINE)
_MAX_REASON = 200


def drifted(changed: Iterable[str]) -> dict[str, list[str]]:
    """Each source whose schema changed while none of its context files did, with those files."""
    paths = set(changed)
    found = {}
    for source in SOURCES:
        schema = sorted(p for p in paths if p.startswith(source.schema))
        if schema and not paths.intersection(source.context):
            found[source.name] = schema
    return found


def reason(body: str) -> str | None:
    """The owner's reason, on one line with no control characters, or None."""
    match = _REASON.search(body)
    if not match:
        return None
    text = "".join(c for c in match.group(1) if c.isprintable()).strip()
    return text[:_MAX_REASON] or None


def main() -> int:
    found = drifted(line.strip() for line in sys.stdin if line.strip())
    if not found:
        print("No schema change without a context change.")
        return 0
    given = reason(os.environ.get("PR_BODY", ""))
    for name, files in found.items():
        context = " nor ".join(next(s for s in SOURCES if s.name == name).context)
        if given:
            print(f"{name}: schema changed ({', '.join(files)}); context unchanged: {given}")
        else:
            print(
                f"::error::{name}: schema changed ({', '.join(files)}) but neither {context} changed. "
                "Update the context, or add a line 'Context unchanged: <reason>' to the PR "
                "description."
            )
    return 0 if given else 1


if __name__ == "__main__":
    sys.exit(main())
