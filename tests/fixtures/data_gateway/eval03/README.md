# EVAL-03: combined answers on BIRD Mini-Dev (#815)

36 questions from **BIRD Mini-Dev**, 2026 update, that each need a short note and the data:
`thrombosis_prediction` (23 questions) and `financial` (13). BIRD gives each question an
"evidence" note (a threshold, a code's meaning, a convention). Here the note is taken out of the
question and stored as the asker's only document, titled "Data notes", and the database is a
Data Gateway source. A correct answer needs both.

- **Source:** huggingface.co/datasets/birdsql/bird_mini_dev at revision
  `5b256b5a9c17478f06ed6912612e9a14d17065c8`, as for EVAL-02.
  - Questions, evidence and gold SQL come from `data/mini_dev_postgresql.jsonl`.
  - Column descriptions come from `baseline_inference/schemas/postgresql.json`.
  - The databases are the `pg_dump` files in the same image layer as EVAL-02's
    (`sha256:0b89a082050526e9fd97e0402c0322036ad8f3f61de7157ce4812c0b4412f826`).
- **Licence:** CC BY-SA 4.0, from the dataset card. Every file in this directory is derived
  from BIRD Mini-Dev and is shared under the same licence, with attribution to the BIRD team:
  Li et al., "Can LLM Already Serve as a Database Interface? A BIg Bench for Large-Scale
  Database Grounded Text-to-SQLs", NeurIPS 2023. The databases themselves are not committed.
- **Built by** `scripts/build_eval03.py`. No sampling: every question that passes the rule
  below is kept.
  - **The note must be needed.** Most notes in the 2026 update only restate their question.
    A case is kept only if its gold SQL uses a value (a quoted string, or a number other than
    0, 1, 2 and 100) that the note states and that neither the question nor the semantic model's
    column descriptions state. `needs` lists those values.
  - **Hand adjustments**, each with its reason in the script:
    - out: 207, 209, 406, 450 (the value is one a reader takes from the question's own words);
    - in: 388 (positive CRP is stored as a trailing `+`, which the note calls "plus-marked").
  - **Databases:** `thrombosis_prediction` and `financial` hold most such notes (lab thresholds,
    bank codes). None of the questions is in EVAL-02's set, which used other databases.
  - **Row limit:** every gold query returns 1 to 50 rows. `expected_rows` holds those rows, and
    `expected` holds them as text for the figure check.
  - **Semantic model:** each `<db>.ossie.yaml` is written as for EVAL-02. The model accepts
    only plain lower-case column names, so ten thrombosis columns are left out of it, among
    them `"U-PRO"` (proteinuria) and `"T-BIL"` (total bilirubin). The engine still sees them by
    name in the schema, but without BIRD's description.
- **Audit:** before any run, each case's question was read against its gold SQL and rows.
  - Spot checks:
    - 229: interest 91 minus penalty interest 596 gives −505.
    - 420: counting the `>=300` and `+2(100)` forms of proteinuria too leaves the key unchanged.
    - 425: blank and `+(` admissions count as admitted, as the note says.
  - All 36 hold.
  - Some keys are long: 221 is 46 rows of 7 values, and 222 is one row of 17 values. They are
    kept, so the figure check is strict on them.
- **Frozen:** the hashes of `cases.json`, `sources.json` and both models are in
  `tests/evals/data_gateway_eval03.py`, committed before any run. The set must not be used to
  tune the agent or the gateway.

## Gateway set 1 (DG-02.22)

`gateway-1.json` is for the Data Gateway alone, in EVAL-02's form: each question asked of `ask`
with BIRD's evidence appended, scored by its rows (`scripts/build_eval03.py gateway`). It holds
every other question on the two databases whose gold query returns 1 to 50 rows: 56 on
`thrombosis_prediction` and 24 on `financial`, none of them in `cases.json` or
`heldout-1.json`. Its audit read each question against its gold SQL and kept all 80; one key
(453, a diagnosis) holds a stored control character, as the data does.

- **Frozen:** `gateway-1.json` has SHA-256
  `b541336a3f9df4d011ba03c39b538e7f93e918c50f2d4257ffd545f063d0f078`, committed before any run.
