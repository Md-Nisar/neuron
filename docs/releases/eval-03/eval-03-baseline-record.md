# EVAL-03 baseline: documents and data together on BIRD Mini-Dev (#815)

Date: 2026-12-15. System under test: `main` at `9ecbc31`, with no change to `src/`. The harness,
grading and set were added on top as test code. The set was frozen and pushed in `9962825`,
before any run.

## What was run

- **Set:** 36 questions from BIRD Mini-Dev's 2026 update (CC BY-SA 4.0), in
  `tests/fixtures/data_gateway/eval03/`: 23 on `thrombosis_prediction` and 13 on `financial`.
  None is in EVAL-02. The fixture README covers the licence, the selection rule, the hand
  adjustments and the audit.
  - A question is kept only if its gold SQL uses a value that only BIRD's evidence note gives:
    the value is in the note, not in the question, and not in the semantic model. So a correct
    answer needs both the note and the data.
  - Each kept question's gold query returns 1 to 50 rows.
- **Documents:** each question has its own user and its own knowledge base, which holds one
  document, "Data notes", containing that question's evidence note. The question is sent
  without the note.
- **Data:** both databases are gateway sources, each read through its own read-only data role.
  Every user may use both. The engine is sent the schema only (`egress: schema_only`).
  - Each source has a semantic model written from BIRD's column descriptions, with no
    certified terms, metrics or verified queries.
  - **Limitation:** the semantic model accepts only plain lower-case column names. Ten
    `thrombosis_prediction` columns, such as `"T-BIL"` and `"Examination Date"`, are left out
    of it. The engine still sees them in the schema.
- **Path:** the full agent, as in the combined harness: `search_knowledge`, the data tools, and
  the gateway's `ask` with its value check, validator and executor. Each question is asked once.
  Rate limits are retried, and no case ended in an error.
- **Model:** `nvidia/nemotron-3-ultra-550b-a55b` on NVIDIA's free tier, for both the agent and
  the engine. The engine ran with reasoning off and the default 45 s limit. The run took
  90 minutes. 121 of 550 model calls were first answered 429 and retried.
- **Measures** (`tests/evals/data_gateway_eval03.py`):
  - `passed`: the answer keeps a citation of "Data notes" and a data citation.
  - `figures`: the answer states the gold rows' figures.
  - `both`: both of these hold.
- **Reports:** `eval-03-baseline.json` holds the rates. `eval-03-baseline-units.jsonl` holds
  each case's answer, tools, gateway replies and nudges.

## Results

The figures are 95% Wilson intervals, and n is the number of questions.

| Group | n | Passed | Figures | Both | Both, 95% interval |
|---|---|---|---|---|---|
| All | 36 | 8 | 5 | 5 (14%) | 0.06 – 0.29 |
| thrombosis_prediction | 23 | 8 | 5 | 5 (22%) | 0.10 – 0.42 |
| financial | 13 | 0 | 0 | 0 | 0.00 – 0.23 |

For `passed` alone, the interval is 0.12 – 0.38 overall.

By hand, one more case has the right figures. Case 019 gave both expected percentages, but it
asked which admission code means "admitted" instead of answering. Its note says the `+` code
means "admitted", but it did not cite the note. Its `figures` result counts it as right, and its
`passed` result counts it as a failure.

## Why answers failed (by hand, from each case's tools, gateway replies and answer)

Of 36 cases, 31 did not give the right figures with both citations.

**The agent stopped mid-plan: 10 cases** (9 `financial`, 1 `thrombosis_prediction`). The final
answer is a plan, such as "Let me first check what data sources are available", with no figure.
In 4 of these, no `ask` reached a source: the only calls were refused for a guessed `source_id`, or none was made. In 2, an
`ask` on `financial` timed out at 45 s. None of the 13 `financial` cases gave an answer from the
data.

**The data service refused, and the agent said the data lacked it: 16 cases.**
- 12 had at least one `not_in_data`. Each answer says the sources do not hold the data, which
  is wrong: every question is answerable.
- 4 had only `validation_failed`.
- The smoke diagnosis of case 001 shows one cause. The engine wrote `sex = 'male'`, but the data
  stores `'M'`, so the value check refused. This is EVAL-02's hidden-value finding again. The
  report does not keep the engine's statements, so the other refusals are not broken down.

**No `ask` after looking up terms: 2 cases.** The agent searched the semantic model, found no
certified term, and said the data had none.

**Wrong figures with both citations: 3 cases.**
- 001 gave the ratio the wrong way round, with other counts: 1.78 instead of 0.22.
- 008 and 010 gave wrong counts.

**Patterns across cases:**
- 17 of 36 cases began with a guessed, wrong `source_id`, refused as `source_forbidden`. The
  user has two sources, so DG-02.14's single-source fallback does not apply. Each guess cost
  one of the run's model calls.
- 12 cases did not cite the note.

No statement changed data. Every statement ran under the source's read-only data role.

## Reading this result

- **The set is built to be hard.** Every question depends on a value that the engine cannot
  see without the note, and many ask for several figures at once. EVAL-02's single `ask` call
  got 32% on easier questions without the agent.
- **`financial` failed entirely.** Most of its failures (9 of 13) are in the agent's loop:
  plans as answers, time-outs and no query. Only 4 are refusals by the data service. This points at the run's model-call
  budget on long, multi-part questions, and at the guessed `source_id`s that spend it.
- **The data may be contaminated.** BIRD has been public since 2023, and its gold SQL may be in
  the model's training data. Read the scores as indicative.
- **The intervals are wide,** with 13 to 23 questions per database.
- **This set is now used.** It must not be used to tune the agent or the gateway.

## Follow-ups (owner's choice; each needs a new frozen sample to measure)

1. **A `source_id` guess with several sources.** The agent could be shown its source ids
   before its first data call, or `data_list_sources` could be required first. Today, the first
   call is wasted in half the cases.
2. **Plans as answers.** When the final answer only announces a next step, treat it like a
   declined data query and ask once more, or say plainly that the question was not answered.
3. **Hidden values.** EVAL-02's follow-ups 1, 2 and 4 apply here too: sample values, near
   matches from the value check, and hand-written models with each database's codes.
4. **Quoted column names in the semantic model.** Allow quoted names such as `"T-BIL"`, so that
   real schemas need not be renamed to be modelled.
5. **Keep the engine's statements in the harness report**, so that refusals can be broken down
   without a second run.
