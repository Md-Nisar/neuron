# RAG-13.04: multi-query search, compared on the hard set

Date: 2026-11-30. Story #667, epic RAG-E13 (#658). Not a release. **Result: it does not ship.**
The agent almost never writes the extra queries, so the feature changes nothing it could be
credited for. The owner dropped the story and its code was removed (2026-11-30).

## What was built

The owner's design (2026-11-28): `search_knowledge` takes up to two more queries in `also`,
written by the agent in the same call, so there is no extra model call. The retriever embeds
them in parallel, runs full text and dense search for each in the same authorised transaction,
fuses every ranking by RRF and reranks once. Each query counts toward the five searches a run
may make. It is behind `APP_KNOWLEDGE_MULTI_QUERY` (off), and with the flag off the tool's
schema has no `also`. Tests: `tests/security/test_knowledge_tools.py` (schema, budget, repeat,
validation) and `tests/integration/test_postgres_knowledge_search.py` (fusion stays inside the
caller's bases).

## How it was compared

- **Set:** the RAG-13.01 hard set's multi-hop (15) and comparison (12) cases, the subsets the
  acceptance criteria name.
- **Harness, models and stack:** as for the RAG-13.02 baseline
  (`docs/releases/rag-13.02-hard-question-baseline.md`): `test_live_knowledge_hard.py`, chat
  `nvidia/nemotron-3-ultra-550b-a55b`, embedding `nemotron-3.5-embed-1b`, reranker
  `nemotron-3.5-rerank-8b`, Postgres 16 with pgvector 0.8.0.
- **Measure:** the acceptance criteria ask for complete recall@5. The harness's own retrieval
  stage searches the question as one query, so the flag cannot change it. What the flag can
  change is what the agent's searches find, so the measure here is *saw all sources*: the
  agent's searches, across its turns, returned every required source.
- **Runs:**
  1. Flag on, three trials of all 27 cases: 81 runs, no infrastructure errors.
  2. Flag on, one trial of the 15 multi-hop cases, with the harness now recording how many
     queries each of the agent's searches carried (counts only, never the text).
  3. As 2, with one line added to the system prompt for the run only, telling the agent to put
     each part of a question in `also`. The prompt was not changed in the repository.

## Result

**Against the baseline (run 1, three trials):**

| | Multi-hop baseline | Multi-hop flag on | Comparison baseline | Comparison flag on |
| --- | ---: | ---: | ---: | ---: |
| Runs | 44 | 45 | 36 | 36 |
| Saw all sources | 0.409 | 0.444 | 1.000 | 1.000 |
| Correct | 0.523 | 0.511 | 1.000 | 1.000 |
| Abstained | 0.364 | 0.311 | 0.000 | 0.000 |
| Retrieval misses | 14 | 14 | 0 | 0 |
| Searches per answer | 1.91 | 2.00 | 2.31 | 2.36 |

Multi-hop gains 0.035, against the 0.10 the criteria ask for; comparison was already at 1.0.
Without hard-002, which the hard set later retired as flawed (version 1.1.0), multi-hop goes
from 0.366 to 0.429 (+0.063), still short.

**Did the agent use it?**

| Run | Searches | Searches with extra queries | Answers that used `also` |
| --- | ---: | ---: | ---: |
| 2: flag on | 44 | 0 | 0 of 15 |
| 3: flag on, prompt told to use it | 34 | 2 | 1 of 15 |

The schema offered `also` in both runs (the run's report records the flag, and the tools are
built from the run's settings). The agent searched one query at a time, as it does without the
flag. So run 1's difference from the baseline is trial-to-trial variation, not the feature:
the same configuration gave multi-hop *saw all sources* of 0.444 over three trials, 0.667 in
run 2 and 0.333 in run 3.

**Latency and cost on the same 27 cases:**

| | Baseline | Flag on | RAG-14.01 proposed budget |
| --- | ---: | ---: | ---: |
| Search p50 / p95 | 919 / 3,672 ms | 999 / 4,852 ms | p95 2,000 ms |
| Rerank p50 / p95 | 522 / 3,435 ms | 537 / 4,350 ms | p95 1,500 ms |
| Query embedding p95 | 452 ms | 509 ms | 500 ms |
| Answer p50 / p95 | 13.2 / 41.6 s | 15.4 / 38.6 s | p95 45 s |
| Multi-hop input tokens p50 / p95 | 4.7k / 19.4k | 6.6k / 25.8k | p95 30k |

No extra query was run in these searches, so these differences are the free tier's variance,
mostly the reranker's tail, which was already over budget in the baseline.

## Why it does not help

- **The model prefers to search again.** It already decomposes a multi-hop question one step
  at a time: 2 to 5 searches an answer. Parallel queries cannot replace that, because the
  second hop is named only by the first hop's answer, which the model does not have when it
  writes `also`.
- **Where the extra queries would help, nothing is missing.** A comparison names both of its
  entities, and the agent's separate searches already find every source (1.0).
- **The multi-hop misses are elsewhere.** 14 retrieval misses repeat with and without the flag.
  The search finds the first hop but the agent does not then search well for the second, or
  gives up: the prompt tells it to answer after two searches that do not find the answer.

## Recommendation (for the owner)

1. **Do not ship RAG-13.04.** Dropped by the owner; the `also` code is removed.
2. **Next:** RAG-13.06 (context assembly), as the owner ordered. For multi-hop, the levers
   left are how the agent searches for the second hop (the prompt's two-search rule) and the
   RAG-11.05 plan-and-verify subgraph, which waited on this result. The proposed
   abstention-calibration story (19 runs in RAG-13.02) is still open.

## Reproduce

The code is removed; to reproduce, check out `33c800a` and run as in
`docs/releases/rag-14.01-latency-cost-profile.md`, "Reproduce", with
`APP_KNOWLEDGE_MULTI_QUERY=true` and `APP_KNOWLEDGE_HARD_CASES` set to the 27 case ids
(`hard-001` to `hard-027`). Each run then has `queries_per_search`.
