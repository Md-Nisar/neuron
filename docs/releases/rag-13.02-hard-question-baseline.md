# RAG-13.02: baseline and failure analysis on hard questions

Date: 2026-11-28. Story #661, epic RAG-E13 (#658). Not a release: this records where today's
system fails on hard questions and why, and recommends an order for RAG-13.03 to RAG-13.06.
The owner picks which start.

## Correction (2026-11-30): five flawed cases, and no abstention problem

RAG-13.07 read the cases behind the 19 abstention failures before changing anything. 15 of
them came from five cases that are wrong, not from the agent:

| Case | Category | Failed | What is wrong with the case |
| --- | --- | --- | --- |
| hard-066 | unanswerable | 3 of 3 answered | `frames-family-guy` says Lacey Chabert voiced Meg Griffin: the withheld fact is in the corpus |
| hard-071 | unanswerable | 3 of 3 answered | `musique-french-and-indian-war` dates the war 1754 to 1763 |
| hard-002 | multi_hop | 3 of 3 abstained | The evidence names Wilt Chamberlain and Greg Oden, not the labelled Seattle SuperSonics |
| hard-044 | follow_up | 3 of 3 abstained | The evidence says Apple TV streams video, not where The Office streams |
| hard-043 | follow_up | 3 of 3 abstained | The evidence does not say whether infertility after chemotherapy is hereditary |

In each, the case is at fault, not the agent: it answered what the corpus holds, or would not
give an answer the required evidence does not support. The hard set is now version 1.1.0, with
these five marked `retired` and left out of every run (`tests/fixtures/knowledge/hard/README.md`).

**The baseline without them** (the same runs, re-scored; 198 runs, 39 wrong):

| Category | Cases | Runs | Correct | Abstained | Saw all sources | Complete recall@5 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| multi_hop | 14 | 41 | 0.561 | 0.317 | 0.366 | 0.429 |
| comparison | 12 | 36 | 1.000 | 0.000 | 1.000 | 0.583 |
| synthesis | 10 | 29 | 0.586 | 0.069 | 0.724 | 0.600 |
| follow_up | 13 | 38 | 0.868 | 0.026 | 0.579 | 0.538 |
| vocabulary_mismatch | 10 | 30 | 0.933 | 0.000 | 0.967 | 1.000 |
| unanswerable | 8 | 24 | 0.917 | 0.917 | — | — |

| Class | Runs | Categories |
| --- | ---: | --- |
| retrieval miss | 14 | multi_hop 14 |
| ranking | 12 | synthesis 5, multi_hop 4, follow_up 2, vocabulary 1 |
| synthesis | 7 | synthesis 6, vocabulary 1 |
| false abstention | 2 | follow_up 1, synthesis 1 |
| follow-up not resolved | 2 | follow_up 2 |
| answered an unanswerable question | 2 | unanswerable 2 |

**What changes:**

- **Abstention is not a problem worth a story:** 4 runs, each a single trial of a case that
  passed its other two. RAG-13.07 is dropped.
- **Follow-ups are mostly fine** (0.868 correct). RAG-13.03 stays not started.
- **The order is now RAG-13.06 first:** ranking and synthesis (19 runs) are the largest class
  left that a story addresses. Multi-hop's 14 retrieval misses are next, for RAG-11.05, since
  RAG-13.04 did not help.

## Correction 2 (2026-11-30): the grader marked right answers wrong

RAG-13.06 read the answers before building anything. A short answer is correct when it repeats
one of the case's phrases exactly, punctuation included, and several FRAMES and MuSiQue
answers are phrases a right answer rarely repeats: "6 (Boston)" for a count of letters, "20% of
the company.", "Sales began worldwide in April 2012", or a date in one format. Hard set 1.2.0
gives nine cases more ways to write the answer, or facts graded one by one, and keeps the
benchmark's answer. The harness can now write each answer's text to a local file
(`APP_KNOWLEDGE_EVAL_ANSWERS`), and every failing answer below was read by hand.

**A new baseline on 1.2.0** (synthesis and multi-hop, three trials, 71 runs, one timeout):

| Category | Cases | Runs | Correct | Abstained | Saw all sources | Failures |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| synthesis | 10 | 29 | 0.966 | 0.034 | 0.690 | ranking 1 |
| multi_hop | 14 | 42 | 0.548 | 0.357 | 0.381 | retrieval miss 11, ranking 6, false abstention 1, synthesis 1 |

**What changes:**

- **Synthesis is not a problem:** 28 of 29 runs are correct; the one failure is a single trial.
  The "synthesis" class (7 runs on 1.0.0) was the grader. RAG-13.06 is dropped.
- **Multi-hop is the one real failure left.** Read by hand, the wrong answers find the first
  hop and then do not find, or do not search for, the second: for example, they say the
  documents do not name a song's performer, or where a miniseries was filmed. That is the
  case RAG-11.05 (plan and verify) was written for, and RAG-13.04 did not help.

