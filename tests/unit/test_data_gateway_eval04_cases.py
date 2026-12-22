"""EVAL-04 (DG-02.25): the frozen set, and how its paired run is counted."""

from __future__ import annotations

import hashlib
import json

from scripts import build_eval04
from scripts.run_eval04 import summary

from neuron_agent.data_gateway.semantic import SemanticStore
from neuron_agent.data_gateway.sources import load_sources

_SHA256 = "f3224b495974685ff443c38300185d613c0bb91ff6dc20aee77f5e503c94cf0b"


def test_the_set_is_frozen_and_shares_no_database_with_an_earlier_one() -> None:
    raw = (build_eval04.OUT / "cases.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == _SHA256
    assert _SHA256 in (build_eval04.OUT / "README.md").read_text()
    cases = json.loads(raw)["cases"]
    assert len({c["bird_question_id"] for c in cases}) == len(cases) == 214
    assert all(1 <= len(c["expected"]) <= 50 for c in cases)
    assert all(len(build_eval04.asked(c)) <= 1000 for c in cases)
    used = {
        s
        for name in ("eval02", "eval03")
        for s in load_sources(build_eval04.OUT.parent / name / "sources.json")
    }
    sources = load_sources(build_eval04.OUT / "sources.json")
    assert {c["source_id"] for c in cases} == set(sources)
    assert not set(sources) & used
    for source in sources.values():
        assert source.egress == "schema_only"
        assert source.semantic_model is not None
        assert SemanticStore(source.semantic_model, source.catalog()).model() is not None


def test_the_summary_pairs_the_arms_and_leaves_out_a_failed_call_from_both() -> None:
    labels = [
        *[("wrong", "correct")] * 6,
        ("correct", "wrong"),
        ("correct", "correct"),
        ("engine_error", "correct"),
    ]
    units = [
        {"id": str(n), "egress": egress, "label": label}
        for n, pair in enumerate(labels)
        for egress, label in zip(("schema_only", "sample_values"), pair, strict=True)
    ]
    assert summary(units) == {
        "questions": 8,
        "left_out": 1,
        "schema_only": {"wrong": 6, "correct": 2},
        "sample_values": {"correct": 7, "wrong": 1},
        "gained": 6,
        "lost": 1,
        "mcnemar_exact_p": 0.125,
    }
