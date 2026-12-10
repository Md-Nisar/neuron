# RAG-13.03: follow-up rewriting, its ceiling measured on the hard set

Date: 2026-12-10. Epic RAG-E13 (#658). Not a release. **Result: dropped by the owner
(2026-12-10); no code was written.** A perfect rewrite of each follow-up, searched alongside the
original and fused by RRF as the story designs it, gains nothing on complete recall@5. A model's
rewrite is not expected to beat a human one, so the story cannot be expected to meet its gate.

## Why it was measured

The story starts only if follow-up failures are measured. The RAG-11.05 model comparison
(`docs/releases/rag-11.05-model-comparison.md`) measured them: on hard set 1.2.0, Nemotron 3
Ultra answered 31 of 38 follow-up runs correctly and Nemotron 3.5 Super 32 of 39. In 12 of those
14 wrong runs, the agent's own searches had not found every required source.

Its acceptance criterion: rewriting ships only if complete recall@5 on the follow-up subset
improves by at least 0.10, and the existing eval holds.

## How it was measured

Before building a rewriter, its upper bound. Every follow-up case in the hard set carries a
human-written standalone rewrite (`standalone`), which is the best a rewriter could produce.

- **Code:** `main` at `30b78ca`, unchanged. Hard set 1.2.0, its 13 active follow-up cases.
- **Search:** as `search_knowledge` runs it (hybrid, reranker `nemotron-3.5-rerank-8b`,
  embedding `nemotron-3.5-embed-1b`), 50 deep, with the setup of
  `tests/integration/test_live_knowledge_hard.py` and the vector cache of the RAG-11.05 runs.
  Retrieval only: no chat model was called. Every search was reranked (no fallback).
- **Fusion:** `retrieval.fuse` (RRF, k 60) over the two reranked lists, as the story's design
  searches both queries and fuses them.
- **Queries per case:**
  1. the follow-up as asked;
  2. the human standalone rewrite;
  3. the previous user turn and the follow-up, joined: a rewrite with no model call;
  4. RRF of 1 and 2: the story's design with a perfect rewriter;
  5. RRF of 1 and 3.

The measurement was a throwaway test, not kept in the repository.

## Result

| Query | Complete recall@5 | Complete recall@10 |
| --- | ---: | ---: |
| 1. The follow-up as asked | 0.538 | 0.615 |
| 2. Perfect rewrite | 0.538 | 0.769 |
| 3. Previous turn + follow-up | 0.538 | 0.615 |
| **4. RRF of 1 and 2 (the story's design, perfect rewriter)** | **0.538** | 0.769 |
| 5. RRF of 1 and 3 | 0.615 | 0.692 |

The gate is +0.10 at 5. The story's design gains 0.000 with a perfect rewriter. The best variant,
5, gains 0.077: one case of 13 (hard-047), and it needs no model.

The RAG-13.02 baseline already found that the standalone rewrite alone gains no complete
recall@5; this measurement adds the fusion the story specifies.

## Why rewriting does not help here

Ranks of each required source (1 is first; a dash means not in the 50):

| Case | As asked | Perfect rewrite | RRF of both |
| --- | --- | --- | --- |
| hard-040 | 16, 3, 2 | 16, 4, 1 | 16, 4, 1 |
| hard-041 | 5, 7, 12 | 8, 6, 4 | 5, 6, 7 |
| hard-042 | 1, 8, 8, 8 | 1, 9, 9, 9 | 1, 9, 9, 9 |
| hard-047 | 18, 14 | 1, 2 | 6, 4 |
| hard-048 | 2, 15, 1 | 1, 20, 2 | 1, 16, 2 |
| hard-049 | 2 | 21 | 2 |
| hard-052 | 4, — | 1, 10 | 1, 18 |

- The rewrite fixes the case it is meant for: hard-047's sources move from ranks 18 and 14 to 1
  and 2. Fused with the original, they land at 6 and 4, just outside the top 5.
- It breaks others: hard-049's only source falls from 2 to 21.
- The rest of the misses (040, 041, 042, 048, 052) each need two to four documents, and one of
  them ranks 7 to 20 however the question is worded. That is ranking and coverage of the second
  source, the multi-hop failure (RAG-11.05), not a question the search misunderstood.
- The agent already writes its own search query from the whole thread, so it is a rewriter
  already.

## Decision

Dropped by the owner (2026-12-10). Reopen only if a follow-up set shows misses that a standalone
rewrite fixes, measured the same way first.