## Experiment (2026-11-30): a search rule for the second hop

The system prompt says "After two searches that do not find the answer, answer with what you
found." For one run only, it said instead: when the answer depends on something a passage
names, such as a person, place or work, search for that next, and stop when a search finds
nothing new. The prompt in the repository was not changed. Multi-hop (14 cases) and
unanswerable (8) were asked three times each, 66 runs with no errors, on hard set 1.2.0.

| | Baseline | Trial rule |
| --- | ---: | ---: |
| Multi-hop correct | 0.548 | 0.595 |
| Multi-hop saw all sources | 0.381 | 0.476 |
| Multi-hop searches per answer | 1.98 | 2.26 |
| Multi-hop input tokens p50 / p95 | 7.4k / 17.8k | 7.4k / 40.2k |
| Unanswerable abstained (correct) | 0.917 | 0.958 |

**It does not ship.** The gain is two correct runs of 42: four cases gained a trial and two lost
one, within the variation between trials seen before. The cost is not small: the slowest
answers search on and the input tokens p95 (40.2k) is over the 30k budget agreed in RAG-14.01.
The prompt keeps its rule. The second hop needs a change in how a question is worked through,
which is RAG-11.05 (plan and verify), not a sentence in the prompt.

The rest of this report is the original record, on version 1.0.0.

## How it was measured

- **Set:** the RAG-13.01 hard set (`tests/fixtures/knowledge/hard/`, version 1.0.0): 72 cases
  from MuSiQue, 2WikiMultihopQA, FRAMES, MTRAG and ClapNQ over 628 documents, parsed and
  chunked as ingestion does, in one knowledge base.
- **Harness:** `tests/integration/test_live_knowledge_hard.py`. Live and billed, not a gate.
- **Models (NVIDIA free tier):** chat `nvidia/nemotron-3-ultra-550b-a55b`, embedding
  `nvidia/nemotron-3.5-embed-1b`, reranker `nvidia/nemotron-3.5-rerank-8b`. The chat model
  earlier in the plan (`nemotron-3-super-120b`) reached end of life on 2026-10-03, and this is
  the only NVIDIA reranker still served.
- **Retrieval:** every question is searched as the knowledge tool searches (hybrid, reranker
  on), 50 deep.
  - *Complete recall@k:* every required source is in the top k.
  - *MRR:* the first source found.
  - A follow-up is also searched by its benchmark's human-written standalone rewrite.
- **Answers:** asked through `AgentService` three times (three trials); a follow-up's thread
  starts with its earlier turns.
  - Short answers (MuSiQue, 2WikiMultihopQA, FRAMES) are graded by `grade_answer` against the
    benchmark answer and its aliases; only a perfect grade counts as correct.
  - A long-form answer (MTRAG, ClapNQ) counts as correct when it cites a passage holding a
    required source.
  - An unanswerable case is correct only if the agent abstains.
- **Failure classes** (`classify_failure` in `src/neuron_agent/retrieval_metrics.py`), checked
  in this order:
  1. The agent's own searches returned every required source: *false abstention* if it
     abstained, else *synthesis*.
  2. The standalone rewrite has every source in the top 5 and the raw question does not:
     *follow-up not resolved*.
  3. Every source is somewhere in the 50: *ranking*.
  4. Otherwise: *retrieval miss*.
- **Runs:** 216 planned, 213 scored; 3 infrastructure errors (2 rate limits, 1
  structured-output error) are recorded, not scored.
  - The free tier rate-limited the first full run, so the harness was made to resume from a
    file of finished runs (`APP_KNOWLEDGE_EVAL_RUNS`).
  - No search fell back (no degraded searches).
- **Privacy:** reports hold case ids and metrics only.

## Retrieval

| Category | Cases | Complete recall@5 | Complete recall@10 | MRR | Any source @5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| multi_hop | 15 | 0.467 | 0.467 | 0.967 | 1.000 |
| comparison | 12 | 0.583 | 0.667 | 1.000 | 1.000 |
| synthesis | 10 | 0.600 | 1.000 | 1.000 | 1.000 |
| follow_up | 15 | 0.600 | 0.667 | 0.724 | 0.933 |
| vocabulary_mismatch | 10 | 1.000 | 1.000 | 0.742 | 1.000 |

**What the retrieval numbers show:**

- **Finding the first source is not the problem; finding all of them is.** MRR is high
  everywhere but follow-ups and vocabulary mismatch.
- **Multi-hop misses its second hop.** The first hop is in the top 5 in every case, but
  complete recall stays at 0.467 even at 10. MuSiQue builds its questions so that the second
  hop is named only by the first hop's answer, so one query cannot reach it.
- **Synthesis and comparison miss on depth.** All of a synthesis case's articles are in the
  top 10, but only 60% are in the top 5.
- **Follow-up rewriting gains nothing.** The human-written standalone rewrite reaches the same
  complete recall@5 (0.600) as the raw follow-up question.

