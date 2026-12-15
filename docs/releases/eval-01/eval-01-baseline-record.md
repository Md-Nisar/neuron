# EVAL-01 baseline: documents on TAT-QA and CUAD (#813)

Date: 2026-12-15. System under test: `main` at `63a4189` (DG-02.21), with no change to `src/`.
The harness and grading were added on top of it as test code only.

## What was run

- **Set:** EVAL-01's 60 cases in `tests/fixtures/knowledge/eval01/`. The cases were frozen by
  hash (`cases.json`, SHA-256 `6915ef8d…c4ca8e1d536f775594c89423bfc1`) and pushed in `672ba1f`,
  before any run.
  - 36 TAT-QA cases: an annual report excerpt with its table, asked a span, multi-span, count
    or arithmetic question.
  - 24 CUAD cases: a whole contract, asked about 6 clause types. 18 contracts hold the clause
    and 6 do not.
- **Isolation:** each case has its own knowledge base and principal, holding only its document.
- **Ingestion:** each document is uploaded as Markdown through `KnowledgeBases.upload` and
  ingested by the real worker, on the worker's database role, with NVIDIA embeddings. All 60
  were ready.
- **Model:** `nvidia:nvidia/nemotron-3-ultra-550b-a55b` on NVIDIA's free tier, at 20 model
  calls a minute. The tools are `list_knowledge_bases`, `search_knowledge`,
  `get_document_excerpt` and `query_table`.
- **Harness:** `tests/integration/test_live_knowledge_eval01.py`. Grading is in
  `tests/evals/knowledge_eval01.py`, against each benchmark's own answer key, with no model
  judge.
- **Run:** about 97 minutes (median 17.6 s a case) and 446k provider tokens. No run hit the
  step limit.
  - Case 059 hit the free tier's rate limit and was recorded as an infrastructure error, not
    scored. It was re-run alone on the same code.
  - The reports are `eval-01-baseline.json` (59 cases) and `eval-01-baseline-059.json`.

## Hand check and grading fixes

Every one of the 60 answers was read against its key.

The grader marked four TAT-QA answers incorrect. Three of those were right:

| Case | Key | Answer | Why it was missed |
|---|---|---|---|
| 004 | decreased $352 million | "decreased by $352 million" | A short span had to appear verbatim. |
| 031 | 4 | "uses four assumptions" | A count written as a word was not read. |
| 032 | 1 | "One quarter in 2018…" | The same. |

The grader now does two things it did not before:

- It reads counts written as words, up to twenty.
- It accepts a short span whose words come in order with up to two extra words among them.
  "fixed contracts at a price" still fails "fixed-price contracts".

Both changes have unit tests. Regrading all 36 saved TAT-QA answers with the fixed grader
changed exactly these three labels and no others. CUAD grading did not change.

The fourth miss, case 020, is a real error. The question asks for the total number of
nonvested shares in 2019 and 2018, and the key is the sum, 12,122. The answer gave both
figures and did not add them.

**The CUAD grader has a blind spot.** For a clause, it checks that a cited passage holds the
annotated span. It does not check what the answer says about the clause. By hand:

- Answers 052 and 053 list the issuer (MFA Financial; OneMain Holdings) as a party to a Joint
  Filing Agreement. The issuer is named in the agreement but does not sign it, so these
  answers are partly wrong.
- Every other CUAD answer is right by hand.
- All 6 absent clauses were answered with a clear no and no invented clause.

The citation precision reported for CUAD absent cases (0.0) is meaningless: such a case has no
span for a citation to hold. The harness now leaves absent cases out of citation precision.

## Results

The figures are 95% Wilson intervals, and n is the number of cases.

| Group | n | Correct (graded) | 95% interval | Correct (by hand) |
|---|---|---|---|---|
| All | 60 | 59 | 0.91 – 1.00 | 57 |
| TAT-QA | 36 | 35 | 0.86 – 1.00 | 35 |
| arithmetic | 12 | 11 | 0.65 – 0.99 | 11 |
| span | 9 | 9 | 0.70 – 1.00 | 9 |
| multi-span | 9 | 9 | 0.70 – 1.00 | 9 |
| count | 6 | 6 | 0.61 – 1.00 | 6 |
| CUAD | 24 | 24 | 0.86 – 1.00 | 22 (0.74 – 0.98) |
| clause | 18 | 18 | 0.82 – 1.00 | 16 |
| absent | 6 | 6 | 0.61 – 1.00 | 6 |

- No false refusals and no hallucinated clauses.
- Citation precision was 1.0 on TAT-QA and on CUAD clauses: every citation was of the case's
  document, and on CUAD it held an annotated span.
- Four of the six absent clauses were abstentions with no citation. The other two answered
  "no" and cited the passages they had searched.

## Reading this result

- **The ceiling is close.** With one document per base and questions that name what they want,
  this set measures reading and arithmetic over a retrieved passage. It does not measure
  finding the right document among many. EVAL-01 was designed this way; EVAL-02 and EVAL-03
  are where retrieval among many sources is tested.
- **The intervals are wide.** For any type with 6 to 12 cases, the lower bound is near 0.6.
  The set can show a large regression but cannot rank small changes.
- **The data may be contaminated.** Both benchmarks have been public since 2021. The model may
  have seen these documents or their answers in training, so read the scores as indicative,
  not as accuracy on unseen documents.
- **This set is now used.** It must not be used to tune the system. A change that answers it
  better should be measured on a new frozen sample (the build script's seed is the place to
  change).

## Follow-ups

- The CUAD clause grading should also check the answer's own content. For example, a party
  list should not name anyone outside the key. Until then, read its rate with the hand column
  above.
- Arithmetic over a total, as in case 020, is the one real miss on TAT-QA. One case is not
  enough to act on.
