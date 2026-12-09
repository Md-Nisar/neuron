# RAG-13.08: cited corrections for false-premise questions

Date: 2026-12-06. Story RAG-13.08 (#707). Not a release. **Result: the eval now accepts a cited
correction of a false premise; the prompt is unchanged (version 5).** A prompt version 6 was
tried and made things worse, so it does not ship.

## Why

On the main answer eval (2026-12-05, `rag-11.05-plan-prototype.md`) Ultra missed four
abstentions, all on false premises. Reading the answers showed three were right: they
corrected the premise and cited the passage that shows it ("the AI RMF Core has four
functions, not five"). The eval counted any answer that kept a citation as a failure.

## What changed

- Knowledge dataset 2.1.0: six unanswerable cases (003, 004, 014, 019, 023, 024) carry a
  `correction`. It holds the fact that contradicts the premise, its sources and a quote. A unit
  test checks each against the parsed corpus.
- `corrects_premise` (`retrieval_metrics.py`): on those cases an answer passes if it abstains,
  or if it states the correction and cites one of its sources. Every other unanswerable case
  must still abstain.
- The grader reads a non-breaking hyphen or en dash as `-`. "two‑phase" with U+2011 had failed
  `unanswerable-003`.
- `APP_KNOWLEDGE_EVAL_CASES` (from #695) and the report's `corrected_premise` list.

## Prompt version 6, tried and not kept

Version 6 split rule 15 into two rules:
- When the documents contradict the premise, say so and cite them.
- When they do not mention it, abstain, and do not present a different thing as the one asked
  about.

Both runs used Ultra and all 36 unanswerable cases. The free tier rate-limited part of each, so
only some cases were answered:

| Prompt | Answered | Failed | Of the 14 answered by both |
| --- | ---: | ---: | --- |
| 5 (unchanged) | 19 | 2 (003, 029) | 029 failed |
| 6 | 27 | 8 | 005, 015, 018 and 029 failed |

Version 6 made the model cite on "not mentioned" questions. For example: "the log does not
record a flow rate for P-2; only P-1's was tested", with citations. Those answers are accurate,
but they are not abstentions. The security.txt case (025) still took `Contact` order for a
report's priority. Version 5 already writes cited corrections (003, 014, 023, 024), so the
product needed no prompt change.

## Version 5 with the new grader

The answers of 2026-12-05 and 2026-12-06 were re-graded offline from their saved text and
citations:
- **Passed:** every correction case answered (003, 014, 023, 024), each as a cited correction.
- **Failed:** two cases.
  - `unanswerable-025` is a real miss. RFC 9116 has no priority field; `Contact` order is the
    preferred way to reach you.
  - `unanswerable-029` said "SP 800-63B sets no penalty; verifiers SHOULD NOT require periodic
    changes" and cited it. Its premise is not contradicted in words, so it has no correction
    and must abstain. It is recorded as a failure, not graded around.

Not measured, because of the rate limit:
- a complete run of all 36 unanswerable cases in one go;
- the answerable regression check (the prompt is unchanged, so answers are too, and the hyphen
  fix only lets more stated facts match).

## Full run on version 5 (2026-12-09)

Ultra, dataset 2.1.0, one trial. The run was split into batches with `APP_KNOWLEDGE_EVAL_CASES`.
On 2026-12-06 the free tier was still rate-limited, because another session was using the same
key; the cases it cut off were asked again on 2026-12-09, with no rate limit.

**Unanswerable (all 36 answered, across two runs):** 33 passed and 3 failed. The cases that
passed include the corrections of 014, 019 and 024. Each failure kept a citation:

| Case | Run 1 | Run 2 | Answer |
| --- | :---: | :---: | --- |
| `unanswerable-019` | fail | pass | Run 2 corrected the premise and cited p23; run 1 cited another page |
| `unanswerable-035` | fail | pass | Run 2: "the docs give no dimension-specific value; only the default 16" |
| `unanswerable-025` | fail | fail | "their order indicates priority": RFC 9116 has no priority field |
| `unanswerable-028` | fail | fail | Gives employees' core hours with a citation, then says contractors are not mentioned |
| `unanswerable-029` | fail | fail | A cited "no penalty; only SHOULD NOT", as before |

- 019 and 035 vary from run to run.
- 025, 028 and 029 fail the same way each time. Ultra finds a nearby passage and cites it, and
  says only in the text that the thing asked about is missing.
- A prompt rule did not fix this; version 6 made it worse. A follow-up would need a check in
  code, not more prompt text.

The access-control (5) and injection (4) cases all passed.

**Answerable (186 of 188 answered):** `answerable-014` and `-157` ended in
`StructuredOutputError` twice each.

| Version 5, dataset 2.1.0 | 2026-12-09 | 2026-12-05 (2.0.0) |
| --- | ---: | ---: |
| Cited correctly | **0.957** (178 of 186) | 0.966 (172 of 178) |
| Correct | 0.957 | 0.949 |
| Hallucination | 0.032 | 0.051 |
| False refusal | 0.0 | 0.0 |

Not cited correctly: 048, 075, 090, 092, 099, 107, 113 and 155. False refusals and
hallucinations did not rise.

**Status: Deferred (owner, 2026-12-09).**
- AC1 (the grader) is met.
- AC3 (no rise in false refusals or hallucinations) is met.
- AC2 (every unanswerable case passes) is not met, because of 025, 028 and 029.

## Known limits

The owner deferred the story on 2026-12-09 rather than try another prompt change;
#707 is closed as not planned. Prompt version 5 stays. Until it is reopened:

- `unanswerable-025`, `-028` and `-029` fail on every run: the agent answers from a
  cited passage near the question instead of correcting its false premise.
- `unanswerable-019` and `-035` pass on some runs and fail on others.
- The other 31 unanswerable cases, and the six with a `correction`, pass.

Reopen it with a change that passes these three cases without raising false refusals
or hallucinations on the answerable set.