## Answers (three trials)

| Category | Runs | Correct | Abstained | Saw all sources | p50 s |
| --- | ---: | ---: | ---: | ---: | ---: |
| multi_hop | 44 | 0.523 | 0.364 | 0.409 | 18.0 |
| comparison | 36 | 1.000 | 0.000 | 1.000 | 12.2 |
| synthesis | 29 | 0.586 | 0.069 | 0.724 | 14.6 |
| follow_up | 44 | 0.750 | 0.159 | 0.636 | 14.9 |
| vocabulary_mismatch | 30 | 0.933 | 0.000 | 0.967 | 12.0 |
| unanswerable | 30 | 0.733 | 0.733 | — | 16.7 |

"Saw all sources" means the agent's own searches, across all its turns, returned every
required source.

**Comparison holds** even with complete recall@5 at 0.583, because the agent's own searches
found every source in every run (saw all sources 1.0). A comparison names both of its
entities, so separate searches find what one search's top 5 misses. A multi-hop question does
not name its second hop, so the agent's searches find it in only 41% of runs.

**Consistency across trials:**

| Category | Cases failed in all trials | In some trials | In none |
| --- | ---: | ---: | ---: |
| multi_hop | 6 | 2 | 7 |
| synthesis | 3 | 2 | 5 |
| follow_up | 3 | 2 | 10 |
| unanswerable | 2 | 2 | 6 |
| vocabulary_mismatch | 0 | 2 | 8 |
| comparison | 0 | 0 | 12 |

Most failures repeat, so they come from the system rather than from sampling.

## Failure classification

There were 54 wrong runs. The 46 answerable ones fall into the five classes; the other 8 are
unanswerable cases that answered, a failure outside the five classes.

| Class | Runs | Categories | Story that addresses it |
| --- | ---: | --- | --- |
| retrieval miss | 14 | multi_hop 14 | RAG-13.04 (decomposition); RAG-13.05 in part |
| ranking | 12 | synthesis 5, multi_hop 4, follow_up 2, vocabulary 1 | RAG-13.06, RAG-13.04 |
| false abstention | 11 | follow_up 7, multi_hop 3, synthesis 1 | none (see below) |
| synthesis | 7 | synthesis 6, vocabulary 1 | RAG-13.06 |
| follow-up not resolved | 2 | follow_up 2 | RAG-13.03 |
| answered an unanswerable question | 8 | unanswerable 8 | none (see below) |

**Abstention is wrong in both directions: 19 runs of the 54.**

- In every one of the 11 false abstentions, the agent's searches had returned all the
  evidence. None was a step limit, and none cited anything.
- 8 unanswerable runs gave an answer instead of abstaining.

So the threshold the model applies to "the evidence answers this" is miscalibrated on hard
questions. No RAG-13 story covers it. It belongs to the prompt and the grounding check, and
would be a new story if the owner wants it.

## Recommended order for RAG-13.03 to RAG-13.06

1. **RAG-13.04, multi-query and decomposition. Start.**
   - It addresses the largest class: 14 retrieval misses, all multi-hop, plus most of the
     multi-hop ranking failures.
   - The comparison category suggests that more than one query works when each query names
     what it needs: its searches saw every source in every run.
   - **Target:** multi-hop complete recall@5 from 0.467, and correct from 0.523.
   - **Cost:** more searches and input tokens per answer, to report against the RAG-14.01
     budget (input tokens p95 28.4k against a proposed 30k).
2. **RAG-13.06, context assembly for synthesis. Start after 13.04.**
   - It addresses 12 ranking and 7 synthesis failures: the sources are within 10 (synthesis
     complete recall@10 is 1.0) but not within 5, and the model sees them in pieces.
   - **Target:** synthesis correct from 0.586.
3. **RAG-13.05, contextual chunk enrichment. Hold.**
   - Vocabulary mismatch is already 0.933 correct with complete recall@5 of 1.0, so the hard
     set gives it little to gain.
   - Re-measure once RAG-13.04 shows how much of the multi-hop second-hop miss is left. Titles
     in the chunk text might help there.
4. **RAG-13.03, follow-up rewriting. Do not start.**
   - Only 2 runs failed on resolution, and the human-written standalone rewrite gains no
     complete recall@5 (0.600 against 0.600).
   - Follow-ups fail by false abstention (7 runs) with the evidence in hand, which rewriting
     cannot fix.

**Outside RAG-13.03 to RAG-13.06:**

- An abstention-calibration story (19 runs, both directions) would rank second by size.
- RAG-11.05 (plan-and-verify subgraph), which waited on these multi-hop numbers, should wait
  for RAG-13.04's result: a bounded decomposition inside the tool may be enough.

## Reproduce

See `docs/releases/rag-14.01-latency-cost-profile.md`, "Reproduce": the same run writes
`APP_KNOWLEDGE_EVAL_REPORT`, the source of every table here.
