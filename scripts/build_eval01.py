# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""The EVAL-01 document-answering set (#813), selected from two published benchmarks.

    tatqa  TAT-QA dev (NExT++, ACL 2021), CC BY 4.0: excerpts of annual reports, each a table
           and the paragraphs around it, with questions needing a span, several spans, a count
           or arithmetic
    cuad   CUAD v1 test (The Atticus Project, NeurIPS 2021), CC BY 4.0: whole commercial
           contracts, with the clauses a lawyer would look for

Each case is asked against a knowledge base holding only its own document (owner, 2026-12-15),
since both benchmarks' questions assume the reader already has the document. The selection uses
a fixed seed, so the same sources give the same cases:

    python3 scripts/build_eval01.py fetch DIR   # clones both at a pinned commit, checks sha256
    python3 scripts/build_eval01.py build DIR   # writes tests/fixtures/knowledge/eval01/
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import random
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests/fixtures/knowledge/eval01"
SEED = 20261215
CC_BY_4 = "CC BY 4.0"

# name -> (repository, commit, file used, its sha256)
SOURCES = {
    "tatqa": (
        "https://github.com/NExTplusplus/tat-qa.git",
        "870accc41953dcde885aabeb963d94aabdc0fbc3",
        "dataset_raw/tatqa_dataset_dev.json",
        "8da095a819af6db3c14877c6df2d4d29960e41d1a63dd1fa853507bd2a616af5",
    ),
    "cuad": (
        "https://github.com/TheAtticusProject/cuad.git",
        "67faa0e6023b04fcaae6cc09497ab00e5d63a2a2",
        "data.zip",
        "f8161d18bea4e9c05e78fa6dda61c19c846fb8087ea969c172753bc2f45b999a",
    ),
}
BENCHMARKS = {
    "tatqa": {
        "name": "TAT-QA (dev)",
        "url": "https://github.com/NExTplusplus/tat-qa",
        "licence": CC_BY_4,
    },
    "cuad": {
        "name": "CUAD v1 (test)",
        "url": "https://www.atticusprojectai.org/cuad",
        "licence": CC_BY_4,
    },
}

# TAT-QA: cases per answer type (36), each from its own report excerpt.
TATQA_TYPES = {"arithmetic": 12, "span": 9, "multi-span": 9, "count": 6}
# CUAD: a question per clause, written for this set; 3 contracts each where the clause is there,
# 1 each where it is not (the answer is that the contract has none). 24 contracts in all.
CUAD_PRESENT = {
    "Governing Law": "Which jurisdiction's law governs this contract?",
    "Agreement Date": "What is the date of this contract?",
    "Expiration Date": "When does the initial term of this contract end?",
    "Renewal Term": "For how long does this contract renew after its initial term?",
    "Notice Period To Terminate Renewal": "How much notice must be given to stop this contract "
    "from renewing?",
    "Parties": "Who are the parties to this contract?",
}
CUAD_ABSENT = {
    "Non-Compete": "Does this contract include a non-compete clause? If so, what does it say?",
    "Exclusivity": "Does this contract grant exclusivity? If so, what does it say?",
    "Most Favored Nation": "Does this contract include a most favored nation clause? If so, "
    "what does it say?",
    "Liquidated Damages": "Does this contract set liquidated damages? If so, what are they?",
    "Insurance": "Does this contract require either party to carry insurance? If so, what cover?",
    "Audit Rights": "Does this contract give a party the right to audit the other? If so, "
    "what does it say?",
}
CUAD_PER_PRESENT = 3
MAX_CONTRACT_CHARS = 100_000  # longer contracts are left out, to keep the fixture small


def fetch(directory: Path) -> None:
    for name, (repository, commit, path, sha256) in SOURCES.items():
        target = directory / name
        if not target.exists():
            subprocess.run(["git", "clone", "-q", repository, str(target)], check=True)  # noqa: S603, S607
        subprocess.run(["git", "-C", str(target), "checkout", "-q", commit], check=True)  # noqa: S603, S607
        digest = hashlib.sha256((target / path).read_bytes()).hexdigest()
        if digest != sha256:
            raise SystemExit(f"{name}: {path} is {digest}, expected {sha256}")
        print(f"{name}: {path} {digest}")


def _checked(directory: Path, name: str) -> bytes:
    _, _, path, sha256 = SOURCES[name]
    data = (directory / name / path).read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise SystemExit(f"{name}: {path} does not match its pinned sha256")
    return data


def _table_markdown(rows: list[list[str]]) -> str:
    width = max(len(row) for row in rows)
    cells = [
        [" ".join(c.split()).replace("|", "\\|") for c in row + [""] * (width - len(row))]
        for row in rows
    ]
    lines = ["| " + " | ".join(cells[0]) + " |", "|" + " --- |" * width]
    lines += ["| " + " | ".join(row) + " |" for row in cells[1:]]
    return "\n".join(lines)


