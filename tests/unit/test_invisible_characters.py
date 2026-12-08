# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Source files write bidirectional and zero-width characters as escapes (#726, Trojan Source)."""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ROOTS = ("src", "tests", "scripts", "loadtest", "web/src", "web/e2e", "keycloak-theme/src")
SUFFIXES = {".py", ".ts", ".tsx", ".js"}
# Bidirectional controls, zero-width space and marks, and the byte-order mark. The zero-width
# non-joiner (U+200C) is real text in Persian translations, so it is allowed.
INVISIBLE = re.compile("[\u202a-\u202e\u2066-\u2069\u200b\u200e\u200f\ufeff]")


def _hits(text: str) -> list[int]:
    return [n for n, line in enumerate(text.splitlines(), 1) if INVISIBLE.search(line)]


def test_no_source_file_contains_a_literal_invisible_character() -> None:
    found = []
    for root in ROOTS:
        assert (REPO / root).is_dir(), root
        for path in sorted((REPO / root).rglob("*")):
            if path.suffix in SUFFIXES and "node_modules" not in path.parts:
                found += [
                    f"{path.relative_to(REPO)}:{n}"
                    for n in _hits(path.read_text("utf-8", errors="replace"))
                ]
    assert found == []


def test_the_check_finds_literal_characters_but_not_escapes() -> None:
    assert _hits("ok\nbad\u202etitle\nzero\u200bwidth") == [2, 3]
    assert _hits('"bad\\u202etitle"\nبرنامه\u200cریزی') == []
