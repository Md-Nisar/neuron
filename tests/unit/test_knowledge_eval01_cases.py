"""The EVAL-01 set (#813) is frozen, licensed and self-consistent."""

from __future__ import annotations

import gzip
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

_DIR = Path("tests/fixtures/knowledge/eval01")
# Frozen before any run (#813): a changed set needs a new version and a new pin.
_CASES_SHA256 = "6915ef8de033b511e07f196e123ebf4950b1c4ca8e1d536f775594c89423bfc1"
_COUNTS = {
    ("tatqa", "arithmetic"): 12,
    ("tatqa", "span"): 9,
    ("tatqa", "multi-span"): 9,
    ("tatqa", "count"): 6,
    ("cuad", "clause"): 18,
    ("cuad", "absent"): 6,
}


@pytest.fixture(scope="module")
def dataset() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((_DIR / "cases.json").read_text(encoding="utf-8"))
    return data


@pytest.fixture(scope="module")
def documents(dataset: dict[str, Any]) -> dict[str, dict[str, Any]]:
    raw = gzip.decompress((_DIR / dataset["documents_file"]).read_bytes())
    assert hashlib.sha256(raw).hexdigest() == dataset["documents_sha256"]
    return {d["id"]: d for d in json.loads(raw)["documents"]}


def test_the_set_is_frozen() -> None:
    assert hashlib.sha256((_DIR / "cases.json").read_bytes()).hexdigest() == _CASES_SHA256


def test_the_counts_per_source_and_type(dataset: dict[str, Any]) -> None:
    assert Counter((c["source"], c["type"]) for c in dataset["cases"]) == _COUNTS
    ids = [c["id"] for c in dataset["cases"]]
    assert len(set(ids)) == len(ids) == 60


def test_every_source_and_document_is_cc_by_4(
    dataset: dict[str, Any], documents: dict[str, dict[str, Any]]
) -> None:
    assert {b["licence"] for b in dataset["benchmarks"].values()} == {"CC BY 4.0"}
    assert {d["licence"] for d in documents.values()} == {"CC BY 4.0"}
    assert {d["source"] for d in documents.values()} == set(dataset["benchmarks"])


def test_each_case_has_a_document_of_its_own(
    dataset: dict[str, Any], documents: dict[str, dict[str, Any]]
) -> None:
    used = [c["document"] for c in dataset["cases"]]
    assert sorted(used) == sorted(documents)  # one each, none spare
    for case in dataset["cases"]:
        assert documents[case["document"]]["source"] == case["source"]
        assert documents[case["document"]]["text"].strip()


def test_a_clause_is_in_its_contract_and_an_absent_one_has_no_answer(
    dataset: dict[str, Any], documents: dict[str, dict[str, Any]]
) -> None:
    for case in (c for c in dataset["cases"] if c["source"] == "cuad"):
        text = documents[case["document"]]["text"]
        assert len(text) <= 100_000
        if case["type"] == "absent":
            assert case["answer"] == []
        else:
            assert case["answer"] and all(span in text for span in case["answer"])


def test_a_tatqa_case_has_an_answer(dataset: dict[str, Any]) -> None:
    for case in (c for c in dataset["cases"] if c["source"] == "tatqa"):
        assert case["answer"] and all(a.strip() for a in case["answer"])
