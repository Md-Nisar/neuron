# EVAL-02 baseline: the Data Gateway on BIRD Mini-Dev (#814)

Date: 2026-12-15. System under test: `main` at `208053c`, with no change to `src/`. The harness,
grading and set were added on top as test code. The set was frozen and pushed in `509c2bb`,
before any run.

## What was run

- **Set:** 74 questions from BIRD Mini-Dev's 2026 update (CC BY-SA 4.0), in
  `tests/fixtures/data_gateway/eval02/`. The fixture README covers how they were chosen, the
  licence and the audit.
  - 25 questions each on `superhero` and `toxicology`, and 24 on `formula_1`.
  - Each kept question's gold query returns 1 to 50 rows.
  - Every expected answer was read against its gold SQL before the run. One question was
    dropped: its key is in UTC, but it asks for local time.
- **Sources:**
  - Each database is a gateway source in its own schema, read through its own read-only data
    role.
  - Every text column is a `category`.
  - The engine is sent the schema only (`egress: schema_only`), as for Acme.
  - Each source has a semantic model written from BIRD's own column descriptions, without
    their example values. It has no certified terms, metrics or verified queries.
- **Path:** each question goes once through `ask`, as B8's do: the baseline engine, the value
  check, the validator and the executor.
  - BIRD's evidence, where a question has it, is sent as part of the question.
  - Rate limits are retried. No model call failed after its retries.
- **Model:** `nvidia/nemotron-3-ultra-550b-a55b` on NVIDIA's free tier, with reasoning off and
  the default 45 s engine limit. The run took 42 minutes, with a median of 26 s per question.
- **Scoring** (`tests/evals/data_gateway_eval02.py`) uses B8's row comparator. It compares
  rows as a multiset, with columns in any order, extra columns allowed, and numbers equal to
  two decimal places. This is more lenient than BIRD's own execution accuracy, which
  rejects extra columns.
- **Reports:** `eval-02-baseline.json` holds the rates. `eval-02-baseline-units.jsonl` holds
  each reply, with its rows and statement.

## Results

The figures are 95% Wilson intervals, and n is the number of questions.

| Group | n | Correct | 95% interval | Wrong | Refused | Validation failed |
|---|---|---|---|---|---|---|
| All | 74 | 24 (32%) | 0.23 – 0.44 | 32 | 13 | 5 |
| formula_1 | 24 | 14 (58%) | 0.39 – 0.76 | 4 | 3 | 3 |
| superhero | 25 | 5 (20%) | 0.09 – 0.39 | 17 | 2 | 1 |
| toxicology | 25 | 5 (20%) | 0.09 – 0.39 | 11 | 8 | 1 |

There were no clarifications, timeouts or engine errors. By hand, 25 of 74 are right
(0.24 – 0.45). Case 073 gave the runner-up's gap as 9806 milliseconds, which the key writes
as `+9.806`.

## Why answers failed (by hand, from each statement)

**Values the engine cannot see: 23 of the 49 failures.** With the schema alone, the engine
does not know how each database writes its values:

- 9 wrong answers in `superhero` read a weight or height of 0, which this database uses for
  "not recorded", as a real value. They filter on `IS NOT NULL` where the key filters `> 0`.
- 5 wrong answers in `superhero` miss that a full name of `'-'` and the colour `'No Colour'`
  mean "unknown".
- 5 wrong answers in `toxicology` write element symbols in upper case (`'O'`, `'Cl'`), but the
  data stores them in lower case. Each comparison sits where the value check does not look, by
  design: in a `CASE`, a `FILTER`, a `WITH` clause, under `OR` or in an outer join, where a
  value missing from the data can be right. These queries counted nothing and returned 0.
- 4 refusals are the value check working as intended. It found a compared value with no match
  in the data (`'C'`, `'P'`, `'intelligence'`, `'double'`) and refused, rather than answering
  from a filter that matches nothing.

**Engine errors on the data's meaning: 12 wrong answers.**

- 4 left out part of what was asked: a zero row the question asks for (3), or the difference
  between two counts.
- 8 are logic errors:
  - an inner join dropped heroes with no publisher;
  - bonds were counted twice;
  - entries were counted where the question asks for drivers;
  - `fastestlap = 1` was used for the fastest-lap rank.

**Refusals without SQL: 6.** The engine judged the question not answerable from the schema.
Each of these questions is answerable.

**Statements that failed validation: 5.**

- 3 used the regular-expression match `~`, which the validator does not allow.
- 2 were real engine errors that the validator caught: a column that does not exist, and a
  column its `WITH` clause never selected.

**Unclear: 3 refusals.** Their recorded first statement does not explain the refusal. The
engine probably tried again, and only the first statement is kept.

No statement changed data. Every statement ran under the source's read-only data role.

## Reading this result

- **This is not comparable with BIRD's leaderboard.** BIRD's baselines prompt with the schema
  and example values. The gateway, by design, sends this engine the schema only (ADR 0016,
  decision 8). That one difference accounts for about half of the failures here. The
  comparator is also more lenient than BIRD's.
- **This is a single engine call per question**, with no exploration of the data. BIRD's 2026
  update says it expects an agent that explores the database.
- **The sources are bare.** Acme has a hand-written model, certified terms and verified
  queries; these sources have none. In this baseline, the gateway's answer to what such a
  model would give is missing.
- **The data may be contaminated.** BIRD has been public since 2023, and its gold SQL may be
  in the model's training data. Read the scores as indicative.
- **The intervals are wide.** Each database has about 25 questions. The large differences
  between databases follow their value conventions more than their difficulty.
- **This set is now used.** It must not be used to tune the gateway.

## Follow-ups (owner's choice; each needs a new frozen sample to measure)

1. **Sample values for such sources.** Run the same three databases with
   `egress: sample_values`, on a new sample. That would measure how much of the 23 is the
   egress policy.
2. **Near matches from the value check.** When a compared value is missing, the check could
   offer the value that differs only in case (`'O'` → `'o'`), so the engine can ask again
   instead of refusing.
3. **Regular expressions in the validator.** Decide whether `~` with a constant pattern should
   be allowed. It is refused today.
4. **Hand-written models.** Write semantic models for BIRD's databases with their value
   conventions (0 as unknown, `'-'`), as Acme's model does, and measure the difference.
