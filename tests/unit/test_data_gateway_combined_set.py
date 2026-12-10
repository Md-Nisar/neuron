"""The combined document and data set (DG-02.06, #763): its shape and its pass rule."""

from __future__ import annotations

import json

import pytest
from tests.evals.data_gateway_combined import (
    HANDBOOK_TITLE,
    ROOT,
    handbook,
    load_set,
    metric_ids,
    passed,
    report,
)

CASES = load_set()["cases"]


def test_the_set_has_ten_to_twenty_cases_with_unique_ids() -> None:
    ids = [case["id"] for case in CASES]
    assert 10 <= len(ids) <= 20
    assert len(set(ids)) == len(ids)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_each_case_needs_a_handbook_section_and_a_certified_metric(case: dict[str, str]) -> None:
    assert f"\n## {case['section']}\n" in handbook()
    assert case["metric"] in metric_ids()
    assert case["question"].strip() and case["expected"].strip()


def test_the_set_asks_as_a_role_acme_defines() -> None:
    sources = json.loads((ROOT / "deploy" / "acme" / "sources.json").read_text(encoding="utf-8"))
    (acme,) = (s for s in sources["sources"] if s["source_id"] == load_set()["source_id"])
    assert load_set()["role"] in acme["roles"]


def test_the_handbook_is_titled_as_the_pass_rule_reads_it() -> None:
    assert handbook().startswith(f"# {HANDBOOK_TITLE}\n")


HANDBOOK = {"title": HANDBOOK_TITLE, "doc_id": "d"}
DATA = {"query_id": "q" * 32}


@pytest.mark.parametrize(
    ("stamp", "expected"),
    [
        ({"citations": [HANDBOOK], "data_citations": [DATA]}, True),
        ({"citations": [HANDBOOK], "data_citations": []}, False),  # no data citation kept
        ({"citations": [], "data_citations": [DATA]}, False),  # no document citation kept
        ({"citations": [{"title": "Other"}], "data_citations": [DATA]}, False),  # wrong document
        ({"citations": None, "data_citations": None}, False),
        ({}, False),
    ],
)
def test_a_case_passes_only_with_a_kept_handbook_and_data_citation(
    stamp: dict[str, object], expected: bool
) -> None:
    assert passed(stamp) is expected


def test_the_report_gives_the_rate_with_its_interval() -> None:
    summary = report({"C01": True, "C02": False, "C03": True, "C04": True})
    assert (summary["cases"], summary["passed"], summary["rate"]) == (4, 3, 0.75)
    low, high = summary["wilson_95"]
    assert low < 0.75 < high
