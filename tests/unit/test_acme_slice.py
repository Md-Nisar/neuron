"""Acme's frozen CFPB slice (DG-01.01, D33): hash, shape and how it was cut."""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
from scripts import acme_slice

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "acme"
MANIFEST = json.loads((FIXTURE / "manifest.json").read_text())


def _rows() -> list[dict[str, str]]:
    with gzip.open(FIXTURE / MANIFEST["slice"], "rt", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_slice_matches_its_manifest() -> None:
    data = (FIXTURE / MANIFEST["slice"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == MANIFEST["slice_sha256"]
    assert len(_rows()) == MANIFEST["rows"]


def test_slice_holds_only_allowed_columns_and_no_narrative() -> None:
    rows = _rows()
    assert tuple(rows[0]) == acme_slice.COLUMNS
    assert not any("narrative" in c.lower() for c in rows[0])


def test_slice_is_the_documented_sample() -> None:
    rows = _rows()
    assert all(r["Date received"].startswith(MANIFEST["year"]) for r in rows)
    assert all(acme_slice.sampled(r["Complaint ID"]) for r in rows)


def _source_zip(tmp_path: Path, rows: list[dict[str, str]], header: list[str]) -> Path:
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=header)
    writer.writeheader()
    writer.writerows(rows)
    path = tmp_path / "complaints.csv.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("complaints.csv", text.getvalue())
    return path


def _source_row(complaint_id: str, received: str) -> dict[str, str]:
    row = dict.fromkeys(acme_slice.COLUMNS, "x")
    row.update({"Complaint ID": complaint_id, "Date received": received})
    row["Consumer complaint narrative"] = "private words"
    return row


def test_cut_keeps_the_sample_drops_narratives_and_is_deterministic(tmp_path: Path) -> None:
    ids = [str(i) for i in range(1, 3000)]
    kept = {i for i in ids if acme_slice.sampled(i)}
    rows = [_source_row(i, "2025-03-01") for i in reversed(ids)] + [_source_row("7", "2024-12-31")]
    header = [*acme_slice.COLUMNS, "Consumer complaint narrative"]
    source = _source_zip(tmp_path, rows, header)
    out_a, out_b = tmp_path / "a", tmp_path / "b"
    out_a.mkdir()
    out_b.mkdir()
    assert acme_slice.main(["", str(source), str(out_a)]) == 0
    assert acme_slice.main(["", str(source), str(out_b)]) == 0
    slice_a = (out_a / acme_slice.SLICE_NAME).read_bytes()
    assert slice_a == (out_b / acme_slice.SLICE_NAME).read_bytes()
    with gzip.open(out_a / acme_slice.SLICE_NAME, "rt", encoding="utf-8", newline="") as f:
        written = list(csv.DictReader(f))
    assert [r["Complaint ID"] for r in written] == sorted(kept, key=int)
    assert "Consumer complaint narrative" not in written[0]


def test_cut_refuses_a_source_missing_a_column(tmp_path: Path) -> None:
    header = [c for c in acme_slice.COLUMNS if c != "State"]
    source = _source_zip(tmp_path, [], header)
    with pytest.raises(ValueError, match="State"):
        acme_slice.main(["", str(source), str(tmp_path)])
