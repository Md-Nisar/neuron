# EVAL-04: may stored values go to the engine's model? (DG-02.25)

214 questions from **BIRD Mini-Dev**, on the six of its PostgreSQL databases that no earlier set
used: `card_games`, `california_schools`, `student_club`, `codebase_community`,
`european_football_2` and `debit_card_specializing`.

- **Source and licence:** as `../eval02/README.md`. Every file here is derived from BIRD Mini-Dev
  and shared under CC BY-SA 4.0, with attribution to the BIRD team.
- **Built by** `scripts/build_eval04.py`. Every question is kept whose gold query returns 1 to 50
  rows and which, with BIRD's evidence, fits the gateway's 1,000 characters. None is sampled.
- **Not audited by hand,** unlike EVAL-02: some keys may be wrong. Both arms meet the same keys,
  so the comparison stands, but neither arm's rate is an accuracy figure to quote.
- **Frozen:** `cases.json` has SHA-256
  `f3224b495974685ff443c38300185d613c0bb91ff6dc20aee77f5e503c94cf0b`, committed before any run.

- **Used once,** on 2026-12-22 (`docs/releases/eval-04/dg-02.25-record.md`): it must not be used
  to tune the gateway and then measure it.

## What is compared

`scripts/run_eval04.py` asks each question twice, with the source's `egress` set to
`schema_only` and to `sample_values`. In the second, the engine's prompt lists every value of
each short `category` column (30 values or fewer), read under the caller's role. Nothing else
differs.

## Pass mark, agreed with the owner before the run

The change is kept, off by default, only if both hold over the questions neither arm lost to a
failed model call:

1. `sample_values` answers at least 10 percentage points more questions correctly, with an exact
   McNemar p below 0.05.
2. It gives no more wrong answers than `schema_only`.

Otherwise the code is dropped and the record kept. `codebase_community` has no short category
column, so its questions cannot gain; they are counted all the same.
