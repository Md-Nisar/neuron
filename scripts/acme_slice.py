# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Cut Acme's frozen slice from the CFPB Consumer Complaint Database (DG-01.01, D33).

    curl -sS -o complaints.csv.zip https://files.consumerfinance.gov/ccdb/complaints.csv.zip
    uv run python scripts/acme_slice.py complaints.csv.zip tests/fixtures/acme

Keeps complaints received in YEAR whose SHA-256 of the Complaint ID, read as an integer, is
divisible by SAMPLE_EVERY: a uniform, deterministic 1% sample. Only the columns in COLUMNS are
written, so a consumer narrative can never enter the slice. The upstream file is refreshed daily,
so the slice is committed and checked by hash; this script records how it was made.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

COMPLAINT_ID = "Complaint ID"

SOURCE_URL = "https://files.consumerfinance.gov/ccdb/complaints.csv.zip"
YEAR = "2025"
SAMPLE_EVERY = 100
SLICE_NAME = "complaints_2025_1pct.csv.gz"
COLUMNS = (
    COMPLAINT_ID,
    "Date received",
    "Product",
    "Sub-product",
    "Issue",
    "Sub-issue",
    "Company",
    "State",
    "ZIP code",
    "Tags",
    "Submitted via",
    "Date sent to company",
    "Company response to consumer",
    "Company public response",
    "Timely response?",
)


def sampled(complaint_id: str) -> bool:
    return int(hashlib.sha256(complaint_id.encode()).hexdigest(), 16) % SAMPLE_EVERY == 0


def cut(rows: csv.DictReader[str]) -> list[dict[str, str]]:
    missing = set(COLUMNS) - set(rows.fieldnames or ())
    if missing:
        raise ValueError(f"source lacks columns: {sorted(missing)}")
    kept = [
        {c: row[c] for c in COLUMNS}
        for row in rows
        if row["Date received"].startswith(YEAR) and sampled(row[COMPLAINT_ID])
    ]
    return sorted(kept, key=lambda r: int(r[COMPLAINT_ID]))


def write_slice(rows: list[dict[str, str]], path: Path) -> None:
    # mtime=0 keeps the gzip bytes identical across runs.
    # The maintainer's own path, not untrusted input.
    with path.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz:  # NOSONAR
        text = io.TextIOWrapper(gz, encoding="utf-8", newline="")
        writer = csv.DictWriter(text, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        text.flush()
        text.detach()


def main(argv: list[str]) -> int:
    # The maintainer's own paths on their own machine, not untrusted input.
    source, out_dir = Path(argv[1]), Path(argv[2])
    with (
        zipfile.ZipFile(source) as archive,
        archive.open(archive.namelist()[0]) as member,
    ):  # NOSONAR
        rows = cut(csv.DictReader(io.TextIOWrapper(member, encoding="utf-8", newline="")))
    slice_path = out_dir / SLICE_NAME
    write_slice(rows, slice_path)
    manifest = {
        "source_url": SOURCE_URL,
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),  # NOSONAR
        "source_downloaded_utc": argv[3] if len(argv) > 3 else None,
        "year": YEAR,
        "sample": f"sha256(Complaint ID) % {SAMPLE_EVERY} == 0",
        "slice": SLICE_NAME,
        "slice_sha256": hashlib.sha256(slice_path.read_bytes()).hexdigest(),  # NOSONAR
        "rows": len(rows),
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")  # NOSONAR
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