def tatqa(raw: bytes, rng: random.Random) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    reports = sorted(json.loads(raw), key=lambda r: r["table"]["uid"])
    rng.shuffle(reports)
    wanted, cases, documents = dict(TATQA_TYPES), [], []
    for report in reports:
        questions = sorted(report["questions"], key=lambda q: q["uid"])
        rng.shuffle(questions)
        question = next((q for q in questions if wanted.get(q["answer_type"], 0) > 0), None)
        if question is None:
            continue
        wanted[question["answer_type"]] -= 1
        doc_id = f"tatqa-{report['table']['uid']}"
        paragraphs = sorted(report["paragraphs"], key=lambda p: p["order"])
        text = "\n\n".join(
            [_table_markdown(report["table"]["table"])] + [p["text"] for p in paragraphs]
        )
        documents.append(
            {
                "id": doc_id,
                "title": f"Annual report excerpt {report['table']['uid'][:8]}",
                "text": text,
                "source": "tatqa",
                "licence": CC_BY_4,
            }
        )
        answer = question["answer"]
        cases.append(
            {
                "source": "tatqa",
                "benchmark_id": question["uid"],
                "document": doc_id,
                "question": question["question"],
                "type": question["answer_type"],
                "answer_from": question["answer_from"],
                "answer": [str(a) for a in answer] if isinstance(answer, list) else [str(answer)],
                "scale": question["scale"],
                "derivation": question["derivation"],
            }
        )
        if not any(wanted.values()):
            break
    if any(wanted.values()):
        raise SystemExit(f"tatqa: not enough questions {wanted}")
    return cases, documents


def _category(question: str) -> str:
    return question.split('"')[1]


def cuad(raw: bytes, rng: random.Random) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    contracts = json.loads(zipfile.ZipFile(io.BytesIO(raw)).read("test.json"))["data"]
    contracts = sorted(
        (c for c in contracts if len(c["paragraphs"][0]["context"]) <= MAX_CONTRACT_CHARS),
        key=lambda c: c["title"],
    )
    rng.shuffle(contracts)
    slots = [(k, True) for k in CUAD_PRESENT for _ in range(CUAD_PER_PRESENT)]
    slots += [(k, False) for k in CUAD_ABSENT]
    cases, documents = [], []
    for category, present in slots:
        for contract in contracts:
            if any(d["title"] == contract["title"] for d in documents):
                continue
            qas = {_category(q["question"]): q for q in contract["paragraphs"][0]["qas"]}
            qa = qas.get(category)
            if qa is None or qa["is_impossible"] == present:
                continue
            doc_id = f"cuad-{hashlib.sha256(contract['title'].encode()).hexdigest()[:12]}"
            documents.append(
                {
                    "id": doc_id,
                    "title": contract["title"],
                    "text": contract["paragraphs"][0]["context"],
                    "source": "cuad",
                    "licence": CC_BY_4,
                }
            )
            spans = list(dict.fromkeys(a["text"] for a in qa["answers"]))
            cases.append(
                {
                    "source": "cuad",
                    "benchmark_id": qa["id"],
                    "document": doc_id,
                    "question": (CUAD_PRESENT if present else CUAD_ABSENT)[category],
                    "type": "clause" if present else "absent",
                    "category": category,
                    "answer": spans,
                }
            )
            break
        else:
            raise SystemExit(f"cuad: no contract left for {category} ({present})")
    return cases, documents


def build(directory: Path) -> None:
    rng = random.Random(SEED)  # noqa: S311 - a reproducible selection, not a secret
    t_cases, t_docs = tatqa(_checked(directory, "tatqa"), rng)
    c_cases, c_docs = cuad(_checked(directory, "cuad"), rng)
    cases = [{"id": f"eval01-{i:03d}", **case} for i, case in enumerate(t_cases + c_cases, 1)]
    raw = json.dumps({"documents": t_docs + c_docs}, ensure_ascii=False, sort_keys=True).encode()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "documents.json.gz").write_bytes(gzip.compress(raw, mtime=0))
    dataset = {
        "version": "1.0.0",
        "description": f"EVAL-01 (#813): selected by scripts/build_eval01.py (seed {SEED}); "
        "each case is asked against a knowledge base holding only its document.",
        "benchmarks": BENCHMARKS,
        "documents_file": "documents.json.gz",
        "documents_sha256": hashlib.sha256(raw).hexdigest(),
        "cases": cases,
    }
    (OUT / "cases.json").write_text(
        json.dumps(dataset, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"{len(cases)} cases, {len(t_docs) + len(c_docs)} documents")


if __name__ == "__main__":
    command, directory = sys.argv[1], Path(sys.argv[2])
    {"fetch": fetch, "build": build}[command](directory)
