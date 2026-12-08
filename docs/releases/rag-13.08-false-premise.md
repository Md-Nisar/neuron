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
