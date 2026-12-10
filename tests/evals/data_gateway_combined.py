"""Combined document and data answers on Acme (DG-02.06, #763): the set and its pass rule.

Each case of `tests/fixtures/data_gateway/combined/cases.json` needs one passage of Acme's
(fictional) operations handbook and one query of Acme's data. A case passes only if the answer
kept a citation of the handbook and a data citation: both validated by the server, as
`citations` and `data_citations` on the answer. Pure: it reads a recorded answer, never a model.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[2]
SET_DIR = ROOT / "tests" / "fixtures" / "data_gateway" / "combined"
MODEL = ROOT / "deploy" / "acme" / "acme.ossie.yaml"
HANDBOOK_TITLE = "Acme Complaints Operations Handbook"


def load_set() -> dict[str, Any]:
    return json.loads((SET_DIR / "cases.json").read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def handbook() -> str:
    return (SET_DIR / str(load_set()["handbook"])).read_text(encoding="utf-8")


def metric_ids() -> set[str]:
    """The certified model's metrics: model-level by name, an entity's as `entity.metric`."""
    model = yaml.safe_load(MODEL.read_text(encoding="utf-8"))
    found = {metric["name"] for metric in model.get("metrics", [])}
    for entity in model["datasets"]:
        found |= {f"{entity['name']}.{m['name']}" for m in entity.get("metrics", [])}
    return found


def passed(stamp: dict[str, Any]) -> bool:
    """Whether an answer's stored citation fields hold a handbook citation and a data one."""
    documents = stamp.get("citations") or []
    cites_handbook = any(
        HANDBOOK_TITLE in str(citation.get("title") or "") for citation in documents
    )
    return cites_handbook and bool(stamp.get("data_citations"))


def report(outcomes: dict[str, bool]) -> dict[str, Any]:
    """The pass rate with its Wilson 95% interval."""
    n, k = len(outcomes), sum(outcomes.values())
    return {"cases": n, "passed": k, "rate": k / n if n else 0.0, "wilson_95": _wilson(k, n)}


def _wilson(k: int, n: int, z: float = 1.96) -> list[float]:
    if n == 0:
        return [0.0, 0.0]
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(centre - half, 4), round(centre + half, 4)]
