# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The held-out probe stays apart from Acme's frozen set: its ambiguous questions must not reuse
the frozen ambiguous questions' words, or tuning on the probe would tune on the frozen set."""

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROBE = (ROOT / "scripts" / "acme_heldout_probe.py").read_text()
FROZEN = ROOT / "tests" / "fixtures" / "data_gateway" / "acme_questions" / "questions.jsonl"
# Words every count question shares; the rest carry the meaning.
_COMMON = {
    "a", "about", "at", "came", "complaint", "complaints", "did", "from", "get", "how", "in",
    "its", "many", "of", "our", "over", "the", "there", "to", "was", "we", "were", "what",
    "which",
}  # fmt: skip


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower())) - _COMMON


def _ambiguous() -> dict[str, str]:
    return dict(re.findall(r'"(H-\d+)",\s*"ambiguous",\s*"([^"]+)"', PROBE))


def test_the_probe_has_twelve_ambiguous_questions_each_with_two_readings() -> None:
    probe = next(
        node.value
        for node in ast.parse(PROBE).body
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "P"
    )
    assert isinstance(probe, ast.List)
    readings = {
        ast.literal_eval(item.elts[0]): item.elts[3]
        for item in probe.elts
        if isinstance(item, ast.Tuple) and ast.literal_eval(item.elts[1]) == "ambiguous"
    }
    assert sorted(readings) == sorted(_ambiguous())
    assert len(readings) == 12
    for hid, statements in readings.items():
        assert isinstance(statements, ast.Tuple), hid
        assert len(statements.elts) == 2, hid


def test_no_ambiguous_question_shares_a_word_with_a_frozen_ambiguous_one() -> None:
    frozen = [json.loads(line) for line in FROZEN.read_text().splitlines() if line.strip()]
    taken = set().union(*(_words(q["question"]) for q in frozen if q["id"].startswith("G-")))
    shared = {hid: sorted(_words(q) & taken) for hid, q in _ambiguous().items()}
    assert {hid: words for hid, words in shared.items() if words} == {}
