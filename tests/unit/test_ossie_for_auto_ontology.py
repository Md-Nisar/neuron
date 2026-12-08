"""Acme's model in the form Auto Ontology 1.3.0 imports (DG-03.04, #705)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from scripts.ossie_for_auto_ontology import DIALECT, VERSION, convert

MODEL = Path(__file__).resolve().parents[2] / "deploy" / "acme" / "acme.ossie.yaml"


def _model() -> dict[str, object]:
    loaded = yaml.safe_load(MODEL.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_it_writes_ossie_0_2_without_neurons_extension() -> None:
    model = _model()
    out = convert(model, "acme")
    assert out["version"] == VERSION
    assert "nonportable_extensions" not in out
    assert model["nonportable_extensions"]  # Neuron's own model is untouched


def test_sources_name_the_database_and_expressions_carry_a_dialect() -> None:
    out = convert(_model(), "acme")
    datasets = out["datasets"]
    assert isinstance(datasets, list)
    assert {d["source"] for d in datasets} >= {"acme.acme.complaints", "acme.acme.responses"}
    fields = [f for d in datasets for f in d["fields"]]
    for item in [*fields, *out["metrics"]]:  # type: ignore[misc]
        (dialect,) = item["expression"]["dialects"]
        assert dialect["dialect"] == DIALECT
        assert dialect["expression"]


def test_the_excluded_columns_stay_out() -> None:
    text = yaml.safe_dump(convert(_model(), "acme"))
    assert "zip_code" not in text
    assert "company_public_response" not in text


def test_a_source_that_is_not_schema_table_is_refused() -> None:
    model = _model()
    model["datasets"][0]["source"] = "acme.acme.regions"  # type: ignore[index]
    with pytest.raises(ValueError, match="schema.table"):
        convert(model, "acme")
