# EVAL-02: BIRD Mini-Dev on the Data Gateway (#814)

74 questions from **BIRD Mini-Dev**, 2026 update. Each is asked of three of BIRD's PostgreSQL
databases, which are loaded as Data Gateway sources: `superhero` (25 questions), `toxicology` (25)
and `formula_1` (24).

- **Source:** huggingface.co/datasets/birdsql/bird_mini_dev at revision
  `5b256b5a9c17478f06ed6912612e9a14d17065c8`.
  - Questions, evidence and gold SQL come from `data/mini_dev_postgresql.jsonl`.
  - Column descriptions come from `baseline_inference/schemas/postgresql.json`.
  - The databases are the `pg_dump` files in BIRD's PostgreSQL image
    (`3036197201/bird-mini-dev-postgresql`), in its layer
    `sha256:0b89a082050526e9fd97e0402c0322036ad8f3f61de7157ce4812c0b4412f826`.
- **Licence:** CC BY-SA 4.0, from the dataset card. Every file in this directory is derived
  from BIRD Mini-Dev and is shared under the same licence, with attribution to the BIRD team:
  Li et al., "Can LLM Already Serve as a Database Interface? A BIg Bench for Large-Scale
  Database Grounded Text-to-SQLs", NeurIPS 2023. The databases themselves are not committed.
- **Built by** `scripts/build_eval02.py`, with seed `20261215`.
  - Every gold query was run against the loaded databases. A question was kept only if its
    query returns 1 to 50 rows, since the gateway returns at most 50.
  - 25 questions were sampled per database.
  - `expected` holds each gold query's rows.
  - Each `<db>.ossie.yaml` is written from the database's catalog and keys, plus BIRD's column
    descriptions. The descriptions' example values are left out, because the sources send the
    engine the schema only.
- **Audit:** before any run, each sampled question was read against its gold SQL and expected
  rows. One was dropped: BIRD question 259 asks for a finish in the circuit's local clock time,
  but `races.time` is in UTC, so its key is the UTC time. The other 74 hold.
- **Frozen:** `cases.json` has SHA-256
  `9927a209529261d6dda7bc9c7205e365dd15cb1f2b1cc97eca1769f519615c45`, committed before any run.
  It must not be used to tune the gateway.

## Held-out set 1 (DG-02.22)

`heldout-1.json` holds the 57 other questions on these three databases whose gold query returns
1 to 50 rows (`scripts/build_eval02.py heldout`): 28 on `formula_1`, 24 on `superhero` and 5 on
`toxicology`. It shares no question with `cases.json`. Its audit read each question against its
gold SQL and dropped two, 288 and 290, for the reason 259 was dropped: each asks for a local
start time, but its key reads `races.time`.

- **Frozen:** `heldout-1.json` has SHA-256
  `1aa7fe64daf4e7f23822a0ff1f6343fb3a78f67d6a42f6f5ba7d114790813d6c`, committed before any run.
