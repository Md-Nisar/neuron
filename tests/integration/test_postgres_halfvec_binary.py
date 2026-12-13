"""KI-03: vectors go to Postgres in pgvector's binary form and store exactly what text did."""

from __future__ import annotations

import os
import random
import struct
from array import array

import psycopg
import pytest

from neuron_agent.knowledge.ingest import HalfVector, _HalfVectorDumper

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

_DSN = os.environ.get("APP_TEST_POSTGRES_DSN")


def _text(values: list[float]) -> str:
    """The decimal text the ingester sent before."""
    return "[" + ",".join(repr(float(v)) for v in values) + "]"


def test_binary_and_text_store_the_same_vector() -> None:
    if not _DSN:
        pytest.skip("APP_TEST_POSTGRES_DSN is not set")
    rng = random.Random(7)  # noqa: S311 - reproducible test vectors, not secrets
    # float32, as the ingester keeps each vector (`embed_passages`).
    vectors = [list(array("f", [rng.uniform(-1, 1) for _ in range(1024)])) for _ in range(200)]
    vectors.append(list(array("f", [0.0, 1e-8, -1e-8, 65504.0, -65504.0, 0.333333])))
    with psycopg.connect(_DSN) as conn:
        try:
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        except psycopg.errors.InsufficientPrivilege:
            pytest.skip("pgvector is not installed")
        conn.execute("CREATE TEMP TABLE v (binary_form halfvec, text_form halfvec)")
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO v VALUES (%s, %s::text::halfvec)",
                [(HalfVector(values), _text(values)) for values in vectors],
            )
        different = conn.execute(
            "SELECT count(*) FROM v WHERE binary_form::text <> text_form::text"
        ).fetchone()
    assert different == (0,)


def test_the_binary_form_is_a_tenth_of_the_text() -> None:
    rng = random.Random(1)  # noqa: S311 - reproducible test vectors, not secrets
    values = [rng.uniform(-1, 1) for _ in range(1024)]
    binary = _HalfVectorDumper(HalfVector).dump(HalfVector(values))
    assert binary[:4] == struct.pack(">hh", 1024, 0)
    assert len(binary) == 4 + 2 * 1024
    assert len(binary) * 8 < len(_text(values).encode())
