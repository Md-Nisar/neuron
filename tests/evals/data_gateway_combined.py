"""Combined document and data answers on Acme (DG-02.06, #763): the sets and their pass rule.

Each case of a set in `tests/fixtures/data_gateway/combined/` needs one passage of the set's
(fictional) Acme document and one query of Acme's data. A case passes only if the answer kept a
citation of that document and a data citation: both validated by the server, as `citations` and
`data_citations` on the answer. Pure: it reads a recorded answer, never a model.

`APP_DATA_GATEWAY_COMBINED_SET` picks the set (default `cases.json`, DG-02.06's). Each set and
its document are frozen by hash: `cases-2.json` (DG-02.09, #783), `cases-3.json` (DG-02.10),
`cases-4.json` (DG-02.11), and `cases-5.json` and `cases-6.json` (DG-02.12) were merged before
any run.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

from neuron_agent.tools import number_check

ROOT = Path(__file__).resolve().parents[2]
SET_DIR = ROOT / "tests" / "fixtures" / "data_gateway" / "combined"
MODEL = ROOT / "deploy" / "acme" / "acme.ossie.yaml"
HANDBOOK_TITLE = "Acme Complaints Operations Handbook"
SET_NAME = os.environ.get("APP_DATA_GATEWAY_COMBINED_SET", "cases.json")
# Each set's cases and document, by SHA-256: a set is frozen once merged.
FROZEN = {
    "cases.json": (
        "2382b48eab9e1af1d798418e9782f9a3eca54fbf6633134dfdb947d05f1be180",
        "91e56f8fef016b181a7cc7af17af6ffe52421f50c3b8cc3e93cd495493f1b3ef",
    ),
    "cases-2.json": (
        "d5aa531800df2056bca7fa08b311f64083eced8aa4dcaaf7fd038cb3311c5edb",
        "3e5e883f30b485507b664700ff7d1ba316efac5309e44ef9be66f32f80d900cc",
    ),
    "cases-3.json": (
        "571c33d5cd7167ceca26f09e5c1337cbf37335de9bead0132b1c0567be3bb574",
        "debea91b9a4269558e28675f60024fbe2f30fa49fbb268f8f1b12db21e4ee1fe",
    ),
    "cases-4.json": (
        "3d460ec4b945c2356417e25647bf1737aad93d436223fdd2edf08d09dbb4847b",
        "78d5c8502d73bf9918f042b3ebaa77c36eade6a55cc70a2aa3da1e985c17356a",
    ),
    "cases-5.json": (
        "305cacaa0875efe29dd98187ae32204954d7fb2cd120cb6f55629e3c4ab56899",
        "76a3e68b83b93d99830f9ba64cadb06237fc6a2b79b2677d59e1f9be1d20208d",
    ),
    "cases-6.json": (
        "292566be44cef7a135ef395484d587c51fed14900a44d9f38ce97f13632954d2",
        "b987050f4f6bdaa278ad577f11065c1fdb24ff99e34ad0a78dded4de7967a22f",
    ),
    "cases-7.json": (
        "fecf2b2cb999d76e98582db3af916934052e6267ba6487773518ec9405625535",
        "f9162c2589040bf681374a7565df161a8a8cbd4d9750485d2d572593f7ffcb01",
    ),
    "cases-8.json": (
        "f3b6be1d248e0d963005c03fdab28d1ee9a5d411660e782111b35f8c73a2a24d",
        "9cdd02729c506fff99fd6b57fc0e12fbdd6685198862f16b2655f6a9a57d07be",
    ),
    "cases-9.json": (
        "b8f9673f9b05d99860a181eabe64e72df55f56e16b75f55b24ba7561a0d29d98",
        "1d4411ca72301f7fdbc702e1fcf69c93d1ee3ab00a71de90338a14eab6a12966",
    ),
    "cases-10.json": (
        "3df6040d37fc077881271c87b5dc9bb7467f80f8ee841bc66f8958050347f04a",
        "dc6d4c5dcab135f02cff10ea2a7cce46c506f5de7aaf11a5cf127e4f2636d400",
    ),
    "cases-11.json": (
        "d38580cf38649acce69efb4e6fd6764c43315a4ed4245664c5adfe32500cfff3",
        "fbd81758ad3d5eeeaa9a18b9d331f9b17840e3b28dafebc3c71d404a3fec3593",
    ),
    "cases-12.json": (
        "6d2ed29219157f152bf906b19860daa1e851712762a2758771454011e0212b1a",
        "8c850c394a2019449d8a2732ee33331a953738a8c8be95681558ece5483cbf40",
    ),
    "cases-13.json": (
        "66d49b21ec0e0d38b1bdccfee937ba8ff27b0be37bb82d0662509ffe0a29b036",
        "be68c811c13062e9d2b87dee9700d97b6062387d316b6d69b5a4ce5075ed010b",
    ),
}


def load_set(name: str = SET_NAME) -> dict[str, Any]:
    return json.loads((SET_DIR / name).read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def handbook(name: str = SET_NAME) -> str:
    return (SET_DIR / str(load_set(name)["handbook"])).read_text(encoding="utf-8")


def title(name: str = SET_NAME) -> str:
    """The set's document title: DG-02.06's set predates the field."""
    return str(load_set(name).get("handbook_title", HANDBOOK_TITLE))


def hashes(name: str) -> tuple[str, str]:
    """The SHA-256 of a set's cases file and of its document, as `FROZEN` pins them."""
    cases, document = SET_DIR / name, SET_DIR / str(load_set(name)["handbook"])
    return _sha256(cases), _sha256(document)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def metric_ids() -> set[str]:
    """The certified model's metrics: model-level by name, an entity's as `entity.metric`."""
    model = yaml.safe_load(MODEL.read_text(encoding="utf-8"))
    found = {metric["name"] for metric in model.get("metrics", [])}
    for entity in model["datasets"]:
        found |= {f"{entity['name']}.{m['name']}" for m in entity.get("metrics", [])}
    return found


def passed(
    stamp: dict[str, Any], document: str = HANDBOOK_TITLE, *, needs_data: bool = True
) -> bool:
    """Whether an answer's stored citation fields hold a citation of `document` and a data one;
    for a documents-only case (DG-02.21), only the citation of `document`."""
    documents = stamp.get("citations") or []
    cites_handbook = any(document in str(citation.get("title") or "") for citation in documents)
    return cites_handbook and (bool(stamp.get("data_citations")) or not needs_data)


def figures_stated(answer: str, expected: str) -> bool:
    """Whether the answer states every figure of the case's expected answer, each matched to the
    precision the expected answer writes it with ("71.1%" matches "71.13%"). A second measure
    beside `passed`, which reads only citations and passed answers whose list was missing
    (DG-02.19, DG-02.20). Strict: an answer naming a list's members without their counts fails."""
    stated = [str(number) for number, *_ in number_check._numbers(answer)]
    return number_check.check(expected, "", stated)[1] == 0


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
