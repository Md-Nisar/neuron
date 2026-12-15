"""EVAL-03 (#815): combined answers on BIRD Mini-Dev, each needing its evidence note and the data.

Each case's note is the only document in the asker's own knowledge base, titled `NOTE_TITLE`;
the data are BIRD's `thrombosis_prediction` and `financial` databases behind the gateway. Two
measures, as the issue asks: `passed` (the combined sets' rule: a kept citation of the note and
a kept data citation) and `figures` (the answer states every figure of the gold rows, written as
`expected`). Pure: it reads recorded rows, never a database or a model.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from tests.evals.data_gateway_combined import report as rate

SET_DIR = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "data_gateway" / "eval03"
NOTE_TITLE = "Data notes"
# Frozen before any run: the cases, the source registry and the two semantic models.
FROZEN = {
    "cases.json": "f74dd6c31b1646a3bfca1ea9b25f2856551eff37c81a1413ac52e8b45ef63137",
    "sources.json": "ec1a89ab72dadb1f63d1f1064e2bfd8e2308bd45e24f49c93788c0b2175f3ab3",
    "thrombosis_prediction.ossie.yaml": (
        "e77cae83ad4598b049a8d4de213a029658e036bd88bb0679d54f4d66befca0d0"
    ),
    "financial.ossie.yaml": "a5643d93a9dd1b8a416627992ab71892f4d88e9663706aa4c6d9bb4ecc2515d5",
    # A held-out set to measure changes once EVAL-03 is used, frozen before its first run.
    "heldout-1.json": "8aff9bfaafcd41d93210f353afbf94dac188c56b40e74080f69fa8d467359f6e",
}


def hashes() -> dict[str, str]:
    return {name: hashlib.sha256((SET_DIR / name).read_bytes()).hexdigest() for name in FROZEN}


def load_cases(name: str = "cases.json") -> list[dict[str, Any]]:
    return json.loads((SET_DIR / name).read_text(encoding="utf-8"))["cases"]  # type: ignore[no-any-return]


def report(rows: list[dict[str, Any]], sources: dict[str, str]) -> dict[str, Any]:
    """Both measures, over every case and per database, with Wilson 95% intervals. `sources`
    maps each case id to its source."""
    groups = {"all": rows} | {
        source: [row for row in rows if sources[row["id"]] == source]
        for source in sorted(set(sources.values()))
    }
    return {
        name: {
            "passed": rate({row["id"]: row["passed"] for row in group}),
            "figures": rate({row["id"]: bool(row.get("figures")) for row in group}),
            "both": rate({row["id"]: row["passed"] and bool(row.get("figures")) for row in group}),
        }
        for name, group in groups.items()
    }
